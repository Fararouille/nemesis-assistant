"""NEMESIS extension: play music on the Deezer desktop app.

Detects "play <song> on/in deezer" or an explicit deezer.com track/album
link, searches the free public Deezer API, and deep-links to the result so
Windows routes it to the installed Deezer app. Pure deep-link launching with
graceful fallbacks — no OAuth, no streaming, no audio playback.

Note: Deezer deep links only navigate the app's view; they cannot start
playback (verified empirically — SMTC session never loads the target track).
The reply therefore says "opened ... press play" instead of claiming to play.
"""
from __future__ import annotations

import os
import re
from typing import Any, Optional
from urllib.parse import quote

from assistant.core.commands import CommandResult

try:
    import requests
except ImportError:
    requests = None

_SEARCH_URL = "https://api.deezer.com/search?q="
_PLAY_PREFIXES = ("play ", "please play ")
_NO_QUERY_HINTS = (
    "this song", "the current song", "this track", "the current track",
    "current song", "current track",
)
_PLAYLIST_HINTS = ("playlist", "favorites", "favourites", "liked songs")
_APP_DEEPLINK = "deezer://"
_PLAYLIST_RESPONSE = (
    "Playlist sync needs a one-time Deezer developer key — for now I can "
    "open the app. Say 'play <song> on deezer' instead."
)


def _open_link(target: str, ctx: Any) -> bool:
    """Launch ``target`` via os.startfile; fall back to the browser helper."""
    try:
        os.startfile(target)
        return True
    except Exception:
        pass
    try:
        return bool(ctx._open_browser(target))
    except Exception:
        return False


def _clean(text: str) -> str:
    """Strip Deezer filler phrases, the 'play' verb, and stray punctuation."""
    q = text
    for phrase in ("on deezer", "in deezer"):
        q = q.replace(phrase, " ")
    q = re.sub(r"\bdeezer\b", " ", q)
    for prefix in _PLAY_PREFIXES:
        if q.startswith(prefix):
            q = q[len(prefix):]
            break
    return re.sub(r"[^\w\s\-&']+", " ", q).strip()


def _query_from_text(text: str) -> str:
    """Turn '<song> by <artist>' into a precise structured Deezer query.

    Plain Deezer search ranks short/common song words poorly ('her by chase
    atlantic' returns 'Right Here' first), so phrase the search as
    ``track:"<song>" artist:"<artist>"`` when the user names the artist.
    """
    plain = _clean(text)
    parts = re.split(r"\s+by\s+", plain)
    if len(parts) == 2:
        song, artist = (p.strip() for p in parts)
        if song and artist:
            return f'track:"{song}" artist:"{artist}"'
    return plain


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Return a CommandResult when the text is a Deezer deep-link request."""
    # Explicit deep-link URL: deezer.com/track/123 or deezer.com/album/123.
    m = re.search(r"deezer\.com/(track|album)/(\d+)", text)
    if m:
        kind, tid = m.group(1), m.group(2)
        link = f"deezer://www.deezer.com/{kind}/{tid}?autoplay=true"
        if _open_link(link, ctx):
            return CommandResult(True, f"Opening that {kind} on Deezer.",
                                 action=f"deezer:{kind}:{tid}")
        return CommandResult(True, "I couldn't launch Deezer — is it installed?",
                             action=f"deezer:{kind}:{tid}")

    if "on deezer" not in text and "in deezer" not in text:
        return None

    # Playlist / favorites phrasing: no OAuth here — open the app gracefully.
    if any(hint in text for hint in _PLAYLIST_HINTS):
        _open_link(_APP_DEEPLINK, ctx)
        return CommandResult(True, _PLAYLIST_RESPONSE, action="deezer:app")

    q = _query_from_text(text)
    plain = _clean(text)
    if not plain or plain == "this" or any(hint in plain for hint in _NO_QUERY_HINTS):
        _open_link(_APP_DEEPLINK, ctx)
        return CommandResult(
            True, "Opening Deezer — say 'play <song> on deezer' for something specific.",
            action="deezer:app")

    if requests is None:
        _open_link(_APP_DEEPLINK, ctx)
        return CommandResult(True, "Searching needs the 'requests' library — opening Deezer instead.",
                             action="deezer:app")

    # Search the public Deezer API for the first matching track.
    try:
        resp = requests.get(_SEARCH_URL + quote(q), timeout=8)
        resp.raise_for_status()
        data = resp.json().get("data") or []
        if not data and q != plain:
            resp = requests.get(_SEARCH_URL + quote(plain), timeout=8)
            resp.raise_for_status()
            data = resp.json().get("data") or []
        if not data:
            raise ValueError("no results")
        first = data[0]
        track_id = first["id"]
        title = first.get("title") or plain
        artist = (first.get("artist") or {}).get("name") or ""
    except Exception:
        _open_link(_APP_DEEPLINK, ctx)
        return CommandResult(True, "Couldn't find that on Deezer — opening the app",
                             action="deezer:app")

    link = f"deezer://www.deezer.com/track/{track_id}?autoplay=true"
    if not _open_link(link, ctx):
        return CommandResult(True, "I couldn't launch Deezer — is it installed?",
                             action=f"deezer:track:{track_id}")
    artist_part = f" by {artist}" if artist else ""
    return CommandResult(True, f"Opened {title}{artist_part} in Deezer — press play to start it.",
                         action=f"deezer:track:{track_id}")
