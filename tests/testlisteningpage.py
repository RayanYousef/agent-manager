"""Always listening in the window: off at first, the same switch everywhere, the word, and what is sent."""
import json
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import testwindow
from testwindow import WindowTest, voice_hub

import always_listening
from calling import Call
from listening_page import try_word, verdict
from listening_sign import listening_part
from settings import DEFAULTS
from teaching import View
import strictness
import wake_log


class ListeningWindowTest(unittest.TestCase):
    setUp = WindowTest.setUp

    def listen(self, state=always_listening.LISTENING):
        made = MagicMock(on=False, state=state, why="", call=Call("Phantom"), wanted=True)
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
        coach.strictness.slider.setValue(5)
        before = self.app._settings.get("listen_level")
        coach.show_view(View("done", note="5 of 10 heard.", tries=["1.  Heard"], repair="easily"))
        coach.repair.click()
        self.assertEqual((before, self.app._settings.get("listen_level")), (5, 3))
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

    def by_word(self, sure, over=False):
        """A request began with the word. Returns its record in the owner's list."""
        self.listen().name = object()
        self.app._speaker.speaking = False
        self.app._dictation = self.recorder()
        self.app._dictation.model = voice_hub.COHERE_LARGE
        self.app._hub.listeners = self.app._hub.publish.reset_mock() or 1
        self.enterContext(patch.object(voice_hub.App, "_others_on_microphone", return_value=["Zoom"]))
        self.enterContext(patch.object(voice_hub, "_front_program", return_value="notes.exe"))
        self.enterContext(patch.object(voice_hub.App, "_post", side_effect=lambda work: work()))
        self.enterContext(patch.object(voice_hub.QTimer, "singleShot"))
        self.app._wakes._about_now = self.app._about_now
        self.app._note_word({"starts": True, "why": "", "sure": sure, "alike": 0.5, "over": over, "sound": np.zeros(8000, np.float32)})
        self.app._wakes.written()  # with the programs on the microphone: a call is open
        self.app._by_name, self.app._wake_ends = True, wake_log.CANCELLED
        self.addCleanup(self.app._wakes.written)
        return lambda: self.app._wakes.get(self.app._wake)

    def events(self):
        return [call.args[0] for call in self.app._hub.publish.call_args_list]

    TALK = "We put nineteen point two one, and then the lid goes on"

    def hold_back(self, **more):
        """Ordinary talk that was held back: the owner is asked."""
        record = self.by_word(1.9, **more)
        self.app._speaker.output, self.app._speaker.muted = "speak", False
        self.app._on_finished(self.TALK, False)
        return record, self.app._wake

    def test_ordinary_talk_is_not_sent_but_the_owner_is_asked_at_once(self):
        record, which = self.hold_back()
        self.assertEqual(self.events(), ["speech.cancelled"])
        self.assertEqual((record()["became"], record()["written"], "text" in record()), (wake_log.STOPPED, False, False))
        self.assertEqual(record()["around"], "We put nineteen point two one, and …")
        self.assertEqual(self.app._wakes.held(which), self.TALK)
        self.assertEqual(self.signs(), ["Not sent. Click to send it"])
        self.assertEqual(self.app._speaker.say.call_args.args, (voice_hub.NOT_SENT,))
        self.app._listening.wait_for_answer.assert_called_with(voice_hub.ANSWER_SECONDS)
        self.assertEqual(self.app._store.board["messages"], [])
        self.app._send_kept_back(which)
        self.assertEqual((self.events()[-1], self.app._hub.publish.call_args.kwargs["text"]), ("speech.finished", self.TALK))
        self.assertEqual((record()["became"], record()["mark"], self.app._wakes.held(which)), (wake_log.SENT, wake_log.RIGHT, ""))
        self.app._listening.wait_for_answer.assert_called_with(0)
        self.assertEqual(self.signs(), [])

    def test_a_muted_voice_asks_with_the_sign_alone(self):
        self.by_word(1.9)
        self.app._speaker.output, self.app._speaker.muted = "speak", True
        self.app._on_finished(self.TALK, False)
        self.app._speaker.say.assert_not_called()
        self.assertEqual(self.signs(), ["Not sent. Click to send it"])

    def test_the_answer_works_by_voice(self):
        for said, sent in (("Send it.", True), ("ابعتها", True), ("Phantom, send it", True), ("Send it to Sam tomorrow", False), ("No.", False)):
            record, _which = self.hold_back()
            self.app._dictation.read_with.return_value = said
            with patch.object(voice_hub.threading, "Thread", side_effect=lambda target, **_more: SimpleNamespace(start=target)):
                self.app._read_answer(np.zeros(16000, np.float32))
            self.assertEqual(record()["became"], wake_log.SENT if sent else wake_log.STOPPED, said)
        self.app._dictation.read_with.reset_mock()
        self.app._asked_at -= voice_hub.ANSWER_SECONDS  # too late: nothing is even read
        self.app._read_answer(np.zeros(16000, np.float32))
        self.app._dictation.read_with.assert_not_called()

    def test_the_answer_works_with_the_word_and_with_the_button(self):
        for by_name, said in ((True, "Phantom, send it."), (True, "فانتوم ابعتها"), (False, "Send it.")):
            _record, which = self.hold_back()
            self.app._wake = self.app._wakes.add(wake_log.WORD if by_name else wake_log.BUTTON, sure=5.0)
            self.app._by_name = by_name
            self.app._on_finished(said, False)
            self.assertEqual(self.events(), ["speech.cancelled", "speech.finished"])  # one request, not two
            self.assertEqual(self.app._hub.publish.call_args.kwargs["text"], self.TALK)
            self.assertEqual(self.app._wakes.get(which)["became"], wake_log.SENT)

    def test_after_another_request_send_it_is_a_request_again(self):
        _record, which = self.hold_back()
        self.app._on_finished("Phantom, what time is it?", False)
        self.app._on_finished("Phantom, send it.", False)
        self.assertEqual(self.app._hub.publish.call_args.kwargs["text"], "Send it.")
        self.assertEqual(self.app._wakes.held(which), self.TALK)  # still in the list

    def test_in_a_talk_with_the_assistant_nothing_is_held_back(self):
        for since, others, became in ((1, [], wake_log.SENT), (1, ["Zoom"], wake_log.STOPPED), (600, [], wake_log.STOPPED)):
            self.app._settings.set("listen_level", 12)
            self.by_word(4.6)
            self.app._wakes.set(self.app._wake, since=since)
            self.app._wakes.written()
            self.app._wakes.get(self.app._wake)["mic"] = others
            self.app._on_finished(self.TALK, False)
            self.assertEqual(self.app._wakes.get(self.app._wake)["became"], became, (since, others))

    def test_when_the_owner_last_talked_with_the_assistant(self):
        since = lambda: self.by_word(5)().get("since")
        self.app._speaker.speaking = False
        self.assertIsNone(since())
        self.app._duck_timer, self.app._talk = MagicMock(), None
        self.app._on_talking(True, {}, False)  # muted
        self.app._on_talking(False, {}, False)
        self.app._on_talking(True, {"voice_only": True}, True)  # "I didn't send that" is no talk
        self.app._on_talking(False, {"voice_only": True}, True)
        self.assertIsNone(since())
        self.app._on_talking(True, {}, True)
        self.assertEqual(since(), 0)
        self.app._talked_at -= 50
        self.assertEqual(since(), 50)
        self.app._on_finished("Phantom, what time is it?", False)
        self.assertEqual(since(), 0)
        self.app._talked_at -= 50
        self.assertEqual(since(), 50)
        with patch.object(voice_hub.App, "_sounds", return_value=True):
            self.assertEqual(since(), 0)

    def test_a_mark_that_it_was_talk_forgets_the_text(self):
        _record, which = self.hold_back()
        self.app._mark_wake(which, wake_log.WRONG)
        self.assertEqual((self.app._wakes.held(which), self.signs()), ("", []))

    def test_what_may_be_a_request_is_sent(self):
        for sure, over, model, text in ((3.4, False, None, "What time is it?"), (1.6, True, None, "What time is it?"), (1.6, False, None, "Phantom, what time is it?"),
                                        (1.6, False, "Parakeet (more accurate, English)", "What time is it?")):
            record = self.by_word(sure, over)
            self.app._dictation.model = model or self.app._dictation.model
            self.app._on_finished(text, False)
            self.assertEqual((self.events(), record()["became"], record()["text"]), (["speech.finished"], wake_log.SENT, "What time is it?"), (sure, over, model))
        for level, became in ((1, wake_log.SENT), (12, wake_log.STOPPED)):  # the slider moves this check too
            self.app._settings.set("listen_level", level)
            record = self.by_word(3.4 if level == 12 else 1.6)
            self.app._on_finished("What time is it?", False)
            self.assertEqual((record()["became"], record()["level"]), (became, level))

    def test_the_slider_counts_with_the_owners_own_cases_and_works_at_once(self):
        self.by_word(2.0)
        self.app._on_finished("Phantom, what time is it?", False)
        self.app._note_word({"starts": True, "why": "", "sure": 2.2, "alike": 0.3, "over": False, "sound": np.zeros(0, np.float32)})
        self.app._on_finished("Phantom is what I call it", False)
        row = self.app._listening_card.coach.strictness
        row.slider.setValue(4)
        row._count()
        self.assertEqual([each.text() for each in row.numbers], ["0 of 0", "0 of 2"])
        self.app._wakes.set(self.app._wake, mark=wake_log.WRONG)
        row._count()
        self.assertEqual([each.text() for each in row.numbers], ["0 of 1", "0 of 1"])
        with patch.object(voice_hub.App, "_use_learned"):
            row.slider.setValue(6)
        self.assertEqual([each.text() for each in row.numbers], ["1 of 1", "0 of 1"])
        self.assertEqual((self.app._settings.get("listen_level"), self.app._listening.strictness), (6, strictness.level(6)))
        self.assertIn("Only 2 cases", row.note.text())

    def test_what_became_of_the_others(self):
        record = self.by_word(5)
        self.app._cancelled(False)
        self.assertEqual(record()["became"], wake_log.CANCELLED)
        record = self.by_word(5)
        self.app._dictation.recording = True
        self.app._end_by_name(False)
        self.app._cancelled(False)
        self.assertEqual(record()["became"], wake_log.NOTHING)
        record = self.by_word(5)
        self.app._on_finished("Phantom.", False)
        self.assertEqual(record()["became"], wake_log.EMPTY)
        self.app._wakes.written()
        self.assertEqual((record()["mic"], record()["front"]), (["Zoom"], "notes.exe"))
        self.app._note_word({"starts": False, "why": "voice", "sure": 2.0, "alike": 0.1, "over": False, "sound": np.zeros(0, np.float32)})
        self.assertEqual([each["became"] for each in self.app._wakes.day()][0], wake_log.IGNORED)
        self.assertEqual(record()["became"], wake_log.EMPTY)  # the one that runs is still the one before

    def test_a_request_with_the_button_is_in_the_list_and_a_dictation_is_not(self):
        self.listen()
        self.app._dictation = self.recorder()
        with patch.object(voice_hub.App, "_follow_devices"):
            self.app._toggle(True)
            self.assertEqual(self.app._wakes.day(), [])
            self.app._toggle(False)
        self.app._on_finished("What time is it?", False)
        record, = self.app._wakes.day()
        self.assertEqual((record["how"], record["became"], record["text"]), (wake_log.BUTTON, wake_log.SENT, "What time is it?"))
        self.app._wakes.written()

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
