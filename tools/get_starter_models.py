"""Downloads the three small models for a first start, checks them, and puts them in place: hearing and one voice.

    uv run python tools/get_starter_models.py            all three
    uv run python tools/get_starter_models.py --list     only says what it would download, and how much

They need no graphics card and no account. What is there already is not downloaded again. An interrupted download goes on
where it stopped. Restart the app afterwards. All other models are in docs/models.md.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


class Model(NamedTuple):
    about: str
    url: str
    size: int
    sha256: str
    place: Path  # the file, or the folder made from the archive
    needs: tuple[str, ...] = ()  # files that show that the folder is complete


STARTER = (
    Model("Silero, finds where speech starts and ends", f"{SOURCE}/asr-models/silero_vad.onnx", 643_854,
          "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", MODELS / "speech-to-text/silero/silero_vad.onnx"),
    Model("SenseVoice, speech to text", f"{SOURCE}/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2", 163_002_883,
          "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e", MODELS / "speech-to-text/sensevoice-onnx", ("model.int8.onnx", "tokens.txt")),
    Model("Kokoro, the voice", f"{SOURCE}/tts-models/kokoro-multi-lang-v1_0.tar.bz2", 349_894_751,
          "554078e536e7f426be00f3bda601307dbc26b3baa3607af962abe61fe167c25c", MODELS / "text-to-speech/kokoro-multi-lang-v1_0",
          ("model.onnx", "voices.bin", "tokens.txt", "espeak-ng-data")),
)


def there(model: Model) -> bool:
    return all((model.place / name).exists() for name in model.needs) if model.needs else model.place.is_file()


def megabytes(size: int) -> str:
    return f"{max(1, round(size / 1_000_000))} MB"


def download(model: Model, to: Path) -> None:
    """Goes on with a part that is there."""
    have = to.stat().st_size if to.exists() else 0
    if have < model.size:
        request = urllib.request.Request(model.url, headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(request, timeout=60) as answer, open(to, "ab" if answer.status == 206 else "wb") as file:
            done, shown = file.tell(), -1
            while block := answer.read(1 << 20):
                file.write(block)
                done += len(block)
                if (now := done * 10 // model.size) != shown:
                    shown = now
                    print(f"  {megabytes(done)} of {megabytes(model.size)}", flush=True)
    with open(to, "rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != model.sha256:
        to.unlink()
        raise SystemExit(f"The file is not the expected one, so it was deleted: {model.url}\nRun this again. If it happens twice, the file has changed at its source: see docs/models.md.")


def put(model: Model, file: Path) -> None:
    model.place.parent.mkdir(parents=True, exist_ok=True)
    if not model.needs:
        file.replace(model.place)
        return
    print("  unpacking, this takes a minute or two", flush=True)
    unpacked = file.with_suffix(".unpacked")
    shutil.rmtree(unpacked, ignore_errors=True)
    with tarfile.open(file) as packed:
        packed.extractall(unpacked, filter="data")
    if model.place.exists():
        raise SystemExit(f"{model.place} is there but not complete. Look into it, delete it, and run this again.")
    next(unpacked.iterdir()).replace(model.place)
    shutil.rmtree(unpacked, ignore_errors=True)
    file.unlink()


def main() -> None:
    missing = [model for model in STARTER if not there(model)]
    for model in STARTER:
        print(f"{model.about}: {megabytes(model.size) if model in missing else 'is there'}")
    if not missing:
        return
    print(f"To download: {megabytes(sum(model.size for model in missing))}, into {MODELS}")
    if "--list" in sys.argv[1:]:
        return
    parts = MODELS / ".download"
    parts.mkdir(parents=True, exist_ok=True)
    for model in missing:
        print(model.about, flush=True)
        file = parts / model.url.rsplit("/", 1)[1]
        try:
            download(model, file)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise SystemExit(f"The download stopped: {error}\nRun this again, it goes on from here.") from None
        put(model, file)
    shutil.rmtree(parts, ignore_errors=True)
    print("Ready. Restart Agent Manager if it is running.")


if __name__ == "__main__":
    main()
