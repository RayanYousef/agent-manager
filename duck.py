"""Turns other programs down while Voice Hub talks, and puts them back afterwards.

Every program that plays sound has its own volume in Windows (the "volume mixer").
Each of them is set to a share of its own level, for example 70%. Voice Hub's own
sound is left alone, and so is that of any other copy of it.

Windows remembers the volume of a program, by its file, also after it closed. So a program that
closes while it is turned down would come back at that low level, and lower still after the next
reply. Its real level is therefore kept in a second small file until it is seen again.

Putting the volumes back must never fail, so the old levels are written to a small
file before anything is changed. If the app is killed in the middle, the next start
reads that file and restores them.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Callable

import psutil
from pycaw.pycaw import AudioUtilities

import audio_thread

log = logging.getLogger("duck")

# Sound improvers that every program's sound passes through, the voice included.
# Turning one of these down would turn the voice down with it.
LEAVE_ALONE = ("fxsound.exe",)


class Duck:
    def __init__(self, state_path: Path) -> None:
        self._state_path = state_path
        self._owed_path = state_path.with_name("volume-owed.json")  # {program: its real level}

    def recover(self) -> None:
        """Call once at start: restores volumes that an earlier crashed run left turned down."""
        self._do(self._restore)

    # These three only hand the work to the sound thread: listing the programs takes 50 to 200 ms, and the
    # window's thread calls them at the moment a reply appears. That thread keeps their order.

    def begin(self, percent: int) -> None:
        """Turn every other program down to `percent` of its own level. Does nothing if already done."""
        self._do(lambda: self._lower(percent), wait=False)

    def adjust(self, percent: int) -> None:
        """The wanted loudness changed: apply it at once if the programs are turned down right now."""
        self._do(lambda: self._adjust(_share(percent)), wait=False)

    def end(self, wait: bool = False) -> None:
        """Put the volumes back. `wait` when the app closes: only then it must have happened before going on."""
        self._do(self._restore, wait)

    def _do(self, job: Callable[[], None], wait: bool = True) -> None:
        if not wait:
            audio_thread.later(lambda: self._try(job))
            return
        try:
            audio_thread.call(job)
        except Exception:
            log.exception("could not change the volume of the other programs")

    @staticmethod
    def _try(job: Callable[[], None]) -> None:
        try:
            job()
        except Exception:
            log.exception("could not change the volume of the other programs")

    # ---- everything below runs on the sound thread ----

    def _lower(self, percent: int) -> None:
        if self._state_path.is_file():
            return  # already turned down; a second round would lose the real levels
        _correct_own_level()
        others = list(_others())
        self._pay_back(others)
        levels = {key: volume.GetMasterVolume() for key, volume in others}
        # Write the list first, then change: a crash in between is still repaired.
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(levels), encoding="utf-8")
        # At 100% nothing gets quieter. It is still begun, so moving the slider while the voice talks is heard at once.
        log.info("turning %d other programs down to %d%% while the voice talks", len(others), percent)
        for key, volume in others:
            try:
                volume.SetMasterVolume(levels[key] * _share(percent), None)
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
            others = list(_others())
            for key, volume in others:
                if key in levels:
                    try:
                        volume.SetMasterVolume(float(levels[key]), None)
                    except Exception:
                        log.exception("could not put back the volume of %s", key)
            self._remember(levels, {key for key, _volume in others})
            self._pay_back(others)
        finally:
            self._state_path.unlink(missing_ok=True)

    def _remember(self, levels: dict[str, float], there: set[str]) -> None:
        """The programs that closed while they were turned down: Windows keeps the low level for them."""
        gone = {_program(key): level for key, level in levels.items() if key not in there}
        if gone:
            self._write_owed({**self._owed(), **gone})

    def _pay_back(self, others: list) -> None:
        """Programs that closed while they were turned down and are back get their real level."""
        owed = self._owed()
        if not owed:
            return
        left = dict(owed)
        for key, volume in others:
            level = owed.get(_program(key))
            if level is None:
                continue
            left.pop(_program(key), None)
            now = volume.GetMasterVolume()
            if now < level and (now == 0 or _by_mistake(now / level)):  # any other level was chosen by the owner meanwhile
                log.info("%s was left turned down: back to %d%%", _program(key)[-60:], round(level * 100))
                volume.SetMasterVolume(level, None)
        if left != owed:
            self._write_owed(left)

    def _owed(self) -> dict[str, float]:
        try:
            return {str(key): float(level) for key, level in json.loads(self._owed_path.read_text(encoding="utf-8")).items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, AttributeError):
            log.exception("the file with the levels to put back could not be read")
            return {}

    def _write_owed(self, owed: dict[str, float]) -> None:
        if owed:
            self._owed_path.write_text(json.dumps(owed), encoding="utf-8")
        else:
            self._owed_path.unlink(missing_ok=True)


def _share(percent: int) -> float:
    """The share of its signal a program keeps so that it SOUNDS `percent` as loud.

    The ear does not hear in straight lines: 70% of the signal sounds almost as loud as all of it.
    Half as loud is about a third of the signal, and that is the curve used here.
    """
    return (max(0, min(100, percent)) / 100) ** 1.66


def _program(key: str) -> str:
    """The part of a session's name that stays the same when the program starts again: Windows ends it with the process number."""
    return key.rpartition("|")[0] or key


def _by_mistake(level: float) -> bool:
    """Whether a level is one that only this file sets: a share of a full step of the slider, once or a few times over.

    20% gives 0.069137, where the owner's own hand in the Windows mixer gives whole percents.
    """
    return level > 0.001 and any(abs(level / _share(step) ** times - 1) < 2e-4 for step in range(5, 100, 5) for times in (1, 2, 3))


def _is_voice_hub(process: psutil.Process | None) -> bool:
    """This program or another copy of it, such as a test copy. They share one volume in Windows, so turning a copy
    down turns this voice down too, and it stays down: on 25 December 2026 the voice was heard at 7%."""
    if process is None:
        return False
    if process.pid == os.getpid():
        return True
    file, python = Path(process.exe()), Path(getattr(sys, "_base_executable", sys.executable))
    # The folder has two names here, one of them a link, and Windows does not always give the same one.
    return file.stem.lower().startswith("python") and file.parent.resolve() == python.parent.resolve()


def _sessions():
    """Every program playing through the default speaker, as (whether it is Voice Hub, name, volume control)."""
    for session in AudioUtilities.GetAllSessions():
        ours = session.ProcessId == os.getpid()
        try:
            if session.Process is not None and session.Process.name().lower() in LEAVE_ALONE:
                continue
            ours = ours or _is_voice_hub(session.Process)
        except Exception:
            pass  # the program closed this very moment
        try:
            key = session._ctl.GetSessionInstanceIdentifier()
        except Exception:
            continue
        yield ours, key, session.SimpleAudioVolume


def _others():
    """Every other program, as (name that stays the same while it runs, volume control)."""
    return ((key, volume) for ours, key, volume in _sessions() if not ours)


def _own():
    return (volume for ours, _key, volume in _sessions() if ours)


def _correct_own_level() -> None:
    """Voice Hub's own volume, when a copy of it once turned it down. A level the owner chose stays."""
    for volume in _own():
        level = volume.GetMasterVolume()
        if _by_mistake(level):
            log.warning("Voice Hub itself was turned down to %.1f%% in Windows: back to 100%%", level * 100)
            volume.SetMasterVolume(1.0, None)
