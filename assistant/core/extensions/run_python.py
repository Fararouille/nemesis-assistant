"""Run Python snippets the user gives NEMESIS and report stdout/stderr/errors.

Triggers: "run python ...", "run code ...", "execute python ...". Returns None
for any other intent so the standard command chain is unaffected.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from assistant.core.commands import CommandResult

_PREFIXES = (
    "run python ",
    "run the python ",
    "execute python ",
    "execute the python ",
    "run code ",
    "run the code ",
    "run snippet ",
    "run: ",
    "python: ",
    "run a python snippet ",
)
_TIMEOUT = 30
_MAX_OUTPUT = 4000


def _extract(text: str) -> Optional[str]:
    low = text.strip()
    for p in _PREFIXES:
        if low.startswith(p):
            code = low[len(p):].strip(" :.\n")
            return code or None
    return None


def _interpreter() -> str:
    for cand in (sys.executable, str(Path(sys.base_prefix) / "python.exe")):
        try:
            probe = subprocess.run(
                [cand, "-c", "import sys; print(sys.executable)"],
                capture_output=True, text=True, timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and probe.stdout.strip():
            return cand
    return sys.executable


def _run(code: str) -> tuple[str, bool]:
    try:
        result = subprocess.run(
            [_interpreter(), "-c", code],
            capture_output=True, text=True, timeout=_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return f"Timed out after {_TIMEOUT}s — the snippet ran too long.", True
    except OSError as exc:
        return f"Couldn't run Python: {exc}", True

    out = (result.stdout or "").rstrip()
    err = (result.stderr or "").rstrip()
    body = out if out else (err if err else "(no output)")
    tag = "error" if result.returncode != 0 else "ok"
    combined = out + ("\n" + err if err and out else err)
    if len(combined) > _MAX_OUTPUT:
        combined = combined[:_MAX_OUTPUT] + "\n…(truncated)"
    return combined, tag == "error"


def handle(text: str, ctx: Any) -> Optional[CommandResult]:
    """Return a CommandResult when the text is a run-python request."""
    code = _extract((text or "").strip())
    if code is None:
        return None
    output, failed = _run(code)
    if failed:
        return CommandResult(True, f"Your Python snippet errored:\n{output}", action="run_python")
    return CommandResult(True, output or "Ran it — no output.", action="run_python")
