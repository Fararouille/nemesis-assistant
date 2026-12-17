"""NEMESIS web backend — FastAPI server that powers the browser UI.

Runs the same core pipeline as main.py (memory, brain, TTS, STT, clipboard
history, command executor, wake word, chat persistence) and exposes it over
HTTP + SSE for the static frontend in ``assistant/web/``.

Since v1.1 this is the DEFAULT UI. The Qt desktop window remains available
via ``python main.py --qt``.

API contract (v1) — must stay in sync with ``assistant/web/app.js``:
    GET  /                 static frontend (index.html)
    GET  /api/state        current snapshot
    GET  /api/events       SSE stream (event: message, JSON payload)
    POST /api/chat         enqueue text for the brain pipeline
    POST /api/command      run the local command executor synchronously
    GET  /api/history      persisted chat transcript
    GET  /api/chips        suggested-command chips
    GET  /api/settings     full config
    POST /api/settings     apply a config patch
    POST /api/theme        set accent color
    POST /api/mic          toggle push-to-talk
    POST /api/clear_chat   wipe the transcript
    GET  /api/apps         list companion desktop apps launchable from the UI
    POST /api/launch_app   launch a companion desktop app (music, downloader)

Download queue (FIFO, one download at a time on a worker thread):
    GET  /api/downloads                 current queue snapshot
    POST /api/downloads                 enqueue a download {"url", "mode"}
    POST /api/downloads/clear           drop finished/cancelled/error items
    POST /api/downloads/{item_id}/cancel  cancel a queued or running item
Progress is broadcast over SSE as {"type": "downloads", "items": [...]}.
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlsplit

import requests
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from assistant import APP_NAME, __version__
from assistant.config import (CHAT_FILE, PROJECT_DIR, config_to_dict,
                              ensure_dirs, save_config)
from assistant.core.chips import CHIP_DEFS
from assistant.downloader.downloader import DEFAULT_DOWNLOAD_DIR, Downloader, DownloadError
from assistant.util import friendly_time, get_logger, now_local, run_in_thread, safe_text

WEB_DIR = PROJECT_DIR / "assistant" / "web"
DEFAULT_PORT = int(os.environ.get("NEMESIS_PORT", "8765"))

# --- Companion desktop apps launchable from the web Apps hub. ---------------
# Maps an app id -> (title, icon glyph, module filename in the project root).
COMPANION_APPS: dict[str, tuple[str, str, str]] = {
    "music": ("Music Player", "🎵", "music_player.py"),
    "downloader": ("Media Downloader", "⬇", "downloader_app.py"),
    "video": ("Video Browser", "🎬", "video_player.py"),
    "joblooker": ("JobLooker", "💼", "joblooker_launcher.py"),
}

_STREAM_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

_anime_mod = None


def _anime():
    """Lazily import the anime module (pulls yt_dlp/curl_cffi on first use)."""
    global _anime_mod
    if _anime_mod is None:
        from assistant import anime as _anime_mod
    return _anime_mod


_ANIME_SUB_CACHE: dict[str, str] = {}


def _cache_anime_subs(vtt: str) -> str:
    """Store a webvtt blob, return a one-shot token to fetch it by."""
    token = f"{time.time_ns():x}{len(_ANIME_SUB_CACHE)}"
    _ANIME_SUB_CACHE[token] = vtt
    if len(_ANIME_SUB_CACHE) > 64:
        for old in list(_ANIME_SUB_CACHE)[:24]:
            _ANIME_SUB_CACHE.pop(old, None)
    return token


def _venv_pythonw() -> Optional[str]:
    for root in (PROJECT_DIR, PROJECT_DIR.parent):
        for name in (".venv", "venv"):
            exe = root / name / "Scripts" / "pythonw.exe"
            if exe.exists():
                return str(exe)
    return None



class Broadcaster:
    """Thread-safe pub/sub that fans JSON payloads out to SSE clients.

    ``publish()`` may be called from ANY thread (worker, TTS, wake listener);
    it marshals the fan-out onto the event loop via call_soon_threadsafe.
    """

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        with self._lock:
            self._clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._clients.discard(q)

    def publish(self, payload: dict) -> None:
        loop = self._loop
        if loop is None:
            return

        def _fanout() -> None:
            for q in list(self._clients):
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    pass  # slow client — drop rather than stall the pipeline

        try:
            loop.call_soon_threadsafe(_fanout)
        except RuntimeError:  # loop closed during shutdown
            pass


class WebBackend:
    """Owns the full assistant pipeline and exposes it via HTTP/SSE."""

    def __init__(self, cfg, log, no_voice: bool = False, no_wake: bool = False) -> None:
        from assistant.core.brain import Brain
        from assistant.core.clipboard import ClipboardHistory
        from assistant.core.commands import CommandExecutor, app_label, foreground_window
        from assistant.core.memory import Memory
        from assistant.voice.ears import AudioListener, STT
        from assistant.voice.speak import TTS

        self.cfg = cfg
        self.log = log
        self.no_voice = no_voice
        self.no_wake = no_wake
        self.broadcast = Broadcaster()

        self.memory = Memory(cfg, logger=log)
        self.brain = Brain(cfg, self.memory, logger=log)
        self.tts = TTS(cfg, logger=log)
        self.stt = STT(cfg, logger=log)
        self.clip_hist = ClipboardHistory()
        self.clip_hist.start()

        self.mic_ok = (not no_voice) and AudioListener.check_mic()
        if not self.mic_ok and not no_voice:
            log.warning("no microphone found — voice features disabled, text input still works")

        self.executor = CommandExecutor(
            cfg, self.memory, notifier=self._notify, clipboard=self.clip_hist, logger=log)

        # ------------------------------------------------------------ pipeline
        self._work: "queue.Queue[str]" = queue.Queue()
        self._chat: list[dict] = self._load_chat()
        self._state = "idle"
        self.brain_state = "offline"  # offline | online | downloading | off | starting

        # Current download-and-play activity, surfaced on the web page.
        self._download: dict = {"active": False, "query": "", "filename": "",
                                "percent": None, "status": ""}

        # FIFO download queue (additive, parallel to the music flow above).
        # Item dict: {"id","url","mode","title","status","percent","speed",
        #             "eta","error","files","created_at","cancel_event"}.
        # cancel_event is internal and stripped from snapshots.
        self._dl_items: list[dict] = []
        self._dl_lock: threading.Lock = threading.Lock()
        self._dl_cond: threading.Condition = threading.Condition(self._dl_lock)
        self._dl_stop: threading.Event = threading.Event()
        self._dl_thread: Optional[threading.Thread] = None
        self._adl_items: list[dict] = []
        self._adl_lock: threading.Lock = threading.Lock()
        self._adl_cond: threading.Condition = threading.Condition(self._adl_lock)
        self._adl_stop: threading.Event = threading.Event()
        self._adl_thread: Optional[threading.Thread] = None
        self._pdl_items: list[dict] = []
        self._pdl_lock: threading.Lock = threading.Lock()
        self._pdl_cond: threading.Condition = threading.Condition(self._pdl_lock)
        self._pdl_stop: threading.Event = threading.Event()
        self._pdl_thread: Optional[threading.Thread] = None
        try:
            from assistant.core.extensions import music_controller
            from assistant.music.player import controller as _music
            self._music = _music
            music_controller.set_download_emit(self._on_download_event)
        except Exception:
            self._music = None

        self.listener = AudioListener(cfg, on_wake=self._handle_wake, logger=log)
        self.wake_active = False
        self.mic_pressed = False
        self._prewarmed = False
        self._ui_task: Optional[threading.Thread] = None

    # ------------------------------------------------------------ broadcasts
    def _emit(self, payload: dict) -> None:
        self.broadcast.publish(payload)

    def _set_state(self, state: str) -> None:
        self._state = state
        self._emit({"type": "state", "state": state})

    def _notify(self, title: str, msg: str) -> None:
        self._emit({"type": "toast", "title": title, "msg": msg})
        if self.cfg.voice.voice_output:
            self.tts.speak(msg)

    def _speak(self, text: str) -> None:
        if self.cfg.voice.voice_output:
            self.tts.speak(safe_text(text))

    def _on_download_event(self, payload: dict) -> None:
        status = payload.get("status", "")
        if status == "starting":
            self._download = {"active": True, "query": payload.get("query", ""),
                              "filename": "", "percent": 0.0, "status": "Downloading…"}
        elif status == "downloading":
            self._download["active"] = True
            self._download["percent"] = payload.get("percent")
            self._download["status"] = "Downloading…"
        elif status == "processing":
            self._download["percent"] = 100.0
            self._download["status"] = "Converting…"
        elif status == "playing":
            self._download["active"] = False
            self._download["percent"] = 100.0
            self._download["filename"] = payload.get("filename", self._download["filename"])
            self._download["status"] = "Playing"
        elif status == "error":
            self._download["active"] = False
            self._download["percent"] = None
            self._download["status"] = payload.get("filename") or "Error"
        self._emit({"type": "download", **payload})

    # ------------------------------------------------------------ chat store
    def _load_chat(self) -> list[dict]:
        try:
            if not CHAT_FILE.exists():
                return []
            raw = json.loads(CHAT_FILE.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except (OSError, ValueError) as exc:
            self.log.warning("chat history unreadable: %s", exc)
            return []

    def _save_chat(self) -> None:
        try:
            CHAT_FILE.write_text(
                json.dumps(self._chat[-self.cfg.max_chat_history:], ensure_ascii=False),
                encoding="utf-8")
        except (OSError, TypeError) as exc:
            self.log.warning("chat history write failed: %s", exc)

    def _append(self, kind: str, text: str) -> None:
        entry = {"kind": kind, "text": safe_text(text),
                 "iso": now_local().isoformat(timespec="seconds")}
        self._chat.append(entry)
        self._save_chat()
        self._emit({"type": kind, "text": entry["text"], "iso": entry["iso"]})

    def clear_chat(self) -> None:
        self._chat = []
        self._save_chat()

    # ------------------------------------------------------------ pipeline
    def process(self, text: str) -> None:
        text = self._strip_leading((text or "").strip().lower())
        if not text:
            return
        self._work.put(text)

    @staticmethod
    def _strip_leading(text: str) -> str:
        for prefix in ("hey nemesis", "ok nemesis", "nemesis", "please", "hey"):
            if text.startswith(prefix):
                rest = text[len(prefix):].strip()
                if rest:
                    return rest
        return text

    def _current_context(self) -> str:
        from assistant.core.commands import app_label, foreground_window
        proc, title = foreground_window()
        if not proc:
            return ""
        friendly, verb = app_label(proc, title)
        line = f"Live context: the user is currently {verb} {friendly}."
        if title:
            line += f" Window: {title[:60]}"
        return line

    def _handle(self, text: str) -> None:
        from assistant.core.brain import chat_to_history

        try:
            # Capture prior turns BEFORE this one is appended to the chat,
            # so the model sees the conversation but not a duplicate of the
            # current message.
            history = chat_to_history(self._chat, limit=self.cfg.max_chat_history)
            self._append("user", text)

            # 1) instant local commands (work even with the brain offline)
            result = self.executor.run(text)
            if result.handled:
                self._set_state("idle")
                self._append("assistant", result.response)
                self._speak(result.response)
                return

            # 2) LLM brain for everything else
            if not self.brain.available():
                reply = self.brain.fallback_response(text)
            else:
                model = self.brain.ensure_model()
                if model is None:
                    reply = ("My brain model is still downloading — that's a one-time "
                             "download. Give me a few minutes and try again.")
                else:
                    self._set_state("thinking")
                    self._emit({"type": "typing", "on": True})
                    acc: list[str] = []

                    def on_token(delta: str) -> None:
                        acc.append(delta)
                        cur = "".join(acc)
                        if len(cur) % 60 < len(delta):
                            self._emit({"type": "delta", "text": cur})

                    try:
                        reply = self.brain.stream_respond(
                            text, on_token, history=history,
                            context=self._current_context())
                    finally:
                        self._emit({"type": "typing", "on": False})
                        self._set_state("idle")

            self._set_state("idle")
            if reply:
                self._append("assistant", reply)
                self._speak(reply)
        except Exception:
            self.log.exception("message handling failed")
            self._append("assistant", "Sorry — something went wrong processing that.")

    def _worker(self) -> None:
        while True:
            self._handle(self._work.get())

    # ------------------------------------------------------------ wake / mic
    def _handle_wake(self) -> None:
        """Called on the listener thread when the wake word or hotkey fires."""
        self._set_state("listening")
        try:
            cmd = self.stt.transcribe()
        except Exception as exc:  # never let the listener die
            self.log.warning("transcribe failed: %s", exc)
            cmd = None
        self._set_state("idle")
        if cmd:
            self.process(cmd)

    def sync_wake(self) -> None:
        should = self.cfg.voice.wake_enabled and (not self.no_wake) and self.mic_ok
        if should and not self.listener.running:
            if self.listener.start():
                self.wake_active = True
                self.log.info("wake-word listening started ('%s')", self.cfg.voice.wake_word)
            else:
                self._emit({"type": "status",
                            "status": "🎙 wake word unavailable — use the mic button"})
        elif not should and self.listener.running:
            self.listener.stop()
            self.wake_active = False

    def on_mic(self) -> bool:
        if self.mic_pressed:
            self.mic_pressed = False
            return False
        if not self.mic_ok:
            self._notify("Microphone", "No microphone detected — type your message instead.")
            return False
        self.mic_pressed = True
        run_in_thread(self._handle_wake)
        return True

    # ------------------------------------------------------------ brain status
    def refresh_brain_status(self) -> None:
        try:
            if self.cfg.brain.backend == "none":
                self.brain_state = "off"
                self._emit({"type": "status", "status": "🤖 brain: off — local commands only"})
            elif self.brain.available():
                model = self.brain.ensure_model() or self.cfg.brain.model
                self.brain_state = "online"
                self._emit({"type": "status", "status": f"🧠 brain: {self.cfg.brain.backend} — {model}"})
                if not self._prewarmed:
                    self._prewarmed = True
                    run_in_thread(self.brain.prewarm)
            elif self.cfg.brain.backend == "ollama":
                self.brain_state = "starting"
                self._emit({"type": "status", "status": "🧠 starting Ollama…"})
                if self.brain.start_ollama():
                    model = self.brain.ensure_model() or self.cfg.brain.model
                    self.brain_state = "online"
                    self._emit({"type": "status", "status": f"🧠 brain: ollama — {model}"})
                    if not self._prewarmed:
                        self._prewarmed = True
                        run_in_thread(self.brain.prewarm)
                else:
                    self.brain_state = "offline"
                    self._emit({"type": "status", "status": "🧠 Ollama not running — commands only"})
            else:
                self.brain_state = "offline"
                self._emit({"type": "status", "status": "🧠 brain: API key not configured — commands only"})
        except Exception as exc:
            self.log.warning("brain status probe failed: %s", exc)

    # ------------------------------------------------------------ settings
    @staticmethod
    def _apply(obj, key: str, value) -> None:
        if hasattr(obj, key):
            try:
                setattr(obj, key, value)
            except (TypeError, ValueError):
                pass

    def apply_settings(self, changes: dict) -> dict:
        for section_name, section in (("voice", self.cfg.voice), ("brain", self.cfg.brain)):
            raw = changes.get(section_name)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    self._apply(section, k, v)
        for k, v in changes.items():
            if k in ("voice", "brain"):
                continue
            self._apply(self.cfg, k, v)
        save_config(self.cfg)
        self.tts.set_voice(self.cfg.voice.tts_voice or "")
        self.memory.set_learn_mode(self.cfg.learn_mode)
        self.sync_wake()
        self.log.info("settings applied")
        return config_to_dict(self.cfg)

    def set_accent(self, accent: str) -> str:
        self.cfg.accent_color = str(accent)[:9]
        save_config(self.cfg)
        self._emit({"type": "theme", "accent": self.cfg.accent_color})
        return self.cfg.accent_color

    # ------------------------------------------------------------------ apps
    def launch_app(self, app_id: str) -> str:
        entry = COMPANION_APPS.get(app_id)
        if entry is None:
            return f"Unknown app: {app_id!r}"
        _, _, script = entry
        script_path = PROJECT_DIR / script
        if not script_path.exists():
            return f"App script not found: {script_path}"
        pythonw = _venv_pythonw() or sys.executable
        try:
            subprocess.Popen(
                [pythonw, str(script_path)],
                cwd=str(PROJECT_DIR),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            self.log.warning("failed to launch %s: %s", app_id, exc)
            return f"Could not launch app: {exc}"
        self._emit({"type": "toast", "title": "App launched", "msg": f"Opening {entry[0]}…"})
        return f"Launching {entry[0]}…"

    # ------------------------------------------------------------ download queue
    def _dl_snapshot(self) -> list[dict]:
        with self._dl_lock:
            return [
                {k: v for k, v in item.items() if k != "cancel_event"}
                for item in self._dl_items
            ]

    def _dl_emit(self) -> None:
        self._emit({"type": "downloads", "items": self._dl_snapshot()})

    @staticmethod
    def _dl_valid_url(url: str) -> bool:
        return bool(re.match(r"^https?://\S+", url))

    def _dl_add(self, url: str, mode: str) -> dict:
        item = {
            "id": uuid.uuid4().hex[:8],
            "url": url,
            "mode": mode,
            "title": "",
            "status": "queued",
            "percent": None,
            "speed": None,
            "eta": None,
            "error": "",
            "files": [],
            "created_at": now_local().isoformat(timespec="seconds"),
            "cancel_event": threading.Event(),
        }
        with self._dl_lock:
            self._dl_items.append(item)
            self._dl_cond.notify()
        self._dl_emit()
        if self._dl_thread is None or not self._dl_thread.is_alive():
            self._dl_thread = threading.Thread(
                target=self._dl_worker, name="dl-queue", daemon=True)
            self._dl_thread.start()
        return {k: v for k, v in item.items() if k != "cancel_event"}

    def _dl_cancel(self, item_id: str) -> bool:
        with self._dl_lock:
            found = False
            for item in self._dl_items:
                if item["id"] != item_id:
                    continue
                found = True
                if item["status"] == "queued":
                    item["status"] = "cancelled"
                elif item["status"] in ("downloading", "processing"):
                    item["cancel_event"].set()
                break
        if found:
            self._dl_emit()
        return found

    def _dl_clear(self) -> None:
        with self._dl_lock:
            self._dl_items = [
                item for item in self._dl_items
                if item["status"] not in ("finished", "cancelled", "error")
            ]
        self._dl_emit()

    def _dl_worker(self) -> None:
        while not self._dl_stop.is_set():
            item = None
            with self._dl_lock:
                for candidate in self._dl_items:
                    if candidate["status"] == "queued":
                        item = candidate
                        item["status"] = "downloading"
                        break
                if item is None:
                    self._dl_cond.wait(timeout=0.5)
            if item is not None:
                self._dl_emit()
                self._dl_run(item)

    def _dl_run(self, item: dict) -> None:
        tmp_dir: Optional[Path] = None
        try:
            if not item["title"]:
                try:
                    from urllib.parse import urlparse
                    parsed = urlparse(item["url"])
                    host = parsed.netloc or item["url"]
                    tail = parsed.path.rstrip("/").split("/")[-1]
                    item["title"] = tail or host
                except Exception:
                    item["title"] = item["url"]
            # Purge stale staging dirs left by interrupted processes/downloads
            # (the worker runs one download at a time, so none can be alive here).
            if DEFAULT_DOWNLOAD_DIR.is_dir():
                for stale in DEFAULT_DOWNLOAD_DIR.glob("dl-*"):
                    if stale.is_dir():
                        shutil.rmtree(stale, ignore_errors=True)
            # Download into a private dir first: the engine's output scan reports
            # every media file in the folder, so staging keeps only this item's files.
            tmp_dir = Path(tempfile.mkdtemp(prefix="dl-", dir=DEFAULT_DOWNLOAD_DIR))
            dler = Downloader(download_dir=tmp_dir)
            written = dler.download(
                item["url"], item["mode"],
                progress_cb=lambda p: self._dl_progress(item, p),
                cancel_event=item["cancel_event"])
            for f in written:
                dest = DEFAULT_DOWNLOAD_DIR / f.name
                if dest != f:
                    shutil.move(str(f), dest)
            with self._dl_lock:
                item["status"] = "finished"
                item["percent"] = 100.0
                item["files"] = [str(DEFAULT_DOWNLOAD_DIR / f.name) for f in written]
        except Exception as exc:
            with self._dl_lock:
                if item["cancel_event"].is_set():
                    item["status"] = "cancelled"
                else:
                    item["status"] = "error"
                    item["error"] = str(exc)[:300]
        finally:
            if tmp_dir is not None:
                # yt-dlp may still hold the file handle right after an abort,
                # so retry a few times before giving up (leftovers get purged
                # at the start of the next download).
                for _ in range(3):
                    try:
                        shutil.rmtree(tmp_dir)
                        break
                    except OSError:
                        time.sleep(0.4)
                else:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
            self._dl_emit()

    def _dl_progress(self, item: dict, p) -> None:
        with self._dl_lock:
            item["status"] = "processing" if p.status == "processing" else "downloading"
            item["percent"] = p.percent
            item["speed"] = p.speed
            item["eta"] = p.eta
            if p.filename:
                item["title"] = p.filename
        self._dl_emit()

    # ------------------------------------------------------- anime download queue
    @staticmethod
    def _adl_season_label(season: str) -> str:
        digits = "".join(c for c in season if c.isdigit())
        return f"S{int(digits):02d}" if digits else season.title()

    @staticmethod
    def _adl_safe_title(title: str) -> str:
        return re.sub(r'[<>:"/\\|?*]', '', title)

    def _adl_snapshot(self) -> list[dict]:
        with self._adl_lock:
            return [
                {k: v for k, v in item.items() if k != "cancel_event"}
                for item in self._adl_items
            ]

    def _adl_emit(self) -> None:
        self._emit({"type": "anime_download", "items": self._adl_snapshot()})

    def _adl_add(self, path: str, season: str, lang: str,
                 episodes: Optional[list], prefer: Optional[str]) -> dict:
        anime = _anime()
        eps = anime.get_episodes(path, season, lang)
        if episodes is None or len(episodes) == 0:
            episodes = list(range(1, eps["total"] + 1))
        item: dict = {
            "id": uuid.uuid4().hex[:8],
            "path": path,
            "season": season,
            "lang": lang,
            "mirror": prefer or "",
            "title": eps["title"],
            "episodes": episodes,
            "total": eps["total"],
            "episode": 0,
            "status": "queued",
            "percent": None,
            "error": "",
            "files": [],
            "created_at": now_local().isoformat(timespec="seconds"),
            "cancel_event": threading.Event(),
        }
        with self._adl_lock:
            self._adl_items.append(item)
            self._adl_cond.notify()
        self._adl_emit()
        if self._adl_thread is None or not self._adl_thread.is_alive():
            self._adl_thread = threading.Thread(
                target=self._adl_worker, name="adl-queue", daemon=True)
            self._adl_thread.start()
        return {k: v for k, v in item.items() if k != "cancel_event"}

    def _adl_cancel(self, job_id: str) -> bool:
        with self._adl_lock:
            found = False
            for item in self._adl_items:
                if item["id"] != job_id:
                    continue
                found = True
                if item["status"] == "queued":
                    item["status"] = "cancelled"
                elif item["status"] in ("downloading", "processing"):
                    item["cancel_event"].set()
                break
        if found:
            self._adl_emit()
        return found

    def _adl_worker(self) -> None:
        while not self._adl_stop.is_set():
            item = None
            with self._adl_lock:
                for candidate in self._adl_items:
                    if candidate["status"] == "queued":
                        item = candidate
                        item["status"] = "downloading"
                        break
                if item is None:
                    self._adl_cond.wait(timeout=0.5)
            if item is not None:
                self._adl_emit()
                self._adl_run(item)

    def _adl_run(self, item: dict) -> None:
        try:
            anime = _anime()
            eps = anime.get_episodes(item["path"], item["season"], item["lang"])
            episode_list = item["episodes"]
            for ep_index, ep in enumerate(episode_list):
                if self._adl_stop.is_set() or item["cancel_event"].is_set():
                    break
                stream = anime.resolve_first(eps["mirrors"], ep, item["mirror"] or None) \
                    or anime.resolve_first(eps["mirrors"], ep)
                stage = Path(tempfile.mkdtemp(prefix="adl-", dir=DEFAULT_DOWNLOAD_DIR))
                dler = Downloader(download_dir=stage)
                written = dler.download(
                    stream["url"], "video",
                    progress_cb=lambda p, _ep=ep, _idx=ep_index, _n=len(episode_list):
                        self._adl_progress(item, p, _ep, _idx, _n),
                    cancel_event=item["cancel_event"],
                    headers=stream.get("headers") or None)
                title_safe = self._adl_safe_title(eps["title"])
                slabel = self._adl_season_label(item["season"])
                for f in written:
                    base, suffix = os.path.splitext(f.name)
                    dest = DEFAULT_DOWNLOAD_DIR / f"{title_safe} - {slabel}E{ep:02d}{suffix}"
                    if not dest.exists():
                        shutil.move(str(f), str(dest))
                    item["files"].append(str(dest))
                self._adl_emit()
            with self._adl_lock:
                if item["cancel_event"].is_set():
                    item["status"] = "cancelled"
                else:
                    item["status"] = "finished"
                    item["percent"] = 100.0
        except Exception as exc:
            with self._adl_lock:
                if item["cancel_event"].is_set():
                    item["status"] = "cancelled"
                else:
                    item["status"] = "error"
                    item["error"] = str(exc)[:300]
        self._adl_emit()

    def _adl_progress(self, item: dict, p, ep: int, ep_index: int, total: int) -> None:
        with self._adl_lock:
            item["status"] = "processing" if p.status == "processing" else "downloading"
            item["episode"] = ep
            item["percent"] = (ep_index + (p.percent or 0) / 100) / total * 100
        self._adl_emit()

    # ------------------------------------------------------- playlist download queue
    @staticmethod
    def _pdl_find_media(dest_dir: Path) -> Optional[Path]:
        """Return the largest media file under ``dest_dir`` (recursive)."""
        best: Optional[Path] = None
        best_size = -1
        exts = {".mp3", ".m4a", ".flac"}
        try:
            for p in dest_dir.rglob("*"):
                if p.is_file() and p.suffix.lower() in exts:
                    try:
                        size = p.stat().st_size
                    except OSError:
                        continue
                    if size > best_size:
                        best = p
                        best_size = size
        except OSError:
            return None
        return best

    def _pdl_snapshot(self) -> list[dict]:
        with self._pdl_lock:
            return [
                {k: v for k, v in item.items() if k != "cancel_event"}
                for item in self._pdl_items
            ]

    def _pdl_emit(self) -> None:
        self._emit({"type": "playlist_download", "items": self._pdl_snapshot()})

    def _pdl_add(self, track: dict) -> dict:
        item: dict = {
            "id": uuid.uuid4().hex[:8],
            "index": track.get("index"),
            "artist": str(track.get("artist") or ""),
            "title": str(track.get("title") or "Untitled"),
            "src": "deezer" if track.get("id") else "youtube",
            "status": "queued",
            "percent": None,
            "error": "",
            "file": "",
            "created_at": now_local().isoformat(timespec="seconds"),
            "cancel_event": threading.Event(),
        }
        deezer_id = track.get("id")
        if deezer_id is not None:
            item["deezer_id"] = int(deezer_id)
        with self._pdl_lock:
            self._pdl_items.append(item)
            self._pdl_cond.notify()
        self._pdl_emit()
        if self._pdl_thread is None or not self._pdl_thread.is_alive():
            self._pdl_thread = threading.Thread(
                target=self._pdl_worker, name="pdl-queue", daemon=True)
            self._pdl_thread.start()
        return {k: v for k, v in item.items() if k != "cancel_event"}

    def _pdl_cancel(self, job_id: str) -> bool:
        with self._pdl_lock:
            found = False
            for item in self._pdl_items:
                if item["id"] != job_id:
                    continue
                found = True
                if item["status"] == "queued":
                    item["status"] = "cancelled"
                elif item["status"] in ("downloading", "processing"):
                    item["cancel_event"].set()
                break
        if found:
            self._pdl_emit()
        return found

    def _pdl_worker(self) -> None:
        while not self._pdl_stop.is_set():
            item = None
            with self._pdl_lock:
                for candidate in self._pdl_items:
                    if candidate["status"] == "queued":
                        item = candidate
                        item["status"] = "downloading"
                        break
                if item is None:
                    self._pdl_cond.wait(timeout=0.5)
            if item is not None:
                self._pdl_emit()
                self._pdl_run(item)

    def _pdl_run(self, item: dict) -> None:
        tmp_dir: Optional[Path] = None
        try:
            # Purge stale staging dirs left by interrupted processes/downloads
            # (the worker runs one download at a time, so none can be alive here).
            if DEFAULT_DOWNLOAD_DIR.is_dir():
                for stale in DEFAULT_DOWNLOAD_DIR.glob("pdl-*"):
                    if stale.is_dir():
                        shutil.rmtree(stale, ignore_errors=True)
            tmp_dir = Path(tempfile.mkdtemp(prefix="pdl-", dir=DEFAULT_DOWNLOAD_DIR))
            with self._pdl_lock:
                item["status"] = "downloading"
                item["percent"] = 0.0
            self._pdl_emit()

            def _progress(p) -> None:
                with self._pdl_lock:
                    item["status"] = "processing" if p.status == "processing" else "downloading"
                    item["percent"] = p.percent
                self._pdl_emit()

            src = "youtube"
            arl = (self.cfg.deezer_arl or "").strip()
            deezer_id = item.get("deezer_id")
            if arl and deezer_id is not None:
                from assistant.downloader.playlist import try_deemix
                media = try_deemix(arl, deezer_id, tmp_dir,
                                   cancel_event=item["cancel_event"])
                if media is not None:
                    src = "deezer"
            if src != "deezer":
                from assistant.downloader.playlist import youtube_fallback
                youtube_fallback(
                    item["artist"], item["title"], tmp_dir,
                    progress_cb=_progress, cancel_event=item["cancel_event"])
            item["src"] = src

            media = self._pdl_find_media(tmp_dir)
            if media is None:
                raise ValueError("No media file was produced for this track.")
            dest = DEFAULT_DOWNLOAD_DIR / media.name
            if dest.exists() or any(
                p.name.lower() == media.name.lower()
                for p in DEFAULT_DOWNLOAD_DIR.iterdir() if p.is_file()
            ):
                with self._pdl_lock:
                    item["status"] = "finished"
                    item["percent"] = 100.0
                    item["file"] = str(dest)
                self._pdl_emit()
            else:
                shutil.move(str(media), str(dest))
                with self._pdl_lock:
                    item["status"] = "finished"
                    item["percent"] = 100.0
                    item["file"] = str(dest)
                self._pdl_emit()
        except Exception as exc:
            with self._pdl_lock:
                if item["cancel_event"].is_set():
                    item["status"] = "cancelled"
                else:
                    item["status"] = "error"
                    item["error"] = str(exc)[:300]
            self._pdl_emit()
        finally:
            if tmp_dir is not None:
                # deemix may still hold the file handle right after finishing,
                # so retry a few times before giving up (leftovers get purged
                # at the start of the next download).
                for _ in range(3):
                    try:
                        shutil.rmtree(tmp_dir)
                        break
                    except OSError:
                        time.sleep(0.4)
                else:
                    shutil.rmtree(tmp_dir, ignore_errors=True)

    # ------------------------------------------------------------------ anime
    def _anime_action(self, action: str) -> dict:
        if not action.startswith("anime:"):
            return {}
        try:
            _, kind, payload = action.split(":", 2)
            if kind != "play":
                return {}
            path, season, lang, ep = payload.split("|")
            anime = _anime()
            eps = anime.get_episodes(path, season, lang)
            stream = anime.resolve_first(eps["mirrors"], int(ep))
            self._emit({"type": "anime", "play": {
                "path": path, "season": season, "lang": lang,
                "episode": int(ep), "title": eps["title"],
                "poster": eps["poster"], "total": eps["total"],
                "stream": stream}})
            return {"anime": {"title": eps["title"], "episode": int(ep)}}
        except Exception as exc:
            self.log.warning("anime action failed: %s", exc)
            self._emit({"type": "toast", "title": "Anime",
                        "msg": f"Couldn't start playback: {exc}"})
            return {"anime": {"error": str(exc)}}

    # ------------------------------------------------------------------ app
    def build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            """Manage app startup/shutdown events."""
            # Startup: Bind the broadcaster to the loop uvicorn actually runs
            self.broadcast.attach(asyncio.get_running_loop())
            yield
            # Shutdown: cleanup if needed (currently none)
        
        app = FastAPI(title=f"{APP_NAME} web", version=__version__, lifespan=lifespan)

        @app.middleware("http")
        async def no_cache_web_assets(request: Request, call_next):
            """Revalidate the web UI assets so edits are never served stale."""
            response = await call_next(request)
            path = request.url.path
            if path in ("/", "/index.html") or path.endswith((".js", ".css")):
                response.headers["Cache-Control"] = "no-cache"
            return response

        @app.get("/api/state")
        def api_state() -> dict:
            now_playing = ""
            if self._music is not None:
                try:
                    np = self._music.now_playing() or {}
                    if np.get("path"):
                        now_playing = (np.get("title") or "").strip() or \
                            os.path.splitext(os.path.basename(np.get("path")))[0]
                except Exception:
                    now_playing = ""
            return {
                "state": self._state,
                "mic": self.mic_pressed,
                "learn": self.cfg.learn_mode,
                "accent": self.cfg.accent_color,
                "brain": self.brain_state,
                "music": now_playing,
                "download": dict(self._download),
            }

        @app.get("/api/events")
        async def api_events(request: Request) -> StreamingResponse:
            q = self.broadcast.subscribe()

            async def gen():
                try:
                    while True:
                        if await request.is_disconnected():
                            break
                        try:
                            payload = await asyncio.wait_for(q.get(), timeout=15)
                            yield f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        except asyncio.TimeoutError:
                            yield ": keepalive\n\n"
                finally:
                    self.broadcast.unsubscribe(q)

            return StreamingResponse(
                gen(), media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                         "X-Accel-Buffering": "no"})

        @app.post("/api/chat")
        def api_chat(payload: dict) -> dict:
            self.process(payload.get("text", ""))
            return {"ok": True}

        @app.post("/api/command")
        def api_command(payload: dict) -> dict:
            result = self.executor.run(payload.get("text", ""))
            extra = self._anime_action(result.action or "")
            return {"handled": result.handled, "response": result.response,
                    "action": result.action, **extra}

        @app.get("/api/history")
        def api_history() -> list[dict]:
            return self._chat[-self.cfg.max_chat_history:]

        @app.get("/api/chips")
        def api_chips() -> list[list[str]]:
            return [list(c) for c in CHIP_DEFS]

        @app.get("/api/settings")
        def api_settings_get() -> dict:
            return config_to_dict(self.cfg)

        @app.post("/api/settings")
        def api_settings_post(payload: dict) -> dict:
            patch = payload.get("patch")
            if isinstance(patch, dict):
                return self.apply_settings(patch)
            return config_to_dict(self.cfg)

        @app.post("/api/theme")
        def api_theme(payload: dict) -> dict:
            return {"accent_color": self.set_accent(payload.get("accent_color", ""))}

        @app.post("/api/mic")
        def api_mic() -> dict:
            return {"mic": self.on_mic()}

        @app.post("/api/clear_chat")
        def api_clear_chat() -> dict:
            self.clear_chat()
            return {"ok": True}

        @app.get("/api/apps")
        def api_apps() -> list[dict]:
            return [
                {"id": aid, "title": t, "icon": ic, "script": s}
                for aid, (t, ic, s) in COMPANION_APPS.items()
            ]

        @app.post("/api/launch_app")
        def api_launch_app(payload: dict) -> dict:
            app_id = str(payload.get("app_id", ""))
            return {"ok": app_id in COMPANION_APPS, "message": self.launch_app(app_id)}

        @app.get("/api/downloads")
        def api_downloads_get() -> dict:
            return {"items": self._dl_snapshot()}

        @app.post("/api/downloads")
        def api_downloads_post(payload: dict) -> dict:
            url = str(payload.get("url", "")).strip()
            mode = str(payload.get("mode") or "music")
            if not self._dl_valid_url(url):
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "invalid URL"})
            if mode not in ("music", "video"):
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "mode must be 'music' or 'video'"})
            item = self._dl_add(url, mode)
            return {"ok": True, "item": item}

        @app.post("/api/downloads/clear")
        def api_downloads_clear() -> dict:
            self._dl_clear()
            return {"ok": True, "items": self._dl_snapshot()}

        @app.post("/api/downloads/{item_id}/cancel")
        def api_downloads_cancel(item_id: str) -> dict:
            if not self._dl_cancel(item_id):
                return JSONResponse(status_code=404,
                                    content={"ok": False, "error": "not found"})
            return {"ok": True, "items": self._dl_snapshot()}

        # ------------------------------------------------------------- anime
        @app.get("/api/anime/search")
        def api_anime_search(q: str = "") -> dict:
            anime = _anime()
            try:
                results = anime.search_anime(q.strip(), limit=24)
            except anime.AnimeError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "results": results}

        @app.get("/api/anime/recommend")
        def api_anime_recommend(limit: int = 24) -> dict:
            anime = _anime()
            try:
                results = anime.recommend_anime(limit=min(max(1, limit), 60))
            except anime.AnimeError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "results": results}

        @app.get("/api/anime/seasons")
        def api_anime_seasons(path: str = "") -> dict:
            if not path:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "path required"})
            anime = _anime()
            try:
                data = anime.anime_seasons(path)
            except anime.AnimeError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "anime": data}

        @app.get("/api/anime/episodes")
        def api_anime_episodes(path: str = "", season: str = "saison1",
                               lang: str = "vostfr") -> dict:
            anime = _anime()
            try:
                eps = anime.get_episodes(path, season, lang)
            except anime.AnimeError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "episodes": eps}

        @app.get("/api/anime/progress")
        def api_anime_progress(path: str = "") -> dict:
            from assistant import watch
            if not path:
                return {"ok": True, "progress": watch.all_progress()}
            return {"ok": True, "progress": watch.show_progress({"path": path})}

        @app.post("/api/anime/progress")
        def api_anime_progress_post(payload: dict) -> dict:
            from assistant import watch
            anime = {"path": str(payload.get("path") or "").strip(),
                     "title": str(payload.get("title") or "")}
            season = str(payload.get("season") or "saison1")
            try:
                ep = max(1, int(payload.get("episode") or 1))
            except (TypeError, ValueError):
                ep = 1
            watched = bool(payload.get("watched", True))
            resume = float(payload.get("resume") or 0.0)
            duration = float(payload.get("duration") or 0.0)
            return watch.mark_episode(anime, season, ep, watched, resume, duration)

        @app.get("/api/anime/continue")
        def api_anime_continue() -> dict:
            from assistant import watch
            rows = watch.continue_watching()
            anime = _anime()
            out: list[dict] = []
            for row in rows:
                key = row.get("key") or ""
                title, poster = key, ""
                try:
                    r2 = anime.get_episodes(key, "saison1", "vostfr")
                    title = r2.get("title") or key
                    poster = r2.get("poster") or ""
                except Exception:
                    pass
                out.append({"key": key, "title": title, "poster": poster,
                            "seasons": row.get("seasons", {}),
                            "ts": row.get("ts", 0)})
            return {"ok": True, "rows": out}

        @app.get("/api/anime/watchlist")
        def api_anime_watchlist_get() -> dict:
            from assistant import watch
            return {"ok": True, "items": watch.watchlist()}

        @app.post("/api/anime/watchlist")
        def api_anime_watchlist_add(payload: dict) -> dict:
            from assistant import watch
            anime = {"path": str(payload.get("path") or "").strip(),
                     "title": str(payload.get("title") or ""),
                     "poster": str(payload.get("poster") or "")}
            if not anime["path"]:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "path required"})
            return watch.watchlist_add(anime)

        @app.post("/api/anime/watchlist/remove")
        def api_anime_watchlist_remove(payload: dict = None) -> dict:
            from assistant import watch
            path = str((payload or {}).get("path") or "").strip()
            if not path:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "path required"})
            return watch.watchlist_remove(path)

        @app.post("/api/anime/play")
        def api_anime_play(payload: dict) -> dict:
            anime = _anime()
            path = str(payload.get("path") or "").strip()
            season = str(payload.get("season") or "saison1")
            lang = str(payload.get("lang") or "vostfr")
            source = str(payload.get("source") or "anime-sama")
            try:
                episode = max(1, int(payload.get("episode") or 1))
            except (TypeError, ValueError):
                episode = 1
            prefer = (str(payload.get("mirror") or "").strip()) or None
            try:
                if source == "youtube":
                    eps = anime.get_episodes(path, season, lang)
                    label = (season.replace("saison", "season ")
                             .replace("film", "film").replace("oav", "oav")
                             .replace("special", "special").strip())
                    stream = anime.en_episode_url(
                        eps.get("title") or path, label, episode)
                    subs_token = ""
                    if stream.get("subtitle_vtt"):
                        subs_token = _cache_anime_subs(stream["subtitle_vtt"])
                    return {"ok": True, "path": path, "season": season,
                            "lang": "en", "source": "youtube",
                            "episode": episode, "title": stream.get("source_title")
                            or eps.get("title") or path,
                            "poster": eps.get("poster") or "",
                            "total": eps.get("total") or 0, "stream": stream,
                            "subs_token": subs_token}
                eps = anime.get_episodes(path, season, lang)
                stream = anime.resolve_first(eps["mirrors"], episode, prefer)
            except (anime.AnimeError, ValueError) as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "path": path, "season": season, "lang": lang,
                    "episode": episode, "title": eps["title"],
                    "poster": eps["poster"], "total": eps["total"],
                    "stream": stream}

        @app.get("/api/anime/subs")
        def api_anime_subs(token: str = "") -> Response:
            vtt = _ANIME_SUB_CACHE.get(token or "")
            if not vtt:
                return JSONResponse(status_code=404,
                                    content={"ok": False, "error": "not found"})
            _ANIME_SUB_CACHE.pop(token, None)
            return Response(content=vtt, media_type="text/vtt")

        @app.get("/api/anime/stream")
        def api_anime_stream(request: Request) -> StreamingResponse:
            url = (request.query_params.get("u") or "").strip()
            referer = (request.query_params.get("r") or "").strip()
            if not url.startswith(("http://", "https://")):
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "bad url"})
            try:
                host = urlsplit(url).netloc.lower()
            except ValueError:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "bad url"})
            if host in ("127.0.0.1", "localhost", "::1", "[::1]"):
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "blocked url"})
            headers = {"User-Agent": _STREAM_UA, "Accept": "*/*"}
            if referer.startswith(("http://", "https://")):
                headers["Referer"] = referer
            range_h = request.headers.get("range")
            if range_h:
                headers["Range"] = range_h
            try:
                upstream = requests.get(url, headers=headers, stream=True,
                                        timeout=30)
            except Exception as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            if upstream.status_code not in (200, 206):
                upstream.close()
                return JSONResponse(status_code=502,
                                    content={"ok": False,
                                             "error": f"upstream {upstream.status_code}"})
            out_headers = {k: v for k, v in upstream.headers.items()
                           if k.lower() in ("content-type", "content-length",
                                            "content-range", "accept-ranges",
                                            "content-disposition",
                                            "cache-control")}

            def gen():
                try:
                    for chunk in upstream.iter_content(chunk_size=65536):
                        if chunk:
                            yield chunk
                finally:
                    upstream.close()

            return StreamingResponse(gen(), status_code=upstream.status_code,
                                     headers=out_headers)

        _HLS_URI_RE = re.compile(
            r'(#EXT-X-(?:KEY|MAP|BYTERANGE|DATATYPE))[^\n]*?\bURI="([^"]+)"',
            re.IGNORECASE)
        _HLS_URL_LINE_RE = re.compile(r'^[ \t]*(https?://\S+)[ \t]*$',
                                      re.IGNORECASE)

        def _hls_fetch(url: str, referer: str = "") -> str:
            headers = {"User-Agent": _STREAM_UA, "Accept": "*/*"}
            if referer.startswith(("http://", "https://")):
                headers["Referer"] = referer
            resp = requests.get(url, headers=headers, timeout=30)
            if resp.status_code != 200:
                raise RuntimeError(f"upstream {resp.status_code}")
            return resp.text

        def _hls_args(url: str, referer: str) -> str:
            if referer.startswith(("http://", "https://")):
                return "?u=" + quote(url, safe="") + "&r=" + quote(referer, safe="")
            return "?u=" + quote(url, safe="")

        def _hls_rewrite(body: str, base: str, referer: str,
                         proxy_path: str) -> str:
            """Point every segment/variant URI in an HLS playlist at a proxy.

            Works for both master playlists (variant lines) and media
            playlists (segment lines); absolute URLs pass straight through and
            relative URIs are resolved against the playlist's own base URL.
            """
            next_ref = {"value": ""}
            if referer.startswith(("http://", "https://")):
                next_ref["value"] = "&r=" + quote(referer, safe="")
            try:
                parts = urlsplit(base)
                origin = f"{parts.scheme}://{parts.netloc}"
            except ValueError:
                origin = ""

            def _map(line: str) -> str:
                m = _HLS_URI_RE.search(line)
                if m:
                    u = m.group(2)
                    if u.startswith("http"):
                        target = u
                    else:
                        target = origin + (u if u.startswith("/") else "/" + u)
                    return (line[:m.start(2)] + proxy_path + "?u="
                            + quote(target, safe="") + next_ref["value"]
                            + line[m.end(2):])
                m2 = _HLS_URL_LINE_RE.match(line)
                if not m2:
                    return line
                u = m2.group(1)
                return proxy_path + "?u=" + quote(u, safe="") + next_ref["value"]

            return "\n".join(_map(line) for line in body.splitlines())

        @app.get("/api/anime/hls")
        def api_anime_hls(request: Request) -> Response:
            """Rewrite a YouTube HLS master/media playlist so every child URL
            resolves back through the same-origin stream proxy (upstreams like
            googlevideo.com send no CORS headers).

            ``a`` (optional) is a separate audio-only media playlist. YouTube
            ships audio and video as independent DASH streams, so when ``a`` is
            given and ``u`` is a video-only media playlist, this endpoint
            synthesizes a master playlist that binds the video rendition to an
            audio group; Hls.js demuxes the pair in the browser. Child URLs all
            route through /api/anime/hls (media) or /api/anime/stream (segments).
            """
            url = (request.query_params.get("u") or "").strip()
            audio = (request.query_params.get("a") or "").strip()
            referer = (request.query_params.get("r") or "").strip()
            try:
                host = urlsplit(url).netloc.lower()
            except ValueError:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "bad url"})
            if host in ("127.0.0.1", "localhost", "::1", "[::1]"):
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "blocked url"})
            try:
                body = _hls_fetch(url, referer)
            except Exception as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            is_master = "#EXT-X-STREAM-INF" in body
            if not is_master and audio:
                try:
                    a_body = _hls_fetch(audio, referer)
                except Exception as exc:
                    return JSONResponse(status_code=502,
                                        content={"ok": False,
                                                 "error": str(exc)})
                if "#EXT-X-STREAM-INF" in a_body:
                    return JSONResponse(status_code=502,
                                        content={"ok": False,
                                                 "error": "audio url is a master"})
                # Both are media playlists; their child segments route through
                # the stream proxy directly, so point the master's video+audio
                # groups back at this endpoint (no `a`) to get rewritten copies.
                vid_uri = "/api/anime/hls" + _hls_args(url, referer)
                aud_uri = "/api/anime/hls" + _hls_args(audio, referer)
                master = (
                    "#EXTM3U\n#EXT-X-VERSION:3\n"
                    "#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID=\"aud0\",NAME=\"English\","
                    "DEFAULT=YES,AUTOSELECT=YES,URI=\"" + aud_uri + "\"\n"
                    "#EXT-X-STREAM-INF:BANDWIDTH=3500000,CODECS=\"avc1.640020,mp4a.40.2\","
                    "AUDIO=\"aud0\"\n" + vid_uri + "\n"
                )
                return Response(content=master,
                                media_type="application/vnd.apple.mpegurl")
            proxy = "/api/anime/hls" if is_master else "/api/anime/stream"
            text = _hls_rewrite(body, url, referer, proxy)
            return Response(content=text,
                            media_type="application/vnd.apple.mpegurl")

        @app.post("/api/anime/download")
        def api_anime_download(payload: dict) -> dict:
            path = str(payload.get("path") or "").strip()
            season = str(payload.get("season") or "").strip()
            lang = str(payload.get("lang") or "").strip()
            if not path or not season or not lang:
                return JSONResponse(status_code=400,
                                    content={"ok": False,
                                             "error": "path, season, and lang are required"})
            episodes = payload.get("episodes")
            if isinstance(episodes, int):
                episodes = [episodes]
            elif isinstance(episodes, str):
                episodes = [int(x.strip()) for x in episodes.split(",") if x.strip()]
            elif episodes and not isinstance(episodes, list):
                episodes = list(episodes)
            prefer = (str(payload.get("mirror") or "").strip()) or None
            try:
                job = self._adl_add(path, season, lang, episodes, prefer)
            except Exception as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "job": job}

        @app.get("/api/anime/downloads")
        def api_anime_downloads_get() -> dict:
            return {"items": self._adl_snapshot()}

        @app.post("/api/anime/downloads/{job_id}/cancel")
        def api_anime_downloads_cancel(job_id: str) -> dict:
            if not self._adl_cancel(job_id):
                return JSONResponse(status_code=404,
                                    content={"ok": False, "error": "not found"})
            return {"ok": True}

        @app.get("/api/movies/trending")
        def api_movies_trending(media_type: str = "movie", limit: int = 20) -> dict:
            from assistant import movies
            try:
                results = movies.tmdb_trending(self.cfg, media_type, min(max(1, limit), 60))
            except movies.MovieError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "results": results}

        @app.get("/api/movies/search")
        def api_movies_search(q: str = "", media_type: str = "tv") -> dict:
            from assistant import movies
            if not q.strip():
                return {"ok": True, "results": []}
            try:
                results = movies.tmdb_search(self.cfg, q.strip(), media_type, limit=24)
            except movies.MovieError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "results": results}

        @app.get("/api/movies/seasons")
        def api_movies_seasons(media_type: str = "tv", tmdb_id: int = 0) -> dict:
            from assistant import movies
            if not tmdb_id:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": "tmdb_id required"})
            try:
                data = movies.tmdb_seasons(self.cfg, media_type, tmdb_id)
            except movies.MovieError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "item": data}

        @app.post("/api/movies/play")
        def api_movies_play(payload: dict) -> dict:
            from assistant import movies
            media_type = str(payload.get("type") or "movie")
            try:
                tmdb_id = int(payload.get("id") or 0)
            except (TypeError, ValueError):
                tmdb_id = 0
            season = int(payload.get("season") or 1)
            episode = int(payload.get("episode") or 1)
            try:
                stream = movies.tmdb_play(self.cfg, media_type, tmdb_id,
                                          season=season, episode=episode)
            except movies.MovieError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            subs_token = ""
            if stream.get("subtitle_vtt"):
                subs_token = _cache_anime_subs(stream["subtitle_vtt"])
            return {"ok": True, "stream": stream, "subs_token": subs_token}

        @app.get("/api/deals/search")
        def api_deals_search(q: str = "", limit: int = 24, market: str = "de") -> dict:
            from assistant import deals
            if not q.strip():
                return {"ok": True, "results": []}
            try:
                results = deals.amazon_search(q.strip(), min(max(1, limit), 60), market=market)
            except deals.DealsError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "query": q.strip(), "market": market, "results": results}

        @app.get("/api/deals/todays")
        def api_deals_todays(limit: int = 48, market: str = "de") -> dict:
            from assistant import deals
            try:
                results = deals.amazon_todays_deals(min(max(1, limit), 60), market=market)
            except deals.DealsError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "market": market, "results": results}

        @app.get("/api/deals/coupons")
        def api_deals_coupons(limit: int = 30, market: str = "de") -> dict:
            from assistant import deals
            try:
                results = deals.amazon_coupons(min(max(1, limit), 60), market=market)
            except deals.DealsError as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "market": market, "results": results}

        @app.get("/api/deals/markets")
        def api_deals_markets() -> dict:
            from assistant import deals
            markets = [{"code": m["code"], "name": m["name"], "currency": m["currency"]}
                       for m in deals.MARKETS.values()]
            return {"ok": True, "markets": markets}

        @app.post("/api/playlist/scan")
        def api_playlist_scan(payload: dict) -> dict:
            url = str(payload.get("url") or "").strip()
            try:
                from assistant.downloader.playlist import scan_playlist
                playlist = scan_playlist(url)
            except ValueError as exc:
                return JSONResponse(status_code=400,
                                    content={"ok": False, "error": str(exc)})
            except Exception as exc:
                return JSONResponse(status_code=502,
                                    content={"ok": False, "error": str(exc)})
            return {"ok": True, "playlist": playlist}

        @app.post("/api/playlist/download")
        def api_playlist_download(payload: dict) -> dict:
            tracks = payload.get("tracks")
            if not isinstance(tracks, list) or not tracks:
                return JSONResponse(status_code=400,
                                    content={"ok": False,
                                             "error": "tracks must be a non-empty list"})
            first = None
            for track in tracks:
                if not isinstance(track, dict):
                    continue
                job = self._pdl_add(track)
                if first is None:
                    first = job
            if first is None:
                return JSONResponse(status_code=400,
                                    content={"ok": False,
                                             "error": "tracks must be a non-empty list"})
            return {"ok": True, "jobs": len(tracks), "first": first}

        @app.get("/api/playlist/downloads")
        def api_playlist_downloads_get() -> dict:
            return {"items": self._pdl_snapshot()}

        @app.post("/api/playlist/downloads/{job_id}/cancel")
        def api_playlist_downloads_cancel(job_id: str) -> dict:
            if not self._pdl_cancel(job_id):
                return JSONResponse(status_code=404,
                                    content={"ok": False, "error": "not found"})
            return {"ok": True}

        if WEB_DIR.is_dir():
            app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

        return app

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Start worker thread, wake listening, greeting, brain probe."""
        run_in_thread(self._worker)
        self.sync_wake()
        if self.cfg.greeting_enabled:
            greeting = (f"Good day. {APP_NAME.title()} online — it's {friendly_time()}. "
                        "What can I do for you?")
            self._append("assistant", greeting)
            if self.cfg.voice.voice_output:
                self.tts.speak(greeting)
        run_in_thread(self.refresh_brain_status)

    def stop(self) -> None:
        self.listener.stop()
        self.clip_hist.stop()
        self.tts.stop()
        self._dl_stop.set()
        with self._dl_lock:
            self._dl_cond.notify_all()
        if self._dl_thread is not None and self._dl_thread.is_alive():
            self._dl_thread.join(timeout=2)
        self._adl_stop.set()
        with self._adl_lock:
            self._adl_cond.notify_all()
        if self._adl_thread is not None and self._adl_thread.is_alive():
            self._adl_thread.join(timeout=2)
        self._pdl_stop.set()
        with self._pdl_lock:
            self._pdl_cond.notify_all()
        if self._pdl_thread is not None and self._pdl_thread.is_alive():
            self._pdl_thread.join(timeout=2)
        save_config(self.cfg)


def run_web(cfg, log, args) -> int:
    """Entry point for `main.py --web` (the default UI)."""
    ensure_dirs()
    backend = WebBackend(cfg, log, no_voice=args.no_voice, no_wake=args.no_wake)
    app = backend.build_app()
    port = DEFAULT_PORT

    import uvicorn

    def _open_browser() -> None:
        import time
        time.sleep(1.2)
        try:
            webbrowser.open(f"http://127.0.0.1:{port}")
        except Exception:
            log.warning("could not auto-open the browser")

    backend.start()
    log.info("web UI on http://127.0.0.1:%s — close this window to exit", port)
    run_in_thread(_open_browser)
    try:
        uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
    finally:
        backend.stop()
    return 0
