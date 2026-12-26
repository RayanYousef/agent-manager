"""The newest seconds of one sound source, in memory only and always overwritten.

There is one for the microphone, and everything that needs its last moments reads the same one: a recording that begins
(dictation.py), the owner's word (always_listening.py) and the talk memory (talk_memory.py). The PC's own sound has
others of the same kind. Sound is kept as 16 kHz mono with 16 bits: 32 KB a second.

What is cleared is overwritten with zeros. Windows is asked never to write this piece of memory to the disk.
"""
from __future__ import annotations

import ctypes
import logging
import threading

import numpy as np

log = logging.getLogger("sound-memory")

RATE = 16000
HOLE_SECONDS = 0.05  # with exact times, a longer hole between two pieces was silence
_locked = 0  # bytes that Windows keeps out of its page file for us


def _keep_off_the_disk(sound: np.ndarray, on: bool) -> None:
    """Windows may write memory that is not used to its page file. Not this one. Without that right it works all the same."""
    global _locked
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        here, size = ctypes.c_void_p(sound.ctypes.data), ctypes.c_size_t(sound.nbytes)
        if not on:
            if kernel.VirtualUnlock(here, size):
                _locked -= sound.nbytes
            return
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        me, least, most = ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.c_size_t(), ctypes.c_size_t()
        kernel.GetProcessWorkingSetSize(me, ctypes.byref(least), ctypes.byref(most))
        wanted = max(least.value, _locked + sound.nbytes + 4_000_000)
        kernel.SetProcessWorkingSetSize(me, ctypes.c_size_t(wanted), ctypes.c_size_t(max(most.value, wanted + 400_000_000)))
        if kernel.VirtualLock(here, size):
            _locked += sound.nbytes
        else:
            log.info("Windows did not promise to keep the sound memory out of its page file (error %d)", ctypes.get_last_error())
    except Exception:
        log.exception("could not ask Windows to keep the sound memory out of its page file")


class SoundMemory:
    """Samples are counted from the start of the program, so a place in the sound stays the same while newer sound comes."""

    def __init__(self, seconds: float, private: bool = False) -> None:
        """`private`: Windows is asked not to write it to the disk."""
        self._lock = threading.Lock()
        self._private = private
        self._sound = self._make(seconds)
        self.total = 0  # samples heard so far
        self._first = 0  # the oldest sample that may be read
        self._at: float | None = None  # when the newest sample was heard, as time.monotonic()

    def _make(self, seconds: float) -> np.ndarray:
        made = np.zeros(max(1, int(seconds * RATE)), dtype=np.int16)
        if self._private:
            _keep_off_the_disk(made, True)
        return made

    def _throw_away(self, sound: np.ndarray) -> None:
        sound[:] = 0
        if self._private:
            _keep_off_the_disk(sound, False)

    @property
    def seconds(self) -> float:
        return len(self._sound) / RATE

    def resize(self, seconds: float) -> None:
        """Keeps this much from now on. What is older than that is gone at once."""
        if int(seconds * RATE) == len(self._sound):
            return
        with self._lock:
            kept, old = self._read(max(self._first, self.total - int(seconds * RATE))), self._sound
            self._sound = self._make(seconds)
            self._first = self.total - len(kept)
            self._put(kept, self._first)
            self._throw_away(old)

    def clear(self) -> None:
        with self._lock:
            self._sound[:] = 0
            self._first, self._at = self.total, None

    def write(self, sound: np.ndarray, at: float | None = None, exact: bool = False) -> None:
        """More sound (float32, 16 kHz). `at`: when its last sample was heard.

        With `exact` times a hole between two pieces is filled with silence: Windows sends nothing while nothing plays.
        Without them pieces follow each other, and a late one only means that the PC was busy.
        """
        whole = (np.clip(sound, -1, 1) * 32767).astype(np.int16)
        with self._lock:
            if at is not None and self._at is not None:
                hole = at - self._at - len(whole) / RATE
                if exact and hole > HOLE_SECONDS:
                    self._silence(int(hole * RATE))
                    self._at = at
                elif exact or hole < 0:
                    self._at = at
                else:  # the smallest delay is the truest; after real gaps it follows slowly
                    self._at += len(whole) / RATE + 0.01 * hole
            else:
                self._at = at
            if len(whole) > len(self._sound):
                self.total += len(whole) - len(self._sound)
                whole = whole[-len(self._sound):]
            self._put(whole, self.total)
            self.total += len(whole)

    def _silence(self, samples: int) -> None:
        if samples >= len(self._sound):
            self._sound[:] = 0
        else:
            self._put(np.zeros(samples, dtype=np.int16), self.total)
        self.total += samples

    def _put(self, sound: np.ndarray, sample: int) -> None:
        place = sample % len(self._sound)
        until_end = len(self._sound) - place
        self._sound[place:place + len(sound)] = sound[:until_end]
        self._sound[:max(0, len(sound) - until_end)] = sound[until_end:]

    def _read(self, sample: int) -> np.ndarray:
        """From this sample to the newest, as far as it is still there."""
        sample = max(sample, self._first, self.total - len(self._sound))
        if sample >= self.total:
            return np.zeros(0, dtype=np.int16)
        place, size = sample % len(self._sound), self.total - sample
        return np.concatenate((self._sound[place:place + size], self._sound[:max(0, place + size - len(self._sound))]))

    def since(self, sample: int) -> tuple[np.ndarray, int]:
        """The sound from this sample on (float32), and the number of the sample after it."""
        with self._lock:
            return self._read(sample).astype(np.float32) / 32767, self.total

    @property
    def newest(self) -> tuple[int, float | None]:
        """How many samples were heard, and when the last one was, as time.monotonic()."""
        with self._lock:
            return self.total, self._at

    def between(self, begin: float, end: float) -> np.ndarray:
        """The sound between two moments of time.monotonic(), always of that length: where there is none, silence."""
        size = max(0, round((end - begin) * RATE))
        made = np.zeros(size, dtype=np.float32)
        with self._lock:
            if self._at is None or not size:
                return made
            newest = self.total - round((self._at - end) * RATE)  # the sample after the last one that is wanted
            oldest = newest - size
            found = self._read(max(oldest, 0))
            start = self.total - len(found)  # the number of its first sample
        found = found[:max(0, newest - start)]
        place = start - oldest
        made[place:place + len(found)] = found.astype(np.float32) / 32767
        return made
