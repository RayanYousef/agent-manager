r"""Takes Voice Hub's own voice out of what the microphone hears, so the owner's word is heard while it speaks.

    what the PC plays (pc_sound.py) -> the way through the room, learned while it plays -> the echo
    what the microphone hears  -  the echo  =  what the owner says

The two sounds come from different clocks. How late the echo is, is found by comparing them (`how_late`), exact to a sample.
The way from the loudspeaker to the microphone is learned by an adaptive filter in the frequency domain (a Kalman filter in
blocks, after Enzner and Vary, 2006). It only subtracts. The usual echo cancellers (WebRTC) also turn down what is left, and
that damages the word when both speak at once: see docs/always-listening.md for the numbers.

What was learned of the room is kept from one reply to the next. With headphones nothing comes back, and the sound stays as it is.
Everything is in memory only.
"""
from __future__ import annotations

import collections
from typing import Sequence

import numpy as np

from sound_memory import RATE, SoundMemory

BLOCK = 256  # samples: 16 ms
PARTS = 20  # blocks: the filter hears so far back, 0.3 s of room
LEAD = 48  # samples: the direct sound lies this far into the filter
COMPARED = RATE  # so much of both sounds is compared to find how late the echo is
EARLIEST, LATEST = -RATE // 10, RATE * 6 // 10  # it is so late, by the times of both sounds
FIND_EVERY = 16  # blocks between two comparisons
CLEAR = 14.0  # so many times over the rest must the comparison stick out: chance reaches 10, a real echo 17 to 75
PLAYS = 1e-3  # the loudness from which the PC plays something
WORD = 44  # blocks, 0.7 s: about one word
READINGS = 12  # so many comparisons of before and after, 3 s, say how well it works in this room
WORKS = -8.0  # dB: with so little left of the echo, what is left can be trusted
OVER_REST = 7.0  # dB: somebody spoke if so much more is left than usual
NOTHING_SECONDS = 1.5  # the voice was played for so long and nothing of it came back: headphones
OVER_NOISE = 3.0  # dB: the same, when nothing of the voice is left in it
MOST_REST = -3.5  # dB: more than this is never asked for
FOLLOWS = 0.5  # what is left still rises and falls with the played voice: then it is that voice
SYLLABLE = 5  # blocks, 80 ms: the loudness is compared in such steps
SHIFTS = 5  # so many steps earlier and later too, in case the place was lost
PATIENCE = RATE // 4  # samples of the microphone that wait for the PC's sound; more only when nothing is played
HELD_BACK = RATE * 3 // 4  # samples: when a reply begins, its sound waits up to so long until the place of the echo is found
KEEP_SECONDS = 3  # what it needs of the PC's sound


class Room:
    """The learned way from the loudspeaker to the microphone."""

    def __init__(self) -> None:
        self._played = np.zeros((PARTS, BLOCK + 1), np.complex64)
        self._way = np.zeros((PARTS, BLOCK + 1), np.complex64)
        self._unsure = np.repeat(0.05 * np.exp(-np.arange(PARTS, dtype=np.float32) / 4)[:, None], BLOCK + 1, axis=1)
        self._rest = np.zeros(BLOCK + 1, np.float32)  # how loud each tone of what is left is
        self._before = np.zeros(BLOCK, np.float32)

    def was_played(self, played: np.ndarray) -> None:
        for at in range(0, len(played), BLOCK):
            block = played[at:at + BLOCK].astype(np.float32)
            self._played[1:] = self._played[:-1].copy()
            self._played[0] = np.fft.rfft(np.concatenate([self._before, block]))
            self._before = block

    def take_out(self, heard: np.ndarray, played: np.ndarray) -> np.ndarray:
        """One block of both -> the first without the second."""
        self.was_played(played)
        power = np.abs(self._played) ** 2
        if power.sum() < 1e-3:
            return heard
        left = heard - np.fft.irfft((self._played * self._way).sum(0))[BLOCK:].astype(np.float32)
        waves = np.fft.rfft(np.concatenate([np.zeros(BLOCK, np.float32), left]))
        self._rest = 0.7 * self._rest + 0.3 * np.abs(waves) ** 2
        gain = self._unsure / (0.5 * (self._unsure * power).sum(0) + self._rest + 1e-6)
        change = np.fft.irfft(gain * self._played.conj() * waves, axis=1)
        change[:, BLOCK:] = 0
        self._way += np.fft.rfft(change, axis=1).astype(np.complex64)
        self._unsure = (0.9996 * (1 - 0.5 * gain * power) * self._unsure + 0.0004 * np.abs(self._way) ** 2 + 1e-9).astype(np.float32)
        return left


def how_late(heard: np.ndarray, played: np.ndarray) -> tuple[int, float]:
    """`played` begins LATEST samples before `heard`. Returns how late its echo is in `heard`, and how clear that is."""
    size = 1 << int(np.ceil(np.log2(len(played) + len(heard))))
    both = np.fft.rfft(heard, size) * np.fft.rfft(played, size).conj()
    tones = np.fft.rfftfreq(size, 1 / RATE)
    found = np.abs(np.fft.irfft(np.where((tones > 200) & (tones < 5000), both / (np.abs(both) + 1e-9), 0), size))
    late = np.arange(EARLIEST, LATEST)
    found = found[(late - LATEST) % size]
    best = int(np.argmax(found))
    return int(late[best]), float(found[best] / (np.sqrt(np.mean(found ** 2)) + 1e-12))


class OwnVoice:
    """Follows the microphone while Voice Hub speaks. Used by one thread."""

    def __init__(self, played: Sequence[SoundMemory]) -> None:
        """`played`: the sound of each output, see pc_sound.py."""
        self._outputs = played
        self._room = Room()
        self._comes_back: bool | None = None  # whether the voice can be heard at the microphone; None: not known yet
        self._readings: collections.deque = collections.deque(maxlen=READINGS)  # dB that are left of the echo
        self.begin()

    def begin(self) -> None:
        """Voice Hub starts to speak. The room is the same as the last time, but the times may be a little off."""
        self._output = self._outputs[0]
        self._late: int | None = None  # what is sample n of the PC's sound is heard as sample n + late of the microphone
        self._maybe: int | None = None
        self._recent = np.zeros(0, np.float32)
        self._guess = self._moved = 0
        self._searched = self._comes_back is False  # the search at the beginning is over
        self._blocks = self._loud = 0  # how many went by, and in how many of them something was played
        self._powers: collections.deque = collections.deque([(0.0, 0.0)] * WORD, maxlen=WORD)  # of each block, before and after
        self._heights: collections.deque = collections.deque(maxlen=2 * READINGS * FIND_EVERY)  # of each block: played, before, after

    # ---- was it the owner? ----

    @property
    def usual(self) -> float:
        """How much of the echo is left when nobody else speaks, in dB. The owner may have spoken for a part of the time."""
        return float(np.percentile(self._readings, 30)) if len(self._readings) >= 4 else 0.0

    @property
    def somebody_spoke(self) -> bool:
        """Whether the last word came from somebody in the room, and is not a rest of the own voice."""
        if self._loud * BLOCK < NOTHING_SECONDS * RATE and self._comes_back is False:
            return True  # as in the reply before
        if self._late is None:
            return self._loud * BLOCK > NOTHING_SECONDS * RATE
        noise = self._enough and self.follows(2) < FOLLOWS  # what is left is the room, and not the voice
        if self.usual < WORKS:
            return bool(self.left > min(self.usual + (OVER_NOISE if noise else OVER_REST), MOST_REST))
        return noise

    @property
    def _enough(self) -> bool:
        return len(self._heights) >= self._heights.maxlen // 2

    def follows(self, which: int) -> float:
        """How much the loudness of the microphone, before (1) or after (2), goes with that of the played voice, up to 1."""
        size = len(self._heights) // SYLLABLE * SYLLABLE
        if size < 6 * SHIFTS * SYLLABLE:
            return 1.0
        loud = np.sqrt(np.array(self._heights)[-size:].reshape(-1, SYLLABLE, 3).mean(axis=1))
        found = [0.0]
        for shift in range(-SHIFTS, SHIFTS + 1):
            one, other = loud[max(0, -shift):len(loud) - max(0, shift), 0], loud[max(0, shift):len(loud) - max(0, -shift), which]
            if one.std() > 0 and other.std() > 0:
                found.append(float(np.corrcoef(one, other)[0, 1]))
        return max(found)

    @property
    def left(self) -> float:
        """What was left of the last 0.7 s, in dB."""
        before, after = np.sum(self._powers, axis=0) + 1e-9
        return float(10 * np.log10(after / before))

    @property
    def told(self) -> str:
        """How it went in this reply, for the log."""
        if not self._loud:
            return "the PC's sound was not heard"
        if self._late is None:
            return "nothing of it came back to the microphone"
        played, before, after = 10 * np.log10(np.mean(self._heights, axis=0) / BLOCK + 1e-12)
        return (f"{self.usual:.0f} dB left after {self._loud * BLOCK / RATE:.0f} s; played {played:.0f} dB, heard {before:.0f} dB, "
                f"{after:.0f} dB without it; follows it {self.follows(1):.2f} and {self.follows(2):.2f}; {self._late - self._guess} samples late, moved {self._moved} times")

    # ---- the sound ----

    def clean(self, heard: np.ndarray, first: int, microphone: SoundMemory) -> np.ndarray:
        """`heard`: the microphone's sound from sample `first` on. Returns the beginning of it without the own voice: whole blocks,
        as far as the PC's sound has arrived. The rest has to be given again the next time."""
        guess = self._guess = self._by_the_clock(microphone)
        if not self._searched and not self._found_at_once(heard, first, guess):
            return heard[:0]
        made = []
        for at in range(0, len(heard) - BLOCK + 1, BLOCK):
            block, here = heard[at:at + BLOCK], first + at
            place = here - (guess if self._late is None else self._late) + LEAD
            if place + BLOCK > self._output.total and len(heard) - at < PATIENCE:
                break
            self._recent = np.concatenate([self._recent, block])[-COMPARED:]
            self._blocks += 1
            if self._blocks % FIND_EVERY == 0 and len(self._recent) >= COMPARED // 2:
                self._find(self._recent, here + BLOCK, guess, here)
                place = here - (guess if self._late is None else self._late) + LEAD
            sound = self._played(place, BLOCK)
            strength = float(np.dot(sound, sound))
            plays = np.sqrt(strength / BLOCK) > PLAYS
            left = block
            if self._late is not None:
                left = self._room.take_out(block, sound)
                if np.dot(left, left) > 1.5 * np.dot(block, block):  # here it knows nothing yet
                    left = block
            self._powers.append((float(np.dot(block, block)), float(np.dot(left, left))))
            self._heights.append((strength, *self._powers[-1]))
            if plays:
                self._loud += 1
                if self._late is not None and self._blocks % FIND_EVERY == 0:
                    self._readings.append(self.left)
                if self._loud * BLOCK > NOTHING_SECONDS * RATE and self._blocks % FIND_EVERY == 0:
                    self._comes_back = self._late is not None and not (self._enough and self.follows(1) < FOLLOWS)
            made.append(left)
        return np.concatenate(made) if made else heard[:0]

    def _found_at_once(self, heard: np.ndarray, first: int, guess: int) -> bool:
        """The beginning of a reply: whether to go on. Not cleaned, a "Phantom" at its beginning would be taken for the owner's."""
        end = first + len(heard)
        if np.abs(self._played(first - guess - BLOCK, len(heard) + BLOCK)).max(initial=0) < PLAYS:
            return True  # it does not sound yet
        if len(heard) >= RATE // 5:
            self._find(np.concatenate([self._recent, heard])[-COMPARED:], end, guess, first)
        self._searched = self._late is not None or len(heard) >= HELD_BACK
        return self._searched

    def _by_the_clock(self, microphone: SoundMemory) -> int:
        """The number of the microphone's sample minus the number of the PC's sample at the same moment. True to a few hundredths of a second."""
        mine, my_time = microphone.newest
        theirs, their_time = self._output.newest
        return mine - theirs - round(((my_time or 0.0) - (their_time or 0.0)) * RATE) if my_time and their_time else mine - theirs

    def _played(self, first: int, size: int) -> np.ndarray:
        """The PC's sound from sample `first` on; silence where there is none."""
        made = np.zeros(size, np.float32)
        sound, end = self._output.since(max(0, first))
        begin = end - len(sound)
        sound = sound[:max(0, first + size - begin)]
        if len(sound) and begin < first + size:
            made[begin - first:begin - first + len(sound)] = sound
        return made

    def _find(self, heard: np.ndarray, end: int, guess: int, next_block: int) -> None:
        """How late is the echo? `end`: the microphone's sample after the last one of `heard`."""
        size = len(heard)
        sound = self._played(end - size - guess - LATEST, size + LATEST - EARLIEST)
        if np.sqrt(np.mean(sound ** 2)) < PLAYS:
            if self._late is None:  # the voice may come out of another output
                self._output = max(self._outputs, key=lambda one: float(np.abs(one.since(one.total - RATE // 2)[0]).sum()))
            return
        late, clear = how_late(heard, sound)
        if clear < CLEAR:
            return
        late += guess
        if self._late is None:
            pass
        elif abs(late - self._late) <= 2:
            self._maybe = None
            return
        elif self._maybe is None or abs(self._maybe - late) > 2:  # it counts when it is found twice
            self._maybe = late
            return
        elif self.usual > WORKS:
            self._room = Room()  # it learned at a wrong place
        self._moved += self._late is not None
        self._late, self._maybe = late, None
        self._room.was_played(self._played(next_block - late + LEAD - (PARTS + 1) * BLOCK, (PARTS + 1) * BLOCK))
