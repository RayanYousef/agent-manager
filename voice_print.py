"""Is this the owner's voice? A voice print from the recordings of the teaching (teaching.py), made and kept on this PC, in memory only.

It is asked at the moment the word was recognised by its sound (name_sound.py) and before anything is shown or recorded.
Other people, videos and noises that only sounded like the word are ignored that way. The limit is generous: to miss the
owner is worse than to start once by mistake. The measurements are in docs/always-listening.md.

The model turns a voice into 512 numbers (WeSpeaker CAM++, Apache-2.0, 29 MB, from tools/get_name_sound.py). It runs on the
processor only when the word was recognised, for less than a tenth of a second.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np

from name_sound import ENGINE, RATE, TAKES, Rooms, _read, edges
from speech_library import sherpa_onnx

MODEL = ENGINE / "voice.onnx"
LIKE = 0.25  # from here on it may be the owner; a stricter level asks for more (strictness.py). Measured: 0.34 to 0.71 in the owner's room, twice 0.27 and 0.29. What was no word of the owner had 0.16 at most
SECONDS = (1.0, 0.65)  # before the end of the word. The shorter one has less of what somebody else said before it


def installed() -> bool:
    return MODEL.is_file()


def _one(numbers: np.ndarray) -> np.ndarray:
    return numbers / (np.linalg.norm(numbers) + 1e-9)


class VoicePrint:
    def __init__(self, folder: Path) -> None:
        """`folder`: the owner's takes."""
        self._folder = folder
        self._lock = threading.Lock()
        self._model: sherpa_onnx.SpeakerEmbeddingExtractor | None = None
        self._owner: np.ndarray | None = None

    def ready(self) -> None:
        """Reads the owner's takes. Takes about two seconds."""
        with self._lock:
            if self._owner is not None:
                return
            self._model = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=1))
            rooms, found = Rooms(np.random.default_rng(0), np.zeros(1)), []
            for take in json.loads((self._folder / TAKES).read_text("utf-8"))["takes"]:
                sound = _read(self._folder / take["file"])
                begin, end = edges(sound)
                said = slice(max(0, begin - 2000), end + 2000)
                # Each take as it is, and as it would sound in an echoing, noisy room: the owner is not always near.
                found.append(_one(self._numbers(sound[said]) + self._numbers(rooms.worse(sound)[said])))
            self._owner = _one(np.sum(found, axis=0))

    def _numbers(self, sound: np.ndarray) -> np.ndarray:
        stream = self._model.create_stream()
        stream.accept_waveform(RATE, (sound * (0.3 / max(1e-4, float(np.abs(sound).max())))).astype(np.float32))
        stream.input_finished()
        return _one(np.array(self._model.compute(stream)))

    def like(self, sound: np.ndarray) -> float:
        """How much the end of this sound is like the owner's voice, -1 to 1."""
        self.ready()
        with self._lock:
            return max(float(self._numbers(sound[-int(seconds * RATE):]) @ self._owner) for seconds in SECONDS)
