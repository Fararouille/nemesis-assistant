"""NEMESIS visual theme (PySide6/Qt edition) — dark futuristic violet.

Faithful Qt translation of ``assistant.ui.theme``: every color token is
identical, fonts resolve through the same fallback chains ("Segoe UI Variable
Text" -> "Segoe UI", Cascadia Mono -> Cascadia Code -> Consolas -> Courier
New), and the canvas drawing primitives become QPainter equivalents
(``rounded_rect_path`` returns a QPainterPath). ``wrap_text`` keeps the
hard-wrap-overlong-token behavior so nothing ever overflows a bubble.

All font resolution is lazy: nothing here touches QFontDatabase (which needs
a QGuiApplication) until a font is actually requested, so importing this
module — and ``assistant.ui.qt.app`` through the ``assistant.ui.app`` shim —
succeeds headlessly with no display setup.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QPainterPath
from PySide6.QtWidgets import QApplication

# ---------------------------------------------------------------------------
# Palette (identical to the Tk reference theme)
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
_font_cache: dict[tuple[str, int, str, bool], QFont] = {}

# --- type ramp (scaled for the 560x920 window) ---
FONT_TITLE = 26     # wordmark
FONT_HEADING = 16   # overlay headings
FONT_BODY = 12      # chat body / primary controls
FONT_MED = 11       # secondary labels / chips / toasts
FONT_SMALL = 10     # captions / timestamps / badges
MONO_BODY = 12      # code body
MONO_SMALL = 11     # code headers / value readouts


def _ui_family(preferred: str) -> str:
    """Pick the first installed family from (preferred, Segoe UI...)."""
    if QApplication.instance() is None:
        return preferred or _PREFERRED_UI[0]
    families = set(QFontDatabase.families())
    for candidate in (preferred,) + _PREFERRED_UI:
        if candidate in families:
            return candidate
    return _PREFERRED_UI[0]


def _mono_family() -> str:
    if QApplication.instance() is None:
        return _PREFERRED_MONO[0]
    families = set(QFontDatabase.families())
    for candidate in _PREFERRED_MONO:
        if candidate in families:
            return candidate
    return _PREFERRED_MONO[-1]


def font(name: str, size: int, weight: str = "normal") -> QFont:
    """Create (and cache) a UI QFont with the UI fallback chain.

    ``weight`` is "normal" or "bold". Cached by (name, size, weight) like the
    Tk reference so repeated calls are cheap.
    """
    weight_key = "bold" if weight == "bold" else "normal"
    key = (name, size, weight_key, False)
    cached = _font_cache.get(key)
    if cached is not None:
        return cached
    f = QFont(_ui_family(name))
    f.setPointSize(size)
    if weight_key == "bold":
        f.setBold(True)
    _font_cache[key] = f
    return f


def mono_font(size: int = 11, weight: str = "normal") -> QFont:
    """Monospace QFont resolved through the Cascadia -> Consolas chain."""
    weight_key = "bold" if weight == "bold" else "normal"
    key = ("__mono__", size, weight_key, True)
    cached = _font_cache.get(key)
    if cached is not None:
        return cached
    f = QFont(_mono_family())
    f.setPointSize(size)
    if weight_key == "bold":
        f.setBold(True)
    _font_cache[key] = f
    return f


def title_font() -> QFont:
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
# QPainter primitives
# ---------------------------------------------------------------------------
def rounded_rect_path(x1: float, y1: float, x2: float, y2: float,
                      r: float) -> QPainterPath:
    """QPainterPath for a rounded rectangle with corner radius ``r``.

    A radius of 0 (or larger than half the smaller dimension) collapses to a
    plain rectangle, mirroring the Tk ``rounded_rect`` primitive.
    """
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    path = QPainterPath()
    if r <= 0.0:
        path.addRect(QRectF(x1, y1, x2 - x1, y2 - y1))
        return path
    d = 2.0 * r
    path.moveTo(x1 + r, y1)
    path.arcTo(QRectF(x2 - d, y1, d, d), 90.0, -90.0)      # top-right
    path.arcTo(QRectF(x2 - d, y2 - d, d, d), 0.0, -90.0)    # bottom-right
    path.arcTo(QRectF(x1, y2 - d, d, d), 270.0, -90.0)      # bottom-left
    path.arcTo(QRectF(x1, y1, d, d), 180.0, -90.0)          # top-left
    path.closeSubpath()
    return path


def wrap_text(text: str, f: QFont, max_width: float) -> list[str]:
    """Word-wrap ``text`` to ``max_width`` pixels using font ``f``.

    Any single token wider than ``max_width`` (long URLs, unbroken code
    lines) is hard-wrapped by character so nothing ever overflows a bubble.
    """
    fm = QFontMetrics(f)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        if not words:
            out.append("")
            continue
        cur = ""
        for w in words:
            if not cur and fm.horizontalAdvance(w) > max_width:
                while fm.horizontalAdvance(w) > max_width and len(w) > 1:
                    lo, hi = 1, len(w)
                    while lo < hi:  # longest prefix that still fits
                        mid = (lo + hi + 1) // 2
                        if fm.horizontalAdvance(w[:mid]) <= max_width:
                            lo = mid
                        else:
                            hi = mid - 1
                    out.append(w[:lo])
                    w = w[lo:]
                cur = w
                continue
            trial = w if not cur else cur + " " + w
            if fm.horizontalAdvance(trial) <= max_width:
                cur = trial
            else:
                out.append(cur)
                cur = w
        out.append(cur)
    return out


def font_linespace(f: QFont) -> int:
    """Linespace of a font (QFontMetrics height)."""
    return int(QFontMetrics(f).height())
