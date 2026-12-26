"""Always listening in the window: off at first, the same switch everywhere, the word, and what is sent."""
import json
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import testwindow
from testwindow import WindowTest, voice_hub

import always_listening
from calling import Call
from listening_page import try_word, verdict
from listening_sign import listening_part
from settings import DEFAULTS
from teaching import View


class ListeningWindowTest(unittest.TestCase):
    setUp = WindowTest.setUp

    def listen(self, state=always_listening.LISTENING):
        made = MagicMock(on=False, state=state, why="", call=Call("Phantom"), wanted=True, sense="normal")
        made.name = None
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "my-voice"
        self.app._teaching = MagicMock(folder=folder, busy=False, has_takes=False)
        made.start.side_effect = lambda: setattr(made, "on", True)
        made.stop.side_effect = lambda: setattr(made, "on", False)
        self.app._listening, self.app._listening_sign, self.app._bridge, self.app._ear = made, MagicMock(), MagicMock(), MagicMock()
        return made

    def test_it_is_off_until_the_owner_switches_it_on(self):
        self.assertFalse(DEFAULTS["always_listening"])
        listening = self.listen()
        self.app._apply_listening()
        listening.start.assert_not_called()
        self.assertEqual(self.app._listening_sign.show_parts.call_args.args[0], [])

    def signs(self):
        return [part.words for part in self.app._listening_sign.show_parts.call_args.args[0]]

    def test_nothing_stands_on_the_screen_unless_the_owner_wants_it(self):
        self.assertFalse(DEFAULTS["steady_signs"])
        listening = self.listen()
        self.app._settings.set("always_listening", True)
        for state, why in ((always_listening.LISTENING, ""), (always_listening.LOADING, ""), (always_listening.PAUSED, "Zoom uses the microphone")):
            listening.state, listening.why = state, why
            self.app._paint_listening()
            self.assertEqual((self.signs(), self.app._problems_told), ([], {}))
        self.app._settings.set("steady_signs", True)
        self.assertEqual(self.signs(), ["Not listening now"])
        self.app._settings.set("steady_signs", False)
        self.assertEqual(self.signs(), [])

    def test_a_problem_that_lasts_is_said_once_and_goes_away(self):
        listening, waiting = self.listen(always_listening.LOADING), []
        with patch.object(voice_hub.QTimer, "singleShot", side_effect=lambda _ms, _where, work: waiting.append(work)):
            self.app._settings.set("always_listening", True)

            def now(state, why=""):
                listening.state, listening.why = state, why
                self.app._paint_listening()
            now(always_listening.PAUSED, always_listening.NO_SOUND)
            now(always_listening.LISTENING)
            waiting.pop()()
            self.assertEqual(self.signs(), [])  # it was over at once, such as after plugging a headset in
            now(always_listening.PROBLEM, "the model is missing")
            self.assertEqual(self.signs(), [])
            waiting.pop()()
            self.assertEqual(self.signs(), ["Cannot listen for “Phantom”"])
            self.app._word_sign_clicked()
            self.assertTrue(self.app._settings.get("always_listening"))  # a click on a message changes nothing
            waiting.pop()()
            self.assertEqual(self.signs(), [])
            now(always_listening.LOADING)  # it tries again every 30 seconds
            now(always_listening.PROBLEM, "the model is missing")
            self.assertEqual((waiting, self.signs()), ([], []))
            now(always_listening.LISTENING)
            now(always_listening.PROBLEM, "the model is missing")
            self.assertEqual(len(waiting), 1)

    def test_the_sign_of_a_recording_is_there_at_once_after_the_word(self):
        listening = self.listen()
        overlay = self.app._overlay = voice_hub.Overlay()
        self.addCleanup(overlay.hide)
        recorder = self.app._dictation = self.recorder()
        self.app._settings.set("always_listening", True)
        waiting = []
        with patch.object(voice_hub.App, "_follow_devices"), \
                patch.object(voice_hub.QTimer, "singleShot", side_effect=lambda _ms, _where, work: waiting.append(work)):
            self.app._start_by_name()
            self.assertTrue(overlay.isVisible())  # before the microphone is opened
            recorder.toggle.side_effect = lambda typing: setattr(recorder, "recording", True)
            waiting.pop()()
        self.app._refresh()
        listening.state, listening.why = always_listening.REQUEST, always_listening.ONLY_NAME
        self.app._paint_listening()
        self.assertEqual((overlay.isVisible(), overlay._leaving, overlay._state), (True, False, "recording"))
        self.assertIn("I am listening", overlay._words)
        self.assertEqual(self.signs(), [])

    def called(self, sounding=True):
        """The word was said, with the real order of things. Returns the recorder, the cue and the sign."""
        self.listening = self.listen()
        overlay = self.app._overlay = voice_hub.Overlay()
        self.addCleanup(overlay.hide)
        recorder = self.app._dictation = self.recorder()
        recorder.toggle.side_effect = lambda typing: setattr(recorder, "recording", True)
        cue = self.app._cue = MagicMock(sounding=False, rest=1.0)
        cue.play.side_effect = lambda sound: setattr(cue, "sounding", sounding)
        self.enterContext(patch.object(voice_hub.App, "_follow_devices"))
        self.enterContext(patch.object(voice_hub.App, "_post", side_effect=lambda work: work()))
        self.later = []
        self.enterContext(patch.object(voice_hub.QTimer, "singleShot",
                                       side_effect=lambda ms, _where, work: work() if ms <= 20 else self.later.append((ms, work))))
        self.app._speaker.reset_mock()
        self.app._speaker.loudness = 1.0
        self.app._speaker.ready.own.return_value = None  # the tone
        self.app._word_was_said()
        return recorder, cue, overlay

    def test_the_cue_sounds_at_once_and_the_recording_begins_when_it_is_over(self):
        recorder, cue, overlay = self.called()
        self.app._speaker.stop.assert_called_once()
        cue.play.assert_called_once()
        self.assertEqual((overlay.isVisible(), overlay._title), (True, "Listening"))
        recorder.toggle.assert_not_called()  # it would mute the PC in the middle of the cue
        cue.sounding = False
        self.app._start_by_name()  # what `on_over` does
        recorder.toggle.assert_called_once_with(False)
        self.assertFalse(recorder.start_sound)  # one sign for the ear is enough
        self.app._start_by_name()
        recorder.toggle.assert_called_once()

    def test_the_sign_goes_away_when_listening_is_switched_off_in_the_middle_of_the_cue(self):
        recorder, cue, overlay = self.called()
        self.app._talk = MagicMock()
        self.app._refresh()  # something else changed: the sign stays
        self.assertFalse(overlay._leaving)
        self.app._paint_small_sign()
        self.assertEqual(self.signs(), [])
        self.listening.wanted = cue.sounding = False
        self.app._start_by_name()  # what `on_over` does
        recorder.toggle.assert_not_called()
        self.assertTrue(overlay._leaving)
        self.app._talk.leave_out.assert_called_once_with(False)

    def test_an_output_that_hangs_does_not_stop_the_recording(self):
        recorder, cue, _overlay = self.called()
        [(ms, work)] = self.later
        self.assertGreater(ms, 1000)
        cue.sounding = False
        work()
        recorder.toggle.assert_called_once_with(False)

    def test_silent_replies_leave_only_the_sign(self):
        for key, value in (("voice_output", voice_hub.SILENT), ("voice_muted", True), ("listen_cue", "off")):
            before = self.app._settings.get(key)
            self.app._settings.set(key, value)
            recorder, cue, overlay = self.called()
            cue.play.assert_not_called()
            cue.forget.assert_called_once()  # an earlier one is not looked for in this request
            self.assertEqual((overlay.isVisible(), overlay._title, recorder.recording, recorder.start_sound), (True, "Listening", True, False))
            self.app._settings.set(key, before)

    def test_the_sign_is_there_while_it_records_also_when_signs_are_switched_off(self):
        self.app._settings.set("show_indicator", False)
        recorder, _cue, overlay = self.called(sounding=False)
        self.app._refresh()
        self.assertEqual((overlay.isVisible(), overlay._leaving, overlay._title), (True, False, "Listening"))
        self.assertTrue(overlay.windowFlags() & voice_hub.Qt.WindowDoesNotAcceptFocus)
        recorder.recording = False
        self.app._processing = True
        self.app._refresh()
        self.assertTrue(overlay._leaving)
        overlay._faded()
        self.assertEqual((overlay.isVisible(), overlay._timer.isActive()), (False, False))  # nothing moves any more
        self.app._processing, self.app._by_name, recorder.recording = False, False, True  # the talk button: as the owner has set it
        self.app._refresh()
        self.assertFalse(overlay.isVisible())

    def test_nothing_is_said_when_nothing_can_be_recorded(self):
        self.app._no_microphone = True
        self.addCleanup(setattr, self.app, "_no_microphone", False)
        _recorder, cue, overlay = self.called()
        cue.play.assert_not_called()
        self.assertFalse(overlay.isVisible())

    def test_the_owner_chooses_the_cue_and_hears_it(self):
        self.assertEqual(DEFAULTS["listen_cue"], "yes")
        self.listen()
        cue = self.app._cue = MagicMock(sounding=False)
        self.app._speaker.loudness, self.app._speaker.ready.own.return_value = 1.0, None
        row = self.app._listening_card.cue
        self.assertEqual(row.menu.currentText(), "“Yes?”")
        row.picked.emit("Short tone")
        self.assertEqual(self.app._settings.get("listen_cue"), "tone")
        cue.play.assert_called_once()
        row.picked.emit("Only the sign")
        self.assertEqual(self.app._settings.get("listen_cue"), "off")
        cue.play.assert_called_once()

    def test_all_switches_are_the_same_one_and_the_sign_says_so(self):
        listening = self.listen()
        self.app._settings.set("steady_signs", True)
        menu = voice_hub.QMenu()
        self.app._add_tray_listening(menu)
        home, card, tray = self.app._quick.listening, self.app._listening_card.switch.switch, self.app._tray_listening
        home.click()
        self.assertEqual((card.isChecked(), tray.isChecked(), listening.on), (True, True, True))
        self.app._bridge.keep.assert_called_with("the word", always_listening.KEEP_SECONDS)
        self.assertEqual(tray.text(), "Always listening: say “Phantom”")
        [part] = self.app._listening_sign.show_parts.call_args.args[0]
        self.assertEqual((part.name, part.words), ("listen", "Say “Phantom”"))
        self.app._word_sign_clicked()
        self.assertFalse(tray.isChecked())
        tray.trigger()
        tray.trigger()
        self.assertEqual((home.isChecked(), card.isChecked(), listening.on), (False, False, False))
        self.app._bridge.keep.assert_called_with("the word", 0)
        self.assertEqual(tray.text(), "Always listening")
        self.assertEqual(self.app._listening_sign.show_parts.call_args.args[0], [])

    def test_a_pause_says_why(self):
        listening = self.listen(always_listening.PAUSED)
        listening.why = "Zoom uses the microphone"
        self.app._settings.set("always_listening", True)
        self.assertFalse(self.app._listening_card.state.isHidden())
        self.assertIn("Zoom", self.app._listening_card.state._text.text())

    def test_a_word_that_cannot_work_is_not_saved(self):
        self.listen()
        card = self.app._listening_card
        card.box.setText("ok")
        card.save.click()
        self.assertEqual(self.app._settings.get("listen_word"), "Phantom")
        self.assertIn("too short", card.result._text.text())

    def test_a_new_word_is_used_and_tried(self):
        listening = self.listen()
        self.app._speaker.voice = "Kokoro: Michael (American, male)"
        self.app._speaker.render.return_value = (always_listening.np.zeros(24000), 24000)
        self.app._ear.read.return_value = "Travis, open the last session."
        threads = lambda target, **_: SimpleNamespace(start=target)
        with patch.object(voice_hub.threading, "Thread", side_effect=threads), patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), \
                patch.object(voice_hub, "voice_names", return_value=[self.app._speaker.voice]):
            self.app._listening_card.box.setText("Jarvis")
            self.app._listening_card.save.click()
        self.assertEqual((self.app._settings.get("listen_word"), listening.call.word), ("Jarvis", "Jarvis"))
        self.assertIn("does not work", self.app._listening_card.result._text.text())
        self.assertIn("Travis", self.app._listening_card.result._text.text())
        self.app._ear.close.assert_called_once()  # it is off: the model does not stay in memory

    def test_a_word_in_arabic_letters_is_only_tried_with_a_voice_that_reads_them(self):
        self.listen()
        self.app._settings.set("arabic_voice", "Tiny-Voca (Egyptian): Voice 2 (male)")
        asked = []
        with patch.object(voice_hub.threading, "Thread", side_effect=lambda target, **_: SimpleNamespace(start=target)), \
                patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), \
                patch.object(voice_hub, "voice_names", return_value=[self.app._speaker.voice, "Tiny-Voca (Egyptian): Voice 2 (male)"]), \
                patch.object(voice_hub, "try_word", side_effect=lambda word, say, read, voices: asked.append(voices) or (0, 0, "")):
            self.app._save_word("فانتوم")
            self.app._save_word("Phantom")
        self.assertEqual([len(voices) for voices in asked], [1, 2])

    def teach(self, word):
        folder = self.app._teaching.folder
        folder.mkdir()
        (folder / "takes.json").write_text(json.dumps({"word": word, "takes": []}), encoding="utf-8")
        (folder / "learned.npz").write_bytes(b"x")
        self.app._teaching.has_takes = True

    def test_a_taught_word_is_recognised_by_its_sound_and_only_that_word(self):
        listening = self.listen()
        self.app._settings.set("always_listening", True)
        self.teach("Phantom")
        with patch.object(voice_hub.name_sound, "installed", return_value=True):
            self.app._teaching_over()
            self.assertIsInstance(listening.name, voice_hub.name_sound.NameEar)
            self.assertTrue(listening.on)  # it was started again with it
            coach = self.app._listening_card.coach
            self.assertIn("by its sound", coach.about.text())
            self.app._settings.set("listen_word", "Jarvis")
            self.assertIsNone(listening.name)
            self.assertIn("You taught it “Phantom”", coach.about.text())
            self.app._settings.set("listen_word", "Phantom")
            self.app._teaching.forget.side_effect = lambda: (self.app._teaching.folder / "learned.npz").unlink()
            coach.forget.click()
            self.assertIsNone(listening.name)

    def test_a_test_listens_also_when_it_is_off_and_starts_nothing_afterwards(self):
        listening = self.listen()
        coach = self.app._listening_card.coach
        coach.test.click()
        self.assertTrue(listening.on)
        self.app._teaching.test.assert_called_once_with(False)
        self.app._teaching_over()
        self.assertFalse(listening.on)

    @patch("name_sound.installed", return_value=True)  # it may not be downloaded here
    def test_the_buttons_of_the_teaching(self, _installed):
        self.listen()
        coach = self.app._listening_card.coach
        coach.teach.click()
        self.app._teaching.teach.assert_called_once_with("Phantom")
        coach.show_view(View("take", "Phantom", "quickly", "4 of 20", "Good.", "ok"))
        self.assertFalse(coach.teach.isEnabled())
        coach.again.click()
        coach.stop.click()
        self.app._teaching.again.assert_called_once()
        self.app._teaching.stop.assert_called_once()
        coach.show_view(View("done", note="5 of 10 heard.", tries=["1.  Heard"], repair="easily"))
        coach.repair.click()
        self.assertEqual(self.app._settings.get("listen_sense"), "easily")
        self.assertTrue(coach.panel.isHidden())

    def recorder(self):
        return MagicMock(recording=False, typing=False)

    def test_the_word_records_a_request_from_the_beginning_of_the_sentence(self):
        listening, recorder = self.listen(), self.recorder()
        self.app._dictation = recorder
        with patch.object(voice_hub.App, "_follow_devices"), patch.object(voice_hub.QTimer, "singleShot", side_effect=lambda _ms, _where, work: work()):
            self.app._start_by_name()
        recorder.toggle.assert_called_once_with(False)
        self.assertIs(recorder.earlier_sound, listening.said_so_far)
        self.assertEqual((recorder.stop_delay_ms, recorder.too_short_seconds), (0, 0))

    def test_the_talk_button_works_as_before(self):
        self.listen()
        recorder = self.app._dictation = self.recorder()
        with patch.object(voice_hub.App, "_follow_devices"):
            self.app._toggle(False)
        self.assertFalse(self.app._by_name)
        self.assertEqual((recorder.stop_delay_ms, recorder.too_short_seconds), (DEFAULTS["stop_delay_ms"], DEFAULTS["short_seconds"]))
        recorder.recording = True
        self.app._end_by_name(True)  # a silence never ends what the button began
        recorder.stop.assert_not_called()

    def test_the_request_goes_out_without_the_word(self):
        self.listen()
        self.app._hub.listeners = 1
        self.app._by_name = True
        self.app._on_finished("Phantom, stop talking.", False)
        self.assertEqual(self.app._hub.publish.call_args.kwargs["text"], "Stop talking.")
        self.app._by_name = False  # with the button nothing is taken off
        self.app._on_finished("Phantom, stop talking.", False)
        self.assertEqual(self.app._hub.publish.call_args.kwargs["text"], "Phantom, stop talking.")

    def test_stop_listening_switches_it_off_and_is_sent_to_nobody(self):
        listening = self.listen()
        self.app._settings.set("always_listening", True)
        self.app._by_name = True
        with patch.object(voice_hub.App, "_post", side_effect=lambda work: work()):
            self.app._on_finished("يا فانتوم، بطل تسمع.", False)
        self.assertEqual((self.app._settings.get("always_listening"), listening.on), (False, False))
        self.assertEqual(self.app._hub.publish.call_args.kwargs["text"], "")

    def test_the_sign_is_drawn_in_every_state(self):
        sign = voice_hub.ListeningSign()
        beside = voice_hub.Overlay()
        for corner in voice_hub.PLACES:
            beside.corner = corner
            for state in (always_listening.LISTENING, always_listening.LOADING, always_listening.PAUSED, always_listening.PROBLEM):
                sign.show_parts([listening_part(state, "Phantom")], beside)
                self.assertFalse(sign.grab().isNull())
        off = []
        sign.clicked.connect(lambda: off.append(True))
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        QTest.mouseClick(sign, Qt.LeftButton, pos=QPoint(20, 12))
        self.assertEqual(off, [True])
        sign.hide()


class TryWordTest(unittest.TestCase):
    def test_the_result_is_honest(self):
        heard = iter(("Hey Phantom, what time is it?", "Bantam, open the last session.", "يا فانتوم، شغل التايمر.", "فانتوم الساعة كام"))
        found = try_word("Phantom", lambda text, voice: text, lambda sound: next(heard), [("A", False), ("B", True)])
        self.assertEqual(found, (3, 4, "Bantam, open the last session."))
        self.assertEqual([verdict("X", *found)[1] for found in ((4, 4, ""), (3, 4, "no"), (0, 4, "no"), (0, 0, ""))], ["ok", "warning", "problem", "checking"])


del WindowTest  # only its preparation is used here

if __name__ == "__main__":
    unittest.main()
