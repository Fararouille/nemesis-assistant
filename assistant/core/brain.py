"""NEMESIS brain — the LLM backend.

Ollama is first-class; any OpenAI-compatible API is also supported via
``cfg.brain.base_url`` + ``cfg.brain.api_key``. All network calls are guarded
and ``respond``/``stream_respond`` never raise.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from typing import Any, Callable, Optional

from assistant.config import OLLAMA_BASE_URL, AppConfig
from assistant.util import get_logger

try:
    import requests
except ImportError:
    requests = None


class Brain:
    """Non-streaming and streaming chat completions against the configured backend."""

    def __init__(self, cfg: "AppConfig", memory: "Any", logger: Optional[Any] = None):
        self._cfg = cfg
        self._memory = memory
        self._logger = logger or get_logger("core.brain")
        self._pull_lock = threading.Lock()
        self._pull_started = False

    # ----------------------------------------------------------- availability
    def available(self) -> bool:
        """Whether a usable LLM backend is reachable right now."""
        backend = self._cfg.brain.backend
        if backend == "ollama":
            return self.check_ollama()
        if backend == "openai_compatible":
            return bool((self._cfg.brain.api_key or "").strip())
        return False

    def check_ollama(self) -> bool:
        """True when the local Ollama server answers /api/tags."""
        if requests is None:
            return False
        try:
            resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
            return resp.status_code == 200
        except (requests.RequestException, OSError):
            return False

    def start_ollama(self) -> bool:
        """Spawn `ollama serve` detached if autostart is enabled, then poll
        for availability (~8s). Returns the final availability."""
        if self.check_ollama():
            return True
        if not self._cfg.brain.ollama_autostart:
            return False
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        try:
            subprocess.Popen(["ollama", "serve"], creationflags=flags)
        except (OSError, ValueError):
            return False
        for _ in range(16):
            time.sleep(0.5)
            if self.check_ollama():
                return True
        return False

    # ----------------------------------------------------------------- models
    def list_models(self) -> list[str]:
        """Names of locally installed Ollama models; [] when unavailable."""
        if requests is None:
            return []
        try:
            resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3)
            if resp.status_code != 200:
                return []
            data = resp.json()
        except (requests.RequestException, OSError, ValueError):
            return []
        names = [str(m.get("name")) for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        return sorted(names)

    def ensure_model(self) -> Optional[str]:
        """Return the configured model if installed; else the first available
        fallback; else kick off an async `ollama pull` (once) and return None."""
        models = self.list_models()
        if self._cfg.brain.model in models:
            return self._cfg.brain.model
        if models:
            pass  # models available but don't include log to avoid noise
        with self._pull_lock:
            if not self._pull_started:
                self._pull_started = True
                threading.Thread(target=self._pull_model, daemon=True).start()
        return None

    def _pull_model(self) -> None:
        model = self._cfg.brain.model
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        try:
            subprocess.run(
                ["ollama", "pull", model],
                timeout=3600,
                creationflags=flags,
                capture_output=True,
            )
            self._logger.info("pulled model %s", model)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self._logger.warning("could not pull model %s: %s", model, exc)

    # ------------------------------------------------------------ system prompt
    def system_prompt(self) -> str:
        """Persona + memory profile + extra config; the assistant role prompt."""
        persona = (
            "You are NEMESIS, a sharp, warm, slightly witty personal AI assistant "
            "running locally. Be concise (1-4 sentences normally). Help with coding "
            "questions, explain things, write code when asked. If the user asks for a "
            "system action (open apps, music, timers, notes, searches), say briefly "
            "that you're handling it."
        )
        parts = [persona]
        profile = self._memory.profile_text()
        if profile:
            parts.append(profile)
        extra = (self._cfg.brain.system_prompt_extra or "").strip()
        if extra:
            parts.append(extra)
        return "\n\n".join(parts)

    def prewarm(self) -> None:
        """Load the model into memory with a 1-token request so the first
        real answer is fast. No-op when the backend or model is unavailable."""
        if requests is None or not self.available():
            return
        model = self.ensure_model()
        if not model:
            return
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "stream": False,
        }
        try:
            self._post(payload, stream=False)
        except Exception as exc:
            self._logger.debug("prewarm request failed: %s", exc)

    # ------------------------------------------------------------ completions
    def respond(self, user_text: str, history: Optional[list[dict]] = None,
                context: str = "") -> str:
        """Full (non-streaming) assistant response. Never raises."""
        if requests is None:
            return self.fallback_response(user_text)
        messages = self._build_messages(user_text, history, context)
        payload = {
            "model": self._cfg.brain.model,
            "messages": messages,
            "temperature": float(self._cfg.brain.temperature),
            "max_tokens": int(self._cfg.brain.max_tokens),
            "stream": False,
        }
        self._maybe_keep_alive(payload)
        try:
            resp = self._post(payload, stream=False)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, OSError, ValueError) as exc:
            self._logger.warning("LLM request failed: %s", exc)
            return self.fallback_response(user_text)
        try:
            content = data["choices"][0]["message"]["content"]
            return str(content).strip() or self.fallback_response(user_text)
        except (KeyError, IndexError, TypeError) as exc:
            self._logger.warning("unexpected LLM response shape: %s", exc)
            return self.fallback_response(user_text)

    def stream_respond(
        self,
        user_text: str,
        on_token: Callable[[str], None],
        history: Optional[list[dict]] = None,
        context: str = "",
    ) -> str:
        """Streaming response: calls on_token(delta) per content delta and
        returns the accumulated text. Never raises."""
        if requests is None:
            return self.fallback_response(user_text)
        messages = self._build_messages(user_text, history, context)
        payload = {
            "model": self._cfg.brain.model,
            "messages": messages,
            "temperature": float(self._cfg.brain.temperature),
            "max_tokens": int(self._cfg.brain.max_tokens),
            "stream": True,
        }
        self._maybe_keep_alive(payload)
        try:
            resp = self._post(payload, stream=True)
            resp.raise_for_status()
        except (requests.RequestException, OSError, ValueError) as exc:
            self._logger.warning("LLM stream request failed: %s", exc)
            return self.fallback_response(user_text)
        chunks: list[str] = []
        try:
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue  # malformed SSE line — skip gracefully
                try:
                    delta = chunk["choices"][0]["delta"].get("content")
                except (KeyError, IndexError, TypeError):
                    continue
                if delta:
                    chunks.append(str(delta))
                    try:
                        on_token(str(delta))
                    except Exception as exc:  # UI callback boundary; don't break streaming
                        self._logger.warning("on_token callback failed: %s", exc)
        finally:
            try:
                resp.close()
            except Exception as exc:  # never mask the accumulated result
                self._logger.warning("error closing stream: %s", exc)
        text = "".join(chunks).strip()
        return text or self.fallback_response(user_text)

    def fallback_response(self, user_text: str) -> str:
        """Friendly message when no backend/model is available."""
        if self._cfg.brain.backend == "ollama":
            return (
                "My brain is offline — I can't reach Ollama right now, so the model "
                "may still be downloading. Local commands still work: try 'open chrome', "
                "'play music', 'what's the weather', or 'set a timer for 5 minutes'. "
                "To use Nemotron 3.5 Lightning, run: `ollama pull nemotron:3.5b-instruction-fast`"
            )
        return (
            "My brain is offline right now — no AI backend is configured. Local commands "
            "still work: try 'open chrome', 'search python tutorial', or 'take a note buy milk'."
        )

    # ------------------------------------------------------------ internals
    def _maybe_keep_alive(self, payload: dict) -> None:
        """Ollama unloads idle models after ~5 min; keep the local model hot."""
        if self._cfg.brain.backend == "ollama":
            payload["keep_alive"] = "30m"

    def _build_messages(self, user_text: str, history: Optional[list[dict]],
                        context: str = "") -> list[dict]:
        messages: list[dict] = [{"role": "system", "content": self.system_prompt()}]
        if context:
            messages.append({"role": "system", "content": context})
        if history:
            cap = max(int(self._cfg.max_chat_history), 1)
            messages.extend(history[-cap:])
        messages.append({"role": "user", "content": user_text})
        return messages

    def _post(self, payload: dict, stream: bool) -> "Any":
        base = (self._cfg.brain.base_url or "").strip().rstrip("/")
        if not base:
            base = f"{OLLAMA_BASE_URL}/v1"
        url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json"}
        key = (self._cfg.brain.api_key or "").strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return requests.post(url, json=payload, headers=headers, timeout=180, stream=stream)
