"""NEMESIS extension: multi-language voice commands.

Recognizes a curated set of spoken phrases in French, Spanish, and Italian
and routes them through the normal English command pipeline by re-dispatching
through the executor (``ctx.run``). This gives non-English speakers command
access without touching the built-in English handlers.

The set is intentionally small and high-value: time, date, pause/resume/next
music, open apps, search, help, jokes, and greetings. The UI and brain stay
English; this only adds spoken aliases.
"""
from __future__ import annotations

from typing import Any, Optional

from assistant.core.commands import CommandResult

# phrase (lowercased) -> english command text to re-dispatch.
_ALIASES: dict[str, str] = {
    # French
    "quelle heure est-il": "what time is it",
    "quelle heure est il": "what time is it",
    "ouvre chrome": "open chrome",
    "ouvre spotify": "open spotify",
    "met de la musique": "play music",
    "mets de la musique": "play music",
    "pause la musique": "pause",
    "reprend la musique": "resume music",
    "musique suivante": "next song",
    "cherche sur internet": "search ",
    "quelle est la meteo": "weather in paris",
    "quel temps fait il": "weather",
    "raconte une blague": "tell me a joke",
    "prends une note": "take a note",
    "prend une note": "take a note",
    "bonjour": "hello",
    "aide": "help",
    # Spanish
    "que hora es": "what time is it",
    "abre chrome": "open chrome",
    "abre spotify": "open spotify",
    "pon musica": "play music",
    "pon música": "play music",
    "pausa la musica": "pause",
    "pausa la música": "pause",
    "siguiente cancion": "next song",
    "siguiente canción": "next song",
    "busca en internet": "search ",
    "que tiempo hace": "weather",
    "cuenta un chiste": "tell me a joke",
    "toma una nota": "take a note",
    "hola": "hello",
    "ayuda": "help",
    # Italian
    "che ore sono": "what time is it",
    "apri chrome": "open chrome",
    "apri spotify": "open spotify",
    "metti musica": "play music",
    "metti della musica": "play music",
    "pausa la musica": "pause",
    "prossima canzone": "next song",
    "cerca su internet": "search ",
    "che tempo fa": "weather",
    "racconta una barzelletta": "tell me a joke",
    "prendi una nota": "take a note",
    "ciao": "hello",
    "aiuto": "help",
}

# Aliases that need a trailing argument appended.
_ARG_ALIASES: dict[str, str] = {
    "cherche sur internet ": "search ",
    "busca en internet ": "search ",
    "cerca su internet ": "search ",
    "prends une note ": "take a note ",
    "prend une note ": "take a note ",
    "toma una nota ": "take a note ",
    "prendi una nota ": "take a note ",
    "ouvre ": "open ",
    "abre ": "open ",
    "apri ": "open ",
    "cherche ": "search ",
    "busca ": "search ",
    "cerca ": "search ",
}


def _lookup(text: str) -> Optional[str]:
    """Map a leading foreign phrase (+ optional argument) to English."""
    if text in _ALIASES:
        return _ALIASES[text]
    for prefix, eng in _ARG_ALIASES.items():
        if text.startswith(prefix):
            return eng + text[len(prefix):].strip()
    return None


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Translate a foreign phrase to a command and dispatch; else None."""
    mapped = _lookup((text or "").strip())
    if mapped is None:
        return None
    try:
        result = ctx.run(mapped)
    except Exception:
        return None
    if result is None:
        return None
    return CommandResult(result.handled, result.response, result.action)
