"""TinyASR: which of its two models reads a sentence, its helper program, and what the list offers."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import cohere
import model_memory
import speech_options
import tinyasr
import transcriber
from model_memory import PROCESSOR
from model_settings import list_note
from transcriber import SPEECH_MODELS, TINY, TINY_ARABIC, TINY_ENGLISH, Transcriber

THREE = (TINY, TINY_ARABIC, TINY_ENGLISH)
SENSE = "SenseVoice (fastest)"
SOUND = np.zeros(1600, dtype=np.float32)
# A stand-in for the real helper: it says what it was asked. The dialect "quit" ends it.
PRETEND = '''
import json, sys
def say(**body): print(json.dumps(body), flush=True)
if sys.argv[1].endswith("bad"): say(error="ar.tzf could not be loaded"); sys.exit()
say(ready=True)
while line := sys.stdin.buffer.readline():
    ask = json.loads(line); sound = sys.stdin.buffer.read(4 * ask["samples"])
    if ask["arabic"] == "quit": sys.exit()
    say(text=f"{sys.argv[2:]} {len(sound) // 4} {ask['arabic']} ar: {ask['words']['ar']} en: {ask['words']['en']}")
'''


class ChooseTest(unittest.TestCase):
    def choose(self, times: float, arabic: str, english: str) -> tuple[str, str]:
        """The text, and which packs had to read the sentence for it."""
        read = []
        text = tinyasr.choose(times, lambda: read.append("a") or arabic, lambda: read.append("e") or english)
        return text, "".join(read)

    def test_a_clear_language_is_read_once(self) -> None:
        self.assertEqual(self.choose(0.01, "خطأ", "right"), ("right", "e"))
        self.assertEqual(self.choose(200, "صح", "wrong"), ("صح", "a"))

    def test_a_pack_that_wrote_nothing_did_not_know_the_language(self) -> None:
        self.assertEqual(self.choose(0.01, "صح", ""), ("صح", "ea"))
        self.assertEqual(self.choose(200, "", "right"), ("right", "ae"))
        self.assertEqual(self.choose(4.3, "", "right"), ("right", "ae"))
        self.assertEqual(self.choose(0.7, "صح", ""), ("صح", "ae"))
        self.assertEqual(self.choose(1, "", ""), ("", "ae"))

    def test_when_both_wrote_something_the_language_decides(self) -> None:
        self.assertEqual(self.choose(1.6, "ذات", "That was fantastic")[0], "That was fantastic")  # the highest of an English sentence
        self.assertEqual(self.choose(2.9, "أكيد هروح", "Akidharu")[0], "أكيد هروح")


class WordsTest(unittest.TestCase):
    def test_each_pack_gets_the_words_in_its_letters(self) -> None:
        self.assertEqual(tinyasr.split_words("Hermes, عربي؛ Big  Name ، ,Opus"), {"ar": "عربي", "en": "Hermes - Big Name - Opus"})
        self.assertEqual(tinyasr.split_words(""), {"ar": "", "en": ""})
        self.assertEqual(tinyasr.split_words(", ".join(f"Name{n}" for n in range(50)))["en"].count(" - "), tinyasr.MOST_WORDS - 1)


class HelperTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        program = self.folder / "pretend.py"
        program.write_text(PRETEND, encoding="utf-8")
        self.enterContext(patch.object(tinyasr, "installed", return_value=True))
        self.enterContext(patch.object(tinyasr, "PROGRAM", program))
        self.enterContext(patch.object(transcriber, "app_folder", return_value=self.folder))
        self.enterContext(patch.object(transcriber.Path, "is_file", return_value=True))
        self.enterContext(patch.object(Transcriber, "_ready_vad", autospec=True))

    def make(self, name: str, options: dict | None = None) -> Transcriber:
        made = Transcriber(name, options, [{"word": "Hermes"}, {"word": "عربي"}])
        self.addCleanup(made.close)
        made.fallback = False
        return made

    def test_each_entry_starts_its_own_mode_with_its_settings(self) -> None:
        for name, wanted in ((TINY, "['both', '2'] 1600 ar-EG"), (TINY_ARABIC, "['arabic', '2'] 1600 ar-EG"), (TINY_ENGLISH, "['english', '2'] 1600 ar")):
            self.assertEqual(self.make(name)._recognize(SOUND), f"{wanted} ar: عربي en: Hermes")
        self.assertIn("['both', '4'] 1600 ar-Gulf", self.make(TINY, {"tinyasr": {"threads": 4, "dialect": "ar-Gulf"}})._recognize(SOUND))

    def test_only_the_threads_load_it_again(self) -> None:
        model = self.make(TINY)
        self.assertFalse(model.needs_reload({"tinyasr": {"dialect": "ar", "words": "Opus", "pause_seconds": 0.5}}, [{"word": "New"}]))
        self.assertTrue(model.needs_reload({"tinyasr": {"threads": 4}}))

    def test_a_pack_that_does_not_load_says_why(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "ar.tzf could not be loaded"):
            tinyasr.TinyHelper(self.folder / "bad", tinyasr.BOTH, 2)

    def test_when_its_program_stops_the_next_sentence_starts_it_again(self) -> None:
        model = self.make(TINY, {"tinyasr": {"threads": 1}})
        with patch.object(model, "values", return_value={**speech_options.defaults(speech_options.TINY_OPTIONS), "dialect": "quit"}), \
                self.assertLogs("transcriber", "WARNING"), self.assertRaisesRegex(OSError, "tinyasr.log"):
            model._recognize(SOUND)
        self.assertIn("1600 ar-EG", model._recognize(SOUND))


class ListTest(unittest.TestCase):
    def test_all_three_are_offered_with_the_program_and_none_without(self) -> None:
        with patch.object(transcriber.Path, "is_file", return_value=True), patch.object(cohere, "installed", return_value=False):
            for there in (True, False):
                with patch.object(tinyasr, "installed", return_value=there):
                    self.assertEqual([name in transcriber.speech_models() for name in THREE], [there] * 3)
                    self.assertEqual(transcriber.default_speech_chain(), [SENSE])  # it changes nobody's fallback

    def test_what_is_loaded_is_only_what_the_mode_needs(self) -> None:
        self.assertNotIn(tinyasr.ENGLISH_PACK, SPEECH_MODELS[TINY_ARABIC].files)
        self.assertNotIn(tinyasr.ARABIC_PACK, SPEECH_MODELS[TINY_ENGLISH].files)

    def test_the_list_says_how_they_differ(self) -> None:
        self.assertEqual([list_note(name)[0] for name in THREE], ["TinyASR", "TinyASR Arabic", "TinyASR English"])
        self.assertTrue(list_note(TINY)[1].startswith("Arabic and English. Takes no graphics card"))
        self.assertIn("in Arabic letters", SPEECH_MODELS[TINY].note)

    def test_each_has_its_own_place_in_the_list_of_memory(self) -> None:
        for name in THREE:
            key = SPEECH_MODELS[name].key
            self.assertEqual(model_memory.MODELS[key].places, (PROCESSOR,))
            self.assertEqual(next(known for known in model_memory.MODELS if key.startswith(known)), key)


if __name__ == "__main__":
    unittest.main()
