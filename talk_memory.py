"""Talk memory: the last moments of talk, kept in memory only, and written down only when the owner asks.

    "Me": the microphone's memory (mic_bridge.py), "Others": the PC's own sound (pc_sound.py)
      -> both always overwritten, never stored
      -> the owner asks, with a key or in a request: a copy of the last seconds, in memory (`snapshot`)
      -> where does somebody speak? (Silero, on the processor)
      -> the words (Cohere large, on this PC; no other model stands in, and nothing is online)
      -> "[0:04] Others: ...", in the order it was said

No sound and no text of it goes to a file or the log, at any log level. Voice Hub's own voice and what the owner says to
Voice Hub are left out. Everything is forgotten at pause, lock, sleep and Quit.
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

import cohere
from always_listening import even
from mic_bridge import MicMemory
from pc_sound import PcSound
from sound_memory import RATE
from speech_library import sherpa_onnx

log = logging.getLogger("talk-memory")

LENGTHS = (30, 60, 120, 300)  # seconds the owner can choose
SPARE_SECONDS = 6  # kept on top: a request with the name is noticed only a moment after it began
SHORTEST_SECONDS = 1.0  # less than this is no talk yet
BEFORE_VOICE, AFTER_VOICE = 0.2, 0.5  # around the own voice: the message about it comes late, and the room echoes
QUIET = 0.0004  # below this a stretch is silence, and nobody has to look for a voice in it
GAP_SECONDS = 1.0  # talk of one side with shorter pauses is read in one piece
LONGEST_PIECE = 25  # seconds
FOLLOWS = 0.5  # correlation of the loudness of both sides from which the microphone hears the loudspeaker; without one it is near 0
ECHO_SECONDS = 0.2  # so long the room still sounds after the loudspeaker
SAME_WORDS = 0.6  # so much of "Me" is also in "Others" at the same time: the microphone heard the loudspeaker

OFF, KEEPING, PAUSED, HELD = "off", "keeping", "paused", "held"
ME, OTHERS = "Me", "Others"


class Cancelled(Exception):
    """The owner stopped it, or the memory was cleared."""


@dataclass(eq=False)
class Snapshot:
    """A copy of the last moments, in memory only. It is thrown away unless the owner asked for it."""

    tracks: dict[str, np.ndarray]
    seconds: float  # how much there is
    dropped: threading.Event = field(default_factory=threading.Event)

    def drop(self) -> None:
        self.dropped.set()
        for sound in self.tracks.values():
            sound[:] = 0

    def last(self, seconds: float) -> "Snapshot":
        """Keeps only the end of it. 0: all."""
        size = int(seconds * RATE)
        if 0 < size and seconds < self.seconds:
            for who, sound in self.tracks.items():
                sound[:-size] = 0
                self.tracks[who] = sound[-size:]
            self.seconds = seconds
        return self


class SpeechFinder:
    """Where somebody speaks in a piece of sound. One per track: it remembers what it heard."""

    def __init__(self, model: Path) -> None:
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.silero_vad.threshold = 0.45
        config.silero_vad.min_silence_duration = 0.4
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = LONGEST_PIECE
        config.sample_rate = RATE
        self._size = config.silero_vad.window_size
        self._found = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=LONGEST_PIECE * 2 + 10)

    def find(self, sound: np.ndarray, dropped: threading.Event) -> list[tuple[int, int]]:
        """(first sample, sample after the last) of each piece of speech."""
        pieces: list[tuple[int, int]] = []
        for begin, end in _not_silent(sound):
            part = _steady(sound[begin:end])
            self._found.reset()
            for at in range(0, len(part), self._size):
                if at % (self._size * 256) == 0 and dropped.is_set():
                    raise Cancelled
                window = part[at:at + self._size]
                if len(window) == self._size:
                    self._found.accept_waveform(window)
                pieces += self._ready(begin)
            self._found.flush()
            pieces += self._ready(begin)
        return pieces

    def _ready(self, begin: int) -> list[tuple[int, int]]:
        found = []
        while not self._found.empty():
            start = begin + self._found.front.start
            found.append((start, start + len(self._found.front.samples)))
            self._found.pop()
        return found


def _not_silent(sound: np.ndarray) -> list[tuple[int, int]]:
    """The stretches that are more than silence, each with a little around it."""
    block, around = RATE // 10, 4
    loud = np.abs(np.append(sound, np.zeros(-len(sound) % block, dtype=np.float32))).reshape(-1, block).max(axis=1) > QUIET
    found: list[list[int]] = []
    for index in np.flatnonzero(loud):
        if found and index - around <= found[-1][1]:
            found[-1][1] = int(index) + 1 + around
        else:
            found.append([max(0, int(index) - around), int(index) + 1 + around])
    return [(begin * block, min(len(sound), end * block)) for begin, end in found]


def _steady(sound: np.ndarray) -> np.ndarray:
    """At an ordinary loudness, so somebody far from the microphone is found too. One click does not count."""
    top = float(np.percentile(np.abs(sound), 99.8)) if len(sound) else 0.0
    return np.clip(sound * min(20.0, 0.4 / top), -1, 1).astype(np.float32) if top > 0 else sound


def joined(pieces: list[tuple[int, int]], length: int) -> list[tuple[int, int]]:
    """Short pauses do not cut what one side says: the model reads longer pieces better. With a little sound around each."""
    made: list[list[int]] = []
    for begin, end in pieces:
        if made and begin - made[-1][1] < GAP_SECONDS * RATE and end - made[-1][0] <= LONGEST_PIECE * RATE:
            made[-1][1] = end
        else:
            made.append([begin, end])
    lead, tail = int(0.35 * RATE), int(0.2 * RATE)  # the detector notices speech a little late
    return [(max(0, begin - lead, made[index - 1][1] if index else 0), min(length, end + tail)) for index, (begin, end) in enumerate(made)]


def hears_loudspeaker(me: np.ndarray, others: np.ndarray, theirs: list[tuple[int, int]]) -> bool:
    """Whether the microphone hears the others from a loudspeaker: while they speak, its loudness goes up and down with theirs."""
    frame = RATE // 50
    size = min(len(me), len(others)) // frame
    mine, played = (np.sqrt((sound[:size * frame].reshape(-1, frame) ** 2).mean(axis=1)) for sound in (me, others))
    spoken = np.unique(np.concatenate([np.arange(begin // frame, min(size, end // frame)) for begin, end in theirs] or [np.zeros(0, dtype=int)])).astype(int)
    for late in range(0, 26):  # up to half a second, such as with a wireless loudspeaker
        at = spoken[spoken + late < size]
        if len(at) < 50:
            return False
        one, other = mine[at + late], played[at]
        if one.std() > QUIET / 10 and other.std() > 0 and np.corrcoef(one, other)[0, 1] >= FOLLOWS:
            return True
    return False


def cut_at(pieces: list[tuple[int, int]], theirs: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """The pieces of the microphone cut where the others begin and stop: (while they are silent, while they speak).

    So the echo of the others and what the owner says after it are never read as one piece, and only the echo goes.
    """
    alone, together = [], []
    edges = [(begin, end + int(ECHO_SECONDS * RATE)) for begin, end in joined(theirs, 1 << 60)]
    for begin, end in pieces:
        at = begin
        for start, stop in edges:
            if stop <= at or start >= end:
                continue
            alone.append((at, max(at, start)))
            together.append((max(at, start), min(end, stop)))
            at = min(end, stop)
        alone.append((at, end))
    return [[(begin, end) for begin, end in each if end - begin >= 0.3 * RATE] for each in (alone, together)]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def without_echo(said: list[tuple[int, int, str, str]]) -> list[tuple[int, int, str, str]]:
    """With loudspeakers the microphone hears the others too. What both have at the same time was said by the others."""
    kept = []
    for begin, end, who, text in said:
        if who == ME:
            theirs = _words(" ".join(other for start, stop, name, other in said
                                     if name == OTHERS and start < end + RATE and stop > begin - RATE))
            mine = _words(text)
            same = sum(match.size for match in difflib.SequenceMatcher(None, mine, theirs, autojunk=False).get_matching_blocks())
            if mine and same >= SAME_WORDS * len(mine) and (len(mine) > 2 or same == len(mine)):
                continue
        kept.append((begin, end, who, text))
    return kept


def as_lines(said: list[tuple[int, int, str, str]]) -> str:
    lines = []
    for begin, _end, who, text in sorted(said):
        minutes, seconds = divmod(begin // RATE, 60)
        lines.append(f"[{minutes}:{seconds:02d}] {who}: {text}")
    return "\n".join(lines)


class TalkMemory:
    """`apply` says how it should be; `snapshot` and `write_down` are used when the owner asks.

    `read` turns a sound into text with Cohere large and nothing else. `on_change` is called, from any thread, when
    `state`, `writing` or what is heard of the PC changed.
    """

    def __init__(self, microphone: MicMemory, pc: PcSound, silero: Path, read: Callable[[np.ndarray], str],
                 on_change: Callable[[], None] = lambda: None) -> None:
        self._microphone, self.pc, self._silero, self._read, self._on_change = microphone, pc, silero, read, on_change
        self._lock = threading.RLock()
        self._on = self._paused = False
        self._reasons: set[str] = set()  # why it is held: "locked", "asleep"
        self.seconds = LENGTHS[0]
        self._since: float | None = None  # nothing from before this moment is ever read; None: nothing is kept
        self._left_out: list[list] = []  # [begin, end or None, only the microphone]: what is not talk between people
        self._finders: dict[str, SpeechFinder] = {}
        self._one = threading.Lock()  # one text at a time
        self._now: threading.Event | None = None  # drops the text that is being made
        self._taken: weakref.WeakSet[Snapshot] = weakref.WeakSet()  # all copies that still exist
        self.writing = False

    # ---- on, off and paused ----

    @property
    def state(self) -> str:
        return OFF if not self._on else PAUSED if self._paused else HELD if self._reasons else KEEPING

    @property
    def problem(self) -> str:
        """Why only a part of the talk is kept, or ""."""
        if self.state != KEEPING:
            return ""
        if self.pc.problem:
            return f"The PC's sound is not kept: {self.pc.problem}."
        return "" if self._microphone.available else "No microphone is kept, only the PC's sound."

    def apply(self, on: bool, paused: bool, seconds: int) -> None:
        with self._lock:
            before = self.state, self.seconds
            self._on, self._paused, self.seconds = on, paused, max(10, int(seconds))
            self._follow(before[0])
            changed = before != (self.state, self.seconds)
        if changed:
            log.info("talk memory: %s, %d seconds", self.state, self.seconds)
            self._on_change()

    def hold(self, reason: str, on: bool) -> None:
        """The PC is locked or asleep (`on`): everything is forgotten, and nothing is kept until that is over."""
        with self._lock:
            before = self.state
            (self._reasons.add if on else self._reasons.discard)(reason)
            if on and before != OFF:
                self.forget()
            self._follow(before)
            changed = before != self.state
        if changed:
            log.info("talk memory: %s (%s %s)", self.state, reason, "began" if on else "is over")
            self._on_change()

    def _follow(self, before: str) -> None:
        now = self.state
        if now == KEEPING:
            whole = self.seconds + SPARE_SECONDS
            self._microphone.keep("the talk", whole)
            self.pc.start(whole)
            if before != KEEPING:
                self._since, self._left_out = time.monotonic(), []
        elif before == KEEPING:
            self.forget()
            self._since = None
            self.pc.stop()
            self._microphone.keep("the talk", 0)

    def forget(self) -> None:
        """Everything that was heard is gone, and a text that is being made is dropped."""
        with self._lock:
            for taken in list(self._taken):
                taken.drop()
            self._microphone.memory.clear()
            self.pc.clear()
            if self._since is not None:
                self._since = time.monotonic()
            self._left_out = []

    def close(self) -> None:
        with self._lock:
            before, self._on = self.state, False
            self._follow(before)
            self.cancel()

    # ---- what is not talk between people ----

    def leave_out(self, on: bool, only_microphone: bool = False, earlier: float = BEFORE_VOICE) -> None:
        """From now on (`on`) until it is called again Voice Hub speaks, or is spoken to (`only_microphone`).

        `earlier`: it began so many seconds ago already.
        """
        now = time.monotonic()
        with self._lock:
            running = next((one for one in self._left_out if one[1] is None and one[2] == only_microphone), None)
            if on and running is None and self._since is not None:
                self._left_out.append([now - earlier, None, only_microphone])
            elif not on and running is not None:
                running[1] = now + AFTER_VOICE
            oldest = now - self.seconds - SPARE_SECONDS
            self._left_out = [one for one in self._left_out if one[1] is None or one[1] > oldest]

    # ---- when the owner asks ----

    def snapshot(self, seconds: float = 0, until: float | None = None) -> Snapshot | None:
        """A copy of the last `seconds` (0: all that is kept) up to `until`. None while nothing is kept."""
        with self._lock:
            if self._since is None:
                return None
            until = until or time.monotonic()
            length = max(0.0, min(seconds or self.seconds, self.seconds, until - self._since))
            begin = until - length
            tracks = {ME: self._microphone.memory.between(begin, until), OTHERS: self.pc.between(begin, until)}
            for start, end, only_microphone in self._left_out:
                first, last = max(0, int((start - begin) * RATE)), max(0, int(((end or until) - begin) * RATE))
                tracks[ME][first:last] = 0
                if not only_microphone:
                    tracks[OTHERS][first:last] = 0
            taken = Snapshot(tracks, length)
            self._taken.add(taken)
            return taken

    def warm_up(self) -> None:
        """Loads what finds the speech (small, half a second), so the first request does not wait for it."""
        for who in (ME, OTHERS):
            if who not in self._finders:
                self._finders[who] = SpeechFinder(self._silero)

    def write_down(self, taken: Snapshot) -> str:
        """The text of a snapshot; "": nobody said anything. Takes seconds. Raises Cancelled, or what the model raised."""
        with self._one:
            if taken.dropped.is_set():
                raise Cancelled
            self._now, self.writing = taken.dropped, True
            self._on_change()
            try:
                return self._write_down(taken)
            finally:
                self._now, self.writing = None, False
                taken.drop()
                self._on_change()

    def cancel(self) -> bool:
        """Stops the text that is being made. Says whether there was one."""
        now = self._now
        if now is not None:
            now.set()
        return now is not None

    def _write_down(self, taken: Snapshot) -> str:
        begun = time.monotonic()
        self.warm_up()

        with ThreadPoolExecutor(2) as both:
            mine, theirs = both.map(lambda who: self._finders[who].find(taken.tracks[who], taken.dropped), (ME, OTHERS))
        me, others = taken.tracks[ME], taken.tracks[OTHERS]
        groups = cut_at(mine, theirs) if mine and theirs and hears_loudspeaker(me, others, theirs) else [mine]
        pieces = sorted([(begin, end, ME) for group in groups for begin, end in joined(group, len(me))]
                        + [(begin, end, OTHERS) for begin, end in joined(theirs, len(others))])
        found_after = time.monotonic() - begun
        said = []
        for begin, end, who in pieces:
            if taken.dropped.is_set():
                raise Cancelled
            try:
                text = " ".join(self._read(even(taken.tracks[who][begin:end])).split())
            except cohere.Refused:
                continue  # no words in it
            if re.search(r"\w", text):
                said.append((begin, end, who, text))
        if taken.dropped.is_set():
            raise Cancelled
        # Never what was said: only how much, and how long it took.
        log.info("%.0f s of talk written down: %d pieces, %.0f s of speech, %.1f s to find it, %.1f s in all", taken.seconds, len(pieces),
                 sum(end - begin for begin, end, _who in pieces) / RATE, found_after, time.monotonic() - begun)
        return as_lines(without_echo(said))
