"""NEMESIS playlist download helpers — Deezer/Spotify scan + direct download.

Provides three functions used by the web backend's playlist queue:

- ``scan_playlist(url)`` — detect the provider and return a normalized track
  list (Deezer via the public API, Spotify via best-effort embed scrape).
- ``try_deemix(arl, deezer_track_id, dest_dir, cancel_event)`` — direct Deezer
  download through the ``deemix`` package using the account's ARL cookie.
  Fully defensive: any failure logs and returns ``None`` so the caller can
  fall back to YouTube.
- ``youtube_fallback(artist, title, dest_dir, progress_cb, cancel_event)`` —
  reuse the existing ``Downloader`` engine to fetch the track from YouTube.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

import requests

from assistant.downloader.downloader import Downloader, DownloadProgress

log = logging.getLogger(__name__)

_DEEZER_HOSTS = {"deezer.com", "deezer.page.link", "link.deezer.com"}
_SPOTIFY_HOST = "open.spotify.com"
_DEEZER_API = "https://api.deezer.com"
_PAGE_LIMIT = 100
_MAX_TRACKS = 1000
_MEDIA_EXTS = {".mp3", ".m4a", ".flac"}


def _deezer_id_from_url(url: str) -> str:
    """Extract the numeric playlist id from a Deezer URL, following short links."""
    parsed = urlparse(url)
    match = re.search(r"/playlist/(\d+)", parsed.path)
    if not match:
        try:
            parsed = urlparse(requests.get(url, timeout=30).url)
        except requests.RequestException as exc:
            raise ValueError("Could not read Deezer playlist link.") from exc
        match = re.search(r"/playlist/(\d+)", parsed.path)
    if not match:
        raise ValueError("Not a Deezer or Spotify playlist link.")
    return match.group(1)


def _clean_display(value: str) -> str:
    return value.replace("\ufffd", "")


def _scan_deezer(url: str) -> dict:
    """Scan a Deezer playlist via the public (no-auth) API."""
    playlist_id = _deezer_id_from_url(url)
    try:
        resp = requests.get(f"{_DEEZER_API}/playlist/{playlist_id}", timeout=30)
        resp.raise_for_status()
        meta = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(f"Could not read Deezer playlist: {exc}") from exc

    if not meta or "id" not in meta:
        raise ValueError("Deezer playlist not found (it may be private or removed).")

    title = _clean_display(str(meta.get("title") or "Untitled"))
    owner = ""
    creator = meta.get("creator") or {}
    if isinstance(creator, dict):
        owner = _clean_display(str(creator.get("name") or ""))
    nb_tracks = int(meta.get("nb_tracks") or 0)

    tracks: list[dict] = []
    index = 0
    while index < min(nb_tracks, _MAX_TRACKS):
        try:
            resp = requests.get(
                f"{_DEEZER_API}/playlist/{playlist_id}/tracks",
                params={"limit": _PAGE_LIMIT, "index": index},
                timeout=30,
            )
            resp.raise_for_status()
            page = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise ValueError(f"Could not read Deezer playlist tracks: {exc}") from exc

        data = page.get("data") or []
        if not data:
            break
        for track in data:
            if not track.get("readable", True):
                continue
            artist = (track.get("artist") or {}).get("name") or ""
            album = (track.get("album") or {}).get("title") or ""
            tracks.append({
                "index": index,
                "id": int(track.get("id") or 0),
                "title": _clean_display(str(track.get("title") or "Untitled")),
                "artist": _clean_display(str(artist)),
                "album": _clean_display(str(album)),
                "duration": int(track.get("duration") or 0),
            })
            index += 1
        if len(data) < _PAGE_LIMIT:
            break

    return {
        "provider": "deezer",
        "id": playlist_id,
        "title": title,
        "owner": owner,
        "total": len(tracks),
        "tracks": tracks,
    }


def _scan_spotify(url: str) -> dict:
    """Best-effort scrape of a Spotify playlist's embed page (no auth)."""
    parsed = urlparse(url)
    match = re.search(r"/playlist/([A-Za-z0-9]+)", parsed.path)
    if not match:
        raise ValueError("Not a Deezer or Spotify playlist link.")
    playlist_id = match.group(1)
    embed_url = f"https://open.spotify.com/embed/playlist/{playlist_id}"
    try:
        resp = requests.get(embed_url, timeout=30)
        resp.raise_for_status()
        html = resp.text
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(
            "Spotify playlist could not be read (it may be private)."
        ) from exc

    tracks: list[dict] = []
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if m:
        try:
            payload = json.loads(m.group(1))
            entity = payload["props"]["pageProps"]["state"]["data"]["entity"]
            track_list = entity.get("trackList") or []
            for i, t in enumerate(track_list):
                if not isinstance(t, dict):
                    continue
                tracks.append({
                    "index": i,
                    "id": None,
                    "title": str(t.get("title") or "Untitled"),
                    "artist": str(t.get("subtitle") or ""),
                    "album": "",
                    "duration": None,
                })
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(
                "Spotify playlist could not be read (it may be private)."
            ) from exc
    else:
        # Fallback: regex over the raw HTML for track name/artist pairs.
        for i, m in enumerate(re.finditer(
            r'"name"\s*:\s*"((?:[^"\\]|\\.)*)"[^{}]*?"artists"\s*:\s*\[\s*\{[^{}]*?"name"\s*:\s*"((?:[^"\\]|\\.)*)"',
            html,
        )):
            title = m.group(1).encode().decode("unicode_escape", errors="ignore")
            artist = m.group(2).encode().decode("unicode_escape", errors="ignore")
            tracks.append({
                "index": i,
                "id": None,
                "title": title,
                "artist": artist,
                "album": "",
                "duration": None,
            })

    if not tracks:
        raise ValueError("Spotify playlist could not be read (it may be private).")

    return {
        "provider": "spotify",
        "id": playlist_id,
        "title": "Spotify Playlist",
        "owner": "",
        "total": len(tracks),
        "tracks": tracks,
    }


def scan_playlist(url: str) -> dict:
    """Detect the provider for ``url`` and return a normalized playlist dict."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Not a Deezer or Spotify playlist link.")
    host = (urlparse(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[len("www."):]
    if host in _DEEZER_HOSTS:
        return _scan_deezer(url)
    if host == _SPOTIFY_HOST:
        return _scan_spotify(url)
    raise ValueError("Not a Deezer or Spotify playlist link.")


class _DeemixListener:
    """Minimal listener for deemix's Downloader (no-op is acceptable)."""

    def send(self, event: str, data: object) -> None:  # noqa: ARG002
        pass


def try_deemix(
    arl: str,
    deezer_track_id: int,
    dest_dir: Path,
    cancel_event: Optional[object] = None,
) -> Optional[Path]:
    """Download a Deezer track directly via ``deemix`` using the ARL cookie.

    Returns the written media file path, or ``None`` on any failure (the
    caller falls back to YouTube). ``cancel_event`` is accepted for API
    symmetry with ``youtube_fallback``; deemix manages its own cancellation.
    """
    try:
        from deezer import Deezer, TrackFormats
        from deemix import generateDownloadObject
        from deemix.downloader import Downloader as DeemixDownloader
        from deemix.settings import load as load_settings
        from deemix.utils import getBitrateNumberFromText

        dz = Deezer()
        if not dz.login_via_arl(arl):
            log.warning("deemix: ARL login failed")
            return None

        settings = load_settings()
        settings["downloadLocation"] = str(dest_dir)
        settings["createAlbumFolder"] = False
        settings["createSingleFolder"] = False
        settings["createPlaylistFolder"] = False
        settings["createArtistFolder"] = False
        settings["createCDFolder"] = False
        settings["createStructurePlaylist"] = False
        settings["saveArtwork"] = False
        settings["saveArtworkArtist"] = False
        settings["logErrors"] = False
        settings["logSearched"] = False
        settings["createM3U8File"] = False
        settings["syncedLyrics"] = False

        bitrate = getBitrateNumberFromText("MP3_320") or TrackFormats.MP3_320
        track = generateDownloadObject(
            dz, f"https://www.deezer.com/track/{deezer_track_id}", bitrate)
        listener = _DeemixListener()
        DeemixDownloader(dz, track, settings, listener).start()

        media = _find_media(dest_dir)
        if not media:
            log.warning("deemix: no media file produced for track %s",
                        deezer_track_id)
            return None
        return media
    except Exception as exc:  # noqa: BLE001 - defensive by contract
        log.warning("deemix download failed for track %s: %s",
                    deezer_track_id, exc)
        return None


def _find_media(dest_dir: Path) -> Optional[Path]:
    """Return the largest media file under ``dest_dir`` (recursive)."""
    best: Optional[Path] = None
    best_size = -1
    try:
        for p in dest_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in _MEDIA_EXTS:
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                if size > best_size:
                    best = p
                    best_size = size
    except OSError:
        return None
    return best


def youtube_fallback(
    artist: str,
    title: str,
    dest_dir: Path,
    progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
    cancel_event: Optional[object] = None,
) -> Path:
    """Download ``artist - title`` from YouTube into ``dest_dir``.

    Reuses the existing ``Downloader`` engine with the established
    ``ytsearch1:`` search-germ convention. Returns the first written file.
    """
    query = f"{artist} {title}".strip()
    dler = Downloader(download_dir=dest_dir)
    written = dler.download(
        f"ytsearch1:{query}",
        "music",
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        output_template="%(title)s.%(ext)s",
    )
    if not written:
        raise ValueError(f"Nothing could be downloaded for {query!r}.")
    return written[0]
