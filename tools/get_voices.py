"""Downloads the Phonon and Pocket TTS voices from their makers, checks every file, and puts them in place.

    uv run python tools/get_voices.py            both
    uv run python tools/get_voices.py phonon     one of them: phonon or pocket

Versions are fixed, so a later change by a maker does not change what is installed here. Files that are there
and right are not downloaded again. No account is needed: Pocket TTS comes from its open copy, which cannot
copy a voice. Restart Agent Manager afterwards.

The other Phonon models (4.5m, 6.8m, 13.3m, 40m and other languages) are not here: their makers ask everybody to
accept terms (no commercial use) with their own Hugging Face account first.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice_models import PHONON_DIR, POCKET_PROGRAM, POCKET_REPO, POCKET_REVISION, POCKET_VOICES, VOICE_MODELS, pocket_voice_file  # noqa: E402

HUB = "https://huggingface.co"
PHONON = ("gradium/phonon-31m-en", "a924866d9e6e2ad91fc3c797d3ef28587f021026")
PHONON_VOICES = ("gradium/phonon-voices", "6eb682034a8b7ddf8b0cc14664975b93f1bcb403")
PROGRAM_URL = "https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.1/pocket-tts-3.3.0-x86_64-pc-windows-msvc.zip"
PROGRAM_SHA256 = "98753041f2e65744b989776f87bccb93f1f574a08afe1890c5427ec94cd6309c"  # from SHA256SUMS of that release
# How each size is built, from the same makers. The version that has the models of POCKET_REVISION.
CONFIG_URL = "https://raw.githubusercontent.com/kyutai-labs/pocket-tts/796abfa0037a4172e9334566b3cfbf6df8eec240/pocket_tts/config/{}.yaml"


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as answer:
        return answer.read()


def right(data: bytes, entry: dict) -> bool:
    """Whether a file is the one Hugging Face lists: its SHA-256 for large files, git's own hash for small ones."""
    if "lfs" in entry:
        return hashlib.sha256(data).hexdigest() == entry["lfs"]["oid"]
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == entry["oid"]


def listed(repo: str, revision: str, folder: str = "") -> dict[str, dict]:
    found, url = {}, f"{HUB}/api/models/{repo}/tree/{revision}/{folder}?recursive=1&limit=1000"
    while url:
        with urllib.request.urlopen(url, timeout=60) as answer:
            found.update({entry["path"]: entry for entry in json.load(answer) if entry["type"] == "file"})
            link = answer.headers.get("Link", "")
        url = link[1:link.index(">")] if 'rel="next"' in link else ""
    return found


def get(repo: str, revision: str, entry: dict, target: Path) -> None:
    if target.is_file() and right(target.read_bytes(), entry):
        return
    data = fetch(f"{HUB}/{repo}/resolve/{revision}/{urllib.parse.quote(entry['path'])}")
    if not right(data, entry):
        raise SystemExit(f"{entry['path']} did not arrive whole. Run this again.")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    part.write_bytes(data)
    part.replace(target)


def get_all(jobs: list[tuple]) -> None:
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda job: get(*job), jobs))


def phonon() -> None:
    model, voices = listed(*PHONON), listed(*PHONON_VOICES)
    get(*PHONON_VOICES, voices["voices.jsonl"], PHONON_DIR / "all-voices.jsonl")
    lines = (PHONON_DIR / "all-voices.jsonl").read_text(encoding="utf-8").splitlines()
    english = [voice for voice in map(json.loads, filter(None, lines)) if voice["language"] == "en"]
    names = ("config.json", "tokenizer.json", "tokenizer.model", "model.q8.gguf", "default-voice.safetensors", "LICENSE", "README.md")
    get_all([(*PHONON, model[name], PHONON_DIR / name) for name in names]
            + [(*PHONON_VOICES, voices[voice["filename"]], PHONON_DIR / voice["filename"]) for voice in english])
    (PHONON_DIR / "all-voices.jsonl").unlink()
    # Written last: the app takes this file as the sign that everything is there.
    (PHONON_DIR / "voices.jsonl").write_text("".join(json.dumps(voice, ensure_ascii=False) + "\n" for voice in english), encoding="utf-8")
    print(f"Phonon: {len(english)} English voices in {PHONON_DIR}")


def pocket() -> None:
    if not POCKET_PROGRAM.is_file():
        data = fetch(PROGRAM_URL)
        if hashlib.sha256(data).hexdigest() != PROGRAM_SHA256:
            raise SystemExit("The Pocket TTS program is not the one its makers released. Nothing was installed.")
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            POCKET_PROGRAM.parent.mkdir(parents=True, exist_ok=True)
            for name in packed.namelist():
                if Path(name).name in (POCKET_PROGRAM.name, "LICENSE"):
                    (POCKET_PROGRAM.parent / Path(name).name).write_bytes(packed.read(name))
    for model in (model for model in VOICE_MODELS if model.is_pocket):
        config = local_config(fetch(CONFIG_URL.format(model.makers_name)).decode("utf-8"))
        tokenizer = re.search(r"tokenizer_path: (\S+)", config)[1]
        folder = f"languages/{model.makers_name}"
        files = listed(POCKET_REPO, POCKET_REVISION, folder)
        get_all([(POCKET_REPO, POCKET_REVISION, files[f"{folder}/{name}"], model.folder / name) for name in (tokenizer, "model.safetensors")]
                + [(POCKET_REPO, POCKET_REVISION, files[f"{folder}/embeddings/{voice}.safetensors"], pocket_voice_file(model.makers_name, voice))
                   for voice in POCKET_VOICES.values()])
        # Written last: the app takes this file as the sign that everything is there.
        (model.folder / "config.yaml").write_text(config, encoding="utf-8")
        print(f"{model.source}: {len(POCKET_VOICES)} English voices in {model.folder}")


def local_config(text: str) -> str:
    """The makers' description of a model, with the files beside it instead of their addresses."""
    text = re.sub(r"(?m)^weights_path_without_voice_cloning:.*\n", "", text)
    text = re.sub(r"(?m)^weights_path:.*$", "weights_path: model.safetensors", text)
    text = re.sub(r"(?m)^( +tokenizer_path:) \S+/([^/@\s]+)@\S+$", r"\1 \2", text)
    if "hf://" in text:
        raise SystemExit("The description of a Pocket TTS model has an address that was not expected. Nothing was changed.")
    return text


if __name__ == "__main__":
    known = {"phonon": phonon, "pocket": pocket}
    wanted = sys.argv[1:] or list(known)
    if any(name not in known for name in wanted):
        raise SystemExit("Name phonon, pocket, or nothing for both.")
    for name in wanted:
        known[name]()
