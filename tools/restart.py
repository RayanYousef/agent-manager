"""Restarts Voice Hub in a quiet moment, or starts it when it is not running. For AI agents and scripts.

    .venv/Scripts/python.exe tools/restart.py

It waits (up to 9 minutes) for 15 seconds in which nothing is recorded or spoken and no reply is owed, ends the app, and
starts it again THROUGH EXPLORER. That is the point of this script: a program started from an agent's shell belongs to the
agent's session and is ended with it, also when it was started with `start` or start-voice-hub.cmd. On 25 December 2026
Voice Hub vanished twice that way, and the owner missed replies.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import last_run  # noqa: E402
import watcher  # noqa: E402

GUARD_SECONDS = 20

DATA = Path(os.environ["LOCALAPPDATA"]) / "voice-hub"
QUIET_SECONDS, WAIT_SECONDS, START_SECONDS = 15, 540, 40


def ask(path: str) -> dict:
    settings = json.loads((DATA / "settings.json").read_text("utf-8"))
    request = urllib.request.Request(f"http://127.0.0.1:{settings['speak_port']}{path}",
                                     headers={"X-Voice-Key": settings["speak_key"]})
    with urllib.request.urlopen(request, timeout=5) as answer:
        return json.load(answer)


def running() -> list[psutil.Process]:
    """The owner's copy: the small starter of the Python environment and the app itself. Never a test copy."""
    found = []
    for process in psutil.process_iter(["name", "cmdline", "cwd"]):
        about = process.info
        if (about["name"] == "pythonw.exe" and any(Path(part).name == "app.py" for part in about["cmdline"] or [])
                and about["cwd"] and Path(about["cwd"]) == ROOT):
            try:
                if not process.environ().get("VOICE_HUB_INSTANCE"):
                    found.append(process)
            except psutil.Error:
                pass
    return found


def at(line: str) -> float:
    """When a line of the log was written."""
    return datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S").timestamp()


def word_heard(lines: list[str], now: float) -> bool:
    """The owner began a request with the word of Always listening, and it has not ended. Nothing else tells: the sound of
    the PC may stay on, so there is no sound-state.json. One that was cancelled has no end in the log, so 3 minutes count."""
    begun = [index for index, line in enumerate(lines) if "the word was heard" in line or "the word was recognised by its sound" in line]
    return bool(begun) and not any("recording ended" in line for line in lines[begun[-1]:]) and now - at(lines[begun[-1]]) < 180


def reply_owed(lines: list[str], now: float) -> bool:
    """A spoken request went out in the last 4 minutes and nothing was read out since: the reply may be about to come."""
    sent = [at(line) for line in lines if "recording ended" in line and "send only" in line]
    spoken = [at(line) for line in lines if "INFO duck: turning" in line]
    return bool(sent) and not (spoken and spoken[-1] > sent[-1] + 3) and now - sent[-1] < 240


def busy() -> bool:
    log = DATA / "app.log"
    lines = log.read_text("utf-8", "replace").splitlines()[-400:]
    return (ask("/status")["speaking"] or (DATA / "sound-state.json").exists() or (DATA / "volume-state.json").exists()
            or time.time() - log.stat().st_mtime < 12
            or word_heard(lines, time.time()) or reply_owed(lines, time.time()))


def elsewhere() -> str:
    """Another copy of the app holds the address. A new one would end at once, and the other would answer in its place."""
    try:
        ask("/status")
    except (OSError, ValueError, KeyError):
        return ""
    return "Agent Manager is running already, from another folder. Quit that one first: right-click its icon in the tray."


def wait_for_quiet() -> bool:
    quiet, end = 0.0, time.time() + WAIT_SECONDS
    while quiet < QUIET_SECONDS and time.time() < end:
        try:
            quiet = 0.0 if busy() else quiet + 0.5
        except OSError:
            if not running():
                return True  # it ended while this waited: only the start is left
            quiet = 0.0
        time.sleep(0.5)
    return quiet >= QUIET_SECONDS


def alone(name: str = watcher.restart_lock()) -> bool:
    """Waits until no other restart is running. Two that wait for the same quiet moment would start two copies.
    The watcher waits for this lock too, and leaves the start to this script."""
    global _lock
    _lock = watcher.Lock(name)
    return _lock.take(WAIT_SECONDS + START_SECONDS)


def broken() -> str:
    """The error that would keep the program as it is now from starting, or nothing. Takes two seconds."""
    tried = subprocess.run([str(ROOT / ".venv" / "Scripts" / "python.exe"), "-c", "import app"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}, encoding="utf-8", errors="replace")
    return "" if tried.returncode == 0 else watcher.code_error(tried.stderr) or tried.stderr[-300:]


def guarded() -> str:
    """Makes sure that the watcher is there before the app is ended. This script belongs to the session of whoever called
    it: when that session ends between the end and the start, the script is gone, and only the watcher starts the app.
    On 26 December 2026 both the app and its watcher were gone. Returns the error, if any."""
    if problem := watcher.ensure(DATA, always=True):
        return problem
    end = time.time() + GUARD_SECONDS
    while not watcher.watching():
        if time.time() > end:
            return "it did not start"
        time.sleep(0.2)
    return ""


def main() -> None:
    called = time.time()
    if not alone():
        raise SystemExit("Another restart did not end, nothing was changed.")
    if any(process.create_time() > called for process in running()):
        print("another call of this script has just restarted it: what was changed before is loaded")
        return
    # First make sure that it can be started again.
    if problem := broken():
        raise SystemExit(f"The program code has an error, nothing was changed: {problem}")
    if problem := watcher.through_explorer():
        raise SystemExit(f"Explorer cannot be reached, nothing was changed: {problem}")
    old = running()
    if not old and (other := elsewhere()):
        raise SystemExit(f"Nothing was started: {other}")
    if len(old) > 2:
        raise SystemExit(f"More than one copy is running, nothing was changed: {[p.pid for p in old]}")
    if old and not wait_for_quiet():
        raise SystemExit("It was not quiet for long enough, nothing was changed.")
    if old and (problem := guarded()):
        raise SystemExit(f"The program that would start Voice Hub again is missing, nothing was changed: {problem}")
    began = time.time()
    if old:
        last_run.ended_by(DATA, watcher.RESTART)
    for process in old:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass  # the second one ends with the first
    if psutil.wait_procs(old, timeout=8)[1]:
        raise SystemExit("The old copy did not end.")
    program = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if problem := watcher.through_explorer(str(program), "app.py --tray"):
        raise SystemExit(f"VOICE HUB IS CLOSED, it could not be started: {problem}")
    while True:
        try:
            ask("/status")
            break
        except OSError:
            if time.time() - began > START_SECONDS:
                raise SystemExit("VOICE HUB DOES NOT ANSWER after the start. Look in app.log.") from None
            time.sleep(0.2)
    print(f"closed for {time.time() - began:.1f} s, running again at {datetime.now():%H:%M:%S}")
    for process in running():
        parent = process.parent()
        agent = any(process.environ().get(mark) for mark in last_run.AGENT_MARKS)
        print(f"process {process.pid}, started by {parent.name() if parent else 'unknown'}, in an agent's session: {agent}")


if __name__ == "__main__":
    main()
