"""Small shared helpers used across NEMESIS modules."""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Optional

from assistant.config import LOGS_DIR

_loggers: dict[str, logging.Logger] = {}


def get_logger(name: str = "nemesis") -> logging.Logger:
    """Return a module logger that writes to logs/nemesis.log and the console."""
    if name in _loggers:
        return _loggers[name]
    logger = logging.getLogger(f"nemesis.{name}")
    if logger.handlers:
        _loggers[name] = logger
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(
            LOGS_DIR / "nemesis.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    logger.propagate = False
    _loggers[name] = logger
    return logger


def now_local() -> datetime:
    return datetime.now().astimezone()


def friendly_time(dt: Optional[datetime] = None) -> str:
    dt = dt or now_local()
    return dt.strftime("%I:%M %p").lstrip("0")


def friendly_date(dt: Optional[datetime] = None) -> str:
    dt = dt or now_local()
    return dt.strftime("%A, %B %d, %Y")


def parse_duration(text: str) -> Optional[int]:
    """Parse human durations like '5 minutes', '2 hours', '1h 30m', '30s'.

    Returns seconds, or None if unparseable.
    """
    if text is None:
        return None
    t = text.strip().lower().replace("and", " ").replace(",", " ")
    if re.fullmatch(r"\d+", t):
        return int(t)
    total = 0.0
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(h(?:ours?)?|hrs?|m(?:in(?:utes?)?)?|s(?:ec(?:onds?)?)?)", t):
        amount = float(m.group(1))
        unit = m.group(2)[0]
        if unit == "h":
            total += amount * 3600
        elif unit == "m":
            total += amount * 60
        else:
            total += amount
    if total > 0:
        return int(round(total))
    # bare words like "a minute" / "an hour" / "half an hour"
    if re.search(r"\ba minute\b", t):
        return 60
    if re.search(r"\ban hour\b", t):
        return 3600
    if re.search(r"\bhalf an hour\b", t):
        return 1800
    return None


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def run_in_thread(fn: Callable[..., object], *args: object, daemon: bool = True, **kwargs: object) -> threading.Thread:
    """Run a callable on a daemon thread; returns the thread object."""
    th = threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=daemon)
    th.start()
    return th


def safe_text(text: str) -> str:
    """Strip control characters / collapse whitespace for TTS and display."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def extract_code_blocks(text: str) -> list[tuple[str, str]]:
    """Return [(language, code), ...] for fenced code blocks in text."""
    blocks: list[tuple[str, str]] = []
    for m in re.finditer(r"```(\w*)\n?(.*?)```", text, flags=re.DOTALL):
        lang = m.group(1) or "code"
        code = m.group(2).strip("\n")
        blocks.append((lang, code))
    return blocks


def strip_code_fences(text: str) -> str:
    """Replace fenced code blocks with a compact placeholder for TTS."""
    return re.sub(r"```\w*\n?(.*?)```", lambda m: " code block: " + m.group(1)[:80] + " ", text, flags=re.DOTALL)
