"""Teaching the word by voice and trying it: without a microphone, without a window and without the helper program."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import name_sound
import teaching
from always_listening import LISTENING, RATE
from calling import Call
from name_sound import ALONE, OTHER, SENTENCE
from sound_memory import SoundMemory
from teaching import Takes, Teaching, conclusion, learned_message, line, prompts, trouble
from testalwayslistening import Voices


def tone(seconds, loud=0.2):
    return (np.sin(np.arange(int(seconds * RATE)) * 0.2) * loud).astype(np.float32)


class WordsTest(unittest.TestCase):
    def test_the_owner_is_asked_for_the_word_in_different_ways_and_for_other_talk(self):
        kinds = [kind for kind, _say, _how in prompts("Phantom")]
        self.assertEqual((kinds.count(ALONE), kinds.count(SENTENCE), kinds.count(OTHER)), (11, 4, 5))
        for kind, say, how in prompts("Phantom"):
            self.assertEqual("Phantom" in say, kind != OTHER)
            self.assertTrue(how)

    def test_a_bad_take_says_what_to_do(self):
        quiet = np.zeros(8000, np.float32)
        for sound, words in ((tone(0.6, 0.005), "too quiet"), (tone(0.6, 0.999), "too loud"), (np.concatenate([quiet, tone(0.08), quiet]), "short"),
                             (np.concatenate([quiet, tone(2.5), quiet]), "only the word")):
            self.assertIn(words, trouble(ALONE, sound))
        self.assertEqual(trouble(ALONE, np.concatenate([quiet, tone(0.6), quiet])), "")
        self.assertEqual(trouble(SENTENCE, np.concatenate([quiet, tone(2.5), quiet])), "")

    def test_each_try_is_told_plainly(self):
        self.assertIn("88% sure, 0.1 s after the word", line(1, {"what": "heard", "sure": 2.0, "seconds": 0.1}, "normal"))
        self.assertIn("understood “فانتم”", line(2, {"what": "missed", "sure": None, "text": "فانتم"}, "normal"))
        self.assertIn("no voice was found", line(3, {"what": "silent"}, "normal"))
        self.assertIn("Zoom", line(4, {"what": "paused", "why": "Zoom uses the microphone"}, "normal"))

    def test_the_end_says_where_it_fails_and_offers_what_fits(self):
        heard, near = {"what": "heard", "seconds": 0.1, "sure": 4}, {"what": "missed", "sure": 0.3}
        far, text = {"what": "missed", "sure": -7}, {"what": "missed", "sure": None, "text": "فانتم"}
        self.assertEqual(conclusion([heard] * 10, "normal", True)[1:], ("ok", ""))
        self.assertEqual(conclusion([heard] * 7 + [near] * 3, "normal", True)[1:], ("warning", "easily"))
        self.assertEqual(conclusion([heard] * 3 + [far] * 7, "normal", True)[1:], ("problem", "teach"))
        said, _tone, repair = conclusion([heard] * 7 + [text] * 3, "normal", False)
        self.assertIn("“فانتم”", said)
        self.assertEqual(repair, "teach")
        self.assertIn("2 times no voice", conclusion([heard] * 8 + [{"what": "silent"}] * 2, "normal", True)[0])
        self.assertIn("not like your voice", line(1, {"what": "stranger", "sure": 3.0}, "easily"))
        self.assertEqual(conclusion([heard] * 7 + [{"what": "stranger", "sure": 3.0}] * 3, "easily", True)[1:], ("warning", "teach"))
        slow = {"what": "heard", "seconds": 1.4, "sure": None}
        self.assertEqual(conclusion([slow] * 10, "normal", False)[2], "teach")

    def test_the_result_of_the_teaching_is_honest(self):
        self.assertEqual(learned_message("X", {"sentences": 4, "sentences_heard": 4, "others": 5, "others_heard": 0})[1], "ok")
        self.assertEqual(learned_message("X", {"sentences": 4, "sentences_heard": 1, "others": 5, "others_heard": 0})[1], "warning")


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "my-voice"
        self.memory = SoundMemory(14)
        self.views, self.ended = [], []
        self.listening = SimpleNamespace(held=False, trial=None, state=LISTENING, why="", sense="normal", call=Call("Phantom"))
        self.made = Teaching(self.folder, self.listening, self.memory, Voices, lambda: False, self.views.append, self.ended.append)
        for name, value in (("PAUSE_SECONDS", 0), ("WAIT_SECONDS", 2)):
            self.enterContext(patch.object(teaching, name, value))

    def wait(self, true, seconds=8):
        end = time.monotonic() + seconds
        while not true() and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(true())

    def say(self, count):
        """Speaks each time a new take is asked for."""
        for number in range(1, count + 1):
            self.wait(lambda: self.views and self.views[-1].count.startswith(f"{number} of"))
            time.sleep(0.06)
            self.memory.write(np.concatenate([np.zeros(3000), tone(0.6), np.zeros(14000)]).astype(np.float32))

    def test_the_takes_are_recorded_learned_and_deleted(self):
        def learn(folder, _on_step, _stopped):
            takes = json.loads((folder / name_sound.TAKES).read_text("utf-8"))
            self.assertEqual((takes["word"], len(takes["takes"]), len(list(folder.glob("*.wav")))), ("Phantom", 20, 20))
            (folder / name_sound.LEARNED).write_bytes(b"x")
            return {"sentences": 4, "sentences_heard": 4, "others": 5, "others_heard": 0}
        with patch.object(name_sound, "teach", side_effect=learn):
            self.made.teach("Phantom")
            self.wait(lambda: self.listening.held)  # nothing else listens meanwhile
            self.say(20)
            self.made._thread.join(8)
        self.assertEqual((self.ended, self.views[-1].tone, self.listening.held), ([True], "ok", False))
        self.assertEqual(name_sound.learned_word(self.folder), "Phantom")
        sound = name_sound._read(self.folder / "take-01.wav")
        self.assertTrue(0.7 < len(sound) / RATE < 1.5, len(sound) / RATE)
        self.made.forget()
        self.assertFalse(self.made.has_takes)

    def test_stopping_deletes_the_new_recordings_and_keeps_what_was_learned(self):
        self.folder.mkdir()
        self.made.teach("Phantom")
        self.say(3)
        self.wait(lambda: self.views[-1].count.startswith("4 of"))
        self.made.stop()
        self.made._thread.join(5)
        self.assertEqual((self.ended, self.folder.is_dir(), self.made._new.is_dir()), ([False], True, False))

    def test_the_last_take_can_be_said_again(self):
        self.made.teach("Phantom")
        self.say(2)
        self.wait(lambda: self.views[-1].count.startswith("3 of"))
        self.made.again()
        self.wait(lambda: self.views[-1].count.startswith("2 of"))
        self.made.close()

    def test_silence_is_no_take(self):
        listen = Takes(self.memory, Voices(), threading.Event(), lambda: False)
        threading.Timer(0.1, lambda: self.memory.write(np.zeros(RATE * 3, np.float32))).start()
        self.assertIsNone(listen.next(threading.Event()))

    def test_ten_tries_and_nothing_stays_on(self):
        with patch.object(teaching, "TRIES", 3), patch.object(teaching, "WAIT_SECONDS", 0.3):
            self.made.test(True)
            for number in (1, 2):
                self.wait(lambda: self.views and self.views[-1].note == "Say it now." and self.views[-1].count.startswith(f"{number} of"))
                self.listening.trial({"what": "heard", "seconds": 0.05, "sure": 4.0, "text": ""})
            self.made._thread.join(8)
        self.assertEqual((len(self.views[-1].tries), self.listening.trial, self.ended), (3, None, [False]))
        self.assertIn("2 of 3 heard", self.views[-1].note)
        self.assertFalse(self.folder.exists())  # a test leaves nothing on the disk


class LearnTest(unittest.TestCase):
    def test_a_pattern_is_learned_and_kept(self):
        chance = np.random.default_rng(0)
        wrong = chance.standard_normal((4000, name_sound.STEPS_SEEN * name_sound.SIZE)).astype(np.float32)
        right = chance.standard_normal((200, wrong.shape[1])).astype(np.float32) + 0.4
        learned = name_sound.train(right[:150], wrong, wrong[:0], chance, rounds=150)
        self.assertGreater((learned.sure(right[150:]) > 0).mean(), 0.9)
        self.assertLess((learned.sure(wrong[:1000]) > 0).mean(), 0.05)
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / name_sound.LEARNED
        learned.save(path)
        np.testing.assert_allclose(name_sound.Learned.load(path).sure(right[:5]), learned.sure(right[:5]), rtol=1e-5)

    def test_the_word_ends_where_the_learning_expects_it(self):
        rooms = name_sound.Rooms(np.random.default_rng(1), tone(5))
        with patch.object(rooms, "_noise", side_effect=np.zeros), patch.object(rooms, "_echo", side_effect=lambda sound: sound), \
                patch.object(rooms, "_talking", side_effect=np.zeros):
            for _ in range(5):
                sound = rooms.put(tone(0.5))
                self.assertAlmostEqual((len(sound) - np.nonzero(np.abs(sound) > 0.01 * np.abs(sound).max())[0][-1]) / RATE, 0.35, delta=0.01)

    @unittest.skipUnless(name_sound.installed(), "the models are not on this PC")
    def test_the_helper_hears_sound_as_it_comes_in(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        width = name_sound.STEPS_SEEN * name_sound.SIZE
        name_sound.Learned([[np.zeros((width, 2)), np.zeros(2), np.zeros((2, 1)), np.array([1.5])]], np.zeros(width), np.ones(width)).save(folder / name_sound.LEARNED)
        ear = name_sound.NameEar(folder)
        self.addCleanup(ear.close)
        self.assertEqual([len(ear.hear(tone(0.05))) for _ in range(8)], [0, 1, 0, 1, 1, 0, 1, 1])
        self.assertEqual(ear.hear(tone(0.08)), [1.5])
        ear.forget()
        self.assertEqual(ear.hear(tone(0.05)), [])
        self.assertEqual(ear.hear(tone(0.2)), [-99.0, 1.5, 1.5])  # it must be sure two times in a row


if __name__ == "__main__":
    unittest.main()
