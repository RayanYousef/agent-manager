"""The assistant window's Voice button and its Text only switch, inside the app."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from app import App, SILENT  # noqa: E402
from settings import DEFAULTS, Settings  # noqa: E402

qt = QApplication.instance() or QApplication([])
SPEAK, BOTH = "Speak out loud", "Speak and show"


class Shown:
    voice = text_only = None

    def set_voice(self, on, text_only=False):
        self.voice, self.text_only = on, text_only

    def set_talking(self, talking, about=None):
        self.talking = talking


def make_app(**settings):
    app = App.__new__(App)
    values = dict(DEFAULTS, **settings)
    app._settings = SimpleNamespace(get=values.get, set=values.__setitem__, values=values)
    app._speaker = SimpleNamespace(output={"Speak out loud": "speak", SILENT: "show", "Speak and show": "both"}[values["voice_output"]],
                                   muted=values["voice_muted"], heard=not values["voice_muted"], busy=False, stop=lambda: None, hush=lambda: None)
    app._assistant = Shown()
    app._waiting = SimpleNamespace(reader=SimpleNamespace(pause=lambda: None))  # a document that is read aloud
    ducked = []
    app._duck = SimpleNamespace(begin=lambda level: ducked.append("down"), end=lambda: ducked.append("up"))
    app._duck_timer = SimpleNamespace(stop=lambda: None, start=lambda ms: None)
    return app, values, ducked


class VoiceToggleTest(unittest.TestCase):
    def test_voice_off_mutes_playback_and_keeps_the_way_replies_are_given(self):
        app, values, _ = make_app(voice_output="Speak and show")
        app._set_voice(False)
        self.assertTrue(app._speaker.muted)
        self.assertTrue(values["voice_muted"])  # remembered after a restart
        self.assertEqual(values["voice_output"], "Speak and show")
        self.assertEqual(app._assistant.voice, False)

    def test_voice_on_unmutes_at_the_chosen_loudness(self):
        app, values, _ = make_app(voice_output="Speak and show", voice_muted=True)
        app._set_voice(True)
        self.assertFalse(app._speaker.muted)
        self.assertFalse(values["voice_muted"])
        self.assertEqual(values["voice_loudness"], DEFAULTS["voice_loudness"])
        self.assertEqual(app._assistant.voice, True)

    def test_voice_on_from_text_only_speaks_and_still_shows(self):
        app, values, _ = make_app(voice_output=SILENT)
        app._set_voice(True)
        self.assertEqual(values["voice_output"], "Speak and show")
        self.assertEqual(app._speaker.output, "both")
        self.assertEqual(app._assistant.voice, True)

    def test_muted_and_text_only_are_told_apart(self):
        app, _, _ = make_app(voice_output="Speak and show")
        app._set_voice(False)
        self.assertEqual((app._assistant.voice, app._assistant.text_only), (False, False))
        app._on_chat_quiet(True)
        self.assertEqual((app._assistant.voice, app._assistant.text_only), (False, True))

    def test_text_only_shows_as_voice_off(self):
        app, values, _ = make_app(voice_output="Speak and show")
        app._on_chat_quiet(True)
        self.assertEqual(values["voice_output"], SILENT)
        self.assertEqual(app._assistant.voice, False)
        app._on_chat_quiet(False)
        self.assertNotEqual(values["voice_output"], SILENT)
        self.assertFalse(app._speaker.muted)
        self.assertEqual(app._assistant.voice, True)

    def test_unticking_text_only_also_turns_a_muted_voice_back_on(self):
        app, values, _ = make_app(voice_output="Speak and show", voice_muted=True)
        app._on_chat_quiet(False)
        self.assertFalse(app._speaker.muted)
        self.assertEqual(values["voice_output"], "Speak and show")

    def test_a_muted_voice_does_not_turn_other_programs_down(self):
        app, _, ducked = make_app(voice_output="Speak and show", voice_muted=True)
        app._on_talking(True)
        self.assertEqual(ducked, [])
        app._speaker.busy = True
        app._set_voice(True)  # on again while it talks: now the others go down
        self.assertEqual(ducked, ["down"])
        app._set_voice(False)
        self.assertEqual(ducked, ["down", "up"])


class LeavingSilentTest(unittest.TestCase):
    """Out of silent, replies are given the way they were before it, whichever control is used."""

    WAYS = {  # how each control goes silent and comes back
        "tray": (lambda app: app._tray_silent.setChecked(True), lambda app: app._tray_silent.setChecked(False)),
        "full view": (lambda app: app._on_chat_quiet(True), lambda app: app._on_chat_quiet(False)),
        "Voice button": (lambda app: app._set_output(SILENT), lambda app: app._set_voice(True)),
    }

    def make(self, **settings):
        """The app with its real tray item."""
        app, values, _ = make_app(**settings)
        self.menu = QMenu()
        app._add_tray_silent(self.menu)
        return app, values

    def check(self, way, before):
        app, values = self.make(voice_output=before)
        silent_on, silent_off = self.WAYS[way]
        silent_on(app)
        self.assertEqual((values["voice_output"], app._speaker.output), (SILENT, "show"))
        self.assertTrue(app._tray_silent.isChecked())
        silent_off(app)
        self.assertEqual((values["voice_output"], app._speaker.output), (before, "both" if before == BOTH else "speak"))
        self.assertFalse(app._tray_silent.isChecked())

    def test_tray_speak_and_show_comes_back(self):
        self.check("tray", BOTH)

    def test_tray_speak_out_loud_comes_back(self):
        self.check("tray", SPEAK)

    def test_full_view_speak_and_show_comes_back(self):
        self.check("full view", BOTH)

    def test_full_view_speak_out_loud_comes_back(self):
        self.check("full view", SPEAK)

    def test_voice_button_speak_and_show_comes_back(self):
        self.check("Voice button", BOTH)

    def test_voice_button_speak_out_loud_comes_back(self):
        self.check("Voice button", SPEAK)

    def test_it_is_remembered_after_a_restart_while_silent(self):
        for way, (silent_on, silent_off) in self.WAYS.items():
            for before in (BOTH, SPEAK):
                with self.subTest(way=way, before=before), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "settings.json"
                    for step in (silent_on, silent_off):  # each on a freshly started app
                        saved = Settings(path)
                        if step is silent_on:
                            saved.set("voice_output", before)
                        app, _, _ = make_app(voice_output=saved.get("voice_output"))
                        app._settings = saved
                        menu = QMenu()
                        app._add_tray_silent(menu)
                        step(app)
                    self.assertEqual(Settings(path).get("voice_output"), before)

    def test_with_nothing_remembered_it_speaks_and_shows(self):
        for way, (_, silent_off) in self.WAYS.items():
            with self.subTest(way=way):
                app, values = self.make(voice_output=SILENT)
                silent_off(app)
                self.assertEqual(values["voice_output"], BOTH)

    def test_a_choice_on_the_voice_page_counts_as_made(self):
        app, values = self.make(voice_output=BOTH)
        app._set_output(SILENT)
        app._set_output(SPEAK)  # chosen in the list while silent: not what it was before
        self.assertEqual(values["voice_output"], SPEAK)
        self.assertFalse(app._tray_silent.isChecked())
        app._tray_silent.setChecked(True)
        app._tray_silent.setChecked(False)
        self.assertEqual(values["voice_output"], SPEAK)  # the newer choice is the one remembered


if __name__ == "__main__":
    unittest.main()
