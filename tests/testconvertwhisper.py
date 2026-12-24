"""The converter for retrained Whisper models: every number lands in the right part, whatever its size."""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from convert_whisper import Weights, convert, other_name  # noqa: E402


def part(name: str, values: np.ndarray, kind: int) -> bytes:
    data = values.astype({0: "<f4", 1: "<f2"}[kind])
    return struct.pack("<iii", 1, len(name), kind) + struct.pack("<i", data.size) + name.encode() + data.tobytes()


class ConvertTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        zeros = np.zeros(4)
        self.head = b"lmgg" + bytes(44) + struct.pack("<ii", 1, 2) + bytes(8) + struct.pack("<i", 1) + struct.pack("<i", 3) + b"abc"
        self.names = ("encoder.blocks.0.attn.query.weight", "decoder.blocks.1.cross_attn_ln.bias", "decoder.token_embedding.weight")
        (self.folder / "old.bin").write_bytes(self.head + b"".join(part(n, zeros, k) for n, k in zip(self.names, (1, 0, 1))))
        self.values = np.array([1.0, -2.0, 0.5, 4.0], dtype="<f4")
        upper = (self.values.view("<u4") >> 16).astype("<u2").tobytes()
        stored = (("model.encoder.layers.0.self_attn.q_proj.weight", "F16", self.values.astype("<f2").tobytes()),
                  ("model.decoder.layers.1.encoder_attn_layer_norm.bias", "BF16", upper),
                  ("model.decoder.embed_tokens.weight", "F32", self.values.tobytes()))
        parts, data = {}, b""
        for name, kind, raw in stored:
            parts[name] = {"dtype": kind, "shape": [4], "data_offsets": [len(data), len(data) + len(raw)]}
            data += raw
        listing = json.dumps(parts).encode()
        (self.folder / "new.safetensors").write_bytes(struct.pack("<Q", len(listing)) + listing + data)

    def test_the_numbers_are_replaced_and_the_rest_is_kept(self) -> None:
        out = self.folder / "out.bin"
        self.assertEqual(convert(self.folder / "old.bin", Weights(self.folder / "new.safetensors"), out), 3)
        self.assertEqual(out.read_bytes(), self.head + b"".join(part(n, self.values, k) for n, k in zip(self.names, (1, 0, 1))))

    def test_an_unknown_part_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            other_name("encoder.blocks.0.surprise.weight")


if __name__ == "__main__":
    unittest.main()
