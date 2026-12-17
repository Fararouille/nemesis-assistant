"""Anime player backend: anime-sama.to catalogue scraper + stream resolver.

anime-sama.to is a *referencing* site (it hosts no videos): for each
anime/season/language folder it serves a tiny ``episodes.js`` containing
1-8 arrays (one per "lecteur" / mirror host), where array index = episode
number - 1 and each entry is an embed URL pointing at an external video
host (sibnet, sendvid, smoothpre, ansembed, ...). Resolving those embeds
to a real .mp4/.m3u8 feed is the job of :func:`resolve_stream`.

Findings from live probing (2026-09):
- The static catalogue/anime pages are JS-rendered; the real search API is
  ``POST /template-php/defaut/fetch.php {query}`` returning HTML fragments
  with ``class="asn-search-result"`` anchors.
- The anime root page is a template with no series data. Seasons/languages
  are discovered by probing ``episodes.js`` under the folder scheme
  ``/catalogue/{slug}/{season}/{lang}/episodes.js`` (404 => missing).
- The site is Cloudflare-protected: plain `requests` gets TLS-dropped,
  so fetches go through curl_cffi (Chrome TLS impersonation).
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import urlsplit

from curl_cffi import requests as requests  # drop-in API + TLS impersonation

import yt_dlp

BASE_URL = "https://anime-sama.to"
CATALOG_URL = BASE_URL + "/catalogue"
SEARCH_URL = BASE_URL + "/template-php/defaut/fetch.php"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "fr,en;q=0.8"}

_CATALOG_ENTRY_RE = None
_CATALOG_ENTRY_LOCK = threading.Lock()


def _catalog_cards(html: str) -> list[dict]:
    """Parse catalogue HTML into {path, title, poster} entries (deduped)."""
    global _CATALOG_ENTRY_RE
    with _CATALOG_ENTRY_LOCK:
        if _CATALOG_ENTRY_RE is None:
            _CATALOG_ENTRY_RE = re.compile(
                r'<a\b(?=[^>]*href="' + re.escape(CATALOG_URL) + r'/([^/"]+)")'
                r'[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
    seen: set[str] = set()
    out: list[dict] = []
    for m in _CATALOG_ENTRY_RE.finditer(html):
        slug = m.group(1).rstrip("/")
        if not slug or slug in seen:
            continue
        inner = m.group(2)
        img = re.search(r'<img[^>]*src="([^"]+)"', inner)
        alt = re.search(r'<img[^>]*alt="([^"]*)"', inner)
        title = alt.group(1) if alt else slug
        seen.add(slug)
        out.append({"path": slug,
                    "title": re.sub(r"&quot;|&#39;|&amp;", "\"", title),
                    "poster": img.group(1) if img else ""})
    return out

LANG_ORDER = ("vostfr", "vf", "vf1", "vf2", "va", "var", "vkr", "vcn",
              "vqc", "vj")
SEASON_ORDER = ("saison1", "saison2", "saison3", "saison4", "saison5",
                "saison6", "saison7", "saison8", "saison9", "film", "oav",
                "special")

_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_CACHE_TTL = 10 * 60.0

_MISSING_MARKERS = ("Acc\xe8s Introuvable", "Acces Introuvable")


class AnimeError(Exception):
    """Raised when the site or an embed cannot be reached/parsed."""


def _cached(key: str) -> Optional[Any]:
    with _cache_lock:
        hit = _cache.get(key)
    if hit and (time.time() - hit[0]) < _CACHE_TTL:
        return hit[1]
    return None


def _store(key: str, value: Any) -> None:
    with _cache_lock:
        _cache[key] = (time.time(), value)
        if len(_cache) > 512:
            for old in sorted(_cache, key=lambda k: _cache[k][0])[:128]:
                del _cache[old]


def http_get(url: str, timeout: float = 20.0) -> str:
    """Fetch a page as text with Chrome impersonation; raise AnimeError."""
    try:
        resp = requests.get(url, headers=HEADERS, impersonate="chrome",
                            timeout=timeout)
    except Exception as exc:  # network-level failures
        raise AnimeError(f"unreachable: {exc}") from exc
    if resp.status_code != 200:
        raise AnimeError(f"HTTP {resp.status_code} for {url}")
    text = resp.text
    if any(mark in text for mark in _MISSING_MARKERS):
        raise AnimeError(f"page missing: {url}")
    return text


def _probe_eps(url: str, timeout: float = 10.0) -> bool:
    """True only when the URL serves a real episodes.js (has ``var epsN``).

    Status alone is not enough: season folders that do not exist can answer
    200 with a missing-page body, so existence = actual episode data.
    """
    try:
        body = http_get(url, timeout=timeout)
    except AnimeError:
        return False
    return "var eps" in body


# ---------------------------------------------------------------- search

def search_anime(query: str, limit: int = 20) -> list[dict]:
    """Live search on anime-sama (returns title/poster/path)."""
    try:
        resp = requests.post(SEARCH_URL, headers=HEADERS,
                             data={"query": query}, impersonate="chrome",
                             timeout=20)
    except Exception as exc:
        raise AnimeError(f"unreachable: {exc}") from exc
    html = resp.text
    results: list[dict] = []
    for m in re.finditer(
            r'<a\b(?=[^>]*class="[^"]*asn-search-result[^"]*")'
            r'[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            html, re.DOTALL | re.IGNORECASE):
        href, inner = m.group(1), m.group(2)
        slug = href.rstrip("/").rsplit("/", 1)[-1]
        if not slug or not re.match(r"^[A-Za-z0-9\-_%]+$", slug):
            continue
        img = re.search(r'<img[^>]*src="([^"]+)"', inner)
        t = re.search(r'<h3[^>]*class="[^"]*asn-search-result-title[^"]*"'
                      r'[^>]*>(.*?)</h3>', inner, re.DOTALL | re.IGNORECASE)
        title = re.sub(r"<[^>]+>", "", t.group(1)).strip() if t else slug
        results.append({"path": slug, "title": title,
                        "poster": img.group(1) if img else ""})
        if len(results) >= limit:
            break
    return results


# ---------------------------------------------------------------- recommend

def recommend_anime(limit: int = 24) -> list[dict]:
    """Popular/trending shows straight from the anime-sama catalogue page."""
    try:
        html = http_get(CATALOG_URL, timeout=30)
    except AnimeError:
        return []
    return _catalog_cards(html)[:limit]


# ---------------------------------------------------------------- seasons

def _episodes_js_url(path: str, season: str, lang: str) -> str:
    return f"{CATALOG_URL}/{path}/{season}/{lang}/episodes.js"


def _langs_for(path: str, season: str) -> list[str]:
    """Working languages for one season, by probing episodes.js in parallel."""
    with ThreadPoolExecutor(max_workers=min(len(LANG_ORDER), 10)) as pool:
        hits = list(pool.map(
            lambda lang: (lang, _probe_eps(_episodes_js_url(path, season, lang),
                                           timeout=8)),
            LANG_ORDER))
    return [lang for lang, ok in hits if ok]


def _anime_meta(path: str) -> tuple[str, str]:
    """Title + poster from the default season/language page if reachable."""
    for season in ("saison1", "special", "film", "oav"):
        url = f"{CATALOG_URL}/{path}/{season}/vostfr/"
        try:
            html = http_get(url, timeout=15)
        except AnimeError:
            continue
        t = re.search(r'<h3[^>]*id="titreOeuvre"[^>]*>(.*?)</h3>',
                      html, re.DOTALL | re.IGNORECASE)
        title = (re.sub(r"<[^>]+>", "", t.group(1)).strip()
                 if t else path)
        p = re.search(r'<img[^>]*id="imgOeuvre"[^>]*src="([^"]+)"',
                      html, re.IGNORECASE)
        return title, (p.group(1) if p else "")
    return path, ""


def anime_seasons(path: str) -> dict:
    """Discover seasons + available languages by probing episodes.js."""
    cache_key = f"seasons:{path}"
    cached = _cached(cache_key)
    if cached:
        return cached
    title, poster = _anime_meta(path)
    # Probe every season+language in parallel so the total wait is roughly
    # the slowest single probe, not the serial sum (was 55s+).
    opened: dict[str, list[str]] = {}
    with ThreadPoolExecutor(max_workers=16) as pool:
        futs = {pool.submit(_langs_for, path, season): season
                for season in SEASON_ORDER}
        for fut in futs:
            try:
                langs = fut.result()
            except Exception:
                langs = []
            if langs:
                opened[futs[fut]] = langs
    seasons: list[dict] = []
    misses = 0
    for season in SEASON_ORDER:
        langs = opened.get(season, [])
        if langs:
            seasons.append({"name": season, "langs": langs})
            misses = 0
        else:
            misses += 1
            if misses >= 2:
                break
    result = {"path": path, "title": title, "poster": poster,
              "seasons": seasons}
    if seasons:
        _store(cache_key, result)
    return result


# ---------------------------------------------------------------- episodes

def get_episodes(path: str, season: str = "saison1",
                 lang: str = "vostfr") -> dict:
    """Episode mirror table for one season+language folder.

    Returns {"title", "poster", "season", "lang", "total", "mirrors"}
    where mirrors[lecteur-1][episode-1] is an embed URL (or "" when the
    lecteur has no link for that episode).
    """
    cache_key = f"eps:{path}:{season}:{lang}"
    cached = _cached(cache_key)
    if cached:
        return cached
    js = http_get(_episodes_js_url(path, season, lang))
    if "var eps" not in js:
        raise AnimeError(f"no episodes data: {path}/{season}/{lang}")
    mirrors: list[list[str]] = []
    for m in re.finditer(r'var\s+eps(\d+)\s*=\s*\[(.*?)\];', js,
                         re.DOTALL):
        arr_index = int(m.group(1)) - 1
        entries = re.findall(r"'([^']*)'", m.group(2))
        while len(mirrors) <= arr_index:
            mirrors.append([])
        mirrors[arr_index] = entries
    mirrors = [m for m in mirrors if m]
    title, poster = path, ""
    meta = _cached("meta:" + path)
    if meta:
        title, poster = meta
    else:
        title, poster = _anime_meta(path)
        _store("meta:" + path, (title, poster))
    result = {
        "path": path, "season": season, "lang": lang,
        "title": title, "poster": poster,
        "total": max((len(m) for m in mirrors), default=0),
        "mirrors": mirrors,
    }
    _store(cache_key, result)
    return result


# ---------------------------------------------------------------- resolve

_DL_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    # YouTube refuses the bare "best" selector ("Requested format is not
    # available"); it needs the merged best-video+best-audio form instead.
    "format": "bestvideo*+bestaudio/best",
    "socket_timeout": 20,
    "http_headers": HEADERS,
}


def _best_url(info: dict) -> str:
    return _best_media(info)["video"]


def _best_media(info: dict) -> dict:
    """Best playable (video url, audio url) pair for a youtube entry.

    YouTube serves video and audio as separate DASH streams, so picking only a
    video rendition yields a silent picture. Video is capped at 720p (1080p60
    ~0.8 MB/s exceeds this machine's ~1 MB/s googlevideo throughput and stalls);
    audio is the best audio-only m3u8 (233/234 opus/aac) so the HLS proxy can
    bind both into a master playlist the player demuxes. Either may be empty.
    """
    video, audio = "", ""
    if info.get("_type") == "playlist":
        entries = info.get("entries") or []
        if entries:
            info = entries[0]
    url = info.get("url")
    fmts = info.get("formats") or []
    if url and not fmts:
        video = url
    else:
        playable = [f for f in fmts
                    if f.get("protocol") in ("http", "https", "m3u8_native", "m3u8")
                    and f.get("url")
                    and (f.get("vcodec") or "none") not in (None, "none")]
        # YouTube returns low VP9 itags (602 = 144p @ 15fps) first; rank by
        # resolution, then 30/60fps over 15fps, then H.264/VP9 over AV1.
        # Heights above 720 degrade (1080 -> 360) so they only win if no
        # <=720p format exists.
        if playable:
            def _quality(f):
                codec = f.get("vcodec") or ""
                h = f.get("height") or 0
                rank = h if h <= 720 else max(0, 720 - (h - 720))
                return (rank,
                        (f.get("fps") or 0) >= 30,
                        not codec.startswith("av01"),
                        f.get("fps") or 0)
            video = max(playable, key=_quality).get("url", "")
    # Audio-only HLS renditions (yt-dlp reports itag 233/234 with vcodec
    # "none" but no acodec field); prefer the higher itag (234 opus > 233
    # aac). Skip DASH https-only audio so the proxy treats them as playlists.
    audio_fmts = [f for f in fmts
                  if f.get("protocol") in ("m3u8_native", "m3u8")
                  and f.get("url")
                  and (f.get("vcodec") or "none") in (None, "none")
                  and f.get("height") is None]
    if audio_fmts:
        def _a_rank(f):
            try:
                return int(f.get("format_id") or 0)
            except (TypeError, ValueError):
                return 0
        audio = max(audio_fmts, key=_a_rank).get("url", "")
    return {"video": video, "audio": audio}


def _resolve_sendvid(embed_url: str) -> tuple[str, dict[str, str]]:
    html = http_get(embed_url, timeout=20)
    for m in re.finditer(r'<source[^>]+src="([^"]+\.mp4[^"]*)"',
                         html, re.IGNORECASE):
        return m.group(1), {"Referer": embed_url}
    m = re.search(r'https?://[^"\'\s]+\.mp4[^"\'\s]*', html)
    if m:
        return m.group(0), {"Referer": embed_url}
    raise AnimeError("sendvid: no mp4 in embed page")


def _resolve_sibnet(embed_url: str) -> tuple[str, dict[str, str]]:
    # SibnetIE (yt-dlp) understands the /shell.php?videoid= URL directly;
    # the page's og:url counterpart 404s, so don't chase it.
    try:
        with yt_dlp.YoutubeDL(_DL_OPTS) as ydl:
            info = ydl.extract_info(embed_url, download=False) or {}
    except Exception as exc:
        raise AnimeError(f"sibnet: yt-dlp failed on {embed_url}: {exc}") from exc
    url = _best_url(info)
    if not url:
        raise AnimeError("sibnet: no playable format")
    return url, {"Referer": "https://video.sibnet.ru/"}


def _resolve_generic(embed_url: str) -> tuple[str, dict[str, str]]:
    """Pick the first media URL found in the embed page, else yt-dlp."""
    for pat in (r'https?://[^"\'\s]+\.m3u8(?:\?[^"\'\s]*)?',
                r'https?://[^"\'\s]+\.mp4(?:\?[^"\'\s]*)?'):
        try:
            html = http_get(embed_url, timeout=20)
        except AnimeError:
            html = ""
        if html:
            m = re.search(pat, html)
            if m:
                origin = urlsplit(embed_url)
                return m.group(0), {"Referer": f"{origin.scheme}://{origin.netloc}/"}
    try:
        with yt_dlp.YoutubeDL(_DL_OPTS) as ydl:
            info = ydl.extract_info(embed_url, download=False) or {}
    except Exception as exc:
        raise AnimeError(
            f"yt-dlp could not extract {embed_url}: {exc}") from exc
    url = _best_url(info)
    if not url:
        raise AnimeError(f"no playable format for {embed_url}")
    return url, {}


def resolve_stream(embed_url: str) -> dict:
    """Turn an anime-sama mirror embed URL into a playable media URL.

    ``headers`` carries what a server-side proxy must send upstream
    (the browseable Referer that CDNs like sibnet/vidmoly check).
    """
    lowered = embed_url.lower()
    if lowered.rstrip("/").endswith((".mp4", ".webm", ".m3u8")):
        return {"url": embed_url, "ext": embed_url.rsplit(".", 1)[-1],
                "via": "direct", "headers": {}}
    host = embed_url.lower().split("//", 1)[-1].split("/", 1)[0]
    try:
        if "sendvid" in host:
            media, headers, via = _resolve_sendvid(embed_url) + ("sendvid",)
        elif "sibnet" in host:
            media, headers, via = _resolve_sibnet(embed_url) + ("sibnet",)
        else:
            media, headers, via = _resolve_generic(embed_url) + ("generic",)
    except AnimeError:
        media, headers, via = _resolve_generic(embed_url) + ("yt-dlp",)
    ext = "m3u8" if ".m3u8" in media.lower() else media.rsplit(".", 1)[-1]
    return {"url": media, "ext": ext, "via": via, "host": host,
            "headers": headers}


def pick_mirror(embed_lists: list[list[str]], episode: int,
                prefer: Optional[str] = None) -> str:
    """Best available embed for a 1-based episode across the lecteurs."""
    idx = episode - 1
    prefer_lower = prefer.lower() if prefer else ""
    candidates: list[str] = []
    for lecteur in embed_lists:
        if 0 <= idx < len(lecteur) and lecteur[idx]:
            candidates.append(lecteur[idx])
    if prefer_lower:
        for c in candidates:
            if prefer_lower in c.lower():
                return c
    if candidates:
        return candidates[0]
    raise AnimeError(f"no link for episode {episode}")


def resolve_first(embed_lists: list[list[str]], episode: int,
                  prefer: Optional[str] = None) -> dict:
    """Resolve the first mirror that actually yields a playable URL.

    Tries every available mirror for the episode in order (preferred host
    first) and returns the first ``resolve_stream`` result; raises when all
    fail, which the caller surfaces to the UI as a mirror-selection issue.
    """
    idx = episode - 1
    candidates = [lect[idx] for lect in embed_lists
                  if 0 <= idx < len(lect) and lect[idx]]
    if not candidates:
        raise AnimeError(f"no link for episode {episode}")
    if prefer:
        pref = prefer.lower()
        candidates.sort(key=lambda u: 0 if pref in u.lower() else 1)
    errors: list[str] = []
    for embed in candidates:
        try:
            return resolve_stream(embed)
        except AnimeError as exc:
            errors.append(str(exc))
    raise AnimeError(f"no working mirror for episode {episode}: "
                     "; ".join(errors))


def ytsearch_url(query: str, count: int = 1) -> str:
    """yt-dlp search-pseudo-URL for name-based music downloads."""
    return f"ytsearch{max(1, count)}:{query}"


# ---------------------------------------------------------------- English

_EN_QUERY = "{title} {season} episode {episode} english dub full episode"


def _yt_extract(query: str, count: int = 1, timeout: float = 30.0) -> list:
    """Full results of a ytsearch query, else AnimeError."""
    try:
        with yt_dlp.YoutubeDL(dict(_DL_OPTS, noplaylist=True)) as ydl:
            info = ydl.extract_info(ytsearch_url(query, count), download=False) or {}
    except Exception as exc:
        raise AnimeError(f"youtube search failed: {exc}") from exc
    if info.get("_type") != "playlist" or not info.get("entries"):
        raise AnimeError(f"no youtube result for '{query}'")
    return [e for e in info["entries"] if isinstance(e, dict) and e]


def _episode_in_title(episode: int, title: str) -> bool:
    norm = re.sub(r"\s+", " ", title).lower()
    return re.search(rf"(?:^|\D)0*{episode}(?:\s*[.:\-–& ]|$)", norm) is not None


def _candidate_from_entry(entry: dict) -> dict:
    media = _best_media(entry)
    return {
        "id": entry.get("id") or "",
        "title": entry.get("title") or "",
        "duration": entry.get("duration") or 0,
        "channel": entry.get("channel") or "",
        "playable": bool(media["video"]),
        "url": media["video"] or "",
        "audio_url": media["audio"] or "",
        "source_title": entry.get("title") or "",
        "source_duration": entry.get("duration") or 0,
        "source_id": entry.get("id") or "",
    }


def en_episode_candidates(title: str, season_label: str = "",
                          episode: int = 1) -> list:
    """Candidate english feeds for one episode, best match first.

    Fetches several youtube results, flags the ones whose title looks like
    the requested episode, and ranks those ahead of the rest. Returns a
    lean list the UI can surface when auto-picking is unreliable.
    """
    query = _EN_QUERY.format(title=title, season=season_label,
                             episode=episode)
    out: list[dict] = []
    for entry in _yt_extract(query, count=5):
        cand = _candidate_from_entry(entry)
        cand["match"] = bool(cand["source_title"]) and _episode_in_title(episode, cand["source_title"])
        out.append(cand)
    out.sort(key=lambda c: (not c["match"], not c["playable"]))
    return out


def en_episode_url(title: str, season_label: str = "",
                   episode: int = 1, with_subs: bool = True) -> dict:
    """Resolve one episode of ``title`` to a playable english feed.

    Searches YouTube for a full-length english episode and returns the
    yt-dlp playable URL plus the source video's own title/duration so the
    UI can label what actually started playing. When ``with_subs``, also
    resolve a WebVTT english subtitle track (best-effort; None if absent).
    The result mirrors :func:`en_episode_candidates` so the UI can show a
    picker when the top hit does not look like the requested episode.
    """
    candidates = en_episode_candidates(title, season_label, episode)
    if not candidates:
        raise AnimeError("no youtube candidates for requested episode")
    entry = next((c for c in candidates if c["playable"]), candidates[0])
    if not entry.get("playable"):
        raise AnimeError("no playable media for requested episode")
    subtitles = None
    if with_subs:
        try:
            with yt_dlp.YoutubeDL(dict(_DL_OPTS, noplaylist=True)) as ydl:
                info = ydl.extract_info(
                    "https://www.youtube.com/watch?v=" + entry["id"],
                    download=False) or {}
            subtitles = en_subtitles(info)
        except Exception:
            subtitles = None
    return {
        "url": entry.get("url") or "",
        "audio_url": entry.get("audio_url") or "",
        "ext": "m3u8" if ".m3u8" in (entry.get("url") or "").lower() else (entry.get("url") or "").rsplit(".", 1)[-1],
        "via": "youtube",
        "host": "www.youtube.com",
        "headers": {},
        "source_title": entry.get("source_title") or "",
        "source_duration": entry.get("source_duration") or 0,
        "source_id": entry.get("source_id") or "",
        "subtitle_vtt": subtitles,
        "candidates": [c for c in candidates],
    }


def _webvtt(events: list[dict]) -> str:
    """Assemble WebVTT from YouTube json3 caption events."""
    def fmt(ms: float) -> str:
        ms = max(0, int(ms))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h}:{m:02d}:{s:02d}.{ms:03d}"
    lines = ["WEBVTT", ""]
    for ev in events:
        segs = ev.get("segs") or []
        if not segs:
            continue
        text = " ".join("".join(s.get("utf8", "") for s in segs).split())
        if not text:
            continue
        t0 = ev.get("tStartMs") or 0
        t1 = ev.get("tEndMs") or t0 + 2000
        lines += [f"{fmt(t0)} --> {fmt(t1)}", text, ""]
    return "\n".join(lines)


def en_subtitles(entry: dict) -> Optional[str]:
    """English WebVTT subtitles for a youtube entry, else None."""
    url = _find_en_caption(entry)
    if not url:
        return None
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
        events = r.json().get("events") or []
    except Exception:
        return None
    return _webvtt(events) if events else None


def _find_en_caption(entry: dict) -> Optional[str]:
    """First english json3 caption url (auto ASR first, then manual)."""
    for group in ("automatic_captions", "manual_captions", "subtitles"):
        for key, tracks in (entry.get(group) or {}).items():
            if key.lower().startswith("en"):
                for t in tracks or []:
                    if t.get("ext") == "json3" and t.get("url"):
                        return t["url"]
    return None