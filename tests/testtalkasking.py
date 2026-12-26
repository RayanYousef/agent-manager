"""Asking for the last moments of talk: when it is sent, to whom, and what everybody sees meanwhile."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import testwindow
from testwindow import WindowTest, voice_hub

import session_watch
import talk_asking
import talk_memory
from settings import DEFAULTS
from sound_memory import RATE
from talk_asking import PROBLEM, SENT, WRITING, TalkAsking
from talk_memory import KEEPING, ME, OFF, OTHERS, PAUSED, Cancelled, Snapshot
from listening_sign import ListeningSign, listening_part, talk_part


def snapshot(seconds=30):
    return Snapshot({who: np.ones(int(seconds * RATE), dtype=np.float32) for who in (ME, OTHERS)}, seconds)


def at_once(target, args=(), **_):
    return SimpleNamespace(start=lambda: target(*args))


class AskingTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(talk_asking.threading, "Thread", side_effect=at_once))
        self.memory = MagicMock(state=KEEPING, writing=False)
        self.memory.snapshot.side_effect = lambda *_a, **_k: snapshot()
        self.steps, self.sent, self.text = [], [], "[0:01] Others: Thursday"
        self.asking = TalkAsking(self.memory, self.write, lambda: True, lambda event, **fields: self.sent.append((event, fields)),
                                 lambda step, words: self.steps.append(step))

    def write(self, taken):
        self.written = taken
        if isinstance(self.text, Exception):
            raise self.text
        return self.text

    def request(self, text, typed=False):
        self.asking.request_begins()
        self.begun = self.asking._begun
        asked = self.asking.in_request(text, typed)
        if asked is not None:
            self.asking.send(asked)
        return asked

    def test_a_request_that_asks_gets_the_talk_from_before_it_began(self):
        asked = self.request("Check the last thirty seconds")
        [(event, fields)] = self.sent
        self.assertEqual((event, fields["id"], fields["asked"], fields["text"], fields["seconds"], fields["wanted"], fields["problem"]),
                         ("talk.recent", asked.id, "voice", self.text, 30, 30, ""))
        self.assertIs(self.written, self.begun)
        self.assertEqual(self.steps, [WRITING, SENT])

    def test_any_other_request_sends_nothing_and_the_copy_is_gone(self):
        self.assertIsNone(self.request("Open the last session"))
        self.assertEqual((self.sent, self.steps), ([], []))
        self.assertTrue(self.begun.dropped.is_set())
        self.assertEqual(self.begun.tracks[ME].max(), 0)

    def test_a_cancelled_request_leaves_no_copy(self):
        self.asking.request_begins()
        begun = self.asking._begun
        self.asking.request_dropped()
        self.assertEqual((begun.tracks[ME].max(), self.asking._begun), (0, None))

    def test_only_what_was_asked_for_goes_out_and_less_is_said(self):
        self.request("Check the last twenty seconds")
        self.assertEqual((self.sent[0][1]["seconds"], len(self.written.tracks[ME])), (20, 20 * RATE))
        self.request("Check the last two minutes")
        self.assertEqual((self.sent[1][1]["seconds"], self.sent[1][1]["wanted"]), (30, 120))

    def test_a_typed_request_takes_what_is_there_now(self):
        self.request("check the last 30 seconds", typed=True)
        self.assertIsNot(self.written, self.begun)

    def test_by_key(self):
        self.asking.by_key()
        self.assertEqual((self.sent[0][1]["asked"], self.sent[0][1]["wanted"]), ("key", 0))
        self.memory.writing = True
        self.asking.by_key()
        self.assertEqual(len(self.sent), 1)

    def test_the_program_hears_why_there_is_no_text_when_it_was_asked_by_voice(self):
        for state, problem in ((OFF, "off"), (PAUSED, "paused"), (talk_memory.HELD, "paused")):
            self.memory.state, self.memory.snapshot.side_effect = state, lambda *_a, **_k: None
            self.asking.send(self.asking.in_request("Check the last thirty seconds"))
            self.assertEqual((self.sent[-1][1]["problem"], self.sent[-1][1]["text"]), (problem, ""))
        self.memory.state, self.memory.snapshot.side_effect = KEEPING, lambda *_a, **_k: snapshot(0.3)
        self.request("Check the last thirty seconds")
        self.assertEqual(self.sent[-1][1]["problem"], "empty")
        self.memory.snapshot.side_effect = lambda *_a, **_k: snapshot()
        for text, problem in (("", "silence"), (Cancelled(), "cancelled"), (OSError("secret"), "failed")):
            self.text = text
            self.request("Check the last thirty seconds")
            self.assertEqual((self.sent[-1][1]["problem"], self.sent[-1][1]["text"]), (problem, ""))

    def test_by_key_a_problem_is_only_shown(self):
        self.text = ""
        self.asking.by_key()
        self.assertEqual((self.sent, self.steps), ([], [WRITING, PROBLEM]))

    def test_without_cohere_large_nothing_else_reads_it(self):
        self.asking._can_write = lambda: False
        self.request("Check the last thirty seconds")
        self.assertEqual((self.sent[0][1]["problem"], hasattr(self, "written")), ("no model", False))

    def test_an_error_never_says_what_was_heard(self):
        self.text = ValueError("a secret plan")
        with self.assertLogs("talk-memory") as said:
            self.asking.by_key()
        self.assertNotIn("secret", "".join(said.output))


class TalkWindowTest(unittest.TestCase):
    setUp = WindowTest.setUp

    def keep(self):
        """The real memory with a made-up microphone and PC."""
        from testtalkmemory import Finder, Microphone, Pc
        app = self.app
        self.pc = Pc()
        app._talk = talk_memory.TalkMemory(Microphone(), self.pc, None, lambda sound: "hello")
        app._talk._finders = {ME: Finder(), OTHERS: Finder()}
        app._listening_sign = MagicMock()
        app._asking = MagicMock()
        return app._talk

    def sign(self):
        return [part.words for part in self.app._listening_sign.show_parts.call_args.args[0]]

    def test_it_is_off_at_first(self):
        self.assertEqual((DEFAULTS["talk_memory"], DEFAULTS["talk_seconds"]), (False, 30))
        talk = self.keep()
        self.app._apply_talk()
        self.assertEqual((talk.state, self.sign()), (OFF, []))
        self.assertTrue(self.app._talk_card._line.isHidden())

    def test_without_the_steady_sign_the_card_and_the_tray_say_it_and_pause_it(self):
        talk = self.keep()
        menu = voice_hub.QMenu()
        self.app._add_tray_talk(menu)
        tray, pause = self.app._tray_talk, self.app._tray_talk_pause
        self.assertFalse(pause.isVisible())
        self.app._settings.set("talk_memory", True)
        self.assertEqual((tray.text(), pause.text(), pause.isVisible(), self.sign()), ("Talk memory: keeping 30 s", "Pause talk memory", True, []))
        pause.trigger()
        self.assertEqual((talk.state, tray.text(), pause.text(), self.sign()), (PAUSED, "Talk memory: paused", "Go on with talk memory", []))
        self.assertEqual((self.app._talk_card.pause.text(), self.app._quick.talk_state.text()), ("Go on", "Paused"))
        pause.trigger()
        self.assertEqual((talk.state, self.app._talk_card.pause.text()), (KEEPING, "Pause"))
        self.app._settings.set("talk_memory", False)
        self.assertEqual((tray.text(), pause.isVisible()), ("Talk memory", False))

    def test_a_problem_is_a_short_message(self):
        self.keep()
        waiting = []
        self.pc.problem = "there is no speaker or headphone"
        with patch.object(voice_hub.QTimer, "singleShot", side_effect=lambda _ms, _where, work: waiting.append(work)):
            self.app._settings.set("talk_memory", True)
            self.assertEqual(self.sign(), [])
            waiting.pop()()
            self.assertEqual(self.sign(), ["The PC's sound is not kept"])
            self.app._talk_sign_clicked()
            self.assertEqual(self.app._talk.state, KEEPING)
            waiting.pop()()
            self.assertEqual(self.sign(), [])
            self.app._settings.set("talk_paused", True)
            self.app._settings.set("talk_paused", False)
            self.assertEqual(waiting, [])  # said already

    def test_all_switches_are_the_same_one_and_the_sign_says_so(self):
        talk = self.keep()
        self.app._settings.set("steady_signs", True)
        menu = voice_hub.QMenu()
        self.app._add_tray_talk(menu)
        home, card, tray = self.app._quick.talk, self.app._talk_card.switch.switch, self.app._tray_talk
        home.click()
        self.assertEqual((card.isChecked(), tray.isChecked(), talk.state, self.sign()), (True, True, KEEPING, ["Keeping 30 s"]))
        self.app._talk_card.length.button(2).click()
        self.assertEqual((talk.seconds, self.sign()), (120, ["Keeping 2 min"]))
        self.app._talk_card.pause.click()
        self.assertEqual((talk.state, self.sign(), self.app._settings.get("talk_paused")), (PAUSED, ["Talk memory paused"], True))
        self.assertEqual(self.app._quick.talk_state.text(), "Paused")
        self.app._talk_sign_clicked()
        self.assertEqual(talk.state, KEEPING)
        tray.trigger()
        self.assertEqual((home.isChecked(), card.isChecked(), talk.state, self.pc.on), (False, False, OFF, False))

    def test_after_a_restart_it_is_as_it_was(self):
        self.app._settings.set("talk_memory", True)
        self.app._settings.set("talk_paused", True)
        talk = self.keep()
        menu = voice_hub.QMenu()
        self.app._add_tray_talk(menu)
        self.app._apply_talk()
        self.assertEqual((talk.state, self.app._settings.get("talk_paused")), (PAUSED, True))

    def test_the_sign_says_what_comes_of_it(self):
        self.keep()
        self.app._settings.set("talk_memory", True)
        for step, words, shown in ((WRITING, "Writing it down...", "Writing it down..."), (SENT, "", "Sent to Phantom"), (PROBLEM, "Nobody was heard", "Nobody was heard")):
            self.app._show_talk_step(step, words)
            self.assertEqual(self.sign(), [shown])
        self.app._talk_sign_clicked()  # a click on a message pauses nothing
        self.assertEqual(self.app._talk.state, KEEPING)
        self.app._forget_talk_step(self.app._talk_step)
        self.assertEqual(self.sign(), [])
        self.app._settings.set("steady_signs", True)
        self.assertEqual(self.sign(), ["Keeping 30 s"])
        self.app._processing = True
        self.app._paint_small_sign()
        self.assertEqual(self.sign(), [])  # the big sign has its place

    def test_the_key_works_only_while_it_is_on_and_somebody_listens(self):
        self.keep()
        self.app._hub.listeners = 1
        self.app._send_talk()
        self.app._asking.by_key.assert_not_called()
        self.app._settings.set("talk_memory", True)
        self.app._send_talk()
        self.app._asking.by_key.assert_called_once()
        self.app._hub.listeners = 0
        self.app._send_talk()
        self.app._asking.by_key.assert_called_once()
        self.assertIn("No assistant", self.sign()[0])

    def press(self, vk, down=True):
        data = SimpleNamespace(vkCode=vk, flags=0)
        self.app._keys = MagicMock()
        self.app._keys.suppress_event.side_effect = StopIteration
        with patch.object(voice_hub.App, "_post", side_effect=lambda work: work()), patch.object(voice_hub.shortcuts, "tap_mask_key"), \
                patch.object(voice_hub.shortcuts, "held_modifiers", return_value=["Ctrl", "Alt"]):
            try:
                self.app._on_key_message(voice_hub.WM_KEYDOWN if down else 0x101, data)
            except StopIteration:
                return True  # other programs do not see it
        return False

    def test_other_programs_keep_the_key_while_it_is_off(self):
        self.keep()
        self.app._swallow_keys, self.app._escape_held, self.app._reply_open = set(), False, False
        self.app._hub.listeners = 1
        self.assertFalse(self.press(0x54))
        self.app._settings.set("talk_memory", True)
        self.assertTrue(self.press(0x54))
        self.app._asking.by_key.assert_called_once()

    def test_escape_stops_the_text_and_is_taken_only_then(self):
        self.keep()
        self.app._swallow_keys, self.app._escape_held, self.app._reply_open = set(), False, False
        self.assertFalse(self.press(voice_hub.VK_ESCAPE))
        self.app._talk.writing, self.app._talk._now = True, threading.Event()
        self.assertTrue(self.press(voice_hub.VK_ESCAPE))
        self.assertTrue(self.app._talk._now.is_set())

    def test_the_request_goes_out_first_and_says_that_the_talk_follows(self):
        self.keep()
        order = []
        self.app._hub.listeners = 1
        self.app._hub.publish.side_effect = lambda event, **fields: order.append((event, fields.get("talk"))) or {}
        self.app._asking.in_request.return_value = SimpleNamespace(id="abc")
        self.app._asking.send.side_effect = lambda asked: order.append(("sent", asked.id))
        self.app._on_finished("Check the last minute", False)
        self.assertEqual(order, [("speech.finished", "abc"), ("sent", "abc")])
        self.app._asking.in_request.return_value = None
        self.app._on_finished("Hello", False)
        self.assertEqual(order[-1], ("speech.finished", None))
        self.app._asking.in_request.reset_mock()
        self.app._on_finished("Check the last minute", True)  # a dictation is typed, never a request
        self.app._asking.in_request.assert_not_called()

    def test_the_talk_is_not_kept_with_the_messages_and_not_posted(self):
        self.keep()
        self.app._hub.listeners = 1
        self.app._hub.publish.side_effect = lambda event, **fields: {"event": event, **fields}
        self.app._settings.set("send_to", "http://127.0.0.1:1/x")
        self.app._asking.in_request.return_value = SimpleNamespace(id="abc")
        with patch.object(voice_hub, "post") as post:
            self.app._on_finished("Check the last minute", False)
        self.assertEqual({key for key in post.call_args.args[1]}, {"event", "shortcut", "text", "input", "talk"})
        self.assertEqual([message["text"] for message in self.app._store.board["messages"]], ["Check the last minute"])

    def test_two_shortcuts_are_never_the_same(self):
        self.app._captured("talk_button", dict(self.app._settings.get("request_button")))
        self.assertEqual(self.app._settings.get("talk_button"), DEFAULTS["talk_button"])
        self.assertIn("already", self.app._shortcut_notes["talk_button"].text())

    def test_both_parts_of_the_sign_are_drawn_and_have_their_own_click(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        sign, beside, clicks = ListeningSign(), voice_hub.Overlay(), []
        sign.clicked.connect(lambda: clicks.append("word"))
        sign.talk_clicked.connect(lambda: clicks.append("talk"))
        for state in (KEEPING, PAUSED, talk_memory.HELD):
            sign.show_parts([listening_part("listening", "Phantom"), talk_part(state, 30)], beside)
            self.assertFalse(sign.grab().isNull())
        QTest.mouseClick(sign, Qt.LeftButton, pos=QPoint(20, 12))
        QTest.mouseClick(sign, Qt.LeftButton, pos=QPoint(sign.width() - 10, 12))
        self.assertEqual(clicks, ["word", "talk"])
        sign.show_parts([], beside)
        self.assertTrue(sign.isHidden())


class SessionTest(unittest.TestCase):
    def test_what_windows_says_about_lock_and_sleep(self):
        came = []
        watch = session_watch.SessionWatch(lambda *change: came.append(change))
        self.addCleanup(watch.stop)
        import ctypes
        for message, what in ((0x02B1, 7), (0x02B1, 8), (0x0218, 4), (0x0218, 18), (0x0218, 10)):
            about = ctypes.wintypes.MSG(message=message, wParam=what)
            watch.nativeEvent(b"windows_generic_MSG", ctypes.addressof(about))
        self.assertEqual(came, [("locked", True), ("locked", False), ("asleep", True), ("asleep", False)])

    def test_a_jump_of_the_clock_is_a_sleep(self):
        came = []
        watch = session_watch.SessionWatch(lambda *change: came.append(change))
        self.addCleanup(watch.stop)
        watch._look()
        self.assertEqual(came, [])
        watch._last -= 1000
        watch._look()
        self.assertEqual(came, [("asleep", True), ("asleep", False)])


if __name__ == "__main__":
    unittest.main()
