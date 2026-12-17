"""NEMESIS visual theme — dark futuristic violet.

Every color token, font helper and canvas drawing primitive the UI uses
lives here so the whole interface can be re-skinned from one place.

Colors follow a deep-space-black base with electric violet accents and a
cyan secondary. Fonts are resolved against the families actually installed
on the machine (Windows 11 ships "Segoe UI Variable Text"; older systems
fall back to "Segoe UI" and then to the Tk default). All drawing helpers
are dependency-free canvas primitives.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------
COLORS: dict[str, str] = {
    # surfaces (deep space)
    "bg": "#0A0D14",
    "surface": "#12161F",
    "surface2": "#1A2030",
    "border": "#232B3D",
    # accents
    "accent": "#8B5CF6",
    "accent_dark": "#6D28D9",
    "accent_glow": "#A78BFA",
    "accent2": "#22D3EE",
    # text
    "text": "#E5E9F0",
    "text_dim": "#8A93A6",
    # semantics
    "danger": "#F43F5E",
    "success": "#34D399",
    # chat
    "user_bubble": "#241B3F",
    "user_bubble_border": "#3B2E6B",
    "code_bg": "#0D1117",
    "code_header": "#1F2937",
    "input_bg": "#0F1420",
    # --- polish tokens (2026 visual pass) ---
    "surface3": "#202A3F",   # raised / hover surface
    "border_dim": "#161D2C",  # soft dividers
    "text_bright": "#F2F5FC",  # brightest body text
    "glow": "#C4B5FD",        # soft lavender glow highlight
}

# ---------------------------------------------------------------------------
# App constants
# ---------------------------------------------------------------------------
APP_TITLE = "NEMESIS"
WINDOW_W = 560
WINDOW_H = 920
STATE_LABELS = {
    "idle": "IDLE",
    "listening": "LISTENING",
    "thinking": "THINKING",
    "speaking": "SPEAKING",
}

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------
_PREFERRED_UI = ("Segoe UI Variable Text", "Segoe UI")
_PREFERRED_MONO = ("Cascadia Mono", "Cascadia Code", "Consolas", "Courier New")
_font_cache: dict[tuple[str, int, str, bool], tkfont.Font] = {}

# --- type ramp (scaled for the 560x920 window) ---
FONT_TITLE = 26     # wordmark
FONT_HEADING = 16   # overlay headings
FONT_BODY = 12      # chat body / primary controls
FONT_MED = 11       # secondary labels / chips / toasts
FONT_SMALL = 10     # captions / timestamps / badges
MONO_BODY = 12      # code body
MONO_SMALL = 11     # code headers / value readouts


def _resolve_ui_family(preferred: str) -> str:
    """Pick the first installed family from (preferred, Segoe UI, default)."""
    families = set(tkfont.families())
    for candidate in (preferred,) + _PREFERRED_UI:
        if candidate in families:
            return candidate
    return tkfont.nametofont("TkDefaultFont").actual("family")


def _resolve_mono_family() -> str:
    families = set(tkfont.families())
    for candidate in _PREFERRED_MONO:
        if candidate in families:
            return candidate
    return tkfont.nametofont("TkFixedFont").actual("family")


def font(name: str, size: int, weight: str = "normal") -> tkfont.Font:
    """Create (and cache) a UI font.

    ``name`` is a preferred family; it transparently falls back through
    "Segoe UI" to the Tk default family when not installed. ``weight`` is
    "normal" or "bold".
    """
    weight_key = "bold" if weight == "bold" else "normal"
    key = (name, size, weight_key, False)
    cached = _font_cache.get(key)
    if cached is not None:
        return cached
    family = _resolve_ui_family(name)
    f = tkfont.Font(family=family, size=size, weight=weight_key)
    _font_cache[key] = f
    return f


def mono_font(size: float = 11, weight: str = "normal") -> tkfont.Font:
    """Monospace font resolved through the Cascadia -> Consolas chain."""
    weight_key = "bold" if weight == "bold" else "normal"
    key = ("__mono__", size, weight_key, True)
    cached = _font_cache.get(key)
    if cached is not None:
        return cached
    f = tkfont.Font(family=_resolve_mono_family(), size=size, weight=weight_key)
    _font_cache[key] = f
    return f


def title_font() -> tkfont.Font:
    """The tracked-out wordmark font (~26px bold)."""
    return font("Segoe UI Variable Text", FONT_TITLE, "bold")


def tracked(text: str) -> str:
    """Letter-space a string for a tracked-out wordmark look."""
    return " ".join(text)


# ---------------------------------------------------------------------------
# Color math
# ---------------------------------------------------------------------------
def hex_to_rgb(color: str) -> tuple[int, int, int]:
    """Convert '#RRGGBB' to an (r, g, b) tuple."""
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def lerp_color(c1: str, c2: str, t: float) -> str:
    """Blend two hex colors; t=0 -> c1, t=1 -> c2. Clamped to [0, 1]."""
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# Canvas primitives
# ---------------------------------------------------------------------------
def rounded_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                 r: float, **kw: object) -> int:
    """Draw a rounded rectangle as a smoothed polygon. Returns the item id.

    Accepts any keyword a ``create_polygon`` accepts (fill, outline,
    width, stipple, tags, ...). A radius of 0 (or a radius larger than
    half the smaller dimension) collapses to a plain rectangle.
    """
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts: list[float] = [
        x1 + r, y1,  x2 - r, y1,  x2, y1,  x2, y1 + r,
        x2, y2 - r,  x2, y2,  x2 - r, y2,  x1 + r, y2,
        x1, y2,  x1, y2 - r,  x1, y1 + r,  x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kw)


def wrap_text(text: str, f: tkfont.Font, max_width: float) -> list[str]:
    """Word-wrap ``text`` to ``max_width`` pixels using font ``f``.

    Any single token wider than ``max_width`` (long URLs, unbroken code
    lines) is hard-wrapped by character so nothing ever overflows a bubble.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        if not words:
            out.append("")
            continue
        cur = ""
        for w in words:
            if not cur and f.measure(w) > max_width:
                while f.measure(w) > max_width and len(w) > 1:
                    lo, hi = 1, len(w)
                    while lo < hi:  # longest prefix that still fits
                        mid = (lo + hi + 1) // 2
                        if f.measure(w[:mid]) <= max_width:
                            lo = mid
                        else:
                            hi = mid - 1
                    out.append(w[:lo])
                    w = w[lo:]
                cur = w
                continue
            trial = w if not cur else cur + " " + w
            if f.measure(trial) <= max_width:
                cur = trial
            else:
                out.append(cur)
                cur = w
        out.append(cur)
    return out


def font_linespace(f: tkfont.Font) -> int:
    """Linespace of a font (cache-friendly accessor)."""
    return int(f.metrics("linespace"))
