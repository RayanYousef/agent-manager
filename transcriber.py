"""Turns a stream of microphone audio into finished sentences.

Audio goes in as small chunks. A voice detector (Silero VAD) finds where each
spoken sentence starts and ends, and SenseVoice turns each sentence into text.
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
import time
import urllib.error
import urllib.request
import uuid
import wave
from ctypes import wintypes
from pathlib import Path

import numpy as np
import sherpa_onnx

import groq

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

# The speech models the app can use: name shown in the window -> (folder, files it needs).
SPEECH_MODELS = {
    "SenseVoice (fastest)": ("sensevoice-onnx", ("model.int8.onnx", "tokens.txt")),
    "Parakeet (more accurate, English)": (
        "parakeet-tdt-v2",
        ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"),
    ),
    WHISPER: ("whisper-large-v3-turbo", ("ggml-large-v3-turbo.bin",)),
    # These run on Groq's servers; nothing to load here.
    **{name: ("", ()) for name in groq.SPEECH_TO_TEXT_MODELS},
}
OLD_NAMES = {"Groq Whisper (online, uses no memory here)": "Groq Whisper large v3 turbo (online, faster)"}
GROQ_SECONDS = 600  # longest sound sent to Groq in one request (its file limit is about 13 minutes)
DEFAULT_SPEECH_MODEL = "Parakeet (more accurate, English)"


def speech_models() -> list[str]:
    """The speech models whose files are in the models folder."""
    root = model_root()
    return [
        name
        for name, (folder, files) in SPEECH_MODELS.items()
        if all((root / folder / file).is_file() for file in files)
        and (name != WHISPER or WHISPER_PROGRAM.is_file())
    ]


def local_speech_models() -> list[str]:
    return [name for name in speech_models() if name not in groq.SPEECH_TO_TEXT_MODELS]


def chain_speech_models() -> list[str]:
    """The speech models a fallback list may hold: the local ones here, and Groq's when a key is saved."""
    return [name for name in speech_models() if name not in groq.SPEECH_TO_TEXT_MODELS or groq.has_key()]


def default_speech_chain() -> list[str]:
    """Without a chain in the settings: the first local model, as before there was a chain (Whisper last)."""
    local = [name for name in local_speech_models() if name != WHISPER] or local_speech_models()
    return local[:1]


# After Groq refuses for its limit it is not asked again for this long at least; 2 minutes after other failures.
GROQ_LIMIT_HOLD_SECONDS = 30 * 60
GROQ_FAILURE_HOLD_SECONDS = 2 * 60


class WhisperHelper:
    """Runs Whisper in a helper program (whisper.cpp) that keeps the model on the graphics card.

    Whisper is far too slow on the processor here, and the model file is in the
    format of that program, so the app talks to it over a local address.
    """

    def __init__(self, model: Path, threads: int) -> None:
        if not WHISPER_PROGRAM.is_file():
            raise FileNotFoundError(f"The Whisper program is missing: {WHISPER_PROGRAM}")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self._address = f"http://127.0.0.1:{port}"
        log_dir = Path(os.environ.get("LOCALAPPDATA", ".")) / "voice-hub"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log = open(log_dir / "whisper.log", "w", encoding="utf-8", errors="replace")
        self._process = subprocess.Popen(
            [str(WHISPER_PROGRAM), "-m", str(model), "-l", "en", "--host", "127.0.0.1", "--port", str(port), "-t", str(threads)],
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
        self.recognize(np.zeros(SAMPLE_RATE, dtype=np.float32))  # the first run is slow; do it now

    def recognize(self, samples: np.ndarray) -> str:
        sound = io.BytesIO()
        with wave.open(sound, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(SAMPLE_RATE)
            file.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
        # Whisper always studies 30 seconds of sound, even for one word. Telling it how
        # long the sound really is makes short sentences several times faster.
        seconds = len(samples) / SAMPLE_RATE
        fields = {
            "response_format": "json",
            "temperature": "0.0",
            "no_timestamps": "true",
            "suppress_nst": "true",
            # Below 512 it starts repeating words on short sentences (tested).
            "audio_ctx": str(min(1500, max(512, int(seconds * 50) + 100))),
        }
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
    def __init__(
        self, model: str = DEFAULT_SPEECH_MODEL, language: str = "en", threads: int = 4, pause_seconds: float = 0.45
    ) -> None:
        root = model_root()
        model = OLD_NAMES.get(model, model)
        if model not in SPEECH_MODELS:
            model = DEFAULT_SPEECH_MODEL
        folder, files = SPEECH_MODELS[model]
        vad_model = root / "silero" / "silero_vad.onnx"
        for path in [root / folder / file for file in files] + [vad_model]:
            if not path.is_file():
                raise FileNotFoundError(f"Speech model file is missing: {path}")
        self.model = model
        folder_path = root / folder

        self._whisper: WhisperHelper | None = None
        self._recognizer = None
        self._threads = threads
        self._language = language
        self._backups: dict[str, Transcriber] = {}  # fallback models, loaded only when one is needed
        self.fallback = True  # a model that fails hands over to the next one of `chain`
        self.chain: list[str] = []  # fallbacks in order (settings: speech_chain); empty: default_speech_chain()
        self.on_model = lambda name: None  # called when the model in use changes
        self.last_model = ""
        self._groq_until = 0.0  # time.monotonic() before which Groq is not asked
        self.online = model in groq.SPEECH_TO_TEXT_MODELS
        # With Groq: send the whole recording once at the end (one request, less quota)
        # instead of each sentence when the speaker pauses.
        self.send_at_end = True
        self._held: list[np.ndarray] = []
        # Whisper needs seconds per sentence here, and Groq would be asked again and again,
        # so guessing while the user speaks is off for both.
        self.live_preview = model != WHISPER and not self.online
        if self.online:
            pass
        elif model == WHISPER:
            self._whisper = WhisperHelper(folder_path / files[0], threads)
        elif folder == "sensevoice-onnx":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder_path / "model.int8.onnx"),
                tokens=str(folder_path / "tokens.txt"),
                num_threads=threads,
                language=language,
                use_itn=True,  # adds punctuation and writes numbers as digits
            )
        else:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(folder_path / "encoder.int8.onnx"),
                decoder=str(folder_path / "decoder.int8.onnx"),
                joiner=str(folder_path / "joiner.int8.onnx"),
                tokens=str(folder_path / "tokens.txt"),
                num_threads=threads,
                model_type="nemo_transducer",
            )

        vad_config = sherpa_onnx.VadModelConfig()
        vad_config.silero_vad.model = str(vad_model)
        vad_config.silero_vad.threshold = 0.5
        vad_config.silero_vad.min_silence_duration = pause_seconds
        vad_config.silero_vad.min_speech_duration = 0.25
        # A sentence ends when the speaker pauses. This is only a safety cut for
        # someone who talks for minutes without any gap.
        vad_config.silero_vad.max_speech_duration = MAX_SENTENCE_SECONDS
        vad_config.sample_rate = SAMPLE_RATE
        self.window_size = vad_config.silero_vad.window_size
        self._vad = sherpa_onnx.VoiceActivityDetector(
            vad_config, buffer_size_in_seconds=MAX_SENTENCE_SECONDS + 60
        )
        self._pending = np.zeros(0, dtype=np.float32)
        # Audio of the sentence being spoken right now, used for the live preview.
        self._current = np.zeros(0, dtype=np.float32)
        self._lead_in = int(0.5 * SAMPLE_RATE)  # audio kept from before speech starts
        self.reset()

    def reset(self) -> None:
        self._held = []
        self._heard = np.zeros(0, dtype=np.float32)  # sound since the end of the last sentence
        self._heard_from = 0  # sample number of the first sample in `_heard`
        self._sentences_seen = 0
        self._vad.reset()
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
        if not self.live_preview or not self._vad.is_speech_detected() or len(self._current) < self._lead_in:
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
        """Stops the helper program, if this model uses one."""
        if self._whisper is not None:
            self._whisper.close()
            self._whisper = None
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
        if name in groq.SPEECH_TO_TEXT_MODELS:
            return groq.transcribe(samples, SAMPLE_RATE, name, self._language)
        if name not in self._backups:
            log.info("loading %s as a fallback", name)
            self._backups[name] = Transcriber(name, self._language, self._threads)
        return self._backups[name]._recognize_own(samples)

    def _recognize_own(self, samples: np.ndarray) -> str:
        if self.online:
            return groq.transcribe(samples, SAMPLE_RATE, self.model, self._language)
        if self._whisper is not None:
            return self._whisper.recognize(samples)
        stream = self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()
