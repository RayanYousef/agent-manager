"""The owner's list of what started a request: what is kept, for how long, and what the page shows."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import wave
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

import wake_log  # noqa: E402
import wake_page  # noqa: E402
from ui_widgets import Badge  # noqa: E402
from wake_log import BUTTON, CANCELLED, IGNORED, KEEP_DAYS, RIGHT, SENT, STOPPED, WORD, WRONG, WakeLog, few_words  # noqa: E402

qt = QApplication.instance() or QApplication([])
SOUND = np.full(8000, 0.5, dtype=np.float32)


class Clock:
    def __init__(self):
        self.at = datetime(2026, 1, 20, 12, 0)

    def __call__(self):
        return self.at.timestamp()


class ListTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "wakes"
        self.clock, self.changes = Clock(), []
        self.wakes = self.open()

    def open(self):
        made = WakeLog(self.folder, now=self.clock, on_change=lambda: self.changes.append(1), about_now=lambda: {"mic": ["Zoom"]})
        self.addCleanup(made.written)
        return made

    def test_a_record_is_there_at_once_and_after_a_restart(self):
        which = self.wakes.add(WORD, SOUND, sure=2.3, alike=0.5, over=None)
        self.assertEqual(self.wakes.get(which)["sure"], 2.3)
        self.wakes.set(which, became=SENT, text="What time is it?")
        self.wakes.set(which, mark=WRONG)
        self.wakes.written()
        record, = self.open().day()
        self.assertEqual((record["became"], record["text"], record["mark"], record["mic"], "over" in record), (SENT, "What time is it?", WRONG, ["Zoom"], False))
        with wave.open(str(self.wakes.clip(which)), "rb") as clip:
            self.assertEqual((clip.getframerate(), clip.getnframes()), (16000, 8000))
        self.assertTrue(self.changes)

    def test_a_text_that_was_not_sent_outlives_a_restart_but_not_for_long(self):
        self.wakes.hold("one", "The whole text")
        self.wakes.hold("two", "Another")
        self.wakes.written()
        again = self.open()
        self.assertEqual((again.held("one"), again.held("none")), ("The whole text", ""))
        self.assertEqual((again.release("one"), again.release("one"), again.held("one")), ("The whole text", "", ""))
        again.written()
        self.assertEqual(list(json.loads((self.folder / "held.json").read_text("utf-8"))), ["two"])
        self.clock.at += timedelta(days=wake_log.KEEP_HELD_DAYS, minutes=1)
        self.assertEqual(again.held("two"), "")
        again.tidy()
        again.written()
        self.assertFalse((self.folder / "held.json").exists())
        for number in range(wake_log.MOST_HELD + 3):
            again.hold(str(number), "text")
        self.assertEqual((again.held("2"), again.held("3")), ("", "text"))
        again.forget_all()
        again.written()
        self.assertEqual((again.held("3"), (self.folder / "held.json").exists()), ("", False))
        (self.folder / "held.json").write_text("{half", "utf-8")
        with self.assertLogs("wake-log"):
            self.assertEqual(self.open().held("3"), "")

    def test_a_clip_is_short_and_only_kept_when_the_owner_wants_it(self):
        long = self.wakes.add(WORD, np.zeros(16000 * 20, np.float32))
        self.wakes.keep_clips = False
        without = self.wakes.add(WORD, SOUND)
        self.wakes.written()
        with wave.open(str(self.wakes.clip(long)), "rb") as clip:
            self.assertLessEqual(clip.getnframes() / 16000, 3)
        self.assertIsNone(self.wakes.clip(without))
        self.wakes.forget_clips()
        self.wakes.written()
        self.assertIsNone(self.wakes.clip(long))

    def test_old_days_go_with_their_texts_and_clips_and_only_numbers_of_marked_ones_stay(self):
        old = self.wakes.add(WORD, SOUND, sure=1.9)
        self.wakes.set(old, became=SENT, text="Something private", mark=WRONG)
        self.wakes.set(self.wakes.add(WORD, sure=4.0), became=SENT, text="Not marked")
        self.wakes.written()
        os.utime(self.wakes.clip(old), (self.clock(), self.clock()))
        self.clock.at += timedelta(days=KEEP_DAYS)
        self.wakes.add(BUTTON)
        self.wakes.written()
        self.assertEqual(len(self.wakes.days()), 2)
        self.clock.at += timedelta(days=1)
        self.wakes.add(BUTTON)  # nothing looks at a clock: the first record of a day tidies up
        self.wakes.written()
        self.assertEqual(self.wakes.days(), ["2026-02-04", "2026-02-03"])
        self.assertIsNone(self.wakes.clip(old))
        kept = [json.loads(line) for line in (self.folder / "marked.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual([(record["sure"], record["mark"], "text" in record) for record in kept], [(1.9, WRONG, False)])

    def test_the_owner_deletes_everything(self):
        self.wakes.add(WORD, SOUND)
        self.wakes.forget_all()
        self.wakes.written()
        self.assertEqual((self.wakes.day(), list(self.folder.glob("**/*.*"))), ([], []))

    def test_the_cases_are_read_once_and_again_after_a_change(self):
        known = lambda record: {SENT: True, CANCELLED: False}.get(record.get("became"))
        first, second = self.wakes.add(WORD, sure=2.0), self.wakes.add(WORD, sure=3.0)
        self.wakes.add(BUTTON)
        self.wakes.set(first, became=SENT, text="Private")
        self.wakes.written()
        self.assertEqual([(case["sure"], "text" in case) for case in self.wakes.cases(known)], [(2.0, False)])
        with patch.object(WakeLog, "_read", side_effect=AssertionError("read again")):
            self.wakes.cases(known)
            self.wakes.set(second, became=CANCELLED)
            self.assertEqual(len(self.wakes.cases(known)), 2)

    def test_half_a_line_costs_only_that_line(self):
        self.wakes.add(WORD, sure=2.0)
        self.wakes.written()
        with open(self.folder / f"{self.wakes.today}.jsonl", "a", encoding="utf-8") as file:
            file.write('{"id": "x", "a')
        self.assertEqual(len(self.open().day()), 1)

    def test_a_few_words_around_the_word(self):
        text = "one two three four Phantom, six seven eight nine ten"
        self.assertEqual(few_words(text, (19, 26)), "… two three four Phantom, six seven eight nine …")
        self.assertEqual(few_words("Phantom, go", (0, 7)), "Phantom, go")
        self.assertEqual(few_words("go (Phantom)", (4, 11)), "go (Phantom)")
        self.assertEqual(few_words(text, None), "one two three four Phantom, six seven …")


class PageTest(ListTest):
    def setUp(self):
        super().setUp()
        self.sendable = set()
        self.panel = wake_page.WakePanel(self.wakes, lambda: "Phantom", self.sendable.__contains__, True)
        self.addCleanup(self.panel.deleteLater)

    def shown(self):
        self.panel.show()
        self.panel.refresh()
        return [badge.text() for badge in self.panel._rows.findChildren(Badge)]

    def press(self, text, last=False):
        [press for press in self.panel._rows.findChildren(QPushButton) if press.text() == text][-1 if last else 0].click()

    def three(self):
        made = []
        for became, facts in ((SENT, {"text": "What time is it?"}), (STOPPED, {"around": "We put …", "written": False}), (IGNORED, {}), (CANCELLED, {})):
            made.append(self.wakes.add(WORD, sure=2.0, alike=0.1 if became == IGNORED else 0.5))
            self.wakes.set(made[-1], became=became, **facts)
            self.clock.at += timedelta(minutes=1)
        self.wakes.set(self.wakes.add(BUTTON), became=SENT, text="Go")
        self.wakes.written()
        return made

    def test_the_filter(self):
        self.three()
        found = {}
        for index, name in enumerate(wake_page.FILTERS):
            self.panel.filters.choose(index)
            found[name] = self.shown()
        self.assertEqual(found, {"My word": ["Cancelled", "Not sent", "Sent"], "Sent": ["Sent", "Sent"], "Not sent": ["Cancelled", "Not sent"],
                                 "Ignored": ["Ignored"], "All": ["Sent", "Cancelled", "Ignored", "Not sent", "Sent"]})
        self.assertEqual(wake_page.in_short(self.wakes.day()), "Today 3 by your word  ·  1 sent  ·  2 not sent  ·  1 ignored")

    def test_one_click_says_that_it_was_not_meant(self):
        sent, stopped, *_ = self.three()
        self.sendable.add(stopped)
        marks, sends = [], []
        self.panel.marked.connect(lambda *mark: marks.append(mark))
        self.panel.send_wanted.connect(sends.append)
        self.panel.filters.choose(1)
        self.shown()
        self.press("Not for Phantom")
        self.assertEqual(marks, [(sent, WRONG)])
        self.wakes.set(sent, mark=WRONG)
        self.shown()
        self.press("Undo")
        self.assertEqual(marks[-1], (sent, None))
        self.panel.filters.choose(2)
        self.shown()
        self.press("Send it")
        self.press("It was for Phantom", last=True)  # the first one is the cancelled one: that counts as a false start too
        self.assertEqual((sends, marks[-1]), ([stopped], (stopped, RIGHT)))

    def test_nothing_is_built_while_it_cannot_be_seen(self):
        self.three()
        self.panel.refresh()
        self.assertEqual(self.panel._rows.findChildren(QLabel), [])
        self.assertEqual(len(self.shown()), 3)

    def test_a_long_day_is_shown_in_parts(self):
        for _ in range(wake_page.FIRST_ROWS + 5):
            self.wakes.set(self.wakes.add(WORD, sure=2.0), became=SENT, text="Go")
        self.wakes.written()
        self.assertEqual(len(self.shown()), wake_page.FIRST_ROWS)
        self.press("Show more (5)")
        self.assertEqual(len(self.shown()), wake_page.FIRST_ROWS + 5)

    def test_deleting_the_list_needs_two_clicks(self):
        asked = []
        self.panel.forget_wanted.connect(lambda: asked.append(1))
        self.panel.show()
        self.panel.forget.click()
        self.panel.hide()  # that was no yes
        self.panel.show()
        self.panel.forget.click()
        self.assertEqual(asked, [])
        self.panel.forget.click()
        self.assertEqual(asked, [1])

    def test_an_earlier_day(self):
        self.three()
        self.clock.at += timedelta(days=1)
        self.assertEqual(self.shown(), [])
        self.panel._fill_days()
        self.assertEqual([self.panel.days.itemText(at) for at in range(self.panel.days.count())], ["Today", "Yesterday"])
        self.panel._pick_day(self.panel.days.itemData(1))
        self.assertEqual(len(self.shown()), 3)


if __name__ == "__main__":
    unittest.main()
