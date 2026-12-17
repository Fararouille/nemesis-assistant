"""NEMESIS extension: focus and close apps by name.

"close <app>" terminates the app's process (via taskkill); "focus <app>" /
"switch to <app>" brings the app's window to the foreground (best-effort via
Win32 SetForegroundWindow). Reuses the built-in app registry (aliases + exe
paths) so "close chrome", "close spotify", "switch to vscode" and friends
work out of the box. Pure stdlib (subprocess + ctypes), never raises.

Media-key playback (play/pause/next) and "open <app>" already live in the
built-in command table — this extension only adds the missing close + focus.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
from typing import Any, Optional

from assistant.core.commands import CommandResult, _APPS


def _process_names(canonical: str) -> list[str]:
    """Derive likely process image names for an app (exe basename + canonical)."""
    names: list[str] = []
    _aliases, paths = _APPS.get(canonical, ((), ()))
    for raw in paths:
        base = os.path.basename(os.path.normpath(os.path.expandvars(raw))).lower()
        if base.endswith(".exe"):
            names.append(base[:-4])
    if canonical not in names:
        names.append(canonical)
    return names


def _find_app(text: str) -> Optional[str]:
    for canonical, (aliases, _paths) in _APPS.items():
        if any(a in text for a in aliases):
            return canonical
    return None


def _pid_of(name: str) -> Optional[int]:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {name}.exe", "/NH"],
            capture_output=True, text=True, timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        m = re.search(rf"{re.escape(name)}\.exe\s+(\d+)", proc.stdout or "")
        return int(m.group(1)) if m else None
    except Exception:
        return None


def _close(name: str) -> bool:
    """taskkill by image name (best-effort, no window)."""
    try:
        proc = subprocess.run(
            ["taskkill", "/IM", f"{name}.exe", "/F"],
            capture_output=True, text=True, timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _focus(name: str) -> bool:
    pid = _pid_of(name)
    if pid is None:
        return False
    try:
        user32 = ctypes.windll.user32
        # Windows callback for EnumWindows.
        found: list[int] = []

        def _enum(hwnd: int, _lparam: object) -> bool:
            if user32.IsWindowVisible(hwnd) and user32.GetWindowThreadProcessId(hwnd, None) == pid:
                found.append(hwnd)
                return False  # stop at the first visible top-level window
            return True

        _WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows(_WNDENUMPROC(_enum), None)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):  # restore minimized windows
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Handle close/focus app phrases; else return None."""
    t = (text or "").strip().lower()

    m = re.match(r"^close\s+(.+)$", t) or re.match(r"^quit\s+(.+)$", t) or \
        re.match(r"^exit\s+(.+)$", t)
    if m:
        target = m.group(1).strip(" .!?")
        app_name = _find_app(target) or target
        for pname in _process_names(app_name):
            if _close(pname):
                return CommandResult(True, f"Closing {app_name}.", action=f"close:{app_name}")
            break
        return CommandResult(True, f"I couldn't close {app_name} — is it running?", action=f"close:{app_name}")

    m = re.match(r"^(?:focus|switch to|switch over to|go to|bring up)\s+(.+)$", t)
    if m:
        target = m.group(1).strip(" .!?")
        app_name = _find_app(target) or target
        for pname in _process_names(app_name):
            if _focus(pname):
                return CommandResult(True, f"Switching to {app_name}.", action=f"focus:{app_name}")
            break
        return CommandResult(True, f"I couldn't find {app_name} running.", action=f"focus:{app_name}")

    return None
