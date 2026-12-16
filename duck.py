"""Turns other programs down while Voice Hub talks, and puts them back afterwards.

Every program that plays sound has its own volume in Windows (the "volume mixer").
Each of them is set to a share of its own level, for example 70%. Voice Hub's own
sound is left alone.

Putting the volumes back must never fail, so the old levels are written to a small
file before anything is changed. If the app is killed in the middle, the next start
reads that file and restores them.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Callable

from pycaw.pycaw import AudioUtilities

import audio_thread

log = logging.getLogger("duck")

# Sound improvers that every program's sound passes through, the voice included.
# Turning one of these down would turn the voice down with it.
LEAVE_ALONE = ("fxsound.exe",)


class Duck:
    def __init__(self, state_path: Path) -> None:
        self._state_path = state_path

    def recover(self) -> None:
        """Call once at start: restores volumes that an earlier crashed run left turned down."""
        self._do(self._restore)

    def begin(self, percent: int) -> None:
        """Turn every other program down to `percent` of its own level. Does nothing if already done."""
        self._do(lambda: self._lower(_share(percent)))

    def adjust(self, percent: int) -> None:
        """The wanted loudness changed: apply it at once if the programs are turned down right now."""
        self._do(lambda: self._adjust(_share(percent)))

    def end(self) -> None:
        self._do(self._restore)

    def _do(self, job: Callable[[], None]) -> None:
        try:
            audio_thread.call(job)
        except Exception:
            log.exception("could not change the volume of the other programs")

    # ---- everything below runs on the sound thread ----

    def _lower(self, share: float) -> None:
        if self._state_path.is_file():
            return  # already turned down; a second round would lose the real levels
        others = list(_others())
        levels = {key: volume.GetMasterVolume() for key, volume in others}
        # Write the list first, then change: a crash in between is still repaired.
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(levels), encoding="utf-8")
        log.info("turning %d other programs down while the voice talks", len(others))
        for key, volume in others:
            try:
                volume.SetMasterVolume(levels[key] * share, None)
            except Exception:
                log.exception("could not turn down %s", key)

    def _adjust(self, share: float) -> None:
        if not self._state_path.is_file():
            return
        levels = json.loads(self._state_path.read_text(encoding="utf-8"))
        for key, volume in _others():
            if key in levels:
                volume.SetMasterVolume(float(levels[key]) * share, None)

    def _restore(self) -> None:
        if not self._state_path.is_file():
            return
        try:
            levels = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("the volume file could not be read")
            levels = {}
        try:
            for key, volume in _others():
                if key in levels:  # a program that closed meanwhile needs nothing
                    try:
                        volume.SetMasterVolume(float(levels[key]), None)
                    except Exception:
                        log.exception("could not put back the volume of %s", key)
        finally:
            self._state_path.unlink(missing_ok=True)


def _share(percent: int) -> float:
    """The share of its signal a program keeps so that it SOUNDS `percent` as loud.

    The ear does not hear in straight lines: 70% of the signal sounds almost as loud as all of it.
    Half as loud is about a third of the signal, and that is the curve used here.
    """
    return (max(0, min(100, percent)) / 100) ** 1.66


def _others():
    """Every other program playing through the default speaker, as (name that stays the same, volume control)."""
    for session in AudioUtilities.GetAllSessions():
        if session.ProcessId == os.getpid():
            continue
        try:
            if session.Process is not None and session.Process.name().lower() in LEAVE_ALONE:
                continue
        except Exception:
            pass  # the program closed this very moment
        try:
            key = session._ctl.GetSessionInstanceIdentifier()
        except Exception:
            continue
        yield key, session.SimpleAudioVolume
