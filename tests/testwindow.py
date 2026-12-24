"""The window: where each page is, and that every setting can still be reached and is saved by its control."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSlider  # noqa: E402

import app as voice_hub  # noqa: E402
from app import PLACES_IN_WINDOW, TAB_ICONS, TABS, VIEWS, App  # noqa: E402
from settings import DEFAULTS, Settings  # noqa: E402
from transcriber import WHISPER  # noqa: E402
from ui_widgets import Switch, WheelGuard  # noqa: E402

qt = QApplication.instance() or QApplication([])
# Not in the window: made by the program, kept beside another setting, or set by dragging the sign or the chat window.
WITHOUT_A_CONTROL = {"speak_port", "speak_key", "voice_muted", "sign_x", "sign_y", "caption_x", "caption_y", "assistant_full"}
SENSE = "SenseVoice (fastest)"


def window(folder: str) -> App:
    """The real window with made-up settings: no model, no sound, no hooks."""
    made = App.__new__(App)
    made._qt = qt
    made._settings = Settings(Path(folder) / "settings.json")
    made._courier = voice_hub._Courier()
    made._dictation = None
    made._problem = made._speak_error = made._loading_model = ""
    made._no_microphone = made._processing = False
    made._capture = None
    made._mic_changes = []
    made._mic_seen = 50
    made._services = voice_hub.ServiceStatus()
    made._speaker = MagicMock(voice="Kokoro: Michael (American, male)", available=True)
    made._duck, made._assistant, made._overlay, made._hub = (MagicMock() for _ in range(4))
    made._store = voice_hub.AssistantStore(Path(folder) / "assistant.json")
    made._tray_silent = MagicMock()
    made._tray, made._tray_toggle = MagicMock(), MagicMock()
    made._reload_timer = QTimer()
    made._window = voice_hub.Window()
    made._wheel_guard = WheelGuard(made._window)
    made._build_window()
    return made


class WindowTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        for name, value in (("voice_sources", ["Kokoro", "Supertonic (Arabic)"]), ("speech_models", [SENSE, WHISPER]),
                            ("chain_speech_models", [SENSE, WHISPER]), ("default_speech_chain", [SENSE]),
                            ("voices_of", ["Michael (American, male)", "Adam (American, male)"]),
                            ("chain_voices", ["Kokoro: Michael (American, male)", "Supertonic (Arabic): Voice 1 (male)",
                                              "Supertonic (Arabic): Voice 2 (male, deep)"])):
            self.enterContext(patch.object(voice_hub, name, return_value=value))
        self.enterContext(patch.object(voice_hub.App, "_show_source_cost"))
        self.enterContext(patch.object(voice_hub.App, "_load_character"))
        self.enterContext(patch.object(voice_hub.characters, "names", return_value={"a-robot": "A robot"}))
        self.enterContext(patch.object(voice_hub.App, "_set_mic"))
        self.enterContext(patch.object(voice_hub.App, "_apply_microphone"))
        self.app = window(folder)

    def test_the_menu_is_short_and_every_page_name_still_opens_one(self) -> None:
        self.assertEqual(TABS, ("Home", "Dictation", "Voice", "Models", "Sound and mic", "Connections"))
        self.assertEqual(len(TAB_ICONS), len(TABS))
        for old in ("Home", "Shortcuts", "Models", "Model settings", "Dictation", "Sign", "Sound", "Voice", "Microphone",
                    "Connections", "While dictating", "Speaking"):
            page, view = PLACES_IN_WINDOW.get(old, (None, 0))
            self.assertIn(page, TABS, old)
            self.app._open_place(page, view)
            self.assertEqual(self.app._pages.currentIndex(), TABS.index(page))
            if page in VIEWS:
                self.assertEqual(self.app._views[page][1].currentIndex(), view)

    def test_model_settings_open_from_their_model_and_lead_back_to_the_list(self) -> None:
        stack = self.app._models_stack
        for leave in (self.app._model_settings.back_button.click,
                      lambda: self.app._views["Models"][0]._group.button(0).click(),
                      lambda: self.app._nav.button(TABS.index("Models")).click()):
            self.app._model_list.settings_buttons[WHISPER].click()
            self.assertEqual((stack.currentIndex(), self.app._model_settings.model), (1, WHISPER))
            leave()
            self.assertEqual(stack.currentIndex(), 0)
        self.assertEqual(self.app._settings.get("speech_options"), {})

    def test_opening_the_window_changes_no_setting(self) -> None:
        self.assertEqual(self.app._settings._values, DEFAULTS)

    def test_every_setting_has_a_control_that_saves_it(self) -> None:
        saved: set[str] = set()
        real = Settings.set

        def keep(settings, key, value) -> None:
            saved.add(key)
            real(settings, key, value)
        with patch.object(Settings, "set", autospec=True, side_effect=keep):
            pages = self.app._pages
            for control in pages.findChildren(Switch):
                control.click()
                control.click()
            for control in pages.findChildren(QSlider):
                control.setValue(control.value() + (1 if control.value() < control.maximum() else -1))
            for control in pages.findChildren(QComboBox):
                if control.count() > 1:
                    index = (control.currentIndex() + 1) % control.count()
                    control.setCurrentIndex(index)
                    control.textActivated.emit(control.itemText(index))
                    control.activated.emit(index)
            for button in pages.findChildren(QPushButton):
                if button.text() in ("Save", "+  Add a fallback") and "groq" not in button.objectName():
                    if button.text() == "Save" and button.parent().findChildren(voice_hub.QLineEdit)[0].echoMode() == voice_hub.QLineEdit.Password:
                        continue  # the Groq key goes to the Windows password store, never touched by a test
                    button.click()
            self.app._captured("dictate_button", {"mouse": 3})
            self.app._captured("request_button", {"mouse": 5})
            self.app._choose_microphone("")
            self.app._dictation = SimpleNamespace(model=SENSE, recording=False, use=lambda new: True, settings_refused=False,
                                                  set_groq=lambda *a: None, set_options=lambda *a: False)
            with patch.object(voice_hub, "Transcriber"), patch.object(voice_hub.threading, "Thread",
                                                                     side_effect=lambda target, daemon: SimpleNamespace(start=target)), \
                    patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), patch.object(voice_hub.App, "_refresh"):
                self.app._model_list.set_current(SENSE)
                self.app._model_list.rows[WHISPER][0].click()
        self.assertEqual(set(DEFAULTS) - saved, WITHOUT_A_CONTROL)


if __name__ == "__main__":
    unittest.main()
