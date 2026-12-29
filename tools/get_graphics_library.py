"""Makes the speech library that can also use an NVIDIA graphics card, in engines/sherpa-onnx-gpu.

    uv run python tools/get_graphics_library.py

It is a copy of the installed sherpa-onnx on top of Microsoft's own build of the same ONNX Runtime version. The
ready-made GPU build of sherpa-onnx 1.13.8 is not used: it comes from other source code, and Kokoro sounds different
with it (it cuts sentences at commas). NVIDIA's files come from OmniVoice's environment. The download is 454 MB,
about 300 MB stay. Restart Agent Manager afterwards. To go back, delete the folder.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "engines" / "sherpa-onnx-gpu"
SHERPA = "1.13.8"  # built with the ONNX Runtime below; look at sherpa_onnx.onnxruntime_version before changing one of them
RUNTIME = "https://github.com/microsoft/onnxruntime/releases/download/v1.28.2/onnxruntime-win-x64-gpu_cuda12-1.28.2.zip"
RUNTIME_SHA256 = "5b5ceb06e90405c7de9acdaf5aa06d288768e6a1e5dc54337281e09c03fc60f9"  # from the release page
FILES = ("onnxruntime.dll", "onnxruntime_providers_shared.dll", "onnxruntime_providers_cuda.dll")


def main(downloaded: Path | None) -> None:
    version = importlib.metadata.version("sherpa-onnx")
    if version != SHERPA:
        raise SystemExit(f"sherpa-onnx is {version}, and this is for {SHERPA}. Nothing was changed.")
    if TARGET.exists():
        raise SystemExit(f"{TARGET} is there already. Delete it first to make it again.")
    with tempfile.TemporaryDirectory() as folder:
        packed = downloaded or Path(folder) / "runtime.zip"
        if downloaded is None:
            urllib.request.urlretrieve(RUNTIME, packed)
        with packed.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != RUNTIME_SHA256:
                raise SystemExit("The download is not the file Microsoft released. Nothing was installed.")
        shutil.copytree(Path(importlib.util.find_spec("sherpa_onnx").origin).parent, TARGET / "sherpa_onnx",
                        ignore=shutil.ignore_patterns("__pycache__", "*.lib", "include"))
        with zipfile.ZipFile(packed) as runtime:
            for name in runtime.namelist():
                if Path(name).name in FILES:
                    with runtime.open(name) as source, (TARGET / "sherpa_onnx" / "lib" / Path(name).name).open("wb") as target:
                        shutil.copyfileobj(source, target)
                elif name.count("/") == 1 and Path(name).name in ("LICENSE", "ThirdPartyNotices.txt"):
                    (TARGET / f"onnxruntime-{Path(name).name}").write_bytes(runtime.read(name))
    (TARGET / "made-from.txt").write_text(version, encoding="utf-8")  # last: the app takes it as the sign that all is there
    print(f"Ready: {TARGET}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)  # a file that is downloaded already may be named
