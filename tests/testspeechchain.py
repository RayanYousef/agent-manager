"""Speech to text: the chosen model, then the fallback chain in order."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np

import groq
import transcriber
from transcriber import Transcriber

TURBO = "Groq Whisper large v3 turbo (online, faster)"
LARGE = "Groq Whisper large v3 (online, more accurate)"
SENSE = "SenseVoice (fastest)"
PARAKEET = "Parakeet (more accurate, English)"


def bare(model: str) -> Transcriber:
    """A Transcriber without loading any model files."""
    made = Transcriber.__new__(Transcriber)
    made.model = model
    made.online = model in groq.SPEECH_TO_TEXT_MODELS
    made.fallback = True
    made.chain = []
    made.on_model = lambda name: None
    made.last_model = ""
    made._groq_until = 0.0
    made._backups = {}
    return made


class SpeechChainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tried: list[str] = []
        self.broken: set[str] = set()
        self.enterContext(patch.object(groq, "has_key", return_value=True))
        self.enterContext(patch.object(transcriber, "speech_models", return_value=[SENSE, PARAKEET, TURBO, LARGE]))

        def recognize_with(_self, name, samples):
            self.tried.append(name)
            if name in self.broken:
                raise groq.GroqLimit("Groq answered 429", 60) if name in groq.SPEECH_TO_TEXT_MODELS else RuntimeError("broken")
            return f"heard by {name}"
        self.enterContext(patch.object(Transcriber, "_recognize_with", autospec=True, side_effect=recognize_with))
        self.sound = np.zeros(1600, dtype=np.float32)

    def test_each_model_that_fails_hands_over_to_the_next_in_order(self) -> None:
        model = bare(TURBO)
        model.chain = [LARGE, PARAKEET, SENSE]
        self.broken = {TURBO, PARAKEET}
        used = []
        model.on_model = used.append
        self.assertEqual(model._recognize(self.sound), f"heard by {SENSE}")
        # LARGE is Groq too: after Groq's limit it is on hold and skipped, not asked.
        self.assertEqual(self.tried, [TURBO, PARAKEET, SENSE])
        self.assertEqual(used, [SENSE])

    def test_groq_on_hold_is_skipped_until_the_hold_ends(self) -> None:
        model = bare(TURBO)
        model.chain = [SENSE]
        self.broken = {TURBO}
        model._recognize(self.sound)
        self.tried.clear()
        model._recognize(self.sound)
        self.assertEqual(self.tried, [SENSE])
        model.groq_works()
        self.broken = set()
        model._recognize(self.sound)
        self.assertEqual(self.tried, [SENSE, TURBO])

    def test_without_a_chain_the_first_local_model_is_the_fallback(self) -> None:
        with patch.object(transcriber, "local_speech_models", return_value=[SENSE, PARAKEET]):
            model = bare(TURBO)
            self.broken = {TURBO}
            self.assertEqual(model._recognize(self.sound), f"heard by {SENSE}")

    def test_with_fallbacks_off_only_the_chosen_model_is_tried(self) -> None:
        model = bare(TURBO)
        model.chain = [SENSE]
        model.fallback = False
        self.broken = {TURBO}
        with self.assertRaises(groq.GroqLimit):
            model._recognize(self.sound)
        self.assertEqual(self.tried, [TURBO])

    def test_groq_models_are_offered_only_with_a_key(self) -> None:
        with patch.object(groq, "has_key", return_value=False):
            self.assertEqual(transcriber.chain_speech_models(), [SENSE, PARAKEET])


if __name__ == "__main__":
    unittest.main()
