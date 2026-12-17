"""NEMESIS extension: control the local music player by voice/text.

Intercepts music intents ("play music", "play <song>", "pause", "resume",
"next song", "previous song", "stop", volume) and drives the shared pygame
controller from ``assistant.music.player`` IN-PROCESS — no separate process,
no Deezer/YouTube deep links. Runs before the built-in handlers, so it must
be careful to return None for intents that belong elsewhere (e.g. "play ...
on youtube", "open spotify/deezer").

When "play <song>" has no local match, the song is downloaded from YouTube
(ytsearch1) into Media/ and then played locally — the file persists so future
requests play instantly with no re-download.
"""
from __future__ import annotations

import os
import re
import threading
import time
from difflib import SequenceMatcher
from typing import Any, Callable, Optional

from assistant.config import PROJECT_DIR
from assistant.core.commands import CommandResult
from assistant.downloader.downloader import DownloadError, Downloader
from assistant.music.player import controller, detect_library
from assistant.util import get_logger

log = get_logger("music.music_controller")

# Phrases that mean "play the whole library".
_PLAY_MUSIC = ("play music", "play some music", "play my music", "play the music",
               "play some songs", "play my songs", "play songs", "play a song",
               "play something")

# Special tokens that must NOT be treated as a song name.
_SPECIAL = (
    "next song", "next track", "next", "skip", "skip song", "skip track",
    "previous song", "previous track", "prev song", "prev track", "go back",
    "resume", "resume music", "resume playing", "continue playing",
    "stop", "stop music", "stop playing", "pause", "pause music",
    "spotify", "deezer", "a video", "the video", "this video", "some video",
    "my videos", "video", "on youtube", "youtube", "playlist", "favorites",
    "favourites", "liked songs", "volume up", "volume down", "max volume",
    "min volume", "mute", "unmute",
)

# Volume verbs -> target fraction.
_VOLUME_UP = ("volume up", "louder", "increase volume", "turn it up",
              "turn up the volume", "turn the volume up", "raise the volume",
              "crank it up", "crank the volume")
_VOLUME_DOWN = ("volume down", "quieter", "decrease volume", "lower volume",
                "turn it down", "turn down the volume", "turn the volume down",
                "lower the volume")
_VOLUME_MAX = ("max volume", "maximum volume", "full volume", "crank it to max",
               "volume to the max")
_VOLUME_MIN = ("min volume", "minimum volume", "volume to zero", "mute everything")
_VOLUME_MUTE = ("mute", "volume mute", "unmute", "silence", "mute the volume",
                "mute sound", "turn off sound")

# Pending "did you mean <song>?" confirmation: {path, armed_at}. The extension
# module persists across handle() calls, so a module-level slot survives the
# user's single "yes"/"no" follow-up turn. Mirrors the executor's _pending_power.
_PENDING_MUSIC: Optional[dict] = None
_CONFIRM_TTL = 30.0  # seconds to answer before the prompt expires
_YES = ("yes", "yeah", "yep", "ok", "okay", "sure", "do it", "go ahead",
        "confirm", "yes please", "play it", "play that")
_NO = ("no", "nope", "no thanks", "no thank you", "cancel", "cancel that",
       "nevermind", "never mind", "forget it", "no don't", "on youtube",
       "on youtube then", "search youtube")


def _strip_play(text: str) -> str:
    """Strip a leading 'play ' / 'please play ' verb."""
    for prefix in ("please play ", "play "):
        if text.startswith(prefix):
            return text[len(prefix):].strip()
    return text


def _strip_article(text: str) -> str:
    """Strip a leading 'my/the/a ' article for filename matching."""
    low = text.lower()
    for prefix in ("my ", "the ", "a "):
        if low.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix):].strip()
    return text


_STOP_TOKENS = {
    "the", "and", "a", "an", "of", "official", "audio", "video", "remastered",
    "lyrics", "hd", "full", "mv", "feat", "ft", "explicit", "lyric", "song",
    "music", "track", "neighbourhood", "neighborhood",
}
# Confidence tiers: >= HIGH is played automatically, >= LOW is confirmed.
_HIGH_CONF = 0.50
_LOW_CONF = 0.15


def _name_tokens(stem: str) -> list[str]:
    """Meaningful words in a filename stem (drops stop words / filler)."""
    return [w for w in re.findall(r"[a-z']+", stem.lower()) if w not in _STOP_TOKENS]


def _resolve_song(query: str) -> tuple[Optional[str], str]:
    """Match ``query`` against the local library, returning ``(path, tier)``.

    ``tier`` is one of:
      - ``"exact"``  — substring hit, play immediately.
      - ``"high"``   — strong fuzzy hit (same first letter, close spelling).
                      Play immediately.
      - ``"low"``    — plausible hit (mishearing / typo), confirm first.
      - ``""``       — no local candidate; caller falls through elsewhere.

    The ``"low"`` tier exists for speech-to-text mishearings ("the voyage"
    when the user said "void") — we ask before playing a wrong song.
    """
    library = detect_library()
    if not library:
        return None, ""

    def stem_of(path: str) -> str:
        return os.path.splitext(os.path.basename(path))[0]

    q = query.lower().strip()
    for path in library:
        base = os.path.basename(path).lower()
        stem = stem_of(path)
        if q and (q in base or q in stem):
            return path, "exact"

    for pfx in ("my ", "the ", "a "):
        if q.startswith(pfx):
            q = q[len(pfx):].strip()
    qwords = [w for w in re.findall(r"[a-z']+", q) if w not in _STOP_TOKENS]
    if not qwords:
        return None, ""

    best: tuple[Optional[str], float] = (None, 0.0)
    for path in library:
        toks = _name_tokens(stem_of(path))
        for qw in qwords:
            if not qw:
                continue
            for tok in toks:
                if qw[0] != tok[0]:
                    continue  # first-letter gate kills most false positives
                if abs(len(qw) - len(tok)) > 3:
                    continue
                ratio = SequenceMatcher(None, qw, tok).ratio()
                if ratio > best[1]:
                    best = (path, ratio)
    path, ratio = best
    if path is None:
        return None, ""
    if ratio >= _HIGH_CONF:
        return path, "high"
    if ratio >= _LOW_CONF:
        return path, "low"
    return None, ""


def _play_path(path: str) -> None:
    controller.play_playlist([path])


# ---------------------------------------------------------------------------
# Download-and-play: when "play <song>" has no local match, grab it from
# YouTube (top hit, MP3) into Media/ and play it locally.
# ---------------------------------------------------------------------------
_download_lock = threading.Lock()
_downloading = False


def _notifier_of(ctx: Any) -> Optional[Callable[..., None]]:
    return getattr(ctx, "_notifier", None)


def _media_files() -> list[str]:
    media = PROJECT_DIR / "Media"
    if not media.is_dir():
        return []
    return [
        os.path.abspath(os.path.join(media, fn))
        for fn in os.listdir(media)
        if fn.lower().endswith((".mp3", ".m4a", ".mp4", ".webm", ".opus", ".ogg", ".flac", ".wav"))
    ]


def _newest_media_mtime() -> float:
    newest = 0.0
    for p in _media_files():
        try:
            newest = max(newest, os.path.getmtime(p))
        except OSError:
            continue
    return newest


def _matches_query(stem: str, query: str) -> bool:
    """True when a downloaded filename stem plausibly matches the request.

    Splits both into meaningful tokens and requires they share at least two
    significant words OR share a distinctive word with a high match ratio —
    enough to reject an unrelated YouTube video that yt-dlp search occasionally
    returns for a made-up or vague song name.
    """
    stem_toks = set(_name_tokens(stem))
    q_toks = [w for w in re.findall(r"[a-z']+", query.lower()) if w not in _STOP_TOKENS]
    if not q_toks:
        return True  # nothing to match against — allow
    if len(stem_toks.intersection(q_toks)) >= 2:
        return True
    best = 0.0
    for qt in q_toks:
        for st in stem_toks:
            if qt and st and qt[0] == st[0]:
                best = max(best, SequenceMatcher(None, qt, st).ratio())
    return best >= _HIGH_CONF


def _duration_ok(path: str) -> bool:
    """Reject anything that clearly isn't a song (<10s or >10min)."""
    try:
        dur = controller._duration_of(path)
        return 10.0 <= dur <= 600.0
    except Exception:
        return True  # can't measure — don't block on it


def _cleanup_new_files(prev_newest: float) -> None:
    for p in _media_files():
        try:
            if os.path.getmtime(p) > prev_newest:
                os.remove(p)
        except OSError:
            pass


def _download_and_play(query: str, notifier: Optional[Callable[..., None]]) -> None:
    """Download ``query`` (ytsearch1) as MP3 into Media/, verify the result is
    the requested song, and play it. Junk (wrong song / non-song) is removed
    instead of played."""
    prev_newest = _newest_media_mtime()
    _emit_download(query, prev=0.0, status="starting")
    try:
        dler = Downloader(download_dir=str(PROJECT_DIR / "Media"))
        dler.download(
            f"ytsearch1:{query}", "music",
            progress_cb=lambda p: _emit_download(query, p, status="downloading"),
        )
    except DownloadError as exc:
        _say(notifier, f"Couldn't download {_title(query)}: {exc}")
        _emit_download(query, prev=0.0, status="error")
        return
    except Exception as exc:  # noqa: BLE001 - surface anything unexpected
        _say(notifier, f"Sorry, downloading {_title(query)} failed: {exc}")
        _emit_download(query, prev=0.0, status="error")
        return
    _emit_download(query, prev=100.0, status="processing")

    target = None
    for p in _media_files():
        try:
            if os.path.getmtime(p) > prev_newest:
                target = p
                break
        except OSError:
            continue
    if target is None:
        _say(notifier, f"I downloaded {_title(query)} but couldn't find the file to play.")
        _emit_download(query, prev=100.0, status="error")
        return

    stem = os.path.splitext(os.path.basename(target))[0]
    if not _matches_query(stem, query) or not _duration_ok(target):
        _cleanup_new_files(prev_newest)
        _say(notifier, f"I couldn't find '{_title(query)}' to download — nothing played.")
        _emit_download(query, prev=0.0, status="error")
        return

    _play_path(target)
    _emit_download(query, prev=100.0, status="playing", filename=os.path.basename(target))
    _say(notifier, f"Downloaded and playing {os.path.basename(target)}.")


def _title(query: str) -> str:
    return query.strip() or "that song"


def _say(notifier: Optional[Callable[..., None]], msg: str) -> None:
    if notifier is not None:
        try:
            notifier("Music", msg)
        except Exception:
            pass
    else:
        log.info("music download: %s", msg)


# Optional structured event emitter injected by the web backend so download
# progress / playback status can be streamed to the UI. Falls back to the toast
# notifier when absent. Signature: emit(dict) -> None.
_download_emit: Optional[Callable[[dict], None]] = None


def set_download_emit(emit: Optional[Callable[[dict], None]]) -> None:
    """Register an SSE event emitter (payload dict) for UI progress updates."""
    global _download_emit
    _download_emit = emit


def _emit_download(query: str, prev=None, status: str = "", filename: str = "") -> None:
    """Push a download-status event to the UI (best-effort)."""
    if _download_emit is None:
        return
    payload = {"type": "download", "query": _title(query), "status": status,
               "filename": filename}
    if prev is not None:
        pct = getattr(prev, "percent", None)
        if pct is None and isinstance(prev, (int, float)):
            pct = prev
        payload["percent"] = round(float(pct), 1) if pct is not None else None
    try:
        _download_emit(payload)
    except Exception:
        pass


def _start_download(rest: str, notifier: Optional[Callable[..., None]]) -> CommandResult:
    """Kick off an async download-and-play for a non-local 'play <song>'."""
    global _downloading
    with _download_lock:
        if _downloading:
            _say(notifier, "I'm already downloading something — give me a moment.")
            return CommandResult(True, "Downloading in progress — I'll play it when ready.",
                                 action="music:downloading")
        _downloading = True

    # Drop a leading article for a cleaner search ("the softcore" -> "softcore").
    low = rest.lower()
    q = rest
    for pfx in ("the ", "a ", "an ", "my "):
        if low.startswith(pfx) and len(rest) > len(pfx):
            q = rest[len(pfx):].strip()
            break

    def work() -> None:
        global _downloading
        try:
            _download_and_play(q or rest, notifier)
        finally:
            with _download_lock:
                _downloading = False

    threading.Thread(target=work, daemon=True).start()
    return CommandResult(
        True,
        f"Downloading {_title(rest)} — it'll play automatically when ready.",
        action="music:download",
    )


def _pending_music_set(path: str) -> None:
    global _PENDING_MUSIC
    _PENDING_MUSIC = {"path": path, "armed_at": time.time()}


def _pending_music_get() -> Optional[str]:
    global _PENDING_MUSIC
    pending = _PENDING_MUSIC
    if pending is None:
        return None
    if time.time() > pending["armed_at"] + _CONFIRM_TTL:
        _PENDING_MUSIC = None
        return None
    return pending["path"]


def _pending_music_clear() -> None:
    global _PENDING_MUSIC
    _PENDING_MUSIC = None


def _consume_confirmation(t: str) -> Optional[CommandResult]:
    """Resolve a pending 'did you mean <song>?' on the follow-up yes/no turn."""
    path = _pending_music_get()
    if path is None:
        return None
    if any(w == t or t.startswith(w) for w in _YES):
        _pending_music_clear()
        if not controller.ensure_ready():
            return CommandResult(True, "The music player couldn't start its audio engine.",
                                 action="music:unavailable")
        _play_path(path)
        name = os.path.basename(path)
        return CommandResult(True, f"Playing {name}.", action=f"music:play:{path}")
    if any(t == w or t.startswith(w) for w in _NO):
        _pending_music_clear()
        return CommandResult(True, "OK, I won't play that locally.", action="music:confirm_cancel")
    return None


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Return a CommandResult when the text is a local-music intent."""
    t = text.strip().lower()

    result = _consume_confirmation(t)
    if result is not None:
        return result

    # Volume verbs only route to our player when it is actively loaded.
    if any(v in t for v in _VOLUME_UP + _VOLUME_DOWN + _VOLUME_MAX + _VOLUME_MIN + _VOLUME_MUTE):
        if controller.current() is not None:
            if any(v in t for v in _VOLUME_UP):
                controller.set_volume(min(1.0, (controller.now_playing()["volume"] or 0.0) + 0.1))
                return CommandResult(True, "Volume up on the music player.", action="music:volume_up")
            if any(v in t for v in _VOLUME_DOWN):
                controller.set_volume(max(0.0, (controller.now_playing()["volume"] or 0.0) - 0.1))
                return CommandResult(True, "Volume down on the music player.", action="music:volume_down")
            if any(v in t for v in _VOLUME_MAX):
                controller.set_volume(1.0)
                return CommandResult(True, "Volume maxed on the music player.", action="music:volume_max")
            if any(v in t for v in _VOLUME_MIN):
                controller.set_volume(0.0)
                return CommandResult(True, "Volume muted on the music player.", action="music:volume_min")
            if any(v in t for v in _VOLUME_MUTE):
                controller.set_volume(0.0)
                return CommandResult(True, "Muted the music player.", action="music:mute")
        # Not our player — let the built-in volume command handle it.
        return None

    # Transport controls.
    if t in ("pause", "pause music", "pause the music"):
        if not controller.ensure_ready():
            return None
        controller.pause()
        return CommandResult(True, "Paused.", action="music:pause")
    if t in ("resume music", "resume playing", "continue playing", "play the music",
             "resume the music", "continue music", "keep playing", "unpause", "resume"):
        if not controller.ensure_ready():
            return None
        controller.resume()
        return CommandResult(True, "Resuming playback.", action="music:resume")
    if t in ("stop music", "stop the music", "stop playing", "stop"):
        if not controller.ensure_ready():
            return None
        controller.stop()
        return CommandResult(True, "Stopping playback.", action="music:stop")
    if t in ("next song", "next track", "skip", "skip song", "skip track",
             "next", "go to the next song", "go to next song"):
        if not controller.ensure_ready():
            return None
        controller.next_track()
        return CommandResult(True, "Skipping to the next track.", action="music:next")
    if t in ("previous song", "previous track", "prev song", "prev track",
             "go back a song", "go back to the previous song"):
        if not controller.ensure_ready():
            return None
        controller.previous_track()
        return CommandResult(True, "Going back to the previous track.", action="music:previous")

    # "play music" / "play some music" / "play my music".
    if t in _PLAY_MUSIC:
        if not controller.ensure_ready():
            return CommandResult(True, "The music player couldn't start its audio engine — try opening the Deezer app instead.",
                                 action="music:unavailable")
        controller.play_music()
        if controller.current() is None:
            return CommandResult(True, "I couldn't find any local music files. Add some to your Music, Downloads, Desktop or Documents folders.",
                                 action="music:empty")
        return CommandResult(True, "Playing your local music.", action="music:play")

    # "play <song>" — only when it's a real song name, not a special token.
    if t.startswith("play "):
        rest = _strip_play(t)
        if not rest:
            return None
        # Leave YouTube / Deezer / Spotify / video intents to the built-ins.
        if any(s in rest for s in _SPECIAL):
            return None
        if not controller.ensure_ready():
            return None
        path, tier = _resolve_song(rest)
        if tier == "":
            # No local match — download it from YouTube and play locally.
            return _start_download(rest, _notifier_of(ctx))
        if tier == "low":
            _pending_music_set(path)
            name = os.path.basename(path)
            return CommandResult(
                True,
                f"Did you mean '{os.path.splitext(name)[0]}' on your device? "
                f"Say 'yes' to play it locally, or say 'play {rest} on youtube' for the web.",
                action=f"music:confirm:{path}",
            )
        _play_path(path)
        name = os.path.basename(path)
        return CommandResult(True, f"Playing {name}.", action=f"music:play:{path}")

    return None
