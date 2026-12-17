"""NEMESIS local music controller — real audio playback via pygame.

A single module-level ``controller`` singleton owns the pygame.mixer audio
device and a small playlist. It is import-safe, thread-safe, and every pygame
call is guarded so nothing ever raises. A background daemon thread polls the
music position and auto-advances to the next track when one finishes.

Metadata (title/artist) is parsed from filenames (``Artist - Title.ext``) and,
when available, from mutagen/tinytag — but neither is required; only stdlib +
pygame are used.
"""
from __future__ import annotations

import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Optional

from assistant.config import PROJECT_DIR
from assistant.util import get_logger

log = get_logger("music.player")

# Audio file extensions we consider "music".
AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac")

# Extra folders (under the user's home dir) to scan for music, plus the
# project's own Media folder is always included. The Media folder is where
# the media downloader saves tracks, so it never leaves the project.
MUSIC_DIRS = ("Music",)

# Poll interval (seconds) for the auto-advance background thread.
_POLL_INTERVAL = 0.5
# How far past the end (seconds) before we consider a track finished.
_END_EPSILON = 0.5


def _parse_filename(path: str) -> tuple[str, str]:
    """Best-effort (title, artist) from a filename.

    Handles ``Artist - Title.ext`` and ``Title.ext``. Falls back to the bare
    stem when nothing structured is found.
    """
    stem = Path(path).stem.strip()
    if not stem:
        return "Unknown", "Unknown"
    m = re.match(r"^\s*(.+?)\s*-\s*(.+?)\s*$", stem)
    if m:
        artist, title = m.group(1).strip(), m.group(2).strip()
        if artist and title:
            return title, artist
    return stem, "Unknown"


def _read_metadata(path: str) -> tuple[str, str]:
    """Return (title, artist) using mutagen/tinytag when installed.

    Both are optional; if neither is available we fall back to the filename.
    """
    try:
        import mutagen  # type: ignore
        from mutagen import File as MutagenFile  # type: ignore

        audio = MutagenFile(path, easy=True)
        if audio is not None:
            title = audio.get("title")
            artist = audio.get("artist")
            if title:
                title = title[0] if isinstance(title, list) else str(title)
            if artist:
                artist = artist[0] if isinstance(artist, list) else str(artist)
            if title:
                return str(title).strip() or _parse_filename(path)[0], \
                    (str(artist).strip() if artist else _parse_filename(path)[1])
    except Exception:
        pass
    try:
        import tinytag  # type: ignore
        from tinytag import TinyTag  # type: ignore

        tag = TinyTag.get(path)
        if tag is not None and tag.title:
            return str(tag.title).strip(), (str(tag.artist).strip() if tag.artist else "Unknown")
    except Exception:
        pass
    return _parse_filename(path)


def detect_library() -> list[str]:
    """Walk the user's Music folder + the project's Media folder for audio.

    Only these two folders are scanned so the library stays clean and curated
    (songs the user actually owns) instead of every audio file on the desktop.
    Returns a sorted list of absolute paths. Never raises.
    """
    found: set[str] = set()
    home = os.path.expanduser("~")
    roots = [PROJECT_DIR / "Media"]
    for name in MUSIC_DIRS:
        roots.append(os.path.join(home, name))
    for root in roots:
        try:
            for dirpath, _dirnames, filenames in os.walk(root):
                for fn in filenames:
                    if fn.lower().endswith(AUDIO_EXTS):
                        try:
                            found.add(os.path.abspath(os.path.join(dirpath, fn)))
                        except OSError:
                            continue
        except OSError:
            continue
    return sorted(found)


class _MusicController:
    """Thread-safe controller over pygame.mixer for local audio playback."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ready = False
        self._init_attempted = False
        self._playlist: list[str] = []
        self._index: Optional[int] = None
        self._current: Optional[str] = None
        self._current_duration: Optional[float] = None
        self._paused = False
        self._volume = 1.0
        self._shuffle = False
        self._stop_event = threading.Event()
        self._monitor: Optional[threading.Thread] = None

    # -- lifecycle ---------------------------------------------------------
    def ensure_ready(self) -> bool:
        """Initialize pygame.mixer once. Returns True when audio is usable."""
        with self._lock:
            if self._ready:
                return True
            if self._init_attempted:
                return False
            self._init_attempted = True
            try:
                import pygame
                pygame.mixer.init()
                self._ready = True
                self._start_monitor()
                log.info("pygame.mixer initialized")
            except Exception as exc:  # noqa: BLE001 - audio init can fail many ways
                log.warning("pygame.mixer init failed: %s", exc)
                self._ready = False
            return self._ready

    def quit(self) -> None:
        """Shut down the audio device and monitor thread (for clean exit)."""
        with self._lock:
            self._stop_event.set()
            try:
                import pygame
                pygame.mixer.quit()
            except Exception:
                pass
            self._ready = False
            self._init_attempted = True

    def _start_monitor(self) -> None:
        if self._monitor is not None and self._monitor.is_alive():
            return
        self._stop_event.clear()
        self._monitor = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor.start()

    def _monitor_loop(self) -> None:
        """Poll playback position; auto-advance when a track ends."""
        while not self._stop_event.is_set():
            try:
                if self._is_playing_locked():
                    pos = self._position_locked()
                    dur = self._duration_locked()
                    if dur is not None and pos is not None and dur > 0 and pos >= dur - _END_EPSILON:
                        self._advance_locked()
            except Exception:
                pass
            self._stop_event.wait(_POLL_INTERVAL)

    # -- internal helpers (call with self._lock held) ----------------------
    def _is_playing_locked(self) -> bool:
        if not self._ready or self._current is None:
            return False
        try:
            import pygame
            return bool(pygame.mixer.music.get_busy())
        except Exception:
            return False

    def _position_locked(self) -> Optional[float]:
        try:
            import pygame
            return float(pygame.mixer.music.get_pos()) / 1000.0
        except Exception:
            return None

    def _duration_locked(self) -> Optional[float]:
        if self._current is None:
            return None
        if self._current_duration is not None:
            return self._current_duration
        return self._duration_of(self._current) or None

    def _load_and_play_locked(self, path: str) -> None:
        """Load ``path`` into pygame and start playback (lock held)."""
        try:
            import pygame
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self._volume)
            pygame.mixer.music.play()
            self._current = path
            self._current_duration = self._duration_of(path)
            self._paused = False
        except Exception as exc:  # noqa: BLE001
            log.warning("failed to play %s: %s", path, exc)
            self._current = None
            self._current_duration = None

    @staticmethod
    def _duration_of(path: str) -> float:
        try:
            import pygame
            return float(pygame.mixer.Sound(path).get_length())
        except Exception:
            return 0.0

    def _advance_locked(self) -> None:
        """Move to the next track in the playlist (lock held)."""
        if not self._playlist:
            self._current = None
            return
        if self._shuffle:
            nxt = random.choice(self._playlist)
        else:
            if self._index is None:
                nxt = self._playlist[0]
            else:
                nxt_i = (self._index + 1) % len(self._playlist)
                nxt = self._playlist[nxt_i]
                self._index = nxt_i
        self._load_and_play_locked(nxt)

    # -- public API --------------------------------------------------------
    def play_file(self, path: str) -> None:
        """Set current, reset the playlist index, and play a single file."""
        if not self.ensure_ready():
            return
        with self._lock:
            self._playlist = [path]
            self._index = 0
            self._load_and_play_locked(path)

    def play_track(self, path: str) -> None:
        """Queue a single path onto the playlist and play it."""
        if not self.ensure_ready():
            return
        with self._lock:
            if path not in self._playlist:
                self._playlist.append(path)
            self._index = self._playlist.index(path)
            self._load_and_play_locked(path)

    def add_to_queue(self, path: str) -> None:
        """Append a path to the playlist without interrupting playback."""
        with self._lock:
            if path not in self._playlist:
                self._playlist.append(path)

    def play_playlist(self, paths: list[str], start_index: int = 0) -> None:
        """Load a list of absolute paths as the playlist and start at index."""
        if not self.ensure_ready():
            return
        with self._lock:
            self._playlist = [p for p in paths if p]
            if not self._playlist:
                self._current = None
                self._current_duration = None
                return
            self._index = max(0, min(start_index, len(self._playlist) - 1))
            self._load_and_play_locked(self._playlist[self._index])

    def play_music(self) -> None:
        """Shuffle/play the detected local music library."""
        if not self.ensure_ready():
            return
        library = detect_library()
        if not library:
            log.info("no local music found")
            return
        with self._lock:
            self._playlist = library
            self._index = random.randrange(len(library)) if self._shuffle else 0
            self._load_and_play_locked(self._playlist[self._index])

    def pause(self) -> None:
        if not self.ensure_ready():
            return
        with self._lock:
            if self._current is None:
                return
            try:
                import pygame
                pygame.mixer.music.pause()
                self._paused = True
            except Exception:
                pass

    def resume(self) -> None:
        if not self.ensure_ready():
            return
        with self._lock:
            if self._current is None:
                return
            try:
                import pygame
                pygame.mixer.music.unpause()
                self._paused = False
            except Exception:
                pass

    def toggle(self) -> None:
        if self._paused:
            self.resume()
        else:
            self.pause()

    def next_track(self) -> None:
        if not self.ensure_ready():
            return
        with self._lock:
            self._advance_locked()

    def previous_track(self) -> None:
        if not self.ensure_ready():
            return
        with self._lock:
            if not self._playlist:
                return
            if self._index is None:
                self._index = 0
            else:
                self._index = (self._index - 1) % len(self._playlist)
            self._load_and_play_locked(self._playlist[self._index])

    def stop(self) -> None:
        if not self.ensure_ready():
            return
        with self._lock:
            try:
                import pygame
                pygame.mixer.music.stop()
            except Exception:
                pass
            self._current = None
            self._current_duration = None
            self._paused = False

    def set_volume(self, frac: float) -> None:
        """Set volume in [0.0, 1.0]."""
        frac = max(0.0, min(1.0, float(frac)))
        with self._lock:
            self._volume = frac
            if self._ready:
                try:
                    import pygame
                    pygame.mixer.music.set_volume(frac)
                except Exception:
                    pass

    def seek(self, seconds: float) -> None:
        """Best-effort seek. pygame can restart at an offset for mp3; if that
        proves unreliable this is a graceful no-op."""
        if not self.ensure_ready():
            return
        with self._lock:
            if self._current is None:
                return
            try:
                import pygame
                pygame.mixer.music.play(start=max(0.0, float(seconds)))
                self._paused = False
            except Exception:
                pass

    def now_playing(self) -> dict:
        """Snapshot of playback state for UI polling."""
        with self._lock:
            path = self._current
            title, artist = ("", "")
            if path:
                title, artist = _read_metadata(path)
            pos = self._position_locked() if self._ready and path else 0.0
            dur = self._duration_locked() if self._ready and path else 0.0
            playing = self._is_playing_locked() if self._ready and path else False
            return {
                "title": title,
                "artist": artist,
                "album": "",
                "path": path or "",
                "position": pos or 0.0,
                "duration": dur or 0.0,
                "playing": playing,
                "volume": self._volume,
                "queue_length": len(self._playlist),
            }

    def is_playing(self) -> bool:
        with self._lock:
            return self._is_playing_locked()

    def current(self) -> Optional[str]:
        """Absolute path currently loaded, or None."""
        with self._lock:
            return self._current

    def shuffle_toggle(self) -> None:
        with self._lock:
            self._shuffle = not self._shuffle


# Single shared instance — import-safe and safe to call from any thread.
controller = _MusicController()
