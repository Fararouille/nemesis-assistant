"""NEMESIS extension — fetch a URL's article text and read it aloud.

"read this article" / "read <url>" fetches the page, strips the HTML down to
readable text with stdlib html.parser, and delivers it through the notifier
(spoken aloud + toast). No new dependencies beyond `requests`.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlparse

from assistant.core.commands import CommandResult

# Phrase intents that ask us to read something without naming a URL.
_PHRASES = (
    "read this article", "read this page", "read this url",
    "read the article", "read the page", "read this", "read it",
)

_URL_RE = re.compile(r"https?://[^\s]+")
_TRAILING = ".,;!?\"'"


class _TextExtractor(HTMLParser):
    """Collect visible text, dropping script/style/noscript/svg blocks."""

    _SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        return " ".join(" ".join(self._parts).split())


def _extract_url(text: str) -> Optional[str]:
    m = _URL_RE.search(text)
    if not m:
        return None
    return m.group(0).rstrip(_TRAILING) or None


def _fetch_text(url: str) -> str:
    """Fetch `url` and return clean visible text, or raise on any failure."""
    import requests  # local import: module stays importable without it

    resp = requests.get(
        url, timeout=15,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                 "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 "
                 "Safari/537.36"},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"the page returned status {resp.status_code}")
    parser = _TextExtractor()
    parser.feed(resp.text)
    parser.close()
    return parser.text()


def _domain(url: str) -> str:
    netloc = urlparse(url).netloc
    return netloc[4:] if netloc.lower().startswith("www.") else netloc


def handle(text: str, ctx) -> Optional[CommandResult]:
    url = _extract_url(text)
    if url is None:
        # Intent without a URL in the message — ask for a link, don't guess.
        if not (text.startswith("read ") and any(
                text == p or text.startswith(p + " ") for p in _PHRASES)):
            return None
        return CommandResult(
            True,
            "Which page should I read? Paste a link or say 'read <url>'.",
        )
    try:
        clean = _fetch_text(url)
    except Exception:
        return CommandResult(
            True,
            "I couldn't read that page — it didn't respond or isn't reachable.",
        )
    if len(clean) < 40:
        return CommandResult(
            True, "That page appears to be empty or behind a paywall.",
        )
    try:
        notifier = getattr(ctx, "_notifier", None)
        if notifier is not None:
            notifier("Article", clean[:700])
    except Exception:
        pass
    preview = clean[:180]
    return CommandResult(True, f"Reading {_domain(url)} — {preview}...")
