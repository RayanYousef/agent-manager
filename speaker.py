"""Says text out loud with a voice model that runs on this computer.

Five engines are available:
- Kokoro: light, runs on the processor, always ready.
- Supertonic: Arabic voices, also with English words in the sentence. Light, runs on the processor.
- Windows: the voices built into Windows. The lightest and fastest, but the most robotic.
- OmniVoice: bigger and more natural, runs on the graphics card in a helper
  process that is started only while one of its voices is selected.
- Groq: runs on Groq's servers; nothing is loaded here.

Text is split into sentences. Each sentence is turned into sound and played while
the next one is being prepared, so speech starts quickly even for a long text.
"""
from __future__ import annotations

import asyncio
import functools
import io
import json
import logging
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
from uuid import uuid4

import numpy as np
import sherpa_onnx
import sounddevice as sd

import groq
from arabic_numbers import spell_numbers
from events import EventHub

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
OMNIVOICE_START_SECONDS = 180
OMNIVOICE_SENTENCE_SECONDS = 120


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
    return voice.startswith((SUPERTONIC, "Groq (Arabic): ")) or (voice.startswith(WINDOWS) and "(ar-" in voice)


def omnivoice_available() -> bool:
    return OMNIVOICE_PYTHON.is_file() and (OMNIVOICE_DIR / "worker.py").is_file()


def voice_names() -> list[str]:
    """Every voice that can be used on this computer, Kokoro first."""
    names = [KOKORO + name for name in KOKORO_VOICES] if kokoro_available() else []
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
    "Kokoro": "Light and fast. Runs on the processor and is always ready. Best for everyday use.",
    SUPERTONIC_SOURCE: "Arabic voices on this PC, for Arabic with or without English words. Light, runs on the processor. "
                       "Made for Arabic in general, not for the Egyptian accent.",
    "OmniVoice": "More natural, but heavy. Takes about half a minute to get ready and is slower.",
    "Groq (English)": "Runs on Groq's servers, so it uses no memory here. Needs the internet and a Groq key. "
                      "The text is sent to Groq. The speed setting does not change it.",
    "Groq (Arabic)": "Saudi Arabic voices on Groq's servers. Uses no memory here. Needs the internet and a Groq key. "
                     "The text is sent to Groq. Costs about twice as much as English. The speed setting does not change it.",
}
# Graphics card memory a source needs while it speaks, in GB. Sources not listed need none.
SOURCE_GRAPHICS_GB = {"OmniVoice": 3.9}


def graphics_card() -> tuple[str, float, float] | None:
    """Name, total memory and free memory (GB) of the NVIDIA graphics card, or None without one."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            # Without a console the app has no input to hand on, and the tool then hangs.
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.strip().splitlines()[0]
        name, total, free = (part.strip() for part in out.split(","))
        return name.replace("NVIDIA GeForce ", ""), float(total) / 1024, float(free) / 1024
    except Exception:
        return None


def source_cost(source: str) -> tuple[str, str]:
    """What a source costs on this PC, as (message, level). Level is "ok", "warning" or "problem"."""
    need = SOURCE_GRAPHICS_GB.get(source)
    if source in groq.VOICE_MODELS:
        return "Cost on this PC: none. Nothing is loaded here; the local voice models are unloaded.", "ok"
    if need is None:
        return "Cost on this PC: low. It does not use the graphics card.", "ok"
    card = graphics_card()
    if card is None:
        return f"Cost on this PC: it needs a graphics card with {need:.1f} GB of memory, and none was found. It will not work well.", "problem"
    name, total, free = card
    have = f"Your {name} has {total:.1f} GB, with {free:.1f} GB free right now."
    if total < need:
        return f"Too heavy for this PC: it needs {need:.1f} GB of graphics memory. {have} It will be very slow.", "problem"
    if total < need * 1.5 or free < need:
        tight = "Close other programs that use the graphics card first. " if free < need else ""
        return (f"Heavy for this PC: it needs {need:.1f} GB of graphics memory. {have} {tight}"
                "It takes nearly the whole card, so games and video tools will slow down while it is selected."), "warning"
    return f"Cost on this PC: it uses {need:.1f} GB of graphics memory. {have}", "ok"


def voice_sources() -> list[str]:
    """The voice sources that are installed."""
    installed = (("Kokoro", kokoro_available()), ("Windows", bool(windows_voices())),
                 (SUPERTONIC_SOURCE, supertonic_available()), ("OmniVoice", omnivoice_available()),
                 *((source, True) for source in groq.VOICE_MODELS))
    return [source for source, ok in installed if ok]


def voices_of(source: str) -> list[str]:
    if source in groq.VOICE_MODELS:
        return list(groq.VOICE_MODELS[source][1])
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


class OmniVoiceWorker:
    """Owns the helper process. All calls come from the speaker's one making thread."""

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()
        self._next_id = 0
        self._folder = Path(tempfile.mkdtemp(prefix="voice-hub-omnivoice-"))

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _start(self) -> None:
        log.info("starting the OmniVoice helper (this takes a while the first time)")
        log_file = open(Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "voice-hub" / "omnivoice.log", "a", encoding="utf-8")
        self._answers = queue.Queue()
        self._process = subprocess.Popen(
            [str(OMNIVOICE_PYTHON), str(OMNIVOICE_DIR / "worker.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log_file,
            text=True, encoding="utf-8", bufsize=1, cwd=str(OMNIVOICE_DIR),
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self._read, args=(self._process, self._answers), daemon=True).start()
        if not self._wait(OMNIVOICE_START_SECONDS).get("ready"):
            raise RuntimeError("the OmniVoice helper did not start")
        log.info("OmniVoice helper ready")

    @staticmethod
    def _read(process: subprocess.Popen, answers: queue.Queue) -> None:
        for line in process.stdout:
            if line.startswith("@@"):
                answers.put(json.loads(line[2:]))
        answers.put({"closed": True})

    def _wait(self, seconds: float) -> dict:
        try:
            return self._answers.get(timeout=seconds)
        except queue.Empty:
            self.close()
            raise TimeoutError("the OmniVoice helper took too long") from None

    def make(self, text: str, voice: str, instruct: str, speed: float) -> tuple[np.ndarray, int]:
        if not self.running:
            self._start()
        self._next_id += 1
        out = self._folder / f"{self._next_id}.npy"
        request = {"id": self._next_id, "text": text, "voice": voice, "instruct": instruct, "speed": speed, "out": str(out)}
        self._process.stdin.write(json.dumps(request) + "\n")
        self._process.stdin.flush()
        answer = self._wait(OMNIVOICE_SENTENCE_SECONDS)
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


@dataclass(eq=False)
class _Speech:
    sentences: list[str]
    voice: str
    speed: float
    speech_id: str = ""
    about: dict = field(default_factory=dict)  # which task this is about, for the window
    audio: queue.Queue[tuple[np.ndarray, int] | None] = field(default_factory=queue.Queue)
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


class Speaker:
    def __init__(self, hub: EventHub | None = None) -> None:
        self.voice = DEFAULT_VOICE
        self.speed = 1.0
        self.loudness = 1.0  # 1.0 is the voice model's own level, which is quiet next to music
        # Voice off: speech still plays, at volume 0, so switching it back on is heard at once.
        # Read for every small piece, and `loudness` is left as it is for when it comes back.
        self.muted = False
        self.fallback = True  # a voice that cannot be used hands over to the next one of `chain`
        # "speak": out loud. "show": no sound, the text goes to `on_text` (for meetings). "both".
        self.output = "speak"
        # Called with the whole text when it should be shown, and what it is about: {"task", "mood", "message_id"}.
        self.on_text = lambda text, about: None
        self.about: dict = {}  # the same, of the reply that is spoken now
        self.level = 0.0  # how strong the voice is right now, 0 to 1, also while it plays at volume 0
        self.speaking = False
        self.on_talking = lambda talking: None  # called when sound starts and when it ends
        self._hub = hub if hub is not None else EventHub()
        # The Arabic voice that reads Arabic texts by itself, whatever voice is chosen. Empty: off.
        self.arabic_voice = ""
        self._kokoro: sherpa_onnx.OfflineTts | None = None
        self._supertonic: sherpa_onnx.OfflineTts | None = None
        self._omnivoice = OmniVoiceWorker()
        self._texts: queue.Queue[_Speech] = queue.Queue()
        self._sounds: queue.Queue[_Speech] = queue.Queue()
        self._pending: set[_Speech] = set()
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
    def busy(self) -> bool:
        """Talking, or about to: a reply is being made or played."""
        return bool(self._pending)

    @property
    def available(self) -> bool:
        return bool(voice_names())

    def say(
        self, text: str, interrupt: bool = False, *,
        voice: str | None = None, speed: float | None = None, speech_id: str | None = None, about: dict | None = None,
    ) -> int:
        """Queues `text` for speaking. With `interrupt`, cuts off what is being said now.

        Returns the number of sentences queued.
        """
        sentences = split_sentences(text)
        output = self.output
        if sentences and output in ("show", "both"):
            try:
                self.on_text(" ".join(sentences), about or {})
            except Exception:
                log.exception("could not show the text")
        if output == "show":
            # Nothing is played. Listeners still hear "started" and "finished", marked as shown.
            with self._lock:
                if interrupt:
                    self._stop_locked()
            if sentences:
                fields = {"speech_id": speech_id if speech_id is not None else uuid4().hex,
                          "voice": self.voice if voice is None else voice, "shown": True}
                self._hub.publish("speaking.started", **fields)
                self._hub.publish("speaking.finished", status="completed", **fields)
            return len(sentences)
        with self._lock:
            if interrupt:
                self._stop_locked()
            if sentences:
                speech = _Speech(
                    sentences,
                    self.voice if voice is None else voice,
                    self.speed if speed is None else speed,
                    speech_id if speech_id is not None else uuid4().hex,
                    about or {},
                )
                self._pending.add(speech)
                self._texts.put(speech)
                self._sounds.put(speech)
        return len(sentences)

    def stop(self) -> None:
        """Stops speaking at once and forgets everything that was still waiting."""
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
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
        voice = self._reader(text, voice if voice in voice_names() else self.voice)
        speed = self.speed if speed is None else speed
        parts: list[np.ndarray] = []
        rate = 24000
        for sentence in split_sentences(text):
            with self._engine:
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

    def close(self) -> None:
        self.stop()
        self._omnivoice.close()

    # ---- making thread ----

    def _load_kokoro(self) -> sherpa_onnx.OfflineTts:
        if self._kokoro is None:
            config = sherpa_onnx.OfflineTtsConfig(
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
                )
            )
            self._kokoro = sherpa_onnx.OfflineTts(config)
            self._kokoro.generate("Ready.", sid=3, speed=1.0)  # the first run is slow; do it now
            log.info("Kokoro voice model loaded")
        return self._kokoro

    def _unload_kokoro(self) -> None:
        """Frees Kokoro's memory while another source speaks. It loads again when it is picked."""
        if self._kokoro is not None:
            self._kokoro = None
            log.info("Kokoro voice model unloaded")

    def _load_supertonic(self) -> sherpa_onnx.OfflineTts:
        if self._supertonic is None:
            files = dict(zip(("duration_predictor", "text_encoder", "vector_estimator", "vocoder", "tts_json",
                              "unicode_indexer", "voice_style"), (str(SUPERTONIC_DIR / file) for file in SUPERTONIC_FILES)))
            self._supertonic = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
                supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(**files), num_threads=4)))
            log.info("Supertonic voice model loaded")
        return self._supertonic

    def _unload_supertonic(self) -> None:
        if self._supertonic is not None:
            self._supertonic = None
            log.info("Supertonic voice model unloaded")

    def _reader(self, text: str, voice: str) -> str:
        """The voice that reads `text`: `voice`, or the Arabic voice for Arabic text when that is switched on."""
        if self.arabic_voice and is_arabic(text) and not reads_arabic(voice) and self._usable(self.arabic_voice):
            return self.arabic_voice
        return voice

    def _make_with(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """Turns one sentence into sound with exactly `voice`. Raises when it cannot. An empty sentence only loads the engine."""
        if voice.startswith(OMNIVOICE) and voice[len(OMNIVOICE):] in OMNIVOICE_VOICES and omnivoice_available():
            self._unload_kokoro()
            self._unload_supertonic()
            name, instruct = OMNIVOICE_VOICES[voice[len(OMNIVOICE):]]
            made = self._omnivoice.make(sentence or "Ready.", name, instruct, speed)
            return made if sentence else None
        # OmniVoice is not needed for the other sources, so free the graphics card.
        self._omnivoice.close()
        if voice.startswith(SUPERTONIC) and voice[len(SUPERTONIC):] in SUPERTONIC_VOICES and supertonic_available():
            tts = self._load_supertonic()
            if not self.voice.startswith(KOKORO):
                self._unload_kokoro()  # with a Kokoro voice chosen, only this Arabic text is read here
            if not sentence:
                return None
            wanted = sherpa_onnx.GenerationConfig()
            wanted.sid = SUPERTONIC_VOICES[voice[len(SUPERTONIC):]]
            wanted.speed = speed
            wanted.num_steps = SUPERTONIC_STEPS
            arabic = bool(ARABIC_LETTER.search(sentence))
            wanted.extra = {"lang": "ar" if arabic else "en"}  # `extra["lang"] = ...` would change only a copy
            audio = tts.generate(spell_numbers(sentence) if arabic else sentence, wanted)
            return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate
        if not self.arabic_voice.startswith(SUPERTONIC):
            self._unload_supertonic()  # otherwise it stays ready for the next Arabic text
        if is_groq_voice(voice):
            if not sentence:
                return None
            source, name = split_voice(voice)
            made = groq.speak(sentence, source, name)
            self._unload_kokoro()  # only once Groq works; while it fails, Kokoro stays ready for a fallback
            return made
        if voice.startswith(WINDOWS) and voice[len(WINDOWS):] in windows_voices():
            self._unload_kokoro()
            return windows_speech(sentence, windows_voices()[voice[len(WINDOWS):]], speed) if sentence else None
        tts = self._load_kokoro()
        if not sentence:
            return None
        voice_id = KOKORO_VOICES.get(voice[len(KOKORO):], KOKORO_VOICES["Bella (American, female)"])
        audio = tts.generate(sentence, sid=voice_id, speed=speed)
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate

    def _make_one(self, sentence: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """Turns one sentence into sound: with `voice`, or the next usable voice of the chain when it fails.

        `last_voice` tells which voice made it.
        """
        error: Exception | None = None
        for candidate in self._candidates(voice):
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
                continue
            if sentence:  # warming up an engine says nothing about the voice in use
                self._used(candidate)
            return made
        if error is not None:
            raise error
        raise RuntimeError(f"no voice can be used: {voice} and the fallbacks are all unavailable")

    def _candidates(self, voice: str) -> list[str]:
        """The asked-for voice, then the fallback chain in order. Only the voice itself with fallbacks off."""
        if not self.fallback:
            return [voice]
        return [voice] + [other for other in self.chain if other != voice]

    def _usable(self, voice: str) -> bool:
        """Can be tried now: installed here, and for Groq not on hold after a failure."""
        if is_groq_voice(voice) and time.monotonic() < self._groq_until:
            return False
        return installed(voice)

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
            voice = self._voice_for(self._reader(" ".join(speech.sentences), speech.voice))
            for sentence in self._pieces(speech, voice):
                try:
                    with self._engine:
                        if speech.cancelled.is_set():
                            break
                        made = self._make_one(sentence, voice, speech.speed)
                        if sentence:
                            voice = self.last_voice  # a fallback took over: the rest of the reply keeps it
                except Exception:
                    log.exception("could not make speech")
                    made = None
                if sentence:
                    if made is not None and len(made[0]):
                        speech.audio.put(made)
                    else:
                        speech.synthesis_failed = True
            speech.audio.put(None)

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
        try:
            while not speech.cancelled.is_set():
                made = speech.audio.get()
                if made is None:
                    break
                samples, rate = made
                if not started:
                    with self._lock:
                        if speech.cancelled.is_set():
                            break
                        started = self.speaking = True
                        self._hub.publish("speaking.started", **fields)
                    self.about = speech.about
                    self._tell(True)
                level = strength(samples, rate)
                top = 0.45 * float(level.max(initial=0.0))
                for offset in range(0, len(samples), CHUNK):
                    if speech.cancelled.is_set():
                        break
                    piece = slice(offset, offset + CHUNK)
                    sound = louder(samples[piece], level[piece], self.loudness)
                    # Against the voice's own strongest part, so a quiet voice moves the window as much as a loud one.
                    self.level = min(1.0, float(np.sqrt(np.mean(samples[piece] ** 2))) / top) if top else 0.0
                    self._write(np.zeros_like(sound) if self.muted else sound, rate)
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
            with self._lock:
                self._pending.discard(speech)
                if started:
                    self.speaking = False
                    if speech.cancelled.is_set():
                        status = "interrupted"
                    self._hub.publish("speaking.finished", status=status, **fields)
                if status == "failed":
                    speech.cancelled.set()  # stop making any remaining sentences for this output
            if started:
                self._tell(False)
