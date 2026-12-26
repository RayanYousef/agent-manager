"""The Phonon, Pocket TTS and Tiny Voca voices: where their files are, which voices they have, and how they are run.

All are small, run on the processor and need no internet once installed (tools/get_voices.py, tools/get_tiny_voca.py).
- Phonon (Gradium) runs inside this program, with its makers' package `ptts`.
- Pocket TTS (Kyutai) runs in its makers' own small program, which this file starts and asks over a local address.
  It comes in several sizes; each is a source of its own, with the same voices.
- Tiny Voca reads Egyptian Arabic, also with English words in it. It runs in a helper process, see tinyvoca.py.

The first two hand out the sound of a sentence while they are still making it. `Pieces` cuts that into parts to play.
"""
from __future__ import annotations

import functools
import json
import logging
import os
import socket
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

import tinyvoca

log = logging.getLogger("voice-models")

ROOT = Path(__file__).resolve().parent
VOICES_ROOT = ROOT / "models" / "text-to-speech"
PHONON_DIR = VOICES_ROOT / "phonon-31m-en"
POCKET_DIR = VOICES_ROOT / "pocket-tts"
POCKET_PROGRAM = ROOT / "engines" / "pocket-tts" / "pocket-tts.exe"
POCKET_REPO = "kyutai/pocket-tts-without-voice-cloning"
# Voices and models must be of the same time: the voices the program itself asks for belong to older models.
POCKET_REVISION = "0fc18535ef60b43603130f82832a2b6dbbe6b04b"

RATE = 24000  # samples a second, for all of them
THREADS = 2  # enough for three times as fast as speech, and leaves the processor to a game
START_SECONDS = 40  # a Pocket TTS program that does not answer by then is stopped
ANSWER_SECONDS = 20  # the same for the next bit of sound

# Name shown: the makers' file. The accents are from the records of the recordings the voices were made from.
# Where those say nothing about the accent, only the gender is shown.
POCKET_VOICES = {
    "Anna (British, female)": "anna", "Caro Davy (British, female)": "caro_davy", "Fantine (British, female)": "fantine",
    "Vera (British, female)": "vera",
    "Charles (British, male)": "charles", "Paul (British, male)": "paul", "Peter Yearsley (British, male)": "peter_yearsley",
    "Stuart Bell (British, male)": "stuart_bell",
    "Eponine (Scottish, female)": "eponine",
    "Eve (American, female)": "eve", "Jane (American, female)": "jane", "Mary (American, female)": "mary",
    "Bill Boerst (American, male)": "bill_boerst", "George (American, male)": "george", "Michael (American, male)": "michael",
    "Azelma (Canadian, female)": "azelma",
    "Alba (female)": "alba", "Cosette (female)": "cosette",
    "Javert (male)": "javert", "Jean (male)": "jean", "Marius (male)": "marius",
}


@dataclass(frozen=True)
class VoiceModel:
    key: str  # its name in the settings and the API, as in model_memory.MODELS
    source: str  # the first part of its voice names
    note: str
    folder: Path
    makers_name: str = ""  # Pocket TTS: the folder of this size at its makers
    arabic: bool = False  # it reads Arabic
    compact: bool = True  # Pocket TTS: numbers of 8 bits, which is faster and takes half the memory

    @property
    def prefix(self) -> str:
        return self.source + ": "

    @property
    def is_pocket(self) -> bool:
        return bool(self.makers_name)

    def voices(self) -> dict[str, str]:
        """Name shown: the model's own name for it."""
        if self.arabic:
            return tinyvoca.VOICES
        return POCKET_VOICES if self.is_pocket else phonon_voices(self.folder)

    def available(self) -> bool:
        if self.arabic:
            return tinyvoca.installed()
        if self.is_pocket:
            return POCKET_PROGRAM.is_file() and (self.folder / "config.yaml").is_file()
        return (self.folder / "model.q8.gguf").is_file() and bool(self.voices())

    def start(self) -> Phonon | Pocket | tinyvoca.TinyVoca:
        """Loads it. Takes about a second or less. Tiny Voca loads by itself in about three."""
        if self.arabic:
            return tinyvoca.TinyVoca()
        return Pocket(self) if self.is_pocket else Phonon(self.folder)


_SAME_SPEED = "The speed setting does not change it."
VOICE_MODELS = (
    VoiceModel("phonon", "Phonon", "Natural voices with American and British accents, and some characters. Light and quick, "
               "runs on the processor.", PHONON_DIR),
    VoiceModel("pocket", "Pocket TTS", f"Natural voices with several accents. Light and quick, runs on the processor. {_SAME_SPEED}",
               POCKET_DIR / "english", "english"),
    VoiceModel("pocket-18m", "Pocket-18M", f"The same voices as Pocket TTS in a smaller model. Runs on the processor. {_SAME_SPEED}",
               POCKET_DIR / "english-18m", "english_18m_2026-10"),
    VoiceModel("pocket-7m", "Pocket-7M", f"The same voices as Pocket TTS in a much smaller model. Runs on the processor. {_SAME_SPEED}",
               POCKET_DIR / "english-7m", "english_7m_2026-10"),
    VoiceModel("pocket-2m", "Pocket-2M", "The same voices as Pocket TTS in the smallest model: the lightest, and the least natural of "
               f"the four. Runs on the processor. {_SAME_SPEED}", POCKET_DIR / "english-2m", "english_2m_2026-10",
               compact=False),  # its layers are too small for that
    VoiceModel("tiny-voca", "Tiny-Voca (Egyptian)", "Egyptian Arabic voices, also with English words in the sentence. Very light and quick, "
               "runs on the processor. For Arabic text only.", tinyvoca.MODEL_DIR, arabic=True),
)


def installed_models() -> list[VoiceModel]:
    return [model for model in VOICE_MODELS if model.available()]


def model_of(voice: str) -> VoiceModel | None:
    """The model of a full voice name, when it is installed and has that voice."""
    return next((model for model in VOICE_MODELS
                 if voice.startswith(model.prefix) and model.available() and voice[len(model.prefix):] in model.voices()), None)


@functools.cache
def phonon_voices(folder: Path) -> dict[str, str]:
    """The voices of an installed Phonon model: American, then British, then the characters."""
    try:
        lines = (folder / "voices.jsonl").read_text(encoding="utf-8").splitlines()
        voices = [json.loads(line) for line in lines if line.strip()]
    except (OSError, ValueError):
        return {}
    accents = {"en-us": "American", "en-gb": "British"}
    order = [*accents, "characters"]
    voices.sort(key=lambda voice: (order.index(voice["locale"]) if voice["locale"] in order else len(order), voice["gender"], voice["name"]))
    return {f"{voice['name']} ({accents[voice['locale']]}, {voice['gender']})" if voice["locale"] in accents
            else f"{voice['name']} (character)": voice["name"] for voice in voices}


# ---- Phonon ----

# How much faster Phonon speaks for a change of its own setting for length (measured, 25 December 2026).
PHONON_SPEEDS = ((0.86, 0.4), (0.90, 0.2), (1.0, 0.0), (1.14, -0.2), (1.28, -0.4), (1.43, -0.6))


def phonon_length(speed: float) -> float:
    speeds, lengths = zip(*PHONON_SPEEDS)
    return round(float(np.interp(speed, speeds, lengths)), 3)


class Phonon:
    running = True  # it is part of this program

    def __init__(self, folder: Path) -> None:
        import ptts

        ptts.set_num_threads(THREADS)
        self._tts = ptts.TTS(str(folder), lang="en", quant="q8", voice_catalog=str(folder))
        self._length = 0.0
        for _part in self.stream("Ready.", next(iter(phonon_voices(folder).values())), 1.0):
            pass  # the first run is slow; do it now

    def stream(self, text: str, voice: str, speed: float) -> Iterator[np.ndarray]:
        length = phonon_length(speed)
        if length != self._length:
            self._tts.set_conditions({"duration_delta": length})
            self._length = length
        with self._tts.stream(text, voice=voice) as sound:  # leaving it early stops the making
            for part in sound:
                yield np.array(part, dtype=np.float32)

    def close(self) -> None:
        self._tts = None


# ---- Pocket TTS ----

def pocket_voice_file(makers_name: str, voice: str) -> Path:
    """Where the program looks for a voice: laid out as Hugging Face's own store, so it never goes online for it."""
    store = POCKET_DIR / "voices" / "hub" / f"models--{POCKET_REPO.replace('/', '--')}" / "snapshots" / POCKET_REVISION
    return store / "languages" / makers_name / "embeddings" / f"{voice}.safetensors"


class Pocket:
    """Runs one size of Pocket TTS in its makers' program, which ends with this one."""

    def __init__(self, model: VoiceModel) -> None:
        from transcriber import _stop_with_app, app_folder  # here, because that module is slow to import

        self._size = model.makers_name
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self._address = f"http://127.0.0.1:{port}"
        nowhere = "http://127.0.0.1:9"  # everything it needs is here: it must not wait for the internet, or use an account
        surroundings = {key: value for key, value in os.environ.items() if not key.startswith(("HF_", "HUGGING"))}
        surroundings |= {"HF_HOME": str(POCKET_DIR / "voices"), "HF_TOKEN_PATH": str(POCKET_DIR / "no-account"),
                         "HF_ENDPOINT": nowhere, "HTTPS_PROXY": nowhere, "RAYON_NUM_THREADS": str(THREADS)}
        with open(app_folder() / "pocket-tts.log", "w", encoding="utf-8", errors="replace") as log_file:
            self._process = subprocess.Popen(
                [str(POCKET_PROGRAM), "serve", "--host", "127.0.0.1", "--port", str(port), "--config", "config.yaml",
                 "--default-voice", str(pocket_voice_file(self._size, next(iter(POCKET_VOICES.values())))),
                 *(["--quantize"] if model.compact else [])],
                cwd=str(model.folder), env=surroundings, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        _stop_with_app(self._process)
        try:
            self._wait()
            for _part in self.stream("Ready.", next(iter(POCKET_VOICES.values())), 1.0):
                pass  # the first run is slow; do it now
        except BaseException:
            self.close()
            raise

    def _wait(self) -> None:
        deadline = time.monotonic() + START_SECONDS
        while True:
            if not self.running:
                raise RuntimeError("the Pocket TTS program stopped while loading, see pocket-tts.log")
            try:
                urllib.request.urlopen(self._address + "/health", timeout=1).close()
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise RuntimeError("the Pocket TTS program did not start in time, see pocket-tts.log") from None
                time.sleep(0.05)

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def stream(self, text: str, voice: str, speed: float) -> Iterator[np.ndarray]:
        """`speed` is not used: the model has no setting for it."""
        if not pocket_voice_file(self._size, voice).is_file():
            raise FileNotFoundError(f"The Pocket TTS voice {voice} is not installed")
        wanted = f"hf://{POCKET_REPO}/languages/{self._size}/embeddings/{voice}.safetensors@{POCKET_REVISION}"
        form = urllib.parse.urlencode({"text": text, "voice_url": wanted}).encode()
        with urllib.request.urlopen(self._address + "/tts", form, timeout=ANSWER_SECONDS) as answer:  # closing it early stops the making
            head = answer.read(44)
            if head[:4] != b"RIFF" or int.from_bytes(head[24:28], "little") != RATE:
                raise RuntimeError("Pocket TTS did not answer with the sound that was expected")
            rest = b""
            while data := answer.read1(65536):
                data = rest + data
                whole = len(data) // 2 * 2
                rest = data[whole:]
                if whole:
                    yield np.frombuffer(data[:whole], dtype="<i2").astype(np.float32) / 32768

    def close(self) -> None:
        if self.running:
            self._process.kill()
            self._process.wait(timeout=5)


# ---- playing a sentence while it is made ----

QUIET = 0.01  # softer than this is silence
LEAD_SILENCE = 0.05  # seconds of silence kept before the first sound
END_SILENCE = 0.2  # and after the last, as the breath between two sentences
FIRST_PIECE = 0.24  # seconds of sound that must be there before the first piece is played
PIECE = 0.1  # and for every piece after it
LETTERS_A_SECOND = 14  # how fast text is read, roughly
STEP = 120  # pieces end at a multiple of this: the blocks in which speaker.strength follows the voice
AROUND = 3 * STEP  # how far the strength of a sample depends on its neighbours


class Pieces:
    """Collects the sound of one sentence and cuts it into pieces, without the silence around it.

    `add` and `end` return the samples that can be played now, as (all sound so far, start, end), or None.
    When the sound is made more slowly than it plays, the first piece waits until the rest cannot run out.
    """

    def __init__(self, letters: int, pace: float) -> None:
        self.sound = np.zeros(0, dtype=np.float32)
        self._raw = np.zeros(0, dtype=np.float32)  # what is not in `sound` yet: silence that may be the end
        self._guess = letters / LETTERS_A_SECOND
        self._pace = pace  # seconds of sound made in a second; from the last sentence until this one can tell
        self._first = 0.0
        self._made = self._made_first = 0
        self._given = 0

    @property
    def pace(self) -> float:
        taken = time.monotonic() - self._first
        made = (self._made - self._made_first) / RATE
        return made / taken if made > 0.5 and taken > 0 else self._pace

    def add(self, part: np.ndarray) -> tuple[np.ndarray, int, int] | None:
        if not self._made:
            self._first, self._made_first = time.monotonic(), len(part)
        self._made += len(part)
        raw = np.concatenate((self._raw, part))
        loud = np.flatnonzero(np.abs(raw) > QUIET)
        if not len(loud):
            self._raw = raw if len(self.sound) else raw[-int(LEAD_SILENCE * RATE):]
            return None
        start = 0 if len(self.sound) else max(0, loud[0] - int(LEAD_SILENCE * RATE))
        self.sound = np.concatenate((self.sound, raw[start:loud[-1] + 1]))
        self._raw = raw[loud[-1] + 1:]
        ready = (len(self.sound) - AROUND) // STEP * STEP
        return self._give(ready) if ready - self._given >= self._needed() * RATE else None

    def _needed(self) -> float:
        if self._given:
            return PIECE
        return max(FIRST_PIECE, 1.15 * self._guess * (1 - self.pace))

    def end(self) -> tuple[np.ndarray, int, int] | None:
        if len(self.sound):
            self.sound = np.concatenate((self.sound, self._raw[:int(END_SILENCE * RATE)]))
        return self._give(len(self.sound))

    def _give(self, ready: int) -> tuple[np.ndarray, int, int] | None:
        start, self._given = self._given, max(ready, self._given)
        return (self.sound, start, ready) if ready > start else None
