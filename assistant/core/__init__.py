"""NEMESIS core module — memory (learn-mode fact store), local commands,
and the LLM brain backend.

Public API contract consumed by the rest of the app:

- Memory: persistent facts about the user (JSON store).
- CommandExecutor / CommandResult: instant local command handling.
- Brain: Ollama / OpenAI-compatible LLM backend.
"""
from .memory import Memory
from .commands import CommandExecutor, CommandResult
from .brain import Brain

__all__ = ["Memory", "CommandExecutor", "CommandResult", "Brain"]
