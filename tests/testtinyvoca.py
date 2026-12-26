"""The Egyptian Tiny Voca voice: its helper process, and what is done to the text and the sound. No model is loaded."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import tinyvoca
from tinyvoca import HOP, CannotSay, TinyVoca, halves, shorten_pauses

# Stands in for the helper. The text says what it should do.
HELPER = """
import json, os, sys, time
out = sys.stdout.buffer
def say(body, sound=b""):
    out.write(json.dumps(body).encode() + b"\\n" + sound); out.flush()
START
for line in sys.stdin.buffer:
    asked = json.loads(line)
    if asked["text"] == "stop": os._exit(1)
    if asked["text"] == "hang": time.sleep(60)
    if asked["text"] == "cannot": say({"error": "nothing to read"}); continue
    sound = b"\\n\\x00\\x00\\x3f" * (100 * asked["voice"] + 10)
    say({"samples": len(sound) // 4}, sound)
"""
READY = 'say({"ready": True})'


class HelperTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        self.program = Path(folder) / "helper.py"
        self.enterContext(patch("transcriber.app_folder", return_value=Path(folder)))
        self.enterContext(patch.object(tinyvoca, "__file__", str(self.program)))

    def start(self, at_start: str = READY) -> TinyVoca:
        self.program.write_text(HELPER.replace("START", at_start), encoding="utf-8")
        voice = TinyVoca()
        self.addCleanup(voice.close)
        return voice

    def say(self, voice: TinyVoca, text: str, number: str = "1") -> np.ndarray:
        return np.concatenate(list(voice.stream(text, number, 1.0)))

    def test_the_sound_comes_back_whole_also_with_line_ends_in_it(self) -> None:
        voice = self.start()
        for number, samples in (("1", 110), ("0", 10), ("1", 110)):
            sound = self.say(voice, "أهلا بالـ team.", number)
            self.assertEqual((len(sound), sound.dtype), (samples, np.float32))

    def test_starting_does_not_wait_and_the_first_sentence_does(self) -> None:
        began = time.monotonic()
        voice = self.start("time.sleep(1.5); " + READY)
        self.assertLess(time.monotonic() - began, 1.0)
        self.assertEqual(len(self.say(voice, "أهلا.")), 110)
        self.assertGreater(time.monotonic() - began, 1.5)

    def test_a_text_it_cannot_read_leaves_it_running(self) -> None:
        voice = self.start()
        with self.assertRaises(CannotSay):
            self.say(voice, "cannot")
        self.assertTrue(voice.running)
        self.assertEqual(len(self.say(voice, "أهلا.")), 110)

    def test_one_that_cannot_start_says_why(self) -> None:
        voice = self.start('say({"error": "no Egyptian voice"}); sys.exit(1)')
        with self.assertRaisesRegex(OSError, "no Egyptian voice"):
            self.say(voice, "أهلا.")
        self.assertFalse(voice.running)

    def test_one_that_stops_is_noticed(self) -> None:
        voice = self.start()
        with self.assertRaisesRegex(OSError, "stopped"):
            self.say(voice, "stop")
        self.assertFalse(voice.running)

    def test_one_that_hangs_is_ended(self) -> None:
        voice = self.start()
        self.say(voice, "أهلا.")
        with patch.object(tinyvoca, "ANSWER_SECONDS", 0.3), self.assertRaises(TimeoutError):
            self.say(voice, "hang")
        self.assertFalse(voice.running)


class PauseTest(unittest.TestCase):
    def test_only_long_pauses_get_shorter_and_the_words_stay(self) -> None:
        frames, pause = [10, 40, 10, 3], [False, True, False, True]
        sound = np.concatenate([np.full(10 * HOP, 0.5), np.zeros(40 * HOP), np.full(10 * HOP, 0.25), np.zeros(3 * HOP)]).astype(np.float32)
        short = shorten_pauses(sound, frames, pause, 1.33)
        for level in (0.5, 0.25):
            self.assertEqual(np.count_nonzero(short == level), 10 * HOP)
        self.assertAlmostEqual((len(sound) - len(short)) / HOP, 40 * (1 - 1 / 1.33), delta=0.1)
        self.assertEqual(short.dtype, np.float32)

    def test_a_voice_without_long_pauses_is_not_changed(self) -> None:
        sound = np.linspace(-1, 1, 20 * HOP + 7, dtype=np.float32)
        self.assertTrue(np.array_equal(shorten_pauses(sound, [10, 10], [True, False], 1.0), sound))


class LongTextTest(unittest.TestCase):
    def test_it_is_cut_after_commas_else_in_the_middle(self) -> None:
        self.assertEqual(halves("واحد، اتنين، تلاتة."), ["واحد،", "اتنين،", "تلاتة."])
        self.assertEqual(halves("a b c"), ["a b", "c"])
        self.assertEqual(halves("كلمة"), [])


@unittest.skipUnless(tinyvoca.installed(), "the Tiny Voca voice is not installed")
class RealFrontEndTest(unittest.TestCase):
    def test_every_part_of_a_mixed_sentence_is_read(self) -> None:
        """The makers' text front end with the espeak library, in a process of its own like in the app."""
        code = ("import tinyvoca as t; f = t.load_front_end(); "
                "print(*(len(f.phonemize(x).ids) for x in ('عندي.', 'عندي sessions.', 'عندي sessions الساعة 9:30.')))")
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=tinyvoca.ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertNotIn("Can't read", done.stderr)
        arabic, mixed, numbers = map(int, done.stdout.split())
        self.assertLess(arabic + 5, mixed)
        self.assertLess(mixed + 10, numbers)


if __name__ == "__main__":
    unittest.main()
