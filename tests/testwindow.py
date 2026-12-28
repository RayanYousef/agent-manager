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
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QMenu, QPushButton, QSlider  # noqa: E402

import app as voice_hub  # noqa: E402
from app import PLACES_IN_WINDOW, TAB_ICONS, TABS, VIEWS, App  # noqa: E402
from model_memory import Holder, ModelMemory  # noqa: E402
from settings import DEFAULTS, Settings  # noqa: E402
from transcriber import WHISPER  # noqa: E402
from ui_widgets import Switch, WheelGuard  # noqa: E402

qt = QApplication.instance() or QApplication([])
# Not in the window: made by the program, kept beside another setting, or set by dragging the sign or the chat window.
WITHOUT_A_CONTROL = {"speak_port", "speak_key", "voice_muted", "sign_x", "sign_y", "caption_x", "caption_y", "assistant_full",
                     "away_sign_x", "away_sign_y", "review_places", "review_full"}
SENSE = "SenseVoice (fastest)"
LOAD_CHARACTER = App._load_character  # the real one; the tests below replace it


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
    made._problems_told, made._problems_shown = {}, {}
    made._mic_changes = []
    made._mic_seen = 50
    made._services = voice_hub.ServiceStatus()
    made._speaker = MagicMock(voice="Kokoro: Michael (American, male)", available=True, _asked="", busy=False)
    made._memory = ModelMemory(card=lambda: ("Test card", 4096, 3000))
    for key in ("kokoro", "omnivoice", "sensevoice"):
        made._memory.register(key, Holder(lambda: True, lambda: True, lambda: False))
    made._duck, made._assistant, made._overlay, made._hub, made._waiting = (MagicMock() for _ in range(5))
    made._store = voice_hub.AssistantStore(Path(folder) / "assistant.json")
    made._tray_silent = MagicMock()
    made._tray, made._tray_toggle = MagicMock(), MagicMock()
    made._reload_timer, made._duck_timer = QTimer(), QTimer()
    made._kept_back = {}
    made._wakes = voice_hub.wake_log.WakeLog(Path(folder) / "wakes")
    made._window = voice_hub.Window()
    made._wheel_guard = WheelGuard(made._window)
    made._build_window()
    return made


class WindowTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        for name, value in (("voice_sources", ["Kokoro", "Supertonic (Arabic)", "OmniVoice"]), ("speech_models", [SENSE, WHISPER]),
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
        self.addCleanup(self.app._wakes.written)  # before the folder is deleted

    def test_the_menu_is_short_and_every_page_name_still_opens_one(self) -> None:
        self.assertEqual(TABS, ("Home", "Talking", "Replies", "Models", "Setup"))
        self.assertEqual(len(TAB_ICONS), len(TABS))
        self.assertEqual(VIEWS, {"Models": ("Speech to text", "Text to speech")})
        for old in ("Home", "Shortcuts", "Models", "Model settings", "Dictation", "Sign", "Sound", "Voice", "Microphone", "Connections",
                    "While dictating", "Speaking", "Talking", "Words", "Sign on screen", "Replies", "Speech to text", "Text to speech",
                    "Keep loaded", "Fallback order", "Groq", "Sound and mic", "Other sound"):  # all names there ever were
            self.assertIn(old, PLACES_IN_WINDOW)
        for name, (page, view, *group) in PLACES_IN_WINDOW.items():
            self.app._open_place(page, view, *group)
            self.assertEqual(self.app._pages.currentIndex(), TABS.index(page), name)
            if page in VIEWS:
                self.assertEqual(self.app._views[page][1].currentIndex(), view, name)
            for title in group:
                self.assertTrue(self.app._groups[title][0].is_open, name)

    def test_the_sliders_say_when_nothing_is_turned_down_and_when_the_voice_suffers(self) -> None:
        rows = {row.slider.accessibleName(): row for row in self.app._pages.findChildren(voice_hub.SliderRow)}
        others, loud = rows["How loud they stay"], rows["Loudness"]
        others.slider.setValue(4)
        self.assertEqual((others.value.text(), self.app._settings.get("others_volume")), ("20%", 20))
        others.slider.setValue(20)
        self.assertIn("not turned down", others.value.text())
        self.app._duck.adjust.assert_called_with(100)
        loud.slider.setValue(12)
        self.assertEqual(loud.value.text(), "300%")
        loud.slider.setValue(40)
        self.assertIn("less natural", loud.value.text())
        self.assertEqual(self.app._speaker.loudness, 10)

    def test_every_group_is_closed_at_first_and_says_how_it_is(self) -> None:
        for name, (made, _page) in self.app._groups.items():
            self.assertFalse(made.is_open, name)
            self.assertTrue(made.note.text(), name)
        note = lambda name: self.app._groups[name][0].note.text()
        self.app._settings.set("sign_locked", True)
        self.assertIn("Locked", note("Sign on screen"))
        self.app._settings.set("show_indicator", False)
        self.assertEqual(note("Sign on screen"), "Off")
        self.app._settings.set("mic_level", 40)
        self.assertIn("40%", note("Microphone"))
        self.app._settings.set("caption_auto_close", False)
        self.assertIn("Stays until I close it", note("Reply window"))
        self.app._store.change_word("AcmeLabs", "add_word")
        self.app._show_words_used()
        self.assertEqual(note("Words to expect"), "1 word  ·  all used")

    def test_the_reply_window_is_chosen_on_two_pages_and_counts_at_once(self) -> None:
        self.assertEqual(self.app._settings.get("window_look"), "now")
        self.app._look_picker.buttons["slim"].click()
        self.app._assistant.set_look.assert_called_with("slim")
        self.assertEqual((self.app._settings.get("window_look"), self.app._quick.look.currentText()), ("slim", "Slim window"))
        self.app._quick.look.activated.emit(3)
        self.app._assistant.set_look.assert_called_with("small-sign")
        self.assertTrue(self.app._look_picker.buttons["small-sign"].isChecked())

    def test_the_choice_of_a_place_is_with_each_model(self) -> None:
        self.app._open_voice_settings("OmniVoice")
        omnivoice = self.app._voice_settings.place_card
        self.assertIsNone(omnivoice.place.menu)  # one place only: it says so, and offers nothing
        self.assertIn("Graphics card only", [text.text() for text in omnivoice.findChildren(QLabel)])
        self.app._open_voice_settings("Kokoro")
        kokoro = self.app._voice_settings.place_card
        kokoro.place.menu.textActivated.emit("Graphics card")
        self.app._open_model_settings(SENSE)
        self.app._model_settings.place_card.place.menu.textActivated.emit("Graphics card")
        self.assertEqual(self.app._settings.get("runs_on"), {"kokoro": "graphics card", "sensevoice": "graphics card"})
        kokoro.place.menu.textActivated.emit("Processor")
        self.assertEqual(self.app._settings.get("runs_on"), {"sensevoice": "graphics card"})
        self.app._memory._holders["kokoro"].loaded = lambda: True
        self.app._set_runs_on({"kokoro": "graphics card"})
        self.app._memory._on["kokoro"] = "processor"
        self.app._memory._stay_off("kokoro", "There is no room.")
        self.app._paint_memory()
        self.assertFalse(kokoro.place.trouble.isHidden())
        self.assertEqual(self.app._source_list.states["Kokoro"].text(), "Loaded  ·  processor  ·  There is no room")

    def test_a_model_is_loaded_and_unloaded_from_its_settings(self) -> None:
        self.app._open_voice_settings("Kokoro")
        card = self.app._voice_settings.place_card
        with patch.object(self.app, "_load_now") as load, patch.object(self.app, "_unload_now") as unload:
            card.now.click()
            self.app._memory._holders["kokoro"].loaded = lambda: True
            self.app._paint_memory()
            self.assertEqual((card.now.text(), card.badge.text()), ("Unload now", "Loaded"))
            card.now.click()
        load.assert_called_once_with("kokoro")
        unload.assert_called_once_with("kokoro")

    def test_visiting_everything_changes_no_setting_and_chooses_no_model(self) -> None:
        with patch.object(voice_hub.App, "_on_speech_model") as speech:
            for place in PLACES_IN_WINDOW.values():
                self.app._open_place(*place)
            for name in self.app._model_list.rows:
                self.app._model_list.settings_buttons[name].click()
            for source in self.app._source_list.rows:
                self.app._source_list.settings_buttons[source].click()
                self.assertEqual((self.app._voices_stack.currentIndex(), self.app._voice_settings.source), (1, source))
        speech.assert_not_called()
        self.assertEqual(self.app._settings._values, DEFAULTS)
        self.assertEqual(self.app._speaker.voice, "Kokoro: Michael (American, male)")

    # ---- the Home page ----

    def test_the_quick_settings_and_the_pages_always_show_the_same(self) -> None:
        quick, get = self.app._quick, self.app._settings.get
        outputs = lambda: [choice._group.checkedId() for choice in self.app._output_choices]
        quick.output.button(2).click()
        self.assertEqual((get("voice_output"), outputs()), (voice_hub.SILENT, [2, 2]))
        self.app._output_choices[1].button(1).click()
        self.assertEqual((get("voice_output"), outputs()), ("Speak and show", [1, 1]))
        self.app._set_output("Speak out loud")  # as the tray does
        self.assertEqual(outputs(), [0, 0])
        quick.avatar.click()
        self.assertEqual((get("assistant_character"), self.app._avatar_switch.isChecked()), ("none", False))
        self.app._avatar_switch.click()
        self.assertTrue(quick.avatar.isChecked())
        self.app._source_list.rows["Supertonic (Arabic)"][0].click()  # another voice model
        self.assertTrue(get("voice").startswith("Supertonic (Arabic): "))
        self.assertEqual(quick.voice.currentData(), get("voice"))
        kokoro = quick.voice.findData("Kokoro: Michael (American, male)")
        self.assertEqual(kokoro, -1)  # it was never picked here, only used at start
        self.app._choose_voice("Kokoro: Adam (American, male)")
        self.assertEqual([quick.voice.itemData(index) for index in range(2)],
                         ["Kokoro: Adam (American, male)", "Supertonic (Arabic): Michael (American, male)"])
        quick.voice.activated.emit(1)
        self.assertEqual((get("voice"), self.app._source_list.current(), self.app._voice_menu.currentText()),
                         ("Supertonic (Arabic): Michael (American, male)", "Supertonic (Arabic)", "Michael (American, male)"))
        self.app._captured("dictate_button", {"mouse": 3})
        self.assertIn("Middle", quick.buttons.text())

    def test_all_voices_leads_to_the_voices_and_changes_nothing(self) -> None:
        quick = self.app._quick
        quick.voice.setCurrentIndex(quick.voice.count() - 1)
        quick.voice.activated.emit(quick.voice.count() - 1)
        self.assertEqual((TABS[self.app._pages.currentIndex()], self.app._views["Models"][1].currentIndex()), ("Models", 1))
        self.assertEqual(quick.voice.currentData(), "Kokoro: Michael (American, male)")
        self.assertEqual(self.app._settings._values, DEFAULTS)

    def test_the_quick_speech_model_waits_until_the_model_is_there(self) -> None:
        quick = self.app._quick
        self.app._settings.set("speech_model", SENSE)
        with patch.object(voice_hub.App, "_on_speech_model") as pick:
            fresh = quick.speech_picked
            fresh.disconnect()
            fresh.connect(self.app._on_speech_model)
            index = quick.speech.findData(WHISPER)
            quick.speech.setCurrentIndex(index)
            quick.speech.activated.emit(index)
        pick.assert_called_once_with(WHISPER)
        self.assertEqual(quick.speech.currentData(), SENSE)
        self.app._loading_model = WHISPER
        self.app._paint_models()
        self.assertFalse(quick.speech.isEnabled())
        self.assertIn("Loading", quick.speech.currentText())

    def test_warnings_are_there_only_while_true_and_their_button_fixes_them(self) -> None:
        shown = self.app._warnings
        self.app._settings.set("speech_model", WHISPER)  # its backup is SenseVoice
        self.assertEqual((shown.texts, shown.isHidden()), ([], True))
        self.app._speaker.output = "both"
        self.app._set_voice(False)
        self.assertEqual(len(shown.texts), 1)
        self.assertIn("muted", shown.texts[0])
        shown.buttons[0].click()
        self.assertEqual((shown.texts, self.app._settings.get("voice_muted")), ([], False))
        self.app._settings.set("speech_model", SENSE)  # the only backup is the model itself
        self.assertIn("nothing takes over", shown.texts[0])
        self.assertIn("Nothing takes over", self.app._groups[voice_hub.SPEECH_BACKUPS][0].note.text())
        shown.buttons[0].click()
        self.assertEqual((shown.texts, self.app._settings.get("speech_chain"), self.app._speech_chain_editor.chain), ([], [WHISPER], [WHISPER]))
        self.app._settings.set("speech_chain", [])
        self.app._fallback_switches[1].switch.click()  # off on purpose: no warning, and the other tab shows it too
        self.assertEqual((shown.texts, self.app._fallback_switches[0].switch.isChecked()), ([], False))

    def test_a_model_that_could_not_be_loaded_is_named_with_the_one_that_works_now(self) -> None:
        self.app._settings.set("speech_model", WHISPER)
        again = MagicMock()
        self.app._dictation = SimpleNamespace(model=WHISPER, recording=False, resting="No room.", load_again=again)
        self.app._paint_warnings()
        [text] = self.app._warnings.texts
        self.assertEqual(text, "Whisper large v3 turbo could not be loaded: No room. SenseVoice hears you for now.")
        self.app._warnings.buttons[0].click()
        again.assert_called_once()
        self.app._dictation.resting = ""
        self.app._paint_warnings()
        self.assertEqual(self.app._warnings.texts, [])

    def test_the_owner_can_speak_before_the_model_is_loaded(self) -> None:
        steps = []

        class Model:
            fallback, chain = True, []

            def __init__(self, *_args, load=True) -> None:
                steps.append(f"made, load={load}")

            def load_early(self) -> None:
                steps.append("loaded")
        with patch.object(voice_hub, "Transcriber", Model), patch.object(voice_hub, "Dictation", lambda *_a, **_k: steps.append("dictation")), \
                patch.object(self.app, "_post", lambda work: steps.append("shown")):
            self.app._load_model()
        self.assertEqual(steps, ["made, load=False", "dictation", "shown", "loaded"])

    def test_text_only_and_muted_are_not_the_same(self) -> None:
        self.app._settings.set("voice_muted", True)
        self.assertFalse(self.app._muted_note.isHidden())
        self.app._set_output(voice_hub.SILENT)  # no voice at all: nothing to unmute
        self.assertTrue(self.app._muted_note.isHidden())
        self.assertEqual(self.app._warnings.texts, [text for text in self.app._warnings.texts if "muted" not in text])

    def test_the_backup_line_shows_only_while_a_backup_works(self) -> None:
        self.assertTrue(self.app._in_use.isHidden())
        chosen, backup = self.app._settings.get("voice"), self.app._settings.get("voice_chain")[0]
        self.app._voice_asked = chosen
        self.app._services.set_in_use("voice", backup)
        self.app._paint_in_use()
        self.assertIn(backup, self.app._in_use.text())
        self.app._services.set_in_use("voice", chosen)
        self.app._paint_in_use()
        self.assertTrue(self.app._in_use.isHidden())

    def test_back_with_the_keyboard_returns_to_the_same_model(self) -> None:
        self.app._open_voice_settings("OmniVoice")
        back = self.app._voice_settings.back_button
        back.setProperty("keys", True)
        with patch.object(self.app._source_list.settings_buttons["OmniVoice"], "setFocus") as focus:
            back.click()
        focus.assert_called_once()
        self.assertEqual(self.app._voices_stack.currentIndex(), 0)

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

    def test_the_avatar_switch_is_the_character_setting_and_brings_the_same_one_back(self) -> None:
        names, get = {"a-robot": "A robot", "b-cat": "A cat"}, self.app._settings.get
        self.app._tray_menu = QMenu()
        self.app._add_tray_avatar(self.app._tray_menu)
        shown = lambda: (self.app._avatar_switch.isChecked(), self.app._tray_avatar.isChecked(), self.app._character_menu.isEnabled())
        with patch.object(voice_hub.characters, "names", side_effect=lambda *_: dict(names)):
            self.app._on_character("b-cat")
            self.app._tray_avatar.trigger()
            self.assertEqual((get("assistant_character"), shown()), ("none", (False, False, False)))
            self.assertEqual(self.app._character_menu.currentText(), "A cat")  # the one that comes back
            self.app._avatar_switch.click()
            self.assertEqual((get("assistant_character"), shown()), ("b-cat", (True, True, True)))
            self.app._set_avatar(False)  # the full view's switch
            self.app._set_avatar(False)
            self.assertEqual((get("assistant_character"), shown()), ("none", (False, False, False)))
            del names["b-cat"]  # its folder is gone: the first one there
            self.app._set_avatar(True)
            self.assertEqual((get("assistant_character"), shown()), ("", (True, True, True)))
            self.app._assistant.set_avatar.assert_called_with(True, True)
            names.clear()
            self.app._sync_avatar()
            self.assertFalse(self.app._avatar_switch.isEnabled())
            self.assertFalse(self.app._avatar_switch.isChecked())

    def test_a_character_that_loads_late_does_not_undo_the_switch(self) -> None:
        waiting = []
        with patch.object(voice_hub.App, "_load_character", LOAD_CHARACTER), \
                patch.object(voice_hub.threading, "Thread", side_effect=lambda target, **_: SimpleNamespace(start=lambda: waiting.append(target))), \
                patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), patch.object(voice_hub.characters, "load", return_value="robot"):
            self.app._load_character()
            self.app._set_avatar(False)
            waiting.pop()()
            self.app._assistant.set_character.assert_called_once_with(None)
            self.app._set_avatar(True)
            waiting.pop()()
            self.app._assistant.set_character.assert_called_with("robot")

    def test_every_setting_has_a_control_that_saves_it(self) -> None:
        saved: set[str] = set()
        real = Settings.set

        def keep(settings, key, value) -> None:
            saved.add(key)
            real(settings, key, value)
        with patch.object(Settings, "set", autospec=True, side_effect=keep), patch.object(voice_hub.App, "watch"):
            pages = self.app._pages
            self.app._open_model_settings(WHISPER)
            self.app._open_voice_settings("Kokoro")
            groq_card = self.app._speech_model_card("groq-whisper-large-v3")  # the setting both Groq models share
            [groq_switch] = groq_card.findChildren(Switch)
            groq_switch.click()
            for choice in self.app._output_choices:
                choice.button(2).click()
                choice.button(0).click()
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
                if button.text() in ("Save", "+  Add a backup") and "groq" not in button.objectName():
                    if button.text() == "Save" and button.parent().findChildren(voice_hub.QLineEdit)[0].echoMode() == voice_hub.QLineEdit.Password:
                        continue  # the Groq key goes to the Windows password store, never touched by a test
                    button.click()
            self.app._captured("dictate_button", {"mouse": 3})
            self.app._captured("request_button", {"mouse": 5})
            self.app._captured("talk_button", {"key": 0x59, "mods": ["Ctrl", "Alt"]})
            self.app._listening_card.coach.strictness.slider.setValue(9)
            self.app._talk_card.length.button(1).click()
            self.app._review_picker.buttons["list"].click()
            self.app._choose_microphone("")
            self.app._dictation = SimpleNamespace(model=SENSE, recording=False, resting="", use=lambda new: True, settings_refused=False, take=lambda *a: None,
                                                  set_groq=lambda *a: None, set_options=lambda *a: False)
            with patch.object(voice_hub, "Transcriber"), patch.object(voice_hub.threading, "Thread",
                                                                     side_effect=lambda target, daemon: SimpleNamespace(start=target)), \
                    patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), patch.object(voice_hub.App, "_refresh"):
                self.app._model_list.set_current(SENSE)
                self.app._model_list.rows[WHISPER][0].click()
        self.assertEqual(set(DEFAULTS) - saved, WITHOUT_A_CONTROL)


if __name__ == "__main__":
    unittest.main()
