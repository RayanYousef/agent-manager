"""The slider: one number for three limits, what it does with the owner's cases, and the three old choices."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import strictness_row  # noqa: E402
from settings import Settings  # noqa: E402
from strictness import LEVELS, OLD_NAMES, Count, count, in_talk, level, meant, starts  # noqa: E402
from strictness_row import StrictnessRow  # noqa: E402

qt = QApplication.instance() or QApplication([])


def case(real, sure, alike=0.5, written=True, **more):
    return {"sure": sure, "peak": sure, "alike": alike, "written": written, "mark": "for-me" if real else "not-for-me", **more}


class LevelTest(unittest.TestCase):
    def test_each_step_is_at_least_as_strict_as_the_one_before(self):
        self.assertGreater(len(LEVELS), 3)
        for easier, stricter in zip(LEVELS, LEVELS[1:]):
            self.assertNotEqual(easier, stricter)
            self.assertTrue(easier.sure <= stricter.sure and easier.alike <= stricter.alike and easier.written <= stricter.written)

    def test_the_old_choices_keep_what_they_did_and_strictly_is_not_the_end(self):
        self.assertEqual([level(OLD_NAMES[name]).sure for name in ("easily", "normal", "strictly")], [0.0, 0.5, 1.5])
        self.assertLess(OLD_NAMES["strictly"], len(LEVELS) - 5)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "settings.json"
            for old, new in OLD_NAMES.items():
                file.write_text(json.dumps({"listen_sense": old}), "utf-8")
                self.assertEqual(Settings(file).get("listen_level"), new)
            file.write_text(json.dumps({"listen_sense": "easily", "listen_level": 9}), "utf-8")
            self.assertEqual(Settings(file).get("listen_level"), 9)

    def test_who_really_called(self):
        for record, truth in (({"became": "sent"}, True), ({"became": "cancelled"}, False), ({"became": "stopped"}, False), ({"became": "ignored"}, None),
                              ({"became": "sent", "guess": "not-for-me"}, False), ({"became": "sent", "guess": "not-for-me", "mark": "for-me"}, True),
                              ({"became": "ignored", "mark": "for-me"}, True), ({"became": "cancelled", "guess": "unclear"}, None), ({}, None)):
            self.assertIs(meant(record), truth, record)

    def test_each_of_the_three_limits_counts(self):
        cases = [case(False, 1.6), case(False, 5, alike=0.3), case(False, 2.4, written=False), case(True, 5), case(True, 1.8), case(True, 2.4, written=False, over=True)]
        self.assertEqual(count(cases, 1), Count(3, 0, 0, 3, 0, 0))
        self.assertEqual(count(cases, 4), Count(3, 1, 0, 3, 0, 0))
        self.assertEqual(count(cases, 6), Count(3, 2, 0, 3, 0, 0))
        self.assertEqual(count(cases, 12), Count(3, 3, 0, 3, 2, 0))
        self.assertTrue(count([case(True, 5, level=6)], 5).easier)

    def test_in_a_talk_with_the_assistant_the_word_need_not_be_written(self):
        held = case(True, 4.6, written=False)
        self.assertIs(starts(held, level(12)), False)
        self.assertIs(starts(dict(held, since=1), level(12)), True)
        self.assertIs(starts(dict(held, since=1, mic=["Zoom"]), level(12)), False)  # a call is open
        self.assertIs(starts(dict(held, since=600), level(12)), False)
        self.assertIs(starts(dict(held, since=1, alike=0.3), level(12)), False)  # the other two limits stay
        self.assertEqual([in_talk({}), in_talk({"since": 0})], [False, True])

    def test_an_old_case_is_only_counted_for_certain_when_it_can_be_known(self):
        old = {"sure": 1.8, "alike": 0.5, "written": True, "became": "sent"}
        self.assertEqual([starts(old, level(number)) for number in (4, 11)], [True, None])  # it may have become much surer
        self.assertIs(starts(dict(old, alike=0.3), level(11)), False)  # the voice says no in any case
        self.assertIs(starts(dict(old, written=False), level(11)), False)
        self.assertEqual([starts(dict(old, peak=peak), level(11)) for peak in (2.9, 6.0)], [False, True])
        self.assertIs(starts(dict(old, why="sound"), level(11)), False)  # there the highest value was kept
        self.assertEqual(count([old], 11), Count(0, 0, 0, 1, 0, 1))


class RowTest(unittest.TestCase):
    def setUp(self):
        self.cases = [case(False, 1.6), case(False, 5, alike=0.3), case(True, 5), case(True, 1.8)]
        self.asked, self.picked = 0, []

        def cases():
            self.asked += 1
            return self.cases
        self.row = StrictnessRow(4, cases)
        self.row.picked.connect(self.picked.append)
        self.addCleanup(self.row.deleteLater)

    def test_it_counts_only_when_it_is_seen_or_moved(self):
        self.row.refresh()
        self.assertEqual(self.asked, 0)
        self.row.show()
        self.assertEqual((self.asked, [each.text() for each in self.row.numbers]), (1, ["0 of 2", "0 of 2"]))
        qt.processEvents()
        self.assertEqual(self.asked, 1)

    def test_the_keyboard_moves_it_and_the_words_follow(self):
        self.row.show()
        before = self.row.rule.text()
        for _ in range(4):
            QTest.keyClick(self.row.slider, Qt.Key_Right)
        self.assertEqual((self.picked, self.row.row.value.text()), ([5, 6, 7, 8], "8 of 12"))
        self.assertEqual([each.text() for each in self.row.numbers], ["2 of 2", "1 of 2"])
        self.assertEqual([bar.part for bar in self.row.bars], [1.0, 0.5])
        self.assertIn("One step to the left: stops 2, misses 0.", self.row.beside.text())
        self.assertNotEqual(self.row.rule.text(), before)
        self.assertIn("small sample", self.row.note.text())
        self.assertFalse(self.row.grab().isNull())

    def test_what_nobody_can_know_is_a_range(self):
        self.cases = [case(True, 1.8, peak=None), case(True, 5)]
        del self.cases[0]["peak"]
        self.row.show()
        self.row.slider.setValue(11)
        self.assertEqual([each.text() for each in self.row.numbers], ["0 of 0", "0 to 1 of 2"])
        self.assertIn("faint part", self.row.note.text())
        self.assertFalse(self.row.grab().isNull())

    def test_without_cases_it_says_so(self):
        self.cases = []
        self.row.show()
        self.assertTrue(self.row.counts.isHidden())
        self.assertIn("once there are some", self.row.note.text())

    def test_the_ends(self):
        for number in range(1, len(LEVELS) + 1):
            self.assertTrue(strictness_row.rule(number))
        self.assertNotIn("left", strictness_row.beside(self.cases, 1))
        self.assertNotIn("right", strictness_row.beside(self.cases, len(LEVELS)))


if __name__ == "__main__":
    unittest.main()
