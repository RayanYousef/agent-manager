"""How long a reply stays on screen: never shorter than the voice, never for ever, and only until closed when asked."""
from __future__ import annotations

import json
import os
import queue
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QPointF  # noqa: E402
from PySide6.QtGui import QEnterEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app as voice_hub  # noqa: E402
import assistant_window  # noqa: E402
import speaker  # noqa: E402
from assistant_board import AssistantStore  # noqa: E402
from assistant_window import Assistant, reading_seconds  # noqa: E402
from settings import Settings  # noqa: E402

qt = QApplication.instance() or QApplication([])
SHORT = "Done, it works."  # 5 seconds to read
QUESTION = {"id": "q1", "kind": "question", "title": "Timer", "text": "Stop it?", "choices": [{"id": "yes", "label": "Yes"}], "at": 1}


class Clock:
    """Time that moves only when the test says so, with the timers of the window on it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.timers: list[Timer] = []

    def pass_(self, seconds: float) -> None:
        end = self.now + seconds
        while self.now < end - 1e-6:
            self.now = min(end, self.now + 0.1)
            for timer in self.timers:
                timer.look()


class Timer:
    def __init__(self, clock: Clock, fire, again: bool = False) -> None:
        self.clock, self.fire, self.again, self.ms, self.end = clock, fire, again, 0, None
        clock.timers.append(self)

    def start(self, ms: int | None = None) -> None:
        self.ms = self.ms if ms is None else ms
        self.end = self.clock.now + self.ms / 1000

    def stop(self) -> None:
        self.end = None

    def isActive(self) -> bool:
        return self.end is not None

    def interval(self) -> int:
        return self.ms

    def look(self) -> None:
        if self.end is not None and self.clock.now >= self.end - 1e-6:
            self.end = None
            if self.again:
                self.start()
            self.fire()


class ReplyTimeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.enterContext(patch.object(assistant_window.time, "monotonic", side_effect=lambda: self.clock.now))
        store = AssistantStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json")
        self.store, self.window = store, Assistant(store, lambda: self.level)
        store.on_change = self.window.changed
        self.level = 0.0
        self.small = self.window.small
        self.small._timer.stop()
        self.small._timer = Timer(self.clock, self.small.timed_out.emit)
        if hasattr(self.window, "_watch"):
            self.window._watch.stop()
            self.window._watch = Timer(self.clock, self.window._look, again=True)
            self.window._watch.ms = assistant_window.WATCH_MS
        self.busy = False
        self.window.voice_busy = lambda: self.busy
        self.addCleanup(self.window.close)

    @property
    def open(self) -> bool:
        return self.small.isVisible()

    def closes_after(self, most: float = 600) -> float:
        start = self.clock.now
        while self.open and self.clock.now - start < most:
            self.clock.pass_(0.1)
        self.assertFalse(self.open, "it never closed")
        return self.clock.now - start

    # ---- while there is a voice ----

    def test_it_stays_while_the_voice_speaks_and_a_few_seconds_more(self) -> None:
        for seconds in (-1, 10, 30):
            self.window.seconds = seconds
            self.busy = True
            self.window.show_reply(SHORT)
            self.clock.pass_(90)
            self.assertTrue(self.open, seconds)
            self.busy = False
            self.clock.pass_(2)
            self.assertTrue(self.open, "not in the same moment")
            self.assertLess(self.closes_after(), 3)

    def test_it_stays_in_the_gap_before_the_voice_starts(self) -> None:
        self.busy = True  # it is being made; nothing is heard yet
        self.window.show_reply(SHORT)
        self.clock.pass_(40)
        self.assertTrue(self.open)
        self.window.set_talking(True)
        self.clock.pass_(5)
        self.window.set_talking(False)
        self.busy = False
        self.assertAlmostEqual(self.closes_after(), 3, delta=0.5)

    def test_a_voice_that_begins_a_moment_after_the_text_is_seen_too(self) -> None:
        self.window.show_reply(SHORT)
        self.clock.pass_(0.5)
        self.busy = True
        self.clock.pass_(4.4)  # the voice ends just before the reading time does
        self.busy = False
        self.assertAlmostEqual(self.closes_after(), 3, delta=0.5)

    def test_two_replies_in_the_queue_stay_until_both_were_spoken(self) -> None:
        self.busy = True
        self.window.show_reply("The first one.", {"task": "One"})
        self.window.show_reply("The second one.", {"task": "Two"})
        self.window.set_talking(True)
        self.clock.pass_(12)
        self.window.set_talking(False)  # between the two; the second is still waiting
        self.clock.pass_(12)
        self.assertTrue(self.open)
        self.window.set_talking(True)
        self.clock.pass_(12)
        self.assertEqual(len(self.window._replies), 2)
        self.window.set_talking(False)
        self.busy = False
        self.assertAlmostEqual(self.closes_after(), 3, delta=0.5)

    def test_the_rest_of_the_time_is_used_when_it_is_longer(self) -> None:
        text = "word " * 60  # 24 seconds to read
        self.busy = True
        self.window.show_reply(text)
        self.clock.pass_(6)
        self.busy = False
        self.assertAlmostEqual(self.closes_after(), reading_seconds(text) - 6, delta=0.5)
        self.window.seconds = 30
        self.busy = True
        self.window.show_reply(SHORT)
        self.clock.pass_(6)
        self.busy = False
        self.assertAlmostEqual(self.closes_after(), 24, delta=0.5)

    def test_the_mouse_over_it_still_makes_it_wait(self) -> None:
        self.busy = True
        self.window.show_reply(SHORT)
        QApplication.sendEvent(self.small, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        self.clock.pass_(10)
        self.busy = False
        self.clock.pass_(60)
        self.assertTrue(self.open)
        QApplication.sendEvent(self.small, QEvent(QEvent.Leave))
        self.assertAlmostEqual(self.closes_after(), 3, delta=0.5)
        self.busy = True
        self.window.show_reply(SHORT)
        QApplication.sendEvent(self.small, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        QApplication.sendEvent(self.small, QEvent(QEvent.Leave))  # it left while the voice still speaks
        self.clock.pass_(60)
        self.assertTrue(self.open)

    # ---- without a voice ----

    def test_without_a_voice_the_time_counts_as_before(self) -> None:
        self.window.show_reply(SHORT)
        self.assertAlmostEqual(self.closes_after(), reading_seconds(SHORT), delta=0.2)
        self.window.seconds = 10
        self.window.show_reply(SHORT, silent=True)
        self.assertAlmostEqual(self.closes_after(), 10, delta=0.2)

    def test_a_voice_that_fails_lets_go(self) -> None:
        self.busy = True
        self.window.show_reply(SHORT)
        self.clock.pass_(8)
        self.busy = False  # it gave up without a sound
        self.assertAlmostEqual(self.closes_after(), 3, delta=0.5)

    def test_a_voice_that_hangs_does_not_keep_it_open_for_ever(self) -> None:
        self.busy = True
        self.window.show_reply(SHORT)
        self.clock.pass_(assistant_window.VOICE_SILENT_SECONDS - 5)
        self.assertTrue(self.open)
        self.assertLess(self.closes_after(), 15)
        self.window.show_reply(SHORT)
        self.window.set_talking(True)
        for number in range(400):  # a real voice may be longer than that: its loudness changes all the time
            self.level = 0.2 + number % 7 / 10
            self.clock.pass_(1)
        self.assertTrue(self.open)

    def test_stopping_escape_and_the_close_button_work_at_once(self) -> None:
        for close in (self.window.end_replies, self.small.close_button.click):
            self.busy = True
            self.window.show_reply(SHORT)
            self.assertTrue(self.window.showing_reply)
            close()
            self.assertFalse(self.open)
            self.clock.pass_(30)
            self.assertFalse(self.open)

    def test_an_open_question_stays_and_only_the_reply_goes(self) -> None:
        self.window.set_program(True)
        self.store.set_board({"version": 1, "questions": [QUESTION]})
        self.busy = True
        self.window.show_reply(SHORT)
        self.clock.pass_(60)
        self.assertTrue(self.window._replies)
        self.busy = False
        self.clock.pass_(4)
        self.assertEqual(self.window._replies, [])
        self.clock.pass_(600)
        self.assertTrue(self.open)

    # ---- the switch ----

    def test_off_it_stays_until_the_owner_closes_it(self) -> None:
        self.window.set_auto_close(False)
        self.busy = True
        self.window.show_reply(SHORT)
        self.clock.pass_(20)
        self.busy = False
        self.clock.pass_(3600)
        self.assertTrue(self.open)
        self.window.end_replies()
        self.assertFalse(self.open)

    def test_the_switch_counts_for_the_reply_on_the_screen(self) -> None:
        self.window.show_reply(SHORT)
        self.clock.pass_(2)
        self.window.set_auto_close(False)
        self.clock.pass_(600)
        self.assertTrue(self.open)
        self.window.set_auto_close(True)
        self.assertAlmostEqual(self.closes_after(), reading_seconds(SHORT), delta=0.3)
        self.window.set_auto_close(False)
        self.busy = True
        self.window.show_reply(SHORT)
        self.window.set_auto_close(True)  # while it is spoken
        self.clock.pass_(60)
        self.assertTrue(self.open)


class RealSpeakerTest(unittest.TestCase):
    """`busy` of the real speaker is what the window waits for: it must cover the queue, and end after any failure."""

    def make(self, made) -> speaker.Speaker:
        self.enterContext(patch.object(speaker, "installed", return_value=True))
        self.enterContext(patch.object(speaker.sd, "OutputStream", return_value=MagicMock(latency=0)))
        self.enterContext(patch.object(speaker.Speaker, "_make_one", autospec=True, side_effect=made))
        voice = speaker.Speaker()
        voice.chain = []
        self.addCleanup(voice.close)
        return voice

    def ends(self, voice: speaker.Speaker) -> bool:
        for _ in range(150):
            if not voice.busy:
                return True
            time.sleep(0.02)
        return False

    def test_from_the_first_moment_to_the_last_reply(self) -> None:
        def slow(_speaker, text, voice, speed):
            time.sleep(0.1)
            return np.full(2400, 0.2, dtype=np.float32), 24000
        voice = self.make(slow)
        voice.say("One.", voice="A")
        voice.say("Two.", voice="A")
        self.assertTrue(voice.busy)
        gaps = []
        voice.on_talking = lambda talking: gaps.append((talking, voice.busy))
        self.assertTrue(self.ends(voice))
        self.assertIn((False, True), gaps)  # quiet between the two, and still busy

    def test_a_voice_that_cannot_speak_is_not_busy_for_ever(self) -> None:
        def broken(_speaker, text, voice, speed):
            raise RuntimeError("no voice")
        voice = self.make(broken)
        with self.assertLogs("speaker", "ERROR"):
            voice.say("One.", voice="A")
            self.assertTrue(self.ends(voice))


class AppTest(unittest.TestCase):
    def test_which_voice_the_window_waits_for(self) -> None:
        made = voice_hub.App.__new__(voice_hub.App)
        for says, muted, output, aloud, waits in ((True, False, "both", False, True), (False, False, "both", False, False), (True, True, "both", False, False),
                                                  (True, False, "show", False, False), (True, False, "show", True, True), (True, True, "both", True, True)):
            made._speaker = speaker.Speaker(MagicMock())
            made._speaker._texts, made._speaker._sounds = queue.Queue(), queue.Queue()  # nothing is made or played
            made._speaker.muted, made._speaker.output = muted, output
            if says:
                made._speaker.say("Done.", aloud=aloud)
            self.assertEqual(made._voice_coming(), waits)

    def test_a_saved_time_until_closed_is_the_switch_turned_off(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        made = voice_hub.App.__new__(voice_hub.App)
        for saved, on, seconds in (({"caption_seconds": 0}, False, -1), ({"caption_seconds": 30}, True, 30), ({}, True, -1),
                                   ({"caption_seconds": 10, "caption_auto_close": False}, False, 10)):
            path.write_text(json.dumps(saved), encoding="utf-8")
            made._settings = Settings(path)
            made._read_reply_time()
            self.assertEqual((made._settings.get("caption_auto_close"), made._settings.get("caption_seconds")), (on, seconds))
            made._settings = Settings(path)
            made._read_reply_time()  # the same after a restart
            self.assertEqual((made._settings.get("caption_auto_close"), made._settings.get("caption_seconds")), (on, seconds))


if __name__ == "__main__":
    unittest.main()
