"""The Voice on/off button of the reply box and the chat's Text only switch, inside the app."""
import unittest
from types import SimpleNamespace

from app import App, SILENT
from settings import DEFAULTS


class Shown:
    def __init__(self):
        self.voice = None
        self.quiet = None

    def set_voice(self, on):
        self.voice = on

    def set_quiet(self, on):
        self.quiet = on


def make_app(**settings):
    app = App.__new__(App)
    values = dict(DEFAULTS, **settings)
    app._settings = SimpleNamespace(get=values.get, set=values.__setitem__, values=values)
    app._speaker = SimpleNamespace(output={"Speak out loud": "speak", SILENT: "show", "Speak and show": "both"}[values["voice_output"]],
                                   muted=values["voice_muted"], busy=False, stop=lambda: None)
    app._caption = Shown()
    app._chat = Shown()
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
        self.assertEqual((app._caption.voice, app._chat.quiet), (False, True))

    def test_voice_on_unmutes_at_the_chosen_loudness(self):
        app, values, _ = make_app(voice_output="Speak and show", voice_muted=True)
        app._set_voice(True)
        self.assertFalse(app._speaker.muted)
        self.assertFalse(values["voice_muted"])
        self.assertEqual(values["voice_loudness"], DEFAULTS["voice_loudness"])
        self.assertEqual((app._caption.voice, app._chat.quiet), (True, False))

    def test_voice_on_from_text_only_speaks_and_still_shows(self):
        app, values, _ = make_app(voice_output=SILENT)
        app._set_voice(True)
        self.assertEqual(values["voice_output"], "Speak and show")
        self.assertEqual(app._speaker.output, "both")
        self.assertEqual((app._caption.voice, app._chat.quiet), (True, False))

    def test_text_only_in_the_chat_and_the_tray_show_as_voice_off_on_the_reply_box(self):
        app, values, _ = make_app(voice_output="Speak and show")
        app._on_chat_quiet(True)
        self.assertEqual(values["voice_output"], SILENT)
        self.assertEqual((app._caption.voice, app._chat.quiet), (False, True))
        app._on_chat_quiet(False)
        self.assertNotEqual(values["voice_output"], SILENT)
        self.assertFalse(app._speaker.muted)
        self.assertEqual((app._caption.voice, app._chat.quiet), (True, False))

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


if __name__ == "__main__":
    unittest.main()
