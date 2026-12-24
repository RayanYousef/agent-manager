"""Groq: speech to text and text to speech on Groq's servers instead of this computer.

Nothing is loaded on this PC for it, so it uses no memory and no graphics card.
The sound or text is sent to Groq over the internet while it is in use.

The key is kept in the Windows password store (Credential Manager), never in settings.json.
"""
from __future__ import annotations

import ctypes
import io
import json
import logging
import re
import urllib.error
import urllib.request
import uuid
import wave
from ctypes import wintypes
from typing import Callable

import numpy as np

log = logging.getLogger("groq")

ADDRESS = "https://api.groq.com/openai/v1"
# Speech to text: name shown in the app -> Groq's model.
SPEECH_TO_TEXT_MODELS = {
    "Groq Whisper large v3 turbo (online, faster)": "whisper-large-v3-turbo",
    "Groq Whisper large v3 (online, more accurate)": "whisper-large-v3",
}
# Text to speech: voice source shown in the app -> (Groq's model, {voice shown: Groq's voice}).
VOICE_MODELS = {
    "Groq (English)": ("canopylabs/orpheus-v1-english", {
        "Autumn (female)": "autumn", "Diana (female)": "diana", "Hannah (female)": "hannah",
        "Austin (male)": "austin", "Daniel (male)": "daniel", "Troy (male)": "troy",
    }),
    "Groq (Arabic)": ("canopylabs/orpheus-arabic-saudi", {
        "Lulwa (female)": "lulwa", "Noura (female)": "noura", "Aisha (female)": "aisha",
        "Abdullah (male)": "abdullah", "Fahad (male)": "fahad", "Sultan (male)": "sultan",
    }),
}
MOST_LETTERS = 200  # Groq speaks at most this many letters per request
# Groq pads every answer with silence: about 0.7 s before the words and 0.45 s after. Between
# pieces that is a long hole, so it is cut down to a natural pause.
QUIET = 0.005  # below this the sound counts as silence
KEEP_BEFORE = 0.08  # seconds of the silence kept before the words, so soft first sounds stay
KEEP_AFTER = 0.25  # and after them, as the pause before the next piece
CREDENTIAL = "voice-hub/groq"
AGENT = "voice-hub/1.0"  # some servers refuse Python's own name


class GroqError(OSError):
    retry_after: float | None = None
    code: int | None = None  # Groq's answer code, when it answered


class GroqLimit(GroqError):
    """Groq refused because a rate or daily limit is used up. `retry_after` is in seconds, when Groq says."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


# Told about every request for speech or text: report("groq-voice" or "groq-speech", None or the error).
# The app sets it to its service status; by default nobody listens.
report: Callable[[str, BaseException | None], None] = lambda service, error: None


def _told(service: str, error: BaseException | None) -> None:
    try:
        report(service, error)
    except Exception:
        log.exception("could not report the status of %s", service)


def retry_seconds(detail: str, header: str | None = None) -> float | None:
    """How long Groq asks to wait, from "try again in 1h2m3.5s" or a Retry-After header."""
    found = re.search(r"try again in ((?:\d+(?:\.\d+)?(?:ms|h|m|s))+)", detail)
    if found:
        units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
        return sum(float(n) * units[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", found.group(1)))
    try:
        return float(header) if header else None
    except ValueError:
        return None


# ---- the key, in the Windows password store ----

class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_Credential))]
_advapi.CredReadW.restype = wintypes.BOOL
_advapi.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
_advapi.CredWriteW.restype = wintypes.BOOL
_advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_advapi.CredDeleteW.restype = wintypes.BOOL
_advapi.CredFree.argtypes = [ctypes.c_void_p]
GENERIC = 1
LOCAL_MACHINE = 2  # kept for this Windows user on this PC


def read_key() -> str:
    found = ctypes.POINTER(_Credential)()
    if not _advapi.CredReadW(CREDENTIAL, GENERIC, 0, ctypes.byref(found)):
        return ""
    try:
        blob = ctypes.string_at(found.contents.CredentialBlob, found.contents.CredentialBlobSize)
        return blob.decode("utf-8")
    finally:
        _advapi.CredFree(found)


def save_key(key: str) -> None:
    key = key.strip()
    if not key:
        _advapi.CredDeleteW(CREDENTIAL, GENERIC, 0)
        return
    blob = key.encode("utf-8")
    buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    credential = _Credential(
        Type=GENERIC, TargetName=CREDENTIAL, CredentialBlobSize=len(blob),
        CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)), Persist=LOCAL_MACHINE,
        UserName="groq",
    )
    if not _advapi.CredWriteW(ctypes.byref(credential), 0):
        raise OSError(f"could not save the Groq key: {ctypes.WinError(ctypes.get_last_error())}")


def has_key() -> bool:
    return bool(read_key())


# ---- talking to Groq ----

def _send(path: str, body: bytes, content_type: str, timeout: float) -> bytes:
    key = read_key()
    if not key:
        raise GroqError("no Groq key is saved. Add it on the Models page.")
    request = urllib.request.Request(
        ADDRESS + path, data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": content_type, "User-Agent": AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except Exception:
            detail = detail[:200]
        if error.code == 401:
            raise GroqError("Groq did not accept the key. Check it on the Models page.") from None
        if error.code == 429:
            wait = retry_seconds(str(detail), error.headers.get("retry-after") if error.headers else None)
            raise GroqLimit(f"Groq answered 429: {detail}", wait) from None
        refused = GroqError(f"Groq answered {error.code}: {detail}")
        refused.code = error.code
        raise refused from None
    except OSError as error:
        raise GroqError(f"could not reach Groq: {getattr(error, 'reason', error)}") from None


def _wav(samples: np.ndarray, rate: int) -> bytes:
    sound = io.BytesIO()
    with wave.open(sound, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return sound.getvalue()


def transcribe(samples: np.ndarray, rate: int, model: str, language: str = "en", prompt: str = "", temperature: float = 0) -> str:
    """Spoken sound (float32, mono) to text. `model` is a name from SPEECH_TO_TEXT_MODELS.

    An empty `language` lets Groq find it out. `prompt` holds words it should spell a certain way.
    """
    fields = {"model": SPEECH_TO_TEXT_MODELS.get(model, model), "response_format": "json", "temperature": f"{temperature:g}"}
    if language:
        fields["language"] = language
    if prompt:
        fields["prompt"] = prompt
    mark = uuid.uuid4().hex
    body = b"".join(
        f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    )
    body += (
        f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode() + _wav(samples, rate) + f"\r\n--{mark}--\r\n".encode()
    try:
        answer = _send("/audio/transcriptions", body, f"multipart/form-data; boundary={mark}", timeout=30)
    except GroqError as error:
        _told("groq-speech", error)
        raise
    _told("groq-speech", None)
    text = json.loads(answer).get("text", "")
    text = re.sub(r"[\[(][^\])]*[\])]", " ", text)  # notes like [BLANK_AUDIO] or (music)
    return " ".join(text.split())


def pieces(sentence: str) -> list[str]:
    """Cuts a sentence into parts Groq accepts, at commas or spaces where it can."""
    out: list[str] = []
    rest = sentence.strip()
    while len(rest) > MOST_LETTERS:
        window = rest[:MOST_LETTERS]
        cut = max(window.rfind(", "), window.rfind("; "))
        cut = cut + 1 if cut > MOST_LETTERS // 3 else window.rfind(" ")
        if cut <= 0:
            cut = MOST_LETTERS
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return out


def trim(samples: np.ndarray, rate: int) -> np.ndarray:
    """Cuts Groq's silence around the words down to `KEEP_BEFORE` and `KEEP_AFTER`."""
    loud = np.flatnonzero(np.abs(samples) > QUIET)
    if len(loud) == 0:
        return samples
    start = max(0, loud[0] - int(rate * KEEP_BEFORE))
    end = min(len(samples), loud[-1] + 1 + int(rate * KEEP_AFTER))
    return samples[start:end]


def speak(text: str, source: str, voice: str) -> tuple[np.ndarray, int]:
    """Text (any length) to sound, as (samples, sample rate). `source` is a name from VOICE_MODELS."""
    model, voices = VOICE_MODELS[source]
    parts: list[np.ndarray] = []
    rate = 24000
    for piece in pieces(text):
        body = json.dumps({"model": model, "voice": voices.get(voice, voice),
                           "input": piece, "response_format": "wav"}).encode()
        try:
            answer = _send("/audio/speech", body, "application/json", timeout=60)
        except GroqError as error:
            _told("groq-voice", error)
            raise
        _told("groq-voice", None)
        with wave.open(io.BytesIO(answer)) as wav:
            frames = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
            if wav.getnchannels() > 1:
                frames = frames.reshape(-1, wav.getnchannels()).mean(axis=1)
            rate = wav.getframerate()
        parts.append(trim(frames.astype(np.float32) / 32768, rate))
    if not parts:
        return np.zeros(0, dtype=np.float32), rate
    return np.concatenate(parts), rate


def check() -> str:
    """Tries the saved key. Returns an empty string when it works, or what is wrong."""
    try:
        _send_get("/models")
        return ""
    except GroqError as error:
        return str(error)


def _send_get(path: str) -> bytes:
    key = read_key()
    if not key:
        raise GroqError("no Groq key is saved.")
    request = urllib.request.Request(ADDRESS + path, headers={"Authorization": f"Bearer {key}", "User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.read()
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise GroqError("Groq did not accept the key.") from None
        raise GroqError(f"Groq answered {error.code}.") from None
    except OSError as error:
        raise GroqError(f"could not reach Groq: {getattr(error, 'reason', error)}") from None
