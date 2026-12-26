"""Remembers whether the app was ended on purpose, so a run that just vanished is named in the log at the next start.

`running.json` in Voice Hub's data folder exists from the start until Quit. A program that ends the app on purpose
(tools/restart.py, or Windows at sign-out) writes the reason into it. A copy that is killed can write nothing, so the
file is still there without a reason at the next start.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

import psutil

log = logging.getLogger("last-run")
NAME = "running.json"
# Set in every program an AI agent's session starts. Such a session ends all its programs when it closes.
AGENT_MARKS = ("AI_AGENT", "CLAUDECODE", "T3CODE_THREAD_ID")


def started_by() -> str:
    """The program that started the app, such as "explorer.exe". The helper of the Python environment is skipped."""
    try:
        parent = psutil.Process().parent()
        if parent is not None and parent.name().lower() == "pythonw.exe":
            parent = parent.parent()
        return parent.name() if parent is not None else "a program that has ended"
    except psutil.Error:
        return "unknown"


def _read(file: Path) -> dict | None:
    """None when there is no file: the run before ended with Quit, or there was none."""
    try:
        found = json.loads(file.read_text("utf-8"))
        return found if isinstance(found, dict) else {}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def _write(file: Path, content: dict) -> None:
    try:
        new = file.with_suffix(".tmp")
        new.write_text(json.dumps(content), "utf-8")
        new.replace(file)
    except OSError:
        log.exception("could not write %s", file.name)


def begin(folder: Path, by: str = "") -> None:
    """At the start: says in the log how the run before ended and who started this one."""
    file = folder / NAME
    before = _read(file)
    if before is not None:
        which = f"The run before (started {before.get('started', 'at an unknown time')} by {before.get('by', 'unknown')})"
        boot = psutil.boot_time()
        if before.get("reason"):
            log.info("%s was ended by %s", which, before["reason"])
        elif isinstance(before.get("at"), (int, float)) and before["at"] < boot:
            log.info("%s ended without Quit; the PC was started again since", which)
        else:
            log.warning("%s ended WITHOUT Quit: something ended it, or it crashed. Its last act is the line above this one; "
                        "a crash is in crash.log", which)
    by = by or started_by()
    log.info("Voice Hub started: process %d, started by %s", os.getpid(), by)
    if any(os.environ.get(mark) for mark in AGENT_MARKS):
        by += ", from an AI agent's session"
        log.warning("Started from an AI agent's session: Voice Hub will be ended when that session closes. "
                    "Use tools/restart.py instead")
    _write(file, {"process": os.getpid(), "at": time.time(), "started": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "by": by})


def ended_by(folder: Path, reason: str) -> None:
    """Somebody ends the app on purpose without Quit."""
    _write(folder / NAME, {**(_read(folder / NAME) or {}), "reason": reason})


def quit_normally(folder: Path) -> None:
    try:
        (folder / NAME).unlink(missing_ok=True)
    except OSError:
        log.exception("could not remove %s", NAME)
