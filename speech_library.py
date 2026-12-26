"""The speech library (sherpa-onnx), in the build that can also use the graphics card when that is installed.

Import `sherpa_onnx` from here, so every part of the app uses the same one.

The library in the app's own environment runs on the processor only. tools/get_graphics_library.py puts a copy of
that same library in engines/sherpa-onnx-gpu, on top of Microsoft's build of ONNX Runtime for NVIDIA cards.
Both speak and hear the same way. To go back, delete or rename that folder and restart the app.
"""
from __future__ import annotations

import importlib.metadata
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("speech-library")

ROOT = Path(__file__).resolve().parent
GRAPHICS_BUILD = ROOT / "engines" / "sherpa-onnx-gpu"
# NVIDIA's own files (CUDA 12, cuDNN 9) are large. OmniVoice has them already.
NVIDIA_FILES = ROOT / "engines" / "omnivoice" / ".venv" / "Lib" / "site-packages" / "torch" / "lib"


def _graphics_build_fits() -> bool:
    """Whether the copy is there, was made from the version the app uses, and has NVIDIA's files."""
    try:
        made_from = (GRAPHICS_BUILD / "made-from.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    version = importlib.metadata.version("sherpa-onnx")
    if made_from != version:
        log.warning("engines/sherpa-onnx-gpu is for sherpa-onnx %s, not %s: run tools/get_graphics_library.py again", made_from, version)
        return False
    return (NVIDIA_FILES / "cublasLt64_12.dll").is_file()


on_graphics_card = _graphics_build_fits()  # whether models of this library can run on the graphics card
if on_graphics_card:
    sys.path.insert(0, str(GRAPHICS_BUILD))
    # NVIDIA's files load each other by name, so they have to be found the normal way too.
    os.environ["PATH"] = f"{NVIDIA_FILES}{os.pathsep}{os.environ.get('PATH', '')}"
    os.add_dll_directory(str(NVIDIA_FILES))
    try:
        import sherpa_onnx
    except ImportError:
        log.exception("the speech library for the graphics card does not start: using the normal one")
        on_graphics_card = False
        for name in [name for name in sys.modules if name.partition(".")[0] == "sherpa_onnx"]:
            del sys.modules[name]
        sys.path.remove(str(GRAPHICS_BUILD))
import sherpa_onnx  # noqa: E402

__all__ = ["on_graphics_card", "provider", "sherpa_onnx"]


def provider(place: str) -> str:
    """The library's own word for a place of model_memory."""
    return "cuda" if place == "graphics card" else "cpu"
