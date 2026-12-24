"""The Model settings page: it draws what each model declares, saves changes, and resets one model."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QSlider  # noqa: E402

import model_settings  # noqa: E402
from model_settings import ModelSettings  # noqa: E402
from speech_options import Option  # noqa: E402
from transcriber import SPEECH_MODELS, WHISPER, SpeechModel  # noqa: E402
from ui_widgets import Switch  # noqa: E402

app = QApplication.instance() or QApplication([])
SENSE = "SenseVoice (fastest)"


class ModelSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.saved: dict = {}
        self.page = self.make(list(SPEECH_MODELS), WHISPER)

    def make(self, models: list[str], chosen: str) -> ModelSettings:
        return ModelSettings(models, chosen, lambda: self.saved, self.keep, lambda name: (f"about {name}", "ok"))

    def keep(self, options: dict) -> None:
        self.saved = options

    def test_every_model_shows_exactly_the_options_it_declares(self) -> None:
        kinds = {"choice": QComboBox, "number": QSlider, "switch": Switch, "text": QLineEdit}
        for name, model in SPEECH_MODELS.items():
            self.page.show_model(name)
            self.assertEqual(list(self.page.controls), sorted(self.page.controls, key=[o.key for o in model.options].index))
            self.assertEqual({o.key: kinds[o.kind] for o in model.options}, {k: type(c) for k, c in self.page.controls.items()})
        self.assertEqual(self.saved, {})  # looking changes nothing

    def test_a_change_is_saved_for_that_model_only(self) -> None:
        self.page.controls["beam_size"].setValue(4)  # the fifth step: 5
        self.page.controls["symbols"].click()
        self.page.show_model(SENSE)
        menu = self.page.controls["language"]
        menu.setCurrentIndex(menu.findData("auto"))
        menu.activated.emit(menu.currentIndex())
        self.assertEqual(self.saved, {"whisper-large-v3-turbo": {"beam_size": 5, "symbols": True}, "sensevoice": {"language": "auto"}})
        self.page.show_model(WHISPER)
        self.assertEqual(self.page.controls["beam_size"].value(), 4)

    def test_words_are_saved_when_another_model_is_opened_before_the_wait_is_over(self) -> None:
        box = self.page.controls["words"]
        box.setText("AcmeLabs")
        box.textEdited.emit("AcmeLabs")
        self.assertEqual(self.saved, {})
        self.page.show_model(SENSE)
        self.assertEqual(self.saved, {"whisper-large-v3-turbo": {"words": "AcmeLabs"}})

    def test_reset_touches_one_model(self) -> None:
        self.saved = {"sensevoice": {"threads": 2}, "whisper-large-v3-turbo": {"beam_size": 5}}
        self.page.rebuild()
        self.assertTrue(self.page.reset_button.isEnabled())
        self.page.reset_button.click()
        self.assertEqual(self.saved, {"sensevoice": {"threads": 2}})
        self.assertEqual(self.page.controls["beam_size"].value(), 0)
        self.assertFalse(self.page.reset_button.isEnabled())

    def test_a_new_model_appears_by_itself_and_one_without_options_says_so(self) -> None:
        extra = {"New": SpeechModel("new", "parakeet", options=(Option("speed", "Speed", "Faster.", 1, low=0, high=3),)),
                 "Plain": SpeechModel("plain", "parakeet")}
        with patch.dict(model_settings.SPEECH_MODELS, extra):
            page = self.make(["New", "Plain"], "New")
            self.assertEqual(list(page.controls), ["speed"])
            page.show_model("Plain")
            self.assertEqual(page.controls, {})
            self.assertIn("no settings", page._note.text())

    def test_no_model_installed(self) -> None:
        self.assertFalse(self.make([], "").reset_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
