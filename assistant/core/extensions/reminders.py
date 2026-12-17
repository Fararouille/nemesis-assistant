"""NEMESIS extension: absolute-time reminders ("remind me at 3pm to X").

The built-in timer already handles RELATIVE reminders ("remind me in 30
minutes"). This extension adds CALENDAR-TIME reminders: "remind me at 3pm",
"remind me tomorrow at 9am", "remind me at 7pm tonight to take out the
trash".

A due reminder is scheduled on a ``threading.Timer`` (the same mechanism the
built-in timer uses) which fires a Windows toast + spoken nudge via
``ctx._notifier``. Reminders are also persisted to ``data/reminders.json`` so
"show my reminders" works across the session; they intentionally do not fire
after a restart (matching the in-process timer behaviour — for anything that
must survive a reboot, use an OS-level scheduler).

Examples that work:
    remind me at 3pm to stretch
    remind me tomorrow at 9am to call mom
    show my reminders / list reminders
    cancel all reminders
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from typing import Any, Optional

from assistant.config import DATA_DIR
from assistant.core.commands import CommandResult

_REMINDERS_FILE = DATA_DIR / "reminders.json"

# Times like "3pm", "3:30 pm", "09:00", "noon", "midnight".
_TIME_RE = re.compile(
    r"(?:at\s+)?((?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:am|pm)|"
    r"(?:[01]?\d|2[0-3])(?::[0-5]\d)?|noon|midnight)",
    re.IGNORECASE,
)
_DAY_WORDS = {
    "the day after tomorrow": 2,
    "tomorrow": 1,
    "tonight": 0,
    "today": 0,
}


def _parse_time(token: str) -> Optional[tuple[int, int]]:
    """Return (hour, minute) for a time token, or None if unparseable."""
    token = token.strip().lower().replace(".", "")
    if token == "noon":
        return 12, 0
    if token == "midnight":
        return 0, 0
    ampm = "am" in token or "pm" in token
    bare = token.replace("am", "").replace("pm", "").strip()
    if ":" in bare:
        try:
            hour, minute = (int(x) for x in bare.split(":", 1))
        except ValueError:
            return None
    else:
        try:
            hour, minute = int(bare), 0
        except ValueError:
            return None
    if ampm:
        if "pm" in token and hour != 12:
            hour += 12
        elif "am" in token and hour == 12:
            hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _parse_reminder(text: str) -> Optional[dict]:
    """Extract (day_offset, hour, minute, message); None if no time found."""
    low = text
    day_word, offset = "", 0
    for word, off in _DAY_WORDS.items():
        if word in low:
            day_word, offset = word, off
            break

    m = _TIME_RE.search(low)
    if not m:
        return None
    hm = _parse_time(m.group(1))
    if hm is None:
        return None
    hour, minute = hm

    # Message = everything after the time token (and after the day word if present).
    msg_start = m.end()
    if day_word:
        day_end = low.find(day_word) + len(day_word)
        msg_start = max(msg_start, day_end)
    message = low[msg_start:].strip(" .,!?:;-")
    if message.lower().startswith("to "):
        message = message[3:].strip()
    if message.lower().startswith("say "):
        message = message[4:].strip()
    if not message:
        return None
    return {
        "day_offset": offset,
        "hour": hour,
        "minute": minute,
        "message": message,
    }


def _due_at(day_offset: int, hour: int, minute: int) -> datetime:
    now = datetime.now()
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=day_offset)
    if due <= now:  # stated time already passed -> roll to the next occurrence
        due += timedelta(days=1)
    return due


def _load() -> list[dict]:
    try:
        raw = json.loads(_REMINDERS_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    try:
        _REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        _REMINDERS_FILE.write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _fmt(rem: dict) -> str:
    try:
        due = datetime.fromisoformat(rem.get("due", ""))
    except (TypeError, ValueError):
        return str(rem.get("message", ""))
    return f"{due.strftime('%a %b %d %I:%M %p')} — {rem.get('message')}"


def _format_relative(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} seconds"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, m = divmod(m, 60)
    return f"{h} hour{'s' if h != 1 else ''} {m} minute{'s' if m != 1 else ''}"


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Handle reminder phrases; else return None so other commands run."""
    t = (text or "").strip().lower()

    # "show my reminders" / "list reminders"
    if t in ("show my reminders", "show reminders", "list reminders", "list my reminders",
             "what reminders do i have", "what are my reminders", "my reminders"):
        items = _load()
        if not items:
            return CommandResult(True, "You have no upcoming reminders.", action="reminders")
        body = " ; ".join(_fmt(r) for r in sorted(items, key=lambda r: r.get("due", ""))[:8])
        return CommandResult(True, f"Upcoming reminders: {body}", action="reminders")

    # "cancel all reminders" / "clear reminders"
    if t in ("cancel all reminders", "clear reminders", "cancel reminders", "delete all reminders"):
        _save([])
        return CommandResult(True, "All reminders cleared.", action="reminders_clear")

    # Only calendar reminders ("at 3pm", "tomorrow at 9am") belong here.
    if not (t.startswith("remind me") or t.startswith("set a reminder") or
            t.startswith("set reminder") or t.startswith("remind me at") or
            t.startswith("reminder at")):
        return None
    if not re.search(r"\b(noon|midnight|(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:am|pm))\b", t):
        # No explicit clock token -> let the built-in relative timer handle it.
        return None
    parsed = _parse_reminder(t)
    if parsed is None:
        return None

    due = _due_at(parsed["day_offset"], parsed["hour"], parsed["minute"])
    seconds = (due - datetime.now()).total_seconds()

    # Fire via a timer that toasts like the built-in timer does.
    threading.Timer(seconds, _fire, args=(parsed["message"], ctx)).start()

    rem = {
        "due": due.isoformat(timespec="minutes"),
        "message": parsed["message"],
        "created": datetime.now().isoformat(timespec="minutes"),
    }
    items = _load()
    items.append(rem)
    _save(items)

    when = due.strftime("today at %I:%M %p") if due.date() == datetime.now().date() else \
        ("tomorrow at " + due.strftime("%I:%M %p") if (due.date() - datetime.now().date()).days == 1
         else due.strftime("%A at %I:%M %p"))
    return CommandResult(
        True,
        f"Reminder set for {when} ({_format_relative(seconds)} from now): {parsed['message']}",
        action="reminders",
    )


def _fire(message: str, ctx: Any) -> None:
    """Toast + spoken nudge when a reminder comes due (runs on a timer thread)."""
    notifier = getattr(ctx, "_notifier", None)
    if callable(notifier):
        try:
            notifier("Reminder", message)
        except Exception:
            pass
