"""Turning other programs down: the window never waits for it, the order holds, and the volumes always come back."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import audio_thread
import duck


class Volume:
    def __init__(self, level: float) -> None:
        self.level = level

    def GetMasterVolume(self) -> float:
        return self.level

    def SetMasterVolume(self, level: float, _context) -> None:
        self.level = level


class DuckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory())) / "volume-state.json"
        self.music = Volume(0.8)
        self.process = 1  # its process number; 0: it is closed
        self.ready = threading.Event()  # Windows takes its time to list the programs
        self.addCleanup(self.ready.set)

        def others():
            self.ready.wait(5)
            return [(f"music|{self.process}", self.music)] if self.process else []
        self.enterContext(patch.object(duck, "_others", side_effect=others))
        self.own = Volume(1.0)
        self.enterContext(patch.object(duck, "_own", side_effect=lambda: [self.own]))
        self.duck = duck.Duck(self.state)

    def finish(self) -> None:
        self.ready.set()
        audio_thread.call(lambda: None)  # runs after everything that was asked for before

    def test_the_caller_does_not_wait_and_the_programs_go_down(self) -> None:
        began = time.monotonic()
        self.duck.begin(50)
        self.duck.adjust(20)
        self.assertLess(time.monotonic() - began, 1)
        self.assertEqual(self.music.level, 0.8)
        self.finish()
        self.assertAlmostEqual(self.music.level, 0.8 * 0.2 ** 1.66)
        self.assertTrue(self.state.is_file())

    def test_the_log_says_to_what_level_so_100_percent_is_seen(self) -> None:
        with self.assertLogs("duck", "INFO") as told:
            self.duck.begin(100)
            self.finish()
        self.assertIn("down to 100%", told.output[0])
        self.assertEqual(self.music.level, 0.8)
        self.duck.adjust(20)  # the slider is moved while the voice talks
        self.finish()
        self.assertAlmostEqual(self.music.level, 0.8 * 0.2 ** 1.66)

    def test_down_and_up_right_after_each_other_ends_up(self) -> None:
        for _ in range(3):
            self.duck.begin(20)
            self.duck.end()
        self.finish()
        self.assertEqual(self.music.level, 0.8)
        self.assertFalse(self.state.exists())

    def test_a_program_that_closes_while_it_is_turned_down_comes_back_at_its_own_level(self) -> None:
        self.ready.set()
        for number in (1, 2):
            self.duck.begin(20)
            self.finish()
            self.process = 0
            self.duck.end(wait=True)
            self.assertAlmostEqual(self.music.level, 0.8 * 0.2 ** 1.66)  # Windows remembers this
            self.process = number + 1
            self.duck = duck.Duck(self.state)  # also after a restart of Voice Hub
            self.duck.begin(20)
            self.finish()
            self.assertAlmostEqual(self.music.level, 0.8 * 0.2 ** 1.66)  # once, not twice
            self.duck.end(wait=True)
            self.assertAlmostEqual(self.music.level, 0.8)
        self.assertEqual(list(self.state.parent.iterdir()), [])

    def test_the_same_when_the_others_are_turned_off_completely(self) -> None:
        self.ready.set()
        self.duck.begin(0)
        self.finish()
        self.process = 0
        self.duck.end(wait=True)
        self.process = 2
        self.duck.begin(20)
        self.duck.end(wait=True)
        self.assertAlmostEqual(self.music.level, 0.8)

    def test_a_level_the_owner_chose_meanwhile_stays(self) -> None:
        self.ready.set()
        self.duck.begin(20)
        self.finish()
        self.process = 0
        self.duck.end(wait=True)
        self.process, self.music.level = 2, 0.3
        self.duck.begin(20)
        self.duck.end(wait=True)
        self.assertAlmostEqual(self.music.level, 0.3)

    def test_voice_hub_corrects_its_own_level_but_not_one_the_owner_chose(self) -> None:
        self.ready.set()
        for level, wanted in ((0.2 ** 1.66, 1.0), ((0.2 ** 1.66) ** 2, 1.0), (0.4 ** 1.66, 1.0), (1.0, 1.0), (0.07, 0.07), (0.01, 0.01), (0.5, 0.5), (0.0, 0.0)):
            self.own.level = level
            self.duck.begin(20)
            self.duck.end(wait=True)
            self.assertAlmostEqual(self.own.level, wanted, msg=str(level))
        self.assertFalse(any(duck._by_mistake(percent / 100) for percent in range(101)))

    def test_no_copy_of_voice_hub_is_another_program(self) -> None:
        python = Path(getattr(sys, "_base_executable", sys.executable)).parent
        process = lambda file: SimpleNamespace(pid=-1, exe=lambda: str(file), name=lambda: Path(file).name)
        self.assertTrue(duck._is_voice_hub(SimpleNamespace(pid=os.getpid())))
        self.assertTrue(duck._is_voice_hub(process(python / "pythonw.exe")))  # another copy, the owner's or a test's
        self.assertTrue(duck._is_voice_hub(process(python / "python.exe")))
        self.assertTrue(duck._is_voice_hub(process(python.resolve() / "pythonw.exe")))  # the same folder by its other name
        self.assertFalse(duck._is_voice_hub(process("C:/Music/player.exe")))
        self.assertFalse(duck._is_voice_hub(process("C:/Other/python.exe")))
        self.assertFalse(duck._is_voice_hub(None))

    def test_when_the_app_closes_the_volumes_are_back_before_it_goes_on(self) -> None:
        self.ready.set()
        self.duck.begin(20)
        self.duck.end(wait=True)
        self.assertEqual(self.music.level, 0.8)

    def test_an_error_does_not_stop_what_comes_after_it(self) -> None:
        self.ready.set()
        with patch.object(self.music, "GetMasterVolume", side_effect=OSError("gone")), self.assertLogs("duck", "ERROR"):
            self.duck.begin(20)
            self.finish()
        self.duck.begin(20)
        self.duck.end(wait=True)
        self.assertEqual(self.music.level, 0.8)


if __name__ == "__main__":
    unittest.main()
