"""Turns a stream of microphone audio into finished sentences.

Audio goes in as small chunks. A voice detector (Silero VAD) finds where each
spoken sentence starts and ends, and a speech model turns each sentence into text.
The settings of each model are declared in speech_options.py.
"""
from __future__ import annotations

import ctypes
import io
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

import cohere
import groq
import speech_options
import tinyasr
from assistant_board import expected
from model_memory import AUTO, BUILT_IN, CARD, MODELS, ModelMemory
from speech_library import provider, sherpa_onnx
from speech_options import (COHERE_LARGE_OPTIONS, COHERE_OPTIONS, EGYPTIAN_OPTIONS, GROQ_OPTIONS, PARAKEET_OPTIONS, SENSE_OPTIONS,
                            TINY_ARABIC_OPTIONS, TINY_ENGLISH_OPTIONS, TINY_OPTIONS, WHISPER_OPTIONS, Option)

SAMPLE_RATE = 16000
MAX_SENTENCE_SECONDS = 120
# The voice detector notices speech about a third of a second late, which cut the start of
# the first word. Each sentence is therefore taken from a bit earlier than where it says.
LEAD_SECONDS = 0.6
FIRST_LEAD_SECONDS = 1.5  # more for the first sentence: people often start softly

# The models live inside the app folder, so the app needs nothing from other programs.
DEFAULT_MODEL_ROOT = Path(__file__).resolve().parent / "models" / "speech-to-text"
WHISPER_PROGRAM = Path(__file__).resolve().parent / "engines" / "whisper-cpp" / "Release" / "whisper-server.exe"

log = logging.getLogger("transcriber")


def model_root() -> Path:
    """Folder that holds `sensevoice-onnx/` and `silero/`. Override with VOICE_MODEL_ROOT."""
    return Path(os.environ.get("VOICE_MODEL_ROOT", DEFAULT_MODEL_ROOT))


WHISPER = "Whisper large v3 turbo (slow, uses the graphics card)"
WHISPER_EGYPTIAN = "Whisper Egyptian (Arabic with English, graphics card)"
COHERE_NANO = "Cohere Transcribe Nano (accented English)"
COHERE_LARGE = "Cohere Transcribe large (Arabic or mixed with English)"
TINY = "TinyASR (Arabic and English)"
TINY_ARABIC = "TinyASR Arabic (Arabic only)"
TINY_ENGLISH = "TinyASR English (English only)"


@dataclass(frozen=True)
class SpeechModel:
    """Everything the app knows about one speech model. The window shows `note` and `options`."""

    key: str  # its name in settings.json; it never changes, also when the name shown does
    engine: str  # what runs it: "sense-voice", "parakeet", "whisper", "cohere" or "tinyasr" (each with a helper program), or "groq"
    folder: str = ""
    files: tuple[str, ...] = ()
    options: tuple[Option, ...] = ()
    note: str = ""
    cost: str = ""  # what choosing it costs, shown in the list of models


# The speech models the app can use, by the name shown in the window. A new model needs only an entry here.
SPEECH_MODELS = {
    "SenseVoice (fastest)": SpeechModel(
        "sensevoice", "sense-voice", "sensevoice-onnx", ("model.int8.onnx", "tokens.txt"), SENSE_OPTIONS,
        "The fastest one. It has few settings: it cannot be given words to expect."),
    "Parakeet (more accurate, English)": SpeechModel(
        "parakeet-tdt-v2", "parakeet", "parakeet-tdt-v2",
        ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"), PARAKEET_OPTIONS,
        "Understands English only, so there is no language to choose."),
    COHERE_NANO: SpeechModel(
        "cohere-nano", "cohere", "cohere-transcribe-2-nano", ("cohere-transcribe-2.0-nano-Q5_K_M.gguf",), COHERE_OPTIONS,
        "The best one here for English with an accent. It cannot be given words to expect.",
        "Takes about 0.4 GB of the graphics card, and 0.2 seconds for 10 seconds of speech."),
    COHERE_LARGE: SpeechModel(
        "cohere-large", "cohere", "cohere-transcribe-2", ("cohere-transcribe-2.0-Q5_K_M.gguf",), COHERE_LARGE_OPTIONS,
        "The best one here for Arabic, and for Arabic and English in one sentence. It cannot be given words to expect.",
        "Takes about 1.7 GB of the graphics card while it is chosen, and about a second for 10 seconds of speech."),
    TINY: SpeechModel(
        "tinyasr", "tinyasr", "tinyasr", tinyasr.FILES[tinyasr.BOTH], TINY_OPTIONS,
        "Very light. It finds out by itself whether a sentence is Arabic or English. In a sentence with both it writes the English "
        "words in Arabic letters, and it makes more mistakes than Cohere large.",
        "Takes no graphics card, and less than a second for 10 seconds of speech."),
    TINY_ARABIC: SpeechModel(
        "tinyasr-arabic", "tinyasr", "tinyasr", tinyasr.FILES[tinyasr.ARABIC], TINY_ARABIC_OPTIONS,
        "Very light. It writes English words in Arabic letters, and an English sentence is mostly lost.",
        "Takes no graphics card, and less than half a second for 10 seconds of speech."),
    TINY_ENGLISH: SpeechModel(
        "tinyasr-english", "tinyasr", "tinyasr", tinyasr.FILES[tinyasr.ENGLISH], TINY_ENGLISH_OPTIONS,
        "Very light. It does not know Arabic: an Arabic sentence is mostly lost.",
        "Takes no graphics card, and less than half a second for 10 seconds of speech."),
    WHISPER: SpeechModel(
        "whisper-large-v3-turbo", "whisper", "whisper-large-v3-turbo", ("ggml-large-v3-turbo.bin",), WHISPER_OPTIONS,
        "It has the most settings. All of them work without loading it again."),
    WHISPER_EGYPTIAN: SpeechModel(
        "whisper-turbo-egyptian", "whisper", "whisper-turbo-egyptian", ("ggml-large-v3-turbo-egyptian.bin",),
        EGYPTIAN_OPTIONS,
        "Whisper large v3 turbo, trained further on Egyptian Arabic mixed with English. It writes English words in "
        "English letters. For English alone, the normal Whisper is the better choice."),
    # These run on Groq's servers; nothing to load here.
    **{name: SpeechModel("groq-" + model, "groq", options=GROQ_OPTIONS,
                         note="Runs on Groq's servers. Groq accepts only a few settings.")
       for name, model in groq.SPEECH_TO_TEXT_MODELS.items()},
}
OLD_NAMES = {"Groq Whisper (online, uses no memory here)": "Groq Whisper large v3 turbo (online, faster)"}
GROQ_SECONDS = 600  # longest sound sent to Groq in one request (its file limit is about 13 minutes)
DEFAULT_SPEECH_MODEL = "Parakeet (more accurate, English)"


def speech_models() -> list[str]:
    """The speech models whose files are in the models folder."""
    root = model_root()
    return [
        name
        for name, model in SPEECH_MODELS.items()
        if all((root / model.folder / file).is_file() for file in model.files)
        and (model.engine != "whisper" or WHISPER_PROGRAM.is_file())
        and (model.engine != "cohere" or cohere.installed())
        and (model.engine != "tinyasr" or tinyasr.installed())
    ]


def local_speech_models() -> list[str]:
    return [name for name in speech_models() if name not in groq.SPEECH_TO_TEXT_MODELS]


def chain_speech_models() -> list[str]:
    """The speech models a fallback list may hold: the local ones here, and Groq's when a key is saved."""
    return [name for name in speech_models() if name not in groq.SPEECH_TO_TEXT_MODELS or groq.has_key()]


def default_speech_chain() -> list[str]:
    """Without a chain in the settings: the first local model that needs no graphics, so it always works."""
    local = [name for name in local_speech_models() if SPEECH_MODELS[name].engine not in ("whisper", "cohere")] or local_speech_models()
    return local[:1]


# After Groq refuses for its limit it is not asked again for this long at least; 2 minutes after other failures.
GROQ_LIMIT_HOLD_SECONDS = 30 * 60
GROQ_FAILURE_HOLD_SECONDS = 2 * 60
REST_SECONDS = 60  # a model that could not be loaded is tried again at the first recording after this long


def app_folder() -> Path:
    folder = Path(os.environ.get("LOCALAPPDATA", ".")) / "voice-hub"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def whisper_fields(values: dict[str, Any], seconds: float) -> dict[str, str]:
    """What the Whisper helper is asked for, beside the sound. Only changed options add or change a field."""
    fields = {
        "response_format": "json",
        "temperature": f"{values['temperature']:.1f}",
        "no_timestamps": "true",
        "suppress_nst": "false" if values["symbols"] else "true",
        # Whisper always studies 30 seconds of sound, even for one word. Telling it how
        # long the sound really is makes short sentences several times faster.
        # Below 512 it starts repeating words on short sentences (tested). 0 is the whole 30 seconds.
        "audio_ctx": str(min(1500, max(512, int(seconds * 50) + 100))) if values["short_window"] else "0",
    }
    if values["language"] != "en":  # the helper is started for English
        fields["language"] = values["language"]
    if values["words"]:
        fields["prompt"] = values["words"]
    if values["beam_size"] > 1:
        fields["beam_size"] = str(values["beam_size"])
    if not values["retry"]:
        fields["temperature_inc"] = "0"
    return fields


def groq_arguments(values: dict[str, Any]) -> dict[str, Any]:
    """The options of a Groq model as arguments of `groq.transcribe`."""
    return {"language": "" if values["language"] == speech_options.AUTO else values["language"],
            "prompt": values["words"], "temperature": values["temperature"]}


def expected_words(text: str) -> str:
    """The owner's word list in the form sherpa-onnx takes: phrases with "/" between them.

    Only letters, digits, apostrophes and hyphens are kept: marks such as ":" and "#" mean something there.
    """
    phrases = (" ".join(re.sub(r"[^\w'\- ]|_", " ", phrase).split()) for phrase in re.split(r"[,;،؛]", text))
    return "/".join(phrase for phrase in phrases if phrase)


def load_arguments(engine: str, values: dict[str, Any]) -> dict[str, Any]:
    """The options a model reads only while it loads. When these change, it has to be loaded again."""
    if engine == "sense-voice":
        return {"num_threads": values["threads"], "language": values["language"], "use_itn": values["use_itn"]}
    if engine == "parakeet":
        arguments: dict[str, Any] = {"num_threads": values["threads"]}
        if values["blank_penalty"]:
            arguments["blank_penalty"] = values["blank_penalty"]
        words = bool(expected_words(values["words"]))
        if words or values["beam_size"] > 1:
            # Expected words work only in the wider search, and need some room in it.
            arguments["decoding_method"] = "modified_beam_search"
            arguments["max_active_paths"] = max(values["beam_size"], 4) if words else values["beam_size"]
        if words:
            arguments["hotwords_score"] = values["words_strength"]
            arguments["modeling_unit"] = "bpe"
        return arguments
    if engine == "tinyasr":
        return {"threads": values["threads"]}
    return {}


def word_pieces(tokens: Path) -> Path:
    """The list Parakeet needs to cut expected words into its own word pieces, made from its tokens file.

    The pieces are in the order the model learned them, so the place in the file is their score.
    """
    made = app_folder() / "parakeet-word-pieces.vocab"
    rows = (line.rsplit(" ", 1) for line in tokens.read_text(encoding="utf-8").splitlines() if " " in line)
    text = "".join(f"{piece}\t-{number}\n" for piece, number in rows if piece != "<blk>")
    if not made.is_file() or made.read_text(encoding="utf-8") != text:
        made.write_text(text, encoding="utf-8", newline="\n")
    return made


class WhisperHelper:
    """Runs Whisper in a helper program (whisper.cpp) that keeps the model on the graphics card.

    Whisper is far too slow on the processor here, and the model file is in the
    format of that program, so the app talks to it over a local address.
    """

    def __init__(self, model: Path, threads: int, on_card: bool = True) -> None:
        if not WHISPER_PROGRAM.is_file():
            raise FileNotFoundError(f"The Whisper program is missing: {WHISPER_PROGRAM}")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self._address = f"http://127.0.0.1:{port}"
        self._log = open(app_folder() / "whisper.log", "w", encoding="utf-8", errors="replace")
        self._process = subprocess.Popen(
            [str(WHISPER_PROGRAM), "-m", str(model), "-l", "en", "--host", "127.0.0.1", "--port", str(port), "-t", str(threads),
             *([] if on_card else ["--no-gpu"])],
            cwd=str(WHISPER_PROGRAM.parent),
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        _stop_with_app(self._process)
        deadline = time.monotonic() + 90
        while True:
            if self._process.poll() is not None:
                self.close()
                raise OSError("The Whisper program stopped while loading. See whisper.log.")
            try:
                urllib.request.urlopen(self._address + "/", timeout=1).close()
                break
            except urllib.error.HTTPError:
                break  # it answers, so it is up
            except OSError:
                if time.monotonic() > deadline:
                    self.close()
                    raise OSError("The Whisper program did not start in time. See whisper.log.")
                time.sleep(0.3)
        # The first run is slow; do it now.
        self.recognize(np.zeros(SAMPLE_RATE, dtype=np.float32), speech_options.defaults(WHISPER_OPTIONS))

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def recognize(self, samples: np.ndarray, values: dict[str, Any]) -> str:
        sound = io.BytesIO()
        with wave.open(sound, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(SAMPLE_RATE)
            file.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
        fields = whisper_fields(values, len(samples) / SAMPLE_RATE)
        mark = uuid.uuid4().hex
        body = b"".join(
            f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in fields.items()
        )
        body += (
            f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode() + sound.getvalue() + f"\r\n--{mark}--\r\n".encode()
        request = urllib.request.Request(
            self._address + "/inference", data=body, headers={"Content-Type": f"multipart/form-data; boundary={mark}"}
        )
        with urllib.request.urlopen(request, timeout=120) as answer:
            text = json.loads(answer.read()).get("text", "")
        text = re.sub(r"[\[(][^\])]*[\])]", " ", text)  # notes like [BLANK_AUDIO] or (music)
        return " ".join(text.split())

    def close(self) -> None:
        try:
            self._process.kill()
            self._process.wait(timeout=5)
        except Exception:
            pass
        self._log.close()


class _JobLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JobExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_job = None  # one Windows "job" for all helper programs; it must stay open while the app runs


def _stop_with_app(process: subprocess.Popen) -> None:
    """Makes Windows stop the helper when the app ends, even when the app is killed or crashes."""
    global _job
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    if _job is None:
        job = kernel32.CreateJobObjectW(None, None)
        limits = _JobExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # stop everything in the job when the job closes
        if not job or not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            log.warning("could not tie the helper program to the app: %s", ctypes.WinError(ctypes.get_last_error()))
            return
        _job = job
    if not kernel32.AssignProcessToJobObject(_job, wintypes.HANDLE(int(process._handle))):
        log.warning("could not tie the helper program to the app: %s", ctypes.WinError(ctypes.get_last_error()))


class Transcriber:
    options: dict = {}  # what the owner changed, for every model: {model key: {option: value}}
    expected_words: list = []  # the list from the assistant: [{"word": ...}], the most important first
    _refused: dict | None = None  # values this model could not work with; it runs on its defaults instead
    memory: ModelMemory | None = None  # how long each model stays loaded; without it the chosen one always is
    in_memory = True  # False: the model is loaded again when it is needed
    resting = ""  # why this model could not be loaded: until it can be, the fallbacks hear every sentence
    _try_again = 0.0  # time.monotonic() from which a resting model is loaded again, while the owner speaks

    def __init__(self, model: str = DEFAULT_SPEECH_MODEL, options: dict | None = None, words: list | None = None,
                 memory: ModelMemory | None = None, load: bool = True) -> None:
        """With `load` False the model is loaded when it is first needed."""
        root = model_root()
        model = OLD_NAMES.get(model, model)
        if model not in SPEECH_MODELS:
            model = DEFAULT_SPEECH_MODEL
        self._about = SPEECH_MODELS[model]
        self._folder = root / self._about.folder
        self._vad_model = root / "silero" / "silero_vad.onnx"
        for path in [self._folder / file for file in self._about.files] + [self._vad_model]:
            if not path.is_file():
                raise FileNotFoundError(f"Speech model file is missing: {path}")
        self.model = model
        self.options = options or {}
        self.expected_words = words or []
        self.memory = memory
        self.in_memory = False
        self._use = threading.RLock()  # held while the model is loaded or used, so it is not unloaded under it
        self._adding = threading.Lock()  # held while another model is loaded beside this one

        self._helper: WhisperHelper | cohere.SpeechHelper | None = None
        self._recognizer = None
        self._loaded: dict = {}  # the load arguments in use
        self._backups: dict[str, Transcriber] = {}  # fallback models, loaded only when one is needed
        self.fallback = True  # a model that fails hands over to the next one of `chain`
        self.chain: list[str] = []  # fallbacks in order (settings: speech_chain); empty: default_speech_chain()
        self.on_model = lambda name: None  # called when the model in use changes
        self.on_trouble: Callable[[str], None] = lambda name: None  # called when a model could not use its settings
        self.on_rest: Callable[[], None] = lambda: None  # called when `resting` changes
        self.last_model = ""
        self._groq_until = 0.0  # time.monotonic() before which Groq is not asked
        self.online = self._about.engine == "groq"
        # With Groq: send the whole recording once at the end (one request, less quota)
        # instead of each sentence when the speaker pauses.
        self.send_at_end = True
        self._held: list[np.ndarray] = []
        # Whisper needs seconds per sentence here, and Groq would be asked again and again,
        # so guessing while the user speaks is off for both.
        self.live_preview = self._about.engine not in ("whisper", "groq")
        if load or self.online:
            self.ready()

        self._vad_values: tuple[float, float] | None = None
        self._pending = np.zeros(0, dtype=np.float32)
        # Audio of the sentence being spoken right now, used for the live preview.
        self._current = np.zeros(0, dtype=np.float32)
        self._lead_in = int(0.5 * SAMPLE_RATE)  # audio kept from before speech starts
        self.reset()

    # ---- what is in memory ----

    def ready(self) -> None:
        """Loads the model when it is not in memory."""
        with self._use:
            if self.in_memory and (self._helper is None or self._helper.running):
                return
            self._drop()  # a helper program that ended by itself
            self.in_memory = False
            if self.online or self.memory is None:
                self._load_safely()
            else:
                with self.memory.loading(self._about.key):
                    self._load_safely()
            self.in_memory = True
            self._rest("")

    def load_early(self) -> None:
        """Loads the model while the owner speaks, or right after the start. A failure leaves the work to the fallbacks."""
        if self.in_memory or (self.resting and time.monotonic() < self._try_again):
            return
        try:
            self.ready()
        except Exception as error:
            log.warning("%s could not be loaded: %s", self.model, error)
            self._rest(str(error) or type(error).__name__)
            backup = next((name for name in self._candidates()[1:] if self._usable(name)), None)
            if backup is not None and backup not in groq.SPEECH_TO_TEXT_MODELS:
                try:
                    self.hold(backup).ready()  # so its first sentence does not wait either
                except Exception as trouble:
                    log.warning("%s could not be loaded either: %s", backup, trouble)

    def try_now(self) -> None:
        self._try_again = 0.0

    def _rest(self, why: str) -> None:
        self._try_again = time.monotonic() + REST_SECONDS
        if why == self.resting:
            return
        self.resting = why
        try:
            self.on_rest()
        except Exception:
            log.exception("the listener for a model that cannot be loaded failed")

    def _load_safely(self) -> None:
        """Loads the model with its settings, or with its defaults when those are what is wrong."""
        try:
            self._load(self.values())
        except Exception:
            engine = self._about.engine
            if load_arguments(engine, self.values()) == load_arguments(engine, self._defaults()):
                raise  # the settings did not play a part in loading
            log.exception("%s did not load with its changed settings: loading it with the defaults", self.model)
            self._refused = self.values()
            self._load(self._defaults())

    def unload(self) -> bool:
        """Frees the memory of this model; it loads again when it is needed. False while it is used."""
        if self.online or not self._use.acquire(blocking=False):
            return False
        try:
            if self.in_memory:
                self._drop()
                self.in_memory = False
                log.info("%s unloaded", self.model)
        finally:
            self._use.release()
        return True

    def _drop(self) -> None:
        if self._helper is not None:
            self._helper.close()
            self._helper = None
        self._recognizer = None

    def find(self, name: str) -> Transcriber | None:
        """This model or another one held beside it, if there is one called `name`."""
        return self if name == self.model else self._backups.get(name)

    def hold(self, name: str) -> Transcriber:
        """Another model, loaded beside this one: for a fallback, or because the owner keeps it loaded."""
        with self._adding:  # never the same model twice
            held = self._backups.get(name)
            if held is not None and held.needs_reload(self.options, self.expected_words):
                self._backups.pop(name).close()
                held = None
            if held is None:
                log.info("loading %s beside the chosen model", name)
                held = self._backups[name] = Transcriber(name, self.options, self.expected_words, self.memory)
            return held

    def take(self, name: str, options: dict | None = None, words: list | None = None) -> Transcriber | None:
        """Gives away a model that is held loaded beside this one, so choosing it needs no loading."""
        with self._adding:
            held = self._backups.get(name)
            if held is None or not held.in_memory or held.needs_reload(options, words):
                return None
            return self._backups.pop(name)

    def adopt(self, old: Transcriber) -> None:
        """Takes the place of `old`: keeps the models the owner chose a time for, and closes the others."""
        with old._adding:
            others, old._backups = old._backups, {}
        if old.model != self.model and not old.online:
            others[old.model] = old
        for name, other in others.items():
            if name != self.model and name not in self._backups and other.in_memory and self.memory is not None \
                    and self.memory.keep(other._about.key) != AUTO:
                self._backups[name] = other
            else:
                other.close()
        if old.online or old.model == self.model:
            old.close()

    # ---- the settings of this model ----

    def values(self) -> dict[str, Any]:
        """The values to run with now: what the owner chose, or the defaults when the model refused that."""
        chosen = self._chosen()
        return self._defaults() if chosen == self._refused else chosen

    def _chosen(self) -> dict[str, Any]:
        """The owner's own settings, with the assistant's words behind the owner's when the model takes words."""
        chosen = speech_options.values(self._about.options, self.options.get(self._about.key))
        if self.expected_words and "words" in chosen:
            words = self.expected_words
            if self._about.engine == "parakeet":  # it knows English letters only
                words = [word for word in words if word["word"].isascii()]
            chosen["words"] = expected(chosen["words"], words, speech_options.MOST_LETTERS, speech_options.MOST_PIECES)
        return chosen

    def _defaults(self) -> dict[str, Any]:
        return speech_options.defaults(self._about.options)

    @property
    def settings_refused(self) -> bool:
        """True while the model runs on its defaults because it could not work with the chosen settings."""
        return self._refused is not None and self._refused == self._chosen()

    def needs_reload(self, options: dict | None = None, words: list | None = None) -> bool:
        """Whether the settings hold something this model only reads while it loads."""
        if options is not None:
            self.options = options
        if words is not None:
            self.expected_words = words
        return self.in_memory and load_arguments(self._about.engine, self.values()) != self._loaded

    def _load(self, values: dict[str, Any]) -> None:
        """Loads the model where the owner chose: on the processor or the graphics card."""
        if self.memory is None or self.online:
            self._load_in(MODELS[self._about.key].place if self._about.key in MODELS else CARD, values)
        else:
            self.memory.load_on(self._about.key, lambda place: self._load_in(place, values), must=True)

    def _load_in(self, place: str, values: dict[str, Any]) -> None:
        engine, folder = self._about.engine, self._folder
        arguments = load_arguments(engine, values)
        if engine == "whisper":
            self._helper = WhisperHelper(folder / self._about.files[0], threads=4 if place == CARD else 6, on_card=place == CARD)
        elif engine == "cohere":
            self._helper = cohere.CohereHelper(folder / self._about.files[0], cohere.BUILT_IN if place == BUILT_IN else cohere.CUDA)
        elif engine == "tinyasr":
            mode = next(mode for mode, files in tinyasr.FILES.items() if files == self._about.files)
            self._helper = tinyasr.TinyHelper(folder, mode, **arguments)
        elif engine == "sense-voice":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder / "model.int8.onnx"), tokens=str(folder / "tokens.txt"),
                provider=provider(place), **arguments)
        elif engine == "parakeet":
            extra = {"bpe_vocab": str(word_pieces(folder / "tokens.txt"))} if "modeling_unit" in arguments else {}
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(folder / "encoder.int8.onnx"),
                decoder=str(folder / "decoder.int8.onnx"),
                joiner=str(folder / "joiner.int8.onnx"),
                tokens=str(folder / "tokens.txt"),
                model_type="nemo_transducer",
                provider=provider(place),
                **arguments, **extra,
            )
        self._loaded = arguments

    def _ready_vad(self) -> None:
        """An empty voice detector, made again when its settings changed. Only between recordings."""
        values = self.values()
        wanted = (values["speech_threshold"], values["pause_seconds"])
        if wanted == self._vad_values:
            self._vad.reset()
            return
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(self._vad_model)
        config.silero_vad.threshold, config.silero_vad.min_silence_duration = wanted
        config.silero_vad.min_speech_duration = 0.25
        # A sentence ends when the speaker pauses. This is only a safety cut for
        # someone who talks for minutes without any gap.
        config.silero_vad.max_speech_duration = MAX_SENTENCE_SECONDS
        config.sample_rate = SAMPLE_RATE
        self.window_size = config.silero_vad.window_size
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=MAX_SENTENCE_SECONDS + 60)
        self._vad_values = wanted

    def reset(self) -> None:
        self._held = []
        self._heard = np.zeros(0, dtype=np.float32)  # sound since the end of the last sentence
        self._heard_from = 0  # sample number of the first sample in `_heard`
        self._sentences_seen = 0
        self._ready_vad()
        self._pending = np.zeros(0, dtype=np.float32)
        self._current = np.zeros(0, dtype=np.float32)

    def feed(self, samples: np.ndarray) -> list[str]:
        """Add audio (float32, 16 kHz, mono). Returns sentences that just finished."""
        samples = samples.astype(np.float32, copy=False)
        self._pending = np.concatenate([self._pending, samples])
        self._heard = np.concatenate([self._heard, samples])
        while len(self._pending) >= self.window_size:
            window = self._pending[: self.window_size]
            self._vad.accept_waveform(window)
            self._pending = self._pending[self.window_size :]
            self._current = np.concatenate([self._current, window])
            if not self._vad.is_speech_detected() and len(self._current) > self._lead_in:
                self._current = self._current[-self._lead_in :]
        return self._drain()

    def partial(self) -> str | None:
        """Text of the sentence being spoken right now, or None when nobody is speaking.

        This is a guess: it can change until the sentence is finished.
        """
        if not self.live_preview or not self.in_memory or not self._vad.is_speech_detected() or len(self._current) < self._lead_in:
            return None
        return self._recognize(self._current) or None

    def finish(self) -> list[str]:
        """Call when recording stops. Returns the last unfinished sentence, if any."""
        self._vad.flush()
        sentences = self._drain()
        if self._held:
            gap = np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)
            held, self._held = self._held, []
            # One request per block of up to GROQ_SECONDS, with short gaps between sentences.
            block: list[np.ndarray] = []
            size = 0
            for segment in held:
                if block and size + len(segment) > GROQ_SECONDS * SAMPLE_RATE:
                    sentences.append(self._recognize(np.concatenate(block)))
                    block, size = [], 0
                block += [segment, gap]
                size += len(segment) + len(gap)
            sentences.append(self._recognize(np.concatenate(block)))
            sentences = [text for text in sentences if text]
        self.reset()
        return sentences

    def _drain(self) -> list[str]:
        sentences: list[str] = []
        while not self._vad.empty():
            start = self._vad.front.start
            segment = self._with_lead(start, np.array(self._vad.front.samples, dtype=np.float32))
            self._vad.pop()
            self._current = np.zeros(0, dtype=np.float32)
            if self.online and self.send_at_end:
                self._held.append(segment)  # sent with the rest when recording stops
                continue
            text = self._recognize(segment)
            if text:
                sentences.append(text)
        return sentences

    def _with_lead(self, start: int, segment: np.ndarray) -> np.ndarray:
        """The sentence with the sound just before it, never reaching into the sentence before."""
        lead = FIRST_LEAD_SECONDS if self._sentences_seen == 0 else LEAD_SECONDS
        self._sentences_seen += 1
        begin = max(self._heard_from, start - int(lead * SAMPLE_RATE))
        before = self._heard[begin - self._heard_from : max(0, start - self._heard_from)]
        end = start + len(segment)
        self._heard = self._heard[max(0, end - self._heard_from):]
        self._heard_from = max(self._heard_from, end)
        return np.concatenate([before, segment]) if len(before) else segment

    def close(self) -> None:
        """Stops the helper program, if this model uses one, and lets go of the models held beside it."""
        self._drop()
        self.in_memory = False
        for backup in self._backups.values():
            backup.close()
        self._backups = {}

    def _candidates(self) -> list[str]:
        """This model, then the fallback chain in order. Only this model with fallbacks off."""
        if not self.fallback:
            return [self.model]
        return [self.model] + [name for name in (self.chain or default_speech_chain()) if name != self.model]

    def _usable(self, name: str) -> bool:
        if name in groq.SPEECH_TO_TEXT_MODELS:
            return time.monotonic() >= self._groq_until and groq.has_key()
        if name == self.model and self.resting:  # loading it again would keep every sentence waiting
            return not any(self._usable(other) for other in self._candidates()[1:])
        return name == self.model or name in speech_models()

    def _recognize(self, samples: np.ndarray) -> str:
        """Speech to text with this model, or the next usable model of the chain when it fails."""
        error: Exception | None = None
        for name in self._candidates():
            if not self._usable(name):
                continue
            try:
                text = self._recognize_with(name, samples)
            except Exception as failure:
                error = failure
                if name in groq.SPEECH_TO_TEXT_MODELS and isinstance(failure, groq.GroqError):
                    limited = isinstance(failure, groq.GroqLimit)
                    hold = max(GROQ_LIMIT_HOLD_SECONDS, failure.retry_after or 0) if limited else GROQ_FAILURE_HOLD_SECONDS
                    self._groq_until = time.monotonic() + hold
                    log.warning("Groq failed (%s): Groq is not asked for %d minutes", failure, round(hold / 60))
                else:
                    log.warning("%s failed (%s): trying the next model", name, failure)
                    if name == self.model and not (self.in_memory and (self._helper is None or self._helper.running)):
                        self._rest(str(failure) or type(failure).__name__)
                continue
            if name != self.last_model:
                self.last_model = name
                try:
                    self.on_model(name)
                except Exception:
                    log.exception("the listener for the model in use failed")
            return text
        if error is not None:
            raise error
        raise RuntimeError(f"no speech model can be used: {self.model} and the fallbacks are all unavailable")

    def hold_groq(self, seconds: float) -> None:
        self._groq_until = max(self._groq_until, time.monotonic() + seconds)

    def groq_works(self) -> None:
        self._groq_until = 0.0

    def _recognize_with(self, name: str, samples: np.ndarray) -> str:
        if name == self.model:
            return self._recognize_own(samples)
        # Each fallback runs with its own settings. A change that needs loading is picked up here.
        return self.hold(name)._recognize_own(samples, self.on_trouble)

    def _recognize_own(self, samples: np.ndarray, on_trouble: Callable[[str], None] | None = None) -> str:
        """This model with its settings. When those are what is wrong, once more with the defaults."""
        with self._use:
            self.ready()
            try:
                text = self._recognize_loaded(samples, on_trouble)
            except cohere.Refused:
                raise  # it works, but not for this sound
            except Exception:
                if self.online or self.memory is None or not self.memory.card_failed(self._about.key):
                    raise
                log.exception("%s failed on the graphics card: going on in its other place", self.model)
                self._drop()
                self.in_memory = False
                self.ready()
                text = self._recognize_loaded(samples, on_trouble)
        if self.memory is not None and not self.online:
            self.memory.used(self._about.key)
        return text

    def _recognize_loaded(self, samples: np.ndarray, on_trouble: Callable[[str], None] | None) -> str:
        values = self.values()
        try:
            return self._run(samples, values)
        except Exception as failure:
            if self._about.engine in ("cohere", "tinyasr"):
                raise  # its settings never stop it from working
            # Groq says when it refuses a request; a limit or no internet is not about the settings.
            if values == self._defaults() or (self.online and getattr(failure, "code", None) not in (400, 413, 422)):
                raise
            log.warning("%s failed with its changed settings (%s): trying its defaults", self.model, failure)
            if self._helper is not None and not self._helper.running:
                self._helper.close()
                self._load(self._defaults())
            elif self._recognizer is not None:
                self._load(self._defaults())
            text = self._run(samples, self._defaults())
            self._refused = values  # until the owner changes them, the defaults are used
            try:
                (on_trouble or self.on_trouble)(self.model)
            except Exception:
                log.exception("the listener for refused settings failed")
            return text

    def _run(self, samples: np.ndarray, values: dict[str, Any]) -> str:
        if self.online:
            return groq.transcribe(samples, SAMPLE_RATE, self.model, **groq_arguments(values))
        if self._helper is not None:
            return self._helper.recognize(samples, values)
        words = expected_words(values["words"]) if self._loaded.get("modeling_unit") else ""
        stream = self._recognizer.create_stream(hotwords=words) if words else self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()
