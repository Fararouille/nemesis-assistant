"""NEMESIS local command executor — instant, offline commands.

Parses a lower-cased command string and returns a CommandResult. Every
external capability (psutil, Pillow, requests) is import-guarded so the
module still works when those libraries are missing. run() never raises.
"""
from __future__ import annotations

import ctypes
import difflib
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from datetime import datetime
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import quote

from assistant.config import NOTES_FILE, SCREENSHOTS_DIR, AppConfig
from assistant.util import friendly_date, friendly_time, get_logger, now_local, parse_duration, safe_text

# ---------------------------------------------------------------------------
# Optional third-party imports — all guarded so the module keeps working.
# ---------------------------------------------------------------------------
try:
    import psutil
except ImportError:
    psutil = None

try:
    from PIL import ImageGrab
except ImportError:
    ImageGrab = None

try:
    import requests
except ImportError:
    requests = None

# Local music controller (pygame-backed). Import-guarded so the module still
# works when pygame is missing; the extension handles the primary path.
try:
    from assistant.music.player import controller as _music_controller, detect_library as _detect_library
except Exception:  # noqa: BLE001 - optional feature must not break commands
    _music_controller = None
    _detect_library = None

# Windows-only creation flag; fall back to 0 on other platforms.
_NO_WINDOW = 0
if hasattr(subprocess, "CREATE_NO_WINDOW"):
    _NO_WINDOW = subprocess.CREATE_NO_WINDOW

# Virtual-key codes for media / volume keys (Win32).
_VK_VOLUME_UP = 0xAF
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_MUTE = 0xAD
_VK_MEDIA_PLAY_PAUSE = 0xB3
_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_STOP = 0xB2


class CommandResult(NamedTuple):
    """Outcome of a command parse: handled + a short human-readable response."""

    handled: bool
    response: str
    action: str = ""


# Canonical app -> (aliases, candidate exe paths). Paths are tried first;
# then os.startfile(canonical) as an execution-alias / PATH fallback.
_APPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "chrome": (("chrome", "google chrome"), (
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    )),
    "edge": (("edge", "microsoft edge"), (
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    )),
    "firefox": (("firefox", "mozilla firefox"), (
        r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
        r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
    )),
    "notepad": (("notepad", "notepad app", "text editor"), (
        r"%SystemRoot%\System32\notepad.exe",
    )),
    "calculator": (("calculator", "calc"), (
        r"%SystemRoot%\System32\calc.exe",
    )),
    "paint": (("paint", "mspaint", "paint app"), (
        r"%SystemRoot%\System32\mspaint.exe",
    )),
    "cmd": (("cmd", "command prompt", "command line"), (
        r"%SystemRoot%\System32\cmd.exe",
    )),
    "powershell": (("powershell", "pwsh"), (
        r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe",
    )),
    "terminal": (("terminal", "windows terminal"), (
        r"%LocalAppData%\Microsoft\WindowsApps\wt.exe",
    )),
    "file explorer": (("file explorer", "explorer", "files"), (
        r"%SystemRoot%\explorer.exe",
    )),
    "task manager": (("task manager", "taskmgr"), (
        r"%SystemRoot%\System32\Taskmgr.exe",
    )),
    "settings": (("settings", "windows settings"), ()),
    "control panel": (("control panel", "control settings"), (
        r"%SystemRoot%\System32\control.exe",
    )),
    "vscode": (("vscode", "visual studio code", "code editor"), (
        r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
        r"%ProgramFiles%\Microsoft VS Code\Code.exe",
    )),
    "spotify": (("spotify", "spotify music"), ()),
    "deezer": (("deezer", "deezer music"), ()),
    "steam": (("steam", "steam game"), (
        r"%ProgramFiles(x86)%\Steam\steam.exe",
    )),
    "discord": (("discord", "discord chat"), (
        r"%LocalAppData%\Discord\Discord.exe",
    )),
    "whatsapp": (("whatsapp", "whats app"), ()),
    "telegram": (("telegram", "telegram desktop"), (
        r"%LocalAppData%\Telegram Desktop\Telegram.exe",
    )),
    "zoom": (("zoom", "zoom meeting"), (
        r"%AppData%\Zoom\bin\Zoom.exe",
    )),
    "teams": (("teams", "microsoft teams"), (
        r"%LocalAppData%\Microsoft\Teams\current\Teams.exe",
    )),
    "slack": (("slack", "slack chat"), (
        r"%LocalAppData%\slack\slack.exe",
    )),
    "outlook": (("outlook", "microsoft outlook", "mail"), (
        r"%ProgramFiles%\Microsoft Office\root\Office16\OUTLOOK.EXE",
        r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\OUTLOOK.EXE",
    )),
    "word": (("word", "microsoft word"), (
        r"%ProgramFiles%\Microsoft Office\root\Office16\WINWORD.EXE",
    )),
    "excel": (("excel", "microsoft excel"), (
        r"%ProgramFiles%\Microsoft Office\root\Office16\EXCEL.EXE",
    )),
    "powerpoint": (("powerpoint", "power point", "microsoft powerpoint"), (
        r"%ProgramFiles%\Microsoft Office\root\Office16\POWERPNT.EXE",
    )),
    "onenote": (("onenote", "one note"), (
        r"%ProgramFiles%\Microsoft Office\root\Office16\ONENOTE.EXE",
    )),
    "snipping tool": (("snipping tool", "snippingtool", "snipper"), (
        r"%LocalAppData%\Microsoft\WindowsApps\SnippingTool.exe",
    )),
    "camera": (("camera", "webcam"), ()),
    "photos": (("photos", "photo viewer"), ()),
    "music player": (("music player", "media player", "wmplayer"), (
        r"%ProgramFiles%\Windows Media Player\wmplayer.exe",
    )),
    "blender": (("blender", "blender 3d"), (
        r"%ProgramFiles%\Blender Foundation\Blender 4.6\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.5\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.4\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.3\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.2\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.1\blender.exe",
        r"%ProgramFiles%\Blender Foundation\Blender 4.0\blender.exe",
    )),
    "obs": (("obs", "obs studio", "obs studio"), (
        r"%ProgramFiles%\OBS Studio\bin\64bit\obs64.exe",
    )),
    "google": (("google",), ()),
    "youtube": (("youtube",), ()),
    "github": (("github",), ()),
}

# URI fallbacks for apps without a reliable exe path.
_APP_URIS: dict[str, str] = {
    "settings": "ms-settings:",
    "camera": "windows.camera:",
    "photos": "ms-photos:",
    "spotify": "spotify:",
    "deezer": "deezer:",
    "whatsapp": "whatsapp:",
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
}

# Shell folder shortcuts (Windows known folders).
_FOLDERS: dict[str, str] = {
    "downloads": "shell:Downloads",
    "documents": "shell:Personal",
    "desktop": "shell:Desktop",
    "music": "shell:MyMusic",
    "pictures": "shell:MyPictures",
    "videos": "shell:MyVideos",
}

_GREETINGS = ("hi", "hello", "hey", "yo", "howdy", "hiya", "heya")

# Leading conversational filler stripped before command parsing, so voice
# input like "can you open chrome" behaves exactly like "open chrome".
# Longest-first so "can you please" wins over "can you".
_PLEASANTRIES = (
    "do me a favor and", "do me a favour and",
    "can you please", "could you please", "would you please", "will you please",
    "please can you", "please could you", "please would you",
    "do you think you can",
    "can you", "could you", "would you", "will you",
    "can u please", "could u please", "can u", "could u",
    "do you know", "hey there", "hey", "yo", "okay", "ok", "please",
)

_GREETING_LINES = (
    "Good {period}! It's {time}. What can I do for you?",
    "Hey there — {time}. How can I help?",
    "Hello! Lovely {period}. What do you need?",
    "Hi! It's {time}. Ready when you are.",
)

_JOKES = (
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why did the developer go broke? Because they used up all their cache.",
    "Why don't programmers like nature? It has too many bugs.",
    "I told my computer I needed a break, and now it won't stop sending me vacation ads.",
    "Why was the computer cold? It left its Windows open.",
    "What do you call a ghost that uses Windows? A screensaver.",
)

# Quick-chip suggestions for the UI.
COMMAND_HINTS = [
    "play music",
    "can you open chrome",
    "take a note ...",
    "search ...",
    "set a timer for 5 minutes",
    "remind me in 30 minutes",
    "remind me to ...",
    "weather in london",
    "turn up the volume",
    "screenshot",
    "what is my ip",
    "tell me a joke",
    "battery",
    "learn mode on",
    "youtube lofi beats",
    "pomodoro",
    "lock my pc",
    "what can you do",
]


def _match(text: str, *keys: str, cutoff: float = 0.75) -> bool:
    """Phrase (>=5 chars) substring match, token-exact match, or fuzzy
    typo-style token match.

    Fuzzy matching is only applied to single-word keys against tokens of
    similar length (len diff <= 2) with a high similarity cutoff. This keeps
    it a typo corrector ('opne' -> 'open') instead of a false-positive
    generator ('me' vs 'mute', 'seconds' vs 'commands').
    """
    tokens = text.split()
    for key in keys:
        k = key.strip()
        if not k:
            continue
        if len(k) >= 5 and k in text:
            return True
        if any(tok == k for tok in tokens):
            return True
        # Short keys (<5 chars) match only token-exactly: 'mute' must not
        # fuzzy-match 'cute' in "search for cute cats".
        if " " in k or len(k) < 5:
            continue
        for tok in tokens:
            if abs(len(tok) - len(k)) > 2:
                continue
            if difflib.SequenceMatcher(None, tok, k).ratio() >= cutoff:
                return True
    return False


def _strip_prefixes(text: str, prefixes: tuple[str, ...]) -> str:
    """Remove the longest matching prefix (case-insensitive) from text."""
    low = text.lower()
    best = ""
    for prefix in prefixes:
        if low.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    if not best:
        return text
    return text[len(best):].strip(" ,.:;!?")


def foreground_window() -> tuple[str, str]:
    """(process_name, window_title) of the foreground window via Win32;
    ("", "") when it can't be read. Read-only and safe to call anywhere."""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = ""
        if pid.value and psutil is not None:
            try:
                proc = psutil.Process(pid.value).name()
            except Exception:
                proc = ""
        return proc, title
    except (OSError, AttributeError):
        return "", ""


# Friendly display names for common process executables (lowercased).
APP_LABELS = {
    "code.exe": "VS Code",
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "windowsterminal.exe": "Terminal",
    "cmd.exe": "Command Prompt",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "explorer.exe": "File Explorer",
    "spotify.exe": "Spotify",
    "deezer.exe": "Deezer",
    "vlc.exe": "VLC",
    "mpv.exe": "MPV",
    "notepad.exe": "Notepad",
    "discord.exe": "Discord",
    "winword.exe": "Word",
    "excel.exe": "Excel",
    "powerpnt.exe": "PowerPoint",
    "outlook.exe": "Outlook",
    "steam.exe": "Steam",
    "python.exe": "Python",
    "slack.exe": "Slack",
    "teams.exe": "Teams",
    "zoom.exe": "Zoom",
    "obs64.exe": "OBS",
}


def app_label(proc: str, title: str) -> tuple[str, str]:
    """Friendly (app name, activity verb) for a foreground window.

    Turns raw ``("chrome.exe", "... - YouTube")`` into ``("Chrome", "watching")``
    so awareness replies and the brain's live-context line read naturally.
    Title keywords win over the process name (Spotify's window often shows the
    artist without the word "Spotify").
    """
    low = (title or "").lower()
    p = (proc or "").lower()
    friendly = APP_LABELS.get(p, proc) or "the app"
    if any(k in low for k in ("youtube", "netflix", "twitch", "hulu", "disney", "prime video",
                              "vimeo", "dailymotion", "streaming", "video player")) or p in ("vlc.exe", "mpv.exe"):
        return friendly, "watching"
    if any(k in low for k in ("spotify", "apple music", "soundcloud", "pandora", "itunes",
                              "yt music", "tidal", "deezer")) or p == "spotify.exe":
        return friendly, "listening to"
    if any(k in low for k in ("steam", "epic games", "minecraft", "valorant", "overwatch",
                              "league of legends", "counter-strike", "fortnite", "elden ring",
                              "cyberpunk", "roblox", "gta")) or p == "steam.exe":
        return friendly, "playing"
    if any(k in low for k in ("visual studio", "studio", "terminal", "command prompt", "powershell",
                              "python", "editor", "jetbrains", "intellij", "pycharm", "project",
                              "github", "git")) or p in ("code.exe", "python.exe"):
        return friendly, "coding in"
    if any(k in low for k in ("word", "docs", "document", "sheet", "slide", "notion", "onenote",
                              "writing")) or p in ("winword.exe", "excel.exe", "powerpnt.exe"):
        return friendly, "writing in"
    if p in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"):
        return friendly, "browsing"
    return friendly, "in"


def _fmt_duration(total: int) -> str:
    """Format seconds as a friendly duration like '1 hour 30 minutes'."""
    hours, rem = divmod(int(total), 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if seconds and not parts:
        parts.append(f"{seconds} second{'s' if seconds != 1 else ''}")
    return " ".join(parts) or f"{int(total)} seconds"


class CommandExecutor:
    """Parses and executes instant local commands."""

    def __init__(
        self,
        cfg: "AppConfig",
        memory: "Any",
        notifier: Optional[Callable[[str, str], None]] = None,
        logger: Optional[Any] = None,
        clipboard: Optional[Any] = None,
    ):
        self._cfg = cfg
        self._memory = memory
        self._notifier = notifier
        self._logger = logger or get_logger("core.commands")
        self._clipboard = clipboard
        self._greet_idx = 0
        self._joke_idx = 0
        self._pomo_lock = threading.Lock()
        self._pomo_event: Optional[threading.Event] = None
        # (action, shutdown_flag, verb, deadline) armed by _cmd_power and only
        # executed after an explicit spoken confirmation ("yes"/"confirm").
        self._pending_power: Optional[tuple] = None

    # ------------------------------------------------------------- dispatch
    def run(self, text: str) -> CommandResult:
        """Parse `text` and run the matching command. Never raises."""
        t = self._normalize(text)
        if not t:
            return CommandResult(handled=False, response="")
        handlers = (
            self._cmd_extensions,
            self._cmd_cancel_shutdown,
            self._cmd_help,
            self._cmd_greeting,
            self._cmd_time_date,
            self._cmd_learn_mode,
            self._cmd_notes,
            self._cmd_timer,
            self._cmd_pomodoro,
            self._cmd_media,
            self._cmd_volume,
            self._cmd_weather,
            self._cmd_screenshot,
            self._cmd_lock,
            self._cmd_awareness,
            self._cmd_system,
            self._cmd_clipboard,
            self._cmd_battery,
            self._cmd_ip,
            self._cmd_copy,
            self._cmd_search,
            self._cmd_youtube_search,
            self._cmd_joke,
            self._cmd_open,
            self._cmd_power,
        )
        for handler in handlers:
            # A crash in one handler must not kill the whole dispatch.
            try:
                result = handler(t)
            except Exception as exc:  # boundary guard; never let run() raise
                self._logger.error(
                    "command handler %s failed: %s", handler.__name__, exc, exc_info=True
                )
                result = None
            if result is not None:
                return result
        return CommandResult(handled=False, response="")

    def _cmd_extensions(self, t: str) -> Optional[CommandResult]:
        """First-dibs dispatch to feature extensions (see core/extensions/)."""
        from assistant.core.extensions import dispatch_extensions

        return dispatch_extensions(t, self)

    def _normalize(self, text: str) -> str:
        t = safe_text(text or "").strip().lower()
        changed = True
        while changed:
            changed = False
            stripped = re.sub(r"^(hey\s+)?nemesis[\s,!:.]*", "", t)
            if stripped != t:
                t, changed = stripped.strip(" ,.:;!?"), True
            if changed:
                continue
            for p in _PLEASANTRIES:
                if t == p or t.startswith(p + " "):
                    t = t[len(p):].strip(" ,.:;!?")
                    changed = True
                    break
        return t.strip(" .,!?")

    # ----------------------------------------------------------------- help
    def command_list(self) -> list[dict]:
        """Command catalogue for the help screen / settings panel."""
        return [
            {"name": "help", "description": "Show what I can do", "example": "help"},
            {"name": "open app", "description": "Open a Windows app, folder, or URL", "example": "open chrome"},
            {"name": "search", "description": "Search Google", "example": "search python tutorial"},
            {"name": "youtube", "description": "Search YouTube", "example": "youtube lofi beats"},
            {"name": "play music", "description": "Play, pause, skip, or stop music", "example": "play music"},
            {"name": "volume", "description": "Control system volume", "example": "volume up"},
            {"name": "weather", "description": "Current weather anywhere", "example": "weather in london"},
            {"name": "timer", "description": "Set a countdown timer", "example": "set a timer for 5 minutes"},
            {"name": "reminder", "description": "Remind you later", "example": "remind me in 30 minutes"},
            {"name": "pomodoro", "description": "25-minute focus with 5-minute breaks", "example": "pomodoro"},
            {"name": "screenshot", "description": "Capture the screen", "example": "screenshot"},
            {"name": "notes", "description": "Take and read notes", "example": "take a note buy milk"},
            {"name": "copy", "description": "Copy text to the clipboard", "example": "copy hello world"},
            {"name": "battery", "description": "Check battery status", "example": "battery"},
            {"name": "ip", "description": "Your public IP address", "example": "what is my ip"},
            {"name": "lock", "description": "Lock your PC", "example": "lock my pc"},
            {"name": "shutdown", "description": "Shut down or restart", "example": "shutdown"},
            {"name": "joke", "description": "Tell a joke", "example": "tell me a joke"},
            {"name": "learn mode", "description": "Toggle memory learning", "example": "learn mode on"},
            {"name": "memory", "description": "Remember, forget, or recall facts", "example": "remember that I love coffee"},
        ]

    # -------------------------------------------------------------- helpers
    def _notify(self, title: str, message: str) -> None:
        if self._notifier is not None:
            try:
                self._notifier(title, message)
            except Exception as exc:  # UI callback boundary; never propagate
                self._logger.warning("notifier callback failed: %s", exc)
        else:
            self._logger.info("%s: %s", title, message)

    def _press_key(self, vk: int) -> None:
        try:
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        except (OSError, AttributeError) as exc:
            self._logger.warning("could not send key %s: %s", hex(vk), exc)

    def _press_key_n(self, vk: int, n: int = 1) -> None:
        for _ in range(max(1, n)):
            self._press_key(vk)
            time.sleep(0.03)

    def _startfile(self, target: str) -> bool:
        try:
            os.startfile(target)
            return True
        except OSError:
            return False

    def _open_browser(self, url: str) -> bool:
        try:
            webbrowser.open(url)
            return True
        except (OSError, webbrowser.Error):
            return False

    def _resolve_local_media(self, name: str) -> Optional[str]:
        """Resolve a spoken 'play <name>' to an existing local media file.

        Tries the name as spoken, plus a variant with a leading "my/the/a"
        stripped (so both "play my movie.mp4" and "play movie.mp4" find a
        file literally named "my movie.mp4"). Searches as given, then the
        user's Videos, Downloads, Desktop, Music, Documents and home
        folders. Returns the absolute path when a file exists, else None so
        the caller can fall back to a YouTube search.
        """
        name = name.strip().strip("\"'").strip()
        if not name:
            return None
        candidates = [name]
        lowered = name.lower()
        for prefix in ("my ", "the ", "a "):
            if lowered.startswith(prefix) and len(name) > len(prefix):
                stripped = name[len(prefix):].strip()
                if stripped:
                    candidates.append(stripped)
                break
        home = os.path.expanduser("~")
        roots = [os.getcwd(), home, os.path.join(home, "Videos"),
                 os.path.join(home, "Downloads"), os.path.join(home, "Desktop"),
                 os.path.join(home, "Music"), os.path.join(home, "Documents")]
        for cand in candidates:
            for root in roots:
                path = cand if os.path.isabs(cand) else os.path.join(root, cand)
                try:
                    if os.path.isfile(path):
                        return os.path.abspath(path)
                except OSError:
                    continue
        return None

    def _set_clipboard(self, text: str) -> bool:
        """Copy text via the Win32 clipboard API (no pyperclip dependency)."""
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            if not user32.OpenClipboard(0):
                return False
            try:
                user32.EmptyClipboard()
                data = text.encode("utf-16-le") + b"\x00\x00"
                h_mem = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
                if not h_mem:
                    return False
                ptr = kernel32.GlobalLock(h_mem)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(h_mem)
                return bool(user32.SetClipboardData(13, h_mem))  # CF_UNICODETEXT
            finally:
                user32.CloseClipboard()
        except (OSError, AttributeError):
            return False

    def _timer_done(self, label: str) -> None:
        self._notify("Timer", f"Timer done: {label}")

    def _pomodoro_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            if stop.wait(25 * 60):
                return
            self._notify("Pomodoro", "Focus session complete — take a 5 minute break!")
            if stop.wait(5 * 60):
                return
            self._notify("Pomodoro", "Break over — back to 25 minutes of focus!")

    # -------------------------------------------------------------- commands
    def _cmd_cancel_shutdown(self, t: str) -> Optional[CommandResult]:
        if not (_match(t, "cancel shutdown", "cancel the shutdown", "abort shutdown") or t in ("cancel", "cancel it")):
            return None
        self._pending_power = None
        try:
            subprocess.Popen(["shutdown", "/a"], creationflags=_NO_WINDOW)
        except (OSError, ValueError):
            return CommandResult(True, "I couldn't cancel the shutdown.")
        return CommandResult(True, "Shutdown cancelled — you're safe.", action="cancel_shutdown")

    def _cmd_help(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "help", "what can you do", "what do you do", "commands", "list of commands", "show commands",
                      "what are you able to do", "show me what you can do", "list your commands", "what can you do for me"):
            return None
        names = ", ".join(c["name"] for c in self.command_list())
        if len(names) > 165:
            names = names[:162] + "..."
        return CommandResult(True, f"I can: {names}. Say 'help' in the panel for details.", action="help")

    def _cmd_greeting(self, t: str) -> Optional[CommandResult]:
        if t.startswith(("no thanks", "no thank you")):
            return None
        if _match(t, "thanks", "thank you", "thank you so much", "thank you very much", "thx", "appreciate it", "thanks a lot"):
            return CommandResult(True, "You're welcome! Anything else?", action="thanks")
        first = t.split()[0] if t.split() else ""
        if first not in _GREETINGS and not t.startswith(
            ("good morning", "good afternoon", "good evening", "greetings", "what's up", "whats up", "how are you", "how's it going", "how is it going")
        ):
            return None
        hour = datetime.now().hour
        period = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
        now = friendly_time()
        line = _GREETING_LINES[self._greet_idx % len(_GREETING_LINES)]
        self._greet_idx += 1
        return CommandResult(True, line.format(period=period, time=now), action="greeting")

    def _cmd_time_date(self, t: str) -> Optional[CommandResult]:
        tokens = t.split()
        if "time" in tokens or _match(t, "what time", "what's the time"):
            return CommandResult(True, f"It's {friendly_time()}.", action="time")
        if "date" in tokens or _match(t, "today's date", "what day is it", "what's today", "what day"):
            return CommandResult(True, f"Today is {friendly_date()}.", action="date")
        return None

    def _cmd_learn_mode(self, t: str) -> Optional[CommandResult]:
        if _match(t, "forget everything", "clear your memory", "erase your memory", "wipe your memory"):
            if not self._memory.learn_mode:
                return CommandResult(True, "Learn mode is off, so there's nothing to clear — say 'learn mode on' to start remembering again.")
            self._memory.clear()
            return CommandResult(True, "Memory cleared — I've forgotten everything.", action="memory_clear")
        if _match(t, "learn mode off", "turn learning off", "stop learning"):
            self._memory.set_learn_mode(False)
            return CommandResult(True, "Learn mode is off — I won't remember new things unless you ask.", action="learn_off")
        if _match(t, "learn mode on", "turn learning on", "start learning"):
            self._memory.set_learn_mode(True)
            return CommandResult(True, "Learn mode is on — I'll remember what you tell me.", action="learn_on")
        for prefix in ("remember that", "learn that", "don't forget", "do not forget", "please remember that"):
            if t.startswith(prefix):
                fact = t[len(prefix):].strip(" ,.:;!?")
                if not fact:
                    return CommandResult(True, "What should I remember?")
                rec = self._memory.remember(fact)
                category = rec.get("category", "other")
                return CommandResult(True, f"Got it — {category}: {fact}", action="remember")
        if _match(t, "forget"):
            rest = _strip_prefixes(t, ("forget that", "forget about", "forget"))
            removed = self._memory.forget(rest) if rest else 0
            if removed:
                return CommandResult(True, f"Forgot {removed} thing{'s' if removed != 1 else ''}.", action="forget")
            return CommandResult(True, "I don't remember anything matching that.")
        if _match(t, "what do you know about me", "what do you remember", "what do you know", "tell me what you know"):
            recs = self._memory.recall(limit=10)
            if not recs:
                return CommandResult(True, "I don't know anything about you yet — I'm a blank slate. Say 'remember that' and tell me something.")
            summary = "; ".join(f"[{r.get('category', 'other')}] {r.get('fact', '')}" for r in recs)
            if len(summary) > 160:
                summary = summary[:157] + "..."
            return CommandResult(True, f"I remember {self._memory.count()} things: {summary}", action="recall")
        return None

    def _cmd_notes(self, t: str) -> Optional[CommandResult]:
        if _match(t, "take a note", "write down", "make a note", "add a note", "remember to", "note down", "jot down",
                  "remind me to"):
            rest = _strip_prefixes(t, ("take a note", "write down", "make a note", "add a note", "remember to",
                                       "note down", "jot down", "remind me to"))
            if not rest:
                return CommandResult(True, "What should I note down?")
            is_reminder = any(t.startswith(p) for p in ("remind me to",))
            line = f"{now_local().strftime('%Y-%m-%d %H:%M')} | {'Reminder: ' if is_reminder else ''}{rest}"
            try:
                NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
                with NOTES_FILE.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                return CommandResult(True, "I couldn't write to the notes file.")
            if is_reminder:
                return CommandResult(True, f"Reminder noted: {rest}. For a timed one, say 'remind me in 10 minutes to {rest}'.", action="note")
            return CommandResult(True, f"Noted: {rest}", action="note")
        if _match(t, "read my notes", "show my notes", "what are my notes", "my notes"):
            try:
                if not NOTES_FILE.exists():
                    return CommandResult(True, "You don't have any notes yet — say 'take a note' to add one.")
                lines = NOTES_FILE.read_text(encoding="utf-8").splitlines()
            except OSError:
                return CommandResult(True, "I couldn't read your notes file.")
            recent = [l for l in lines if l.strip()][-8:]
            if not recent:
                return CommandResult(True, "You don't have any notes yet.")
            shown = [l[:60] for l in recent]
            return CommandResult(True, "Recent notes: " + " ; ".join(shown), action="notes")
        return None

    def _cmd_timer(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "set a timer", "set timer", "timer for", "remind me in", "set a reminder", "reminder in",
                      "countdown", "count down", "start a countdown"):
            return None
        rest = _strip_prefixes(t, ("set a timer for", "set a timer", "set timer for", "set timer", "timer for",
                                   "remind me in", "set a reminder for", "set a reminder", "reminder in",
                                   "start a countdown for", "start a countdown", "countdown for", "countdown",
                                   "count down from", "count down"))
        seconds = parse_duration(rest)
        if seconds is None:
            return CommandResult(True, "I couldn't figure out that duration — try something like '5 minutes' or '2 hours'.")
        label = _fmt_duration(seconds)
        # "remind me in 30 minutes to stretch" -> keep the task as the label.
        m = re.search(r"\bto\s+(.+)$", rest)
        if m and m.group(1).strip():
            label = f"{label} — {m.group(1).strip()}"
        timer = threading.Timer(seconds, self._timer_done, args=(label,))
        timer.daemon = True
        timer.start()
        return CommandResult(True, f"Timer set for {label}.", action=f"timer:{seconds}")

    def _cmd_pomodoro(self, t: str) -> Optional[CommandResult]:
        if _match(t, "stop focus", "stop pomodoro", "cancel pomodoro", "end focus"):
            with self._pomo_lock:
                ev = self._pomo_event
                self._pomo_event = None
            if ev is not None:
                ev.set()
                return CommandResult(True, "Focus session stopped.", action="pomodoro_stop")
            return CommandResult(True, "No focus session is running.")
        if _match(t, "pomodoro", "start focus", "focus session", "start pomodoro", "start focus session"):
            with self._pomo_lock:
                if self._pomo_event is not None:
                    return CommandResult(True, "A focus session is already running — say 'stop focus' to end it.")
                ev = threading.Event()
                self._pomo_event = ev
            threading.Thread(target=self._pomodoro_loop, args=(ev,), daemon=True).start()
            return CommandResult(True, "Pomodoro started — 25 minutes of focus, then a 5 minute break.", action="pomodoro_start")
        return None

    def _cmd_media(self, t: str) -> Optional[CommandResult]:
        if t.startswith("play "):
            rest = t[5:].strip()
            if not rest:
                return CommandResult(True, "What should I play?")
            if _match(rest, "next song", "next track", "next", "skip",
                      "next video", "next episode", "change the video", "change video",
                      "switch the video", "switch video", "skip this video", "skip the video"):
                self._press_key(_VK_MEDIA_NEXT_TRACK)
                word = "video" if "video" in rest else "song"
                return CommandResult(True, f"Skipping to the next {word}.", action="media_next")
            if _match(rest, "previous song", "previous track", "previous", "go back",
                      "previous video", "go back a video", "back to the previous video"):
                self._press_key(_VK_MEDIA_PREV_TRACK)
                word = "video" if "video" in rest else "song"
                return CommandResult(True, f"Going back to the previous {word}.", action="media_prev")
            if "on youtube" in rest or rest.endswith("youtube"):
                song = rest.replace("on youtube", "").replace("youtube", "").strip()
                self._open_browser(f"https://www.youtube.com/results?search_query={quote(song)}")
                return CommandResult(True, f"Playing {song} on YouTube.", action=f"youtube:{song}")
            if _match(rest, "resume", "resume music"):
                self._press_key(_VK_MEDIA_PLAY_PAUSE)
                return CommandResult(True, "Resuming music.", action="media_resume")
            if _match(rest, "spotify"):
                ok = self._startfile("spotify") or self._open_browser("spotify:")
                return CommandResult(True, "Opening Spotify." if ok else "I couldn't start Spotify — is it installed?", action="spotify")
            if _match(rest, "music", "deezer", "playlist"):
                # Prefer the local music player when a library exists.
                if _music_controller is not None and _music_controller.ensure_ready():
                    library = _detect_library() if _detect_library is not None else []
                    if library:
                        _music_controller.play_playlist(library)
                        return CommandResult(True, "Playing your local music.", action="music:play")
                ok = self._startfile("deezer") or self._open_browser("deezer:")
                return CommandResult(True, "Playing music on Deezer." if ok else "I couldn't start Deezer — is it installed?", action="deezer")
            # A real local file wins over the generic video aliases below, so
            # "play my summer video.mp4" opens the file, not YouTube.
            local = self._resolve_local_media(rest)
            if local is not None:
                ok = self._startfile(local)
                name = os.path.basename(local)
                if ok:
                    return CommandResult(True, f"Playing {name}.", action=f"open:{local}")
                return CommandResult(True, f"I couldn't open {name}.", action=f"open:{local}")
            if _match(rest, "a video", "the video", "this video", "some video", "my videos", "video"):
                self._open_browser("https://www.youtube.com/")
                return CommandResult(True, "Opening YouTube — say 'play <name> on youtube' for something specific.", action="youtube")
            self._open_browser(f"https://www.youtube.com/results?search_query={quote(rest)}")
            return CommandResult(True, f"Playing {rest} on YouTube.", action=f"youtube:{rest}")
        if t.startswith("pause"):
            self._press_key(_VK_MEDIA_PLAY_PAUSE)
            return CommandResult(True, "Paused.", action="media_pause")
        if _match(t, "resume music", "resume the music", "resume playing", "continue music", "continue playing",
                  "keep playing", "unpause", "resume", "resume the video", "resume video", "play the video",
                  "continue the video", "keep playing the video"):
            self._press_key(_VK_MEDIA_PLAY_PAUSE)
            return CommandResult(True, "Resuming playback.", action="media_resume")
        if _match(t, "stop music", "stop the music", "stop playing", "stop the video", "stop video"):
            self._press_key(_VK_MEDIA_STOP)
            return CommandResult(True, "Stopping playback.", action="media_stop")
        if _match(t, "next song", "next track", "skip song", "skip track", "skip this song", "skip this track",
                  "go to the next song", "go to next song",
                  "next video", "next episode", "change the video", "change video", "switch the video",
                  "switch video", "skip this video", "skip the video"):
            self._press_key(_VK_MEDIA_NEXT_TRACK)
            word = "video" if "video" in t else "song"
            return CommandResult(True, f"Skipping to the next {word}.", action="media_next")
        if _match(t, "previous song", "previous track", "prev song", "go back a song", "go back to the previous song",
                  "previous video", "prev video", "go back a video", "back to the previous video"):
            self._press_key(_VK_MEDIA_PREV_TRACK)
            word = "video" if "video" in t else "song"
            return CommandResult(True, f"Going back to the previous {word}.", action="media_prev")
        return None

    def _cmd_volume(self, t: str) -> Optional[CommandResult]:
        if _match(t, "volume up", "louder", "increase volume", "turn it up", "turn up the volume", "turn the volume up",
                  "raise the volume", "crank it up", "crank the volume"):
            self._press_key(_VK_VOLUME_UP)
            return CommandResult(True, "Volume up.", action="volume_up")
        if _match(t, "volume down", "quieter", "decrease volume", "lower volume", "turn it down", "turn down the volume",
                  "turn the volume down", "lower the volume"):
            self._press_key(_VK_VOLUME_DOWN)
            return CommandResult(True, "Volume down.", action="volume_down")
        if _match(t, "max volume", "maximum volume", "full volume", "crank it to max", "volume to the max"):
            self._press_key_n(_VK_VOLUME_UP, 8)
            return CommandResult(True, "Volume all the way up.", action="volume_max")
        if _match(t, "min volume", "minimum volume", "volume to zero", "mute everything"):
            self._press_key_n(_VK_VOLUME_DOWN, 8)
            return CommandResult(True, "Volume all the way down.", action="volume_min")
        if _match(t, "mute", "volume mute", "unmute", "silence", "mute the volume", "mute sound", "turn off sound"):
            self._press_key(_VK_VOLUME_MUTE)
            return CommandResult(True, "Toggling mute.", action="volume_mute")
        return None

    def _cmd_weather(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "weather", "forecast", "temperature outside", "raining", "temperature",
                      "weather report", "weather today", "how's the weather", "how is the weather", "forecast for"):
            return None
        if requests is None:
            return CommandResult(True, "Weather needs the 'requests' library, which isn't installed.")
        city = _strip_prefixes(t, ("what's the weather in", "whats the weather in", "what is the weather in", "the weather in", "weather in", "weather for", "weather at", "weather"))
        city = city.strip(" ?.!")
        url = f"https://wttr.in/{quote(city)}?format=%C+%t+%w+%h"
        try:
            resp = requests.get(url, timeout=8)
            resp.raise_for_status()
        except (requests.RequestException, OSError):
            return CommandResult(True, "Sorry, I can't reach the weather service right now.")
        text = resp.text.strip()
        parts = text.split()
        temp_i = next((i for i, p in enumerate(parts) if "°" in p), -1)
        if temp_i < 0 or len(parts) < temp_i + 2:
            return CommandResult(True, f"Weather: {text}")
        desc = " ".join(parts[:temp_i]) or "Current conditions"
        temp = parts[temp_i]
        humidity = parts[-1]
        wind = " ".join(parts[temp_i + 1:-1])
        return CommandResult(True, f"{desc}, {temp}, wind {wind}, humidity {humidity}", action="weather")

    def _cmd_screenshot(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "screenshot", "capture screen", "take a screenshot", "screen capture"):
            return None
        if ImageGrab is None:
            return CommandResult(True, "Screenshot support isn't installed — Pillow is missing.")
        try:
            SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
            path = SCREENSHOTS_DIR / f"nemesis_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            ImageGrab.grab().save(path)
        except (OSError, ImportError):
            return CommandResult(True, "I couldn't take a screenshot right now.")
        return CommandResult(True, f"Screenshot saved to {path}.", action=f"screenshot:{path}")

    def _cmd_lock(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "lock my pc", "lock screen", "lock the screen", "lock my computer", "lock the pc",
                      "lock my laptop", "lock pc", "lock the computer", "lock my screen", "lock computer"):
            return None
        try:
            ctypes.windll.user32.LockWorkStation()
        except (OSError, AttributeError):
            return CommandResult(True, "I couldn't lock the screen right now.")
        return CommandResult(True, "Locking your PC.", action="lock")

    def _cmd_awareness(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "what am i doing", "what am i looking at", "what am i on", "what app am i in",
                      "what window am i in", "what's on my screen", "what is on my screen",
                      "where am i", "what am i working on", "what am i watching"):
            return None
        proc, title = foreground_window()
        if not proc:
            return CommandResult(True, "I can't see what you're doing right now.", action="awareness")
        friendly, verb = app_label(proc, title)
        shown = title[:40] if title else "the window"
        return CommandResult(True, f"You're {verb} {friendly} — {shown}.", action="awareness")

    def _cmd_system(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "cpu usage", "how's my cpu", "how is my cpu", "what's my cpu", "how much cpu",
                      "ram usage", "how much ram", "memory usage", "how much memory",
                      "disk usage", "disk space", "how much disk", "storage", "storage space",
                      "how much storage", "system status", "system usage", "system monitor",
                      "how's the system", "how is the system", "performance"):
            return None
        if psutil is None:
            return CommandResult(True, "System stats need the 'psutil' library, which isn't installed.")
        parts: list[str] = []
        try:
            parts.append(f"CPU at {int(psutil.cpu_percent(interval=0.2))}%")
        except (AttributeError, OSError):
            pass
        try:
            mem = psutil.virtual_memory()
            parts.append(f"RAM at {int(mem.percent)}%")
        except (AttributeError, OSError):
            pass
        try:
            disk = psutil.disk_usage(os.path.abspath(os.sep))
            parts.append(f"disk {int(disk.percent)}% full")
        except (AttributeError, OSError):
            pass
        if not parts:
            return CommandResult(True, "I couldn't read the system stats right now.")
        return CommandResult(True, "System status — " + ", ".join(parts) + ".", action="system")

    def _cmd_battery(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "battery", "battery status", "battery level", "charge level", "how much battery"):
            return None
        if psutil is None:
            return CommandResult(True, "Battery status needs the 'psutil' library, which isn't installed.")
        try:
            batt = psutil.sensors_battery()
        except (AttributeError, NotImplementedError, OSError):
            return CommandResult(True, "I couldn't read the battery right now.")
        if batt is None:
            return CommandResult(True, "I couldn't find a battery on this machine.")
        state = "plugged in" if batt.power_plugged else "on battery"
        return CommandResult(True, f"Battery at {int(batt.percent)}%, {state}.", action="battery")

    def _cmd_ip(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "my ip", "ip address", "public ip", "what's my ip", "what is my ip"):
            return None
        if requests is None:
            return CommandResult(True, "That needs the 'requests' library, which isn't installed.")
        try:
            resp = requests.get("https://api.ipify.org", timeout=6)
            resp.raise_for_status()
            ip = resp.text.strip()
        except (requests.RequestException, OSError):
            return CommandResult(True, "I couldn't look up your IP right now.")
        return CommandResult(True, f"Your public IP is {ip}.", action="ip")

    def _cmd_clipboard(self, t: str) -> Optional[CommandResult]:
        if _match(t, "clear clipboard history", "clear clipboard", "erase clipboard history"):
            if self._clipboard is not None:
                self._clipboard.clear()
                return CommandResult(True, "Clipboard history cleared.", action="clipboard_clear")
            return CommandResult(True, "Clipboard history isn't enabled.", action="clipboard_clear")
        if not _match(t, "what did i copy", "what did i just copy", "copy history", "clipboard history",
                      "what's on my clipboard", "what is on my clipboard", "show clipboard history",
                      "show me my clipboard", "my clipboard"):
            return None
        if self._clipboard is None:
            return CommandResult(True, "Clipboard history isn't enabled.")
        if _match(t, "what's on my clipboard", "what is on my clipboard", "show me my clipboard"):
            text = self._clipboard.current()
            if text:
                return CommandResult(True, f"Your clipboard has: {' '.join(text.split())[:80]}", action="clipboard")
            return CommandResult(True, "Your clipboard is empty right now.", action="clipboard")
        entries = self._clipboard.recent(5)
        if not entries:
            return CommandResult(True, "You haven't copied anything yet — copy some text and ask me again.", action="clipboard")
        lines = []
        for e in entries:
            snippet = " ".join(str(e.get("text", "")).split())[:50]
            lines.append(f"{e.get('ts', '')}: {snippet}" if e.get("ts") else snippet)
        body = " ; ".join(lines)
        if len(body) > 220:
            body = body[:217] + "..."
        return CommandResult(True, f"Here's what you've copied: {body}", action="clipboard")

    def _cmd_copy(self, t: str) -> Optional[CommandResult]:
        if not t.startswith("copy "):
            return None
        text = t[5:].strip()
        if not text:
            return CommandResult(True, "What should I copy?")
        if self._set_clipboard(text):
            return CommandResult(True, f"Copied: {text}", action=f"copy:{text}")
        return CommandResult(True, "I couldn't copy to the clipboard.")

    def _cmd_search(self, t: str) -> Optional[CommandResult]:
        if t.startswith(("open ", "launch ")):
            return None
        if not _match(t, "search", "google it", "look up"):
            return None
        rest = _strip_prefixes(t, ("search for", "search", "google", "look up"))
        if not rest:
            return CommandResult(True, "What should I search for?")
        self._open_browser(f"https://www.google.com/search?q={quote(rest)}")
        return CommandResult(True, f"Searching Google for {rest}.", action=f"search:{rest}")

    def _cmd_youtube_search(self, t: str) -> Optional[CommandResult]:
        if t.startswith("youtube ") and not t.startswith("open"):
            query = t[len("youtube"):].strip()
            if not query:
                return None
            self._open_browser(f"https://www.youtube.com/results?search_query={quote(query)}")
            return CommandResult(True, f"Searching YouTube for {query}.", action=f"youtube:{query}")
        return None

    def _cmd_joke(self, t: str) -> Optional[CommandResult]:
        if not _match(t, "joke", "make me laugh"):
            return None
        joke = _JOKES[self._joke_idx % len(_JOKES)]
        self._joke_idx += 1
        return CommandResult(True, joke, action="joke")

    def _cmd_open(self, t: str) -> Optional[CommandResult]:
        first = t.split()[0] if t.split() else ""
        if first not in ("open", "launch", "start", "show", "run"):
            return None
        rest = t[len(first):].strip(" ,.!?")
        if not rest:
            return CommandResult(True, "What should I open?")
        if _match(rest, "joblooker", "job search", "job application", "job board", "job finder", "jobs board"):
            script = Path(__file__).resolve().parent.parent.parent / "joblooker_launcher.py"
            try:
                subprocess.Popen([sys.executable, str(script)], creationflags=_NO_WINDOW)
            except OSError as exc:
                return CommandResult(True, f"I couldn't launch JobLooker: {exc}", action="open:joblooker")
            return CommandResult(True, "Opening JobLooker — the job search app will load in your browser.", action="open:joblooker")
        for name, shell in _FOLDERS.items():
            if _match(rest, name):
                if self._startfile(shell):
                    return CommandResult(True, f"Opening {name}.", action=f"open:{name}")
                return CommandResult(True, "I couldn't open that folder.")
        app = self._find_app(rest)
        if app:
            if self._launch_app(app):
                return CommandResult(True, f"Opening {app}.", action=f"open:{app}")
            return CommandResult(True, f"I couldn't launch {app} — is it installed?", action=f"open:{app}")
        if self._startfile(rest):
            return CommandResult(True, f"Opening {rest}.", action=f"open:{rest}")
        return CommandResult(True, f"I don't recognize '{rest}' — try 'open chrome' or a file path.")

    def _cmd_power(self, t: str) -> Optional[CommandResult]:
        is_restart = _match(t, "restart", "reboot")
        is_shutdown = _match(t, "shutdown", "shut down", "shut the computer down", "turn off the pc",
                             "turn off my computer", "power off", "turn off the computer", "turn off this computer",
                             "turn the computer off", "power down", "switch off")
        # A new power request always (re-)arms the pending confirmation.
        if is_restart or is_shutdown:
            flag = "/r" if is_restart else "/s"
            verb = "restarting" if is_restart else "shutting down"
            action = "restart" if is_restart else "shutdown"
            if self._cfg.confirm_dangerous:
                self._pending_power = (action, flag, verb, time.time() + 60.0)
                return CommandResult(
                    True,
                    f"{'Restart' if is_restart else 'Shut down'} the computer? Say 'yes' to confirm, or 'cancel' to abort.",
                    action=f"power_confirm:{action}",
                )
            try:
                subprocess.Popen(["shutdown", flag, "/t", "0"], creationflags=_NO_WINDOW)
            except (OSError, ValueError):
                return CommandResult(True, f"I couldn't start {verb}.")
            return CommandResult(True, f"{verb.capitalize()} now. Goodbye!", action=action)
        # No new power request — handle confirmation of a pending action.
        pending = self._pending_power
        if pending is None:
            return None
        action, flag, verb, armed_at = pending
        if time.time() > armed_at + 60.0:
            self._pending_power = None
            return None
        fresh = time.time() <= armed_at + 15.0
        explicit = _match(t, "yes shut down", "yes restart", "yes do it", "yes please",
                          "yes go ahead", "please do", "confirmed")
        quick = _match(t, "yes", "yeah", "yep", "ok", "okay", "sure", "do it", "go ahead", "confirm")
        if explicit or (quick and fresh):
            self._pending_power = None
            try:
                subprocess.Popen(["shutdown", flag, "/t", "10"], creationflags=_NO_WINDOW)
            except (OSError, ValueError):
                return CommandResult(True, f"I couldn't schedule the {verb}.")
            return CommandResult(True, f"I'll start {verb} in 10 seconds — say 'cancel shutdown' to abort.", action=action)
        if _match(t, "no", "nope", "no thanks", "no thank you", "no way", "cancel that",
                  "nevermind", "never mind", "forget it", "don't", "no don't"):
            self._pending_power = None
            return CommandResult(True, "OK — I won't touch the power. Anything else?", action="power_cancelled")
        # Unrelated utterance while armed: fall through so the brain can answer it.
        return None

    # ------------------------------------------------------------ app lookup
    def _find_app(self, text: str) -> Optional[str]:
        for canonical, (aliases, _paths) in _APPS.items():
            if _match(text, *aliases):
                return canonical
        return None

    def _launch_app(self, canonical: str) -> bool:
        _aliases, paths = _APPS[canonical]
        for raw in paths:
            expanded = os.path.expandvars(raw)
            if os.path.isfile(expanded) and self._startfile(expanded):
                return True
        if self._startfile(canonical):
            return True
        uri = _APP_URIS.get(canonical)
        if uri:
            return self._open_browser(uri)
        return False
