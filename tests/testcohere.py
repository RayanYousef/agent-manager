"""The Cohere models: their helper program, what happens when they cannot be loaded, and what the list says."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import cohere
import dictation
import model_memory
import speech_options
import transcriber
from model_memory import BUILT_IN, CARD, ModelMemory
from model_settings import list_note, shown_name
from speech_options import COHERE_LARGE_OPTIONS, COHERE_OPTIONS
from transcriber import COHERE_LARGE, COHERE_NANO, SPEECH_MODELS, Transcriber

SENSE = "SenseVoice (fastest)"
SOUND = np.zeros(1600, dtype=np.float32)
VALUES = speech_options.defaults(COHERE_OPTIONS)
# A stand-in for the real helper: the language of a request says what it does.
PRETEND = '''
import json, sys, time
def say(**body): print(json.dumps(body), flush=True)
if sys.argv[1] == "bad": say(error="no room"); sys.exit()
say(ready=True)
while line := sys.stdin.buffer.readline():
    ask = json.loads(line); sound = sys.stdin.buffer.read(4 * ask["samples"])
    if ask["language"] == "quit": sys.exit()
    if ask["language"] == "slow": time.sleep(30)
    if ask["language"] == "refuse": say(refused="the same words again and again")
    elif ask["language"] == "broken": say(error="out of memory")
    else: say(text=f"  {len(sound) // 4} samples\\n in {ask['language']} ")
'''


class HelperTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.program = folder / "pretend.py"
        self.program.write_text(PRETEND, encoding="utf-8")
        self.enterContext(patch.object(cohere, "installed", return_value=True))
        self.enterContext(patch.object(cohere, "PROGRAM", self.program))
        self.enterContext(patch.object(transcriber, "app_folder", return_value=folder))

    def start(self, model: str = "good") -> cohere.CohereHelper:
        made = cohere.CohereHelper(Path(model), cohere.BUILT_IN)
        self.addCleanup(made.close)
        return made

    def hear(self, helper: cohere.CohereHelper, language: str) -> str:
        return helper.recognize(SOUND, {**VALUES, "language": language})

    def test_it_answers_sentence_after_sentence_and_a_refused_one_stops_nothing(self) -> None:
        helper = self.start()
        self.assertEqual(self.hear(helper, "en"), "1600 samples in en")
        with self.assertRaises(cohere.Refused):
            self.hear(helper, "refuse")
        self.assertTrue(helper.running)
        self.assertEqual(self.hear(helper, "auto"), "1600 samples in auto")

    def test_a_model_that_does_not_load_says_why(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "no room"):
            self.start("bad")

    def test_after_real_trouble_the_program_is_gone_so_no_late_answer_is_taken(self) -> None:
        for language in ("quit", "broken", "slow"):
            helper = self.start()
            with patch.object(cohere, "SPARE_SECONDS", 0.3), self.assertRaises((OSError, RuntimeError, TimeoutError)):
                self.hear(helper, language)
            self.assertFalse(helper.running, language)
            with self.assertRaises(OSError):
                self.hear(helper, "en")


class FillersTest(unittest.TestCase):
    def test_only_the_fillers_go(self) -> None:
        for said, wanted in (
            ("There is a problem. Uh, there are four queued messages, uh, for the voice hub.", "There is a problem. There are four queued messages for the voice hub."),
            ("Um, uh, I think so.", "I think so."), ("uh... no", "No"), ("I need the, um. Next one.", "I need the. Next one."), ("Uh.", ""),
            ("Uh-huh, the umbrella is Uhland's.", "Uh-huh, the umbrella is Uhland's."), ("يعني، uh, الـ session خلصت", "يعني، الـ session خلصت"),
            ("Ok.", "Ok."), ("", "")):
            self.assertEqual(cohere.without_fillers(said, "en"), wanted)

    def test_a_real_word_of_another_language_stays(self) -> None:
        self.assertEqual(cohere.without_fillers("Eu tenho um carro.", "pt"), "Eu tenho um carro.")
        self.assertEqual(cohere.without_fillers("Eu tenho um carro.", "auto"), "Eu tenho um carro.")
        self.assertEqual(cohere.without_fillers("Well, um, it runs.", "auto"), "Well it runs.")


class CannotLoadTest(unittest.TestCase):
    """Nano is chosen, SenseVoice is the fallback."""

    def setUp(self) -> None:
        self.enterContext(patch.object(transcriber.Path, "is_file", return_value=True))
        self.enterContext(patch.object(Transcriber, "_ready_vad", autospec=True))
        self.enterContext(patch.object(transcriber, "speech_models", return_value=[SENSE, COHERE_NANO, COHERE_LARGE]))
        self.trouble: Exception | None = OSError("the program is missing")
        self.loads: list[tuple[str, str]] = []

        def load(model, place, values) -> None:
            self.loads.append((model.model, place))
            if self.trouble is not None and model.model != SENSE:
                raise self.trouble
            model._loaded = transcriber.load_arguments(model._about.engine, values)
        self.enterContext(patch.object(Transcriber, "_load_in", autospec=True, side_effect=load))
        self.enterContext(patch.object(Transcriber, "_run", autospec=True, side_effect=lambda model, _sound, _values: model.model))
        self.memory = ModelMemory(card=lambda: ("Card", 4096, 3000))

    def make(self, name: str = COHERE_NANO) -> Transcriber:
        made = Transcriber(name, memory=self.memory, load=False)
        made.chain = [SENSE]
        return made

    def test_the_fallback_works_and_no_sentence_waits_for_the_model_again(self) -> None:
        model, told = self.make(), []
        model.on_rest = lambda: told.append(model.resting)
        with self.assertLogs("transcriber", "WARNING"):
            model.load_early()
        # The card, then the built-in graphics, then the fallback, which is ready too.
        self.assertEqual([name for name, _place in self.loads], [COHERE_NANO, COHERE_NANO, SENSE])
        self.assertEqual([model._recognize(SOUND) for _ in range(3)], [SENSE] * 3)
        model.load_early()  # the next recording comes at once: too soon to try again
        self.assertEqual(len(self.loads), 3)
        self.trouble = None
        model.try_now()
        model.load_early()
        self.assertEqual(model._recognize(SOUND), COHERE_NANO)
        self.assertEqual(told, ["the program is missing", ""])

    def test_when_it_runs_nowhere_the_list_says_why_and_not_where(self) -> None:
        self.memory.register("cohere-nano", model_memory.Holder(lambda: True, lambda: True, lambda: False))
        with self.assertLogs("transcriber", "WARNING"):
            self.make().load_early()
        about = self.memory.describe("cohere-nano")
        self.assertEqual((about["state"], about["message"], about["place_message"]), (model_memory.FAILED, "the program is missing", ""))

    def test_without_a_fallback_every_sentence_tries_the_model(self) -> None:
        model = self.make()
        model.fallback = False
        with self.assertLogs("transcriber", "WARNING"), self.assertRaises(OSError):
            model._recognize(SOUND)
        self.trouble = None
        self.assertEqual(model._recognize(SOUND), COHERE_NANO)

    def test_a_sound_it_refuses_goes_to_the_fallback_and_the_model_stays(self) -> None:
        self.trouble = None
        model = self.make()
        model.load_early()

        def run(model, _sound, _values) -> str:
            if model.model == COHERE_NANO:
                raise cohere.Refused("the same words again and again")
            return model.model
        before, Transcriber._run.side_effect = Transcriber._run.side_effect, run
        with self.assertLogs("transcriber", "WARNING"):
            self.assertEqual(model._recognize(SOUND), SENSE)
        Transcriber._run.side_effect = before
        self.assertEqual((model.resting, model._recognize(SOUND)), ("", COHERE_NANO))

    def test_the_large_one_leaves_a_full_card_alone_and_says_so(self) -> None:
        self.trouble = None
        self.memory = ModelMemory(card=lambda: ("Card", 4096, 900))
        self.memory.register("cohere-large", model_memory.Holder(lambda: True, lambda: True, lambda: True))
        with self.assertLogs("model-memory", "WARNING"):
            self.make(COHERE_LARGE).load_early()
        self.assertEqual(self.loads, [(COHERE_LARGE, BUILT_IN)])
        about = self.memory.describe("cohere-large")
        self.assertEqual((about["runs_on"], about["chosen_place"]), (BUILT_IN, CARD))
        self.assertEqual(about["place_message"], "There is no room on the graphics card, so it runs on the built-in graphics for now.")

    def test_each_runs_where_it_should_and_only_the_chosen_one_is_loaded(self) -> None:
        self.trouble = None
        self.make().load_early()
        self.make(COHERE_LARGE).load_early()
        self.assertEqual(self.loads, [(COHERE_NANO, CARD), (COHERE_LARGE, CARD)])
        with patch.object(transcriber, "local_speech_models", return_value=[COHERE_NANO, COHERE_LARGE, SENSE]):
            self.assertEqual(transcriber.default_speech_chain(), [SENSE])


class ListTest(unittest.TestCase):
    def test_the_list_says_what_the_large_model_costs(self) -> None:
        self.assertEqual(list_note(COHERE_LARGE)[1], "Arabic or mixed with English. Takes about 1.7 GB of the graphics card while it is chosen, "
                                                     "and about a second for 10 seconds of speech.")
        self.assertEqual(shown_name(COHERE_NANO), "Cohere Transcribe Nano (accented English)")  # short in the menu on the Home page

    def test_english_and_automatic_are_the_defaults(self) -> None:
        self.assertEqual((VALUES["language"], speech_options.defaults(COHERE_LARGE_OPTIONS)["language"]), ("en", "auto"))
        self.assertIn("ar", dict(COHERE_OPTIONS[0].choices))

    def test_neither_is_offered_without_its_program(self) -> None:
        with patch.object(transcriber.Path, "is_file", return_value=True), patch.object(cohere, "installed", return_value=False):
            self.assertFalse({COHERE_NANO, COHERE_LARGE} & set(transcriber.speech_models()))


class PreviewTest(unittest.TestCase):
    def test_a_slow_model_guesses_less_often(self) -> None:
        guesses = []

        class Slow:
            model, window_size, in_memory, resting = "test", 512, True, ""

            def reset(self) -> None: ...

            def feed(self, _samples) -> list[str]:
                return []

            def partial(self) -> str:
                time.sleep(0.2)
                guesses.append(time.monotonic())
                return "words"

            def finish(self) -> list[str]:
                return []
        made = dictation.Dictation(Slow(), *(lambda *_: None,) * 3)
        made.typing, made.show_words = False, True
        worker = dictation.threading.Thread(target=made._work, args=(made._audio,))
        worker.start()
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            made._audio.put(np.zeros(512, dtype=np.float32))
            time.sleep(0.02)
        made._audio.put(dictation.STOP)
        worker.join(5)
        self.assertGreaterEqual(len(guesses), 2)
        self.assertGreater(min(later - before for before, later in zip(guesses, guesses[1:])), 0.55)


if __name__ == "__main__":
    unittest.main()
