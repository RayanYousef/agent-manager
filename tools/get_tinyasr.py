"""Downloads TinyASR from its makers (Telegram), checks every file, builds its library, and puts it in place.

    uv run python tools/get_tinyasr.py
    uv run python tools/get_tinyasr.py --from C:/some/folder     takes files that are downloaded already from there

It downloads about 72 MB, 94 MB stay, and it takes two minutes. No account and no accepting of terms is needed. Versions are
fixed, so a later change by the makers does not change what is installed. Restart Agent Manager afterwards.

The makers release no library for Windows, only its source code. So it is built here, unchanged. That needs Rust (rustup.rs) and
the free Visual Studio Build Tools with "Desktop development with C++". It uses no other code and no network while it is built.
Models and library: Apache-2.0.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import tinyasr  # noqa: E402
from get_cohere import get, right  # noqa: E402

HUB = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models/"
MODELS = {  # SHA-256 of the packed file from the page of the makers, and of the file inside
    tinyasr.ARABIC_PACK: ("ab77dcb6a17fd2b4b0d0ecf1534f6b1147ab28dbabcd6e5a4c4340bdd5eeb4e3", "9d7104277ee5cb5e6e2b66ad135ea1eea841ea43b1eb4108227e1ad47bcfaf41"),
    tinyasr.ENGLISH_PACK: ("5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53", "78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69"),
    tinyasr.FINDER: ("40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876", "fd4535843d26625a3267b5ca269e145007c62188da718672930bb409653e64bc"),
    tinyasr.SPEECH_FINDER: ("4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13", "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"),
}
# Only the files that are built: everything together is over 260 MB.
SOURCE = "https://raw.githubusercontent.com/dkaraush/tinyasr/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/"
SOURCE_FILES = """
Cargo.toml LICENSE README.md include/tinyasr.h include/tinylid.h src/compat.rs src/context.rs src/fbank.rs src/ffi.rs
src/file.rs src/kernels.rs src/lib.rs src/lid/ffi.rs src/lid/gemm.rs src/lid/mod.rs src/model.rs src/no_std_runtime.rs
src/onnx.rs src/par.rs src/pool.rs src/session.rs src/text.rs src/tinypar.rs src/vad.rs src/zapformer.rs
""".split()
SOURCE_SHA256 = "42502072758e9e541855c955553c66e3f5a56f6465881ecd8ed8d41acde317bf"  # of all of them, see `source`
BUILD = ("rustc", "--release", "--lib", "--features", "c-api", "--crate-type", "cdylib", "--offline")


def source(folder: Path) -> None:
    """The source code of the library in `folder`, checked."""
    def fetch(name: str) -> bytes:
        with urlopen(SOURCE + name, timeout=60) as answer:
            return answer.read()

    with ThreadPoolExecutor(6) as pool:
        files = dict(zip(SOURCE_FILES, pool.map(fetch, SOURCE_FILES)))
    listed = "".join(f"{name} {hashlib.sha256(data).hexdigest()}\n" for name, data in files.items())
    if hashlib.sha256(listed.encode()).hexdigest() != SOURCE_SHA256:
        raise SystemExit("The source code of TinyASR is not the one that was checked. Nothing was installed. Run this again.")
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)


def build(work: Path) -> None:
    cargo = shutil.which("cargo") or shutil.which("cargo", path=str(Path.home() / ".cargo" / "bin"))
    if cargo is None:
        raise SystemExit("TinyASR needs Rust to be built. Get it from https://rustup.rs. Nothing was installed.")
    source(work / "source")
    print("Building the library, about a minute ...", flush=True)
    done = subprocess.run([cargo, *BUILD], cwd=work / "source", env={**os.environ, "CARGO_TARGET_DIR": str(work / "made")},
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    made = work / "made" / "release" / "tinyasr.dll"
    if done.returncode or not made.is_file():
        raise SystemExit(f"The library could not be built. Nothing was installed.\n{done.stderr[-2000:]}")
    tinyasr.LIBRARY.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(work / "source" / "LICENSE", tinyasr.LIBRARY.with_name("LICENSE"))
    shutil.copyfile(made, tinyasr.LIBRARY)


def main(arguments: list[str]) -> None:
    ready = Path(arguments[1]) if arguments[:1] == ["--from"] and len(arguments) == 2 else None
    if arguments and ready is None:
        raise SystemExit(__doc__)
    folder = ROOT / "models" / "speech-to-text" / "tinyasr"
    with tempfile.TemporaryDirectory(prefix="tinyasr-", ignore_cleanup_errors=True) as made:
        work = Path(made)
        if not tinyasr.installed():
            build(work)
        for name, (packed_sha256, sha256) in MODELS.items():
            if right(folder / name, sha256):
                continue
            folder.mkdir(parents=True, exist_ok=True)
            packed, part = get(f"{HUB}{name}.gz", packed_sha256, work / f"{name}.gz", ready), folder / f"{name}.part"
            with gzip.open(packed) as opened, part.open("wb") as file:
                shutil.copyfileobj(opened, file, 1 << 20)
            if not right(part, sha256):
                part.unlink()
                raise SystemExit(f"{name} could not be unpacked. Run this again.")
            part.replace(folder / name)
    print(f"TinyASR: {tinyasr.LIBRARY} and {folder}")


if __name__ == "__main__":
    main(sys.argv[1:])
