"""Whether the online services Voice Hub uses work: up, held back by a limit, or down.

Every real request to Groq reports here (`groq.report`), so the status follows what actually
happened. `check` makes one tiny request on purpose, for the owner's "check again".
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

import groq

VOICE = "groq-voice"
SPEECH = "groq-speech"
NAMES = {VOICE: "Groq voice", SPEECH: "Groq speech to text"}
IN_USE = "in-use"  # told to listeners when the voice or speech model in use changes
WHAT = {VOICE: "speaks the replies", SPEECH: "turns what you say into text"}


@dataclass(frozen=True)
class Status:
    # "unknown", "checking", "up", "limited" (a rate or daily limit is used up) or "down".
    state: str
    reason: str = ""
    until: float | None = None  # for "limited": when Groq said to try again (time.time())
    at: float = 0.0  # when this was learned


class ServiceStatus:
    """Thread safe. Listeners get the service's key on every change, on the thread that reported it."""

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._states = {name: Status("unknown") for name in NAMES}
        self._in_use = {"voice": "", "speech": ""}
        self._listeners: list[Callable[[str], None]] = []

    def subscribe(self, listener: Callable[[str], None]) -> None:
        self._listeners.append(listener)

    def get(self, service: str) -> Status:
        with self._lock:
            return self._states[service]

    def report(self, service: str, error: BaseException | None) -> None:
        """A request to `service` worked (`error` is None) or failed with `error`."""
        now = self._now()
        if error is None:
            new = Status("up", "", None, now)
        elif isinstance(error, groq.GroqLimit):
            until = now + error.retry_after if error.retry_after else None
            new = Status("limited", str(error), until, now)
        else:
            new = Status("down", str(error), None, now)
        self._set(service, new)

    def in_use(self, kind: str) -> str:
        """The voice ("voice") or speech model ("speech") that did the last piece of work; empty before any."""
        with self._lock:
            return self._in_use[kind]

    def set_in_use(self, kind: str, name: str) -> None:
        with self._lock:
            if self._in_use[kind] == name:
                return
            self._in_use[kind] = name
        for listener in self._listeners:
            listener(IN_USE)

    def checking(self, service: str) -> None:
        self._set(service, Status("checking", "", None, self._now()))

    def _set(self, service: str, new: Status) -> None:
        with self._lock:
            old = self._states[service]
            # The same news again only moves the time; listeners hear about changes.
            same = (old.state, old.reason) == (new.state, new.reason) and new.state != "limited"
            self._states[service] = new
        if not same:
            for listener in self._listeners:
                listener(service)

    def tooltip(self, service: str) -> str:
        found = self.get(service)
        name = NAMES[service]
        head = f"{name} ({WHAT[service]})"
        when = f" Last news {time.strftime('%H:%M', time.localtime(found.at))}." if found.at else ""
        if found.state == "unknown":
            return f"{head}: not checked yet. Click to check."
        if found.state == "checking":
            return f"{head}: checking..."
        if found.state == "up":
            return f"{head}: working.{when} Click to check again."
        if found.state == "limited":
            text = f"{head}: on hold, Groq's limit is used up."
            if found.until is not None:
                left = found.until - self._now()
                back = time.strftime("%H:%M", time.localtime(found.until))
                text += (f" It should be back at {back} (in {max(1, round(left / 60))} min)." if left > 0
                         else f" It should be back now (since {back}).")
            return f"{text}{when} Click to check again.\n\n{found.reason}"
        return f"{head}: not working.{when} Click to check again.\n\n{found.reason}"


def check(status: ServiceStatus, service: str) -> None:
    """Asks Groq once, as small as a request can be, and lets the result report itself.

    Blocks for up to a few seconds: run it off the window's thread.
    """
    status.checking(service)
    if not groq.has_key():
        status.report(service, groq.GroqError("no Groq key is saved. Add it on the Models page."))
        return
    try:
        if service == VOICE:
            groq.speak("Ok.", "Groq (English)", "Austin (male)")  # a couple of tokens
        else:
            groq.transcribe(np.zeros(8000, dtype=np.float32), 16000, "Groq Whisper large v3 turbo (online, faster)")
    except groq.GroqError:
        pass  # already reported by groq
    except Exception as error:  # a broken answer still means the service does not work
        status.report(service, error)
