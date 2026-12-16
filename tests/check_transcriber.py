"""Feeds a WAV file through the transcriber in small chunks, like the microphone does.

Usage: uv run python tests/check_transcriber.py path/to/file.wav
The file must be 16 kHz, mono, 16-bit.
"""
from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transcriber import SAMPLE_RATE, Transcriber  # noqa: E402


def main() -> None:
    with wave.open(sys.argv[1], "rb") as wav:
        assert wav.getframerate() == SAMPLE_RATE and wav.getnchannels() == 1 and wav.getsampwidth() == 2
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768

    started = time.perf_counter()
    transcriber = Transcriber()
    print(f"model loaded in {time.perf_counter() - started:.2f}s")

    started = time.perf_counter()
    sentences: list[str] = []
    for offset in range(0, len(samples), 512):
        sentences += transcriber.feed(samples[offset : offset + 512])
    sentences += transcriber.finish()
    seconds = time.perf_counter() - started

    print(f"audio {len(samples) / SAMPLE_RATE:.1f}s, processed in {seconds:.2f}s")
    for sentence in sentences:
        print(f"- {sentence}")


if __name__ == "__main__":
    main()
