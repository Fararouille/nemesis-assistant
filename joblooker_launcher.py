"""Launch the JobLooker Streamlit app (C:\\Users\\hp\\Desktop\\joblooker).

Standalone launcher so the Nemesis Apps hub can start a Streamlit-based
companion app. Streamlit must run with Python's `-m streamlit` entrypoint
(native `pythonw script.py` would import this file, not the app), so this
wrapper re-invokes the interpreter that has Streamlit installed.
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path

JOBSLK_DIR = Path(r"C:\Users\hp\Desktop\joblooker")
APP = JOBSLK_DIR / "app.py"
PORT = int(os.environ.get("JOBSLK_PORT", "8501"))
URL = f"http://localhost:{PORT}"


def _streamlit_python() -> str:
    """Return the interpreter that already has Streamlit importable."""
    # Fall back to this process's interpreter first (matches app.py directly).
    candidates = [sys.executable, str(Path(sys.base_prefix) / "python.exe")]
    for py in candidates:
        try:
            probe = subprocess.run(
                [py, "-c", "import streamlit, sys; print(streamlit.__version__)"],
                capture_output=True, text=True, timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and probe.stdout.strip():
            return py
    return candidates[0]


def main() -> None:
    if not APP.exists():
        return
    py = _streamlit_python()
    cmd = [py, "-m", "streamlit", "run", str(APP), "--server.headless", "true",
           "--server.port", str(PORT),
           "--browser.gatherUsageStats", "false"]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen(cmd, cwd=str(JOBSLK_DIR), creationflags=creationflags)
    webbrowser.open(URL)


if __name__ == "__main__":
    main()
