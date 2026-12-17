"""NEMESIS media downloader — download music and videos from YouTube & more.

Thin wrapper around ``yt-dlp`` exposing a small, typed API (``fetch_info``,
``download``) used by the standalone Tkinter GUI in ``downloader_app.py`` and
(optionally) by Nemesis commands. Audio extraction and stream-merging are
handled by a pip-bundled static ffmpeg (``imageio-ffmpeg``) so nothing extra
has to be installed by hand.
"""
from __future__ import annotations

from .downloader import (
    Downloader,
    DownloadError,
    DownloadProgress,
    MediaInfo,
    get_ffmpeg_path,
)

__all__ = [
    "Downloader",
    "DownloadError",
    "DownloadProgress",
    "MediaInfo",
    "get_ffmpeg_path",
]
