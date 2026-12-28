"""How strictly the owner's word is judged: one number for the owner, three limits for the program.

A higher level needs a surer sound (name_sound.py), a voice more like the owner's (voice_print.py), and more often the word in
the written text (calling.py). The steps go up where that costs the fewest real calls: tried on 103 cases of one owner (26 to 28
December 2026), a stricter voice, up to 0.32, stopped 4 more false starts and missed 1 more call, while each surer sound missed many.
That is why the sound comes last. `count` shows the owner the same for each level with their own list (wake_log.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from wake_log import CANCELLED, RIGHT, SENT, STOPPED, WRONG


@dataclass(frozen=True)
class Level:
    sure: float  # the sound must be surer than that, two times in a row (`name_sound.steady`)
    alike: float  # and the voice at least so much like the owner's
    written: float  # below that the word must also be in the written text, or the request is not sent


LEVELS = (
    Level(0.0, 0.25, 0.0),  # everything is sent
    Level(0.5, 0.25, 3.0),
    Level(1.0, 0.25, 3.0),
    Level(1.5, 0.25, 3.0),
    Level(1.5, 0.28, 3.0),
    Level(1.5, 0.32, 3.0),
    Level(1.75, 0.32, 3.5),
    Level(2.0, 0.32, 3.5),
    Level(2.0, 0.38, 4.0),
    Level(2.5, 0.38, 5.0),
    Level(3.0, 0.40, 99.0),
    Level(4.0, 0.45, 99.0),
)
OLD_NAMES = {"easily": 1, "normal": 2, "strictly": 4}  # the three choices there were until 28 December 2026
NOTED_FROM = 1.5  # a sound so sure is in the owner's list also when the level asks for more: only so a missed call can be seen


def level(number: int) -> Level:
    """`number`: from 1, as the owner sees it."""
    return LEVELS[max(1, min(len(LEVELS), number)) - 1]


@dataclass(frozen=True)
class Count:
    """What a level would have done with the cases in the owner's list."""
    wrong: int = 0  # false starts there were
    stopped: int = 0  # of these
    real: int = 0  # real calls there were
    missed: int = 0  # of these
    easier: bool = False  # it is easier than the level some were heard with: what it would let in is not in the list


def meant(record: dict) -> bool | None:
    """Whether the owner really called. Their mark counts; without one, what became of it. None: nobody knows."""
    said = record.get("mark") or record.get("guess")
    if said:
        return True if said == RIGHT else False if said == WRONG else None
    became = record.get("became")
    return True if became == SENT else False if became in (CANCELLED, STOPPED) else None


def starts(record: dict, to: Level) -> bool:
    """Whether this one would have been sent at this level."""
    if record["sure"] <= to.sure or record.get("alike") is not None and record["alike"] < to.alike:
        return False
    return record["sure"] >= to.written or record.get("written") is not False or bool(record.get("over"))


def count(cases: Iterable[dict], number: int) -> Count:
    """`cases`: only records of which `meant` knows the answer, see `WakeLog.cases`."""
    to, found = level(number), [0, 0, 0, 0]
    easier = False
    for record in cases:
        place = 2 if meant(record) else 0
        found[place] += 1
        found[place + 1] += not starts(record, to)
        easier = easier or record.get("level", 1) > number
    return Count(*found, easier)
