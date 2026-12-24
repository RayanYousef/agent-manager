"""Characters: found by their folder, harmless when damaged, and drawn only while they are seen."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import characters  # noqa: E402
import robot_view  # noqa: E402
from assistant_board import MOODS as BOARD_MOODS  # noqa: E402
from robot_view import LIVELY_MS, MOODS, QUIET_MS, RobotView  # noqa: E402

app = QApplication.instance() or QApplication([])
FULL = {
    "name": "Test robot", "body": "body.png", "brightness": 1.2, "head": {"left": 0.2, "top": 0.1, "width": 0.6, "height": 0.5},
    "faces": {"front": {"picture": "head.png", "eyes": "light.png", "forehead": "light.png"}, "open": {"picture": "head.png"}},
    "moods": {"calm": "front", "talking": ["front", "open"]}, "lights": {"chest": "light.png", "lines": "light.png"},
    "chest_at": [0.5, 0.8], "eyes_at": [[0.4, 0.6], [0.6, 0.6]],
}


class CharacterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.make("robot", FULL)

    def make(self, name: str, told, pictures=("body.png", "head.png", "light.png")) -> Path:
        place = self.folder / name
        place.mkdir()
        (place / "character.json").write_text(told if isinstance(told, str) else json.dumps(told), encoding="utf-8")
        for picture in pictures:
            image = Image.new("RGBA", (80, 80), (90, 90, 90, 255) if picture != "light.png" else (0, 0, 0, 0))
            if picture == "light.png":
                image.paste((255, 255, 255, 255), (30, 30, 50, 50))
            image.save(place / picture)
        return place

    def test_every_folder_is_listed_and_a_new_one_needs_no_restart(self) -> None:
        self.assertEqual(characters.names(self.folder), {"robot": "Test robot"})
        self.make("cat", {"name": "A cat", "body": "body.png"})
        (self.folder / "no-description").mkdir()
        self.make("broken", "{")
        self.assertEqual(characters.names(self.folder), {"cat": "A cat", "broken": "broken (damaged)", "robot": "Test robot"})
        self.assertEqual(characters.names(self.folder / "nowhere"), {})

    def test_what_the_setting_means(self) -> None:
        self.assertEqual(characters.chosen("", self.folder), "robot")
        self.assertEqual(characters.chosen("none", self.folder), "")
        self.assertEqual(characters.chosen("robot", self.folder), "robot")
        self.assertEqual(characters.chosen("gone", self.folder), "")
        self.assertEqual(characters.chosen("", self.folder / "nowhere"), "")

    def test_a_whole_character(self) -> None:
        made = characters.load("robot", self.folder)
        self.assertEqual((made.name, set(made.faces), made.chest_at), ("Test robot", {"front", "open"}, (0.5, 0.8)))
        self.assertIs(made.face("talking", open_mouth=True), made.faces["open"])
        self.assertIs(made.face("tired"), made.faces["front"])  # not listed: the calm face
        self.assertEqual(QColor(made.body.pixel(5, 5)).red(), 108)

    def test_one_picture_is_enough(self) -> None:
        self.make("cat", {"name": "A cat", "body": "body.png"})
        self.assertIsNone(characters.load("cat", self.folder).face("calm"))

    def test_missing_or_damaged_files_give_no_character_and_no_error(self) -> None:
        for number, change in enumerate(({"body": "gone.png"}, {"body": "../robot/body.png"}, {"body": None}, {"chest_at": [5, 5]},
                                         {"moods": {"calm": "gone"}}, {"faces": {"front": {}}}, {"brightness": "much"}, {"lights": ["light.png"]})):
            self.make(f"bad{number}", {**FULL, **change})
            with self.assertLogs("characters", "WARNING"):
                self.assertIsNone(characters.load(f"bad{number}", self.folder), change)
        place = self.make("torn", FULL)
        (place / "head.png").write_bytes(b"not a picture")
        with self.assertLogs("characters", "WARNING"):
            self.assertIsNone(characters.load("torn", self.folder))
        self.assertIsNone(characters.load("../robot", self.folder))

    def view(self) -> RobotView:
        view = RobotView(lambda: 0.8)
        view.resize(300, 240)
        view.set_character(characters.load("robot", self.folder))
        self.addCleanup(view.close)
        return view

    def test_it_draws_only_while_it_is_seen(self) -> None:
        with patch.object(robot_view, "animations_on", return_value=True):
            view = self.view()
            self.assertFalse(view.moving)
            view.show()
            self.assertTrue(view.moving)
            view.hide()
            self.assertFalse(view.moving)
            self.assertEqual(view._kept, {})
            view.show()
            view.set_character(None)
            self.assertFalse(view.moving)

    def test_the_switch_and_windows_own_switch_make_it_stand_still(self) -> None:
        with patch.object(robot_view, "animations_on", return_value=True) as windows:
            view = self.view()
            view.show()
            view.set_effects(False)
            self.assertFalse(view.moving)
            self.assertEqual(view.grab().toImage(), view.grab().toImage())
            view.set_effects(True)
            self.assertTrue(view.moving)
            windows.return_value = False
            view.set_mood("happy")
            self.assertFalse(view.moving)
            self.assertEqual(view.grab().toImage(), view.grab().toImage())

    def test_every_mood_is_drawn_and_quiet_ones_less_often(self) -> None:
        self.assertEqual(set(MOODS), set(BOARD_MOODS) | {"listening", "talking"})
        with patch.object(robot_view, "animations_on", return_value=True):
            view = self.view()
            view.show()
            pictures = set()
            for mood in MOODS:
                view.set_mood(mood)
                self.assertFalse(view.grab().isNull())
                pictures.add(QColor(view.grab().toImage().scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).pixel(0, 0)).name())
            self.assertGreaterEqual(len(pictures), 5)
            view.set_mood("calm")
            self.assertEqual(view._timer.interval(), QUIET_MS)
            view.set_mood("calm", speaking=True)
            self.assertEqual(view._timer.interval(), LIVELY_MS)

    def test_the_bars_and_the_chest_follow_the_voice(self) -> None:
        view = self.view()
        view.set_mood("talking", speaking=True)
        quiet, loud = view._state(1.0, 0.0), view._state(1.0, 1.0)
        self.assertAlmostEqual(loud["chest"] - quiet["chest"], 0.65)
        self.assertGreater(loud["lines"], quiet["lines"])

    @unittest.skipUnless((characters.FOLDER / "winged-robot").is_dir(), "the robot is only on the owner's PC")
    def test_the_robot_has_no_mouth_that_moves(self) -> None:
        """The owner's wish: while it speaks, only the lights, the bars and the head follow the voice."""
        robot = characters.load("winged-robot")
        self.assertNotIn("talking", robot.faces)
        self.assertIs(robot.face("talking"), robot.faces["front"])
        view = RobotView(lambda: 1.0)
        view.set_character(robot)
        view.resize(408, 328)
        self.addCleanup(view.close)
        asked = []
        real = robot.face
        robot.face = lambda mood, open_mouth=False: asked.append(real(mood, open_mouth)) or asked[-1]
        for mood in MOODS:
            view.set_mood(mood, speaking=True)
            asked.clear()
            for loud in (0.0, 0.43, 1.0):
                view._level, view._loud = (lambda loud=loud: loud), loud
                view.grab()
            self.assertEqual(len(asked), 3)
            self.assertTrue(all(face is asked[0] for face in asked), mood)
            self.assertGreater(view._state(1.0, 1.0)["chest"], view._state(1.0, 0.0)["chest"], mood)

    def test_the_first_robot_stays_out_of_the_public_project(self) -> None:
        root = Path(characters.__file__).resolve().parent
        done = subprocess.run(["git", "check-ignore", "assets/characters/winged-robot/body.webp"], cwd=root, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
