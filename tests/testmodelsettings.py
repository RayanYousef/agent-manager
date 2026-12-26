"""The speech models on the Models page: choosing one, and the settings each one declares."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QSlider  # noqa: E402

import model_settings  # noqa: E402
from model_settings import ModelList, ModelSettings, name_and_note, shown_name  # noqa: E402
from speech_options import Option  # noqa: E402
from transcriber import SPEECH_MODELS, WHISPER, SpeechModel  # noqa: E402
from ui_widgets import Switch  # noqa: E402

app = QApplication.instance() or QApplication([])
SENSE = "SenseVoice (fastest)"


class ModelSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.saved: dict = {}
        self.page = self.make(WHISPER)

    def make(self, model: str) -> ModelSettings:
        return ModelSettings(model, lambda: self.saved, self.keep, lambda name: (f"about {name}", "ok"))

    def keep(self, options: dict) -> None:
        self.saved = options

    def test_every_model_shows_exactly_the_options_it_declares(self) -> None:
        kinds = {"choice": QComboBox, "number": QSlider, "switch": Switch, "text": QLineEdit}
        for name, model in SPEECH_MODELS.items():
            self.page.show_model(name)
            self.assertEqual(list(self.page.controls), sorted(self.page.controls, key=[o.key for o in model.options].index))
            self.assertEqual({o.key: kinds[o.kind] for o in model.options}, {k: next(kind for kind in kinds.values() if isinstance(c, kind))
                                                                            for k, c in self.page.controls.items()})
        self.assertEqual(self.saved, {})  # looking changes nothing

    def test_a_change_is_saved_for_that_model_only(self) -> None:
        self.page.controls["beam_size"].setValue(4)  # the fifth step: 5
        self.page.controls["symbols"].click()
        self.page.show_model(SENSE)
        menu = self.page.controls["language"]
        menu.setCurrentText("Automatic")
        menu.textActivated.emit("Automatic")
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
            page = self.make("New")
            self.assertEqual(list(page.controls), ["speed"])
            page.show_model("Plain")
            self.assertEqual(page.controls, {})
            self.assertIn("no settings", page._note.text())

    def test_a_closed_group_names_what_was_changed_in_it(self) -> None:
        values = lambda: [made.note.text() for made, _options, _usual in self.page._groups]
        self.assertEqual(values(), ["Normal", "Rarely needed. Nothing changed"])
        self.page.controls["symbols"].click()
        self.page.controls["pause_seconds"].setValue(20)
        self.assertEqual(values(), ["Changed: Pause that ends a sentence", "Changed: Allow symbols"])
        self.page.reset_button.click()
        self.assertEqual(values(), ["Normal", "Rarely needed. Nothing changed"])

    def test_no_model_installed(self) -> None:
        self.assertEqual(self.make("").controls, {})

    def test_advanced_options_are_folded_away_and_reset_keeps_them_open(self) -> None:
        self.assertFalse(self.page.folded.is_open)
        self.page.folded.toggle.click()
        self.assertTrue(self.page.folded.is_open)
        self.page.controls["symbols"].click()
        self.page.reset_button.click()
        self.assertEqual(self.saved, {})
        self.assertTrue(self.page.folded.is_open)

    def test_the_way_back(self) -> None:
        went = []
        self.page.back.connect(lambda: went.append(True))
        self.page.back_button.click()
        self.assertEqual(went, [True])


class ModelListTest(unittest.TestCase):
    def setUp(self) -> None:
        self.list = ModelList(list(SPEECH_MODELS), WHISPER)
        self.picked: list[str] = []
        self.wanted: list[str] = []
        self.list.picked.connect(self.picked.append)
        self.list.settings_wanted.connect(self.wanted.append)

    def chosen(self) -> list[str]:
        return [name for name, (choose, _, _) in self.list.rows.items() if choose.isChecked()]

    def test_a_pick_is_asked_for_and_shown_only_when_the_model_is_there(self) -> None:
        self.list.rows[SENSE][0].click()
        self.assertEqual(self.picked, [SENSE])
        self.assertEqual(self.chosen(), [WHISPER])
        self.list.set_current(SENSE)
        self.assertEqual(self.chosen(), [SENSE])

    def test_the_model_in_use_is_not_asked_for_again(self) -> None:
        self.list.rows[WHISPER][0].click()
        self.assertEqual(self.picked, [])

    def test_the_settings_of_any_model_open_without_choosing_it(self) -> None:
        self.list.set_choosing(False)
        self.list.settings_buttons[SENSE].click()
        self.assertEqual((self.wanted, self.picked), ([SENSE], []))

    def test_a_name_does_not_say_where_a_model_runs(self) -> None:
        self.assertEqual(name_and_note(WHISPER), ("Whisper large v3 turbo", "Slow"))
        self.assertEqual(shown_name("Whisper Egyptian (Arabic with English, graphics card)"), "Whisper Egyptian (Arabic with English)")
        self.assertEqual([shown_name(name) for name in (SENSE, "Plain")], [SENSE, "Plain"])

    def test_the_state_of_a_model_is_a_second_line(self) -> None:
        self.assertTrue(self.list.states[SENSE].isHidden())
        self.list.show_states({SENSE: ("Loaded", False), "Nobody": ("Loaded", True)})
        self.assertEqual((self.list.states[SENSE].text(), self.list.states[SENSE].isHidden()), ("Loaded", False))

    def test_badges_and_the_number_of_changed_settings(self) -> None:
        self.list.paint({WHISPER: ("In use", "ok")}, {"sensevoice": {"threads": 2, "use_itn": False}, "whisper-large-v3-turbo": {"beam_size": 1}})
        self.assertEqual(self.list.rows[WHISPER][1].text(), "In use")
        self.assertTrue(self.list.rows[SENSE][1].isHidden())
        self.assertIn("2 settings changed", self.list.rows[SENSE][2].text())
        self.assertNotIn("changed", self.list.rows[WHISPER][2].text())


if __name__ == "__main__":
    unittest.main()
