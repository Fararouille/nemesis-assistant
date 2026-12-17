"""NEMESIS extension: "download <song> by <artist>" -> YouTube download.

Owns only the literal "download <song/artist>" phrasing (with or without
"by <artist>"), reusing the music player's existing download-and-play
pipeline (_start_download) so these commands never fall through to the
brain's copyright refusals. Leaves http(s) links and bare verbs alone.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from assistant.core.commands import CommandResult

_SKIP_REST = re.compile(r"^(?:music|video|songs?|playlists?|it|this|that)$",
                        re.IGNORECASE)


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    t = (text or "").strip()
    if not t.lower().startswith("download "):
        return None
    rest = t[len("download "):].strip()
    if not rest or re.match(r"^https?://", rest.lower()):
        return None
    if _SKIP_REST.match(rest.lower()):
        return None
    try:
        from . import music_controller
        return music_controller._start_download(
            rest, getattr(ctx, "_notifier", None))
    except Exception:
        return None