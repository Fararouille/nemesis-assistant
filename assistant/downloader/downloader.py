"""yt-dlp wrapper: fetch media info and download music/video to disk.

Design notes
------------
* Everything funnels through a single :class:`Downloader` so both the GUI and
  any future Nemesis command share identical behaviour (format selection,
  progress reporting, error handling).
* Audio ("Music") downloads request best-quality audio-only and convert to
  mp3 via ffmpeg. Video ("Video") downloads request best mp4 with up to 1080p,
  letting yt-dlp merge separate video+audio streams with ffmpeg.
* ffmpeg is resolved from ``imageio-ffmpeg``'s bundled static binary, falling
  back to one on PATH. No manual installation required.
* Downloads can be cancelled cooperatively between files via ``cancel_event``.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from assistant.util import get_logger

log = get_logger("downloader")

try:  # yt-dlp is an optional runtime dependency (installed via requirements)
    import yt_dlp
except Exception:  # pragma: no cover - only hit when deps missing
    yt_dlp = None  # type: ignore[assignment]

try:
    import imageio_ffmpeg
except Exception:  # pragma: no cover
    imageio_ffmpeg = None  # type: ignore[assignment]

# Default download location: alongside the project, in a "Media" folder.
DEFAULT_DOWNLOAD_DIR = Path(__file__).resolve().parent.parent.parent / "Media"

# Format labels shown to the user, keyed by the mode passed to Downloader.
FORMAT_LABELS: dict[str, str] = {
    "music": "Music / MP3 (audio only)",
    "video": "Video / MP4 (up to 1080p)",
}


@dataclass
class MediaInfo:
    """Snapshot of a resolvable URL before downloading."""

    url: str
    title: str
    uploader: str = ""
    duration_seconds: Optional[float] = None
    thumbnail: str = ""
    webpage_url: str = ""
    is_playlist: bool = False
    entry_count: Optional[int] = None

    @property
    def duration_text(self) -> str:
        if self.duration_seconds is None:
            return "--:--"
        total = int(self.duration_seconds)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


@dataclass
class DownloadProgress:
    """Delivered to the progress callback for each download."""

    index: int
    total: int
    filename: str
    status: str  # "downloading" | "processing" | "finished"
    downloaded_bytes: int = 0
    total_bytes: Optional[int] = None
    speed: Optional[str] = None
    eta: Optional[str] = None
    percent: Optional[float] = None  # 0..100

    @property
    def percent_text(self) -> str:
        if self.percent is None:
            return "--%"
        return f"{self.percent:.1f}%"


class DownloadError(Exception):
    """Raised for user-facing download failures."""


def get_ffmpeg_path() -> Optional[str]:
    """Return a usable ffmpeg binary path, or ``None`` if none found."""
    if imageio_ffmpeg is not None:
        try:
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    # Fall back to one on PATH.
    return "ffmpeg" if _which("ffmpeg") else None


def _which(name: str) -> Optional[str]:
    try:
        import shutil

        return shutil.which(name)
    except Exception:
        return None


class Downloader:
    """High-level downloader for a single URL or playlist."""

    def __init__(
        self,
        download_dir: os.PathLike[str] | str = DEFAULT_DOWNLOAD_DIR,
        ffmpeg_location: Optional[str] = None,
    ) -> None:
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_location = ffmpeg_location or get_ffmpeg_path()
        if yt_dlp is None:  # pragma: no cover - deps missing path
            raise DownloadError(
                "yt-dlp is not installed. Run:  python -m pip install yt-dlp"
            )

    # -- low-level yt-dlp options ----------------------------------------
    def _base_opts(self) -> dict:
        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": False,
            "ignoreerrors": True,
            "socket_timeout": 30,
            "retries": 5,
            "noprogress": False,
        }
        if self.ffmpeg_location:
            opts["ffmpeg_location"] = self.ffmpeg_location
        return opts

    # -- info probing -----------------------------------------------------
    def fetch_info(self, url: str, only_first: bool = True) -> list[MediaInfo]:
        """Resolve ``url`` into a list of :class:`MediaInfo` (one per entry).

        For a single video this is one item; for a playlist it is every entry
        (unless ``only_first`` is True, which returns just the first so the
        GUI can confirm before brute-force resolving the whole list).
        """
        opts = self._base_opts()
        if only_first:
            opts["playlist_items"] = "1"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError(f"Could not read that link:\n{_clean_error(exc)}") from exc

        entries = _flatten_entries(info)
        if not entries:
            raise DownloadError("Nothing downloadable was found at that link.")
        out: list[MediaInfo] = []
        for e in entries:
            if not e:
                continue
            out.append(
                MediaInfo(
                    url=url,
                    title=_clean_name(e.get("title") or "Untitled"),
                    uploader=_clean_name(e.get("uploader") or e.get("channel") or ""),
                    duration_seconds=_as_float(e.get("duration")),
                    thumbnail=e.get("thumbnail") or "",
                    webpage_url=e.get("webpage_url") or url,
                    is_playlist=_is_playlist(info),
                    entry_count=info.get("playlist_count") if _is_playlist(info) else None,
                )
            )
        return out

    # -- downloading ------------------------------------------------------
    def download(
        self,
        url: str,
        mode: str = "music",
        *,
        progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        output_template: str = "%(title)s.%(ext)s",
        headers: Optional[dict] = None,
    ) -> list[Path]:
        """Download ``url`` into ``self.download_dir``.

        ``mode`` is ``"music"`` (mp3 audio only) or ``"video"`` (mp4 up to
        1080p). Returns the list of written files. If ``cancel_event`` is set
        mid-download the current file is aborted and processing stops.
        """
        if mode not in FORMAT_LABELS:
            raise DownloadError(f"Unknown download mode: {mode!r}")

        out_dir = str(self.download_dir)
        cancel = cancel_event or threading.Event()

        opts = self._base_opts()
        opts.update(
            {
                "outtmpl": os.path.join(out_dir, output_template),
                "restrictfilenames": False,
                "windowsfilenames": True,
                "progress_hooks": [_make_progress_hook(progress_cb, cancel)],
            }
        )
        if mode == "music":
            opts.update(_audio_opts())
        else:
            opts.update(_video_opts())
        if headers:
            opts["http_headers"] = headers

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                written = ydl.download([url])
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError(f"Download failed:\n{_clean_error(exc)}") from exc

        if written and sum(1 for r in (written or []) if r) == 0:
            raise DownloadError("Nothing could be downloaded (the link may be private or geo-blocked).")
        return _collect_outputs(self.download_dir)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _audio_opts() -> dict:
    return {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }


def _video_opts() -> dict:
    # Prefer mp4; allow separate video+audio to be merged by ffmpeg.
    return {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[ext=mp4]/best",
        "merge_output_format": "mp4",
    }


def _make_progress_hook(
    progress_cb: Optional[Callable[[DownloadProgress], None]],
    cancel: threading.Event,
) -> Callable[[dict], None]:
    def hook(d: dict) -> None:
        if cancel.is_set():
            raise yt_dlp.utils.DownloadCancelled()
        if not progress_cb:
            return
        status = d.get("status")
        p = DownloadProgress(
            index=int(d.get("info_dict", {}).get("__n", 0) or 0),
            total=0,
            filename=_clean_name(d.get("info_dict", {}).get("title") or d.get("filename") or ""),
            status=status or "downloading",
            downloaded_bytes=_as_int(d.get("downloaded_bytes")),
            total_bytes=_as_int(d.get("total_bytes") or d.get("total_bytes_estimate")),
            speed=d.get("speed"),
            eta=d.get("eta"),
            percent=_as_percent(d.get("_percent_str")),
        )
        if status == "finished":
            p.status = "processing"
            p.percent = 100.0
        progress_cb(p)

    return hook


def _flatten_entries(info: dict) -> list[dict]:
    if not info:
        return []
    if _is_playlist(info):
        entries = info.get("entries") or []
        return [e for e in entries if isinstance(e, dict)]
    return [info]


def _is_playlist(info: dict) -> bool:
    return bool(info.get("entries"))


def _collect_outputs(download_dir: Path) -> list[Path]:
    """Return the most recently written media files in the folder."""
    exts = {".mp3", ".m4a", ".mp4", ".webm", ".opus", ".ogg", ".flac", ".wav"}
    try:
        files = [p for p in download_dir.iterdir() if p.suffix.lower() in exts]
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def _clean_error(exc: Exception) -> str:
    msg = str(exc)
    # Trim yt-dlp's verbose pprint of options dict from error messages.
    if "ERROR:" in msg:
        msg = msg.split("ERROR:")[-1]
    msg = msg.strip()
    return msg[:400]


def _clean_name(name: str) -> str:
    return " ".join(str(name).split())


def _as_float(v: object) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_int(v: object) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _as_percent(s: object) -> Optional[float]:
    try:
        return float(str(s).replace("%", "").strip())
    except (TypeError, ValueError):
        return None
