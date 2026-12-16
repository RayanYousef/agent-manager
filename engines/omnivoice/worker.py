"""OmniVoice helper process. Voice Hub starts it and talks to it line by line.

It runs with this folder's own Python, because OmniVoice needs heavy software the
main app does not carry. One JSON request per input line:

    {"id": 1, "text": "Hello", "voice": "female-american", "instruct": "female, american accent",
     "speed": 1.0, "out": "C:/.../1.npy"}

The answer is one output line that starts with "@@", followed by JSON.

Every voice gets a short reference recording the first time it is used. Later
sentences copy that recording's voice, so the voice stays the same between sentences.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(HERE / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # the model is already on disk
os.environ.setdefault("USE_HUB_KERNELS", "NO")  # an optional speed-up that does not exist on Windows

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from omnivoice import OmniVoice  # noqa: E402

VOICES_DIR = HERE / "voices"
# Kept very short on purpose: a longer reference does not fit in a 4 GB graphics card
# next to the model, and then one sentence takes half a minute.
REFERENCE_TEXT = "Hello, I am your assistant."
MAX_CHARS = 140  # longer sentences are cut at commas for the same memory reason
STEPS = 16


def answer(body: dict) -> None:
    sys.stdout.write("@@" + json.dumps(body) + "\n")
    sys.stdout.flush()


def pieces(text: str) -> list[str]:
    """Cuts a long sentence into shorter parts at commas."""
    if len(text) <= MAX_CHARS:
        return [text]
    parts, current = [], ""
    for part in text.replace(";", ",").split(","):
        if current and len(current) + len(part) > MAX_CHARS:
            parts.append(current.strip() + ",")
            current = part
        else:
            current = f"{current},{part}" if current else part
    return parts + [current.strip()]


def as_wave(audio) -> np.ndarray:
    wave = audio[0] if isinstance(audio, (list, tuple)) else audio
    if hasattr(wave, "detach"):
        wave = wave.detach().cpu().numpy()
    return np.asarray(wave, dtype=np.float32).squeeze()


def main() -> None:
    # Full precision: half precision gives broken sound on GTX 16xx graphics cards.
    model = OmniVoice.from_pretrained("k2-fsa/OmniVoice", device_map="cuda:0", dtype=torch.float32)
    rate = getattr(model, "sampling_rate", None) or getattr(model, "sample_rate", 24000)
    prompts: dict = {}
    VOICES_DIR.mkdir(exist_ok=True)

    def prompt_for(voice: str, instruct: str):
        if voice not in prompts:
            reference = VOICES_DIR / f"{voice}.wav"
            if not reference.is_file():
                made = model.generate(text=REFERENCE_TEXT, instruct=instruct, language="English", num_step=32)
                sf.write(str(reference), as_wave(made), rate)
            prompts[voice] = model.create_voice_clone_prompt(ref_audio=str(reference), ref_text=REFERENCE_TEXT)
        return prompts[voice]

    answer({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request = {}
        try:
            request = json.loads(line)
            prompt = prompt_for(request["voice"], request["instruct"])
            waves = []
            for piece in pieces(request["text"]):
                audio = model.generate(
                    text=piece,
                    voice_clone_prompt=prompt,
                    language="English",
                    num_step=STEPS,
                    speed=float(request.get("speed", 1.0)),
                )
                waves.append(as_wave(audio))
                torch.cuda.empty_cache()
            np.save(request["out"], np.concatenate(waves))
            answer({"id": request["id"], "rate": rate})
        except Exception as error:  # report and keep serving
            answer({"id": request.get("id"), "error": repr(error)})


if __name__ == "__main__":
    main()
