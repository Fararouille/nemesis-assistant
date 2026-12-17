"""Command-feature extensions for NEMESIS.

Each module in this package implements a single voice/command feature and
exposes one function::

    def handle(text: str, ctx) -> Optional[CommandResult]:
        \"\"\"Return a CommandResult if this extension owns ``text``, else None.\"\"\"

``ctx`` is the live ``CommandExecutor`` — use its public-ish helpers:
``ctx._cfg`` (AppConfig), ``ctx._memory``, ``ctx._notifier(title, msg)``
(toast + spoken nudge), ``ctx._clipboard``, ``ctx._open_browser(url)``,
``ctx._startfile(name)``, ``ctx._press_key(vk)``, ``ctx._set_clipboard(text)``,
``ctx._resolve_local_media(...)``. Import ``CommandResult`` from
``assistant.core.commands``.

Rules:
- Return ``None`` unless the intent is UNAMBIGUOUSLY yours — extensions run
  BEFORE all built-in handlers, so greediness shadows existing commands.
- Never raise: the dispatcher swallows exceptions per module.
- ``text`` is already lowercased and prefix-stripped.
"""
from __future__ import annotations

import importlib
import pkgutil
from typing import Any, Callable, Optional

CommandResult = None  # resolved lazily to avoid circular imports


def _load() -> list[Callable[[str, Any], Optional[Any]]]:
    handlers: list[Callable[[str, Any], Optional[Any]]] = []
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{mod.name}")
            fn = getattr(module, "handle", None)
            if callable(fn):
                handlers.append(fn)
        except Exception:  # one broken extension must not kill the app
            continue
    return handlers


_HANDLERS = sorted(_load(), key=lambda fn: fn.__module__)


def dispatch_extensions(text: str, ctx) -> Optional[Any]:
    """Run every loaded extension in order; first match wins. Never raises."""
    for fn in _HANDLERS:
        try:
            result = fn(text, ctx)
        except Exception:
            continue
        if result is not None:
            return result
    return None
