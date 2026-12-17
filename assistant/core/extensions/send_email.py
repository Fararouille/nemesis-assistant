"""NEMESIS extension: send an email via SMTP (Gmail app password).

Detects "send <an> email to <address|name> [at <email>] saying <text>" and
variants, and sends a plain-text email through SMTP using credentials from
the environment (NEMESIS_EMAIL / NEMESIS_EMAIL_PASSWORD / NEMESIS_SMTP_SERVER /
NEMESIS_SMTP_PORT). Only stdlib is required (smtplib + email.mime).

Behavior:
- A recipient that is a valid email address is used directly.
- A recipient written as "<name> at <email>" splits into a display name and
  the address, sent immediately.
- A recipient NAME alone is resolved against learn-mode memory for a stored
  "email" fact, so "send an email to mom" works after mom's address is saved.
- When a brand-new inline email address is used, NEMESIS asks on the follow-up
  turn whether to save it to memory ("<name>'s email is <email>"), so next time
  you only need to say the person's name. Yes/no is resolved on the next turn
  via a small pending-state (same pattern as the music confirmation).

When the mail is unconfigured the command degrades gracefully and never raises.

Environment (defaults suit Gmail):
    NEMESIS_EMAIL            sender address (e.g. me@gmail.com)
    NEMESIS_EMAIL_PASSWORD   Gmail app password (not the login password)
    NEMESIS_SMTP_SERVER      default smtp.gmail.com
    NEMESIS_SMTP_PORT        default 587
"""
from __future__ import annotations

import json
import os
import re
import smtplib
from datetime import datetime
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate
from pathlib import Path
from typing import Any, NamedTuple, Optional

from assistant.core.commands import CommandResult

_DEFAULT_SERVER = "smtp.gmail.com"
_DEFAULT_PORT = 587

# Lazy import helper for the (shared) data directory, so this module never
# fails to import if assistant.config can't be resolved.
_SENT_LOG_FILENAME = "sent_emails.json"


def _sent_log_path() -> Path:
    try:
        from assistant.config import DATA_DIR
        return DATA_DIR / _SENT_LOG_FILENAME
    except Exception:
        return Path.home() / ".nemesis" / _SENT_LOG_FILENAME


def _log_send(to: str, subject: str) -> None:
    """Append a durable send record to the local sent-email log."""
    try:
        rec = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "to": to,
            "subject": subject or "",
        }
        path = _sent_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("r", encoding="utf-8") as fh:
            records = json.load(fh)
        if not isinstance(records, list):
            records = []
    except (OSError, ValueError, json.JSONDecodeError):
        records = []
    records.append(rec)
    # Keep the log bounded (last 500 sends).
    if len(records) > 500:
        records = records[-500:]
    try:
        with _sent_log_path().open("w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _find_sent(query: str) -> list[dict]:
    """Return send records matching ``query`` (email or subject substring)."""
    try:
        with _sent_log_path().open("r", encoding="utf-8") as fh:
            records = json.load(fh)
        if not isinstance(records, list):
            return []
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    q = query.strip().lower()
    if not q:
        return []
    hits = []
    for rec in records:
        to = str(rec.get("to", "")).lower()
        subj = str(rec.get("subject", "")).lower()
        if (q in ("all", "anything") or q in to or q in subj
                or q in str(rec.get("ts", "")).lower()):
            hits.append(rec)
    return hits[-10:][::-1]  # newest first, cap at 10

_YES = ("yes", "yeah", "yep", "sure", "ok", "okay", "please do", "go ahead", "save it")
_NO = ("no", "nope", "don't", "dont", "no thanks", "cancel", "nah", "skip")

_SENT_QUERY_RE = re.compile(
    r"(have\s+(you\s+)?(sent|send|emailed)|did\s+(you\s+)?(send|email)|"
    r"check\s+(if\s+)?you\s+(sent|send|emailed)|sent\s+the)\b"
)

# A pending "save this address?" confirmation across turns.
class _PendingSave(NamedTuple):
    name: str
    email: str

_PENDING_SAVE: Optional[_PendingSave] = None


def _pending_get() -> Optional[_PendingSave]:
    return _PENDING_SAVE


def _pending_set(name: str, email: str) -> None:
    global _PENDING_SAVE
    _PENDING_SAVE = _PendingSave(name=name, email=email)


def _pending_clear() -> None:
    global _PENDING_SAVE
    _PENDING_SAVE = None


def _cfg() -> dict:
    return {
        "email": (os.environ.get("NEMESIS_EMAIL") or "").strip(),
        "password": (os.environ.get("NEMESIS_EMAIL_PASSWORD") or "").strip(),
        "server": (os.environ.get("NEMESIS_SMTP_SERVER") or _DEFAULT_SERVER).strip(),
        "port": int(os.environ.get("NEMESIS_SMTP_PORT") or _DEFAULT_PORT),
    }


def _looks_like_email(s: str) -> bool:
    return bool(re.fullmatch(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", s.strip(".,!?; ")))


AT_SENDER_RE = re.compile(r"\s+at\s+([\w.+-]+@[\w.-]+\.[A-Za-z]{2,})\s*$")


def _split_recipient(raw: str) -> tuple[Optional[str], str]:
    """Split '<name> at <email>' / '<email> (<name>)' into (name, email).

    Returns (name_or_None, email_or_original) — never raises.
    """
    r = raw.strip().strip(".,!?; ")
    m = AT_SENDER_RE.search(r)
    if m:
        return r[: m.start()].strip() or None, m.group(1)
    if "(" in r and r.rstrip().endswith(")"):
        name, inner = r.rsplit("(", 1)
        email = inner.rstrip(")").strip()
        if _looks_like_email(email):
            return name.strip() or None, email
    if "," in r:
        head, _, tail = r.rpartition(",")
        if _looks_like_email(tail):
            return head.strip() or None, tail.strip()
    return None, r


def _resolve_recipient(raw: str, ctx: Any) -> tuple[Optional[str], bool, bool]:
    """Return (email, found_in_memory, is_fresh_inline).

    - '<name> at <email>' -> (email, False, True)
    - '<email>'           -> (email, False, True)
    - '<name>'            -> memory lookup (found or None)
    """
    name, base = _split_recipient(raw)

    if _looks_like_email(base):
        return base, False, True

    memory = getattr(ctx, "_memory", None)
    if memory is not None:
        try:
            for rec in memory.recall(raw) or []:
                m = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", str(rec.get("fact", "")))
                if m:
                    return m.group(0), True, False
        except Exception:
            pass
    return None, False, False


def _name_for(email: str, raw: str) -> str:
    """Best name to attach to a saved email (name-from-text or local-part)."""
    m = AT_SENDER_RE.search(raw)
    if m:
        n = raw[: m.start()].strip().strip("(),;: ")
        if n:
            return n
    if "," in raw:
        head, _, tail = raw.rpartition(",")
        if _looks_like_email(tail):
            n = head.strip().strip("() ")
            if n:
                return n
    local = email.split("@")[0]
    return re.sub(r"[._+\-]+", " ", local).strip() or email


def _save_contact(name: str, email: str, ctx: Any) -> bool:
    memory = getattr(ctx, "_memory", None)
    if memory is None:
        return False
    try:
        memory.remember(f"{name}'s email is {email}")
        return True
    except Exception:
        return False


def _consume_save_confirmation(t: str, ctx: Any) -> Optional[CommandResult]:
    pending = _pending_get()
    if pending is None:
        return None
    if any(t == w or t.startswith(w) for w in _YES):
        _pending_clear()
        if _save_contact(pending.name, pending.email, ctx):
            return CommandResult(
                True,
                f"Saved {pending.name}'s email as {pending.email}. "
                f"Next time just say 'send email to {pending.name}'.",
                action=f"email:save:{pending.email}",
            )
        return CommandResult(True, "I couldn't save that address to memory.")
    if any(t == w or t.startswith(w) for w in _NO):
        _pending_clear()
        return CommandResult(True, "OK, I won't save that address.", action="email:save_cancel")
    return None


_EMAIL_ADDR = r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
_POLITE = ("can u", "can you", "could u", "could you", "would u", "would you",
           "please", "hey", "you", "okay", "ok", "u")
_SUGAR = ("an email", "a email", "email", "the email", "a mail", "an mail",
          "mail", "the mail", "a message", "the message", "message")
_SEND_VERB = re.compile(r"^(send|email|mail)\b\s*(.*)$", re.I | re.S)
_BODY_SEP = re.compile(r"\b(?:saying|say)\b[\s:,]+(.+)$", re.S)
_TO_RE = re.compile(r"\bto\s+(.+?)\s*$", re.S)
_AT_EMAIL_RE = re.compile(r"(.+?)\s+at\s+(" + _EMAIL_ADDR + r")\s*$", re.S)


def _strip_polite(t: str) -> str:
    while True:
        for w in _POLITE:
            if t == w or t.startswith(w + " "):
                t = t[len(w):].strip()
                break
        else:
            return t


def _parse(text: str) -> Optional[tuple[str, str]]:
    t = _strip_polite(text)
    m = _SEND_VERB.match(t)
    if not m:
        return None
    rest = m.group(2).strip()

    body = ""
    mb = _BODY_SEP.search(rest)
    if mb:
        body = mb.group(1).strip()
        rest = rest[: mb.start()].strip()

    recipient = ""
    mt = _TO_RE.search(rest)
    if mt:
        recipient = mt.group(1).strip()
        pre = rest[: mt.start()].strip()
        if not body and pre and pre.lower() not in _SUGAR:
            body = pre
    else:
        ah = _AT_EMAIL_RE.search(rest)
        if ah:
            recipient = ah.group(2)
        elif re.fullmatch(r"\s*" + _EMAIL_ADDR + r"\s*", rest):
            recipient = rest.strip()
        else:
            return None

    if not recipient or not body:
        return None
    return recipient, body


def _build_msg(message: str, recipient: str, subject: str, c: dict) -> MIMEText:
    msg = MIMEText(message, "plain", "utf-8")
    msg["From"] = formataddr((c["email"], c["email"]))
    msg["To"] = recipient
    msg["Subject"] = subject or "Message from NEMESIS"
    msg["Date"] = formatdate(localtime=True)
    return msg


def _send(message: str, recipient: str, subject: str, c: dict) -> Optional[str]:
    try:
        with smtplib.SMTP(c["server"], c["port"], timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(c["email"], c["password"])
            server.send_message(_build_msg(message, recipient, subject, c))
        return None
    except Exception as exc:
        return str(exc)


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Send an email when asked; else None."""
    t = (text or "").strip().lower()

    confirm = _consume_save_confirmation(t, ctx)
    if confirm is not None:
        return confirm

    # Querying past sends: "have you sent X to <email>?" / "did you send ...?".
    if _SENT_QUERY_RE.search(t):
        email_m = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", t)
        email = email_m.group(0) if email_m else None
        subject = None
        if not email:
            m = re.search(r"\bthe\s+(.+?)\s+to\s+", t)
            if m:
                subject = m.group(1).strip()
        if email or subject:
            records = _find_sent(email or subject)
            if records:
                latest = records[0]
                return CommandResult(
                    True,
                    f"Yes — sent to {latest['to']} at {latest['ts']}"
                    + (f" (subject: {latest['subject']})" if latest.get("subject") else "")
                    + ".",
                    action=f"email:queried:{email or subject}",
                )
            return CommandResult(
                True,
                "No — I can't find any record of sending that email.",
                action="email:queried:none",
            )

    parsed = _parse(t)
    if parsed is None:
        return None

    recipient_raw, message = parsed
    recipient, from_memory, fresh = _resolve_recipient(recipient_raw, ctx)
    if not recipient:
        return CommandResult(
            True,
            f"I don't have a valid email address for {recipient_raw!r}. "
            "Give me one inline (e.g. 'send email to mom at mom@gmail.com saying ...'), "
            "or teach me one with 'remember that mom's email is mom@gmail.com'.",
        )

    c = _cfg()
    if not c["email"] or not c["password"]:
        return CommandResult(
            True,
            "Email isn't configured. Set NEMESIS_EMAIL and NEMESIS_EMAIL_PASSWORD "
            "(a Gmail app password) in the environment, then try again.",
        )

    first_line = message.splitlines()[0] if message.splitlines() else message
    subject = first_line[:80] if len(first_line) > 80 else first_line

    err = _send(message, recipient, subject, c)
    if err:
        return CommandResult(True, f"I couldn't send the email: {err}")

    _log_send(recipient, subject)

    try:
        ctx._notifier("Email", f"Sent to {recipient}.")
    except Exception:
        pass

    # Fresh inline address (not recalled from memory) -> offer to save it.
    if fresh:
        name = _name_for(recipient, recipient_raw)
        _pending_set(name, recipient)
        return CommandResult(
            True,
            f"Email sent to {recipient}. Want me to remember {name}'s address so next "
            f"time you can just say 'send email to {name}'?",
            action=f"email:{recipient}",
        )

    return CommandResult(True, f"Email sent to {recipient}.", action=f"email:{recipient}")