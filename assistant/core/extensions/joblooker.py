"""NEMESIS extension: read/report and open the JobLooker job-search app.

Detects intents about the user's own JobLooker instance (a Streamlit app
whose SQLite DB lives at data/database/joblooker.db) and:

- opens JobLooker ("open joblooker", "launch joblooker", ...) via
  ``streamlit run app.py`` in the joblooker CWD,
- reports job-search status ("how is my job search going", "how many
  applications did I send", stats/progress),
- lists tracked jobs / sent applications from the DB.

Read-only + open. It never sends emails nor submits applications — those
stay manual inside the JobLooker dashboard. Returns None for any unrelated
text, and never raises (extensions run before all built-ins; a broken
extension must not crash the app).

``ctx`` is the live CommandExecutor; ``ctx._notifier(title, msg)`` posts a
toast. ``text`` is already lowercased and prefix-stripped.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Any, Optional

from assistant.core.commands import CommandResult

# ---------------------------------------------------------------------------
# JobLooker location / launch
# ---------------------------------------------------------------------------
_JOBLOOKER_DIR = r"C:\Users\hp\Desktop\joblooker"
_DB_PATH = os.path.join(_JOBLOOKER_DIR, "data", "database", "joblooker.db")

# Phrases that open the app.
_OPEN_WORDS = (
    "open joblooker", "launch joblooker", "start joblooker",
    "open joblooker app", "open the joblooker app", "run joblooker",
    "open the job application dashboard", "open job app",
)

# Keywords that mark an intent as about the JobLooker dataset.
_TOPIC_WORDS = (
    "joblooker", "job looker", "job search", "job application",
    "application", "applications",   # any job-application mention
    "applied", "jobs i applied", "applied jobs", "job hunting", "job seek",
    "to my jobs", "my jobs", "tracked jobs",
)


def _stats() -> dict:
    """Read aggregate counts from the JobLooker DB. Empty dict on any failure."""
    try:
        # Import joblooker's database module directly (never app.py / email_sender).
        sys.path.insert(0, _JOBLOOKER_DIR)
        from database import db  # noqa: WPS433 - backend lives in another project
    except Exception:
        return {}
    try:
        if not os.path.exists(db.db_path):
            return {}
        return dict(db.get_application_stats() or {})
    except Exception:
        return {}


def _is_already_running() -> bool:
    """True if a JobLooker/streamlit process is already up (likely on 8501)."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*streamlit*run*app.py*' }"],
            capture_output=True, text=True, timeout=15,
        )
        return bool(out.stdout and "ProcessId" in out.stdout)
    except Exception:
        return False


def _open_app(ctx: Any) -> bool:
    """Launch JobLooker (streamlit). If already running, just open the browser."""
    if _is_already_running():
        return _open_browser_fallback(ctx)
    try:
        exe = sys.executable
        subprocess.Popen(
            [exe, "-m", "streamlit", "run", "app.py"],
            cwd=_JOBLOOKER_DIR,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        pass
    try:
        os.startfile(os.path.join(_JOBLOOKER_DIR, "app.py"))
        return True
    except Exception:
        return _open_browser_fallback(ctx)


def _open_browser_fallback(ctx: Any) -> bool:
    try:
        return bool(ctx._open_browser("http://localhost:8501"))
    except Exception:
        return False


def _list_jobs(limit: int = 5) -> str:
    """Compose a short human summary of tracked jobs."""
    try:
        sys.path.insert(0, _JOBLOOKER_DIR)
        from database import db
    except Exception:
        return ""
    try:
        jobs = db.get_jobs()
    except Exception:
        return ""
    if not jobs:
        return "I don't see any tracked jobs in your JobLooker yet."
    jobs = jobs[-limit:]  # most recent first is DB order; show the latest slice
    lines = [f"I can see {len(jobs)} tracked job{'' if len(jobs) == 1 else 's'} right now:"]
    for j in reversed(jobs):
        title = (j.get("title") or "Untitled").strip()
        company = (j.get("company") or "Unknown").strip()
        loc = (j.get("location") or "").strip()
        line = f"- {title} at {company}"
        if loc:
            line += f" ({loc})"
        if j.get("is_applied"):
            line += " [applied]"
        lines.append(line)
    return "\n".join(lines)


def _list_sent(limit: int = 5) -> str:
    """Summarize application emails actually sent."""
    try:
        sys.path.insert(0, _JOBLOOKER_DIR)
        from database import db
        rows = db.get_sent_applications()
    except Exception:
        return ""
    if not rows:
        return "No application emails have been sent yet from JobLooker."
    lines = [f"Here are the latest of {len(rows)} sent application{'s' if len(rows) != 1 else ''}:"]
    for r in rows[-limit:]:
        lines.append(f"- {r.get('company') or '?'} | {r.get('title') or ''} | "
                     f"{r.get('recipient') or ''} | {r.get('status') or ''}")
    return "\n".join(lines)


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Return a CommandResult for a JobLooker intent, else None."""
    t = (text or "").strip()

    # 1) Open the app.
    if any(t == w or t.startswith(w) for w in _OPEN_WORDS):
        ok = _open_app(ctx)
        if ok:
            line = "Opening JobLooker — it should load in your browser shortly."
        else:
            line = "I couldn't open JobLooker. Try launching 'streamlit run app.py' from the joblooker folder."
        try:
            ctx._notifier("JobLooker", "Opening the dashboard" if ok else "Couldn't open JobLooker")
        except Exception:
            pass
        return CommandResult(True, line, action="joblooker:open")

    # 2) Honestly decline unrelated text quickly — return None unless topic matches.
    if not any(w in t for w in _TOPIC_WORDS):
        return None

    # 3) Stats / progress.
    if any(w in t for w in ("how many", "stats", "status", "progress",
                            "how is my job search", "how are my applications",
                            "how's my job search", "what is my job search",
                            "report", "update on")):
        s = _stats()
        if not s:
            return CommandResult(
                True,
                "JobLooker isn't reachable right now — its database is missing or the app isn't "
                "set up. I can still open it with 'open joblooker'.",
                action="joblooker:unreachable",
            )
        total = s.get("total_jobs", 0)
        applied = s.get("applied_jobs", 0)
        sent = s.get("applications_sent", 0)
        responses = s.get("responses_received", 0)
        lines = [
            "Here's your JobLooker status:",
            f"- {total} tracked job{'' if total == 1 else 's'} total",
            f"- {applied} marked as applied",
            f"- {sent} application email{'' if sent == 1 else 's'} sent",
            f"- {responses} response{'' if responses == 1 else 's'} received",
        ]
        line = "\n".join(lines)
        try:
            ctx._notifier("JobLooker", f"{sent} sent, {applied} applied")
        except Exception:
            pass
        return CommandResult(True, line, action="joblooker:stats")

    # 4) List tracked jobs.
    if any(w in t for w in ("what jobs", "list jobs", "show jobs", "which jobs",
                            "my jobs", "tracked jobs", "jobs do i have", "jobs in joblooker",
                            "the jobs", "get jobs")):
        line = _list_jobs()
        if not line:
            line = "JobLooker isn't reachable right now — I couldn't read its database."
        return CommandResult(True, line, action="joblooker:jobs")

    # 5) List sent applications.
    if any(w in t for w in ("sent applications", "applications sent", "applications i sent",
                            "applications did i send", "application i've sent",
                            "applications i've sent", "sent emails", "emails i sent",
                            "i sent", "sent an application", "show me my sent")):
        line = _list_sent()
        if not line:
            line = "JobLooker isn't reachable right now — I couldn't read its database."
        return CommandResult(True, line, action="joblooker:sent")

    # 6) Generic 'use joblooker' — explain what I can do.
    return CommandResult(
        True,
        "I can work with your JobLooker: I can open it, tell you your job-search status "
        "(tracked jobs, applications sent, responses), and list tracked jobs or sent "
        "applications. Try 'open joblooker', 'how is my job search going', or "
        "'what jobs do I have'. I keep sending applications manual inside the app.",
        action="joblooker:help",
    )