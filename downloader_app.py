"""NEMESIS Media Downloader — standalone dark-violet download app.

Paste a YouTube (or any supported) link, pick Music or Video, and download it
to Nemesis/Media. Drives the shared :class:`assistant.downloader.Downloader`,
which uses yt-dlp + a bundled pip-included ffmpeg. Run directly with
``python downloader_app.py`` or via ``run_downloader.bat``. Only stdlib
(tkinter) + yt-dlp + imageio-ffmpeg are required.
"""
from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# Make the project root importable when run as a script.
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from assistant.downloader import (  # noqa: E402
    DownloadError,
    Downloader,
    DownloadProgress,
    MediaInfo,
    get_ffmpeg_path,
)
from assistant.downloader.downloader import FORMAT_LABELS  # noqa: E402
from assistant.ui import theme  # noqa: E402
from assistant.util import get_logger  # noqa: E402

log = get_logger("downloader_app")

C = theme.COLORS


def _clean_filename(name: str) -> str:
    invalid = '<>:"/\\|?*'
    for ch in invalid:
        name = name.replace(ch, "_")
    return name.strip() or "download"


class DownloaderApp:
    """The NEMESIS media downloader window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NEMESIS Media Downloader")
        self.root.geometry("600x680")
        self.root.configure(bg=C["bg"])
        self.root.minsize(520, 560)

        self.downloader = Downloader()
        self._busy = False
        self._cancel_event: threading.Event | None = None
        self._links: list[str] = []
        self._queue_index = 0
        self._dest_var = tk.StringVar(value=str(self.downloader.download_dir))
        self._mode_var = tk.StringVar(value="music")

        self._build_widgets()
        self._update_status(
            f"Ready  •  ffmpeg: {'found' if get_ffmpeg_path() else 'MISSING (audio/merge will fail)'}"
        )

    # ------------------------------------------------------------------
    # widget construction
    # ------------------------------------------------------------------
    def _build_widgets(self) -> None:
        container = tk.Frame(self.root, bg=C["bg"])
        container.pack(fill="both", expand=True, padx=18, pady=16)

        # Title
        tk.Label(
            container, text="NEMESIS Media Downloader", bg=C["bg"], fg=C["text"],
            font=theme.font("Segoe UI Variable Text", 18, "bold"), anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text="Download music (mp3) or video (mp4) from YouTube and hundreds of other sites.",
            bg=C["bg"], fg=C["text_dim"],
            font=theme.font("Segoe UI Variable Text", 10), anchor="w", justify="left",
        ).pack(fill="x", pady=(2, 12))

        # Links input
        tk.Label(container, text="Link(s) — one per line", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(anchor="w")
        self.links_text = tk.Text(
            container, height=5, bg=C["input_bg"], fg=C["text"], insertbackground=C["text"],
            relief="flat", bd=1, highlightthickness=1, highlightbackground=C["border"],
            highlightcolor=C["border"], font=theme.font("Segoe UI Variable Text", 11),
        )
        self.links_text.pack(fill="x", pady=(4, 8))
        self.links_text.insert("1.0", "")

        # Mode + destination row
        row = tk.Frame(container, bg=C["bg"])
        row.pack(fill="x", pady=(0, 8))

        mode_frame = tk.Frame(row, bg=C["bg"])
        mode_frame.pack(side="left")
        tk.Label(mode_frame, text="Format", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(anchor="w")
        self.mode_combo = ttk.Combobox(
            mode_frame, textvariable=self._mode_var, state="readonly", width=22,
            values=list(FORMAT_LABELS.values()),
        )
        self.mode_combo.current(0)
        self.mode_combo.pack(pady=(2, 0))

        dest_frame = tk.Frame(row, bg=C["bg"])
        dest_frame.pack(side="right", fill="x", expand=True, padx=(12, 0))
        tk.Label(dest_frame, text="Save to", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(anchor="w")
        dest_row = tk.Frame(dest_frame, bg=C["bg"])
        dest_row.pack(fill="x", pady=(2, 0))
        self.dest_entry = tk.Entry(
            dest_row, textvariable=self._dest_var, bg=C["input_bg"], fg=C["text"],
            insertbackground=C["text"], relief="flat", bd=1, highlightthickness=1,
            highlightbackground=C["border"], highlightcolor=C["border"],
            font=theme.font("Segoe UI Variable Text", 10),
        )
        self.dest_entry.pack(side="left", fill="x", expand=True)
        self._btn_browse = self._make_button(dest_row, "…", self._on_browse, small=True)
        self._btn_browse.pack(side="left", padx=(4, 0))

        # Queue list
        tk.Label(container, text="Queue", bg=C["bg"], fg=C["text_dim"],
                 font=theme.font("Segoe UI Variable Text", 10)).pack(anchor="w", pady=(4, 0))
        list_frame = tk.Frame(container, bg=C["bg"])
        list_frame.pack(fill="both", expand=True, pady=(4, 8))
        self.queue = tk.Listbox(
            list_frame, bg=C["surface"], fg=C["text"], selectbackground=C["accent"],
            selectforeground=C["text"], highlightthickness=1, highlightbackground=C["border"],
            highlightcolor=C["border"], relief="flat",
            font=theme.font("Segoe UI Variable Text", 10),
        )
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.queue.yview)
        self.queue.configure(yscrollcommand=scroll.set)
        self.queue.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        # Progress
        self.progress = ttk.Progressbar(container, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(0, 4))
        self.status_label = tk.Label(
            container, text="Ready", bg=C["bg"], fg=C["text_dim"], anchor="w",
            font=theme.font("Segoe UI Variable Text", 10),
        )
        self.status_label.pack(fill="x")

        # Action buttons
        actions = tk.Frame(container, bg=C["bg"])
        actions.pack(fill="x", pady=(8, 0))
        self._btn_add = self._make_button(actions, "＋ Add to queue", self._on_add)
        self._btn_add.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self._btn_download = self._make_button(actions, "⬇ Download all", self._on_download, accent=True)
        self._btn_download.pack(side="left", expand=True, fill="x", padx=4)
        self._btn_cancel = self._make_button(actions, "✕ Cancel", self._on_cancel)
        self._btn_cancel.pack(side="left", expand=True, fill="x", padx=(4, 0))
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
        self._btn_add.config(state="normal" if not self._busy else "disabled")
        self._btn_download.config(state="normal" if (self._links and not self._busy) else "disabled")
        self._btn_cancel.config(state="normal" if self._busy else "disabled")

    def _update_status(self, msg: str) -> None:
        self.status_label.config(text=msg)
        self.root.update_idletasks()

    def _mode_key(self) -> str:
        val = self._mode_var.get()
        for k, v in FORMAT_LABELS.items():
            if v == val:
                return k
        return "music"

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _on_add(self) -> None:
        text = self.links_text.get("1.0", tk.END).strip()
        if not text:
            return
        added = 0
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if line not in self._links:
                self._links.append(line)
                self.queue.insert(tk.END, line)
                added += 1
        self.links_text.delete("1.0", tk.END)
        if added:
            self._update_status(f"Added {added} link(s) to queue.")
            self._set_buttons_enabled()

    def _on_browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self._dest_var.get() or os.path.expanduser("~"))
        if chosen:
            self._dest_var.set(chosen)

    def _on_cancel(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._update_status("Cancelling…")

    def _on_download(self) -> None:
        if self._busy or not self._links:
            return
        dest = self._dest_var.get().strip() or str(self.downloader.download_dir)
        try:
            self.downloader.download_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("NEMESIS Downloader", f"Bad save folder:\n{exc}")
            return
        self._busy = True
        self._cancel_event = threading.Event()
        self._set_buttons_enabled()
        mode = self._mode_key()
        threading.Thread(
            target=self._worker, args=(list(self._links), dest, mode), daemon=True
        ).start()

    def _worker(self, links: list[str], dest: str, mode: str) -> None:
        dler = Downloader(download_dir=dest)
        total = len(links)
        done = 0
        try:
            for i, url in enumerate(links, start=1):
                if self._cancel_event.is_set():
                    break
                self.root.after(0, lambda i=i, url=url: self._update_status(
                    f"Downloading ({i}/{total}): {_short(url)}"))
                dler.download(
                    url, mode,
                    progress_cb=lambda p, i=i: self.root.after(0, self._on_progress, i, total, p),
                    cancel_event=self._cancel_event,
                )
                done += 1
            ok = not self._cancel_event.is_set()
            msg = f"Done — saved {done}/{total} item(s) to:\n{dest}" if ok else "Cancelled."
            self.root.after(0, self._finish, True, msg)
        except DownloadError as exc:
            log.warning("download error: %s", exc)
            self.root.after(0, self._finish, False, f"Error:\n{exc}")
        except Exception as exc:  # noqa: BLE001 - surface anything unexpected
            log.exception("unexpected download error")
            self.root.after(0, self._finish, False, f"Unexpected error:\n{exc}")

    def _on_progress(self, index: int, total: int, p: DownloadProgress) -> None:
        pct = p.percent if p.percent is not None else 0.0
        self.progress["value"] = pct
        self._update_status(
            f"[{index}/{total}] {_short(p.filename)}  •  {p.status}  •  {p.percent_text}"
        )

    def _finish(self, success: bool, msg: str) -> None:
        self._busy = False
        self._cancel_event = None
        self.progress["value"] = 0
        self._links.clear()
        self.queue.delete(0, tk.END)
        self._set_buttons_enabled()
        self._update_status(msg)
        if success:
            messagebox.showinfo("NEMESIS Downloader", msg)


def _short(s: str, n: int = 60) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def main() -> int:
    """Entry point. Returns 0 on clean exit, 1 on failure."""
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001 - no display / Tk unavailable
        print("no display")
        log.warning("could not open Tk display: %s", exc)
        return 1
    try:
        DownloaderApp(root)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
