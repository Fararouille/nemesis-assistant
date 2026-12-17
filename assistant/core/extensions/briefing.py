"""Daily briefing extension — greeting + time, weather, system, top news.

Owns "good morning" / "daily briefing" / "brief me" / "what's the news"
(and friends). Composes one compact multi-section briefing, delivers it
through ``ctx._notifier`` (speaks it aloud + toasts), and returns it as the
chat response so the web UI renders it too. Deterministic composition only
— no brain/LLM calls, never raises.
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Optional
from urllib.parse import quote

from assistant.core.commands import CommandResult
from assistant.util import friendly_time

try:
    import psutil
except ImportError:  # pragma: no cover — briefing degrades gracefully
    psutil = None

try:
    import requests
except ImportError:  # pragma: no cover — briefing degrades gracefully
    requests = None

# `text` arrives lowercased and prefix-stripped, so exact membership works.
_TRIGGERS = frozenset({
    "good morning", "good morning nemesis", "morning", "morning briefing",
    "daily briefing", "brief me", "briefing", "what's the news",
    "whats the news", "what is the news", "tell me the news",
    "good afternoon", "good evening",
})

# No default city in AppConfig, so the briefing falls back to Paris (env tz).
_DEFAULT_CITY = "Paris"
_NEWS_URL = "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
_NEWS_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_MAX_LEN = 600
_GIB = 1024 ** 3


def _greeting() -> str:
    """\"Good morning! It's 9:42 AM.\" — period from the local hour."""
    hour = datetime.now().hour
    period = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
    return f"Good {period}! It's {friendly_time()}."


def _weather() -> str:
    """Same wttr.in call + parsing as commands._cmd_weather, located at the
    default city so briefing weather matches chat weather."""
    if requests is None:
        return "weather unavailable"
    try:
        url = f"https://wttr.in/{quote(_DEFAULT_CITY)}?format=%C+%t+%w+%h"
        resp = requests.get(url, timeout=8)
        resp.raise_for_status()
        parts = resp.text.strip().split()
        temp_i = next((i for i, p in enumerate(parts) if "°" in p), -1)
        if temp_i < 0 or len(parts) < temp_i + 2:
            return f"Weather in {_DEFAULT_CITY}: {' '.join(parts)}"
        desc = " ".join(parts[:temp_i]) or "Current conditions"
        temp, humidity = parts[temp_i], parts[-1]
        wind = " ".join(parts[temp_i + 1:-1])
        return f"Weather in {_DEFAULT_CITY}: {desc}, {temp}, wind {wind}, humidity {humidity}"
    except Exception:
        return "weather unavailable"


def _system() -> str:
    """One compact line: CPU / RAM / free disk. Empty (skipped) on failure."""
    if psutil is None:
        return ""
    try:
        cpu = int(psutil.cpu_percent(interval=0.2))
        mem = psutil.virtual_memory()
        ram = f"{mem.used / _GIB:.1f} GB / {mem.total / _GIB:.1f} GB used"
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        return f"CPU {cpu}%, RAM {ram}, disk {100 - int(disk.percent)}% free"
    except Exception:
        return ""


def _child_text(el: ET.Element, name: str) -> str:
    """Direct-child text matched by local tag name (namespace-proof)."""
    for sub in el:
        if sub.tag.rsplit("}", 1)[-1] == name:
            return (sub.text or "").strip()
    return ""


def _news() -> str:
    """First 3 Google News RSS titles, prefixed 'Top stories: '."""
    if requests is None:
        return "news unavailable"
    try:
        resp = requests.get(_NEWS_URL, timeout=10, headers=_NEWS_HEADERS)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        items = root.findall(".//item") or [
            e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "item"
        ]
        titles = [t for t in (_child_text(it, "title") for it in items[:3]) if t]
        if not titles:
            return "news unavailable"
        return "Top stories: " + "  ".join(f"{i}. {t}" for i, t in enumerate(titles, 1))
    except Exception:
        return "news unavailable"


def _cap(briefing: str) -> str:
    """Hard cap at ~600 chars, trimming the trailing (news) section if needed."""
    if len(briefing) <= _MAX_LEN:
        return briefing
    return briefing[: _MAX_LEN - 3].rstrip() + "..."


def handle(text: str, ctx) -> Optional[CommandResult]:
    """Compose and deliver the briefing if `text` asks for one; else None."""
    if (text or "").strip() not in _TRIGGERS:
        return None
    sections = []
    for builder, fallback in (
        (_greeting, ""),
        (_weather, "weather unavailable"),
        (_system, ""),
        (_news, "news unavailable"),
    ):
        try:
            line = builder()
        except Exception:
            line = fallback
        if line:
            sections.append(line)
    briefing = _cap("\n".join(sections)) or "Daily briefing unavailable."
    try:
        ctx._notifier("Daily briefing", briefing)  # speaks it + toasts
    except Exception:
        pass
    return CommandResult(handled=True, response=briefing)
