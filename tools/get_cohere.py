"""Downloads the Cohere Transcribe 2 speech models and the program that runs them, checks every file, and puts them in place.

    uv run python tools/get_cohere.py            both models
    uv run python tools/get_cohere.py nano       one of them: nano (386 MB) or large (1.7 GB)
    uv run python tools/get_cohere.py --from C:/some/folder     takes files that are downloaded already from there

The program (transcribe.cpp) is a download of 261 MB, about 310 MB stay. Models: Apache 2.0, program: MIT. No account
and no accepting of terms is needed. Versions are fixed, so a later change by a maker does not change what is installed.
An interrupted download goes on where it stopped. NVIDIA's files come from the Whisper program or from OmniVoice; without
them the models run on the built-in graphics only. Restart Agent Manager afterwards.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cohere import LIBRARY, NATIVE  # noqa: E402

HUB = "https://huggingface.co/handy-computer"
# address, SHA-256 from the page of the maker
PYTHON_PART = ("https://files.pythonhosted.org/packages/a0/92/2350316ca99dde116d9e596161ad06df46899e982db027a5da379b22cb34/"
               "transcribe_cpp-0.6.0-py3-none-any.whl", "332a5bd73a62b6d63d6b2f06e4b52d9b3c2322de3674ba34609e75947cfae6b1")
PROGRAM = ("https://github.com/handy-computer/transcribe.cpp/releases/download/v0.6.0/"
           "transcribe_cpp_native_cu12-0.6.0-py3-none-win_amd64.whl", "7dc835d3bc2225746e726c6b5b9e71158e86276e80ee2fee93019363e07b7bbc")
MODELS = {
    "nano": ("cohere-transcribe-2-nano",
             f"{HUB}/cohere-transcribe-2.0-nano-gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11/cohere-transcribe-2.0-nano-Q5_K_M.gguf",
             "b4777c482d026ef4f9b9df26692e41abf0a214cf4324ebbee86756e97c16286f"),
    "large": ("cohere-transcribe-2",
              f"{HUB}/cohere-transcribe-2.0-gguf/resolve/c5ee570b152bafdede71a08da15a10526d889209/cohere-transcribe-2.0-Q5_K_M.gguf",
              "dc4636fdfaee6f073eedc9f596277571b0d8ae978d5cb350aea1b68f9b1d6c72"),
}


def right(file: Path, sha256: str) -> bool:
    if not file.is_file():
        return False
    with file.open("rb") as opened:
        return hashlib.file_digest(opened, "sha256").hexdigest() == sha256


def get(url: str, sha256: str, target: Path, ready: Path | None) -> Path:
    """The checked file at `target`: the one that is there, a copy of one in the folder `ready`, or a download."""
    if right(target, sha256):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    known = next((file for file in ready.iterdir() if file.suffix == target.suffix and right(file, sha256)), None) if ready else None
    if known is not None:
        shutil.copyfile(known, part)
    else:
        have = part.stat().st_size if part.is_file() else 0
        request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(request, timeout=60) as answer, part.open("ab" if answer.status == 206 else "wb") as file:
            shutil.copyfileobj(answer, file, 1 << 20)
    if not right(part, sha256):
        part.unlink()
        raise SystemExit(f"{target.name} is not the file its makers released. It was not installed. Run this again.")
    part.replace(target)
    return target


def program(ready: Path | None) -> None:
    if (NATIVE / "transcribe.dll").is_file():
        return
    with tempfile.TemporaryDirectory() as folder:
        for (url, sha256), inside, target in ((PYTHON_PART, "transcribe_cpp/", LIBRARY / "transcribe_cpp"),
                                              (PROGRAM, "transcribe_cpp_native_cu12/_native/", NATIVE)):
            with zipfile.ZipFile(get(url, sha256, Path(folder) / url.rpartition("/")[2], ready)) as packed:
                target.mkdir(parents=True, exist_ok=True)
                # transcribe.dll comes last: the app takes it as the sign that everything is there.
                for name in sorted(packed.namelist(), key=lambda name: name.endswith("/transcribe.dll")):
                    file = Path(name).name
                    if name == inside + file and file:
                        with packed.open(name) as source, (target / file).open("wb") as made:
                            shutil.copyfileobj(source, made)
                    elif "/licenses/" in name and file:
                        (LIBRARY / file).write_bytes(packed.read(name))
    print(f"Program: {LIBRARY}")


def main(arguments: list[str]) -> None:
    ready = None
    if "--from" in arguments:
        at = arguments.index("--from")
        ready = Path(arguments[at + 1])
        del arguments[at:at + 2]
    wanted = arguments or list(MODELS)
    if any(name not in MODELS for name in wanted):
        raise SystemExit("Name nano, large, or nothing for both.")
    program(ready)
    for name in wanted:
        folder, url, sha256 = MODELS[name]
        print(f"{name}: {get(url, sha256, ROOT / 'models' / 'speech-to-text' / folder / url.rpartition('/')[2], ready)}")


if __name__ == "__main__":
    main(sys.argv[1:])
