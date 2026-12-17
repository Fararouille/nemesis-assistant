#!/usr/bin/env python3
"""NEMESIS — personal AI assistant.

Voice wake word ("nemesis"), speech-to-text, text chat, system commands
(apps, music, web, notes, timers, screenshots...), a learn mode (long-term
memory about you), and a local Ollama brain. Dark violet custom UI.

Run:            python main.py
Self-test:      python main.py --selftest
Disable voice:  python main.py --no-voice
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from assistant import APP_NAME, __version__
from assistant.config import CHAT_FILE, ensure_dirs, load_config, save_config
from assistant.util import friendly_time, get_logger, run_in_thread, safe_text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nemesis", description="NEMESIS personal AI assistant")
    p.add_argument("--no-voice", action="store_true", help="disable all microphone features")
    p.add_argument("--no-wake", action="store_true", help="disable wake-word listening")
    p.add_argument("--selftest", action="store_true", help="run headless self-test and exit")
    p.add_argument("--web", action="store_true", help="run as a local web app (default UI)")
    p.add_argument("--qt", action="store_true", help="force the Qt desktop window instead of the web UI")
    return p


def main() -> int:
    args = build_parser().parse_args()
    ensure_dirs()
    cfg = load_config()
    log = get_logger("main")
    log.info("=== %s v%s starting ===", APP_NAME, __version__)

    if args.selftest:
        from assistant.selftest import run_selftest
        return 0 if run_selftest(cfg, log) else 1

    if not args.qt:
        from assistant.server.web import run_web
        return run_web(cfg, log, args)

    # ------------------------------------------------------------------ deps
    from assistant.core.brain import Brain, chat_to_history
    from assistant.core.clipboard import ClipboardHistory
    from assistant.core.commands import CommandExecutor, app_label, foreground_window
    from assistant.core.memory import Memory
    from assistant.ui.app import NemesisApp
    from assistant.voice.ears import AudioListener, STT
    from assistant.voice.speak import TTS

    memory = Memory(cfg, logger=log)
    brain = Brain(cfg, memory, logger=log)
    tts = TTS(cfg, logger=log)
    stt = STT(cfg, logger=log)
    clip_hist = ClipboardHistory()
    clip_hist.start()

    mic_ok = (not args.no_voice) and AudioListener.check_mic()
    if not mic_ok and not args.no_voice:
        log.warning("no microphone found — voice features disabled, text input still works")

    app: NemesisApp | None = None  # assigned after construction; used by notifier

    def notify(title: str, msg: str) -> None:
        if app is not None:
            app.post(lambda: app.notify(title, msg))
        if cfg.voice.voice_output:
            tts.speak(msg)

    executor = CommandExecutor(cfg, memory, notifier=notify, clipboard=clip_hist, logger=log)

    # ------------------------------------------------------------- pipeline
    _work: "queue.Queue[str]" = queue.Queue()

    def speak(text: str) -> None:
        if cfg.voice.voice_output:
            tts.speak(safe_text(text))

    def strip_leading(text: str) -> str:
        for prefix in ("hey nemesis", "ok nemesis", "nemesis", "please", "hey"):
            if text.startswith(prefix):
                rest = text[len(prefix):].strip()
                if rest:
                    return rest
        return text

    def current_context() -> str:
        """Live context line for the brain: which app/window the user is in."""
        proc, title = foreground_window()
        if not proc:
            return ""
        friendly, verb = app_label(proc, title)
        line = f"Live context: the user is currently {verb} {friendly}."
        if title:
            line += f" Window: {title[:60]}"
        return line

    def _handle(text: str) -> None:
        try:
            # Capture prior turns BEFORE this one is appended to the chat,
            # so the model sees the conversation but not a duplicate of the
            # current message.
            history = chat_to_history(chat_state["entries"],
                                      limit=cfg.max_chat_history)
            app.post(lambda: app.append_user(text))

            # 1) instant local commands (work even with the brain offline)
            result = executor.run(text)
            if result.handled:
                app.post(lambda: app.set_state("idle"))
                app.post(lambda: app.append_assistant(result.response))
                speak(result.response)
                return

            # 2) LLM brain for everything else
            if not brain.available():
                reply = brain.fallback_response(text)
            else:
                model = brain.ensure_model()
                if model is None:
                    reply = ("My brain model is still downloading — that's a one-time "
                             "download. Give me a few minutes and try again.")
                else:
                    app.post(lambda: (app.set_state("thinking"), app.show_typing(True)))
                    acc: list[str] = []

                    def on_token(delta: str) -> None:
                        acc.append(delta)
                        cur = "".join(acc)
                        if len(cur) % 60 < len(delta):
                            app.post(lambda c=cur: app.update_last(c))

                    try:
                        reply = brain.stream_respond(text, on_token,
                                                     history=history,
                                                     context=current_context())
                    finally:
                        app.post(lambda: app.show_typing(False))
                        app.post(lambda: app.set_state("idle"))

            app.post(lambda: app.set_state("idle"))
            if reply:
                app.post(lambda: app.update_last(reply))
                speak(reply)
        except Exception:
            log.exception("message handling failed")
            app.post(lambda: app.append_assistant(
                "Sorry — something went wrong processing that."))

    def process(text: str) -> None:
        text = strip_leading((text or "").strip().lower())
        if not text:
            return
        _work.put(text)

    def _worker() -> None:
        while True:
            _handle(_work.get())

    # -------------------------------------------------- chat persistence
    def load_chat() -> list[dict]:
        try:
            if not CHAT_FILE.exists():
                return []
            raw = json.loads(CHAT_FILE.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except (OSError, ValueError) as exc:
            log.warning("chat history unreadable: %s", exc)
            return []

    def save_chat(entries: list[dict]) -> None:
        try:
            CHAT_FILE.write_text(
                json.dumps(entries[-cfg.max_chat_history:], ensure_ascii=False),
                encoding="utf-8")
        except (OSError, TypeError) as exc:
            log.warning("chat history write failed: %s", exc)

    # Mirror of the UI's chat list, refreshed by the chat_changed callback.
    # _handle reads it to build the LLM's conversation history.
    chat_state: dict = {"entries": []}

    def on_chat_changed(entries: list[dict]) -> None:
        chat_state["entries"] = entries
        save_chat(entries)

    def run_async(fn, *a, **k) -> None:
        run_in_thread(fn, *a, **k)

    # ------------------------------------------------------ wake / mic
    def handle_wake() -> None:
        """Called on the listener thread when the wake word or hotkey fires."""
        app.post(lambda: app.set_state("listening"))
        try:
            cmd = stt.transcribe()
        except Exception as exc:  # never let the listener die
            log.warning("transcribe failed: %s", exc)
            cmd = None
        app.post(lambda: app.set_state("idle"))
        if cmd:
            process(cmd)

    listener = AudioListener(cfg, on_wake=handle_wake, logger=log)
    wake_state = {"active": False}

    def sync_wake() -> None:
        should = cfg.voice.wake_enabled and (not args.no_wake) and mic_ok
        if should and not listener.running:
            if listener.start():
                wake_state["active"] = True
                log.info("wake-word listening started ('%s')", cfg.voice.wake_word)
            else:
                app.post(lambda: app.set_status(
                    "🎙 wake word unavailable — use the mic button (or hotkey)"))
        elif not should and listener.running:
            listener.stop()
            wake_state["active"] = False

    mic_pressed = {"active": False}

    def on_mic() -> None:
        if mic_pressed["active"]:
            mic_pressed["active"] = False
            app.set_mic(False)
            return
        if not mic_ok:
            app.notify("Microphone", "No microphone detected — type your message instead.")
            return
        mic_pressed["active"] = True
        app.set_mic(True)
        run_async(handle_wake)

    # --------------------------------------------------- brain status
    _prewarmed = {"done": False}

    def refresh_brain_status() -> None:
        try:
            if cfg.brain.backend == "none":
                app.post(lambda: app.set_status("🤖 brain: off — local commands only"))
            elif brain.available():
                model = brain.ensure_model() or cfg.brain.model
                app.post(lambda m=model: app.set_status(f"🧠 brain: {cfg.brain.backend} — {m}"))
                if not _prewarmed["done"]:
                    _prewarmed["done"] = True
                    run_in_thread(brain.prewarm)
            elif cfg.brain.backend == "ollama":
                app.post(lambda: app.set_status("🧠 starting Ollama…"))
                if brain.start_ollama():
                    model = brain.ensure_model() or cfg.brain.model
                    app.post(lambda m=model: app.set_status(f"🧠 brain: ollama — {m}"))
                    if not _prewarmed["done"]:
                        _prewarmed["done"] = True
                        run_in_thread(brain.prewarm)
                else:
                    app.post(lambda: app.set_status("🧠 Ollama not running — commands only"))
            else:
                app.post(lambda: app.set_status("🧠 brain: API key not configured — commands only"))
        except Exception as exc:
            log.warning("brain status probe failed: %s", exc)

    # -------------------------------------------------------- settings
    def _apply(obj, key: str, value) -> None:
        if hasattr(obj, key):
            try:
                setattr(obj, key, value)
            except (TypeError, ValueError):
                log.warning("ignored bad setting %s=%r", key, value)

    def apply_settings(changes: dict) -> None:
        for section_name, section in (("voice", cfg.voice), ("brain", cfg.brain)):
            raw = changes.get(section_name)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    _apply(section, k, v)
        for k, v in changes.items():
            if k in ("voice", "brain"):
                continue
            _apply(cfg, k, v)
        save_config(cfg)
        tts.set_voice(cfg.voice.tts_voice or "")
        memory.set_learn_mode(cfg.learn_mode)
        sync_wake()
        log.info("settings applied")

    # ------------------------------------------------------------- UI
    app = NemesisApp(cfg, callbacks={
        "text": lambda t: process(t),
        "mic": on_mic,
        "chip": lambda c: process(c),
        "settings": apply_settings,
        "chat_changed": on_chat_changed,
    }, logger=log)

    chat_state["entries"] = load_chat()
    app.restore_chat(chat_state["entries"])
    run_in_thread(_worker)
    sync_wake()

    if cfg.greeting_enabled:
        greeting = f"Good day. {APP_NAME.title()} online — it's {friendly_time()}. What can I do for you?"
        app.post(lambda: app.append_assistant(greeting))
        if cfg.voice.voice_output:
            tts.speak(greeting)

    run_in_thread(refresh_brain_status)
    log.info("UI running — close the window to exit")
    app.run()

    # --------------------------------------------------------- shutdown
    log.info("shutting down")
    listener.stop()
    clip_hist.stop()
    tts.stop()
    save_config(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
