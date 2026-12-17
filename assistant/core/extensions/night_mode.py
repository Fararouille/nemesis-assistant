r"""Windows app-theme toggle (dark mode / night mode / light mode).

Changes the system-wide Windows APP theme via the registry value
HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize →
"AppsUseLightTheme" (DWORD; 0 = dark, 1 = light). This is the point of the
command: it affects Explorer and modern apps right away, and some apps need
a restart to pick up the new theme. Owns phrases like "dark mode on",
"night mode", "light mode", "toggle theme". stdlib winreg only, never raises.
"""
from __future__ import annotations

import winreg
from typing import Optional

from assistant.core.commands import CommandResult

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_VALUE = "AppsUseLightTheme"
_DARK, _LIGHT = 0, 1  # registry values: 0 = dark, 1 = light

_DARK_WORDS = frozenset({"dark mode", "dark mode on", "enable dark mode", "turn on dark mode",
                         "night mode", "night mode on", "enable night mode", "dark theme"})
_LIGHT_WORDS = frozenset({"light mode", "light mode on", "light theme", "turn on light mode",
                          "enable light mode", "day mode"})
_TOGGLE_WORDS = frozenset({"toggle dark mode", "toggle night mode", "toggle theme", "switch theme"})


def _read_current() -> Optional[int]:
    """Current AppsUseLightTheme (0 dark / 1 light), or None if unreadable."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_READ) as key:
            return int(winreg.QueryValueEx(key, _VALUE)[0])
    except (OSError, ValueError):
        return None


def _write(value: int) -> bool:
    """Write the theme value; True on success."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _VALUE, 0, winreg.REG_DWORD, value)
            return True
    except (OSError, ValueError):
        return False


def handle(text: str, ctx) -> Optional[CommandResult]:
    """Set or toggle the Windows app theme when asked; else None."""
    t = (text or "").strip()
    if t in _TOGGLE_WORDS:
        current = _read_current()
        if current is None:
            return CommandResult(True, "I couldn't change the theme: I couldn't read the current theme setting.")
        target, toggled = (_LIGHT if current == _DARK else _DARK), True
    elif t in _DARK_WORDS:
        target, toggled = _DARK, False
    elif t in _LIGHT_WORDS:
        target, toggled = _LIGHT, False
    else:
        return None

    current = _read_current()
    if current is None:
        current = _LIGHT  # missing value defaults to light (1)
    if current != target and not _write(target):
        return CommandResult(True, "I couldn't change the theme: the Windows theme registry value couldn't be written.")

    dark = (_read_current() or target) == _DARK
    if toggled:
        line = f"Theme toggled to {'dark' if dark else 'light'} mode."
    else:
        line = ("Dark mode is on — some apps may need a restart to update." if dark
                else "Light mode is on — some apps may need a restart.")
    try:
        ctx._notifier("Theme", "Dark mode on" if dark else "Light mode on")
    except Exception:
        pass
    return CommandResult(True, line)
