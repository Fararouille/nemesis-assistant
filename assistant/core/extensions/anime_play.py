"""NEMESIS extension: play anime episodes from the anime-sama catalogue.

Owns commands shaped "play <anime> [season N | saison N] [episode N | ep N |
épisode N]" plus "s2e5" shorthands. Resolves the series against the
catalogue, picks the requested season/language and returns an
``anime:play:path|season|lang|episode`` action that the web backend turns
into an SSE event the Anime app panel plays. The phrase must carry an
episode/season/anime marker, so plain "play <song>" keeps routing to the
music player.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from assistant.core.commands import CommandResult

_PLAY_PREFIXES = ("play ", "please play ", "watch ")
_MARKER_RE = re.compile(r"\b(?:episode|épisode|e[ps]\b|season|saison|anime)\b",
                        re.IGNORECASE)
_EP_SEASON_RE = re.compile(r"(\d+)\s*[eE]\s*(\d+)")
_EP_RE = re.compile(r"\b(?:épisode|episode|ep)\s*(\d+)", re.IGNORECASE)
_SEASON_RE = re.compile(r"\b(?:saison|season)\s*(\d+)", re.IGNORECASE)
_STRIP_RE = re.compile(
    r"\b(?:please|play|watch|episode|épisode|season|saison|anime)\b",
    re.IGNORECASE)

_LABEL_SEASON = {"saison1": "season 1", "saison2": "season 2",
                 "saison3": "season 3", "saison4": "season 4",
                 "saison5": "season 5", "saison6": "season 6",
                 "saison7": "season 7", "saison8": "season 8",
                 "saison9": "season 9"}


def _parse(text: str) -> tuple[str, int, int]:
    """Extract (search query, season_number, episode_number) from command."""
    m_se = _EP_SEASON_RE.search(text)
    m_ep = _EP_RE.search(text)
    m_seas = _SEASON_RE.search(text)
    if m_se:
        season_num, episode = int(m_se.group(1)), int(m_se.group(2))
    else:
        season_num = int(m_seas.group(1)) if m_seas else 0
        episode = int(m_ep.group(1)) if m_ep else 0
    q = _STRIP_RE.sub(" ", text)
    q = re.sub(r"(\d+)\s*[eE]\s*(\d+)", " ", q)
    q = q.replace("s2e", " ").replace("s01e", " ")
    q = re.sub(r"\s*\d+\s*", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" -–—")
    return q, season_num, episode


def _lang_from(seasons: list[dict], text: str) -> str:
    langs = (seasons[0].get("langs") or ["vostfr"]) if seasons else ["vostfr"]
    pref = "vf" if re.search(r"\bvf\b", text) else "vostfr"
    return pref if pref in langs else langs[0]


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    t = (text or "").strip().lower()
    if not any(t.startswith(p) for p in _PLAY_PREFIXES):
        return None
    if not _MARKER_RE.search(t):
        return None

    q, season_num, episode = _parse(t)
    if not q:
        return None

    try:
        from assistant import anime as am
        results = am.search_anime(q, limit=8)
    except Exception:
        return CommandResult(
            True, "I couldn't reach the anime catalogue right now — try "
                  "again in a moment or open the Anime app.", action="anime:unavailable")
    if not results:
        return CommandResult(
            True, f"I couldn't find an anime matching '{q}'. Open the Anime "
                  "app in the apps bar to browse the catalogue.",
            action="anime:notfound")

    path, title = results[0]["path"], results[0]["title"]
    try:
        data = am.anime_seasons(path)
        seasons = list(data.get("seasons") or [])
    except Exception:
        return CommandResult(
            True, f"I found {title} but couldn't load its seasons right now.",
            action="anime:unavailable")
    if not seasons:
        return CommandResult(
            True, f"{title} doesn't have any playable seasons on anime-sama yet.",
            action="anime:empty")

    if season_num > 0:
        season = next((s for s in seasons if s["name"] == f"saison{season_num}"),
                      None)
        if season is None:
            have = ", ".join(_LABEL_SEASON.get(s["name"], s["name"])
                             for s in seasons)
            return CommandResult(
                True, f"{title} doesn't have season {season_num} — available: {have}.",
                action="anime:seasons")
    else:
        season = seasons[0]

    lang = _lang_from(seasons, t)
    try:
        eps = am.get_episodes(path, season["name"], lang)
        total = int(eps.get("total") or 0)
    except Exception:
        return CommandResult(
            True, f"I couldn't load {title} {season['name']} right now.",
            action="anime:unavailable")

    if episode <= 0:
        episode = 1
    if total > 0 and episode > total:
        return CommandResult(
            True, f"{title} {season['name'].replace('saison', 'season ')} "
                  f"has {total} episodes — say up to episode {total}.",
            action="anime:badept")

    label = (f"{title} {_LABEL_SEASON.get(season['name'], season['name'])} — "
             f"episode {episode}")
    return CommandResult(
        True, f"On it — playing {label}.",
        action=f"anime:play:{path}|{season['name']}|{lang}|{episode}")