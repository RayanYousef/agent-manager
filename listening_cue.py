"""The sign that the owner's word was heard: a very short "Yes?" in the assistant's voice, or a soft tone.

It sounds a moment after the word (always_listening.py), long before the recording is opened: the microphone's memory has
everything the owner says meanwhile. The recording is opened when the cue is over, because it mutes the PC's sound, and then
begins with that memory, WITHOUT the cue (`taken_out`):

    where is the cue in the microphone's sound? (its exact sound is known, so it is found by comparing)
    -> what the room makes of it is worked out and subtracted. The room is remembered for the next cue
    -> did the owner speak at the same time? Then what is left stays. If not, there is silence instead

It opens its output before it is needed and plays on the real speakers when a sound enhancer stands before them: together
that saves 0.2 s. All work with the output is done by one thread of its own.
"""
from __future__ import annotations

import collections
import ctypes
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Callable

import numpy as np
import sounddevice as sd

import speaker as voice
from mic_bridge import same_device
from own_voice import CLEAR, EARLIEST, LATEST, how_late

if TYPE_CHECKING:
    from sound_memory import SoundMemory

log = logging.getLogger("listening-cue")

SAYS = "Yes?"
YES, TONE, OFF = "yes", "tone", "off"
CHOICES = {YES: "“Yes?”", TONE: "Short tone", OFF: "Only the sign"}

RATE = 48000  # of the output
HEARD_RATE = 16000  # of the microphone's memory
LONGEST_SECONDS = 0.8  # something longer is no "Yes?": then the tone is played
SOFTER = 0.5  # than a reply: it is as clear, and less of it comes back to the microphone
TAIL_SECONDS = 0.35  # it is over so long after the output has taken its last sample: the way to the speaker (measured: 0.2), and the room
STUCK_SECONDS = 1.2  # later than expected by so much: the output takes no sound, go on without
ROOM = 1024  # samples: so long, 0.06 s, the room is remembered
EARLY = 32  # samples: the direct sound lies this far into it
STEP = 320  # samples: loudness is compared in steps of 20 ms
KEPT_STEPS, SPOKE_STEPS = 3, 5  # so many of them louder than what is left of the cue: that stays, in doubt too; and it was the owner for sure
OF_THE_WORD = 0.2  # so loud, next to the word itself, the owner is at least
OVER_ROOM = 2.0  # so many times louder than the room was before the word
OF_THE_CUE = -15.0  # dB: and so loud next to the cue. More in a room that leaves more of it
OVER_USUAL, MOST_REST = 6.0, -3.5  # dB; and more than this is never asked for


def tone() -> np.ndarray:
    """Two soft notes, going up."""
    made = np.zeros(int(0.2 * RATE), np.float32)
    for begin, height in ((0.0, 660.0), (0.07, 990.0)):
        first = int(begin * RATE)
        t = np.arange(len(made) - first) / RATE
        made[first:] += (np.sin(2 * np.pi * height * t) * np.minimum(1, t / 0.006) * np.exp(-t / 0.045)).astype(np.float32)
    return made * np.minimum(1, np.arange(len(made))[::-1] / (0.02 * RATE)).astype(np.float32) * 0.35


def changed_rate(sound: np.ndarray, rate: int, to: int) -> np.ndarray:
    size = int(len(sound) * to / rate)
    if size == len(sound) or not size:
        return sound.astype(np.float32)
    tones = np.fft.rfft(sound)
    made = np.zeros(size // 2 + 1, tones.dtype)
    made[:min(len(tones), len(made))] = tones[:len(made)]
    return (np.fft.irfft(made, size) * size / len(sound)).astype(np.float32)


def only_the_word(sound: np.ndarray, rate: int) -> np.ndarray | None:
    """Without the silence around it, so it sounds at once. None: this is not one short word."""
    step = rate // 200
    count = len(sound) // step
    if not count:
        return None
    loud = np.abs(sound[:count * step]).reshape(count, step).max(axis=1)
    there = np.flatnonzero(loud > 0.05 * loud.max())
    if loud.max() < 0.01 or not 0.1 <= (there[-1] - there[0]) * step / rate <= LONGEST_SECONDS:
        return None
    made = sound[max(0, there[0] - 1) * step:(there[-1] + 5) * step].astype(np.float32)
    ramp = np.linspace(0, 1, 4 * step, dtype=np.float32)
    made[:step] *= ramp[::4]
    made[-len(ramp):] *= ramp[::-1]
    return made


def sound_for(kind: str, speaker: voice.Speaker) -> np.ndarray | None:
    """What is played for this choice of the owner, one channel at `RATE`, or None. Without a "Yes?" that is ready it is the tone."""
    if kind == OFF:
        return None
    if kind == YES and (ready := speaker.ready.own(SAYS)) is not None:
        name, sound, rate = ready
        if (word := only_the_word(sound, rate)) is not None:
            word = voice.louder(word, voice.strength(word, rate), SOFTER * speaker.loudness * speaker.evenness.times(name))
            return changed_rate(word, rate, RATE)
    return np.clip(tone() * SOFTER * speaker.loudness, -voice.CEILING, voice.CEILING)


def wasapi_output(name: str) -> int | None:
    """The number of the output with this name; without one, or when it is not there, the Windows default one."""
    system = next((one for one in sd.query_hostapis() if one["name"] == "Windows WASAPI"), None)
    if system is None:
        return None
    for index in system["devices"]:
        device = sd.query_devices(index)
        if device["max_output_channels"] and same_device(device["name"], name):
            return index
    return system["default_output_device"] if system["default_output_device"] >= 0 else None


class ListeningCue:
    def __init__(self, output: Callable[[], str] = lambda: "") -> None:
        """`output`: the name of the output that is heard now, or "" for the Windows default one."""
        self._output = output
        # The sound library needs Windows' COM in every thread that starts a stream (0: free of a window's thread).
        self.on_over: Callable[[], None] = lambda: None  # called from its thread when nothing of it can be heard any more
        self._work = ThreadPoolExecutor(1, "listening-cue", lambda: ctypes.windll.ole32.CoInitializeEx(None, 0))
        self._stream: sd.OutputStream | None = None
        self._opened_for = ""
        self._sound = np.zeros((0, 2), np.float32)
        self._place = 0
        self._played_out = threading.Event()
        self._heard_as = np.zeros(0, np.float32)  # what is played, as the microphone's memory would have it
        self._began = self._until = 0.0  # time.monotonic()
        self._turn = 0  # counts the cues
        self._room: np.ndarray | None = None  # what the room makes of a cue, learned from the ones before
        self._left: collections.deque = collections.deque(maxlen=8)  # dB that were left of each of them
        self.somebody_spoke = False  # at the same time as the last one, as `taken_out` found
        self._found: tuple[int, np.ndarray] | None = None  # the last one: the first sample in the microphone's memory, and the sound without it
        self._finding = threading.RLock()  # held while a cue begins, ends, or is taken out

    # ---- playing it ----

    def prepare(self) -> None:
        """Opens the output, if it is not open. Returns at once."""
        self._work.submit(self._quietly, self._open)

    def play(self, sound: np.ndarray) -> None:
        """`sound`: one channel at `RATE`. Returns at once. A cue that still sounds is not repeated."""
        with self._finding:
            if self.sounding:
                return
            self.forget()
            self._turn += 1
            self._heard_as, self._began = changed_rate(sound, RATE, HEARD_RATE), time.monotonic()
            self._until = self._began + len(sound) / RATE + TAIL_SECONDS + STUCK_SECONDS
            self._work.submit(self._play, np.repeat(sound[:, None], 2, axis=1), self._turn, self._began)

    def forget(self) -> None:
        """The last cue is not in the sound of the next request. Not while it sounds."""
        with self._finding:
            if not self.sounding:
                self._heard_as, self._found, self.somebody_spoke = self._heard_as[:0], None, False

    @property
    def sounding(self) -> bool:
        """The cue, or its echo in the room, can still be heard."""
        return self.rest > 0

    @property
    def rest(self) -> float:
        """Seconds until it is over at the latest, also when the output takes no sound."""
        return max(0.0, self._until - time.monotonic())

    def close(self) -> None:
        self.swap_output(lambda: None)

    def swap_output(self, reload: Callable[[], None]) -> None:
        """The outputs changed: lets go of the old one and runs `reload`, which ends every stream of the sound library.
        Until that is done nothing is opened or played here."""
        closed, done = threading.Event(), threading.Event()

        def hold() -> None:
            self._close()
            closed.set()
            done.wait(20)
        self._work.submit(self._quietly, hold)
        try:
            if closed.wait(3):
                reload()
            else:  # reloading under an open stream could crash the app
                log.warning("the output of the cue did not close: the sound devices were not reloaded")
        finally:
            done.set()

    def _quietly(self, work: Callable[[], None]) -> None:
        try:
            work()
        except Exception:
            log.exception("the output of the cue could not be made ready")

    def _play(self, sound: np.ndarray, turn: int, asked: float) -> None:
        try:
            self._sounds(sound, asked)
        except Exception:
            log.exception("the cue could not be played")
            self._heard_as = self._heard_as[:0]
        with self._finding:
            if turn != self._turn:  # this one was given up long ago
                return
            self._until = 0.0
        self.on_over()

    def _open(self) -> None:
        wanted = self._output()
        if self._stream is not None and self._opened_for == wanted:
            return
        self._close()
        self._stream = sd.OutputStream(samplerate=RATE, channels=2, dtype="float32", latency="low", device=wasapi_output(wanted),
                                       extra_settings=sd.WasapiSettings(auto_convert=True), callback=self._more, finished_callback=self._played_out.set)
        self._opened_for = wanted

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except Exception:
                log.exception("the output of the cue could not be closed")

    def _more(self, out: np.ndarray, frames: int, _time, _status) -> None:
        piece = self._sound[self._place:self._place + frames]
        out[:len(piece)] = piece
        out[len(piece):] = 0
        self._place += frames
        if self._place >= len(self._sound):
            raise sd.CallbackStop

    def _sounds(self, sound: np.ndarray, asked: float) -> None:
        self._sound = sound
        for again in (True, False):
            try:
                self._open()
                self._place = 0
                self._played_out.clear()
                self._began = time.monotonic()
                self._stream.start()
                break
            except sd.PortAudioError:  # such as headphones that were pulled out since it was opened
                self._close()
                if not again:
                    raise
        late = time.monotonic() - asked
        if not self._played_out.wait(len(sound) / RATE + STUCK_SECONDS):
            self._stream.abort()  # `stop` would wait for the output
            self._close()
            raise TimeoutError("the output takes no sound")
        self._stream.stop()
        time.sleep(TAIL_SECONDS)
        log.info("the cue was started %.0f ms after the word was recognised and took %.2f s", 1000 * late, time.monotonic() - asked)

    # ---- taking it out of the microphone's sound ----

    def taken_out(self, sound: np.ndarray, end: int, memory: SoundMemory) -> np.ndarray:
        """`sound`: from the microphone's memory, up to its sample `end`. Without the cue, if that is in it."""
        with self._finding:
            if self._found is None:
                newest, at = memory.newest
                if at is None or not len(self._heard_as) or self.sounding:
                    return sound
                asked = len(sound) - (end - newest) - round((at - self._began) * HEARD_RATE)
                first, clean = self.without(sound, asked)
                self._found = end - len(sound) + first, clean
            first, clean = self._found
        begin = first - (end - len(sound))
        clean = clean[max(0, -begin):]
        begin = max(0, begin)
        made = sound.copy()
        made[begin:begin + len(clean)] = clean[:max(0, len(sound) - begin)]
        return made

    def without(self, sound: np.ndarray, asked: int) -> tuple[int, np.ndarray]:
        """`asked`: the sample of `sound` at which the cue was asked for. Returns a part of `sound` without the cue, and where it begins."""
        cue = self._heard_as
        first, last = asked, min(len(sound), asked + len(cue) + LATEST)
        if asked < 0 or last - first < len(cue):
            return 0, sound[:0]
        heard = sound[first:last]
        played = np.zeros(len(heard) + LATEST - EARLIEST, np.float32)
        played[LATEST:LATEST + len(cue)] = cue[:len(heard)]
        late, clear = how_late(heard, played)
        word = _loudness(sound[max(0, first - HEARD_RATE):first])
        word = float(np.percentile(word, 90)) if len(word) else 0.0
        noise = _loudness(sound[:first])
        owner = max(OF_THE_WORD * word, OVER_ROOM * float(np.percentile(noise, 10)) if len(noise) else 0.0)  # the owner is louder than this
        begin = max(0, late - EARLY)
        if clear < CLEAR or late < 0 or len(heard) - begin < HEARD_RATE // 10:  # headphones: nothing of it came back
            self.somebody_spoke = word > 0 and int((_loudness(heard) > owner).sum()) >= SPOKE_STEPS
            log.info("nothing of the cue came back to the microphone%s", "; the owner spoke at the same time" if self.somebody_spoke else "")
            return 0, sound[:0]
        alone = np.zeros(len(heard), np.float32)
        alone[begin:begin + len(cue)] = cue[:len(heard) - begin]
        echo, way = self._echo(alone, heard)
        left = heard - echo
        over = slice(begin, min(len(heard), begin + len(cue) + ROOM))
        loud = float(np.sqrt(np.mean(echo[over] ** 2))) + 1e-9
        rest = _loudness(left[over])
        quiet = 20 * np.log10(float(np.percentile(rest, 40)) / loud + 1e-9)
        usual = float(np.percentile(self._left, 30)) if len(self._left) >= 3 else OF_THE_CUE
        louder = lambda than: int((rest > max(owner, loud * 10 ** (than / 20))).sum())
        self.somebody_spoke = louder(min(MOST_REST, max(OF_THE_CUE, usual + OVER_USUAL))) >= SPOKE_STEPS
        # In doubt: who goes on speaking is also heard before the cue comes back, or after it, where nothing of it can be.
        beside = np.concatenate([_loudness(heard[2 * STEP:begin]), _loudness(heard[over.stop:])])
        kept = self.somebody_spoke or louder(OF_THE_CUE) >= KEPT_STEPS <= int((beside > owner).sum())
        if not self.somebody_spoke:
            self._left.append(quiet)
        if not kept:
            self._room = way
            left[over] = 0
        log.info("the cue came back after %d ms, %.0f dB next to the word; %.0f dB of it are left (usually %.0f)%s", late * 1000 // HEARD_RATE,
                 20 * np.log10(loud / (word + 1e-9)), quiet, usual, "; the owner spoke at the same time" if self.somebody_spoke else "" if not kept else "; something else was heard, so it stays")
        return first, left

    def _echo(self, cue: np.ndarray, heard: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """What the microphone heard of the cue, and the way it took: the least squares, near the way it took the last time."""
        size = 1 << int(np.ceil(np.log2(len(heard) + ROOM)))
        tones = np.fft.rfft(cue, size)
        alike = np.fft.irfft(tones * tones.conj(), size)[:ROOM]
        goal = np.fft.irfft(np.fft.rfft(heard, size) * tones.conj(), size)[:ROOM]
        firm = alike[0] * (0.01 if self._room is None else 0.05) + 1e-9
        if self._room is not None:
            goal = goal + firm * self._room
        each = np.arange(ROOM)
        table = alike[np.abs(each[:, None] - each[None])]
        table[each, each] += firm
        way = np.linalg.solve(table, goal)
        return np.fft.irfft(np.fft.rfft(way, size) * tones, size)[:len(heard)].astype(np.float32), way


def _loudness(sound: np.ndarray) -> np.ndarray:
    count = len(sound) // STEP
    return np.sqrt((sound[:count * STEP].reshape(count, STEP) ** 2).mean(axis=1))
