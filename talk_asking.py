"""The owner asks for the last moments of talk: who asked and how, and the event that takes the text to the programs.

By voice, the copy is taken when the request BEGINS, so the request itself is not in it, and it is thrown away when the
request turns out to be about something else. The words of the request go out at once; the talk follows as an event of
its own, `talk.recent`, because writing it down takes seconds. By key there is only that event.

The text goes to the live stream and nowhere else: not to `send_to`, not to the messages Voice Hub keeps.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable
from uuid import uuid4

from talk_memory import KEEPING, OFF, SHORTEST_SECONDS, Cancelled, Snapshot, TalkMemory
from talk_request import asked_seconds

log = logging.getLogger("talk-memory")

VOICE, KEY = "voice", "key"
# What a program and the owner are told when there is no text: {code: words for the sign}.
PROBLEMS = {
    "off": "Talk memory is off",
    "paused": "Talk memory is paused",
    "empty": "Nothing kept yet",
    "silence": "Nobody was heard",
    "no model": "Cohere large is not installed",
    "failed": "It could not be written down",
    "cancelled": "Stopped, nothing was sent",
}
WRITING, SENT, PROBLEM = "writing", "sent", "problem"


@dataclass
class Asked:
    id: str
    how: str
    wanted: int  # seconds the owner asked for; 0: all that is kept
    taken: Snapshot | None
    problem: str = ""


class TalkAsking:
    def __init__(self, memory: TalkMemory, write: Callable[[Snapshot], str], can_write: Callable[[], bool], publish: Callable[..., dict],
                 on_step: Callable[[str, str], None] = lambda step, words: None) -> None:
        """`write` makes the text of a snapshot. `on_step(step, words)` is for the sign, and comes from any thread."""
        self._memory, self._write, self._can_write, self._publish, self._on_step = memory, write, can_write, publish, on_step
        self._begun: Snapshot | None = None  # taken when the request that is recorded now began

    def request_begins(self, until: float | None = None) -> None:
        self.request_dropped()
        self._begun = self._memory.snapshot(until=until)

    def request_dropped(self) -> None:
        begun, self._begun = self._begun, None
        if begun is not None:
            begun.drop()

    def in_request(self, text: str, typed: bool = False) -> Asked | None:
        """Whether this finished request asks for the talk. Give the answer to `send` after the request went out."""
        if typed:
            begun = None
        else:
            begun, self._begun = self._begun, None
        seconds = asked_seconds(text)
        if seconds is None:
            if begun is not None:
                begun.drop()
            return None
        return self._ask(VOICE, seconds, self._memory.snapshot() if typed else begun)

    def by_key(self) -> None:
        if self._memory.writing:
            return  # pressed twice
        self.send(self._ask(KEY, 0, self._memory.snapshot()))

    def _ask(self, how: str, seconds: int, taken: Snapshot | None) -> Asked:
        problem = ""
        if taken is None or taken.dropped.is_set():
            problem = "off" if self._memory.state == OFF else "empty" if self._memory.state == KEEPING else "paused"
        elif taken.seconds < SHORTEST_SECONDS:
            problem = "empty"
        elif not self._can_write():
            problem = "no model"
        else:
            taken = taken.last(seconds)
        if problem and taken is not None:
            taken.drop()
        return Asked(uuid4().hex, how, seconds, None if problem else taken, problem)

    def send(self, asked: Asked) -> None:
        """Writes the talk down in the background and sends it."""
        if asked.problem:
            self._finish(asked, "")
            return
        self._on_step(WRITING, "Writing it down...  Esc stops")
        threading.Thread(target=self._work, args=(asked,), name="talk-memory", daemon=True).start()

    def _work(self, asked: Asked) -> None:
        text = ""
        try:
            text = self._write(asked.taken)
            asked.problem = "" if text else "silence"
        except Cancelled:
            asked.problem = "cancelled"
        except Exception as error:
            # Only the kind of error: some messages could hold a piece of what was heard.
            log.error("the talk could not be written down: %s", type(error).__name__)
            asked.problem = "failed"
        self._finish(asked, text)

    def _finish(self, asked: Asked, text: str) -> None:
        # By key nobody waits for an answer: a problem is only shown on the sign. In a request the program must hear it.
        if text or asked.how == VOICE:
            seconds = round(asked.taken.seconds) if asked.taken is not None else 0
            self._publish("talk.recent", id=asked.id, asked=asked.how, text=text, seconds=seconds, wanted=asked.wanted, problem=asked.problem)
        self._on_step(PROBLEM if asked.problem else SENT, PROBLEMS.get(asked.problem, ""))
