"""NEMESIS UI widgets — pure Tkinter + Canvas (no PIL, no images).
Orb (animated avatar), Bubble/ChatPanel (messages + fenced code w/ copy),
ChipsRow (quick chips), Toggle, Slider/SliderRow, Toast. Every widget accepts
``colors=None`` defaulting to theme.COLORS.
"""
from __future__ import annotations
import math, random, re, time
from datetime import datetime
import tkinter as tk
from assistant.ui.theme import (COLORS, FONT_BODY, FONT_MED, FONT_SMALL, MONO_BODY,
                                MONO_SMALL, font, font_linespace, lerp_color,
                                mono_font, rounded_rect, wrap_text)
from assistant.util import friendly_time, get_logger, now_local

log = get_logger("ui.widgets")
_CF_UNICODETEXT, _GMEM_MOVEABLE = 13, 0x0002

def _default_copy(text: str) -> None:
    """Copy to the Windows clipboard via ctypes (no Tk required)."""
    try:
        import ctypes
    except ImportError:
        return
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    if not user32.OpenClipboard(None): return
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if handle:
            ptr = kernel32.GlobalLock(handle)
            if ptr:
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                user32.SetClipboardData(_CF_UNICODETEXT, handle)
    finally:
        user32.CloseClipboard()

def _run_cb(cb, *args, what="widget callback failed"):
    """Invoke a callback safely, logging failures."""
    if cb:
        try: cb(*args)
        except Exception: log.exception(what)

def _after_cancel(widget, after_id):
    """Cancel a stored after() id, tolerating TclError."""
    if after_id is not None:
        try: widget.after_cancel(after_id)
        except tk.TclError: pass

_CODE_FENCE = re.compile(r"```(\w*)[ \t]*\n?(.*?)```", re.DOTALL)

def split_blocks(text: str) -> list:
    """Split chat text into ("text", str) and ("code", lang, code) tuples."""
    parts, last = [], 0
    for m in _CODE_FENCE.finditer(text):
        if m.start() > last:
            chunk = text[last:m.start()].strip("\n")
            if chunk: parts.append(("text", chunk))
        parts.append(("code", m.group(1) or "code", m.group(2).strip("\n")))
        last = m.end()
    rest = text[last:].strip("\n")
    if rest: parts.append(("text", rest))
    return parts or [("text", text)]

class Orb:
    """Canvas-drawn glowing orb: idle breathing, listening pulse + fading
    cyan-core rings, thinking rotating arcs, speaking waveform bars with a
    smoothed random walk; learn mode adds a rotating red halo."""
    FRAME_MS = 33  # ~30fps

    def __init__(self, parent_canvas, x, y, size, colors=None, accent_color=None):
        self.cv = parent_canvas
        self.x, self.y, self.size = float(x), float(y), float(size)
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.state, self.learn, self.running = "idle", False, False
        self._t0 = time.monotonic()
        self._hue = 0.0  # 0 = accent, 1 = cyan
        self._learn_angle = self._spin = 0.0
        self._rings = []
        self._ring_timer = self._bar_timer = 0.0
        self._bar_heights = [0.35, 0.55, 0.4, 0.7, 0.5, 0.3]
        self._bar_targets = list(self._bar_heights)
        self._after_id = None
        self._static = [parent_canvas.create_oval(0, 0, 0, 0, fill=self.colors["bg"], outline="") for _ in range(4)]
    def set_state(self, state):
        if state in ("idle", "listening", "thinking", "speaking"): self.state = state
        if state != "listening": self._rings.clear()
    def set_learn_mode(self, on): self.learn = bool(on)
    def set_accent(self, color): self.accent = color
    def start(self):
        if not self.running:
            self.running, self._t0 = True, time.monotonic()
            self._after_id = self.cv.after(self.FRAME_MS, self._tick)
    def stop(self):
        self.running = False
        _after_cancel(self.cv, self._after_id); self._after_id = None
    def destroy(self):
        self.stop()
        try:
            for item in self._static: self.cv.delete(item)
            self.cv.delete("orb_dyn")
        except tk.TclError: pass
    def _glow(self, t): return lerp_color(self.accent, "#FFFFFF", t)
    def _tick(self):
        if not self.running: return
        now = time.monotonic()
        self._t0, dt = now, min(now - self._t0, 0.2)
        try: self._update(dt)
        except tk.TclError: self.running = False; return
        self._after_id = self.cv.after(self.FRAME_MS, self._tick)
    def _update(self, dt):
        cv, r = self.cv, self.size / 2.0
        t, st = time.monotonic(), self.state
        per = {"listening": 7.0, "thinking": 3.0, "speaking": 5.5}.get(st, 2.5)
        amp = 0.07 if st == "listening" else (0.04 if st == "thinking" else 0.05)
        scale = 1.0 + amp * math.sin(t * per)
        self._hue += ((1.0 if st == "listening" else 0.0) - self._hue) * min(1.0, dt * 4.0)
        core = lerp_color(self._glow(0.25), self.colors["accent2"], self._hue)

        def oval(item, rad, color): rad = r * scale * rad; cv.coords(item, self.x - rad, self.y - rad, self.x + rad, self.y + rad); cv.itemconfigure(item, fill=color)

        cv.delete("orb_dyn")
        if self.learn:
            self._learn_angle = (self._learn_angle + 55.0 * dt) % 360.0
            hr = r * 0.82 * scale
            cv.create_oval(self.x - hr, self.y - hr, self.x + hr, self.y + hr, outline=lerp_color(self.colors["danger"], self.colors["bg"], 0.25), width=2, fill="", tags="orb_dyn")
            cv.create_arc(self.x - hr, self.y - hr, self.x + hr, self.y + hr, start=self._learn_angle, extent=110, style="arc", outline=lerp_color(self.colors["danger"], self.colors["bg"], 0.45), width=2, tags="orb_dyn")
        # outer halo + faint containment ring (futuristic containment look)
        oval(self._static[0], 1.18, lerp_color(self._glow(0.0), self.colors["bg"], 0.84))
        rr = r * 1.06 * scale
        cv.create_oval(self.x - rr, self.y - rr, self.x + rr, self.y + rr,
                       outline=lerp_color(self.accent, self.colors["bg"], 0.5), width=1, tags="orb_dyn")
        # body layers
        oval(self._static[1], 1.0, lerp_color(self._glow(0.0), self.colors["bg"], 0.5))
        oval(self._static[2], 0.72, lerp_color(self._glow(0.12), self.colors["bg"], 0.2))
        oval(self._static[3], 0.46, core)
        # bright core highlight
        ir = r * 0.26 * scale
        cv.create_oval(self.x - ir, self.y - ir, self.x + ir, self.y + ir,
                       fill=lerp_color(core, "#FFFFFF", 0.4), outline="", tags="orb_dyn")
        if st == "listening":
            self._ring_timer += dt
            if self._ring_timer >= 0.85:
                self._ring_timer = 0.0
                self._rings.append({"age": 0.0})
            for ring in self._rings:
                ring["age"] += dt
                if (k := ring["age"] / 1.7) < 1.0:
                    rr = r * (0.45 + k * 0.85) * scale
                    cv.create_oval(self.x - rr, self.y - rr, self.x + rr, self.y + rr, outline=lerp_color(self.colors["accent_glow"], self.colors["bg"], k * 0.9), width=2, fill="", tags="orb_dyn")
            self._rings = [ring for ring in self._rings if ring["age"] <= 1.7]
        elif st == "thinking":
            self._spin = (self._spin + 120.0 * dt) % 360.0
            br = r * 0.66 * scale
            for offset in (0.0, 180.0): cv.create_arc(self.x - br, self.y - br, self.x + br, self.y + br, start=self._spin + offset, extent=72, style="arc", outline=lerp_color(self._glow(0.15), self.colors["bg"], 0.1), width=3, tags="orb_dyn")
        elif st == "speaking":
            self._bar_timer += dt
            if self._bar_timer >= 0.12:
                self._bar_timer = 0.0
                self._bar_targets = [random.uniform(0.15, 1.0) for _ in range(6)]
            bw = r * 0.10
            for i in range(6):
                self._bar_heights[i] = max(0.08, self._bar_heights[i] + (self._bar_targets[i] - self._bar_heights[i]) * 0.2)
                bx = self.x + (i - 2.5) * r * 0.24
                bh = self._bar_heights[i] * r * 1.1
                rounded_rect(cv, bx - bw, self.y - bh, bx + bw, self.y + bh, bw * 0.9,
                             fill=lerp_color(self.accent, self.colors["accent2"], i / 5.0), outline="", tags="orb_dyn")

class Bubble:
    """Renders chat messages as canvas items; returns (items, height)."""

    def __init__(self, colors=None, accent_color=None):
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self._copy_n = 0
    def _body(self): return font("Segoe UI Variable Text", FONT_BODY)
    def _ts(self): return font("Segoe UI Variable Text", FONT_SMALL)
    def append_user(self, canvas, text, ts, width, show_ts=True):
        items = []
        max_w = width - 24.0
        f, line_h = self._body(), font_linespace(self._body())
        lines = wrap_text(text, f, max_w * 0.78 - 28.0) or [""]
        vpad, hpad = 12.0, 16.0
        bw = min(max_w, max(f.measure(l) for l in lines) + hpad * 2.0)
        bh = line_h * len(lines) + vpad * 2.0
        x1, x2 = width - 8.0 - bw, width - 8.0
        fill = lerp_color(self.colors["user_bubble"], self.colors["surface2"], 0.1)
        border = lerp_color(self.colors["user_bubble_border"], self.accent, 0.4)
        items.append(rounded_rect(canvas, x1, 2.0, x2, 2.0 + bh, 16.0, fill=fill, outline=border, width=1))
        items.append(rounded_rect(canvas, x1 + 1.0, 3.0, x2 - 1.0, 2.0 + bh - 1.0, 13.0, fill="", outline=lerp_color(border, "#FFFFFF", 0.22), width=1))
        for i, line in enumerate(lines):
            items.append(canvas.create_text(x1 + hpad, 2.0 + vpad + i * line_h, text=line, anchor="nw", fill=self.colors["text_bright"], font=f))
        h = bh + 4.0
        if show_ts and ts:
            items.append(canvas.create_text(x2 - 4.0, 2.0 + bh + 2.0, text=ts, anchor="ne", fill=self.colors["text_dim"], font=self._ts()))
            h += 16.0
        return items, h
    def append_assistant(self, canvas, text, ts, width, show_ts=True, on_code_click=None):
        items = []
        max_w = width - 24.0
        vpad, hpad = 12.0, 15.0
        f, line_h = self._body(), font_linespace(self._body())
        inner_w = max_w - hpad * 2.0 - 3.0
        hf = font("Segoe UI Variable Text", FONT_SMALL, "bold")
        header_h = font_linespace(hf) + 7.0
        layout, total = [], vpad + header_h
        for seg in split_blocks(text):
            if seg[0] == "text":
                lines = wrap_text(seg[1], f, inner_w)
                layout.append(("text", lines))
                total += line_h * len(lines)
            else:
                mf = mono_font(MONO_BODY)
                layout.append(("code", seg[1], seg[2], (clines := wrap_text(seg[2], mf, inner_w - 14.0))))
                total += 28.0 + 10.0 + font_linespace(mf) * len(clines) + 10.0
            total += 6.0
        total += vpad
        card_y2 = 2.0 + total
        items.append(rounded_rect(canvas, 8.0, 2.0, 8.0 + max_w, card_y2, 14.0, fill=self.colors["surface"], outline=self.colors["border"], width=1))
        items.append(rounded_rect(canvas, 8.0, 10.0, 10.0, card_y2 - 10.0, 1.5, fill=lerp_color(self.accent, self.colors["bg"], 0.3)))
        items.append(rounded_rect(canvas, 8.0, 10.0, 9.0, card_y2 - 10.0, 1.0, fill=lerp_color(self.accent, "#FFFFFF", 0.18)))
        y = 2.0 + vpad
        cy = y + header_h / 2.0
        items.append(canvas.create_oval(16.0, cy - 4.0, 24.0, cy + 4.0, fill=self.accent, outline=""))
        items.append(canvas.create_text(29.0, cy, text="NEMESIS", anchor="w", fill=self.colors["accent_glow"], font=hf))
        y += header_h
        body_fill = lerp_color(self.colors["text"], "#FFFFFF", 0.05)
        for seg in layout:
            if seg[0] == "text":
                for line in seg[1]:
                    items.append(canvas.create_text(11.0 + hpad, y, text=line, anchor="nw", fill=body_fill, font=f))
                    y += line_h
                y += 6.0
            else:
                mf = mono_font(MONO_BODY)
                mlh = font_linespace(mf)
                cx1, cx2 = 8.0 + 3.0 + hpad - 4.0, 8.0 + max_w - hpad + 4.0
                cy1, cy2 = y, y + 28.0 + 10.0 + mlh * len(seg[3]) + 10.0
                items.append(rounded_rect(canvas, cx1, cy1, cx2, cy2, 8.0, fill=self.colors["code_bg"], outline=self.colors["border_dim"], width=1))
                items.append(rounded_rect(canvas, cx1, cy1, cx2, cy1 + 28.0, 8.0, fill=self.colors["surface3"], outline=""))
                items.append(canvas.create_text(cx1 + 12.0, cy1 + 14.0, text=seg[1], anchor="w", fill=self.colors["accent_glow"], font=mono_font(MONO_SMALL, "bold")))
                items.extend(self._copy_button(canvas, cx2 - 8.0, cy1 + 14.0, seg[2], on_code_click))
                for i, line in enumerate(seg[3]): items.append(canvas.create_text(cx1 + 10.0, cy1 + 38.0 + i * mlh, text=line, anchor="nw", fill=lerp_color(self.colors["text"], self.colors["text_dim"], 0.2), font=mf))
                y = cy2 + 6.0
        h = total + 4.0
        if show_ts and ts:
            items.append(canvas.create_text(12.0, card_y2 + 2.0, text=ts, anchor="nw", fill=self.colors["text_dim"], font=self._ts()))
            h += 14.0
        return items, h
    def _copy_button(self, canvas, xr, yc, code, on_code_click):
        self._copy_n += 1
        tag = f"copy_{self._copy_n}"
        btn = lerp_color(self.colors["code_header"], self.colors["surface2"], 0.5)
        hover = lerp_color(self.colors["accent_dark"], self.colors["accent"], 0.3)
        items = [rounded_rect(canvas, xr - 54.0, yc - 11.0, xr, yc + 11.0, 11.0, fill=btn, outline="", tags=tag),
                 canvas.create_text(xr - 27.0, yc, text="Copy", fill=self.colors["text_dim"], font=mono_font(MONO_SMALL), tags=(tag, tag + "_lbl"))]
        try:
            canvas.tag_bind(tag, "<Button-1>", lambda e: self._on_copy(canvas, tag, tag + "_lbl", code, on_code_click or _default_copy))
            canvas.tag_bind(tag, "<Enter>", lambda e: canvas.itemconfigure(tag, fill=hover))
            canvas.tag_bind(tag, "<Leave>", lambda e: canvas.itemconfigure(tag, fill=btn))
        except tk.TclError: pass
        return items
    def _on_copy(self, canvas, tag, lbl, code, cb):
        _run_cb(cb, code, what="copy-to-clipboard failed")
        try: canvas.itemconfigure(lbl, text="Copied ✓"); canvas.after(1400, lambda: self._reset_copy(canvas, lbl))
        except tk.TclError: pass
    def _reset_copy(self, canvas, lbl):
        try: canvas.itemconfigure(lbl, text="Copy")
        except tk.TclError: pass
    def typing(self, canvas, width, dots=0):
        f = self._body()
        bh = font_linespace(f) + 22.0
        max_w = width - 24.0
        items = [rounded_rect(canvas, 8.0, 2.0, 8.0 + max_w, 2.0 + bh, 14.0, fill=self.colors["surface"], outline=self.colors["border"], width=1),
                 rounded_rect(canvas, 8.0, 10.0, 10.0, 2.0 + bh - 10.0, 1.5, fill=lerp_color(self.accent, self.colors["bg"], 0.3)),
                 rounded_rect(canvas, 8.0, 10.0, 9.0, 2.0 + bh - 10.0, 1.0, fill=lerp_color(self.accent, "#FFFFFF", 0.18))]
        label = "Nemesis is thinking"
        items.append(canvas.create_text(24.0, 2.0 + bh / 2.0, text=label, anchor="w", fill=self.colors["text_dim"], font=f))
        x0 = 24.0 + f.measure(label) + 6.0
        for i in range(3):
            fill = self.colors["accent_glow"] if i < dots else self.colors["border"]
            items.append(canvas.create_oval(x0 + i * 10.0, 2.0 + bh / 2.0 - 3.0, x0 + i * 10.0 + 6.0, 2.0 + bh / 2.0 + 3.0, fill=fill, outline=""))
        return items, bh + 4.0

class ChatPanel(tk.Frame):
    """Scrollable canvas message list with auto-scroll + typing indicator."""

    def __init__(self, parent, accent_color=None, colors=None, callbacks=None,
                 show_timestamps=True, max_history=100, on_change=None):
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.show_ts = show_timestamps
        self._callbacks = callbacks or {}
        self._max_history = max(1, int(max_history))
        self._on_change = on_change
        super().__init__(parent, bg=self.colors["bg"])
        self._bubble = Bubble(colors=self.colors, accent_color=self.accent)
        self.canvas = tk.Canvas(self, bg=self.colors["bg"], highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview, bg=self.colors["surface3"], troughcolor=self.colors["bg"], activebackground=self.colors["accent"], highlightthickness=0, bd=0, relief="flat", width=12, elementborderwidth=0)
        sb.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=sb.set)
        self._messages = []; self._typing = False; self._dot = 0; self._typing_after = None; self._pending_scroll = False; self._stick = True; self.wheel_exclude = None
        self.canvas.bind("<Configure>", self._on_resize)
        self.bind_all("<MouseWheel>", self._on_wheel_global)
        sb.bind("<ButtonRelease-1>", lambda e: self._update_stick())
    def _update_stick(self):
        self._stick = self._at_bottom()
    def _append(self, kind, text):
        self._messages.append({"kind": kind, "text": text,
                               "iso": now_local().isoformat(timespec="seconds")})
        self._stick = True
        self._pending_scroll = True
        self._render()
        _run_cb(self._on_change, what="chat change callback failed")
    def append_user(self, text): self._append("user", text)
    def append_assistant(self, text): self._append("assistant", text)
    def update_last(self, text):
        if self._messages and self._messages[-1]["kind"] == "assistant":
            self._messages[-1]["text"] = text
            self._render()
            _run_cb(self._on_change, what="chat change callback failed")
        else:
            # first streamed token: turn the typing bubble into a real reply
            self.show_typing(False)
            self._append("assistant", text)
    def messages(self):
        """Snapshot of the current messages (safe to hand to the host)."""
        return [dict(m) for m in self._messages]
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
        self._render()
        _run_cb(self._on_change, what="chat change callback failed")
    def clear(self):
        self._messages.clear()
        self.show_typing(False)
        self._stick = True
        self._pending_scroll = True
        self._render()
        _run_cb(self._on_change, what="chat change callback failed")
    def show_typing(self, on):
        self._typing = bool(on)
        _after_cancel(self.canvas, self._typing_after); self._typing_after = None
        if self._typing:
            self._dot = 0
            self._typing_after = self.canvas.after(360, self._typing_tick)
        self._render()
    def set_accent(self, color):
        self.accent = color
        self._bubble = Bubble(colors=self.colors, accent_color=self.accent)
        self._render()
    def set_timestamps(self, on):
        self.show_ts = bool(on)
        self._render()
    def _ts_label(self, iso):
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
    def _typing_tick(self):
        if not self._typing: return
        self._dot = (self._dot + 1) % 4
        self._render()
        try: self._typing_after = self.canvas.after(360, self._typing_tick)
        except tk.TclError: self._typing_after = None
    def _on_resize(self, _event): self._render(scroll=False)
    def _on_wheel_global(self, event):
        try: widget = self.winfo_containing(event.x_root, event.y_root)
        except tk.TclError: return
        if widget is None: return
        w = widget
        while w is not None:
            if self.wheel_exclude is not None and w is self.wheel_exclude: return "break"
            if w is self or w is self.canvas:
                self.canvas.yview_scroll(-(event.delta // 120), "units")
                self._update_stick()
                return "break"
            w = w.master
    def _at_bottom(self):
        try: return self.canvas.yview()[1] >= 0.999
        except tk.TclError: return True
    def _render(self, scroll=True):
        cv = self.canvas
        force, self._pending_scroll = self._pending_scroll, False
        cv.delete("msg"); cv.delete("type")
        width = max(float(cv.winfo_width()), 120.0)
        y = 8.0
        for m in self._messages:
            label = self._ts_label(m.get("iso")) if self.show_ts else ""
            if m["kind"] == "user":
                items, h = self._bubble.append_user(cv, m["text"], label, width, show_ts=bool(label))
            else: items, h = self._bubble.append_assistant(cv, m["text"], label, width, show_ts=bool(label), on_code_click=self._callbacks.get("copy"))
            for item in items: cv.addtag_withtag("msg", item)
            y += h
        if self._typing:
            t_items, t_h = self._bubble.typing(cv, width, self._dot)
            for item in t_items: cv.addtag_withtag("type", item)
            y += t_h
        cv.configure(scrollregion=(0, 0, width, y + 12.0))
        if force or (scroll and self._stick):
            cv.yview_moveto(1.0)

CHIP_DEFS = [
    ("🎵 Music", "play some music"),
    ("🔍 Search", "search the web for the latest news"),
    ("📝 Note", "take a note"),
    ("⏱ Timer", "set a timer for 5 minutes"),
    ("🍅 Focus", "start a 25 minute focus session"),
    ("📷 Screenshot", "take a screenshot"),
    ("🌤 Weather", "what's the weather like today"),
    ("🧠 What do you know", "what do you know about me"),
]

class ChipsRow(tk.Frame):
    """Horizontal, wheel-scrollable row of quick-command chips."""
    HEIGHT = 50

    def __init__(self, parent, on_chip, colors=None, accent_color=None):
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.on_chip = on_chip
        super().__init__(parent, bg=self.colors["bg"], height=self.HEIGHT)
        self.pack_propagate(False)
        self.cv = tk.Canvas(self, height=self.HEIGHT, bg=self.colors["bg"], highlightthickness=0, bd=0)
        self.cv.pack(fill="x", expand=True)
        self._xoff = 0.0
        self._total = 0.0
        self.cv.bind("<Configure>", lambda e: self._draw())
        self.cv.bind("<MouseWheel>", self._on_wheel)
        self._draw()
    def set_accent(self, color):
        self.accent = color
        self._draw()
    def _on_wheel(self, event):
        w = max(float(self.cv.winfo_width()), 1.0)
        max_off = max(0.0, self._total - w)
        self._xoff = min(max_off, max(0.0, self._xoff + (event.delta // 120) * 30.0))
        self._draw()
        return "break"
    def _draw(self):
        cv = self.cv
        cv.delete("chip"); cv.delete("fade")
        w = max(float(cv.winfo_width()), 1.0)
        f = font("Segoe UI Variable Text", FONT_MED)
        x = 6.0
        for i, (label, command) in enumerate(CHIP_DEFS):
            cw = f.measure(label) + 28.0
            x1, x2 = x - self._xoff, x + cw - self._xoff
            x += cw + 10.0
            if x2 < 0.0 or x1 > w: continue
            tag = f"chip_{i}"
            bg = self.colors["surface2"]
            items = [rounded_rect(cv, x1, 8.0, x2, 42.0, 17.0, fill=bg, outline=self.colors["border"], width=1, tags=tag),
                     cv.create_text((x1 + x2) / 2.0, 25.0, text=label, fill=self.colors["text"], font=f, tags=tag)]
            hover = lerp_color(bg, self.colors["accent_dark"], 0.5)
            hover_outline = lerp_color(self.colors["border"], self.colors["accent_glow"], 0.8)
            try:
                cv.tag_bind(tag, "<Enter>", lambda e, t=tag, h=hover, ho=hover_outline: (cv.itemconfigure(t, fill=h), cv.itemconfigure(t, outline=ho)))
                cv.tag_bind(tag, "<Leave>", lambda e, t=tag, b=bg, bo=self.colors["border"]: (cv.itemconfigure(t, fill=b), cv.itemconfigure(t, outline=bo)))
                cv.tag_bind(tag, "<Button-1>", lambda e, c=command: self._fire(c))
            except tk.TclError: pass
        self._total = x + 4.0
        cv.configure(scrollregion=(0, 0, max(self._total, w), self.HEIGHT))
        max_off = max(0.0, self._total - w)
        if self._xoff > 1.0:
            cv.create_rectangle(0, 0, 18.0, self.HEIGHT, fill=self.colors["bg"], outline="", tags="fade", stipple="gray50")
        if self._xoff < max_off - 1.0:
            cv.create_rectangle(w - 18.0, 0, w, self.HEIGHT, fill=self.colors["bg"], outline="", tags="fade", stipple="gray50")
    def _fire(self, command): _run_cb(self.on_chip, command, what="chip handler failed")

class Toggle(tk.Canvas):
    """Canvas switch — a pill that slides its knob on click."""

    def __init__(self, parent, initial=False, on_change=None, label="", colors=None, accent_color=None, bg=None):
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.value = bool(initial)
        self.on_change = on_change
        self.label = label
        self._pos = 1.0 if self.value else 0.0
        self._anim = None
        extra = font("Segoe UI Variable Text", FONT_BODY).measure(label) + 16.0 if label else 0.0
        super().__init__(parent, width=int(58.0 + extra), height=36, bg=bg or self.colors["bg"], highlightthickness=0, bd=0)
        self.bind("<Button-1>", lambda e: self._toggle())
    def set_value(self, value, notify=False):
        self.value = bool(value)
        self._animate()
        if notify:
            self._notify()
    def set_accent(self, color):
        self.accent = color
        self._draw()
    def _toggle(self): self.set_value(not self.value, notify=True)
    def _notify(self): _run_cb(self.on_change, self.value, what="toggle callback failed")
    def _animate(self):
        target = 1.0 if self.value else 0.0

        def step():
            if abs(target - self._pos) < 0.02:
                self._pos, self._anim = target, None
                self._draw()
                return
            self._pos += (target - self._pos) * 0.35
            self._draw()
            try: self._anim = self.after(16, step)
            except tk.TclError: self._anim = None
        try: self.after(16, step)
        except tk.TclError: return
    def _draw(self):
        self.delete("all")
        th, y0 = 26.0, 5.0
        if self.value:
            pill, knob = self.accent, lerp_color("#FFFFFF", self.colors["accent_glow"], 0.15)
        else:
            pill, knob = self.colors["surface2"], self.colors["text_dim"]
        if self.value:
            self.create_oval(2.0, y0 - 1.0, 56.0, y0 + th + 1.0,
                             outline=lerp_color(self.accent, self.colors["bg"], 0.35), width=2, fill="")
        self.create_oval(3.0, y0, 55.0, y0 + th,
                         outline=lerp_color(self.accent, self.colors["bg"], 0.5) if self.value else self.colors["border"],
                         width=1, fill=pill)
        kd = th - 6.0
        kx = 6.0 + self._pos * (52.0 - 6.0 - kd)
        self.create_oval(kx, y0 + 3.0, kx + kd, y0 + 3.0 + kd, fill=knob, outline="")
        if self.label:
            self.create_text(61.0, y0 + th / 2.0, text=self.label, anchor="w", fill=self.colors["text"], font=font("Segoe UI Variable Text", FONT_BODY))

class Slider(tk.Canvas):
    """Horizontal value slider (canvas track + knob, drag to set)."""

    def __init__(self, parent, value=1.0, lo=0.5, hi=2.0, on_change=None, colors=None, accent_color=None, bg=None, width=170):
        self.colors = colors or COLORS
        self.accent = accent_color or self.colors["accent"]
        self.lo, self.hi = float(lo), float(hi)
        self.value = float(value)
        self.on_change = on_change
        super().__init__(parent, width=width, height=30, bg=bg or self.colors["bg"], highlightthickness=0, bd=0)
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._press)
        self._draw()
    def set_value(self, value, notify=False):
        self.value = min(self.hi, max(self.lo, float(value)))
        self._draw()
        if notify:
            self._notify()
    def set_accent(self, color):
        self.accent = color
        self._draw()
    def _notify(self): _run_cb(self.on_change, self.value, what="slider callback failed")
    def _press(self, event):
        w = max(float(self.winfo_width()), 1.0)
        fx = min(1.0, max(0.0, (event.x - 7.0) / (w - 14.0)))
        self.set_value(self.lo + fx * (self.hi - self.lo), notify=True)
    def _draw(self):
        self.delete("all")
        w = float(self.winfo_width())
        y = 14.0
        fx = (self.value - self.lo) / (self.hi - self.lo)
        rounded_rect(self, 3.0, y - 3.0, w - 3.0, y + 3.0, 3.0, outline="", fill=self.colors["surface2"])
        if fx > 0.0:
            rounded_rect(self, 3.0, y - 3.0, 3.0 + (w - 6.0) * fx, y + 3.0, 3.0, outline="", fill=self.accent)
        kx = 7.0 + (w - 14.0) * fx
        self.create_oval(kx - 7.0, y - 7.0, kx + 7.0, y + 7.0, outline=self.colors["border"], width=1, fill=lerp_color("#FFFFFF", self.accent, 0.25))
        self.create_oval(kx - 10.5, y - 10.5, kx + 10.5, y + 10.5, outline=lerp_color(self.accent, self.colors["bg"], 0.55), width=1, fill="")

class SliderRow(tk.Frame):
    """Labelled slider row with a live value readout."""

    def __init__(self, parent, label, value=1.0, lo=0.5, hi=2.0, on_change=None, colors=None, accent_color=None, bg=None, suffix="×", digits=2, fmt=None):
        self.colors = colors or COLORS
        self.suffix, self.digits, self.fmt = suffix, digits, fmt
        self.on_change = on_change
        bgc = bg or self.colors["bg"]
        super().__init__(parent, bg=bgc)
        self._lbl = tk.Label(self, text="", bg=bgc, fg=self.colors["text"], font=mono_font(MONO_SMALL), width=6, anchor="e")
        self._lbl.pack(side="right", padx=(6, 0))
        self._slider = Slider(self, value=value, lo=lo, hi=hi, on_change=self._on_change, colors=self.colors, accent_color=accent_color, bg=bgc)
        self._slider.pack(side="right", fill="x", expand=True)
        tk.Label(self, text=label, bg=bgc, fg=self.colors["text"], font=font("Segoe UI Variable Text", FONT_BODY), anchor="w").pack(side="left", fill="x", expand=True)
        self._refresh()
    def set_value(self, value, notify=False):
        self._slider.set_value(value, notify=notify)
        self._refresh()
    def get_value(self): return self._slider.value
    def set_accent(self, color): self._slider.set_accent(color)
    def _on_change(self, value):
        self._refresh()
        _run_cb(self.on_change, value, what="slider-row callback failed")
    def _refresh(self):
        v = self._slider.value
        self._lbl.configure(text=self.fmt.format(v) if self.fmt else f"{v:.{self.digits}f}{self.suffix}")

class Toast:
    """Stack of slide-in notification cards pinned top-right."""
    WIDTH, PAD, GAP, LIFETIME, HEIGHT = 330, 14, 10, 4.8, 68

    def __init__(self, parent, colors=None):
        self.parent = parent
        self.colors = colors or COLORS
        self._cards = []
    def show(self, title, message):
        card = _ToastCard(self, self.parent, title, message, self.colors)
        self._cards.append(card)
        card.slide_in(self._cards.index(card))
        if len(self._cards) > 4:
            self._cards[0].close()
    def _remove(self, card):
        if card in self._cards:
            self._cards.remove(card)
        for i, c in enumerate(self._cards):
            c.animate_to(self.PAD + i * (self.HEIGHT + self.GAP))

class _ToastCard:
    """A single toast card — canvas-drawn, slides in/out."""

    def __init__(self, owner, parent, title, message, colors):
        self.owner, self.parent, self.colors = owner, parent, colors
        self.y = -Toast.HEIGHT
        self._after = None
        self.frame = tk.Frame(parent, bg=colors["bg"])
        self.cv = tk.Canvas(self.frame, width=Toast.WIDTH, height=Toast.HEIGHT, bg=colors["surface"], highlightthickness=0, bd=0)
        self.cv.pack()
        rounded_rect(self.cv, 1.0, 1.0, Toast.WIDTH - 1.0, Toast.HEIGHT - 1.0, 12.0, fill=colors["surface"], outline=colors["border"], width=1)
        rounded_rect(self.cv, 1.0, 10.0, 4.0, Toast.HEIGHT - 10.0, 1.5, fill=colors["accent"], outline="")
        self.cv.create_text(14, 12, text=title, anchor="w", fill=colors["accent_glow"], font=font("Segoe UI Variable Text", FONT_MED, "bold"))
        for i, line in enumerate(wrap_text(message, font("Segoe UI Variable Text", FONT_MED), Toast.WIDTH - 28.0)[:2]): self.cv.create_text(14, 28 + i * 17, text=line, anchor="w", fill=colors["text"], font=font("Segoe UI Variable Text", FONT_MED))
    def slide_in(self, index):
        self.frame.place(x=self.parent.winfo_width() - Toast.WIDTH - Toast.PAD, y=-Toast.HEIGHT)
        self.animate_to(Toast.PAD + index * (Toast.HEIGHT + Toast.GAP))
        self._after = self.frame.after(int(Toast.LIFETIME * 1000), self.close)
    def animate_to(self, y):
        target = int(y)

        def step():
            if abs(target - self.y) < 1.5:
                self.y = target
                self._place()
                return
            self.y += (target - self.y) * 0.25
            self._place()
            try: self.frame.after(16, step)
            except tk.TclError: return
        self.frame.after(16, step)
    def _place(self):
        try: w = self.parent.winfo_width()
        except tk.TclError: return
        self.frame.place(x=w - Toast.WIDTH - Toast.PAD, y=self.y)
    def close(self):
        _after_cancel(self.frame, self._after); self._after = None
        self.owner._remove(self)
        try: self.frame.destroy()
        except tk.TclError: pass
