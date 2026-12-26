"""The voice wave: it follows real sound, rests without it, and costs nothing while it rests."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import robot_view  # noqa: E402
from robot_view import MOODS  # noqa: E402
from wave_view import HALF, REST, WaveView  # noqa: E402

app = QApplication.instance() or QApplication([])


class WaveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.windows = self.enterContext(patch.object(robot_view, "animations_on", return_value=True))
        self.loud = 0.8
        self.view = WaveView(lambda: self.loud)
        self.view.resize(408, 92)
        self.view.show()
        self.addCleanup(self.view.close)

    def run_steps(self, count: int) -> None:
        for _ in range(count):
            self.view._timer.timeout.emit()

    def test_it_follows_the_sound_and_then_rests_without_a_timer(self) -> None:
        self.assertFalse(self.view.moving)
        self.view.set_mood("talking", speaking=True)
        self.assertTrue(self.view.moving)
        self.run_steps(1)
        high = self.view.heights()
        self.assertGreater(high[0], 40)
        self.assertEqual(high[1], REST)  # the sound runs outwards
        self.run_steps(5)
        self.assertGreater(self.view.heights()[5], REST)
        self.loud = 0.0  # a pause in the speech
        self.run_steps(HALF * 2)
        self.assertEqual(set(self.view.heights()), {REST})
        self.assertTrue(self.view.moving)
        self.loud = 0.8
        self.run_steps(3)
        self.view.set_mood("calm")
        self.assertTrue(self.view.moving)  # the last sound runs out
        self.run_steps(HALF * 2)
        self.assertFalse(self.view.moving)
        self.assertEqual(set(self.view.heights()), {REST})

    def test_every_mood_has_its_colour_also_at_rest(self) -> None:
        for mood in MOODS:
            self.view.set_mood(mood)
            middle = self.view.grab().toImage()
            seen = QColor(middle.pixel(middle.width() // 2, middle.height() // 2))
            wanted = QColor(MOODS[mood][1])
            self.assertLess(abs(seen.hue() - wanted.hue()), 12, mood)
            self.assertFalse(self.view.moving, mood)

    def test_the_switch_and_windows_own_switch_make_it_stand_still(self) -> None:
        self.view.set_effects(False)
        self.view.set_mood("talking", speaking=True)
        self.assertFalse(self.view.moving)
        self.assertGreater(self.view.heights()[0], REST)  # still seen to be talking
        self.assertEqual(self.view.grab().toImage(), self.view.grab().toImage())
        self.view.set_mood("calm")
        self.assertEqual(set(self.view.heights()), {REST})
        self.view.set_effects(True)
        self.windows.return_value = False
        self.view.set_mood("talking", speaking=True)
        self.assertFalse(self.view.moving)

    def test_a_hidden_one_does_nothing(self) -> None:
        self.view.set_mood("listening", speaking=True)
        self.run_steps(3)
        self.view.hide()
        self.assertFalse(self.view.moving)
        self.assertIsNone(self.view._back)
        self.view.show()
        self.assertTrue(self.view.moving)


if __name__ == "__main__":
    unittest.main()
