"""NEMESIS extension: type text into the focused window.

Say "type <text>" — the payload after "type " is copied to the clipboard
and Ctrl+V is injected (ctypes SendInput) into the already-focused window.
The clipboard keeps the payload afterwards (pasting again is expected);
the response and toast never echo it in case it is sensitive.

Limitation: the registry lowercases text before extensions run, so the
payload is lowercased unless ctx exposes original case as ``_original_text``.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any, Optional

from assistant.core.commands import CommandResult

_VK_CONTROL = 0x11
_VK_V = 0x56  # 'V'
_KEYEVENTF_KEYUP = 0x0002
_INPUT_KEYBOARD = 1
_ULONG_PTR = ctypes.c_size_t


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = (("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", _ULONG_PTR))


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR))


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = (("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD))


class _INPUTUNION(ctypes.Union):
    _fields_ = (("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT))


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", wintypes.DWORD), ("u", _INPUTUNION))


def _key_input(vk: int, up: bool = False) -> _INPUT:
    return _INPUT(type=_INPUT_KEYBOARD,
                  ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=_KEYEVENTF_KEYUP if up else 0,
                                 time=0, dwExtraInfo=0))


def send_ctrl_v() -> bool:
    """Inject Ctrl+V into the foreground window. Never raises; False on failure."""
    try:
        user32 = ctypes.windll.user32
        user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
        user32.SendInput.restype = wintypes.UINT
        events = (_key_input(_VK_CONTROL), _key_input(_VK_V),
                  _key_input(_VK_V, up=True), _key_input(_VK_CONTROL, up=True))
        buf = (_INPUT * len(events))(*events)
        sent = user32.SendInput(len(events), buf, ctypes.sizeof(_INPUT))
        return bool(sent and sent == len(events))
    except Exception:
        return False


def _set_clipboard_ctypes(text: str) -> bool:
    """Win32 clipboard fallback (zero deps). Never raises."""
    try:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        if not user32.OpenClipboard(0):
            return False
        try:
            user32.EmptyClipboard()
            data = text.encode("utf-16-le") + b"\x00\x00"
            h_mem = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE|GMEM_ZEROINIT
            if not h_mem:
                return False
            ptr = kernel32.GlobalLock(h_mem)
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(h_mem)
            return bool(user32.SetClipboardData(13, h_mem))  # CF_UNICODETEXT
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _payload(text: str, ctx: Any) -> str:
    """Everything after 'type ', preferring original-case text if exposed."""
    original = getattr(ctx, "_original_text", None)
    if isinstance(original, str):
        low = original.lower()
        if low.startswith("type "):
            return original[5:].strip()
    return text[5:].strip() if text.startswith("type ") else ""


def _copy(payload: str, ctx: Any) -> bool:
    """Copy via ctx first; fall back to the built-in Win32 clipboard."""
    setter = getattr(ctx, "_set_clipboard", None)
    if callable(setter):
        try:
            if setter(payload) is not False:
                return True
        except Exception:
            pass
    return _set_clipboard_ctypes(payload)


def _notify(ctx: Any) -> None:
    try:
        ctx._notifier("Typed", "Typed your message into the active window.")
    except Exception:
        pass


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Type everything after 'type ' into the focused window."""
    if text != "type" and not text.startswith("type "):
        return None
    payload = _payload(text, ctx)
    if not payload:
        return CommandResult(True, "What should I type?")
    if not _copy(payload, ctx):
        return CommandResult(True, "I couldn't copy that to the clipboard.")
    if not send_ctrl_v():
        return CommandResult(True, "I couldn't type that — is a window focused?")
    _notify(ctx)
    return CommandResult(True, "Typed it.")
