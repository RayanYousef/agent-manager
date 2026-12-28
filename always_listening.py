"""Always listening: Voice Hub starts a request by itself when the owner says a word such as "Phantom".

    the microphone's last seconds, in memory only
      -> is somebody speaking? (Silero, on the processor)
      -> taught with the owner's voice (name_sound.py): is this the SOUND of the word? Nothing becomes text
         and is it the owner's voice (voice_print.py)? Others are ignored, and nobody notices
      -> not taught yet: what are the words (Cohere Nano, on the graphics inside the processor), and is it among them (calling.py)?
      -> only then a request is recorded, exactly as with the talk button, and it ends by itself after a silence

What was not meant for the assistant is thrown away at once: no text and no sound of it is stored, logged or sent. The one
exceptions are `on_answer`, for some seconds after Voice Hub asked something, and `on_heard`: each time it took something for the word, the list of the owner (wake_log.py) gets the numbers, and the two
seconds of the word itself when it was the owner's voice.
It hears nothing while a talk button records, and while another program uses the microphone. While Voice Hub speaks, a taught
word is heard all the same: the own voice is taken out of the microphone's sound (own_voice.py). An untaught word is not.
"""
from __future__ import annotations

import collections
import logging
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

import cohere
from calling import Call
from listening_cue import ListeningCue
from name_sound import NameEar, edges
from own_voice import OwnVoice
from pc_sound import PcSound
from sound_memory import SoundMemory
from speech_library import sherpa_onnx
from strictness import NOTED_FROM, level
from voice_print import LIKE, SECONDS, VoicePrint

log = logging.getLogger("always-listening")

RATE = 16000
STEP = 0.05  # seconds between two looks at the new sound
KEEP_SECONDS = 14  # the most sound it needs of the microphone's memory
LEAD_SECONDS = 0.8  # kept from before the moment speech was noticed; the detector itself needs 0.25 s
LOOKS_SECONDS = (0.9, 1.6, 2.6)  # so long after the first sound the words are read, to start while the owner still speaks
PAUSE_SECONDS = 0.2  # after so short a silence too: a name said alone is known this soon
MOST_READ_SECONDS = 6  # of something longer only the end is read: "... يا فانتوم"
GAP_SECONDS = 0.45  # a silence that ends what was said
CUE_HEARD_SECONDS = 0.15  # before that the microphone cannot hear the cue: the way to the loudspeaker takes longer
AFTER_VOICE_SECONDS = 0.7  # deaf for so long after the own voice, for its echo in the room
FIRST_WORDS_SECONDS = 6  # only the name was said: wait so long for the request
LOUDER = 1.8  # so many times louder than the talk before it (5 dB): somebody nearer begins, such as the owner while a video talks
LOUDER_SECONDS = 2  # what "before" means there, and the least time between two such beginnings
SOFTER = 0.2  # during a request, talk so much softer (14 dB) than the owner is the room, and does not keep it open
LONGEST_SECONDS = 120  # a request ends here whatever happens
START_SECONDS = 4  # a request that is not being recorded by then did not start
CALL_CHECK_SECONDS = 4  # how often to look which programs use the microphone, and only while somebody speaks
NO_SOUND_SECONDS = 4
TRY_AGAIN_SECONDS = 30  # after the model failed

PEAK_STEPS = 5  # so many steps after the word was recognised it still becomes surer: the highest is for the owner's list
NAME_STEP = 1280  # samples: how often the taught way says how sure it is
ALONE_SECONDS = 1.9  # "يا فانتوم" with the part before it is shorter than that: then only the name was said
SENTENCE_SECONDS = 6  # what was said before the word in the same breath belongs to the request, up to so much
OVER_VOICE = 1.5  # so sure it must be at least while Voice Hub speaks; that costs hardly a call
NAME_SECONDS = 0.9  # a request in the middle of a reply begins so long before the end of the word
REQUEST_VOICE_SECONDS = 0.45  # so much voice after the word is the request, not the end of the word or the start tone
LONGEST_ANSWER_SECONDS = 3.5  # "send it" is shorter; what is longer is talk, and nobody reads it
CLIP_SECONDS = 2.0  # what `on_heard` gets of the word: what the networks looked at, and a little before it
NO_SOUND = "no sound from the microphone"  # why, with PAUSED: nothing is wrong with the program
ONLY_NAME = "only the name was said"  # why, with REQUEST: it waits for the request
OFF, LOADING, LISTENING, PAUSED, REQUEST, PROBLEM = "off", "loading", "listening", "paused", "request", "problem"


class Voices:
    """Whether somebody speaks now."""

    size = 512  # samples it takes at a time

    def __init__(self, model: Path) -> None:
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = PAUSE_SECONDS
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = 30
        config.sample_rate = RATE
        self._found = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)

    def speaking(self, window: np.ndarray) -> bool:
        self._found.accept_waveform(window)
        while not self._found.empty():
            self._found.pop()  # the sound itself is not needed here
        return self._found.is_speech_detected()

    def reset(self) -> None:
        self._found.reset()


class Ear:
    """Reads the words of a short sound with Cohere Nano, in a helper process of its own.

    It runs on the graphics inside the processor, so it takes nothing of the graphics card that games need,
    and never stands in the way of the model that writes the request. It never goes online.
    """

    def __init__(self, model: Path) -> None:
        self._model = model
        self._helper: cohere.CohereHelper | None = None
        self._use = threading.RLock()  # the settings page tries a word with it while it listens

    def ready(self) -> None:
        with self._use:
            if self._helper is not None and self._helper.running:
                return
            if not cohere.installed() or not self._model.is_file():
                raise FileNotFoundError("It needs the speech model Cohere Transcribe Nano, which is not installed. See docs/models.md.")
            self._helper = cohere.CohereHelper(self._model, cohere.BUILT_IN)

    def read(self, sound: np.ndarray) -> str:
        with self._use:
            self.ready()
            try:
                return self._helper.recognize(even(sound), {"language": "auto", "no_fillers": True})
            except cohere.Refused:
                return ""  # no words in it

    def close(self) -> None:
        with self._use:
            helper, self._helper = self._helper, None
            if helper is not None:
                helper.close()


def even(sound: np.ndarray) -> np.ndarray:
    """The sound at an ordinary loudness: a quiet voice far from the microphone is understood as well."""
    top = float(np.abs(sound).max()) if len(sound) else 0.0
    return (sound * min(40.0, 0.5 / top)).astype(np.float32) if top > 0 else sound.astype(np.float32)


def resampled(sound: np.ndarray, rate: int) -> np.ndarray:
    """Sound of a voice model at 16 kHz, without the high tones that would fold back."""
    if rate == RATE:
        return sound.astype(np.float32)
    width = rate / RATE
    reach = np.arange(-24, 25)
    soft = np.sinc(reach / width) * np.hamming(len(reach))
    clean = np.convolve(sound, soft / soft.sum(), "same")
    return np.interp(np.arange(int(len(sound) / width)) * width, np.arange(len(sound)), clean).astype(np.float32)


class AlwaysListening:
    """Reads the microphone's memory (`memory`, see mic_bridge.py) on a thread of its own. It keeps no sound itself.

    The four calls come from that thread: `on_call` (start a request), `on_done` (it is over, send it),
    `on_nothing` (only the name was said, drop it) and `on_state(state, why)`.
    """

    def __init__(self, voices: Callable[[], Voices], ear: Ear, *, on_call: Callable[[], None], on_done: Callable[[], None],
                 on_nothing: Callable[[], None], on_state: Callable[[str, str], None], recording: Callable[[], bool],
                 speaking: Callable[[], bool], others: Callable[[], list[str]], memory: SoundMemory | None = None) -> None:
        self._make_voices, self._ear = voices, ear
        self._on_call, self._on_done, self._on_nothing, self._on_state = on_call, on_done, on_nothing, on_state
        self._recording, self._speaking, self._others = recording, speaking, others
        self.pause = 1.5  # seconds of silence that end a request
        self.in_calls = False  # listen also while another program uses the microphone
        self.call = Call("Phantom")
        self.name: NameEar | None = None  # knows the sound of the word, once it was taught. Set before `start`
        self.voice: VoicePrint | None = None  # knows the owner's voice, once it was taught
        self.only_owner = True  # the word counts only in that voice
        self.strictness = level(2)  # what the owner chose, see strictness.py. It counts from the next word on
        self.on_heard: Callable[[dict], None] = lambda heard: None  # each time something was taken for the word, see `_tell_heard`
        self.on_peak: Callable[[float], None] = lambda sure: None  # a moment after `on_heard` of a word that started a request
        self.on_answer: Callable[[np.ndarray], None] = lambda sound: None  # something short was said after `wait_for_answer`
        self.trial: Callable[[dict], None] | None = None  # while the owner tries the word: told about each try, and nothing is started
        self.held = False  # deaf, while the owner teaches the word
        self.cue: ListeningCue | None = None  # the "Yes?" after the word, which is no part of the request
        self.pc: PcSound | None = None  # what the PC plays. Without it, it is deaf while Voice Hub speaks
        self.state, self.why = OFF, ""
        self._ear_of_mine: NameEar | None = None  # the one the thread began with
        self._thread: threading.Thread | None = None  # None while it is off
        self._last: threading.Thread | None = None  # the newest one, also when it is ending
        self._stop = threading.Event()
        self.memory = memory or SoundMemory(KEEP_SECONDS)
        self._own: OwnVoice | None = None  # takes the own voice out; it remembers the room
        self._forget_all()

    def wait_for_answer(self, seconds: float) -> None:
        """Voice Hub asked something: what is said now, once its voice is over, goes to `on_answer`. 0: no longer."""
        self._answer_until = self.memory.total + int(seconds * RATE) if seconds else 0

    # ---- on and off ----

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop = threading.Event()
        self._forget_all()
        self._thread = threading.Thread(target=self._work, args=(self._stop, self._last), name="always-listening", daemon=True)
        self._last = self._thread
        self._thread.start()

    def stop(self) -> None:
        """Off at once: from here on nothing is heard."""
        thread, self._thread = self._thread, None
        self._stop.set()
        self._forget_all()
        if thread is not None:
            self._tell(OFF)

    @property
    def wanted(self) -> bool:
        """The word was heard, and its request is not recorded yet."""
        return self.on and self._called_at is not None and not self._in_request

    @property
    def on(self) -> bool:
        return self._thread is not None

    def _tell(self, state: str, why: str = "") -> None:
        if (state == OFF or self.on) and (state, why) != (self.state, self.why):
            self.state, self.why = state, why
            self._on_state(state, why)

    # ---- the sound, in memory only ----

    def _forget_all(self) -> None:
        self._from = self._seen = self.memory.total  # sound before `_from` is forgotten; up to `_seen` it was looked at
        self._rest = np.zeros(0, dtype=np.float32)
        self._deaf_until = self._next_check = self._seen  # samples
        self._answer_until = 0  # up to this sample a short answer without the word is waited for
        self._busy_with: list[str] = []  # programs that use the microphone now
        self._over_voice = False  # Voice Hub speaks, or has just stopped, and its voice is taken out
        self._voice_until = 0  # up to this sample
        self._cleaned: tuple[int, np.ndarray] = (0, np.zeros(0, dtype=np.float32))  # the first sample, and the sound without the own voice
        self._idle()

    def _idle(self) -> None:
        self._last_sure: list[float] = []
        self._begin: int | None = None  # the first sample of what is being said now
        self._looks = 0  # how many of LOOKS_SECONDS are done
        self._unread = False  # something was said since the last look
        self._voice_at = 0  # the last sample with a voice in it
        self._called_at: int | None = None  # a request is wanted or recorded since this sample
        self._in_request = self._over = False
        self._cue_over = True  # what the owner said while the cue sounded is known
        self._words: bool | None = None  # whether there is more than the name; None: not known yet
        self._was_speaking = False
        self._silent_since = 0
        self._loudness: collections.deque = collections.deque(maxlen=int(LOUDER_SECONDS * RATE / Voices.size))
        self._own_loudness = 0.0  # of the owner in this request
        self._most_sure = -99.0  # of the taught way, since somebody began to speak
        self._alike: float | None = None  # how much the word was like the owner's voice, when it was not enough
        self._near: tuple[float, int] | None = None  # nearly the word, but not sure enough: how sure, and where it ended
        self._peak: list[float] = []  # how sure it was from the recognised word on, until PEAK_STEPS more are known
        self._was_alike: float | None = None  # the same for the newest word, enough or not
        self._read_as = ""  # only in a trial: the words of this try
        self._reported = False  # this try is told already
        self._voice_after = 0  # samples with a voice in them, after the word
        self._name_at = -RATE  # where the word ended
        self._name_rest = 0  # samples given to `name` that are no whole step yet
        self._name_fresh = True  # `name` has heard nothing since it forgot everything

    def _since(self, sample: int) -> tuple[np.ndarray, int]:
        """The sound from this sample on, and the number of the sample after it. Never more than it needs."""
        sound, total = self.memory.since(max(sample, self._from))
        return sound[-KEEP_SECONDS * RATE:], total

    def said_so_far(self) -> np.ndarray:
        """Everything since the owner began the sentence with the name in it: the beginning of the request."""
        if self._begin is None:
            return np.zeros(0, dtype=np.float32)
        sound, end = self._sound_from(self._begin)
        return self.cue.taken_out(sound, end, self.memory) if self.cue is not None and self._called_at is not None else sound

    def _sound_from(self, begin: int) -> tuple[np.ndarray, int]:
        """Everything since this sample, without the own voice where that was taken out, and the number of the sample after it."""
        (sound, end), (first, cleaned) = self._since(begin), self._cleaned
        begin = end - len(sound)
        cleaned = cleaned[max(0, begin - first):]
        at = max(first, begin) - begin
        cleaned = cleaned[:max(0, len(sound) - at)]
        sound[at:at + len(cleaned)] = cleaned
        return sound, end

    # ---- while Voice Hub speaks ----

    def _hears_over_voice(self) -> bool:
        return self.name is not None and self.pc is not None and self.pc.on

    def _without_own_voice(self, voices: Voices, sound: np.ndarray, now: int, speaks: bool) -> tuple[np.ndarray, int]:
        """The new sound without Voice Hub's voice, as far as that is known already, and the number of the sample after it."""
        if speaks:
            if self._own is None:
                self._own = OwnVoice(self.pc.memories)
            elif not self._over_voice:
                self._own.begin()
            self._over_voice, self._voice_until = True, now + int(AFTER_VOICE_SECONDS * RATE)
        first = now - len(sound)
        cleaned = self._own.clean(sound, first, self.memory)
        now = first + len(cleaned)
        start, before = self._cleaned
        # The cue is taken out by its own sound, which is known exactly. It needs what the microphone really heard.
        if self._called_at is None or self.cue is None or not self.cue.sounding or first < self._called_at + CUE_HEARD_SECONDS * RATE:
            if start + len(before) != first:
                start, before = first, before[:0]
            whole = np.concatenate([before, cleaned])[-KEEP_SECONDS * RATE:]
            self._cleaned = now - len(whole), whole
        if first >= self._voice_until:
            self._over_voice = False
            log.info("Voice Hub's own voice: %s", self._own.told)
            if self._called_at is None:  # what is said from here on is not the rest of the reply
                self._begin, self._was_speaking = None, False
                voices.reset()
        return cleaned, now

    # ---- the thread ----

    def _work(self, stop: threading.Event, before: threading.Thread | None) -> None:
        if before is not None:
            before.join()  # it was switched off and on again quickly: never two at a time
        voices, self._ear_of_mine = None, self.name
        while not stop.is_set():
            try:
                self._tell(LOADING)
                (self.name or self._ear).ready()
                self._know_owner()
                voices = voices or self._make_voices()
                voices.reset()
                log.info("listening for the word%s", " by its sound" if self.name else "")
                heard_at, total = time.monotonic(), self.memory.total
                while not stop.wait(STEP):
                    if self.memory.total != total:
                        heard_at, total = time.monotonic(), self.memory.total
                        self.look(voices)
                    elif time.monotonic() - heard_at > NO_SOUND_SECONDS:
                        self._tell(PAUSED, NO_SOUND)
            except Exception as error:
                if stop.is_set():
                    break
                log.exception("always listening failed")
                self._idle()
                (self.name or self._ear).close()
                self._tell(PROBLEM, str(error) or type(error).__name__)
                stop.wait(TRY_AGAIN_SECONDS)
        if self._ear_of_mine is not None:
            self._ear_of_mine.close()
        self._ear.close()  # when it is on again already, the next thread waits for this one and loads it anew
        log.info("stopped listening for the word")

    def look(self, voices: Voices) -> None:
        """Takes in the sound that came since the last time."""
        sound, now = self._since(self._seen)
        speaks = self._speaking()
        if (speaks or self._over_voice) and self._hears_over_voice():
            sound, now = self._without_own_voice(voices, sound, now, speaks)
            speaks = False  # not to be heard any more
        else:
            self._over_voice = False
        self._seen = now
        if self._called_at is not None:
            self._follow_request(voices, sound, now)
            return
        if self.held or self._recording() or speaks:  # a talk button, or the own voice
            self._deaf_until = now + int(AFTER_VOICE_SECONDS * RATE)
        if now < self._deaf_until:
            if self.trial and speaks:
                self._report("deaf", now)
            self._drop(voices)
            self._tell(LISTENING)
            return
        if self._busy_with and now >= self._next_check:
            self._check_others(now)
        if self._busy_with:
            self._drop(voices)
            return
        self._tell(LISTENING)
        if self.name is not None and self._heard_name(sound, now):
            return
        for heard, at in self._speech(voices, sound, now):
            paused = self._voice_at and not heard
            if heard:
                self._voice_at, self._unread = at, True
            # What is said goes on through a short pause.
            speaking = heard or self._was_speaking and at - self._voice_at < (GAP_SECONDS - PAUSE_SECONDS) * RATE
            if speaking and not self._was_speaking:
                self._begin, self._looks = max(0, at - int(LEAD_SECONDS * RATE)), 0
                self._most_sure, self._reported = max([-99.0, *self._last_sure]), at - self._name_at < RATE
                self._alike = None
                if now >= self._next_check:
                    self._check_others(now)
                    if self._busy_with:
                        self._drop(voices)
                        return
            ended = self._was_speaking and not speaking
            self._was_speaking = speaking
            if self._begin is None:
                continue
            if speaking and self._somebody_nearer(at):
                self._begin, self._looks = max(0, at - int(LEAD_SECONDS * RATE)), 0
            if self.name is not None:
                if ended:
                    if not self._over_voice:  # a rest of the own voice is no try of the owner
                        self._report("missed" if self._alike is None else "stranger", now)
                        if self._begin < self._answer_until and at - self._begin < (LONGEST_ANSWER_SECONDS + LEAD_SECONDS) * RATE:
                            self.on_answer(self._since(self._begin)[0])
                    self._begin = None
                continue
            early = heard and self._looks < len(LOOKS_SECONDS) and at - self._begin >= int((LEAD_SECONDS + LOOKS_SECONDS[self._looks]) * RATE)
            if early:
                self._looks += 1
            if (early or paused or ended) and self._unread:
                self._unread = False
                begun = time.monotonic()
                if self._said_to_me(not heard) and self.on:
                    if self.trial:
                        self._report("heard", now, (now - self._voice_at) / RATE + (PAUSE_SECONDS if not heard else 0) + time.monotonic() - begun)
                        self._begin = None
                        continue
                    self._silent_since, self._called_at = self._voice_at, now
                    late = (now - self._voice_at) / RATE + (PAUSE_SECONDS if not heard else 0) + time.monotonic() - begun
                    log.info("the word was heard: starting a request (%s, %.2f s to read it)",
                             "while the owner still spoke" if heard else f"{late:.2f} s after the last sound", time.monotonic() - begun)
                    self._tell_heard(True, None, None)
                    self._on_call()
                    return
            if ended:
                self._report("missed", now)
                self._begin = None

    def _heard_name(self, sound: np.ndarray, now: int) -> bool:
        """The taught way: whether the word has just been said. Starts the request."""
        if not len(sound):
            return False
        begun, sure = time.monotonic(), self.name.hear(sound)
        self._name_rest += len(sound)
        self._name_fresh = False
        self._last_sure = sure
        for at, value in enumerate(sure):
            self._most_sure = max(self._most_sure, value)
            if value <= self.strictness.sure or not self.on:
                if value > NOTED_FROM and not self._over_voice and self._alike is None:
                    if self._near is None or value > self._near[0]:
                        self._near = value, now - self._name_rest + (at + 1) * NAME_STEP
                elif self._near is not None:
                    self._note_near()  # it became no word after that
                continue
            self._near = None
            if self._over_voice and (value <= OVER_VOICE or not self._own.somebody_spoke):
                continue  # a rest of the own voice
            ended = now - self._name_rest + (at + 1) * NAME_STEP
            if not self._owner_said_it(ended, value):
                continue
            if self.trial:
                if not self._reported:
                    self._name_at = ended
                    spoken = self._since(self._begin if self._begin is not None else ended - 2 * RATE)[0]
                    quiet = len(spoken) - edges(spoken)[1] if len(spoken) else 0  # samples since the word really ended
                    self._report("heard", now, quiet / RATE + time.monotonic() - begun)
                continue
            if self._busy_with or now >= self._next_check:
                self._check_others(now)
                if self._busy_with:
                    return False
            before = self._begin if self._begin is not None else ended - int(1.6 * RATE)
            self._begin = max(before, ended - SENTENCE_SECONDS * RATE, 0)
            if self._over_voice:  # before the word it was Voice Hub that spoke
                self._begin = max(0, ended - int(NAME_SECONDS * RATE))
            # What was said before the word belongs to the request too: "شغل التايمر يا فانتوم".
            self._words = ended - self._begin > ALONE_SECONDS * RATE
            self._called_at, self._name_at, self._voice_after, self._silent_since = now, ended, 0, now
            self._name_rest, self._name_fresh = 0, True
            log.info("the word was recognised by its sound%s (how sure: %.1f, %.2f s after it): starting a request",
                     " while Voice Hub spoke" if self._over_voice else "", value,
                     (now - ended) / RATE + time.monotonic() - begun)
            self._tell_heard(True, value, ended)
            self._peak = sure[at:]
            self._on_call()
            return True
        self._name_rest -= len(sure) * NAME_STEP
        return False

    def _know_owner(self) -> None:
        """Without the voice print it still listens, to everybody."""
        if self.voice is not None and self.only_owner:
            try:
                self.voice.ready()
            except Exception:
                log.exception("the owner's voice is not known: everybody's word counts")
                self.voice = None

    def _owner_said_it(self, ended: int, sure: float) -> bool:
        """Whether the word up to this sample was said in the owner's voice."""
        self._was_alike = None
        if self.voice is None or not self.only_owner:
            return True
        sound, end = self._sound_from(max(0, ended - int(max(SECONDS) * RATE)))
        try:
            alike = self.voice.like(sound[:len(sound) - (end - ended)])
        except Exception:
            log.exception("the voice could not be compared: the word counts")
            self.voice = None
            return True
        self._was_alike = alike
        if alike >= self.strictness.alike:
            log.info("it is the owner's voice (%.2f)", alike)
            return True
        if self._alike is None:
            log.info("ignored: it sounded like the word (how sure: %.1f), but not like the owner's voice (%.2f)", sure, alike)
            if self.trial is None:
                self._tell_heard(False, sure, ended, "voice")
        self._alike = max(alike, self._alike if self._alike is not None else -1.0)
        return False

    def _follow_peak(self, sound: np.ndarray) -> None:
        """It starts at the first moment that is sure enough, and mostly becomes surer after that. Only the highest tells
        whether a stricter level would have started too."""
        try:
            self._peak += self.name.hear(sound) if len(sound) else []
            if len(self._peak) > PEAK_STEPS:
                peak, self._peak = max(self._peak), []
                self.name.forget()
                self.on_peak(peak)
        except Exception:  # only the list needs it: the request goes on
            log.exception("how sure the word became could not be noted")
            self._peak = []

    def _note_near(self) -> None:
        """Nearly the word: it starts nothing, but the owner can see that a call was missed, and what a stricter level costs."""
        (sure, ended), self._near = self._near, None
        if self.trial is not None or self.voice is None or not self.only_owner:
            return
        sound, end = self._sound_from(max(0, ended - int(max(SECONDS) * RATE)))
        try:
            self._was_alike = self.voice.like(sound[:len(sound) - (end - ended)])
        except Exception:
            log.exception("the voice could not be compared")
            return
        log.info("ignored: it sounded like the word, but not surely enough (how sure: %.1f, the owner's voice: %.2f)", sure, self._was_alike)
        self._tell_heard(False, sure, ended, "sound")

    def _tell_heard(self, starts: bool, sure: float | None, ended: int | None, why: str = "") -> None:
        """For the owner's list. The sound is only the word, and only in the owner's voice: of other people nothing is kept.
        `why` nothing was started: the "voice" was not the owner's, or the "sound" was not sure enough."""
        sound = np.zeros(0, dtype=np.float32)
        if ended is not None and self._was_alike is not None and self._was_alike >= LIKE:
            sound, end = self._sound_from(max(0, ended - int(CLIP_SECONDS * RATE)))
            sound = sound[:len(sound) - (end - ended)].copy()
        try:
            self.on_heard({"starts": starts, "why": why, "sure": sure, "alike": self._was_alike, "over": self._over_voice, "sound": sound})
        except Exception:  # a list that cannot be written must not cost a request
            log.exception("the word could not be noted")

    def _report(self, what: str, now: int, seconds: float = 0.0) -> None:
        """Tells the owner's trial how a try went. The words are only kept for that, and only then."""
        if self.trial is None or self._reported:
            return
        self._reported = True
        begin = self._begin if self._begin is not None else now
        spoken = self._since(begin)[0]
        self.trial({"what": what, "seconds": seconds, "sure": self._most_sure if self.name else None, "text": self._read_as,
                    "loud": float(np.abs(spoken).max()) if len(spoken) else 0.0, "alike": self._alike})
        self._read_as = ""

    def _drop(self, voices: Voices) -> None:
        if self._begin is not None or self._was_speaking:
            self._begin, self._was_speaking = None, False
            voices.reset()
        if self.name is not None and not self._name_fresh:
            self.name.forget()
        self._name_rest, self._name_fresh, self._last_sure, self._near = 0, True, [], None
        self._rest = self._rest[:0]
        self._from = self._seen

    def _speech(self, voices: Voices, sound: np.ndarray, now: int):
        """(is somebody speaking, up to which sample) for each small window of the new sound."""
        sound = np.concatenate([self._rest, sound])
        whole = len(sound) - len(sound) % voices.size
        self._rest = sound[whole:]
        for start in range(0, whole, voices.size):
            window = sound[start:start + voices.size]
            self._loudness.append(float(np.sqrt(np.mean(window * window))))
            yield voices.speaking(window), now - len(sound) + start + voices.size

    def _now_loud(self) -> float:
        """The loudness of the last quarter of a second."""
        newest = list(self._loudness)[-8:]
        return sum(newest) / len(newest) if newest else 0.0

    def _somebody_nearer(self, at: int) -> bool:
        """In the middle of other talk, somebody much louder begins."""
        if self._begin is None or at - self._begin < (LOUDER_SECONDS + LEAD_SECONDS) * RATE or len(self._loudness) < self._loudness.maxlen:
            return False
        before = sorted(list(self._loudness)[:-8])
        return self._now_loud() > LOUDER * before[len(before) * 3 // 4]

    def _said_to_me(self, ended: bool) -> bool:
        """Reads what is being said and forgets it again. Only whether it was a call is kept."""
        sound = self.said_so_far()
        text = self._ear.read(sound[-MOST_READ_SECONDS * RATE:])
        called = self.call.said_in(text)
        if self.trial:
            self._read_as = text
        if called:
            self._words = bool(self.call.without(text)) if ended else None  # None: it goes on, look at the end
        return called

    def _check_others(self, now: int) -> None:
        self._next_check = now + CALL_CHECK_SECONDS * RATE
        self._busy_with = [] if self.in_calls else self._others()
        if self._busy_with:
            self._tell(PAUSED, f"{', '.join(self._busy_with)} uses the microphone")

    # ---- a request ----

    def _follow_request(self, voices: Voices, sound: np.ndarray, now: int) -> None:
        """Notices when the owner has finished, as a second press of the talk button would say."""
        if self._peak:
            self._follow_peak(sound)
        sounding = self.cue is not None and self.cue.sounding
        if not self._cue_over and not sounding:
            self._cue_over = True
            self._loudness.clear()  # next to the cue, the owner would be taken for the room
            self._rest = self._rest[:0]
            voices.reset()
            self.said_so_far()  # finds out who spoke
            if self.cue.somebody_spoke:
                self._words = True
        if self._recording():
            self._in_request = True
            self._tell(REQUEST, ONLY_NAME if self._words is False else "")
        elif self._in_request or now - self._called_at > START_SECONDS * RATE:
            if self._peak:  # over almost at once: the word must not be heard again
                self.name.forget()
            self._idle()  # it is over, or it never began
            self._deaf_until = now + int(AFTER_VOICE_SECONDS * RATE)
            voices.reset()
            return
        if sounding:  # not a word of the owner
            for _heard in self._speech(voices, sound, now):
                pass
            self._silent_since, self._cue_over = now, False
            return
        for heard, at in self._speech(voices, sound, now):
            loud = self._now_loud()
            speaking = heard and loud > SOFTER * self._own_loudness
            if self.name is not None and speaking and at - self._name_at > 0.25 * RATE:
                self._voice_after += voices.size
                self._words = self._words or self._voice_after > REQUEST_VOICE_SECONDS * RATE
            if speaking:
                self._own_loudness = max(loud, self._own_loudness * 0.998)  # halves in about 11 seconds
                self._silent_since = at
                if self._words is False and self.name is None:
                    self._words = None  # the request, or only a noise such as the start tone: read it when it ends
            elif self._was_speaking and self._words is None:
                self._words = bool(self.call.without(self._ear.read(self.said_so_far()[-MOST_READ_SECONDS * RATE:])))
            self._was_speaking = speaking
        if self._over or not self._in_request:
            return
        silent = (now - self._silent_since) / RATE
        if self._words is False:
            if silent >= FIRST_WORDS_SECONDS:
                self._over = True
                self._on_nothing()
        elif (not self._was_speaking and silent >= self.pause) or now - self._called_at >= LONGEST_SECONDS * RATE:
            self._over = True
            self._on_done()
