"""Headless self-test for NEMESIS. Run: python main.py --selftest

Prints PASS/FAIL per check. Never launches the UI, never speaks, never opens
apps or browsers. Writes a temporary memory file and restores the original.
"""
from __future__ import annotations

import logging
import traceback
from typing import Callable

from assistant.config import MEMORY_FILE, AppConfig


def _run_checks(cfg: AppConfig, log: logging.Logger) -> bool:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, fn: Callable[[], None]) -> None:
        try:
            fn()
            results.append((name, True, ""))
        except Exception as exc:  # noqa: BLE001 — report any failure
            results.append((name, False, f"{type(exc).__name__}: {exc}"))
            log.debug("traceback:\n%s", traceback.format_exc())

    # --- memory (learn mode) round-trip ---------------------------------
    def t_memory() -> None:
        from assistant.core.memory import Memory

        backup = MEMORY_FILE.read_bytes() if MEMORY_FILE.exists() else None
        try:
            if MEMORY_FILE.exists():
                MEMORY_FILE.unlink()
            mem = Memory(cfg, logger=log)
            rec = mem.remember("I love dark chocolate")
            assert mem.count() == 1, "remember failed"
            assert rec.get("category"), "auto-categorization missing"
            assert mem.recall("chocolate"), "recall failed"
            assert "dark chocolate" in mem.profile_text(), "profile_text missing fact"
            removed = mem.forget("chocolate")
            assert removed >= 1 and mem.count() == 0, "forget failed"
            mem.remember("I work as a barista")
            mem.clear()
            assert mem.count() == 0, "clear failed"
        finally:
            if backup is not None:
                MEMORY_FILE.write_bytes(backup)
            elif MEMORY_FILE.exists():
                MEMORY_FILE.unlink()

    check("memory learn/recall/forget", t_memory)

    # --- duration parsing -----------------------------------------------
    def t_util() -> None:
        from assistant.util import parse_duration

        assert parse_duration("5 minutes") == 300
        assert parse_duration("1h 30m") == 5400
        assert parse_duration("30 seconds") == 30
        assert parse_duration("120") == 120
        assert parse_duration("banana") is None

    check("parse_duration", t_util)

    # --- command executor (safe commands only, no side effects) ---------
    def t_commands() -> None:
        from assistant.core.commands import CommandExecutor
        from assistant.core.memory import Memory

        mem = Memory(cfg, logger=log)
        ex = CommandExecutor(cfg, mem, notifier=lambda t, m: None, logger=log)
        assert ex.run("hello").handled
        assert ex.run("what time is it").handled
        assert ex.run("tell me a joke").handled
        assert ex.run("help").handled
        assert ex.run("what can you do").handled
        assert not ex.run("xyzzy flurb nonsense").handled
        assert not ex.run("").handled
        assert len(ex.command_list()) >= 10, "command list too small"
        # learn-mode phrase round-trip through the executor
        assert ex.run("remember that I love dark chocolate").handled

    check("command executor (safe)", t_commands)

    # --- brain probe -----------------------------------------------------
    def t_brain() -> None:
        from assistant.core.brain import Brain
        from assistant.core.memory import Memory

        mem = Memory(cfg, logger=log)
        b = Brain(cfg, mem, logger=log)
        log.info("brain probe: ollama_running=%s models=%s",
                 b.check_ollama(), b.list_models())

    check("brain probe", t_brain)

    # --- brain history + message building (pure, offline) ---------------
    def t_history() -> None:
        from assistant.core.brain import chat_to_history

        entries = [
            {"kind": "user", "text": "hi", "iso": ""},
            {"kind": "assistant", "text": "hello", "iso": ""},
            {"kind": "user", "text": "", "iso": ""},          # empty → dropped
            {"kind": "system", "text": "injected", "iso": ""},  # bad role → dropped
            "not-a-dict",                                      # garbage → dropped
            {"kind": "user", "text": "how are you", "iso": ""},
        ]
        history = chat_to_history(entries)
        assert history == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "how are you"},
        ], f"unexpected history: {history}"
        assert chat_to_history(None) == [], "None entries should give []"
        merged = chat_to_history([{"kind": "user", "text": "a"},
                                  {"kind": "user", "text": "b"}])
        assert merged == [{"role": "user", "content": "a\nb"}], f"merge failed: {merged}"

    check("brain history conversion", t_history)

    def t_messages() -> None:
        from assistant.core.brain import Brain
        from assistant.core.memory import Memory

        mem = Memory(cfg, logger=log)
        b = Brain(cfg, mem, logger=log)
        msgs = b._build_messages(
            "what about tomorrow?",
            [
                {"role": "user", "content": "plan my day"},
                {"role": "assistant", "content": "sure"},
                {"role": "tool", "content": "evil"},   # bad role → dropped
                {"role": "user", "content": "   "},    # blank → dropped
            ],
            context="Live context: the user is browsing Chrome.",
        )
        roles = [m["role"] for m in msgs]
        assert roles == ["system", "system", "system", "user", "assistant", "user"], \
            f"unexpected roles: {roles}"
        assert any("Current local date" in m["content"]
                   for m in msgs if m["role"] == "system"), "missing time context"
        assert msgs[-1]["content"] == "what about tomorrow?", \
            "last message must be the current user turn"

    check("brain message building", t_messages)

    # --- voice probes ----------------------------------------------------
    def t_voice() -> None:
        from assistant.voice.ears import AudioListener, STT

        stt = STT(cfg, logger=log)
        log.info("voice probe: mic=%s vosk_model_ready=%s",
                 AudioListener.check_mic(), stt.vosk_model_ready())

    check("voice probes", t_voice)

    def t_tts() -> None:
        from assistant.voice.speak import TTS

        t = TTS(cfg, logger=log)
        log.info("tts probe: engine=%s online=%s voices=%d",
                 t.engine, t.online, len(t.list_voices()))

    check("tts resolution", t_tts)

    # --- UI import check --------------------------------------------------
    def t_ui() -> None:
        import assistant.ui.app  # noqa: F401 — import must succeed headlessly

    check("ui import", t_ui)

    ok = True
    for name, passed, err in results:
        log.info("%-30s %s", name, "PASS" if passed else f"FAIL ({err})")
        ok = ok and passed
    return ok


def run_selftest(cfg: AppConfig, log: logging.Logger) -> bool:
    log.info("=" * 60)
    log.info("NEMESIS self-test")
    log.info("=" * 60)
    ok = _run_checks(cfg, log)
    log.info("selftest %s", "PASSED" if ok else "FAILED")
    return ok
