"""NEMESIS UI widgets — PySide6/Qt edition (pure QWidget + QPainter).

Qt translation of ``assistant.ui.widgets``: Orb (animated avatar), ChatPanel
(scrollable message list with bubbles + fenced code w/ copy), ChipsRow (quick
chips), Toggle, Slider/SliderRow, Toast. Every widget accepts ``colors=None``
defaulting to theme.COLORS and ``accent_color=None``. All visuals are painted
with QPainter — no images, no QML.
"""
from __future__ import annotations

import math
import random
import re
import time
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFontMetrics, QGuiApplication, QLinearGradient,
                           QPainter, QPalette, QPen)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea,
                               QVBoxLayout, QWidget)

from assistant.core.chips import CHIP_DEFS
from assistant.ui.qt.theme import (COLORS, FONT_BODY, FONT_MED, FONT_SMALL,
                                   MONO_BODY, MONO_SMALL, font, font_linespace,
                                   lerp_color, mono_font, rounded_rect_path,
                                   wrap_text)
from assistant.util import friendly_time, get_logger, now_local

log = get_logger("ui.qt.widgets")


def _run_cb(cb, *args, what="widget callback failed"):
    """Invoke a callback safely, logging failures."""
    if cb:
        try:
            cb(*args)
        except Exception:
            log.exception(what)


_CODE_FENCE = re.compile(r"```(\w*)[ \t]*\n?(.*?)```", re.DOTALL)


def split_blocks(text: str) -> list:
    """Split chat text into ("text", str) and ("code", lang, code) tuples."""
    parts, last = [], 0
    for m in _CODE_FENCE.finditer(text):
        if m.start() > last:
            chunk = text[last:m.start()].strip("\n")
            if chunk:
                parts.append(("text", chunk))
        parts.append(("code", m.group(1) or "code", m.group(2).strip("\n")))
        last = m.end()
    rest = text[last:].strip("\n")
    if rest:
        parts.append(("text", rest))
    return parts or [("text", text)]


def _ts_label(iso: str) -> str:
    """Context-aware timestamp: time today, weekday+time this year, date otherwise."""
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    today = now_local().date()
    if dt.date() == today:
        return friendly_time(dt)
    if dt.year == today.year:
        return dt.strftime("%a ") + friendly_time(dt)
    return dt.strftime("%b %d, %Y")


def _body_font():
    return font("Segoe UI Variable Text", FONT_BODY)


def _text_top(center_y: float, fm: QFontMetrics) -> float:
    """Top-left y so a text line's vertical center lands on ``center_y``."""
    return center_y - (fm.ascent() + fm.descent()) / 2.0


class Orb(QWidget):
    """QPainter-drawn glowing orb: idle breathing, listening pulse + fading
    cyan-core rings, thinking rotating arcs, speaking waveform bars with a
    smoothed random walk; learn mode adds a rotating red halo."""

    FRAME_MS = 33  # ~30fps

    def __init__(self, parent=None, colors=None, accent_color=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.state, self.learn, self.running = "idle", False, False
        self._t = time.monotonic()
        self._t0 = self._t
        self._dt = 0.016
        self._hue = 0.0  # 0 = accent, 1 = cyan
        self._learn_angle = self._spin = 0.0
        self._rings = []
        self._ring_timer = self._bar_timer = 0.0
        self._bar_heights = [0.35, 0.55, 0.4, 0.7, 0.5, 0.3]
        self._bar_targets = list(self._bar_heights)
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self.setMinimumSize(96, 96)

    def set_state(self, state):
        if state in ("idle", "listening", "thinking", "speaking"):
            self.state = state
        if state != "listening":
            self._rings.clear()

    def set_learn_mode(self, on):
        self.learn = bool(on)
        self.update()

    def set_accent(self, color):
        self.accent = color
        self.update()

    def start(self):
        if not self.running:
            self.running = True
            self._t0 = self._t = time.monotonic()
            self._timer.start()

    def stop(self):
        self.running = False
        self._timer.stop()

    def _glow(self, t):
        return lerp_color(self.accent, "#FFFFFF", t)

    def _tick(self):
        now = time.monotonic()
        self._dt = min(now - self._t0, 0.2)
        self._t0 = self._t = now
        self._advance(self._dt)
        self.update()

    def _advance(self, dt):
        st = self.state
        if self.learn:
            self._learn_angle = (self._learn_angle + 55.0 * dt) % 360.0
        if st == "listening":
            self._ring_timer += dt
            if self._ring_timer >= 0.85:
                self._ring_timer = 0.0
                self._rings.append({"age": 0.0})
            for ring in self._rings:
                ring["age"] += dt
            self._rings = [ring for ring in self._rings if ring["age"] <= 1.7]
        elif st == "thinking":
            self._spin = (self._spin + 120.0 * dt) % 360.0
        elif st == "speaking":
            self._bar_timer += dt
            if self._bar_timer >= 0.12:
                self._bar_timer = 0.0
                self._bar_targets = [random.uniform(0.15, 1.0) for _ in range(6)]
            for i in range(6):
                self._bar_heights[i] = max(
                    0.08, self._bar_heights[i] + (self._bar_targets[i] - self._bar_heights[i]) * 0.2)
        self._hue += ((1.0 if st == "listening" else 0.0) - self._hue) * min(1.0, dt * 4.0)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = min(self.width(), self.height()) / 2.0 * 0.92
        t, st = self._t, self.state
        per = {"listening": 7.0, "thinking": 3.0, "speaking": 5.5}.get(st, 2.5)
        amp = 0.07 if st == "listening" else (0.04 if st == "thinking" else 0.05)
        scale = 1.0 + amp * math.sin(t * per)
        core = lerp_color(self._glow(0.25), self.colors["accent2"], self._hue)

        def oval(rad, color):
            rad = r * scale * rad
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(cx - rad, cy - rad, rad * 2.0, rad * 2.0))

        if self.learn:
            hr = r * 0.82 * scale
            ring = QRectF(cx - hr, cy - hr, hr * 2.0, hr * 2.0)
            p.setPen(QPen(QColor(lerp_color(self.colors["danger"], self.colors["bg"], 0.25)), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring)
            p.setPen(QPen(QColor(lerp_color(self.colors["danger"], self.colors["bg"], 0.45)), 2))
            p.drawArc(ring, int(self._learn_angle * 16), int(110 * 16))
        # outer halo + faint containment ring (futuristic containment look)
        oval(1.18, lerp_color(self._glow(0.0), self.colors["bg"], 0.84))
        rr = r * 1.06 * scale
        p.setPen(QPen(QColor(lerp_color(self.accent, self.colors["bg"], 0.5)), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(cx - rr, cy - rr, rr * 2.0, rr * 2.0))
        # body layers
        oval(1.0, lerp_color(self._glow(0.0), self.colors["bg"], 0.5))
        oval(0.72, lerp_color(self._glow(0.12), self.colors["bg"], 0.2))
        oval(0.46, core)
        # bright core highlight
        ir = r * 0.26 * scale
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(core, "#FFFFFF", 0.4)))
        p.drawEllipse(QRectF(cx - ir, cy - ir, ir * 2.0, ir * 2.0))
        if st == "listening":
            for ring in self._rings:
                k = ring["age"] / 1.7
                if k < 1.0:
                    rr2 = r * (0.45 + k * 0.85) * scale
                    p.setPen(QPen(QColor(lerp_color(self.colors["accent_glow"], self.colors["bg"], k * 0.9)), 2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(QRectF(cx - rr2, cy - rr2, rr2 * 2.0, rr2 * 2.0))
        elif st == "thinking":
            br = r * 0.66 * scale
            p.setPen(QPen(QColor(lerp_color(self._glow(0.15), self.colors["bg"], 0.1)), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for offset in (0.0, 180.0):
                p.drawArc(QRectF(cx - br, cy - br, br * 2.0, br * 2.0),
                          int((self._spin + offset) * 16), int(72 * 16))
        elif st == "speaking":
            bw = r * 0.10
            for i in range(6):
                bx = cx + (i - 2.5) * r * 0.24
                bh = self._bar_heights[i] * r * 1.1
                path = rounded_rect_path(bx - bw, cy - bh, bx + bw, cy + bh, bw * 0.9)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(lerp_color(self.accent, self.colors["accent2"], i / 5.0)))
                p.drawPath(path)


class _Bubble(QWidget):
    """A single chat message card, fully painted: user bubble (right-aligned,
    violet fill + border) or assistant card (surface, border, accent rail,
    header, text/code blocks, timestamp). Code blocks carry a painted Copy
    button that writes the code to the Qt clipboard."""

    def __init__(self, kind, text, iso, show_ts, colors, accent):
        super().__init__()
        self.kind = kind
        self.text = text
        self.iso = iso
        self.show_ts = bool(show_ts)
        self.colors = colors
        self.accent = accent
        self._width = 200.0
        self._height = 40
        self._lines = []
        self._rect = QRectF()
        self._card_rect = QRectF()
        self._layout = []
        self._buttons = []  # [(QRectF, code), ...] aligned with code blocks
        self._hover_btn = -1
        self._copy_feedback = {}
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(1400)
        self._copy_timer.timeout.connect(self._reset_copy)
        self.setMouseTracking(True)
        self._compute()
        self.setFixedHeight(self._height)

    # ------------------------------------------------------------- geometry
    def set_width(self, w):
        w = max(float(w), 60.0)
        if abs(w - self._width) < 0.5:
            return
        self._width = w
        self._compute()
        self.setFixedHeight(self._height)
        self.update()

    def _compute(self):
        if self.kind == "user":
            self._compute_user()
        else:
            self._compute_assistant()

    def _compute_user(self):
        max_w = self._width - 24.0
        f = _body_font()
        line_h = font_linespace(f)
        lines = wrap_text(self.text, f, max_w * 0.78 - 28.0) or [""]
        vpad, hpad = 12.0, 16.0
        fm = QFontMetrics(f)
        bw = min(max_w, max(fm.horizontalAdvance(l) for l in lines) + hpad * 2.0)
        bh = line_h * len(lines) + vpad * 2.0
        self._rect = QRectF(self._width - 8.0 - bw, 2.0, bw, bh)
        self._lines = lines
        self._line_h = line_h
        self._hpad = hpad
        self._vpad = vpad
        h = bh + 4.0
        ts = _ts_label(self.iso) if self.show_ts and self.iso else ""
        self._ts_text = ts
        if ts:
            h += 16.0
        self._height = int(math.ceil(h))

    def _compute_assistant(self):
        max_w = self._width - 24.0
        vpad, hpad = 12.0, 15.0
        f = _body_font()
        line_h = font_linespace(f)
        inner_w = max_w - hpad * 2.0 - 3.0
        hf = font("Segoe UI Variable Text", FONT_SMALL, "bold")
        header_h = font_linespace(hf) + 7.0
        layout, total = [], vpad + header_h
        for seg in split_blocks(self.text):
            if seg[0] == "text":
                lines = wrap_text(seg[1], f, inner_w)
                layout.append(("text", lines))
                total += line_h * len(lines)
            else:
                mf = mono_font(MONO_BODY)
                mlh = font_linespace(mf)
                clines = wrap_text(seg[2], mf, inner_w - 14.0)
                layout.append(("code", seg[1], seg[2], clines, mlh))
                total += 28.0 + 10.0 + mlh * len(clines) + 10.0
            total += 6.0
        total += vpad
        self._layout = layout
        self._header_h = header_h
        self._vpad, self._hpad = vpad, hpad
        self._line_h = line_h
        self._card_rect = QRectF(8.0, 2.0, max_w, total)
        h = total + 4.0
        ts = _ts_label(self.iso) if self.show_ts and self.iso else ""
        self._ts_text = ts
        if ts:
            h += 14.0
        self._height = int(math.ceil(h))
        self._buttons = []
        yy = 2.0 + vpad + header_h
        for seg in layout:
            if seg[0] == "text":
                yy += self._line_h * len(seg[1]) + 6.0
            else:
                mlh = seg[4]
                cx1 = 8.0 + 3.0 + hpad - 4.0
                cx2 = 8.0 + max_w - hpad + 4.0
                cy1 = yy
                cy2 = yy + 28.0 + 10.0 + mlh * len(seg[3]) + 10.0
                self._buttons.append((QRectF(cx2 - 62.0, cy1 + 3.0, 54.0, 22.0), seg[2]))
                yy = cy2 + 6.0

    # -------------------------------------------------------------- painting
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.kind == "user":
            self._paint_user(p)
        else:
            self._paint_assistant(p)

    def _paint_user(self, p):
        c = self.colors
        r = self._rect
        fill = lerp_color(c["user_bubble"], c["surface2"], 0.1)
        border = lerp_color(c["user_bubble_border"], self.accent, 0.4)
        path = rounded_rect_path(r.left(), r.top(), r.right(), r.bottom(), 16.0)
        p.setPen(QPen(QColor(border), 1))
        p.setBrush(QColor(fill))
        p.drawPath(path)
        inner = rounded_rect_path(r.left() + 1.0, r.top() + 1.0, r.right() - 1.0, r.bottom() - 1.0, 13.0)
        p.setPen(QPen(QColor(lerp_color(border, "#FFFFFF", 0.22)), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(inner)
        f = _body_font()
        fm = QFontMetrics(f)
        p.setFont(f)
        p.setPen(QColor(c["text_bright"]))
        for i, line in enumerate(self._lines):
            p.drawText(QPointF(r.left() + self._hpad,
                               r.top() + self._vpad + i * self._line_h + fm.ascent()), line)
        if self._ts_text:
            tf = font("Segoe UI Variable Text", FONT_SMALL)
            p.setFont(tf)
            p.setPen(QColor(c["text_dim"]))
            tfm = QFontMetrics(tf)
            p.drawText(QPointF(r.right() - 4.0 - tfm.horizontalAdvance(self._ts_text),
                               r.bottom() + 2.0 + tfm.ascent()), self._ts_text)

    def _paint_assistant(self, p):
        c = self.colors
        cr = self._card_rect
        card = rounded_rect_path(cr.left(), cr.top(), cr.right(), cr.bottom(), 14.0)
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(c["surface"]))
        p.drawPath(card)
        # accent left rail
        rp = rounded_rect_path(8.0, 10.0, 10.0, cr.bottom() - 10.0, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(self.accent, c["bg"], 0.3)))
        p.drawPath(rp)
        rp2 = rounded_rect_path(8.0, 10.0, 9.0, cr.bottom() - 10.0, 1.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(self.accent, "#FFFFFF", 0.18)))
        p.drawPath(rp2)
        y = 2.0 + self._vpad
        cy = y + self._header_h / 2.0
        # header avatar dot + wordmark
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.accent))
        p.drawEllipse(QRectF(16.0, cy - 4.0, 8.0, 8.0))
        hf = font("Segoe UI Variable Text", FONT_SMALL, "bold")
        p.setFont(hf)
        p.setPen(QColor(c["accent_glow"]))
        hfm = QFontMetrics(hf)
        p.drawText(QPointF(29.0, _text_top(cy, hfm)), "NEMESIS")
        y += self._header_h
        body_fill = lerp_color(c["text"], "#FFFFFF", 0.05)
        f = _body_font()
        bi = 0
        for seg in self._layout:
            if seg[0] == "text":
                p.setFont(f)
                p.setPen(QColor(body_fill))
                for line in seg[1]:
                    p.drawText(QPointF(11.0 + self._hpad, y + QFontMetrics(f).ascent()), line)
                    y += self._line_h
                y += 6.0
            else:
                mf = mono_font(MONO_BODY)
                mlh = seg[4]
                cx1 = 8.0 + 3.0 + self._hpad - 4.0
                cx2 = 8.0 + self._card_rect.width() - self._hpad + 4.0
                cy1 = y
                cy2 = y + 28.0 + 10.0 + mlh * len(seg[3]) + 10.0
                bpath = rounded_rect_path(cx1, cy1, cx2, cy2, 8.0)
                p.setPen(QPen(QColor(c["border_dim"]), 1))
                p.setBrush(QColor(c["code_bg"]))
                p.drawPath(bpath)
                hpath = rounded_rect_path(cx1, cy1, cx2, cy1 + 28.0, 8.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(c["surface3"]))
                p.drawPath(hpath)
                lf = mono_font(MONO_SMALL, "bold")
                p.setFont(lf)
                p.setPen(QColor(c["accent_glow"]))
                lfm = QFontMetrics(lf)
                p.drawText(QPointF(cx1 + 12.0, _text_top(cy1 + 14.0, lfm)), seg[1])
                # copy button
                brect, code = self._buttons[bi]
                hovered = bi == self._hover_btn
                if hovered:
                    btn = lerp_color(c["accent_dark"], c["accent"], 0.3)
                else:
                    btn = lerp_color(c["code_header"], c["surface2"], 0.5)
                cpath = rounded_rect_path(brect.left(), brect.top(), brect.right(), brect.bottom(), 11.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(btn))
                p.drawPath(cpath)
                cf = mono_font(MONO_SMALL)
                p.setFont(cf)
                p.setPen(QColor(c["text_dim"]))
                cfm = QFontMetrics(cf)
                label = "Copied" if self._copy_feedback.get(bi) else "Copy"
                lw = cfm.horizontalAdvance(label)
                p.drawText(QPointF(brect.center().x() - lw / 2.0, _text_top(brect.center().y(), cfm)), label)
                # code body
                p.setFont(mf)
                p.setPen(QColor(lerp_color(c["text"], c["text_dim"], 0.2)))
                mfm = QFontMetrics(mf)
                for i, line in enumerate(seg[3]):
                    p.drawText(QPointF(cx1 + 10.0, cy1 + 38.0 + i * mlh + mfm.ascent()), line)
                y = cy2 + 6.0
                bi += 1
        if self._ts_text:
            tf = font("Segoe UI Variable Text", FONT_SMALL)
            p.setFont(tf)
            p.setPen(QColor(c["text_dim"]))
            tfm = QFontMetrics(tf)
            p.drawText(QPointF(12.0, cr.bottom() + 2.0 + tfm.ascent()), self._ts_text)

    # ----------------------------------------------------------- interaction
    def _button_at(self, pos):
        for i, (rect, _code) in enumerate(self._buttons):
            if rect.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event):
        i = self._button_at(event.position()) if self.kind == "assistant" else -1
        if i != self._hover_btn:
            self._hover_btn = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        if self._hover_btn != -1:
            self._hover_btn = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        i = self._button_at(event.position())
        if i >= 0:
            self._on_copy(i)

    def _on_copy(self, idx):
        code = self._buttons[idx][1]
        try:
            QGuiApplication.clipboard().setText(code)
        except Exception:
            log.exception("copy-to-clipboard failed")
        self._copy_feedback[idx] = True
        self._copy_timer.start()
        self.update()

    def _reset_copy(self):
        self._copy_feedback.clear()
        self.update()


class _TypingBubble(QWidget):
    """Assistant "Nemesis is thinking" bubble with 3 animated dots."""

    def __init__(self, colors, accent):
        super().__init__()
        self.colors = colors
        self.accent = accent
        self._dots = 0
        self._width = 200.0
        self.set_width(200.0)

    def set_dots(self, n):
        self._dots = n
        self.update()

    def set_width(self, w):
        self._width = max(float(w), 60.0)
        bh = font_linespace(_body_font()) + 22.0
        self._height = bh + 4.0
        self.setFixedHeight(int(math.ceil(self._height)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        max_w = self._width - 24.0
        bh = self._height - 4.0
        path = rounded_rect_path(8.0, 2.0, 8.0 + max_w, 2.0 + bh, 14.0)
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(c["surface"]))
        p.drawPath(path)
        rp = rounded_rect_path(8.0, 10.0, 10.0, 2.0 + bh - 10.0, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(self.accent, c["bg"], 0.3)))
        p.drawPath(rp)
        rp2 = rounded_rect_path(8.0, 10.0, 9.0, 2.0 + bh - 10.0, 1.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(self.accent, "#FFFFFF", 0.18)))
        p.drawPath(rp2)
        f = _body_font()
        p.setFont(f)
        p.setPen(QColor(c["text_dim"]))
        fm = QFontMetrics(f)
        label = "Nemesis is thinking"
        dcy = 2.0 + bh / 2.0
        p.drawText(QPointF(24.0, _text_top(dcy, fm)), label)
        x0 = 24.0 + fm.horizontalAdvance(label) + 6.0
        for i in range(3):
            fill = c["accent_glow"] if i < self._dots else c["border"]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawEllipse(QRectF(x0 + i * 10.0, dcy - 3.0, 6.0, 6.0))


class ChatPanel(QScrollArea):
    """Scrollable message list with auto-scroll + typing indicator.

    STICK-AWARE autoscroll: the view follows the bottom while the user is at
    the bottom, and a new user message always pulls to the bottom; scrolling
    up stops the fight. ``wheel_exclude`` names a sibling overlay whose wheel
    events must never scroll this panel.
    """

    def __init__(self, parent=None, accent_color=None, colors=None, callbacks=None,
                 show_timestamps=True, max_history=100, on_change=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.show_ts = show_timestamps
        self._callbacks = callbacks or {}
        self._max_history = max(1, int(max_history))
        self._on_change = on_change
        self._messages = []
        self._typing = False
        self._dot = 0
        self._pending_scroll = False
        self._stick = True
        self.wheel_exclude = None
        self._typing_bubble = None

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet(self._stylesheet())
        self._container = QWidget()
        self._vbox = QVBoxLayout(self._container)
        self._vbox.setContentsMargins(0, 8, 0, 8)
        self._vbox.setSpacing(8)
        self._vbox.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setWidget(self._container)

        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(360)
        self._typing_timer.timeout.connect(self._typing_tick)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    def _stylesheet(self):
        bg = self.colors["bg"]
        return (
            f"QScrollArea {{ background: {bg}; border: none; }}"
            f"QScrollArea > QWidget > QWidget {{ background: {bg}; border: none; }}"
            f"QScrollBar:vertical {{ background: {bg}; width: 12px; border: none; margin: 0; }}"
            f"QScrollBar::handle:vertical {{ background: {self.colors['surface3']}; "
            f"border-radius: 6px; min-height: 30px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; width: 0; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
        )

    def _content_width(self):
        return max(self.viewport().width(), 120)

    # ------------------------------------------------------------- messages
    def _make_bubble(self, entry):
        b = _Bubble(entry["kind"], entry["text"], entry.get("iso", ""),
                    self.show_ts, self.colors, self.accent)
        entry["_widget"] = b
        b.set_width(self._content_width())
        return b

    def _add_message_widget(self, entry):
        b = self._make_bubble(entry)
        idx = self._vbox.count()
        if self._typing_bubble is not None:
            ti = self._vbox.indexOf(self._typing_bubble)
            if ti >= 0:
                idx = ti
        self._vbox.insertWidget(idx, b)

    def _append(self, kind, text):
        entry = {"kind": kind, "text": text,
                 "iso": now_local().isoformat(timespec="seconds")}
        self._messages.append(entry)
        if kind == "user":
            self._stick = True
            self._pending_scroll = True
        self._add_message_widget(entry)
        if self._stick:
            QTimer.singleShot(0, self._scroll_to_bottom)
        _run_cb(self._on_change, what="chat change callback failed")

    def append_user(self, text):
        self._append("user", text)

    def append_assistant(self, text):
        self._append("assistant", text)

    def update_last(self, text):
        if self._messages and self._messages[-1]["kind"] == "assistant":
            m = self._messages[-1]
            m["text"] = text
            old = m.get("_widget")
            idx = self._vbox.indexOf(old) if old is not None else self._vbox.count()
            if old is not None:
                self._vbox.removeWidget(old)
                old.deleteLater()
                m["_widget"] = None
            b = self._make_bubble(m)
            self._vbox.insertWidget(min(idx, self._vbox.count()), b)
            if self._stick:
                QTimer.singleShot(0, self._scroll_to_bottom)
            _run_cb(self._on_change, what="chat change callback failed")
        else:
            # first streamed token: turn the typing bubble into a real reply
            self.show_typing(False)
            self._append("assistant", text)

    def messages(self):
        """Snapshot of the current messages (safe to hand to the host)."""
        return [{"kind": m["kind"], "text": m["text"], "iso": m["iso"]}
                for m in self._messages]

    def restore(self, entries):
        """Replace the message list from persisted history, capped at max_history."""
        msgs = []
        for e in entries[-self._max_history:]:
            if not isinstance(e, dict):
                continue
            kind = e.get("kind")
            if kind not in ("user", "assistant"):
                continue
            msgs.append({"kind": kind, "text": str(e.get("text", "")),
                         "iso": str(e.get("iso", "") or e.get("ts", ""))})
        if not msgs:
            return
        self._messages = msgs
        self._stick = True
        self._pending_scroll = True
        self._rebuild_all()
        QTimer.singleShot(0, self._scroll_to_bottom)
        _run_cb(self._on_change, what="chat change callback failed")

    def clear(self):
        self._messages.clear()
        self.show_typing(False)
        self._stick = True
        self._pending_scroll = True
        self._rebuild_all()
        _run_cb(self._on_change, what="chat change callback failed")

    # ------------------------------------------------------------ typing
    def show_typing(self, on):
        self._typing = bool(on)
        if self._typing:
            self._dot = 0
            self._add_typing_bubble()
            if not self._typing_timer.isActive():
                self._typing_timer.start()
            if self._stick:
                QTimer.singleShot(0, self._scroll_to_bottom)
        else:
            self._typing_timer.stop()
            if self._typing_bubble is not None:
                w = self._typing_bubble
                self._typing_bubble = None
                self._vbox.removeWidget(w)
                w.deleteLater()

    def _add_typing_bubble(self):
        if self._typing_bubble is not None:
            return
        b = _TypingBubble(self.colors, self.accent)
        b.set_width(self._content_width())
        self._typing_bubble = b
        self._vbox.addWidget(b)

    def _typing_tick(self):
        if not self._typing:
            return
        self._dot = (self._dot + 1) % 4
        if self._typing_bubble is not None:
            self._typing_bubble.set_dots(self._dot)

    def _rebuild_all(self):
        while self._vbox.count():
            item = self._vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._typing_bubble = None
        for m in self._messages:
            self._vbox.addWidget(self._make_bubble(m))
        if self._typing:
            self._add_typing_bubble()

    # --------------------------------------------------------- appearance
    def set_accent(self, color):
        self.accent = color
        self._rebuild_all()

    def set_timestamps(self, on):
        self.show_ts = bool(on)
        self._rebuild_all()

    # ------------------------------------------------------------ scrolling
    def _on_scroll(self, value):
        sb = self.verticalScrollBar()
        self._stick = value >= sb.maximum() - 4

    def _scroll_to_bottom(self):
        sb = self.verticalScrollBar()
        if self._stick or self._pending_scroll:
            self._pending_scroll = False
            sb.setValue(sb.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self._content_width()
        for m in self._messages:
            b = m.get("_widget")
            if b is not None:
                b.set_width(w)
        if self._typing_bubble is not None:
            self._typing_bubble.set_width(w)
        if self._stick or self._pending_scroll:
            QTimer.singleShot(0, self._scroll_to_bottom)


class ChipsRow(QWidget):
    """Horizontal, wheel-scrollable row of quick-command chips."""

    HEIGHT = 50

    def __init__(self, parent=None, on_chip=None, colors=None, accent_color=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.on_chip = on_chip
        self.setFixedHeight(self.HEIGHT)
        self.setMouseTracking(True)
        self._xoff = 0.0
        self._total = 0.0
        self._hover = -1
        self._chips = []  # (x1, x2, label, command)

    def set_accent(self, color):
        self.accent = color
        self.update()

    def _layout_chips(self):
        f = font("Segoe UI Variable Text", FONT_MED)
        fm = QFontMetrics(f)
        chips, x = [], 6.0
        for label, command in CHIP_DEFS:
            cw = fm.horizontalAdvance(label) + 28.0
            chips.append((x, x + cw, label, command))
            x += cw + 10.0
        self._chips = chips
        self._total = x + 4.0

    def _hit(self, pos):
        for i, (x1, x2, _label, _command) in enumerate(self._chips):
            px1, px2 = x1 - self._xoff, x2 - self._xoff
            if px1 <= pos.x() <= px2 and 8.0 <= pos.y() <= 42.0:
                return i
        return -1

    def _fire(self, command):
        _run_cb(self.on_chip, command, what="chip handler failed")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(self.width(), 1)
        self._layout_chips()
        f = font("Segoe UI Variable Text", FONT_MED)
        p.setFont(f)
        fm = QFontMetrics(f)
        for i, (x1, x2, label, _command) in enumerate(self._chips):
            px1, px2 = x1 - self._xoff, x2 - self._xoff
            if px2 < 0.0 or px1 > w:
                continue
            bg = self.colors["surface2"]
            outline = self.colors["border"]
            if i == self._hover:
                bg = lerp_color(self.colors["surface2"], self.colors["accent_dark"], 0.5)
                outline = lerp_color(self.colors["border"], self.colors["accent_glow"], 0.8)
            path = rounded_rect_path(px1, 8.0, px2, 42.0, 17.0)
            p.setPen(QPen(QColor(outline), 1))
            p.setBrush(QColor(bg))
            p.drawPath(path)
            p.setPen(QColor(self.colors["text"]))
            tw = fm.horizontalAdvance(label)
            p.drawText(QPointF((px1 + px2) / 2.0 - tw / 2.0, _text_top(25.0, fm)), label)
        max_off = max(0.0, self._total - w)
        if self._xoff > 1.0:
            g = QLinearGradient(0.0, 0.0, 18.0, 0.0)
            g.setColorAt(0.0, QColor(self.colors["bg"]))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0.0, 0.0, 18.0, self.HEIGHT), g)
        if self._xoff < max_off - 1.0:
            g = QLinearGradient(float(w), 0.0, w - 18.0, 0.0)
            g.setColorAt(0.0, QColor(self.colors["bg"]))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(w - 18.0, 0.0, 18.0, self.HEIGHT), g)

    def wheelEvent(self, event):
        w = max(self.width(), 1)
        max_off = max(0.0, self._total - w)
        delta = event.angleDelta().y() or event.angleDelta().x()
        self._xoff = min(max_off, max(0.0, self._xoff + (delta / 120.0) * 30.0))
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        h = self._hit(event.position())
        if h != self._hover:
            self._hover = h
            self.update()

    def leaveEvent(self, event):
        if self._hover != -1:
            self._hover = -1
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            i = self._hit(event.position())
            if i >= 0:
                self._fire(self._chips[i][3])


class Toggle(QWidget):
    """Canvas-style switch: a pill that slides its knob on click."""

    def __init__(self, parent=None, initial=False, on_change=None, label="",
                 colors=None, accent_color=None, bg=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.value = bool(initial)
        self.on_change = on_change
        self.label = label
        self._pos = 1.0 if self.value else 0.0
        self._target = self._pos
        bgc = bg or self.colors["bg"]
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(bgc))
        self.setPalette(pal)
        extra = QFontMetrics(font("Segoe UI Variable Text", FONT_BODY)).horizontalAdvance(label) + 16.0 if label else 0.0
        self.setFixedSize(int(58.0 + extra), 36)
        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._anim_step)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_value(self, value, notify=False):
        self.value = bool(value)
        self._animate()
        if notify:
            self._notify()

    def set_accent(self, color):
        self.accent = color
        self.update()

    def _toggle(self):
        self.set_value(not self.value, notify=True)

    def _notify(self):
        _run_cb(self.on_change, self.value, what="toggle callback failed")

    def _animate(self):
        self._target = 1.0 if self.value else 0.0
        if not self._anim.isActive():
            self._anim.start()

    def _anim_step(self):
        if abs(self._target - self._pos) < 0.02:
            self._pos = self._target
            self._anim.stop()
            self.update()
            return
        self._pos += (self._target - self._pos) * 0.35
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        th, y0 = 26.0, 5.0
        if self.value:
            pill, knob = self.accent, lerp_color("#FFFFFF", c["accent_glow"], 0.15)
        else:
            pill, knob = c["surface2"], c["text_dim"]
        if self.value:
            ring = rounded_rect_path(2.0, y0 - 1.0, 56.0, y0 + th + 1.0, (th + 2.0) / 2.0)
            p.setPen(QPen(QColor(lerp_color(self.accent, c["bg"], 0.35)), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(ring)
        main = rounded_rect_path(3.0, y0, 55.0, y0 + th, th / 2.0)
        p.setPen(QPen(QColor(lerp_color(self.accent, c["bg"], 0.5)) if self.value else QColor(c["border"]), 1))
        p.setBrush(QColor(pill))
        p.drawPath(main)
        kd = th - 6.0
        kx = 6.0 + self._pos * (52.0 - 6.0 - kd)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(knob))
        p.drawEllipse(QRectF(kx, y0 + 3.0, kd, kd))
        if self.label:
            f = font("Segoe UI Variable Text", FONT_BODY)
            p.setFont(f)
            p.setPen(QColor(c["text"]))
            fm = QFontMetrics(f)
            p.drawText(QPointF(61.0, _text_top(y0 + th / 2.0, fm)), self.label)


class Slider(QWidget):
    """Horizontal value slider (painted track + knob, drag to set)."""

    def __init__(self, parent=None, value=1.0, lo=0.5, hi=2.0, on_change=None,
                 colors=None, accent_color=None, bg=None, width=170):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.lo, self.hi = float(lo), float(hi)
        self.value = float(value)
        self.on_change = on_change
        self.setFixedSize(width, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_value(self, value, notify=False):
        self.value = min(self.hi, max(self.lo, float(value)))
        self.update()
        if notify:
            self._notify()

    def set_accent(self, color):
        self.accent = color
        self.update()

    def _notify(self):
        _run_cb(self.on_change, self.value, what="slider callback failed")

    def _fx(self, x):
        w = max(self.width(), 1)
        return min(1.0, max(0.0, (x - 7.0) / (w - 14.0)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_value(self.lo + self._fx(event.position().x()) * (self.hi - self.lo), notify=True)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.set_value(self.lo + self._fx(event.position().x()) * (self.hi - self.lo), notify=True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        w = max(self.width(), 1)
        y = 14.0
        fx = (self.value - self.lo) / (self.hi - self.lo)
        track = rounded_rect_path(3.0, y - 3.0, w - 3.0, y + 3.0, 3.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["surface2"]))
        p.drawPath(track)
        if fx > 0.0:
            fill = rounded_rect_path(3.0, y - 3.0, 3.0 + (w - 6.0) * fx, y + 3.0, 3.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.accent))
            p.drawPath(fill)
        kx = 7.0 + (w - 14.0) * fx
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(lerp_color("#FFFFFF", self.accent, 0.25)))
        p.drawEllipse(QRectF(kx - 7.0, y - 7.0, 14.0, 14.0))
        p.setPen(QPen(QColor(lerp_color(self.accent, c["bg"], 0.55)), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(kx - 10.5, y - 10.5, 21.0, 21.0))


class SliderRow(QWidget):
    """Labelled slider row with a live value readout."""

    def __init__(self, parent=None, label="", value=1.0, lo=0.5, hi=2.0, on_change=None,
                 colors=None, accent_color=None, bg=None, suffix="x", digits=2, fmt=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.suffix, self.digits, self.fmt = suffix, digits, fmt
        self.on_change = on_change
        bgc = bg or self.colors["bg"]
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(bgc))
        self.setPalette(pal)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        name = QLabel(label, self)
        name.setFont(font("Segoe UI Variable Text", FONT_BODY))
        npal = name.palette()
        npal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
        name.setPalette(npal)
        name.setMinimumWidth(110)

        self._slider = Slider(self, value=value, lo=lo, hi=hi, on_change=self._on_change,
                              colors=self.colors, accent_color=accent_color, bg=bgc)

        self._lbl = QLabel(self)
        self._lbl.setFont(mono_font(MONO_SMALL))
        self._lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._lbl.setMinimumWidth(60)
        lpal = self._lbl.palette()
        lpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
        self._lbl.setPalette(lpal)

        lay.addWidget(name)
        lay.addWidget(self._slider, 1)
        lay.addWidget(self._lbl)
        self._refresh()

    def set_value(self, value, notify=False):
        self._slider.set_value(value, notify=notify)
        self._refresh()

    def get_value(self):
        return self._slider.value

    def set_accent(self, color):
        self._slider.set_accent(color)

    def _on_change(self, value):
        self._refresh()
        _run_cb(self.on_change, value, what="slider-row callback failed")

    def _refresh(self):
        v = self._slider.value
        self._lbl.setText(self.fmt.format(v) if self.fmt else f"{v:.{self.digits}f}{self.suffix}")


class Toast(QWidget):
    """Stack of slide-in notification cards pinned top-right of the parent."""

    WIDTH, PAD, GAP, LIFETIME, HEIGHT = 330, 14, 10, 4.8, 68

    def __init__(self, parent=None, colors=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self._cards = []
        self.hide()

    def show(self, title, message):
        card = _ToastCard(self, title, message, self.colors)
        self._cards.append(card)
        card.slide_in(self._cards.index(card))
        if len(self._cards) > 4:
            self._cards[0].close()
        self._relayout()

    def reposition(self):
        """Re-pin to the parent's top-right (call on parent resize)."""
        self._relayout()

    def _relayout(self):
        if not self._cards:
            self.hide()
            return
        parent = self.parentWidget()
        px = parent.width() if parent is not None else self.WIDTH
        x = max(px - self.WIDTH - self.PAD, 8)
        n = len(self._cards)
        h = self.PAD + n * self.HEIGHT + max(0, n - 1) * self.GAP + 6
        self.setGeometry(x, self.PAD, self.WIDTH, h)
        super().show()
        self.raise_()
        for i, card in enumerate(self._cards):
            card.setGeometry(0, self.PAD + i * (self.HEIGHT + self.GAP), self.WIDTH, self.HEIGHT)

    def _remove(self, card):
        if card in self._cards:
            self._cards.remove(card)
        for i, card in enumerate(self._cards):
            card.animate_to(self.PAD + i * (self.HEIGHT + self.GAP))
        self._relayout()


class _ToastCard(QWidget):
    """A single toast card — painted, slides in/out, auto-dismisses."""

    def __init__(self, owner, title, message, colors):
        super().__init__(owner)
        self.owner = owner
        self.colors = colors
        self._y = -Toast.HEIGHT
        self._target = 0.0
        self._title = title
        self._message = message
        self.setFixedSize(Toast.WIDTH, Toast.HEIGHT)
        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._anim_step)
        self._life = QTimer(self)
        self._life.setSingleShot(True)
        self._life.setInterval(int(Toast.LIFETIME * 1000))
        self._life.timeout.connect(self.close)
        self._life.start()

    def slide_in(self, index):
        self.setGeometry(0, -Toast.HEIGHT, Toast.WIDTH, Toast.HEIGHT)
        self.animate_to(Toast.PAD + index * (Toast.HEIGHT + Toast.GAP))

    def animate_to(self, y):
        self._target = float(y)
        if not self._anim.isActive():
            self._anim.start()

    def _anim_step(self):
        if abs(self._target - self._y) < 1.5:
            self._y = self._target
            self._anim.stop()
        else:
            self._y += (self._target - self._y) * 0.25
        self.setGeometry(0, int(self._y), Toast.WIDTH, Toast.HEIGHT)

    def close(self):
        self._life.stop()
        self._anim.stop()
        self.owner._remove(self)
        self.deleteLater()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        path = rounded_rect_path(1.0, 1.0, Toast.WIDTH - 1.0, Toast.HEIGHT - 1.0, 12.0)
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(c["surface"]))
        p.drawPath(path)
        edge = rounded_rect_path(1.0, 10.0, 4.0, Toast.HEIGHT - 10.0, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["accent"]))
        p.drawPath(edge)
        tf = font("Segoe UI Variable Text", FONT_MED, "bold")
        p.setFont(tf)
        p.setPen(QColor(c["accent_glow"]))
        tfm = QFontMetrics(tf)
        p.drawText(QPointF(14.0, _text_top(12.0, tfm)), self._title)
        mf = font("Segoe UI Variable Text", FONT_MED)
        p.setFont(mf)
        p.setPen(QColor(c["text"]))
        mfm = QFontMetrics(mf)
        for i, line in enumerate(wrap_text(self._message, mf, Toast.WIDTH - 28.0)[:2]):
            p.drawText(QPointF(14.0, _text_top(28.0 + i * 17.0, mfm)), line)
