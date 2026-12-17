"""NEMESIS Music Player — standalone dark-violet local audio player.

A dependency-free tkinter GUI that drives the shared pygame controller from
``assistant.music.player``. Run directly with ``python music_player.py`` or
via ``run_music_player.bat``. Only stdlib (tkinter) + pygame are required.
"""
from __future__ import annotations

import os
import sys
import tkinter as tk
from tkinter import ttk

# Make the project root importable when run as a script.
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from assistant.music.player import controller, detect_library  # noqa: E402
from assistant.ui import theme  # noqa: E402
from assistant.util import get_logger  # noqa: E402

log = get_logger("music_player")

C = theme.COLORS


def _fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    return f"{m}:{s:02d}"


class MusicPlayerApp:
    """The NEMESIS music player window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NEMESIS Music Player")
        self.root.geometry("480x600")
        self.root.configure(bg=C["bg"])
        self.root.minsize(420, 520)

        self._library: list[str] = []
        self._shuffle_var = tk.BooleanVar(value=False)

        self._build_widgets()
        self._poll()

    # -- widget construction ----------------------------------------------
    def _build_widgets(self) -> None:
        # Now playing header
        header = tk.Frame(self.root, bg=C["bg"])
        header.pack(fill="x", padx=16, pady=(16, 4))

        self.title_label = tk.Label(
            header, text="Nothing playing", bg=C["bg"], fg=C["text"],
            font=theme.font("Segoe UI Variable Text", 16, "bold"), anchor="w",
        )
        self.title_label.pack(fill="x")

        self.status_label = tk.Label(
            header, text="Stopped", bg=C["bg"], fg=C["text_dim"],
            font=theme.font("Segoe UI Variable Text", 11), anchor="w",
        )
        self.status_label.pack(fill="x", pady=(2, 0))

        # Playlist
        list_frame = tk.Frame(self.root, bg=C["bg"])
        list_frame.pack(fill="both", expand=True, padx=16, pady=8)

        self.listbox = tk.Listbox(
            list_frame, bg=C["surface"], fg=C["text"], selectbackground=C["accent"],
            selectforeground=C["text"], highlightthickness=1,
            highlightbackground=C["border"], highlightcolor=C["border"],
            relief="flat", font=theme.font("Segoe UI Variable Text", 11),
        )
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.listbox.bind("<Double-Button-1>", self._on_double_click)

        # Transport controls
        controls = tk.Frame(self.root, bg=C["bg"])
        controls.pack(fill="x", padx=16, pady=8)

        self._btn_prev = self._make_button(controls, "⏮ Previous", self._on_prev)
        self._btn_prev.pack(side="left", expand=True, fill="x", padx=(0, 4))

        self._btn_play = self._make_button(controls, "▶ Play", self._on_play_pause, accent=True)
        self._btn_play.pack(side="left", expand=True, fill="x", padx=4)

        self._btn_next = self._make_button(controls, "Next ⏭", self._on_next)
        self._btn_next.pack(side="left", expand=True, fill="x", padx=4)

        self._btn_stop = self._make_button(controls, "⏹ Stop", self._on_stop)
        self._btn_stop.pack(side="left", expand=True, fill="x", padx=(4, 0))

        # Volume + shuffle + scan
        bottom = tk.Frame(self.root, bg=C["bg"])
        bottom.pack(fill="x", padx=16, pady=(4, 16))

        vol_frame = tk.Frame(bottom, bg=C["bg"])
        vol_frame.pack(fill="x", pady=(0, 6))
        tk.Label(vol_frame, text="Volume", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(side="left")
        self.volume = ttk.Scale(vol_frame, from_=0, to=100, orient="horizontal",
                                command=self._on_volume)
        self.volume.set(100)
        self.volume.pack(side="left", fill="x", expand=True, padx=8)

        self.shuffle_btn = self._make_button(bottom, "Shuffle", self._on_shuffle)
        self.shuffle_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))

        self.scan_btn = self._make_button(bottom, "Scan / Refresh", self._on_scan, accent=True)
        self.scan_btn.pack(side="left", expand=True, fill="x", padx=(4, 0))

    def _make_button(self, parent: tk.Widget, text: str, cmd, accent: bool = False) -> tk.Button:
        bg = C["accent"] if accent else C["surface2"]
        fg = C["text"]
        active = C["accent_glow"] if accent else C["surface3"]
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=active,
            activeforeground=fg, relief="flat", bd=0, padx=8, pady=6,
            font=theme.font("Segoe UI Variable Text", 10, "bold"),
            cursor="hand2",
        )

    # -- actions -----------------------------------------------------------
    def _on_scan(self) -> None:
        self._library = detect_library()
        self.listbox.delete(0, tk.END)
        if not self._library:
            self.status_label.config(text="No audio files found — add music to your Music/Downloads/Desktop/Documents folders.")
            return
        for path in self._library:
            self.listbox.insert(tk.END, os.path.basename(path))
        self.status_label.config(text=f"Found {len(self._library)} track(s). Double-click to play.")

    def _on_double_click(self, _event: object) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self._library):
            controller.play_playlist(self._library, start_index=idx)

    def _on_play_pause(self) -> None:
        if controller.current() is None:
            if self._library:
                controller.play_playlist(self._library)
            else:
                self._on_scan()
                if self._library:
                    controller.play_playlist(self._library)
            return
        controller.toggle()

    def _on_prev(self) -> None:
        controller.previous_track()

    def _on_next(self) -> None:
        controller.next_track()

    def _on_stop(self) -> None:
        controller.stop()

    def _on_volume(self, val: str) -> None:
        try:
            controller.set_volume(float(val) / 100.0)
        except ValueError:
            pass

    def _on_shuffle(self) -> None:
        self._shuffle_var.set(not self._shuffle_var.get())
        controller.shuffle_toggle()
        self.shuffle_btn.config(
            bg=C["accent"] if self._shuffle_var.get() else C["surface2"])

    # -- polling -----------------------------------------------------------
    def _poll(self) -> None:
        try:
            info = controller.now_playing()
            if info["path"]:
                title = info["title"] or os.path.basename(info["path"])
                artist = info["artist"] or "Unknown"
                self.title_label.config(text=f"{title} — {artist}")
                pos = _fmt_time(info["position"])
                dur = _fmt_time(info["duration"]) if info["duration"] else "--:--"
                state = "Playing" if info["playing"] else ("Paused" if info["path"] else "Stopped")
                self.status_label.config(
                    text=f"{state}  •  {pos} / {dur}  •  {info['queue_length']} in queue")
                self._btn_play.config(text="⏸ Pause" if info["playing"] else "▶ Play")
            else:
                self._btn_play.config(text="▶ Play")
        except Exception:
            pass
        self.root.after(500, self._poll)


def main() -> int:
    """Entry point. Returns 0 on clean exit, 1 on failure."""
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001 - no display / Tk unavailable
        print("no display")
        log.warning("could not open Tk display: %s", exc)
        return 1

    try:
        if not controller.ensure_ready():
            print("no audio device")
            log.warning("audio backend failed to initialize")
        app = MusicPlayerApp(root)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        pass
    finally:
        controller.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
