"""Clipboard history — sample copied text and keep the last N entries.

A small daemon thread polls the Win32 clipboard every few seconds and stores
each new non-empty text under ``data/clipboard.json`` so recent copies survive
restarts. The thread only starts when :meth:`ClipboardHistory.start` is called
(explicitly, from main.py) — constructing the object never spawns a thread,
which keeps headless tests deterministic.
"""
from __future__ import annotations

import ctypes
import json
import threading
from collections import deque
from typing import Optional

from assistant.config import CLIPBOARD_FILE
from assistant.util import friendly_time, get_logger


def read_clipboard_text() -> str:
    """Return the current clipboard text ("" when empty / unreadable).

    Uses the Win32 API directly (CF_UNICODETEXT) so no third-party package
    is needed. Read-only and safe to call from any thread.
    """
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if not user32.IsClipboardFormatAvailable(13):  # CF_UNICODETEXT
            return ""
        if not user32.OpenClipboard(0):
            return ""
        try:
            h_mem = user32.GetClipboardData(13)
            if not h_mem:
                return ""
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                return ""
            try:
                data = ctypes.string_at(ptr, 0x8000)  # 32 KiB cap
            finally:
                kernel32.GlobalUnlock(h_mem)
            text = data.decode("utf-16-le", errors="ignore")
            return text.split("\x00", 1)[0].strip()
        finally:
            user32.CloseClipboard()
    except (OSError, AttributeError):
        return ""


class ClipboardHistory:
    """Ring buffer of recent clipboard texts, persisted to JSON.

    Entries are ``{"ts": "14:32", "text": "..."}`` dicts, newest first, kept
    in memory as a :class:`collections.deque` and mirrored to disk on every
    change so history survives restarts.
    """

    def __init__(self, maxlen: int = 50, logger: Optional[object] = None):
        self._maxlen = maxlen
        self._logger = logger or get_logger("core.clipboard")
        self._items: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    # ------------------------------------------------------------- lifecycle
    def start(self, interval: float = 2.0) -> None:
        """Begin sampling the clipboard on a daemon thread (idempotent)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._poll_loop, args=(interval,), daemon=True, name="clipboard-watch"
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the poller thread and join it (safe when never started)."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # ---------------------------------------------------------------- queries
    def recent(self, n: int = 5) -> list[dict]:
        """The last ``n`` entries, newest first."""
        with self._lock:
            return list(self._items)[: max(0, n)]

    def current(self) -> str:
        """One-shot read of whatever is on the clipboard right now."""
        return read_clipboard_text()

    def clear(self) -> None:
        """Drop every saved entry and rewrite the file."""
        with self._lock:
            self._items.clear()
        self._save()

    # ------------------------------------------------------------------ poll
    def _poll_loop(self, interval: float) -> None:
        last = ""
        while not self._stop.wait(interval):
            try:
                text = read_clipboard_text()
            except Exception as exc:  # never kill the poller thread
                self._logger.warning("clipboard poll failed: %s", exc)
                continue
            if text and text != last:
                last = text
                self._add(text)

    def _add(self, text: str) -> None:
        with self._lock:
            self._items.appendleft({"ts": friendly_time(), "text": text[:2000]})
        self._save()

    # ------------------------------------------------------------- persistence
    def _load(self) -> None:
        try:
            raw = json.loads(CLIPBOARD_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, list):
            return
        for entry in reversed(raw):
            if isinstance(entry, dict) and isinstance(entry.get("text"), str):
                self._items.appendleft(
                    {"ts": str(entry.get("ts", "")), "text": entry["text"][:2000]}
                )

    def _save(self) -> None:
        try:
            CLIPBOARD_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                payload = list(self._items)
            CLIPBOARD_FILE.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            self._logger.warning("couldn't persist clipboard history: %s", exc)
