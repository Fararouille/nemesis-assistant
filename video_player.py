"""NEMESIS Video Browser — standalone dark-violet app for downloaded videos.

Lists the video files (mp4/webm/mkv/mov…) that the Media Downloader saved into
Nemesis/Media and lets you play any of them with your default video player,
open the folder in Explorer, or refresh the list. Run directly with
``python video_player.py`` or via the web UI's Apps hub. Only stdlib (tkinter)
is required.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# Make the project root importable when run as a script.
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from assistant.downloader.downloader import DEFAULT_DOWNLOAD_DIR  # noqa: E402
from assistant.ui import theme  # noqa: E402
from assistant.util import get_logger  # noqa: E402

log = get_logger("video_player")

C = theme.COLORS

# Video file extensions we consider "videos" (vs. audio) in the Media folder.
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg"}


def _human_size(num: float) -> str:
    """Format a byte count into a readable string (e.g. 8.2 MB)."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(num)} B"
            return f"{num:.1f} {unit}" if num >= 10 else f"{num:.2f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


class VideoPlayerApp:
    """The NEMESIS video browser window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NEMESIS Video Browser")
        self.root.geometry("680x520")
        self.root.configure(bg=C["bg"])
        self.root.minsize(560, 400)

        self.media_dir = DEFAULT_DOWNLOAD_DIR
        self._files: list[tuple[str, int]] = []  # (name, size_bytes)
        self._name_index: dict[str, int] = {}

        self._build_widgets()
        self._refresh()

    # ------------------------------------------------------------------
    # widget construction
    # ------------------------------------------------------------------
    def _build_widgets(self) -> None:
        container = tk.Frame(self.root, bg=C["bg"])
        container.pack(fill="both", expand=True, padx=18, pady=16)

        # Title
        tk.Label(
            container, text="NEMESIS Video Browser", bg=C["bg"], fg=C["text"],
            font=theme.font("Segoe UI Variable Text", 18, "bold"), anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text="Videos saved by the Media Downloader — pick one to play.",
            bg=C["bg"], fg=C["text_dim"],
            font=theme.font("Segoe UI Variable Text", 10), anchor="w", justify="left",
        ).pack(fill="x", pady=(2, 10))

        # Folder row (shows where we're looking + browse to another folder)
        folder_row = tk.Frame(container, bg=C["bg"])
        folder_row.pack(fill="x", pady=(0, 8))
        self.folder_var = tk.StringVar(value=str(self.media_dir))
        self.folder_entry = tk.Entry(
            folder_row, textvariable=self.folder_var, bg=C["input_bg"], fg=C["text"],
            insertbackground=C["text"], relief="flat", bd=1, highlightthickness=1,
            highlightbackground=C["border"], highlightcolor=C["border"],
            font=theme.font("Segoe UI Variable Text", 9),
        )
        self.folder_entry.pack(side="left", fill="x", expand=True)
        self._btn_browse = self._make_button(folder_row, "…", self._on_browse, small=True)
        self._btn_browse.pack(side="left", padx=(4, 0))

        # Video list
        tk.Label(container, text="Videos", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(anchor="w", pady=(4, 0))
        list_frame = tk.Frame(container, bg=C["bg"])
        list_frame.pack(fill="both", expand=True, pady=(4, 8))
        self.list = tk.Listbox(
            list_frame, bg=C["surface"], fg=C["text"], selectbackground=C["accent"],
            selectforeground=C["text"], highlightthickness=1, highlightbackground=C["border"],
            highlightcolor=C["border"], relief="flat",
            font=theme.font("Segoe UI Variable Text", 10),
        )
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list.bind("<Double-Button-1>", lambda _e: self._on_play())
        self.list.bind("<Return>", lambda _e: self._on_play())

        # Status line
        self.status_label = tk.Label(
            container, text="", bg=C["bg"], fg=C["text_dim"], anchor="w",
            font=theme.font("Segoe UI Variable Text", 10),
        )
        self.status_label.pack(fill="x", pady=(0, 8))

        # Action buttons
        actions = tk.Frame(container, bg=C["bg"])
        actions.pack(fill="x")
        self._btn_play = self._make_button(actions, "▶ Play", self._on_play, accent=True)
        self._btn_play.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self._btn_open = self._make_button(actions, "📂 Open folder", self._on_open_folder)
        self._btn_open.pack(side="left", expand=True, fill="x", padx=4)
        self._btn_refresh = self._make_button(actions, "⟳ Refresh", self._on_refresh)
        self._btn_refresh.pack(side="left", expand=True, fill="x", padx=(4, 0))
        self._set_buttons_enabled()

    def _make_button(self, parent: tk.Widget, text: str, cmd, accent: bool = False,
                     small: bool = False) -> tk.Button:
        bg = C["accent"] if accent else C["surface2"]
        fg = C["text"]
        active = C["accent_glow"] if accent else C["surface3"]
        pad = (4, 2) if small else (8, 8)
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=active,
            activeforeground=fg, relief="flat", bd=0, padx=pad[0], pady=pad[1],
            font=theme.font("Segoe UI Variable Text", 10, "bold"), cursor="hand2",
        )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _set_buttons_enabled(self) -> None:
        has_sel = bool(self.list.curselection())
        self._btn_play.config(state="normal" if has_sel else "disabled")

    def _update_status(self, msg: str) -> None:
        self.status_label.config(text=msg)
        self.root.update_idletasks()

    def _selected_name(self) -> str | None:
        sel = self.list.curselection()
        if not sel:
            return None
        name = self.list.get(sel[0])
        return name if name else None

    def _refresh(self, browse_to: str | None = None) -> None:
        """Rebuild the video list from the current folder."""
        if browse_to is not None:
            self.media_dir = browse_to
            self.folder_var.set(str(browse_to))
        elif self.folder_var.get().strip():
            self.media_dir = self.folder_var.get().strip()

        self.list.delete(0, tk.END)
        self._files = []
        self._name_index = {}

        try:
            entries = sorted(os.scandir(self.media_dir), key=lambda e: e.name.lower())
        except (OSError, TypeError):
            entries = []

        for entry in entries:
            if not entry.is_file():
                continue
            ext = os.path.splitext(entry.name)[1].lower()
            if ext not in VIDEO_EXTS:
                continue
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            self._files.append((entry.name, size))
            self._name_index[entry.name] = len(self._files) - 1
            self.list.insert(tk.END, entry.name)

        n = len(self._files)
        self._update_status(
            f"{n} video(s) in {self.media_dir}" if n else f"No videos found in {self.media_dir}."
        )
        self._set_buttons_enabled()

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _on_browse(self) -> None:
        chosen = filedialog.askdirectory(
            initialdir=str(self.media_dir) or os.path.expanduser("~"))
        if chosen:
            self._refresh(browse_to=chosen)

    def _on_refresh(self) -> None:
        self._refresh()

    def _on_open_folder(self) -> None:
        if not os.path.isdir(self.media_dir):
            messagebox.showerror("NEMESIS Video Browser", f"Folder not found:\n{self.media_dir}")
            return
        try:
            os.startfile(str(self.media_dir))  # noqa: S606 - OS launcher for user's folder
        except Exception as exc:  # noqa: BLE001 - surface any launcher failure
            log.warning("could not open folder: %s", exc)
            messagebox.showerror("NEMESIS Video Browser", f"Could not open folder:\n{exc}")

    def _on_play(self) -> None:
        name = self._selected_name()
        if not name:
            return
        path = os.path.join(self.media_dir, name)
        if not os.path.isfile(path):
            messagebox.showerror("NEMESIS Video Browser", f"File is missing:\n{path}")
            self._refresh()
            return
        try:
            os.startfile(path)  # noqa: S606 - launch in the user's default video player
        except Exception as exc:  # noqa: BLE001 - surface any launcher failure
            log.warning("could not play video: %s", exc)
            messagebox.showerror("NEMESIS Video Browser", f"Could not play that video:\n{exc}")
            return
        self._update_status(f"Opening in your default player — {name}")


def main() -> int:
    """Entry point. Returns 0 on clean exit, 1 on failure."""
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001 - no display / Tk unavailable
        print("no display")
        log.warning("could not open Tk display: %s", exc)
        return 1
    try:
        VideoPlayerApp(root)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
