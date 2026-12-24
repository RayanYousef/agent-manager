"""Turns a retrained Whisper large v3 turbo from Hugging Face into the file format of whisper.cpp.

Usage: uv run python tools/convert_whisper.py <installed ggml-large-v3-turbo.bin> <model.safetensors> <new .bin>

The installed model file is the template: the same header, sound filters, word list and order of the
parts. Only the numbers are replaced. A safetensors file holds plain numbers, so nothing in it can run.
"""
from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path

import numpy as np

# whisper.cpp's names inside a layer -> Hugging Face's.
INSIDE_LAYER = (
    ("cross_attn_ln.", "encoder_attn_layer_norm."), ("cross_attn.query.", "encoder_attn.q_proj."),
    ("cross_attn.key.", "encoder_attn.k_proj."), ("cross_attn.value.", "encoder_attn.v_proj."),
    ("cross_attn.out.", "encoder_attn.out_proj."), ("attn_ln.", "self_attn_layer_norm."),
    ("attn.query.", "self_attn.q_proj."), ("attn.key.", "self_attn.k_proj."), ("attn.value.", "self_attn.v_proj."),
    ("attn.out.", "self_attn.out_proj."), ("mlp_ln.", "final_layer_norm."), ("mlp.0.", "fc1."), ("mlp.2.", "fc2."),
)
OUTSIDE = {
    "encoder.positional_embedding": "encoder.embed_positions.weight", "encoder.ln_post.weight": "encoder.layer_norm.weight",
    "encoder.ln_post.bias": "encoder.layer_norm.bias", "decoder.positional_embedding": "decoder.embed_positions.weight",
    "decoder.token_embedding.weight": "decoder.embed_tokens.weight", "decoder.ln.weight": "decoder.layer_norm.weight",
    "decoder.ln.bias": "decoder.layer_norm.bias",
}


def other_name(name: str) -> str:
    layer = re.match(r"(encoder|decoder)\.blocks\.(\d+)\.(.+)", name)
    if not layer:
        return "model." + OUTSIDE.get(name, name)
    for ours, theirs in INSIDE_LAYER:
        if layer[3].startswith(ours):
            return f"model.{layer[1]}.layers.{layer[2]}.{theirs}{layer[3][len(ours):]}"
    raise ValueError(f"unknown part of the model: {name}")


class Weights:
    def __init__(self, path: Path) -> None:
        with open(path, "rb") as file:
            length = struct.unpack("<Q", file.read(8))[0]
            self._parts = json.loads(file.read(length))
        self._start = 8 + length
        self._bytes = np.memmap(path, np.uint8, "r")

    def __contains__(self, name: str) -> bool:
        return name in self._parts

    def __getitem__(self, name: str) -> np.ndarray:
        begin, end = self._parts[name]["data_offsets"]
        raw = self._bytes[self._start + begin : self._start + end]
        kind = self._parts[name]["dtype"]
        if kind == "BF16":  # the upper half of a 32-bit number
            return (raw.view("<u2").astype("<u4") << 16).view("<f4")
        return raw.view({"F32": "<f4", "F16": "<f2"}[kind]).astype("<f4")


def convert(template: Path, weights: Weights, out: Path) -> int:
    count = 0
    with open(template, "rb") as old, open(out, "wb") as new:
        def copy(size: int) -> bytes:
            data = old.read(size)
            new.write(data)
            return data

        copy(48)  # the format mark and the 11 sizes of the model
        bands, steps = struct.unpack("<ii", copy(8))
        copy(bands * steps * 4)
        for _ in range(struct.unpack("<i", copy(4))[0]):
            copy(struct.unpack("<i", copy(4))[0])
        while head := old.read(12):
            dimensions, name_length, kind = struct.unpack("<iii", head)
            shape = old.read(4 * dimensions)
            name = old.read(name_length)
            number = {0: "<f4", 1: "<f2"}[kind]
            size = int(np.prod(struct.unpack(f"<{dimensions}i", shape)))
            before = np.frombuffer(old.read(size * np.dtype(number).itemsize), number)
            wanted = other_name(name.decode())
            if wanted in weights:
                after = weights[wanted]
            elif wanted == "model.encoder.embed_positions.weight":
                after = before  # fixed numbers that some files leave out
            else:
                raise ValueError(f"the new model has no {wanted}")
            if after.size != size or not np.isfinite(after).all():
                raise ValueError(f"{wanted} does not fit: this is not a Whisper large v3 turbo")
            new.write(head + shape + name + after.astype(number).tobytes())
            count += 1
    return count


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    print(convert(Path(sys.argv[1]), Weights(Path(sys.argv[2])), Path(sys.argv[3])), "parts written")
