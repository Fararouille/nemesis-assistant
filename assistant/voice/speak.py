"""NEMESIS voice: text-to-speech.

Contains :class:`TTS`, an asynchronous text-to-speech engine wrapper:

  'auto'  edge-tts (Microsoft neural voices) when importable AND pygame is
          importable AND a quick TCP check to speech.platform.bing.com:443
          succeeds; otherwise falls back to pyttsx3 (Windows SAPI5).
  'edge'  force edge-tts.
  'sapi'  force pyttsx3.

All third-party dependencies (edge-tts, pygame, pyttsx3) are optional: every
import is guarded so the module imports anywhere and each engine degrades to
"none" when its dependencies are missing.
"""
from __future__ import annotations

import asyncio
import re
import socket
import threading
import time
from pathlib import Path

from assistant.config import TMP_DIR, AppConfig
from assistant.util import clamp, get_logger, safe_text, strip_code_fences

# ---------------------------------------------------------------------------
# Optional third-party imports (all guarded — the module must import anywhere)
# ---------------------------------------------------------------------------
try:
    import edge_tts
except Exception:
    edge_tts = None

try:
    import pygame
except Exception:
    pygame = None

try:
    import pyttsx3
except Exception:
    pyttsx3 = None

# ---------------------------------------------------------------------------
# Shared pyttsx3 singleton (pyttsx3 is not thread-safe; serialize all use)
# ---------------------------------------------------------------------------
_sapi_lock = threading.Lock()
_sapi_engine = None


def _get_sapi_engine():
    """Return the module-level pyttsx3 ('sapi5') engine, or None."""
    global _sapi_engine
    if _sapi_engine is not None:
        return _sapi_engine
    if pyttsx3 is None:
        return None
    with _sapi_lock:
        if _sapi_engine is None:
            try:
                _sapi_engine = pyttsx3.init("sapi5")
            except Exception:
                _sapi_engine = None
    return _sapi_engine


def _clamp_rate(rate: float) -> float:
    """Constrain the tts_rate multiplier to the documented 0.5..2.0 range."""
    try:
        return clamp(float(rate), 0.5, 2.0)
    except (TypeError, ValueError):
        return 1.0


def _edge_rate_string(rate: float) -> str:
    """edge-tts rate string, e.g. 1.1 -> "+10%", 0.8 -> "-20%"."""
    percent = int(round((_clamp_rate(rate) - 1.0) * 100))
    return f"{percent:+d}%"


class TTS:
    """Text-to-speech. Async by default: speak() returns immediately.

    Engine 'auto' prefers edge-tts (Microsoft neural voices) when available
    and online, otherwise falls back to pyttsx3 on Windows SAPI5. If neither
    engine can run, the resolved engine is 'none' and speak() is a no-op.
    """

    _mixer_ready = False  # pygame.mixer is process-global; init once

    # TTS uses a dedicated mixer Channel(0), NOT pygame.mixer.music — the music
    # player owns that single stream, and sharing it would let TTS stop music.
    _tts_channel: object | None = None

    def __init__(self, cfg: AppConfig, logger=None):
        # cfg.voice.tts_engine, cfg.voice.tts_voice, cfg.voice.tts_rate,
        # cfg.voice.voice_output
        self.cfg = cfg
        self.log = logger or get_logger("voice.speak")
        self._sapi = _get_sapi_engine()
        self._voice_override = ""

        self._cond = threading.Condition()
        self._queue: list[str] = []
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._busy = False

        self._current_engine: str | None = None  # resolved lazily
        self._online: bool | None = None  # cached reachability result

    # -- engine resolution --------------------------------------------------
    @property
    def engine(self) -> str:
        """Resolved engine: 'edge' | 'sapi' | 'none'."""
        if self._current_engine is None:
            self._current_engine = self._resolve_engine()
        return self._current_engine

    def _resolve_engine(self) -> str:
        want = (self.cfg.voice.tts_engine or "auto").lower()
        if want == "edge":
            return "edge" if self._edge_available() else "none"
        if want == "sapi":
            return "sapi" if self._sapi is not None else "none"
        # auto: edge first, then SAPI5
        if self._edge_available():
            return "edge"
        if self._sapi is not None:
            return "sapi"
        return "none"

    def _edge_available(self) -> bool:
        return (
            edge_tts is not None
            and pygame is not None
            and self.online
        )

    @property
    def online(self) -> bool:
        """Cached result of the edge reachability check (TCP to
        speech.platform.bing.com:443, 2 s timeout)."""
        if self._online is None:
            self._online = self._check_online()
        return self._online

    @staticmethod
    def _check_online() -> bool:
        try:
            with socket.create_connection(
                ("speech.platform.bing.com", 443), timeout=2.0
            ):
                return True
        except Exception:
            return False

    # -- public API ---------------------------------------------------------
    def speak(self, text: str, blocking: bool = False) -> None:
        """Speak text asynchronously. Thread-safe. Never raises."""
        if not self.cfg.voice.voice_output:
            return
        try:
            cleaned = safe_text(strip_code_fences(text))
        except Exception as exc:
            self.log.debug("tts text cleaning failed: %s", exc)
            return
        if not cleaned:
            return
        if self.engine == "none":
            self.log.warning("no TTS engine available (edge/sapi unavailable)")
            return
        chunks = self._chunk(cleaned)
        with self._cond:
            if self._worker is not None and self._worker.is_alive():
                if self._stop_event.is_set():
                    self._stop_event.clear()  # resume after a stop()
                self._queue.extend(chunks)
            else:
                self._stop_event.clear()
                self._queue = list(chunks)
                self._worker = threading.Thread(
                    target=self._worker_loop, name="tts-worker", daemon=True
                )
                self._worker.start()
            self._cond.notify_all()
        if blocking:
            self.wait()

    def stop(self) -> None:
        """Immediately stop current speech and clear the queue.
        Idempotent, thread-safe."""
        self._stop_event.set()
        with self._cond:
            self._queue.clear()
            self._cond.notify_all()
        # Interrupt whatever the TTS channel is playing (do NOT touch
        # pygame.mixer.music — the music player owns it).
        if pygame is not None:
            try:
                channel = TTS._tts_channel
                if channel is not None:
                    channel.stop()
            except Exception:
                pass
        if self._sapi is not None:
            try:
                with _sapi_lock:
                    self._sapi.stop()
            except Exception:
                pass
        self._busy = False

    def wait(self) -> None:
        """Block until the current queue is drained (does not wait for
        future speak() calls)."""
        with self._cond:
            while self._busy or self._queue:
                self._cond.wait(timeout=0.1)

    @property
    def busy(self) -> bool:
        """True while speech is actively playing."""
        return self._busy

    def set_voice(self, name: str) -> None:
        """Switch the active voice (friendly name like 'Aria (neural)').
        Affects the next speak() call on both engines."""
        self._voice_override = (name or "").strip()

    def list_voices(self) -> list[str]:
        """Friendly voice names, e.g. ['Aria (neural)', 'Guy (neural)',
        'Jenny (neural)', 'David (SAPI)', 'Zira (SAPI)', 'Aria (SAPI)'].
        First entry = recommended default."""
        voices: list[str] = []
        if edge_tts is not None:
            voices += [
                "Aria (neural)",
                "Guy (neural)",
                "Jenny (neural)",
                "Michelle (neural)",
            ]
        if self._sapi is not None:
            try:
                with _sapi_lock:
                    sapi_voices = self._sapi.getProperty("voices") or []
                for voice in sapi_voices:
                    name = (getattr(voice, "name", "") or "").strip()
                    if name:
                        voices.append(f"{name} (SAPI)")
            except Exception as exc:
                self.log.debug("could not list sapi voices: %s", exc)
        if not voices:
            voices = ["Aria (neural)", "David (SAPI)"]
        return voices

    # -- worker -------------------------------------------------------------
    def _worker_loop(self) -> None:
        """Consume the queue on a dedicated thread. For edge-tts the next
        chunk is synthesized while the current one plays, so long replies
        have no dead gap between chunks. The worker only exits after stop();
        it idles while the queue is empty so speak() can always append."""
        path: Path | None = None
        try:
            while True:
                with self._cond:
                    while not self._queue and path is None:
                        if self._stop_event.is_set():
                            return
                        self._cond.wait()
                    if self._stop_event.is_set():
                        self._queue.clear()
                        return
                    if self.engine == "edge" and path is not None:
                        chunk = ""  # play the prefetched path before popping
                    else:
                        chunk = self._queue.pop(0)
                self._busy = True
                try:
                    if self.engine == "edge":
                        if path is None:
                            path = self._synthesize_edge(chunk)
                        if path is not None:
                            path = self._play_edge(path)
                    else:
                        self._play_sapi(chunk)
                except Exception as exc:
                    self.log.warning("tts playback error: %s", exc)
                finally:
                    self._busy = False
                    with self._cond:
                        self._cond.notify_all()
        finally:
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            with self._cond:
                self._queue.clear()
                self._busy = False
                self._cond.notify_all()

    # -- edge engine --------------------------------------------------------
    def _synthesize_edge(self, chunk: str) -> Path | None:
        """edge-tts: synthesize `chunk` to an mp3 in TMP_DIR and return its
        path. Returns None on failure or when stop() fired mid-synthesis."""
        try:
            TMP_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        path = TMP_DIR / f"tts_{int(time.time() * 1000)}.mp3"
        rate = _edge_rate_string(self.cfg.voice.tts_rate)
        voice = self._resolve_edge_voice()
        try:
            try:
                asyncio.run(
                    edge_tts.Communicate(chunk, voice=voice, rate=rate).save(str(path))
                )
            except Exception as exc:
                # Possibly an unknown voice name — retry once with the default.
                self.log.warning("edge-tts failed with voice %r: %s", voice, exc)
                asyncio.run(edge_tts.Communicate(chunk, rate=rate).save(str(path)))
        except Exception as exc:
            self.log.warning("edge-tts synthesis failed: %s", exc)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        if self._stop_event.is_set():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return path

    def _play_edge(self, path: Path) -> Path | None:
        """Play a synthesized mp3 on the dedicated TTS Channel. While it plays,
        synthesize the next queued chunk so it can start with no gap; the
        returned path is played by the worker next (None when stopped)."""
        channel = self._init_mixer_channel()
        if channel is None:
            return None
        try:
            if self._stop_event.is_set():
                return None
            sound = pygame.mixer.Sound(str(path))
            channel.play(sound)
        except Exception as exc:
            self.log.warning("edge-tts playback failed: %s", exc)
            return None
        next_path: Path | None = None
        try:
            while channel.get_busy() and not self._stop_event.is_set():
                if next_path is None:
                    with self._cond:
                        nxt = self._queue[0] if self._queue else ""
                    if nxt:
                        next_path = self._synthesize_edge(nxt)
                        if next_path is not None:
                            with self._cond:
                                if self._queue and self._queue[0] == nxt:
                                    self._queue.pop(0)
                time.sleep(0.05)
            channel.stop()
        except Exception as exc:
            self.log.warning("edge-tts playback failed: %s", exc)
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if self._stop_event.is_set() and next_path is not None:
            try:
                next_path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return next_path

    def _init_mixer_channel(self):
        """Return the reserved TTS Channel, initializing the mixer if needed."""
        if not self._init_mixer():
            return None
        return TTS._tts_channel

    def _init_mixer(self) -> bool:
        """Initialize pygame.mixer once (buffer sized for MP3 on Windows
        wheels). Returns False when pygame or an audio device is missing."""
        if TTS._mixer_ready:
            return True
        if pygame is None:
            return False
        try:
            if pygame.mixer.get_init() is None:
                pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=4096)
            # Reserve channel 0 for TTS so the music player (which owns
            # pygame.mixer.music) never mixes on the same channel.
            pygame.mixer.set_reserved(1)
            TTS._tts_channel = pygame.mixer.Channel(0)
            TTS._mixer_ready = True
            return True
        except Exception as exc:
            self.log.warning("pygame mixer init failed: %s", exc)
            return False

    def _resolve_edge_voice(self) -> str:
        """Map a friendly voice name to an edge-tts id, e.g. 'Aria' ->
        'en-US-AriaNeural'. Empty config -> default 'en-US-AriaNeural'."""
        want = (self._voice_override or self.cfg.voice.tts_voice or "").strip()
        base = want.split(" (")[0].strip() if want else ""
        if not base:
            return "en-US-AriaNeural"
        if "Neural" in base and "-" in base:
            return base  # already a full edge id
        return f"en-US-{base.title().replace(' ', '')}Neural"

    # -- sapi engine --------------------------------------------------------
    def _play_sapi(self, chunk: str) -> None:
        """pyttsx3 (SAPI5): push the chunk, then wait for it to finish.
        runAndWait runs WITHOUT the lock so stop() can acquire it and purge
        the current utterance mid-speech."""
        engine = self._sapi
        if engine is None:
            return
        try:
            with _sapi_lock:
                voice = self._resolve_sapi_voice()
                if voice:
                    engine.setProperty("voice", voice)
                engine.setProperty(
                    "rate", int(180 * _clamp_rate(self.cfg.voice.tts_rate))
                )
                engine.say(chunk)
            engine.runAndWait()
        except Exception as exc:
            self.log.warning("sapi speech failed: %s", exc)

    def _resolve_sapi_voice(self) -> str | None:
        """Find the engine voice whose name contains cfg.voice.tts_voice
        (case-insensitive); default to 'David'. None -> engine default."""
        want = (self._voice_override or self.cfg.voice.tts_voice or "").strip()
        base = want.split(" (")[0].strip() if want else ""
        if base.lower().endswith("neural"):
            base = base[:-6].strip()  # 'Aria (neural)' -> 'Aria'
        try:
            with _sapi_lock:
                voices = self._sapi.getProperty("voices") or []
        except Exception:
            return None
        if base:
            low = base.lower()
            for voice in voices:
                name = (getattr(voice, "name", "") or "").lower()
                if low in name:
                    return voice.id
        # Default preference on Windows SAPI5.
        for voice in voices:
            name = (getattr(voice, "name", "") or "").lower()
            if "david" in name:
                return voice.id
        return None

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _chunk(text: str, limit: int = 400) -> list[str]:
        """Split long text into <= limit-character pieces on sentence
        boundaries (. ! ? followed by whitespace)."""
        if len(text) <= limit:
            return [text]
        chunks: list[str] = []
        current = ""
        for piece in re.split(r"(?<=[.!?])\s+", text):
            if current and len(current) + 1 + len(piece) <= limit:
                current = f"{current} {piece}"
                continue
            if current:
                chunks.append(current)
            if len(piece) > limit:
                while piece:
                    chunks.append(piece[:limit])
                    piece = piece[limit:]
                current = ""
            else:
                current = piece
        if current:
            chunks.append(current)
        return chunks
