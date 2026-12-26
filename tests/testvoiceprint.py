"""The owner's voice print, with a made-up model: voices are tones here."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import voice_print
from name_sound import RATE, TAKES, save_take
from voice_print import LIKE, VoicePrint


def voice(tone, seconds=0.6):
    return (np.sin(np.arange(int(seconds * RATE)) * 2 * np.pi * tone / RATE) * 0.2).astype(np.float32)


class Model:
    """How loud each part of the tones is."""

    def __init__(self, _config):
        pass

    def create_stream(self):
        stream = SimpleNamespace(input_finished=lambda: None)
        stream.accept_waveform = lambda _rate, sound: setattr(stream, "sound", sound)
        return stream

    def compute(self, stream):
        waves = np.abs(np.fft.rfft(stream.sound, 16000))[:4000] ** 2
        return waves.reshape(40, 100).sum(1)


class VoicePrintTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        quiet = np.zeros(8000, np.float32)
        for number in range(3):
            save_take(self.folder / f"take-{number}.wav", np.concatenate([quiet, voice(250), quiet]))
        (self.folder / TAKES).write_text(json.dumps({"word": "Phantom", "takes": [{"file": f"take-{number}.wav", "kind": "alone"} for number in range(3)]}))
        self.enterContext(patch.object(voice_print.sherpa_onnx, "SpeakerEmbeddingExtractor", Model))
        self.enterContext(patch.object(voice_print.sherpa_onnx, "SpeakerEmbeddingExtractorConfig", lambda **_values: None))
        self.owner = VoicePrint(self.folder)

    def test_the_owner_is_known_at_any_loudness_and_others_are_not(self):
        for loud in (1, 0.02):
            self.assertGreater(self.owner.like(voice(250, 1) * loud), 0.9)
        self.assertLess(self.owner.like(voice(1250, 1)), LIKE)

    def test_talk_of_somebody_else_right_before_the_word_does_not_hide_the_owner(self):
        self.assertGreater(self.owner.like(np.concatenate([voice(1250, 0.35) * 3, voice(250, 0.65)])), 0.9)

    def test_silence_is_nobody(self):
        self.assertLess(self.owner.like(np.zeros(RATE, np.float32)), LIKE)


if __name__ == "__main__":
    unittest.main()
