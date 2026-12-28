"""Says text out loud with a voice model that runs on this computer.

Seven engines are available:
- Kokoro: light, runs on the processor, always ready.
- Tiny Voca (tinyvoca.py): Egyptian Arabic voices, also with English words in the sentence. Very light.
- Supertonic: Arabic voices, also with English words in the sentence. Light, runs on the processor.
- Phonon and Pocket TTS: natural and light, run on the processor, see voice_models.py. A sentence plays
  while it is still being made.
- Windows: the voices built into Windows. The lightest and fastest, but the most robotic.
- OmniVoice: bigger and more natural, runs on the graphics card in a helper process.
- Groq: runs on Groq's servers; nothing is loaded here.

Text is split into sentences. Each sentence is turned into sound and played while
the next one is being prepared, so speech starts quickly even for a long text.

How long each engine stays in memory is the owner's choice, see model_memory.py. On "automatic"
the engine of another voice is unloaded when a voice speaks.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import io
import json
import logging
import math
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from uuid import uuid4

import numpy as np
import sounddevice as sd

import groq
import model_memory
import voice_models
from arabic_numbers import spell_numbers
from events import EventHub
from model_memory import CARD, PROCESSOR, Holder, ModelMemory
from ready_phrases import ReadyPhrases
from speech_library import provider, sherpa_onnx

log = logging.getLogger("speaker")

ROOT = Path(__file__).resolve().parent
KOKORO_DIR = ROOT / "models" / "text-to-speech" / "kokoro-multi-lang-v1_0"
SUPERTONIC_DIR = ROOT / "models" / "text-to-speech" / "supertonic-3"
OMNIVOICE_DIR = ROOT / "engines" / "omnivoice"
OMNIVOICE_PYTHON = OMNIVOICE_DIR / ".venv" / "Scripts" / "python.exe"

KOKORO = "Kokoro: "
OMNIVOICE = "OmniVoice: "
WINDOWS = "Windows: "
SUPERTONIC_SOURCE = "Supertonic (Arabic)"
SUPERTONIC = SUPERTONIC_SOURCE + ": "

# The English voices inside Kokoro 1.0 and their numbers in the model.
KOKORO_VOICES = {
    "Heart (American, female)": 3, "Bella (American, female)": 2, "Nicole (American, female)": 6,
    "Aoede (American, female)": 1, "Kore (American, female)": 5, "Sarah (American, female)": 9,
    "Alloy (American, female)": 0, "Jessica (American, female)": 4, "Nova (American, female)": 7,
    "River (American, female)": 8, "Sky (American, female)": 10,
    "Michael (American, male)": 16, "Fenrir (American, male)": 14, "Puck (American, male)": 18,
    "Adam (American, male)": 11, "Echo (American, male)": 12, "Eric (American, male)": 13,
    "Liam (American, male)": 15, "Onyx (American, male)": 17, "Santa (American, male)": 19,
    "Emma (British, female)": 21, "Isabella (British, female)": 22, "Alice (British, female)": 20,
    "Lily (British, female)": 23,
    "George (British, male)": 26, "Fable (British, male)": 25, "Daniel (British, male)": 24,
    "Lewis (British, male)": 27,
}
# The ready-made voices inside Supertonic 3 (its own names are M1 to M5 and F1 to F5) and their numbers in the model.
SUPERTONIC_VOICES = {
    "Voice 1 (male)": 5, "Voice 2 (male, deep)": 6, "Voice 3 (male, quick)": 7, "Voice 4 (male, lighter)": 8,
    "Voice 5 (male, deep)": 9,
    "Voice 6 (female)": 0, "Voice 7 (female)": 1, "Voice 8 (female)": 2, "Voice 9 (female)": 3, "Voice 10 (female)": 4,
}
SUPERTONIC_FILES = ("duration_predictor.int8.onnx", "text_encoder.int8.onnx", "vector_estimator.int8.onnx",
                    "vocoder.int8.onnx", "tts.json", "unicode_indexer.bin", "voice.bin")
SUPERTONIC_STEPS = 8  # rounds of refining per sentence; more is cleaner and slower
ARABIC_LETTER = re.compile(r"[\u0621-\u064a\u0671-\u06d3]")
# OmniVoice builds a voice from a description: (file name for its reference clip, description).
OMNIVOICE_VOICES = {
    "Female, American": ("female-american", "female, american accent"),
    "Female, British, low": ("female-british-low", "female, low pitch, british accent"),
    "Female, American, young": ("female-american-young", "female, young adult, american accent"),
    "Male, American": ("male-american", "male, american accent"),
    "Male, British, low": ("male-british-low", "male, low pitch, british accent"),
    "Male, American, low": ("male-american-low", "male, low pitch, american accent"),
}
DEFAULT_VOICE = KOKORO + "Bella (American, female)"
# The voices tried in order when the one a reply asks for cannot be used (settings: voice_chain).
DEFAULT_VOICE_CHAIN = ["Groq (English): Austin (male)", KOKORO + "Michael (American, male)"]
# After Groq refuses for its limit, it is not asked again for this long at least (or as long as
# Groq says), so replies do not wait for a refusal first and do not switch voices back and forth.
GROQ_LIMIT_HOLD_SECONDS = 30 * 60
GROQ_FAILURE_HOLD_SECONDS = 2 * 60  # after any other failure, such as no internet

OUTPUT_TRIES = 6  # about 3 seconds for a new speaker to take over
CHUNK = 2400  # samples written at a time; small, so stopping feels instant
SENTENCE_END = re.compile(r"(?<=[.!?:;؟؛])\s+|\n+")
# Groq is asked one piece at a time, and each answer takes 0.5 to 2 seconds. Single short sentences
# play for less than that, so the voice stops between them. Sentences are joined into pieces near
# Groq's limit instead; the first piece stays short, so speech still starts quickly.
GROQ_FIRST_PIECE = 100
# How long the speaker stays open after a reply, waiting for the next one. Replies that come
# this close together play on, without closing and reopening the speaker between them.
LINGER_SECONDS = 1.5
# A reply that comes in pieces is known by its name this long after its last piece.
REPLY_KEPT_SECONDS = 10 * 60
MOST_REPLIES = 50
# OmniVoice needs 15 to 60 seconds to load. A reply waits this long for it; then the next voice speaks
# and OmniVoice goes on loading for the reply after it.
OMNIVOICE_WAIT_SECONDS = 30
OMNIVOICE_START_SECONDS = 180  # still not loaded then: it is stopped
# A sentence takes 5 to 16 seconds to make (measured with a game open).
# Much more means it is stuck, most often because another program filled the graphics card.
OMNIVOICE_SENTENCE_SECONDS = 20
OMNIVOICE_LETTER_SECONDS = 0.2  # on top, for each letter
OMNIVOICE_KEEP_SECONDS = 120  # it stays loaded this long after its last sentence: loading it takes 20 to 30 seconds of hard work
OMNIVOICE_HOLD_SECONDS = 10 * 60  # after it was stuck it is not asked for this long, so not every reply waits for it
ARABIC_HOLD_SECONDS = 5 * 60  # after the program of an Arabic voice stopped or hung, Supertonic reads for this long
# The engines that take memory, by their key in model_memory.MODELS.
ENGINES = {"kokoro": KOKORO, "supertonic": SUPERTONIC, "omnivoice": OMNIVOICE,
           **{model.key: model.prefix for model in voice_models.VOICE_MODELS}}


def kokoro_available() -> bool:
    return (KOKORO_DIR / "model.onnx").is_file()


def supertonic_available() -> bool:
    return all((SUPERTONIC_DIR / file).is_file() for file in SUPERTONIC_FILES)


def is_arabic(text: str) -> bool:
    """Whether a text should be read by an Arabic voice: Arabic, also with English words in it.

    One Arabic name in an English text is not enough: a third of the letters have to be Arabic.
    """
    arabic = len(ARABIC_LETTER.findall(text))
    return arabic > 0 and arabic * 3 >= sum(letter.isalpha() for letter in text)


def reads_arabic(voice: str) -> bool:
    """Whether this voice can read Arabic text."""
    return voice.startswith((SUPERTONIC, "Groq (Arabic): ", *(model.prefix for model in voice_models.VOICE_MODELS if model.arabic))) or (voice.startswith(WINDOWS) and "(ar-" in voice)


def arabic_stand_in(voice: str) -> str:
    """The Supertonic voice that reads Arabic text when another Arabic voice cannot."""
    return SUPERTONIC + ("Voice 6 (female)" if "(female)" in voice else "Voice 1 (male)")


def omnivoice_available() -> bool:
    return OMNIVOICE_PYTHON.is_file() and (OMNIVOICE_DIR / "worker.py").is_file()


def voice_names() -> list[str]:
    """Every voice that can be used on this computer, Kokoro first."""
    names = [KOKORO + name for name in KOKORO_VOICES] if kokoro_available() else []
    names += [model.prefix + name for model in voice_models.installed_models() for name in model.voices()]
    names += [WINDOWS + name for name in windows_voices()]
    if supertonic_available():
        names += [SUPERTONIC + name for name in SUPERTONIC_VOICES]
    if omnivoice_available():
        names += [OMNIVOICE + name for name in OMNIVOICE_VOICES]
    names += [f"{source}: {name}" for source, (_, voices) in groq.VOICE_MODELS.items() for name in voices]
    return names


@functools.cache
def windows_voices() -> dict[str, str]:
    """The voices built into this Windows, as {name shown: Windows' own name}. English ones first."""
    try:
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer

        found = sorted(SpeechSynthesizer.all_voices, key=lambda voice: (not voice.language.startswith("en"), voice.display_name))
        return {f"{voice.display_name.replace('Microsoft ', '')} ({voice.language})": voice.display_name for voice in found}
    except Exception:
        log.exception("could not list the Windows voices")
        return {}


async def _windows_wav(text: str, voice_name: str, speed: float) -> bytes:
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader

    synthesizer = SpeechSynthesizer()
    for voice in SpeechSynthesizer.all_voices:
        if voice.display_name == voice_name:
            synthesizer.voice = voice
            break
    synthesizer.options.speaking_rate = max(0.5, min(6.0, speed))
    stream = await synthesizer.synthesize_text_to_stream_async(text)
    reader = DataReader(stream.get_input_stream_at(0))
    await reader.load_async(stream.size)
    data = bytearray(stream.size)
    reader.read_bytes(data)
    return bytes(data)


def windows_speech(text: str, voice_name: str, speed: float) -> tuple[np.ndarray, int]:
    """One sentence spoken by a Windows voice, as (samples, sample rate)."""
    with wave.open(io.BytesIO(asyncio.run(_windows_wav(text, voice_name, speed)))) as wav:
        frames = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
        if wav.getnchannels() > 1:
            frames = frames.reshape(-1, wav.getnchannels()).mean(axis=1)
        return frames.astype(np.float32) / 32768, wav.getframerate()


SOURCE_NOTES = {
    "Windows": "The voices built into Windows. The fastest and lightest, but they sound the most like a machine.",
    "Kokoro": "Light and fast. Best for everyday use.",
    **{model.source: model.note for model in voice_models.VOICE_MODELS},
    SUPERTONIC_SOURCE: "Arabic voices on this PC, for Arabic with or without English words. Light. "
                       "Made for Arabic in general, not for the Egyptian accent.",
    "OmniVoice": "More natural, but heavy. Takes half a minute or more to load, and each sentence takes 5 to 16 seconds "
                 "to make. Stay ready, below, keeps it loaded.",
    "Groq (English)": "Runs on Groq's servers, so it uses no memory here. Needs the internet and a Groq key. "
                      "The text is sent to Groq. The speed setting does not change it.",
    "Groq (Arabic)": "Saudi Arabic voices on Groq's servers. Uses no memory here. Needs the internet and a Groq key. "
                     "The text is sent to Groq. Costs about twice as much as English. The speed setting does not change it.",
}
# The local model behind each source, see model_memory.MODELS. Windows and Groq have none.
SOURCE_KEYS = {"Kokoro": "kokoro", SUPERTONIC_SOURCE: "supertonic", "OmniVoice": "omnivoice",
               **{model.source: model.key for model in voice_models.VOICE_MODELS}}


def graphics_card() -> tuple[str, float, float] | None:
    """Name, total memory and free memory (GB) of the NVIDIA graphics card, or None without one."""
    card = model_memory.graphics_card()
    return None if card is None else (card[0], card[1] / 1024, card[2] / 1024)


def source_cost(source: str, place: str = "") -> tuple[str, str]:
    """What a source costs on this PC, as (message, level). Level is "ok", "warning" or "problem".

    `place` is where its model runs (model_memory.PLACES); without it, its default place.
    """
    model = model_memory.MODELS.get(SOURCE_KEYS.get(source, ""))
    memory, card_mb = model.needs(place or model.place) if model is not None else (0, 0)
    need = card_mb / 1024
    if source in groq.VOICE_MODELS:
        return "Cost on this PC: none. Nothing is loaded here.", "ok"
    if not need:
        return "Cost on this PC: low. It runs on the processor" + (f" and takes about {memory} MB of memory." if memory else "."), "ok"
    card = graphics_card()
    if card is None:
        return f"Cost on this PC: it needs a graphics card with {need:.1f} GB of memory, and none was found. It will not work well.", "problem"
    name, total, free = card
    have = f"Your {name} has {total:.1f} GB, with {free:.1f} GB free right now."
    if total < need:
        return f"Too heavy for this PC: it needs {need:.1f} GB of graphics memory. {have} It will be very slow.", "problem"
    if free < need:
        return (f"It needs {need:.1f} GB of graphics memory. {have} If it is not loaded yet, close other programs that use "
                "the graphics card first, or "
                f"{'it runs on the processor' if model_memory.PROCESSOR in model.places else 'another voice speaks'} instead."), "warning"
    return f"Cost on this PC: it uses {need:.1f} GB of graphics memory. {have}", "ok"


def voice_sources() -> list[str]:
    """The voice sources that are installed."""
    installed = (("Kokoro", kokoro_available()), *((model.source, model.available()) for model in voice_models.VOICE_MODELS),
                 ("Windows", bool(windows_voices())), (SUPERTONIC_SOURCE, supertonic_available()), ("OmniVoice", omnivoice_available()),
                 *((source, True) for source in groq.VOICE_MODELS))
    return [source for source, ok in installed if ok]


def voices_of(source: str) -> list[str]:
    if source in groq.VOICE_MODELS:
        return list(groq.VOICE_MODELS[source][1])
    for model in voice_models.VOICE_MODELS:
        if model.source == source:
            return list(model.voices())
    return list({"OmniVoice": OMNIVOICE_VOICES, SUPERTONIC_SOURCE: SUPERTONIC_VOICES, "Windows": windows_voices()}.get(source, KOKORO_VOICES))


def current_name(voice: str) -> str:
    """A voice name saved before there were two Groq voice models still works."""
    return "Groq (English): " + voice[len("Groq: "):] if voice.startswith("Groq: ") else voice


def split_voice(full: str) -> tuple[str, str]:
    """'Kokoro: Bella (American, female)' -> ('Kokoro', 'Bella (American, female)')."""
    source, _, name = full.partition(": ")
    return source, name


def join_voice(source: str, name: str) -> str:
    return f"{source}: {name}"


def is_groq_voice(voice: str) -> bool:
    source, name = split_voice(voice)
    return source in groq.VOICE_MODELS and name in groq.VOICE_MODELS[source][1]


def installed(voice: str) -> bool:
    """Whether `voice` can be made on this computer at all: its engine is here, or for Groq a key is saved."""
    if is_groq_voice(voice):
        return groq.has_key()
    if voice_models.model_of(voice) is not None:
        return True
    if voice.startswith(KOKORO):
        return voice[len(KOKORO):] in KOKORO_VOICES and kokoro_available()
    if voice.startswith(SUPERTONIC):
        return voice[len(SUPERTONIC):] in SUPERTONIC_VOICES and supertonic_available()
    if voice.startswith(WINDOWS):
        return voice[len(WINDOWS):] in windows_voices()
    if voice.startswith(OMNIVOICE):
        return voice[len(OMNIVOICE):] in OMNIVOICE_VOICES and omnivoice_available()
    return False


def chain_voices() -> list[str]:
    """The voices a fallback list may hold: every voice that can be used on this computer."""
    return [voice for voice in voice_names() if installed(voice)]


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_END.split(text) if part.strip()]


def join_sentences(sentences: list[str], first: int = GROQ_FIRST_PIECE, most: int = groq.MOST_LETTERS) -> list[str]:
    """Joins sentences into pieces of at most `most` letters, the first of at most `first`.

    A sentence longer than the limit stays a piece of its own; Groq's `speak` cuts it.
    """
    pieces: list[str] = []
    for sentence in sentences:
        if pieces and len(pieces[-1]) + 1 + len(sentence) <= (first if len(pieces) == 1 else most):
            pieces[-1] += " " + sentence
        else:
            pieces.append(sentence)
    return pieces


class StillLoading(RuntimeError):
    """The engine is not ready yet, and goes on loading."""


class OmniVoiceWorker:
    """Owns the helper process. Sentences come from one thread at a time; loading ahead may come from any."""

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()
        self._ready = threading.Event()  # set when the helper is loaded, and also when it ended while loading
        self._started = 0.0
        self._starting = threading.Lock()
        self._next_id = 0
        self._folder = Path(tempfile.mkdtemp(prefix="voice-hub-omnivoice-"))
        self.make_room: Callable[[], None] = lambda: None  # called before the helper starts; raises when it does not fit
        self.on_change: Callable[[], None] = lambda: None  # called when it is loaded, or ended

    @property
    def running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    @property
    def loaded(self) -> bool:
        return self.running and self._ready.is_set()

    @property
    def loading(self) -> bool:
        return self.running and not self._ready.is_set()

    def begin(self) -> None:
        """Starts the helper and returns at once. It loads by itself."""
        with self._starting:
            if self.running:
                return
            self.make_room()
            log.info("starting the OmniVoice helper (this takes a while the first time)")
            self._answers, self._ready = queue.Queue(), threading.Event()
            self._started = time.monotonic()
            with open(Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "voice-hub" / "omnivoice.log", "a", encoding="utf-8") as log_file:
                process = self._process = subprocess.Popen(
                    [str(OMNIVOICE_PYTHON), str(OMNIVOICE_DIR / "worker.py")],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_file,
                    text=True, encoding="utf-8", bufsize=1, cwd=str(OMNIVOICE_DIR),
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            threading.Thread(target=self._read, args=(process, self._answers, self._ready), daemon=True).start()
            timer = threading.Timer(OMNIVOICE_START_SECONDS, self._give_up, (process, self._ready))
            timer.daemon = True
            timer.start()

    def _give_up(self, process: subprocess.Popen, ready: threading.Event) -> None:
        if not ready.is_set() and process.poll() is None:
            log.warning("the OmniVoice helper did not load in %d s: stopping it", OMNIVOICE_START_SECONDS)
            process.kill()

    def _read(self, process: subprocess.Popen, answers: queue.Queue, ready: threading.Event) -> None:
        for line in process.stdout:
            if not line.startswith("@@"):
                continue
            answer = json.loads(line[2:])
            if answer.get("ready"):
                log.info("OmniVoice helper ready after %.0f s", time.monotonic() - self._started)
                ready.set()
                self.on_change()
            else:
                answers.put(answer)
        process.wait()
        answers.put({"closed": True})
        ready.set()
        self.on_change()

    def make(self, text: str, voice: str, instruct: str, speed: float) -> tuple[np.ndarray, int]:
        """Turns `text` into sound. Raises `StillLoading` when loading takes too long to wait for."""
        self.begin()
        process, answers = self._process, self._answers
        if not self._ready.wait(max(0.0, self._started + OMNIVOICE_WAIT_SECONDS - time.monotonic())):
            raise StillLoading("OmniVoice is still loading")
        if process is None or process.poll() is not None:
            raise RuntimeError("the OmniVoice helper stopped while loading, see omnivoice.log")
        self._next_id += 1
        out = self._folder / f"{self._next_id}.npy"
        request = {"id": self._next_id, "text": text, "voice": voice, "instruct": instruct, "speed": speed, "out": str(out)}
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        seconds = OMNIVOICE_SENTENCE_SECONDS + OMNIVOICE_LETTER_SECONDS * len(text)
        try:
            answer = answers.get(timeout=seconds)
        except queue.Empty:
            self.close()
            raise TimeoutError(f"OmniVoice did not finish a sentence in {seconds:.0f} seconds") from None
        if answer.get("id") != self._next_id or "error" in answer:
            raise RuntimeError(f"OmniVoice could not make the sentence: {answer}")
        samples = np.load(out)
        out.unlink(missing_ok=True)
        return samples, int(answer["rate"])

    def close(self) -> None:
        """Stops the helper, which frees the graphics card's memory."""
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            log.info("stopping the OmniVoice helper")
            process.kill()


@dataclass
class Part:
    """A piece of a sentence that plays while the rest is still being made."""

    samples: np.ndarray
    rate: int
    level: np.ndarray  # from `strength`, of the sentence around it


class _Sink:
    """Takes the pieces of the sentence being made for one reply, and hands them to playback at once."""

    def __init__(self, speech: _Speech) -> None:
        self._speech = speech
        self.used = False

    @property
    def open(self) -> bool:
        return not self._speech.cancelled.is_set()

    def put(self, sound: np.ndarray, start: int, end: int) -> None:
        self.used = True
        first = max(0, start - voice_models.AROUND)
        level = strength(sound[first:end + voice_models.AROUND], voice_models.RATE)[start - first:end - first]
        self._speech.audio.put(Part(sound[start:end], voice_models.RATE, level))


@dataclass(eq=False)
class _Reply:
    """A reply that arrives in pieces, because it is spoken while it is being written."""

    text: str = ""  # all pieces so far
    voice: str = ""  # the voice that reads it, once the first piece is made
    at: float = 0.0
    stopped: bool = False  # the owner heard enough: what still comes of it is not spoken


@dataclass
class _Place:
    """Stands before a sound: its sentences, and where they are in the whole reply."""

    sentences: list[str]
    start: int

    def parts(self, samples: int) -> list[tuple[int, int, str]]:
        """When each sentence begins, as (sample, place in the reply, sentence). For a sound of several sentences, as Groq
        makes them, the time is shared out by their letters."""
        made, at, whole = [], 0, len(" ".join(self.sentences)) or 1
        for sentence in self.sentences:
            made.append((samples * at // whole, self.start + at, sentence))
            at += len(sentence) + 1
        return made


@dataclass(eq=False)
class _Speech:
    sentences: list[str]
    voice: str
    speed: float
    speech_id: str = ""
    about: dict = field(default_factory=dict)  # which task this is about, for the window
    reply: _Reply | None = None  # the reply this is a piece of
    offset: int = 0  # letters of that reply before this piece
    aloud: bool = False  # heard also while the voice is muted, because the owner asked for it
    # A number stands before the sound of a voice: how many times stronger it plays, see `Evenness`.
    audio: queue.Queue[tuple[np.ndarray, int] | Part | _Place | float | None] = field(default_factory=queue.Queue)
    cancelled: threading.Event = field(default_factory=threading.Event)
    synthesis_failed: bool = False


CEILING = 0.95  # the strongest the voice may get; above 1.0 the speaker would crackle
LEVEL_BLOCK = 0.005  # seconds; how finely the strength of the voice is followed


def strength(samples: np.ndarray, rate: int) -> np.ndarray:
    """How strong the sound is around each sample: a smooth line over its peaks."""
    if len(samples) == 0:
        return np.zeros(0, dtype=np.float32)
    block = max(1, int(rate * LEVEL_BLOCK))
    count = -(-len(samples) // block)
    padded = np.zeros(count * block, dtype=np.float32)
    padded[: len(samples)] = np.abs(samples)
    peaks = padded.reshape(count, block).max(axis=1)
    # Each block also looks at its two neighbours on both sides, so a rise is met in time.
    wide = np.pad(peaks, 2, mode="edge")
    peaks = np.max([wide[shift : shift + count] for shift in range(5)], axis=0)
    centres = np.arange(count) * block + block / 2
    return np.interp(np.arange(len(samples)), centres, peaks).astype(np.float32)


def louder(samples: np.ndarray, level: np.ndarray, times: float) -> np.ndarray:
    """Makes sound up to `times` as strong without ever passing the ceiling.

    Quiet parts get the whole boost. Parts that are already strong get only as much as fits,
    so the shape of the voice is kept and nothing crackles. `level` comes from `strength`.
    """
    if times == 1.0:
        return samples
    gain = np.minimum(times, CEILING / np.maximum(level, 1e-4))
    return np.clip(samples * gain, -1.0, 1.0).astype(np.float32)


EVEN = 0.115  # how strong every voice speaks at 100%, on average over its words: about -20 LUFS
EVEN_LEAST, EVEN_MOST = 0.6, 2.5  # no voice is changed more than this
LEARN_SECONDS, LEARN_ENOUGH = 0.8, 60.0  # sound shorter than this says too little; more than this adds nothing


class Evenness:
    """Makes all voices about equally loud. By themselves they differ by 7 dB (measured on 25 December 2026), more than
    twice as strong. How strong a voice speaks is learned from the sentences it makes; the loudness setting comes on top."""

    def __init__(self) -> None:
        self._known: dict[str, tuple[float, float]] = {}  # voice: the power of its words, and from how many seconds

    def learn(self, voice: str, samples: np.ndarray, rate: int) -> None:
        block = max(1, int(rate * 0.05))
        count = len(samples) // block
        if count == 0:
            return
        power = np.mean(np.square(samples[: count * block].reshape(count, block), dtype=np.float64), axis=1)
        words = power[power > 0.1 * power.mean()]  # the pauses do not count
        seconds = len(words) * 0.05
        if seconds < LEARN_SECONDS or not words.mean() > 1e-6:
            return
        known, so_far = self._known.get(voice, (0.0, 0.0))
        self._known[voice] = (known * so_far + float(words.mean()) * seconds) / (so_far + seconds), min(LEARN_ENOUGH, so_far + seconds)

    def times(self, voice: str) -> float:
        """How many times stronger this voice must play. A new one of voice_models is quiet, and plays before it is known."""
        if voice not in self._known:
            return 1.4 if voice_models.model_of(voice) is not None else 1.0
        return min(EVEN_MOST, max(EVEN_LEAST, EVEN / math.sqrt(self._known[voice][0])))


class Speaker:
    memory: ModelMemory | None = None  # how long each engine stays loaded; without it all are on "automatic"
    ready: ReadyPhrases | None = None
    _voice, _speed = DEFAULT_VOICE, 1.0
    _asked = ""  # the voice the text being made now was meant for, also while a fallback speaks
    _closed = False
    _omnivoice_rest: threading.Timer | None = None  # runs out when nobody asked for OmniVoice for a while
    _omnivoice_until = 0.0  # time.monotonic() before which OmniVoice is not asked, because it was stuck
    _at_work = 0  # texts being made right now
    _now: _Speech | None = None
    _small: dict[str, voice_models.Phonon | voice_models.Pocket] = {}  # the loaded ones of voice_models, by key
    _resting: dict[str, float] = {}  # those that stopped or hung: time.monotonic() before which they are not asked
    _sink: _Sink | None = None  # where the sentence being made now may be played from already

    def __init__(self, hub: EventHub | None = None) -> None:
        self.voice = DEFAULT_VOICE
        self.speed = 1.0
        self.loudness = 1.0  # 1.0 is the level all voices are brought to (`Evenness`), which is quiet next to music
        self.evenness = Evenness()
        # Voice off: speech still plays, at volume 0, so switching it back on is heard at once.
        # Read for every small piece, and `loudness` is left as it is for when it comes back.
        self.muted = False
        self.fallback = True  # a voice that cannot be used hands over to the next one of `chain`
        # "speak": out loud. "show": no sound, the text goes to `on_text` (for meetings). "both".
        self.output = "speak"
        # Called with the whole text when it should be shown, and what it is about: {"task", "mood", "message_id"}.
        self.on_text = lambda text, about, silent: None
        self.about: dict = {}  # the same, of the reply that is spoken now
        self.level = 0.0  # how strong the voice is right now, 0 to 1, also while it plays at volume 0
        self.speaking = False
        self._now: _Speech | None = None  # what is played now
        self.on_talking = lambda talking: None  # called when sound starts and when it ends
        # Called when a sentence begins to sound, with what the reply is about and where its words are in the shown text.
        # Without a listener no places are kept, and no "speaking.sentence" is sent.
        self.on_place: Callable[[dict, int, int, str], None] | None = None
        # Called when a text is through, with what it was about and "completed", "failed" or "interrupted"; and when everything was stopped.
        self.on_done: Callable[[dict, str], None] | None = None
        self.on_stopped: Callable[[], None] | None = None
        self._hub = hub if hub is not None else EventHub()
        # The Arabic voice that reads Arabic texts by itself, whatever voice is chosen. Empty: off.
        self.arabic_voice = ""
        self._kokoro: sherpa_onnx.OfflineTts | None = None
        self._supertonic: sherpa_onnx.OfflineTts | None = None
        self._omnivoice = OmniVoiceWorker()
        self._small = {}
        self._resting = {}
        self._paces: dict[str, float] = {}  # how fast each of them made its last sentence, in seconds of sound a second
        self._texts: queue.Queue[_Speech] = queue.Queue()
        self._sounds: queue.Queue[_Speech] = queue.Queue()
        self._pending: set[_Speech] = set()
        self._replies: dict[str, _Reply] = {}  # the ones that come in pieces, by the name their program gave them
        self.ready = ReadyPhrases(self)
        self._lock = threading.Lock()
        self._engine = threading.Lock()  # one sentence is made at a time, whoever asks
        self._stream: sd.OutputStream | None = None  # the speaker that is open now
        self._stream_rate = 0
        self._groq_until = 0.0  # time.monotonic() before which Groq is not asked
        self.chain: list[str] = list(DEFAULT_VOICE_CHAIN)  # fallbacks, in order (settings: voice_chain)
        self.last_voice = ""  # the voice that made the last piece
        self._told_voice = ""
        self.on_voice = lambda voice: None  # called when the voice in use changes
        self._output = threading.Lock()  # held for every touch of the output stream
        threading.Thread(target=self._make, name="speaker-make", daemon=True).start()
        threading.Thread(target=self._play, name="speaker-play", daemon=True).start()

    @property
    def voice(self) -> str:
        return self._voice

    @voice.setter
    def voice(self, name: str) -> None:
        self._voice = name
        self._look_at_phrases()

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, times: float) -> None:
        self._speed = times
        self._look_at_phrases()

    def _look_at_phrases(self) -> None:
        if self.ready is not None:
            self.ready.look()

    @property
    def busy(self) -> bool:
        """Talking, or about to: a reply is being made or played."""
        return bool(self._pending)

    @property
    def heard(self) -> bool:
        """Whether what is played now has a sound: the voice is not muted, or the owner asked to hear this reply."""
        now = self._now
        return not self.muted or (now is not None and now.aloud)

    @property
    def coming(self) -> bool:
        """A reply that is heard is being made or played, or waits in the queue."""
        with self._lock:
            return any((speech.aloud or not self.muted) and not speech.about.get("reading") for speech in self._pending)

    @property
    def replying(self) -> bool:
        """The same also for one that nobody hears. The sentences of a document that is read aloud (read_aloud.py) are no reply."""
        with self._lock:
            return any(not speech.about.get("reading") for speech in self._pending)

    def hush(self) -> None:
        """The owner muted the voice: that counts for a reply they had asked to hear too."""
        with self._lock:
            for speech in self._pending:
                speech.aloud = False

    @property
    def making(self) -> bool:
        """Some text is being turned into sound, also one that is not played."""
        return self._at_work > 0

    @property
    def available(self) -> bool:
        return bool(voice_names())

    def say(
        self, text: str, interrupt: bool = False, *,
        voice: str | None = None, speed: float | None = None, speech_id: str | None = None, about: dict | None = None,
        reply: str = "", show_only: bool = False, aloud: bool = False,
    ) -> int:
        """Queues `text` for speaking. With `interrupt`, cuts off what is being said now.

        `reply` is the name of the reply this text is the next piece of: it is shown together with the pieces before
        it, in the same voice, and is not spoken when that reply was stopped.
        `show_only`: this text is shown without a sound, whatever the owner chose for replies.
        `aloud`: this text is heard, also while replies are text only (then it is shown too) or the voice is muted.

        Returns the number of sentences queued.
        """
        sentences = split_sentences(text)
        output = "show" if show_only else "both" if aloud and self.output == "show" else self.output
        if interrupt:
            self.stop()
        with self._lock:
            whole = self._add_piece(reply, text) if reply and sentences else None
        if whole is not None and whole.stopped:
            return 0
        shown = " ".join(split_sentences(whole.text) if whole is not None else sentences)
        if sentences and output in ("show", "both"):
            try:
                self.on_text(shown, about or {}, output == "show")
            except Exception:
                log.exception("could not show the text")
        if output == "show":
            # Nothing is played. Listeners still hear "started" and "finished", marked as shown.
            if sentences:
                fields = {"speech_id": speech_id if speech_id is not None else uuid4().hex,
                          "voice": self.voice if voice is None else voice, "shown": True}
                self._hub.publish("speaking.started", **fields)
                self._hub.publish("speaking.finished", status="completed", **fields)
            return len(sentences)
        with self._lock:
            if whole is not None and whole.stopped:
                return 0  # a moment ago
            if sentences:
                speech = _Speech(
                    sentences,
                    self.voice if voice is None else voice,
                    self.speed if speed is None else speed,
                    speech_id if speech_id is not None else uuid4().hex,
                    about or {},
                    whole,
                    len(shown) - len(" ".join(sentences)),
                    aloud,
                )
                self._pending.add(speech)
                self._texts.put(speech)
                self._sounds.put(speech)
        return len(sentences)

    def _add_piece(self, name: str, text: str) -> _Reply:
        """The reply called `name` with one more piece. Call with `_lock` held."""
        now = time.monotonic()
        self._replies = dict([(known, reply) for known, reply in self._replies.items()
                              if known == name or now - reply.at < REPLY_KEPT_SECONDS][-MOST_REPLIES:])
        reply = self._replies.setdefault(name, _Reply())
        reply.at = now
        if not reply.stopped:
            reply.text = f"{reply.text} {text.strip()}".strip()
        return reply

    def so_far(self, reply: str) -> str:
        """The text of a reply that comes in pieces, as far as it is here. Empty for a stopped or unknown one."""
        known = self._replies.get(reply)
        return "" if known is None or known.stopped else known.text

    def stop(self, tell: bool = True) -> None:
        """Stops speaking at once and forgets everything that was still waiting. `tell`: also `on_stopped`."""
        with self._lock:
            self._stop_locked()
        if tell and self.on_stopped is not None:
            try:
                self.on_stopped()
            except Exception:
                log.exception("the listener for a stopped voice failed")

    def _stop_locked(self) -> None:
        for reply in self._replies.values():
            reply.stopped = True
        for speech in self._pending:
            speech.cancelled.set()
            speech.audio.put(None)  # wake playback if it is waiting for a sentence
        self._pending.clear()
        for waiting in (self._texts, self._sounds):
            while True:
                try:
                    waiting.get_nowait()
                except queue.Empty:
                    break

    def _tell(self, talking: bool) -> None:
        try:
            self.on_talking(talking)
        except Exception:
            log.exception("the listener for talking failed")

    def _tell_place(self, speech: _Speech, start: int, sentence: str) -> None:
        """A sentence begins to sound. Not told while the voice is off: nobody hears it."""
        if (self.muted and not speech.aloud) or self.on_place is None:
            return
        self._hub.publish("speaking.sentence", speech_id=speech.speech_id, message_id=speech.about.get("message_id", ""),
                          text=sentence, start=start, end=start + len(sentence))
        try:
            self.on_place(speech.about, start, start + len(sentence), sentence)
        except Exception:
            log.exception("the listener for the place in the text failed")

    def swap_output(self, reload) -> None:
        """The speakers changed: close the old one, run `reload`, and go on with the new default.

        Speech that is playing continues on the new speaker from where it was.
        """
        if not self._output.acquire(timeout=3):
            # The old speaker is stuck in a write. Reloading under it could crash, so leave it.
            log.warning("the old speaker did not let go: the sound devices were not reloaded")
            return
        try:
            self._close_output()
            reload()
        finally:
            self._output.release()

    def _close_output(self, wait: bool = False) -> None:
        """Call with `_output` held."""
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            if wait:
                stream.stop()  # lets the device play the samples it still holds
            else:
                stream.abort()
            stream.close()
        except Exception:
            log.exception("could not close speech output")

    def _write(self, samples: np.ndarray, rate: int) -> None:
        """Plays one small piece on the speaker that works now. Raises when none takes it."""
        for attempt in range(OUTPUT_TRIES):
            with self._output:
                try:
                    if self._stream is not None and rate != self._stream_rate:
                        self._close_output(wait=True)
                    if self._stream is None:
                        stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                        stream.start()
                        self._stream, self._stream_rate = stream, rate
                    self._stream.write(samples)
                    return
                except Exception:
                    # Most likely the speaker was pulled out. Windows tells the app, the app
                    # reloads the devices, and the next try opens the new default speaker.
                    self._close_output()
                    if attempt == OUTPUT_TRIES - 1:
                        raise
            time.sleep(0.5)

    def render(self, text: str, voice: str | None = None, speed: float | None = None) -> tuple[np.ndarray, int]:
        """Turns a whole text into one sound without playing it. Returns (samples, sample rate)."""
        asked = voice if voice in voice_names() else self.voice
        voice = self._reader(text, asked)
        speed = self.speed if speed is None else speed
        parts: list[np.ndarray] = []
        rate = 24000
        with self._working():
            for sentence in split_sentences(text):
                with self._engine:
                    self._asked = asked
                    made = self._make_one(sentence, voice, speed)
                if made is not None and len(made[0]):
                    parts.append(made[0])
                    rate = made[1]
                    parts.append(np.zeros(int(rate * 0.18), dtype=np.float32))  # a short breath between sentences
        if not parts:
            raise ValueError("there is no text to speak")
        return np.concatenate(parts[:-1]), rate

    def warm_up(self) -> None:
        """Loads the selected voice's engine ahead of time, so the first reply is not slow."""
        self._texts.put(_Speech([""], self.voice, 1.0))
        self.warm_up_arabic()

    def warm_up_arabic(self) -> None:
        """Starts the voice for Arabic text too, when it is one that loads by itself while other voices speak."""
        model = voice_models.model_of(self.arabic_voice)
        if model is not None and model.arabic and installed(self.arabic_voice):
            threading.Thread(target=self._load_ahead, args=(lambda: self._load_small(model),), name="arabic-voice", daemon=True).start()

    def close(self) -> None:
        self.stop()
        with self._lock:
            self._closed = True
            if self._omnivoice_rest is not None:
                self._omnivoice_rest.cancel()
        self._omnivoice.close()
        for engine in list(self._small.values()):
            engine.close()

    # ---- what is in memory ----

    def keep_in(self, memory: ModelMemory) -> None:
        """From now on `memory` decides how long the engines stay loaded."""
        self.memory = memory
        self._omnivoice.make_room = lambda: memory.make_room("omnivoice")
        self._omnivoice.on_change = memory.changed
        if kokoro_available():
            memory.register("kokoro", Holder(lambda: self._load_ahead(self._load_kokoro), lambda: self._free(self._drop_kokoro),
                                             lambda: self._kokoro is not None))
        if supertonic_available():
            memory.register("supertonic", Holder(lambda: self._load_ahead(self._load_supertonic),
                                                 lambda: self._free(self._drop_supertonic), lambda: self._supertonic is not None))
        for model in voice_models.installed_models():
            memory.register(model.key, Holder(lambda model=model: self._load_ahead(lambda: self._load_small(model)),
                                              lambda key=model.key: self._free(lambda: self._drop_small(key)),
                                              lambda key=model.key: self._small_loaded(key)))
        if omnivoice_available():
            memory.register("omnivoice", Holder(self._begin_omnivoice, lambda: self._free(self._omnivoice.close),
                                                lambda: self._omnivoice.loaded, lambda: self._omnivoice.loading))

    def chosen_engines(self) -> set[str]:
        """The engine of the chosen voice, and of the voice that was asked for last."""
        return {key for key, prefix in ENGINES.items() if self.voice.startswith(prefix) or self._asked.startswith(prefix)}

    def _load_ahead(self, load: Callable[[], object]) -> bool:
        with self._engine:
            load()
        return True

    def _begin_omnivoice(self) -> bool:
        self.try_omnivoice()
        self._omnivoice.begin()
        return True

    def _rest_omnivoice(self) -> None:
        """Lets OmniVoice go, and with it the memory of the graphics card, when nobody asks for it for a while from now on. Not the
        voice the owner chose, and not one they keep loaded."""
        with self._lock:
            if self._omnivoice_rest is not None:
                self._omnivoice_rest.cancel()
            if self._closed:
                return
            timer = self._omnivoice_rest = threading.Timer(OMNIVOICE_KEEP_SECONDS, self._omnivoice_unused)
            timer.daemon = True
            timer.start()

    def _omnivoice_unused(self) -> None:
        with self._lock:
            if self._closed or self._omnivoice_rest not in (None, threading.current_thread()):
                return  # it was asked for in this very moment, and has a new timer
            self._omnivoice_rest = None
        if not self._omnivoice.running or not self._automatic("omnivoice") or self.voice.startswith(OMNIVOICE):
            return

        def drop() -> None:
            with self._lock:
                if self._omnivoice_rest is not None:
                    return  # used once more meanwhile
            self._omnivoice.close()

        if not self._free(drop):
            self._rest_omnivoice()  # a text is being made

    def try_omnivoice(self) -> None:
        """The owner chose or loaded OmniVoice: ask it again, also when it was stuck a moment ago."""
        self._omnivoice_until = 0.0

    def _free(self, drop: Callable[[], None]) -> bool:
        """Unloads an engine, unless a text is being made."""
        if self._at_work or not self._texts.empty() or not self._engine.acquire(blocking=False):
            return False
        try:
            drop()
        finally:
            self._engine.release()
        return True

    @contextlib.contextmanager
    def _working(self):
        with self._lock:
            self._at_work += 1
        try:
            yield
        finally:
            with self._lock:
                self._at_work -= 1

    def _loading(self, key: str):
        return self.memory.loading(key) if self.memory is not None else contextlib.nullcontext()

    def _was_used(self, key: str) -> None:
        if self.memory is not None:
            self.memory.used(key)

    def _automatic(self, key: str) -> bool:
        """Whether an engine makes room for the next voice by itself, as opposed to a time the owner chose."""
        return self.memory is None or self.memory.keep(key) == model_memory.AUTO

    # ---- making thread ----

    def _load_on(self, key: str, load: Callable[[str], object]) -> object:
        """Loads a model with `load(place)`, on the processor or the graphics card as the owner chose."""
        return load(PROCESSOR) if self.memory is None else self.memory.load_on(key, load)

    def _generate(self, key: str, load: Callable[[], sherpa_onnx.OfflineTts], drop: Callable[[], None],
                  make: Callable[[sherpa_onnx.OfflineTts], sherpa_onnx.GeneratedAudio]) -> tuple[np.ndarray, int]:
        """One sentence from a model of the speech library. When the graphics card fails, the processor makes it."""
        try:
            audio = make(load())
        except Exception:
            if self.memory is None or not self.memory.card_failed(key):
                raise
            log.exception("%s failed on the graphics card: going on with the processor", key)
            drop()
            audio = make(load())
        self._was_used(key)
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate

    def _load_kokoro(self) -> sherpa_onnx.OfflineTts:
        if self._kokoro is None:
            config = lambda place: sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(KOKORO_DIR / "model.onnx"),
                        voices=str(KOKORO_DIR / "voices.bin"),
                        tokens=str(KOKORO_DIR / "tokens.txt"),
                        data_dir=str(KOKORO_DIR / "espeak-ng-data"),
                        dict_dir=str(KOKORO_DIR / "dict"),
                        lexicon=f"{KOKORO_DIR / 'lexicon-us-en.txt'},{KOKORO_DIR / 'lexicon-zh.txt'}",
                    ),
                    num_threads=4,
                    provider=provider(place),
                )
            )

            def load(place: str) -> sherpa_onnx.OfflineTts:
                kokoro = sherpa_onnx.OfflineTts(config(place))
                kokoro.generate("Ready.", sid=3, speed=1.0)  # the first run is slow; do it now
                return kokoro

            with self._loading("kokoro"):
                self._kokoro = self._load_on("kokoro", load)
            log.info("Kokoro voice model loaded")
        return self._kokoro

    def _unload_kokoro(self) -> None:
        """Frees Kokoro's memory while another source speaks. It loads again when it is picked."""
        if self._automatic("kokoro"):
            self._drop_kokoro()

    def _drop_kokoro(self) -> None:
        if self._kokoro is not None:
            self._kokoro = None
            log.info("Kokoro voice model unloaded")
            if self.memory is not None:
                self.memory.changed()

    def _load_supertonic(self) -> sherpa_onnx.OfflineTts:
        if self._supertonic is None:
            files = dict(zip(("duration_predictor", "text_encoder", "vector_estimator", "vocoder", "tts_json",
                              "unicode_indexer", "voice_style"), (str(SUPERTONIC_DIR / file) for file in SUPERTONIC_FILES)))
            with self._loading("supertonic"):
                self._supertonic = self._load_on("supertonic", lambda place: sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(**files),
                                                            num_threads=4, provider=provider(place)))))
            log.info("Supertonic voice model loaded")
        return self._supertonic

    def _unload_supertonic(self) -> None:
        if self._automatic("supertonic"):
            self._drop_supertonic()

    def _drop_supertonic(self) -> None:
        if self._supertonic is not None:
            self._supertonic = None
            log.info("Supertonic voice model unloaded")
            if self.memory is not None:
                self.memory.changed()

    def _small_loaded(self, key: str) -> bool:
        engine = self._small.get(key)
        return engine is not None and engine.running

    def _load_small(self, model: voice_models.VoiceModel) -> voice_models.Phonon | voice_models.Pocket | voice_models.tinyvoca.TinyVoca:
        """Phonon, a size of Pocket TTS, or Tiny Voca."""
        if not self._small_loaded(model.key):
            with self._loading(model.key):
                self._small[model.key] = model.start()
            log.info("%s voice model loaded", model.source)
        return self._small[model.key]

    def _unload_small(self, but: str = "") -> None:
        """Frees the ones on "automatic" when another voice speaks. Not the one of the chosen voice, nor of the voice for
        Arabic text: they speak again soon."""
        for model in voice_models.VOICE_MODELS:
            if (model.key != but and self._automatic(model.key) and not self.voice.startswith(model.prefix)
                    and not self.arabic_voice.startswith(model.prefix)):
                self._drop_small(model.key)

    def _drop_small(self, key: str) -> None:
        if key in self._small:
            self._small.pop(key).close()
            log.info("%s was unloaded", key)
            if self.memory is not None:
                self.memory.changed()

    def _make_small(self, sentence: str, model: voice_models.VoiceModel, name: str, speed: float) -> tuple[np.ndarray, int]:
        """One sentence with a voice of voice_models. With a `_sink`, it plays from there while it is being made."""
        sink = self._sink
        pieces = voice_models.Pieces(len(sentence), self._paces.get(model.key, 3.0))
        making = self._load_small(model).stream(sentence, model.voices()[name], speed)
        try:
            with contextlib.closing(making):
                for part in making:
                    ready = pieces.add(part)
                    if sink is not None:
                        if not sink.open:
                            break
                        if ready is not None:
                            sink.put(*ready)
        except voice_models.tinyvoca.CannotSay:
            raise  # only this text
        except Exception:
            self._drop_small(model.key)  # it starts afresh the next time
            if model.arabic:
                self._resting[model.key] = time.monotonic() + ARABIC_HOLD_SECONDS
            raise
        self._paces[model.key] = pieces.pace
        ready = pieces.end()
        if sink is not None and sink.open and ready is not None:
            sink.put(*ready)
        self._was_used(model.key)
        return pieces.sound, voice_models.RATE

    def _reader(self, text: str, voice: str) -> str:
        """The voice that reads `text`: `voice`, or the Arabic voice for Arabic text when that is switched on."""
        if self.arabic_voice and is_arabic(text) and not reads_arabic(voice):
            return next(filter(self._usable, (self.arabic_voice, arabic_stand_in(self.arabic_voice))), voice)
        return voice

    def _make_with(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """Turns one sentence into sound with exactly `voice`. Raises when it cannot. An empty sentence only loads the engine."""
        if voice.startswith(OMNIVOICE) and voice[len(OMNIVOICE):] in OMNIVOICE_VOICES and omnivoice_available():
            name, instruct = OMNIVOICE_VOICES[voice[len(OMNIVOICE):]]
            if not sentence:
                self._omnivoice.begin()  # it loads by itself, and other voices can speak meanwhile
                return None
            try:
                made = self._omnivoice.make(sentence, name, instruct, speed)
            finally:
                self._rest_omnivoice()
            self._was_used("omnivoice")
            self._unload_kokoro()  # only once OmniVoice works, so a fallback is ready while it does not
            self._unload_supertonic()
            self._unload_small()
            return made
        # OmniVoice is not needed for the other sources. A program that makes a narration with it asks sentence by sentence, and
        # the owner's replies come in between, so it goes only when nobody asked for it for a while.
        if self._omnivoice_rest is None and self._omnivoice.running:
            self._rest_omnivoice()
        small = voice_models.model_of(voice)
        if small is not None:
            # Kokoro stays: it is the usual voice, and the fallback.
            self._unload_small(but=small.key)
            if not self.arabic_voice.startswith(SUPERTONIC):
                self._unload_supertonic()
            if not sentence:
                self._load_small(small)
                return None
            return self._make_small(sentence, small, voice[len(small.prefix):], speed)
        if voice.startswith(SUPERTONIC) and voice[len(SUPERTONIC):] in SUPERTONIC_VOICES and supertonic_available():
            self._load_supertonic()
            self._unload_small()
            if not self.voice.startswith(KOKORO):
                self._unload_kokoro()  # with a Kokoro voice chosen, only this Arabic text is read here
            return self._make_supertonic(sentence, voice, speed) if sentence else None
        if not self.arabic_voice.startswith(SUPERTONIC):
            self._unload_supertonic()  # otherwise it stays ready for the next Arabic text
        if is_groq_voice(voice):
            if not sentence:
                return None
            source, name = split_voice(voice)
            made = groq.speak(sentence, source, name)
            self._unload_kokoro()  # only once Groq works; while it fails, Kokoro stays ready for a fallback
            self._unload_small()
            return made
        if voice.startswith(WINDOWS) and voice[len(WINDOWS):] in windows_voices():
            self._unload_kokoro()
            self._unload_small()
            return windows_speech(sentence, windows_voices()[voice[len(WINDOWS):]], speed) if sentence else None
        self._load_kokoro()
        self._unload_small()
        return self._make_kokoro(sentence, voice, speed) if sentence else None

    def _make_supertonic(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        wanted = sherpa_onnx.GenerationConfig()
        wanted.sid = SUPERTONIC_VOICES[voice[len(SUPERTONIC):]]
        wanted.speed = speed
        wanted.num_steps = SUPERTONIC_STEPS
        arabic = bool(ARABIC_LETTER.search(sentence))
        wanted.extra = {"lang": "ar" if arabic else "en"}  # `extra["lang"] = ...` would change only a copy
        text = spell_numbers(sentence) if arabic else sentence
        return self._generate("supertonic", self._load_supertonic, self._drop_supertonic, lambda tts: tts.generate(text, wanted))

    def _make_kokoro(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        voice_id = KOKORO_VOICES.get(voice[len(KOKORO):], KOKORO_VOICES["Bella (American, female)"])
        return self._generate("kokoro", self._load_kokoro, self._drop_kokoro, lambda tts: tts.generate(sentence, sid=voice_id, speed=speed))

    def _make_one(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """Turns one sentence into sound: with `voice`, or the next usable voice of the chain when it fails.

        `last_voice` tells which voice made it.
        """
        error: Exception | None = None
        for candidate in self._candidates(voice, sentence):
            if not self._usable(candidate):
                continue
            try:
                made = self._make_with(sentence, candidate, speed)
            except Exception as failure:
                error = failure
                if is_groq_voice(candidate) and isinstance(failure, groq.GroqError):
                    limited = isinstance(failure, groq.GroqLimit)
                    hold = max(GROQ_LIMIT_HOLD_SECONDS, failure.retry_after or 0) if limited else GROQ_FAILURE_HOLD_SECONDS
                    self._groq_until = time.monotonic() + hold
                    log.warning("Groq failed (%s): Groq is not asked for %d minutes", failure, round(hold / 60))
                else:
                    log.warning("%s failed (%s): trying the next voice", candidate, failure)
                    if candidate.startswith(OMNIVOICE) and not isinstance(failure, StillLoading):
                        if isinstance(failure, TimeoutError):
                            self._omnivoice_until = time.monotonic() + OMNIVOICE_HOLD_SECONDS
                            log.warning("OmniVoice is not asked for %d minutes", OMNIVOICE_HOLD_SECONDS // 60)
                        if self.memory is not None:
                            self.memory.failed("omnivoice", str(failure))
                continue
            if sentence:  # warming up an engine says nothing about the voice in use
                self._used(candidate)
            return made
        if error is not None:
            raise error
        raise RuntimeError(f"no voice can be used: {voice} and the fallbacks are all unavailable")

    def _candidates(self, voice: str, sentence: str = "") -> list[str]:
        """The asked-for voice, then the fallback chain in order. Only the voice itself with fallbacks off.

        For Arabic text Supertonic comes right after another Arabic voice, whatever is chosen: the voices of the chain
        usually cannot read it, and the owner must hear the answer.
        """
        first = [voice]
        if is_arabic(sentence) and reads_arabic(voice) and not voice.startswith(SUPERTONIC):
            first.append(arabic_stand_in(voice))
        return first + [other for other in self.chain if other not in first] if self.fallback else first

    def _usable(self, voice: str) -> bool:
        """Can be tried now: installed here, and not on hold after a failure."""
        if is_groq_voice(voice) and time.monotonic() < self._groq_until:
            return False
        if voice.startswith(OMNIVOICE) and time.monotonic() < self._omnivoice_until and self.fallback:
            return False
        small = voice_models.model_of(voice)
        if small is not None and time.monotonic() < self._resting.get(small.key, 0) and supertonic_available():
            return False
        return installed(voice)

    def make_ahead(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """One short text with exactly `voice`, when its model is in memory and no reply waits. Loads nothing and
        unloads nothing.

        Not for Groq, which would get the text and cost money, and not for OmniVoice, which needs the graphics card for
        5 to 16 seconds.
        """
        with self._working(), self._engine:
            made = None if self._pending else self._make_if_loaded(text, voice, speed)
        if made is not None:
            self.evenness.learn(voice, *made)
        return made

    def _make_if_loaded(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        small = voice_models.model_of(voice)
        if small is not None:
            return self._make_small(text, small, voice[len(small.prefix):], speed) if self._small_loaded(small.key) else None
        if voice.startswith(SUPERTONIC):
            return self._make_supertonic(text, voice, speed) if self._supertonic is not None else None
        if voice.startswith(KOKORO):
            return self._make_kokoro(text, voice, speed) if self._kokoro is not None else None
        if voice.startswith(WINDOWS) and voice[len(WINDOWS):] in windows_voices():
            return windows_speech(text, windows_voices()[voice[len(WINDOWS):]], speed)
        return None

    def _used(self, voice: str) -> None:
        self.last_voice = voice
        if voice != self._told_voice:
            self._told_voice = voice
            try:
                self.on_voice(voice)
            except Exception:
                log.exception("the listener for the voice in use failed")

    def hold_groq(self, seconds: float) -> None:
        """Groq's limit is known to be used up (a check found it): replies skip Groq for `seconds`."""
        self._groq_until = max(self._groq_until, time.monotonic() + seconds)

    def groq_works(self) -> None:
        """Groq answered again (a check by the owner): the next reply asks it, without waiting out the hold."""
        self._groq_until = 0.0

    def _voice_for(self, voice: str) -> str:
        """The voice a whole reply starts with: the first usable one of `voice` and the chain.

        Chosen once per reply, so one reply never changes voice when a hold ends in the middle of it.
        """
        for candidate in self._candidates(voice):
            if self._usable(candidate):
                return candidate
        return voice

    def reads(self, text: str, voice: str) -> str:
        """The voice that really reads `text` when `voice` is asked for."""
        return self._voice_for(self._reader(text, voice))

    def _first_voice(self, speech: _Speech) -> str:
        """The voice a speech starts with. The pieces of one reply keep the voice of the first, as long as it can read them.
        The voice that only reads the Arabic text of another voice gives the next English piece back to it."""
        text, reply = " ".join(speech.sentences), speech.reply
        lent = reply is not None and reads_arabic(reply.voice) and not reads_arabic(speech.voice) and not is_arabic(text)
        if reply is not None and not lent and reply.voice and self._usable(reply.voice) and self._reader(text, reply.voice) == reply.voice:
            return reply.voice
        return self.reads(text, speech.voice)

    @staticmethod
    def _pieces(speech: _Speech, voice: str) -> list[str]:
        """What is made at a time: whole sentences, or for a Groq voice several joined together."""
        source, name = split_voice(voice)
        if source in groq.VOICE_MODELS and name in groq.VOICE_MODELS[source][1] and all(speech.sentences):
            return join_sentences(speech.sentences)
        return speech.sentences

    def _make(self) -> None:
        # Runs ahead of playback: while one piece plays, the next ones are being made.
        while True:
            speech = self._texts.get()
            with self._working():
                self._make_speech(speech)
            speech.audio.put(None)
            self._look_at_phrases()  # the model of the voice is in memory now

    def _mark(self, speech: _Speech, start: int, sentences: list[str]) -> None:
        if self.on_place is not None:
            speech.audio.put(_Place(sentences, start))

    def _make_speech(self, speech: _Speech) -> None:
        voice = self._first_voice(speech)
        ready = self.ready.find(" ".join(speech.sentences), voice, speech.speed)
        if ready is not None:
            self._mark(speech, speech.offset, speech.sentences)
            speech.audio.put(self.evenness.times(voice))
            speech.audio.put(ready)
            speech.audio.put(None)
            self._used(voice)
            if speech.reply is not None:
                speech.reply.voice = voice
            speech = _Speech([""], speech.voice, speech.speed, cancelled=speech.cancelled)  # load the voice for what comes next
        at = speech.offset
        for sentence in self._pieces(speech, voice):
            sink = _Sink(speech)
            if sentence:
                self._mark(speech, at, split_sentences(sentence))
                at += len(sentence) + 1
            try:
                with self._engine:
                    if speech.cancelled.is_set():
                        break
                    self._asked = speech.voice
                    self._sink = sink
                    if sentence:
                        speech.audio.put(self.evenness.times(voice))  # for a voice that plays while it is made
                    try:
                        made = self._make_one(sentence, voice, speech.speed)
                    finally:
                        self._sink = None
                    if sentence:
                        voice = self.last_voice  # a fallback took over: the rest of the reply keeps it
                        if speech.reply is not None:
                            speech.reply.voice = voice
            except Exception:
                log.exception("could not make speech")
                made = None
            if sentence:
                if made is not None and len(made[0]):
                    self.evenness.learn(voice, *made)
                    if not (sink.used and voice_models.model_of(voice) is not None):  # else it is there already
                        speech.audio.put(self.evenness.times(voice))
                        speech.audio.put(made)
                else:
                    speech.synthesis_failed = True

    # ---- playing thread ----

    def _play(self) -> None:
        while True:
            speech: _Speech | None = self._sounds.get()
            while speech is not None:
                self._play_speech(speech)
                speech = self._next_soon()

    def _next_soon(self) -> _Speech | None:
        """After a reply, the next one if it comes within `LINGER_SECONDS`, played on the still open speaker.

        When none comes, the speaker is closed. Returns None then, or when the speaker is closed already.
        """
        with self._output:
            if self._stream is None:
                return None
        try:
            return self._sounds.get(timeout=LINGER_SECONDS)
        except queue.Empty:
            with self._output:
                self._close_output(wait=True)
            return None

    def _settle(self) -> None:
        """Waits until the speaker has played the samples it still holds, keeping it open."""
        with self._output:
            latency = getattr(self._stream, "latency", 0) if self._stream is not None else 0
        if isinstance(latency, (int, float)) and 0 < latency < 2:
            time.sleep(latency)

    def _play_speech(self, speech: _Speech) -> None:
        started = False
        status = "completed"
        fields = {"speech_id": speech.speech_id, "voice": speech.voice}
        top = 0.0
        even = 1.0
        place: _Place | None = None
        parts: list[tuple[int, int, str]] = []  # the sentences of this sound that did not begin yet
        try:
            while not speech.cancelled.is_set():
                made = speech.audio.get()
                if made is None:
                    break
                if isinstance(made, _Place):
                    place = made  # told when its sound begins
                    continue
                if isinstance(made, float):
                    even = made
                    continue
                samples, rate = (made.samples, made.rate) if isinstance(made, Part) else made
                if not started:
                    with self._lock:
                        if speech.cancelled.is_set():
                            break
                        started = self.speaking = True
                        self._hub.publish("speaking.started", **fields)
                    self.about, self._now = speech.about, speech
                    self._tell(True)
                if place is not None:
                    parts, place = place.parts(len(samples)), None
                if isinstance(made, Part):
                    level = made.level
                    top = max(top, 0.45 * float(level.max(initial=0.0)))
                else:
                    level = strength(samples, rate)
                    top = 0.45 * float(level.max(initial=0.0))
                for offset in range(0, len(samples), CHUNK):
                    if speech.cancelled.is_set():
                        break
                    while parts and parts[0][0] < offset + CHUNK:
                        self._tell_place(speech, *parts.pop(0)[1:])
                    piece = slice(offset, offset + CHUNK)
                    sound = louder(samples[piece], level[piece], self.loudness * even)
                    # Against the voice's own strongest part, so a quiet voice moves the window as much as a loud one.
                    self.level = min(1.0, float(np.sqrt(np.mean(samples[piece] ** 2))) / top) if top else 0.0
                    self._write(sound if speech.aloud or not self.muted else np.zeros_like(sound), rate)
            if speech.synthesis_failed:
                status = "failed"
        except Exception:
            log.exception("could not play speech")
            status = "failed"
        finally:
            self.level = 0.0
            if speech.cancelled.is_set() or status != "completed":
                with self._output:
                    self._close_output()
            else:
                self._settle()  # "finished" still means the sound has been heard; the speaker stays open
            ended = "failed" if status == "failed" else "interrupted" if speech.cancelled.is_set() else "completed"
            with self._lock:
                self._pending.discard(speech)
                if started:
                    self.speaking = False
                    if speech.cancelled.is_set():
                        status = "interrupted"
                    self._hub.publish("speaking.finished", status=status, **fields)
                if status == "failed":
                    speech.cancelled.set()  # stop making any remaining sentences for this output
            self._now = None
            if started:
                self._tell(False)
            if self.on_done is not None:
                try:
                    self.on_done(speech.about, ended)
                except Exception:
                    log.exception("the listener for a text that is through failed")
