"""Puts the parts that recognise the owner's word by its sound (name_sound.py) into engines/name-sound.

    uv run python tools/get_name_sound.py            # the three models, 32 MB
    uv run python tools/get_name_sound.py --talk     # also the examples of other people's talk: downloads 580 MB, 30 MB stay

No account and no accepting of terms is needed. The models: Google's speech embedding, Apache-2.0, in the form the
openWakeWord project made of it (its own ready-made words, which are for non-commercial use only, are not used), and the
voice print by WeSpeaker, Apache-2.0, learned from VoxCeleb (CC BY 4.0), which tells the owner from other people.
The talk: FLEURS by Google, CC BY 4.0, people reading aloud in Egyptian Arabic and English. Only its numbers and three
minutes of sound are kept. ONNX Runtime comes with tools/get_tiny_voca.py.
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import name_sound  # noqa: E402

MODELS = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
SHA256 = {name_sound.TONES: "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f", name_sound.NUMBERS: "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f"}
VOICE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx"
WANTED = {**{name: (MODELS + name, wanted) for name, wanted in SHA256.items()},
          "voice.onnx": (VOICE, "00eddc01af58afef93d870df1138e41711619b4b7c1c505b48106ee003daa833")}
TALK = "https://huggingface.co/datasets/google/fleurs/resolve/main/data/"
PARTS = ("ar_eg/audio/dev", "en_us/audio/dev", "ar_eg/audio/test")
SOUND_FILES, SOUND_SECONDS = 10, 6  # of each part, kept as sound for `Rooms`


def fetch(address: str) -> bytes:
    print("downloading", address)
    with urllib.request.urlopen(address, timeout=60) as answer:
        return answer.read()


def put(name: str, data: bytes) -> None:
    name_sound.ENGINE.mkdir(parents=True, exist_ok=True)
    new = name_sound.ENGINE / (name + ".new")
    new.write_bytes(data)
    os.replace(new, name_sound.ENGINE / name)


def samples(data: bytes) -> np.ndarray:
    """The sound of one of these files: 16 kHz, one channel, float32."""
    at = data.index(b"data") + 8
    return np.frombuffer(data[at:len(data) - (len(data) - at) % 4], "<f4").astype(np.float32)


def make_talk() -> None:
    models, chance = name_sound.Numbers(2), np.random.default_rng(0)
    numbers, sound = [], []
    for part in PARTS:
        with tarfile.open(fileobj=io.BytesIO(fetch(f"{TALK}{part}.tar.gz"))) as archive:
            talks = [samples(archive.extractfile(member).read()) for member in archive.getmembers() if member.name.endswith(".wav")]
        talks = [talk / max(1e-4, np.abs(talk).max()) for talk in talks]
        numbers += [models.of(np.concatenate([np.zeros(8000, np.float32), talk * 0.3])).astype(np.float16) for talk in talks]
        sound += [talks[at][:SOUND_SECONDS * name_sound.RATE] * 0.5 for at in chance.choice(len(talks), SOUND_FILES, replace=False)]
    made = io.BytesIO()
    np.savez_compressed(made, numbers=np.concatenate(numbers), ends=np.cumsum([len(each) for each in numbers]),
                        sound=(np.concatenate(sound) * 32767).astype(np.int16))
    put(name_sound.TALK, made.getvalue())


def main() -> None:
    for name, (address, wanted) in WANTED.items():
        path = name_sound.ENGINE / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == wanted:
            continue
        data = fetch(address)
        if hashlib.sha256(data).hexdigest() != wanted:
            sys.exit(f"{name} is not the file that was tested. Nothing was changed.")
        put(name, data)
    if "--talk" in sys.argv:
        make_talk()
    print("Everything is there." if name_sound.installed() else "Still missing: the talk (run again with --talk), or ONNX Runtime (tools/get_tiny_voca.py).")


if __name__ == "__main__":
    main()
