"""Makes one sample per chosen voice of the newer Kokoro model (v1.0), with timings.

Usage: uv run python tests/make_kokoro_v1_samples.py
The samples are written to tests/voice-samples/v1/.
"""
from __future__ import annotations

import time
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx

ROOT = Path(__file__).resolve().parent.parent
MODEL = ROOT / "models" / "text-to-speech" / "kokoro-multi-lang-v1_0"
OUT = ROOT / "tests" / "voice-samples" / "v1"
TEXT = (
    "Done. Your Hubstaff timer is running on the Voice Hub project. "
    "I also added a note about the meeting at three o'clock, and moved the ticket to in progress."
)
# Name -> speaker number inside the model. These are the voices its makers grade highest.
VOICES = {
    "heart": 3, "bella": 2, "nicole": 6, "aoede": 1, "kore": 5, "sarah": 9,
    "michael": 16, "fenrir": 14, "puck": 18,
    "emma-british": 21, "george-british": 26, "fable-british": 25,
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(MODEL / "model.onnx"), voices=str(MODEL / "voices.bin"), tokens=str(MODEL / "tokens.txt"),
            data_dir=str(MODEL / "espeak-ng-data"), dict_dir=str(MODEL / "dict"),
            lexicon=f"{MODEL / 'lexicon-us-en.txt'},{MODEL / 'lexicon-zh.txt'}",
        ),
        num_threads=4,
    )))
    tts.generate("Warm up.", sid=3, speed=1.0)
    for name, speaker in VOICES.items():
        started = time.perf_counter()
        audio = tts.generate(TEXT, sid=speaker, speed=1.0)
        took = time.perf_counter() - started
        samples = np.asarray(audio.samples, dtype=np.float32)
        with wave.open(str(OUT / f"{name}.wav"), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(audio.sample_rate)
            wav.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
        print(f"{name}: {len(samples) / audio.sample_rate:.1f}s of speech made in {took:.1f}s")


if __name__ == "__main__":
    main()
