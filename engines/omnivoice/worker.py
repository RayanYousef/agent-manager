"""OmniVoice helper process. Voice Hub starts it and talks to it line by line.

It runs with this folder's own Python, because OmniVoice needs heavy software the
main app does not carry. One JSON request per input line:

    {"id": 1, "text": "Hello", "voice": "female-american", "instruct": "female, american accent",
     "speed": 1.0, "out": "C:/.../1.npy"}

The answer is one output line that starts with "@@", followed by JSON.

Every voice gets a short reference recording the first time it is used. Later
sentences copy that recording's voice, so the voice stays the same between sentences.

Memory decides the speed. Loaded the plain way, the model takes 3.8 GB while it works. On a 4 GB card
that never fits beside Windows and one other program; Windows then moves it in and out for every step, and
one sentence takes minutes. So the part that turns the result into sound runs on the processor, and
the weights are stored in half size. That takes 1.4 GB and gives the same sound (`load_model`).
"""
import json
import os
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(HERE / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # the model is already on disk
os.environ.setdefault("USE_HUB_KERNELS", "NO")  # an optional speed-up that does not exist on Windows

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402
from omnivoice import OmniVoice, VoiceClonePrompt  # noqa: E402
from omnivoice.models import omnivoice as inside  # noqa: E402

VOICES_DIR = HERE / "voices"
# Kept short on purpose: a longer reference makes every sentence slower.
REFERENCE_TEXT = "Hello, I am your assistant."
MAX_CHARS = 140  # longer sentences are cut at commas; they take much more memory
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


def _full_linear(self, x):
    return torch.nn.functional.linear(x, self.weight.float(), None if self.bias is None else self.bias.float())


def _full_embedding(self, ids):
    return torch.nn.functional.embedding(ids, self.weight, self.padding_idx).float()


def load_model():
    """The model with its weights in half size on the graphics card, and its sound part on the processor.

    Only the stored weights are half size. Each layer calculates in full size, because calculating in
    half size gives broken sound on GTX 16xx graphics cards.
    """
    sound_part = inside.HiggsAudioV2TokenizerModel

    class OnProcessor(sound_part):
        @classmethod
        def from_pretrained(cls, path, *args, **options):
            return sound_part.from_pretrained(path, *args, **{**options, "device_map": "cpu", "dtype": torch.float32})

    inside.HiggsAudioV2TokenizerModel = OnProcessor
    try:
        model = OmniVoice.from_pretrained("k2-fsa/OmniVoice", device_map="cuda:0", dtype=torch.float16)
    finally:
        inside.HiggsAudioV2TokenizerModel = sound_part
    on_processor = set(model.audio_tokenizer.modules())
    for module in model.modules():
        if module in on_processor:
            continue
        if isinstance(module, torch.nn.Linear):
            module.forward = types.MethodType(_full_linear, module)
        elif isinstance(module, torch.nn.Embedding):
            module.forward = types.MethodType(_full_embedding, module)
        else:
            for weights in module.parameters(recurse=False):
                weights.data = weights.data.float()
    return model


def main() -> None:
    model = load_model()
    rate = getattr(model, "sampling_rate", None) or getattr(model, "sample_rate", 24000)
    prompts: dict = {}
    VOICES_DIR.mkdir(exist_ok=True)

    def prompt_for(voice: str, instruct: str):
        if voice not in prompts:
            reference = VOICES_DIR / f"{voice}.wav"
            if not reference.is_file():
                made = model.generate(text=REFERENCE_TEXT, instruct=instruct, language="English", num_step=32)
                sf.write(str(reference), as_wave(made), rate)
            # Studying the recording takes seconds, so the result is kept beside it.
            studied = VOICES_DIR / f"{voice}.pt"
            if studied.is_file() and studied.stat().st_mtime >= reference.stat().st_mtime:
                try:
                    prompts[voice] = VoiceClonePrompt.load(str(studied))
                    return prompts[voice]
                except Exception as error:
                    print(f"{studied.name} is not usable, making it again: {error!r}", file=sys.stderr)
            prompts[voice] = model.create_voice_clone_prompt(ref_audio=str(reference), ref_text=REFERENCE_TEXT)
            try:
                prompts[voice].save(str(studied))
            except Exception as error:
                print(f"{studied.name} could not be kept: {error!r}", file=sys.stderr)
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
