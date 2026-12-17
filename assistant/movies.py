"""TheMovieDB provider for the Movies & Shows app.

TMDB supplies titles/posters/seasons, and playback reuses the same
YouTube-search resolver that the English anime feed uses (yt-dlp + the
server-side HLS/stream proxy), since TMDB has no streaming backend.
"""
from __future__ import annotations

from typing import Any, Optional

from curl_cffi import requests as requests
import yt_dlp

from assistant.anime import anime as _anime_m

_TMDB_BASE = "https://api.themoviedb.org/3"
_IMG_BASE = "https://image.tmdb.org/t/p/w342"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_HEADERS = {"User-Agent": _UA, "Accept": "application/json"}


class MovieError(Exception):
    pass


def _key(cfg: Any) -> str:
    key = (cfg.tmdb_api_key or "").strip() if cfg else ""
    if not key:
        raise MovieError("tmdb_api_key not set — add a key in Settings → Movies & Shows")
    return key


def _tmdb_get(cfg: Any, path: str, **params) -> dict:
    key = _key(cfg)
    params = {k: v for k, v in params.items() if v is not None}
    params["api_key"] = key
    url = _TMDB_BASE + path
    try:
        r = requests.get(url, headers=_HEADERS, params=params, timeout=20)
    except Exception as exc:
        raise MovieError(f"tmdb request failed: {exc}") from exc
    if r.status_code in (401, 403):
        raise MovieError("invalid tmdb_api_key — check Settings → Movies & Shows")
    if r.status_code != 200:
        raise MovieError(f"tmdb error {r.status_code}")
    try:
        return r.json()
    except ValueError as exc:
        raise MovieError("tmdb returned non-JSON") from exc


def _card(item: dict, media_type: str) -> dict:
    rid = item.get("id")
    title = item.get("title") or item.get("name") or ""
    poster = (_IMG_BASE + item["poster_path"]) if item.get("poster_path") else ""
    return {
        "id": rid,
        "type": str(media_type),
        "title": title,
        "poster": poster,
        "overview": (item.get("overview") or "")[:300],
        "year": (item.get("release_date") or item.get("first_air_date") or "")[:4],
    }


def tmdb_trending(cfg: Any, media_type: str = "movie", limit: int = 20) -> list:
    media_type = media_type if media_type in ("movie", "tv") else "movie"
    data = _tmdb_get(cfg, f"/{media_type}/popular", page=1)
    return [_card(i, media_type) for i in (data.get("results") or [])][:limit]


def tmdb_search(cfg: Any, query: str, media_type: str = "tv", limit: int = 20) -> list:
    media_type = media_type if media_type in ("movie", "tv") else "tv"
    data = _tmdb_get(cfg, "/search/multi", query=query, language="en-US", page=1)
    out = []
    for i in data.get("results") or []:
        mt = i.get("media_type") or media_type
        if mt not in ("movie", "tv"):
            continue
        out.append(_card(i, mt))
        if len(out) >= limit:
            break
    return out


def tmdb_details(cfg: Any, media_type: str, tmdb_id: int) -> dict:
    media_type = media_type if media_type in ("movie", "tv") else "movie"
    data = _tmdb_get(cfg, f"/{media_type}/{tmdb_id}", language="en-US")
    return _card(data, media_type)


def tmdb_seasons(cfg: Any, media_type: str, tmdb_id: int) -> dict:
    media_type = media_type if media_type in ("movie", "tv") else "movie"
    if media_type == "movie":
        det = tmdb_details(cfg, "movie", tmdb_id)
        det["seasons"] = [{"name": "movie", "season_number": 1,
                           "episodes": [{"ep": 1, "title": det.get("title") or "Movie"}]}]
        return det
    data = _tmdb_get(cfg, f"/tv/{tmdb_id}", language="en-US")
    card = _card(data, "tv")
    seasons = []
    for s in data.get("seasons") or []:
        sn = s.get("season_number")
        if sn is None or sn < 1:
            continue
        eps = _tmdb_get(cfg, f"/tv/{tmdb_id}/season/{sn}", language="en-US")
        ep_list = [{"ep": e.get("episode_number", 0),
                    "title": e.get("name") or "",
                    "poster": (_IMG_BASE + e["still_path"]) if e.get("still_path") else ""}
                   for e in (eps.get("episodes") or [])
                   if e.get("episode_number")]
        seasons.append({"name": s.get("name") or f"Season {sn}",
                        "season_number": sn,
                        "episodes": ep_list})
    card["seasons"] = seasons
    return card


# Full-length episode detection (seconds). Real full episodes/movies are long;
# clips, scenes, reactions and compilations are short, so a duration window
# filters most junk while still accepting both half-hour and hour-long shows.
_EP_MIN, _EP_MAX = 18 * 60, 95 * 60
_MOVIE_MIN, _MOVIE_MAX = 75 * 60, 3 * 3600
_CLIP_MARKERS = ("reaction", "recap", "clip", "scene", "trailer", "compilation",
                 "all episodes", "all season", "full season", "best moments",
                 "best scene", "satisfying", "bloopers", "highlight", "intro",
                 "opening", "ending", "song", "ambience", "meme", "edit",
                 "5 minutes", "10 minutes", "summary", "explained", "ranking",
                 "top ", "every ", "best of", "season 1 in", "series recap",
                 "watch now", "about this")


def _normalize(text: str) -> str:
    import re as _re
    t = _re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return _re.sub(r"\b(the|a|an)\b", " ", t).strip()


def _title_matches(candidate: str, title: str) -> bool:
    cand = _normalize(candidate or "")
    tgt = _normalize(title or "")
    if not tgt:
        return False
    if not cand:
        return False
    return tgt in cand or cand in tgt


def _is_clip_like(vtitle: str) -> bool:
    vt = (vtitle or "").lower()
    return any(m in vt for m in _CLIP_MARKERS)


def _duration_score(duration: int, is_movie: bool) -> int:
    lo, hi = (_MOVIE_MIN, _MOVIE_MAX) if is_movie else (_EP_MIN, _EP_MAX)
    if lo <= duration <= hi:
        return 100
    if duration >= hi - 30 * 60:  # slightly over-length (double episode)
        return 40
    if duration >= lo - 5 * 60:  # barely short of a real episode
        return 20
    return 0


def _episode_matches(candidate_title: str, title: str, season: int,
                     episode: int) -> int:
    """0 = no match, 1 = show match, 2 = explicit season-episode match."""
    if not _title_matches(candidate_title, title):
        return 0
    if not (season and episode):
        return 1
    # Prefer an explicit "S01E01" / "S1 E1" / "season 1 episode 1" marker so a
    # title like "S01E06" is never confused with episode 1.
    import re as _re
    vt = (candidate_title or "").lower()
    pat = _re.compile(
        rf"\bs?\s*{season}\s*e\s*{episode}\b"           # S1E1 / s01e01
        rf"|\bseason\s+{season}\s+episode\s+{episode}\b"  # season 1 episode 1
        rf"|\bepisode\s+{episode}\b"                       # episode 1
    )
    if pat.search(vt):
        return 2
    return 1


def _resolve_feed(title: str, *, season: int = 0, episode: int = 0,
                  is_movie: bool = False, timeout: float = 40.0) -> dict:
    """Pick a *real, full-length* YouTube video for a show episode or movie.

    Unlike a bare first-hit search (which returns random clips), this fetches
    several results, rejects clip-like/short videos, verifies the title against
    the requested show/movie (+ season/episode when known), and ranks the best
    full-length candidate. Falls back to the top playable result only if no
    candidate passes the full-length checks.
    """
    if is_movie:
        query = f"{title} full movie"
    else:
        query = (f"{title} S{season:02d}E{episode:02d} "
                 f"full episode english".strip())
    try:
        with yt_dlp.YoutubeDL({"noplaylist": True, "quiet": True,
                               "no_warnings": True, "ignoreerrors": True}) as ydl:
            info = ydl.extract_info("ytsearch9:" + query, download=False) or {}
    except Exception as exc:
        raise MovieError(f"youtube search failed: {exc}") from exc
    entries = [e for e in (info.get("entries") or [])
               if isinstance(e, dict) and e.get("id") and e.get("duration")]
    if not entries and info.get("id"):
        entries = [info]
    if not entries:
        raise MovieError(f"no youtube results for '{query}'")

    scored = []
    for e in entries:
        media = _anime_m._best_media(e)
        if not media["video"]:
            continue
        vtitle = e.get("title") or ""
        dur = e.get("duration") or 0
        score = 0
        match = _episode_matches(vtitle, title, season, episode) \
            if not is_movie else (1 if _title_matches(vtitle, title) else 0)
        score += match * 200
        score += _duration_score(dur, is_movie)
        if _is_clip_like(vtitle):
            score -= 300
        if is_movie and match and dur < _MOVIE_MIN:
            score -= 200  # short "movie" that matches the title is a clip/edit
        if dur < 5 * 60:
            score -= 50  # very short -> likely a clip/scene
        scored.append((score, dur, e, vtitle))

    # Highest score first; tiebreak by closest to a typical episode length.
    typical = 45 * 60 if not is_movie else 115 * 60
    scored.sort(key=lambda s: (-s[0], abs(s[1] - typical)))
    best = next((x for x in scored if x[0] >= 200), None) or scored[0]
    _, _, entry, vtitle = best

    media = _anime_m._best_media(entry)
    if not media["video"]:
        raise MovieError(f"no playable media for '{query}'")
    url = media["video"]
    return {
        "url": url,
        "audio_url": media["audio"] or "",
        "ext": "m3u8" if ".m3u8" in url.lower() else url.rsplit(".", 1)[-1],
        "via": "youtube",
        "host": "www.youtube.com",
        "headers": {},
        "source_title": vtitle or "",
        "source_duration": entry.get("duration") or 0,
        "source_id": entry.get("id") or "",
    }


def tmdb_play(cfg: Any, media_type: str, tmdb_id: int,
              season: int = 1, episode: int = 1) -> dict:
    media_type = media_type if media_type in ("movie", "tv") else "movie"
    det = tmdb_details(cfg, media_type, tmdb_id)
    title = det.get("title") or ""
    if media_type == "movie":
        return _resolve_feed(title, is_movie=True)
    return _resolve_feed(title, season=season, episode=episode)