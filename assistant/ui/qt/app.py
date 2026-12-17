"""NEMESIS main window — thread-safe PySide6 (Qt) app.

Qt translation of ``assistant.ui.app`` with the SAME public API contract:
``NemesisApp(cfg, callbacks=None, logger=None)`` plus the thread-safe methods
``run / append_user / append_assistant / update_last / set_state /
set_learn_mode / set_mic / show_typing / notify / set_status / restore_chat /
post / close / apply_settings``.

Every public mutator is safe from any thread: work is queued into a lock-
protected list and drained on the main thread by a ~30ms QTimer (``post`` +
``_drain``), exactly like the Tk ``root.after`` drain loop. Widgets are only
ever touched on the main thread.

Layout top->bottom: header (diamond logo + tracked NEMESIS wordmark + animated
underline bar; right: status chip + LEARN badge + gear) . orb area . status
label . quick chips . chat panel . input row, with a slide-in settings overlay
on the right edge.
"""
from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPalette, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from assistant.ui.qt.theme import (APP_TITLE, COLORS, FONT_BODY, FONT_HEADING,
                                   FONT_MED, FONT_SMALL, STATE_LABELS, WINDOW_H,
                                   WINDOW_W, font, lerp_color, rounded_rect_path,
                                   title_font, tracked)
from assistant.ui.qt.widgets import (ChatPanel, ChipsRow, Orb, SliderRow, Toast,
                                     Toggle, _text_top)
from assistant.config import KNOWN_MODELS
from assistant.util import get_logger

SETTINGS_W = 390
VOICE_ENGINES = [("Auto", "auto"), ("Edge (online)", "edge"), ("SAPI (offline)", "sapi")]
BRAIN_BACKENDS = [("Ollama (local)", "ollama"), ("OpenAI API", "openai_compatible"), ("None", "none")]
TTS_VOICES = ["Auto (engine default)", "Aria — female (en-US)", "Guy — male (en-US)",
              "Jenny — female (en-US)", "Christopher — male (en-US)", "Michelle — female (en-US)",
              "David (SAPI)", "Zira (SAPI)"]
STATE_DOT = {"idle": COLORS["text_dim"], "listening": COLORS["accent2"],
             "thinking": COLORS["accent_glow"], "speaking": COLORS["accent"]}


def _paint_text_top(p: QPainter, x: float, center_y: float, text: str, f):
    """Draw ``text`` with its vertical center on ``center_y`` at ``x``."""
    p.drawText(QPointF(x, _text_top(center_y, QFontMetrics(f))), text)


class _TitleBlock(QWidget):
    """Diamond logo + tracked wordmark + animated title underline bar."""

    def __init__(self, colors=None):
        super().__init__()
        self.colors = colors or COLORS
        self._bar_color = self.colors["accent"]
        self.setFixedSize(210, 46)

    def set_bar_color(self, color):
        if color != self._bar_color:
            self._bar_color = color
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        p.setPen(QPen(QColor(c["accent_glow"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon([QPointF(12, 1), QPointF(22, 11), QPointF(12, 21), QPointF(2, 11)])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["accent"]))
        p.drawPolygon([QPointF(12, 5), QPointF(18, 11), QPointF(12, 17), QPointF(6, 11)])
        f = title_font()
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        p.drawText(QPointF(30, 4), tracked(APP_TITLE))
        bar = rounded_rect_path(30, 40, 205, 43, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._bar_color))
        p.drawPath(bar)


class _StatusChip(QWidget):
    """Chip showing the current state with a colored dot."""

    def __init__(self, colors=None, accent_color=None):
        super().__init__()
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.state = "idle"
        self.setFixedSize(132, 26)

    def set_state(self, state):
        if state in STATE_LABELS:
            self.state = state
        self.update()

    def set_accent(self, color):
        self.accent = color
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        active = self.state != "idle"
        path = rounded_rect_path(3, 3, 129, 23, 10)
        p.setPen(QPen(QColor(self.accent if active else c["border"]), 1))
        p.setBrush(QColor(c["surface2"]))
        p.drawPath(path)
        if active:
            ring = QRectF(13.5, 9.5, 9.0, 9.0)
            p.setPen(QPen(QColor(lerp_color(c["accent_glow"], c["bg"], 0.55)), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(STATE_DOT.get(self.state, c["text_dim"])))
        p.drawEllipse(QRectF(15, 11, 6, 6))
        f = font("Segoe UI Variable Text", FONT_SMALL, "bold")
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        _paint_text_top(p, 33, 13, STATE_LABELS.get(self.state, "IDLE"), f)


class _LearnBadge(QWidget):
    """Red "LEARN" badge, pulsed by the header animation."""

    def __init__(self, colors=None):
        super().__init__()
        self.colors = colors or COLORS
        self._pulse = 0.0
        self.setFixedSize(72, 24)

    def set_pulse(self, k):
        k = max(0.0, min(1.0, k))
        if abs(k - self._pulse) > 0.001:
            self._pulse = k
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        fill = lerp_color(c["danger"], lerp_color(c["danger"], c["bg"], 0.4), self._pulse)
        path = rounded_rect_path(5, 4, 67, 20, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(fill))
        p.drawPath(path)
        f = font("Segoe UI Variable Text", FONT_SMALL, "bold")
        p.setFont(f)
        p.setPen(QColor(c["danger"]))
        fm = QFontMetrics(f)
        p.drawText(QPointF(36 - fm.horizontalAdvance("LEARN") / 2.0, _text_top(12, fm)), "LEARN")


class _GearButton(QWidget):
    """Painted gear: 8 spokes + ring + center dot; hover highlights."""

    clicked = Signal()

    def __init__(self, colors=None, accent_color=None):
        super().__init__()
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._hover = False
        self.setFixedSize(38, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_accent(self, color):
        self.accent = color
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = self.accent if self._hover else self.colors["accent_glow"]
        p.setPen(QPen(QColor(fill), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i in range(8):
            a = i * math.pi / 4.0
            p.drawLine(QPointF(19 + math.cos(a) * 15.0, 19 + math.sin(a) * 15.0),
                       QPointF(19 + math.cos(a) * 19.0, 19 + math.sin(a) * 19.0))
        p.setPen(QPen(QColor(fill), 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(6, 6, 26, 26))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(fill))
        p.drawEllipse(QRectF(14, 14, 10, 10))


class _CloseButton(QWidget):
    """Painted X close button for the settings overlay."""

    clicked = Signal()

    def __init__(self, parent=None, colors=None, accent_color=None):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._hover = False
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.accent if self._hover else self.colors["text_dim"]
        p.setPen(QPen(QColor(color), 2))
        p.drawLine(QPointF(7, 7), QPointF(21, 21))
        p.drawLine(QPointF(21, 7), QPointF(7, 21))


class _MicButton(QWidget):
    """Painted mic button; active state is accent-colored."""

    clicked = Signal()

    def __init__(self, colors=None, accent_color=None):
        super().__init__()
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._active = False
        self._hover = False
        self.setFixedSize(42, 42)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active(self, on):
        self._active = bool(on)
        self.update()

    def set_accent(self, color):
        self.accent = color
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        bg = self.accent if self._active else (c["surface3"] if self._hover else c["surface2"])
        fg = c["text"] if self._active else (c["text"] if self._hover else c["text_dim"])
        path = rounded_rect_path(2, 2, 40, 40, 11)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawPath(path)
        if not self._active:
            ring = rounded_rect_path(2, 2, 40, 40, 11)
            p.setPen(QPen(QColor(lerp_color(c["accent"], c["bg"], 0.55)), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(ring)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(fg))
        p.drawEllipse(QRectF(15, 9, 12, 12))
        p.setPen(QPen(QColor(fg), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(10, 14, 22, 23), 0, int(180 * 16))
        p.drawLine(QPointF(21, 35), QPointF(21, 38))
        p.drawLine(QPointF(15, 38), QPointF(27, 38))


class _SendButton(QWidget):
    """Painted send button: rounded accent square with a right-pointing arrow."""

    clicked = Signal()

    def __init__(self, colors=None, accent_color=None):
        super().__init__()
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._hover = False
        self.setFixedSize(42, 42)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_accent(self, color):
        self.accent = color
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        p.setPen(QPen(QColor(lerp_color(self.accent, c["bg"], 0.55)), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(rounded_rect_path(0, 0, 42, 42, 13))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.accent if not self._hover else c["accent_glow"]))
        p.drawPath(rounded_rect_path(2, 2, 40, 40, 11))
        p.setBrush(QColor(c["text"]))
        p.drawPolygon([QPointF(13, 10), QPointF(31, 21), QPointF(13, 32)])


class _OrbArea(QWidget):
    """Container for the Orb: paints the glow pool + base line and centers it."""

    def __init__(self, parent=None, colors=None, accent_color=None, orb_size=190):
        super().__init__(parent)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._orb = Orb(self, colors=self.colors, accent_color=self.accent)
        self._orb.setFixedSize(orb_size, orb_size)

    def orb(self):
        return self._orb

    def set_accent(self, color):
        self.accent = color
        self._orb.set_accent(color)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        s = self._orb.size()
        self._orb.move((self.width() - s.width()) // 2, (self.height() - s.height()) // 2)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        w, h = self.width(), self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(lerp_color(c["accent"], c["bg"], 0.93)))
        p.drawEllipse(QRectF(w / 2.0 - 92, h - 64, 184, 54))
        p.setPen(QPen(QColor(lerp_color(c["accent"], c["bg"], 0.88)), 1))
        p.drawLine(QPointF(18, h - 16), QPointF(w - 18, h - 16))


class NemesisApp(QWidget):
    """Thread-safe NEMESIS main window. See module docstring for the contract."""

    DRAIN_MS = 30

    def __init__(self, cfg, callbacks=None, logger=None):
        self.cfg = cfg
        self.callbacks = callbacks or {}
        self.log = logger or get_logger("ui.app")
        self._main_thread = threading.current_thread()
        self._closed = False
        self._minimized = False
        self._queue = []
        self._q_lock = threading.Lock()
        self.colors = COLORS
        self.accent = getattr(cfg, "accent_color", None) or COLORS["accent"]
        self._state = "idle"
        self._learn = bool(getattr(cfg, "learn_mode", False))
        self._mic_active = False
        self._settings_open = False
        self._settings_prog = 0.0
        self._snapshot = self._cfg_snapshot()

        self._app = QApplication.instance() or QApplication([])
        self._owns_app = QApplication.instance() is self._app

        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(WINDOW_W, WINDOW_H)
        self.setMinimumSize(500, 720)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(COLORS["bg"]))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(self.DRAIN_MS)
        self._drain_timer.timeout.connect(self._drain)
        self._header_timer = QTimer(self)
        self._header_timer.setInterval(30)
        self._header_timer.timeout.connect(self._header_tick)
        self._settings_timer = QTimer(self)
        self._settings_timer.setInterval(16)
        self._settings_timer.timeout.connect(self._settings_step)

        self._build_ui()
        self._chat.wheel_exclude = self._settings_frame
        if self._learn:
            self._apply_learn(True)
        self._drain_timer.start()
        brain = getattr(cfg, "brain", None)
        backend = getattr(brain, "backend", None) or getattr(cfg, "brain_backend", None) or "ollama"
        model = getattr(brain, "model", None) or getattr(cfg, "model", None) or ""
        self._status_lbl.setText(f"brain: {backend} — {model or 'no model'}")

    # ---------------- public API: safe from any thread ----------------
    def run(self):
        self._orb.start()
        self.show()
        if self._state != "idle" or self._learn:
            self._start_header_anim()
        if self._owns_app:
            self._app.exec()

    def append_user(self, text):
        self._ui(lambda: self._chat.append_user(text))

    def append_assistant(self, text):
        self._ui(lambda: self._chat.append_assistant(text))

    def update_last(self, text):
        self._ui(lambda: self._chat.update_last(text))

    def set_state(self, state):
        self._ui(lambda: self._apply_state(state))

    def set_learn_mode(self, on):
        self._ui(lambda: self._apply_learn(bool(on)))

    def set_mic(self, active):
        self._ui(lambda: self._apply_mic(bool(active)))

    def show_typing(self, on):
        self._ui(lambda: self._chat.show_typing(on))

    def restore_chat(self, entries):
        self._ui(lambda: self._chat.restore(entries))

    def notify(self, title, msg):
        self._ui(lambda: self._toast.show(title, msg))

    def set_status(self, text):
        self._ui(lambda: self._status_lbl.setText(text))

    def post(self, fn):
        """Run ``fn`` on the UI thread via the drain queue."""
        if self._closed:
            return
        with self._q_lock:
            self._queue.append(fn)

    def close(self):
        """Thread-safe close: tears down timers and hides the window."""
        self._ui(self._do_close)

    def apply_settings(self, changes):
        """Merge changes into cfg, re-render controls, notify host."""
        self._ui(lambda: self._apply_settings(changes))

    # ---------------- thread dispatch ----------------
    def _ui(self, fn):
        if self._closed:
            return
        if threading.current_thread() is self._main_thread:
            try:
                fn()
            except Exception:
                self.log.exception("ui task failed on main thread")
        else:
            self.post(fn)

    def _drain(self):
        if self._closed:
            return
        try:
            with self._q_lock:
                queue, self._queue = self._queue, []
            for fn in queue:
                try:
                    fn()
                except Exception:
                    self.log.exception("queued ui task failed")
        except Exception:
            self.log.exception("drain failed")

    def _on_chat_changed(self):
        try:
            self._cb("chat_changed", self._chat.messages())
        except Exception:
            self.log.exception("chat snapshot failed")

    def _cb(self, name, *args):
        cb = self.callbacks.get(name)
        if cb is not None:
            try:
                cb(*args)
            except Exception:
                self.log.exception(f"{name} callback failed")

    def _do_close(self):
        if self._closed:
            return
        self._closed = True
        self._orb.stop()
        self._drain_timer.stop()
        self._header_timer.stop()
        self._settings_timer.stop()
        try:
            self._toast.hide()
        except Exception:
            pass
        super().close()

    # ---------------- window events ----------------
    def closeEvent(self, event):
        self._closed = True
        self._orb.stop()
        self._drain_timer.stop()
        self._header_timer.stop()
        self._settings_timer.stop()
        event.accept()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            minimized = self.isMinimized()
            self._minimized = minimized
            if minimized:
                self._orb.stop()
                self._stop_header_anim()
            else:
                self._orb.start()
                if self._state != "idle" or self._learn:
                    self._start_header_anim()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            self._toast.reposition()
        except Exception:
            pass
        if self._settings_open:
            self._place_settings()

    # ---------------- UI construction ----------------
    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 16)
        v.setSpacing(0)

        header = QWidget(self)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        self._title_block = _TitleBlock(colors=self.colors)
        hl.addWidget(self._title_block)
        hl.addStretch(1)
        self._status_chip = _StatusChip(colors=self.colors, accent_color=self.accent)
        hl.addWidget(self._status_chip)
        self._learn_badge = _LearnBadge(colors=self.colors)
        self._learn_badge.hide()
        hl.addWidget(self._learn_badge)
        self._gear = _GearButton(colors=self.colors, accent_color=self.accent)
        self._gear.clicked.connect(self._toggle_settings)
        hl.addWidget(self._gear)
        v.addWidget(header)

        orb_h = int(WINDOW_H * 0.26)
        orb_size = int(WINDOW_W * 0.34)
        self._orb_area = _OrbArea(self, colors=self.colors, accent_color=self.accent,
                                  orb_size=orb_size)
        self._orb_area.setFixedHeight(orb_h)
        self._orb = self._orb_area.orb()
        v.addWidget(self._orb_area)

        self._status_lbl = QLabel(self)
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_lbl.setFont(font("Segoe UI Variable Text", FONT_MED))
        spal = self._status_lbl.palette()
        spal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text_dim"]))
        self._status_lbl.setPalette(spal)
        v.addWidget(self._status_lbl)
        v.addSpacing(10)

        self._chips = ChipsRow(self, on_chip=self._on_chip, colors=self.colors,
                               accent_color=self.accent)
        v.addWidget(self._chips)
        v.addSpacing(10)

        self._chat = ChatPanel(self, accent_color=self.accent, colors=self.colors,
                               show_timestamps=bool(getattr(self.cfg, "show_chat_timestamps", True)),
                               max_history=int(getattr(self.cfg, "max_chat_history", 40)),
                               on_change=self._on_chat_changed)
        v.addWidget(self._chat, 1)

        self._build_input_row()
        v.addLayout(self._input_row)

        self._build_settings()
        self._toast = Toast(self, colors=self.colors)

    def _entry_ss(self):
        c = self.colors
        return (
            f"QLineEdit {{ background: {c['input_bg']}; color: {c['text']}; "
            f"border: 1px solid {c['border']}; border-radius: 10px; padding: 0 12px; "
            f"selection-background-color: {self.accent}; }}"
            f"QLineEdit:focus {{ border: 1px solid {self.accent}; }}"
        )

    def _build_input_row(self):
        self._placeholder = "Ask Nemesis anything, or tap the mic…"
        self._entry = QLineEdit(self)
        self._entry.setPlaceholderText(self._placeholder)
        epal = self._entry.palette()
        epal.setColor(QPalette.ColorRole.PlaceholderText, QColor(self.colors["text_dim"]))
        self._entry.setPalette(epal)
        self._entry.setFont(font("Segoe UI Variable Text", FONT_BODY))
        self._entry.setMinimumHeight(42)
        self._entry.setStyleSheet(self._entry_ss())
        self._entry.returnPressed.connect(self._on_send)
        self._mic_btn = _MicButton(colors=self.colors, accent_color=self.accent)
        self._mic_btn.clicked.connect(self._on_mic)
        self._send_btn = _SendButton(colors=self.colors, accent_color=self.accent)
        self._send_btn.clicked.connect(self._on_send)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._entry, 1)
        row.addWidget(self._mic_btn)
        row.addWidget(self._send_btn)
        self._input_row = row

    def _on_send(self):
        text = self._entry.text().strip()
        if not text:
            return
        self._entry.clear()
        self._cb("text", text)

    def _on_mic(self):
        self._mic_active = not self._mic_active
        self._mic_btn.set_active(self._mic_active)
        self._cb("mic")

    # ---------------- state application (main thread) ----------------
    def _apply_state(self, state):
        if state not in STATE_LABELS:
            state = "idle"
        self._state = state
        self._orb.set_state(state)
        self._status_chip.set_state(state)
        if state != "idle":
            self._start_header_anim()
        else:
            self._stop_header_anim()

    def _apply_learn(self, on):
        self._learn = bool(on)
        self._orb.set_learn_mode(on)
        if on:
            self._learn_badge.show()
            self._start_header_anim()
        else:
            self._learn_badge.hide()
            if self._state == "idle":
                self._stop_header_anim()

    def _apply_mic(self, active):
        self._mic_active = bool(active)
        self._mic_btn.set_active(self._mic_active)

    def _start_header_anim(self):
        if self._minimized or self._closed:
            return
        if not self._header_timer.isActive():
            self._header_timer.start()

    def _stop_header_anim(self):
        self._header_timer.stop()
        self._title_block.set_bar_color(self.accent)

    def _header_tick(self):
        if self._closed or self._minimized:
            self._header_timer.stop()
            return
        t = time.monotonic()
        if self._state != "idle":
            k = (math.sin(t * 5.0) + 1.0) / 2.0
            self._title_block.set_bar_color(lerp_color(self.accent, self.colors["accent_glow"], k))
        if self._learn:
            gk = (math.sin(t * 6.0) + 1.0) / 2.0
            self._learn_badge.set_pulse(gk)

    # ---------------- settings overlay ----------------
    def _build_settings(self):
        sf = QWidget(self)
        sf.setObjectName("settingsOverlay")
        sf.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sf.setStyleSheet(f"#settingsOverlay {{ background: {self.colors['surface']}; "
                         f"border-left: 1px solid {self.colors['border']}; }}")
        self._settings_frame = sf
        sf.setGeometry(self.width(), 0, SETTINGS_W, self.height())
        sf.hide()

        lay = QVBoxLayout(sf)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        edge = QWidget(sf)
        edge.setFixedWidth(2)
        edge.setAutoFillBackground(True)
        epal = edge.palette()
        epal.setColor(QPalette.ColorRole.Window, QColor(self.accent))
        edge.setPalette(epal)
        self._settings_edge = edge
        lay.addWidget(edge)

        head = QWidget(sf)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(20, 18, 16, 10)
        title = QLabel(tracked("SETTINGS"), head)
        title.setFont(font("Segoe UI Variable Text", FONT_HEADING, "bold"))
        tpal = title.palette()
        tpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
        title.setPalette(tpal)
        hh.addWidget(title)
        hh.addStretch(1)
        self._settings_close = _CloseButton(head, colors=self.colors, accent_color=self.accent)
        self._settings_close.clicked.connect(self._toggle_settings)
        hh.addWidget(self._settings_close)
        lay.addWidget(head)

        scroll = QScrollArea(sf)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 10px; border: none; margin: 0; }}"
            f"QScrollBar::handle:vertical {{ background: {self.colors['surface3']}; "
            f"border-radius: 5px; min-height: 30px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; width: 0; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
        )
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 20)
        body_layout.setSpacing(0)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        self._settings_accent_widgets = []

        def section(title_text):
            hd = QWidget(body)
            s = QHBoxLayout(hd)
            s.setContentsMargins(20, 18, 20, 4)
            s.setSpacing(8)
            tick = QWidget(hd)
            tick.setFixedSize(3, 14)
            tick.setAutoFillBackground(True)
            tkpal = tick.palette()
            tkpal.setColor(QPalette.ColorRole.Window, QColor(self.accent))
            tick.setPalette(tkpal)
            s.addWidget(tick)
            lbl = QLabel(tracked(title_text), hd)
            lbl.setFont(font("Segoe UI Variable Text", FONT_SMALL, "bold"))
            lpal = lbl.palette()
            lpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text_dim"]))
            lbl.setPalette(lpal)
            s.addWidget(lbl)
            s.addStretch(1)
            body_layout.addWidget(hd)
            wrap = QWidget(body)
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(20, 5, 20, 0)
            line = QWidget(wrap)
            line.setFixedHeight(1)
            line.setAutoFillBackground(True)
            dlpal = line.palette()
            dlpal.setColor(QPalette.ColorRole.Window, QColor(self.colors["border_dim"]))
            line.setPalette(dlpal)
            wl.addWidget(line)
            body_layout.addWidget(wrap)

        def entry_row(label, password=False):
            fr = QWidget(body)
            fl = QHBoxLayout(fr)
            fl.setContentsMargins(20, 3, 20, 3)
            fl.setSpacing(8)
            lbl = QLabel(label, fr)
            lbl.setFont(font("Segoe UI Variable Text", FONT_BODY))
            lpal = lbl.palette()
            lpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
            lbl.setPalette(lpal)
            lbl.setMinimumWidth(110)
            e = QLineEdit(fr)
            e.setFont(font("Segoe UI Variable Text", FONT_MED))
            e.setStyleSheet(
                f"QLineEdit {{ background: {self.colors['input_bg']}; color: {self.colors['text']}; "
                f"border: 1px solid {self.colors['border']}; border-radius: 6px; padding: 6px 10px; }}"
                f"QLineEdit:focus {{ border: 1px solid {self.accent}; }}")
            if password:
                e.setEchoMode(QLineEdit.EchoMode.Password)
            fl.addWidget(lbl)
            fl.addWidget(e, 1)
            body_layout.addWidget(fr)
            return e

        def tog(label):
            t = Toggle(body, label=label, colors=self.colors, accent_color=self.accent,
                       bg=self.colors["surface"])
            fr = QWidget(body)
            fl = QHBoxLayout(fr)
            fl.setContentsMargins(20, 3, 20, 3)
            lpal2 = fr.palette()
            lpal2.setColor(QPalette.ColorRole.Window, QColor(self.colors["surface"]))
            fl.addWidget(t)
            fl.addStretch(1)
            body_layout.addWidget(fr)
            self._settings_accent_widgets.append(t)
            return t

        def combo(label, values):
            fr = QWidget(body)
            fl = QHBoxLayout(fr)
            fl.setContentsMargins(20, 3, 20, 3)
            fl.setSpacing(8)
            lbl = QLabel(label, fr)
            lbl.setFont(font("Segoe UI Variable Text", FONT_BODY))
            lpal = lbl.palette()
            lpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
            lbl.setPalette(lpal)
            lbl.setMinimumWidth(110)
            cb = QComboBox(fr)
            cb.addItems(values)
            cb.setFont(font("Segoe UI Variable Text", FONT_MED))
            cb.setStyleSheet(
                f"QComboBox {{ background: {self.colors['input_bg']}; color: {self.colors['text']}; "
                f"border: 1px solid {self.colors['border']}; border-radius: 6px; padding: 6px 10px; }}"
                f"QComboBox:focus {{ border: 1px solid {self.accent}; }}"
                f"QComboBox QAbstractItemView {{ background: {self.colors['surface2']}; "
                f"color: {self.colors['text']}; selection-background-color: {self.colors['accent_dark']}; "
                f"border: none; }}")
            fl.addWidget(lbl)
            fl.addWidget(cb, 1)
            body_layout.addWidget(fr)
            return cb

        def slider_row(label, value, lo, hi, suffix="x"):
            sr = SliderRow(body, label=label, value=value, lo=lo, hi=hi,
                           colors=self.colors, accent_color=self.accent,
                           bg=self.colors["surface"], suffix=suffix)
            body_layout.addWidget(sr)
            self._settings_accent_widgets.append(sr)
            return sr

        section("Voice")
        self._v_wake = tog("Wake word")
        self._v_tts_engine = combo("TTS engine", [d for d, _ in VOICE_ENGINES])
        self._v_tts_voice = combo("Voice", TTS_VOICES)
        self._v_tts_rate = slider_row("TTS rate", 1.0, 0.5, 2.0, suffix="x")
        self._v_voice_out = tog("Voice output")

        section("Brain")
        self._v_backend = combo("Backend", [d for d, _ in BRAIN_BACKENDS])
        self._v_model = entry_row("Model")
        self._v_model_preset = combo(
            "Quick model",
            ["Pick a model..."] + [n for n in KNOWN_MODELS])
        self._v_model_preset.currentTextChanged.connect(self._on_model_preset)
        self._v_base_url = entry_row("Base URL")
        self._v_api_key = entry_row("API key", password=True)
        self._v_temp = slider_row("Temperature", 0.7, 0.0, 1.5, suffix="")
        self._v_autostart = tog("Auto-start Ollama")

        section("Learn")
        self._v_learn = tog("Learn mode (memory)")
        info = QLabel("Memory grows as you chat and is saved locally.", body)
        info.setFont(font("Segoe UI Variable Text", FONT_MED))
        ipal = info.palette()
        ipal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text_dim"]))
        info.setPalette(ipal)
        iwrap = QWidget(body)
        il = QHBoxLayout(iwrap)
        il.setContentsMargins(20, 3, 20, 3)
        il.addWidget(info)
        body_layout.addWidget(iwrap)
        forget = QPushButton("Forget everything", body)
        forget.setStyleSheet(
            f"QPushButton {{ background: {self.colors['danger']}; color: {self.colors['text']}; "
            f"border: none; border-radius: 6px; padding: 8px 14px; }}"
            f"QPushButton:hover {{ background: {lerp_color(self.colors['danger'], '#FFFFFF', 0.14)}; }}")
        forget.clicked.connect(self._on_forget)
        fwrap = QWidget(body)
        fl = QHBoxLayout(fwrap)
        fl.setContentsMargins(20, 8, 20, 3)
        fl.addWidget(forget)
        fl.addStretch(1)
        body_layout.addWidget(fwrap)

        section("General")
        self._v_greeting = tog("Greeting on startup")
        self._v_confirm = tog("Confirm dangerous actions")
        hrow = QWidget(body)
        hfl = QHBoxLayout(hrow)
        hfl.setContentsMargins(20, 3, 20, 3)
        hfl.setSpacing(8)
        hlbl = QLabel("Chat history", hrow)
        hlbl.setFont(font("Segoe UI Variable Text", FONT_BODY))
        hpal = hlbl.palette()
        hpal.setColor(QPalette.ColorRole.WindowText, QColor(self.colors["text"]))
        hlbl.setPalette(hpal)
        hlbl.setMinimumWidth(110)
        self._v_history = QSpinBox(hrow)
        self._v_history.setRange(10, 500)
        self._v_history.setSingleStep(10)
        self._v_history.setValue(int(getattr(self.cfg, "max_chat_history", 40)))
        self._v_history.setFont(font("Segoe UI Variable Text", FONT_MED))
        self._v_history.setStyleSheet(
            f"QSpinBox {{ background: {self.colors['input_bg']}; color: {self.colors['text']}; "
            f"border: 1px solid {self.colors['border']}; border-radius: 6px; padding: 6px 8px; }}"
            f"QSpinBox::up-button, QSpinBox::down-button {{ background: {self.colors['surface2']}; "
            f"border: none; width: 18px; }}")
        hfl.addWidget(hlbl)
        hfl.addWidget(self._v_history)
        hfl.addStretch(1)
        body_layout.addWidget(hrow)
        self._v_ts = tog("Show chat timestamps")

        save = QPushButton("Save & Apply", body)
        save.setStyleSheet(
            f"QPushButton {{ background: {self.accent}; color: white; border: none; "
            f"border-radius: 6px; padding: 10px 14px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {self.colors['accent_glow']}; }}")
        save.clicked.connect(self._on_save_settings)
        self._save_btn = save
        swrap = QWidget(body)
        sl = QHBoxLayout(swrap)
        sl.setContentsMargins(20, 22, 20, 0)
        sl.addWidget(save)
        body_layout.addWidget(swrap)

    def _toggle_settings(self):
        if self._settings_open:
            self._close_settings()
        else:
            self._open_settings()

    def _open_settings(self):
        self._settings_open = True
        self._load_settings_controls(self._snapshot)
        self._settings_prog = 0.0
        self._settings_frame.show()
        self._settings_frame.raise_()
        self._settings_anim(1.0)

    def _close_settings(self):
        self._settings_anim(0.0)

    def _settings_anim(self, target):
        self._settings_target = target
        if not self._settings_timer.isActive():
            self._settings_timer.start()

    def _settings_step(self):
        if self._closed:
            self._settings_timer.stop()
            return
        diff = self._settings_target - self._settings_prog
        if abs(diff) < 0.01:
            self._settings_prog = self._settings_target
            self._place_settings()
            self._settings_timer.stop()
            if self._settings_target == 0.0:
                self._settings_open = False
                self._settings_frame.hide()
            return
        self._settings_prog += diff * 0.22
        self._place_settings()

    def _place_settings(self):
        x = int(self.width() - SETTINGS_W * self._settings_prog)
        self._settings_frame.setGeometry(x, 0, SETTINGS_W, self.height())

    def _on_forget(self):
        if self.callbacks.get("forget") is not None:
            self._cb("forget")
        else:
            self._toast.show("Memory", "Forget-all is wired by the host app.")

    def _on_save_settings(self):
        self.apply_settings(self._collect_settings())
        self._close_settings()
        self._toast.show("Settings", "Applied. Config saved by the host.")

    # ---------------- settings load / collect ----------------
    @staticmethod
    def _label_for(pairs, value, default):
        return next((d for d, val in pairs if val == value), default)

    def _on_model_preset(self, text):
        if text and text != "Pick a model...":
            self._v_model.setText(text)
            self._v_model_preset.setCurrentText("Pick a model...")

    def _load_settings_controls(self, snap):
        v, b = snap.get("voice", {}), snap.get("brain", {})
        self._v_wake.set_value(v.get("wake_enabled", True), notify=False)
        self._v_tts_engine.setCurrentText(
            self._label_for(VOICE_ENGINES, v.get("tts_engine", "auto"), "Auto"))
        vv = v.get("tts_voice", "")
        self._v_tts_voice.setCurrentText("Auto (engine default)" if not vv else str(vv))
        self._v_tts_rate.set_value(float(v.get("tts_rate", 1.0)))
        self._v_voice_out.set_value(v.get("voice_output", True), notify=False)
        self._v_backend.setCurrentText(
            self._label_for(BRAIN_BACKENDS, b.get("backend", "ollama"), "Ollama (local)"))
        self._v_model.setText(str(b.get("model", "")))
        self._v_model_preset.setCurrentText("Pick a model...")
        self._v_base_url.setText(str(b.get("base_url", "")))
        self._v_api_key.setText(str(b.get("api_key", "")))
        self._v_temp.set_value(float(b.get("temperature", 0.7)))
        self._v_autostart.set_value(b.get("ollama_autostart", True), notify=False)
        self._v_learn.set_value(snap.get("learn_mode", True), notify=False)
        self._v_greeting.set_value(snap.get("greeting_enabled", True), notify=False)
        self._v_confirm.set_value(snap.get("confirm_dangerous", True), notify=False)
        self._v_history.setValue(int(snap.get("max_chat_history", 40)))
        self._v_ts.set_value(snap.get("show_chat_timestamps", True), notify=False)

    def _collect_settings(self):
        return {
            "voice": {"wake_enabled": self._v_wake.value,
                      "tts_engine": dict(VOICE_ENGINES).get(self._v_tts_engine.currentText(), "auto"),
                      "tts_voice": "" if self._v_tts_voice.currentText().startswith("Auto")
                      else self._v_tts_voice.currentText(),
                      "tts_rate": self._v_tts_rate.get_value(),
                      "voice_output": self._v_voice_out.value},
            "brain": {"backend": dict(BRAIN_BACKENDS).get(self._v_backend.currentText(), "ollama"),
                      "model": self._v_model.text().strip(),
                      "base_url": self._v_base_url.text().strip(),
                      "api_key": self._v_api_key.text(),
                      "temperature": self._v_temp.get_value(),
                      "ollama_autostart": self._v_autostart.value},
            "learn_mode": self._v_learn.value,
            "greeting_enabled": self._v_greeting.value,
            "confirm_dangerous": self._v_confirm.value,
            "max_chat_history": self._v_history.value(),
            "show_chat_timestamps": self._v_ts.value,
        }

    def _cfg_snapshot(self):
        def ga(obj, name, default=None):
            return getattr(obj, name, default)

        v, b = getattr(self.cfg, "voice", None), getattr(self.cfg, "brain", None)
        voice = {
            "wake_enabled": ga(v, "wake_enabled", True),
            "wake_word": ga(v, "wake_word", "nemesis"),
            "mic_device": ga(v, "mic_device", ""),
            "wake_sensitivity": ga(v, "wake_sensitivity", 1.0),
            "stt_engine": ga(v, "stt_engine", "auto"),
            "tts_engine": ga(v, "tts_engine", "auto"),
            "tts_voice": ga(v, "tts_voice", ""),
            "tts_rate": ga(v, "tts_rate", 1.0),
            "voice_output": ga(v, "voice_output", True),
            "language": ga(v, "language", "en-US"),
        }
        brain = {
            "backend": ga(b, "backend", "ollama"),
            "model": ga(b, "model", ""),
            "base_url": ga(b, "base_url", ""),
            "api_key": ga(b, "api_key", ""),
            "temperature": ga(b, "temperature", 0.7),
            "max_tokens": ga(b, "max_tokens", 2048),
            "ollama_autostart": ga(b, "ollama_autostart", True),
        }
        return {
            "voice": voice,
            "brain": brain,
            "learn_mode": ga(self.cfg, "learn_mode", True),
            "greeting_enabled": ga(self.cfg, "greeting_enabled", True),
            "confirm_dangerous": ga(self.cfg, "confirm_dangerous", True),
            "max_chat_history": ga(self.cfg, "max_chat_history", 40),
            "accent_color": self.accent,
            "theme": ga(self.cfg, "theme", "dark_violet"),
            "show_chat_timestamps": ga(self.cfg, "show_chat_timestamps", True),
        }

    def _apply_settings(self, changes):
        self._merge_cfg(changes)
        self._refresh_appearance()
        self._cb("settings", changes)

    def _merge_cfg(self, changes):
        for section, obj in (("voice", getattr(self.cfg, "voice", None)),
                             ("brain", getattr(self.cfg, "brain", None))):
            if obj is None:
                continue
            sub = changes.get(section)
            if isinstance(sub, dict):
                for key, value in sub.items():
                    if hasattr(obj, key):
                        try:
                            setattr(obj, key, value)
                        except (TypeError, ValueError):
                            pass
        for key, value in changes.items():
            if key in ("voice", "brain"):
                continue
            if hasattr(self.cfg, key):
                try:
                    setattr(self.cfg, key, value)
                except (TypeError, ValueError):
                    pass
        self._snapshot = self._cfg_snapshot()

    def _refresh_appearance(self):
        self.accent = getattr(self.cfg, "accent_color", None) or COLORS["accent"]
        self._orb.set_accent(self.accent)
        self._orb_area.set_accent(self.accent)
        self._chat.set_accent(self.accent)
        self._chat.set_timestamps(bool(getattr(self.cfg, "show_chat_timestamps", True)))
        self._chips.set_accent(self.accent)
        self._status_chip.set_accent(self.accent)
        self._gear.set_accent(self.accent)
        self._send_btn.set_accent(self.accent)
        self._mic_btn.set_accent(self.accent)
        self._entry.setStyleSheet(self._entry_ss())
        self._title_block.set_bar_color(self.accent)
        try:
            epal = self._settings_edge.palette()
            epal.setColor(QPalette.ColorRole.Window, QColor(self.accent))
            self._settings_edge.setPalette(epal)
            self._save_btn.setStyleSheet(
                f"QPushButton {{ background: {self.accent}; color: white; border: none; "
                f"border-radius: 6px; padding: 10px 14px; font-weight: bold; }}"
                f"QPushButton:hover {{ background: {self.colors['accent_glow']}; }}")
        except (AttributeError, RuntimeError):
            pass
        for widget in self._settings_accent_widgets:
            try:
                widget.set_accent(self.accent)
            except Exception:
                self.log.exception("accent refresh failed for %r", widget)

    def _on_chip(self, command):
        self._cb("chip", command)
