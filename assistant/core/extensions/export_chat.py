"""Export the current NEMESIS conversation to a timestamped Markdown file.

Trigger phrases like "save conversation" / "export chat" write a readable
transcript to <data_dir>/exports/chat_YYYYMMDD_HHMMSS.md and return its path.
stdlib only; handle() never raises.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Optional

from assistant.config import CHAT_FILE, DATA_DIR
from assistant.core.commands import CommandResult
from assistant.util import friendly_date, friendly_time, now_local

_MATCHES = (
    "save conversation", "save the conversation", "save chat", "save this chat",
    "export chat", "export conversation", "export the conversation",
    "save our conversation", "export this conversation",
)


def _owns(text: str) -> bool:
    t = (text or "").strip().strip(" ,.:;!?")
    return any(t == p or t.startswith(p + " ") for p in _MATCHES)


def _cfg_path(ctx: Any, attr: str, fallback: str) -> str:
    value = getattr(getattr(ctx, "_cfg", None), attr, None)
    return os.fspath(value or fallback)


def _fmt_time(iso: str) -> str:
    try:
        return friendly_time(datetime.fromisoformat(iso)) if iso else iso or ""
    except ValueError:
        return iso or ""


def _export(chat_path: str, exports_dir: str) -> Optional[str]:
    """Write the transcript as Markdown; return the path or None if empty.
    Raises IOError on read/write failure."""
    try:
        if not os.path.isfile(chat_path):
            return None
        with open(chat_path, encoding="utf-8") as fh:
            raw = json.load(fh)
        entries = raw if isinstance(raw, list) else []
        lines = ["# NEMESIS conversation \u2014 " + friendly_date(), ""]
        count = 0
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("text"):
                continue
            who = "**You**" if entry.get("kind") == "user" else "**NEMESIS**"
            stamp = _fmt_time(entry.get("iso") or "")
            lines.append(f"{who} ({stamp})" if stamp else who)
            lines.extend(["", str(entry["text"]), ""])
            count += 1
        if not count:
            return None
        os.makedirs(exports_dir, exist_ok=True)
        path = os.path.join(exports_dir, f"chat_{now_local().strftime('%Y%m%d_%H%M%S')}.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        return path
    except (OSError, ValueError) as exc:
        raise IOError(str(exc)) from exc


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Export the chat when the user asks; never raises."""
    if not _owns(text):
        return None
    try:
        chat_path = _cfg_path(ctx, "chat_file", CHAT_FILE)
        exports_dir = os.path.join(_cfg_path(ctx, "data_dir", DATA_DIR), "exports")
        path = _export(chat_path, exports_dir)
    except Exception as exc:
        return CommandResult(handled=True, response=f"Couldn't export the chat: {exc}")
    if path is None:
        return CommandResult(handled=True, response="There's nothing to export yet.")
    try:
        getattr(ctx, "_notifier", lambda t, m: None)("Chat exported", f"Saved to {path}")
    except Exception:
        pass
    return CommandResult(handled=True, response=f"Conversation saved to {path}")
