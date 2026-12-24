"""The assistant window: what comes by itself, what stays, what a button does, and which mood is shown."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent, QGuiApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from assistant_board import AssistantStore, now_ms  # noqa: E402
from assistant_window import DROPPED, EDGE, FULL_LEAST, GLOW, Assistant, reading_seconds  # noqa: E402

app = QApplication.instance() or QApplication([])

SHORT, LONG = "Done, the sidebar is fixed.", "word " * 220
YES_NO = [{"id": "yes", "label": "Yes", "style": "primary"}, {"id": "no", "label": "No", "style": "plain"}]


def question(name: str = "q1", **more) -> dict:
    return {"id": name, "kind": "question", "title": "Browser windows", "text": f"Apply both fixes? ({name})", "choices": YES_NO, "at": 1, **more}


def task(name: str, state: str, **more) -> dict:
    return {"id": name, "name": name.title(), "state": state, "additions": [], "changedAt": now_ms(), **more}


def board(**more) -> dict:
    return {"version": 1, "name": "Voice manager", "mood": "calm", "tasks": [], "questions": [], "messages": [], **more}


def texts(widget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel) if not label.isHidden()]


class AssistantTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json"
        self.start()

    def start(self) -> None:
        self.store = AssistantStore(self.path)
        self.window = Assistant(self.store, lambda: 0.5, lambda: 0.25)
        self.store.on_change = self.window.changed
        self.answers: list[tuple] = []
        self.window.on_answer = lambda *answer: self.answers.append(answer) or True
        self.small, self.full = self.window.small, self.window.full
        self.addCleanup(self.window.close)

    def connect(self, **more) -> None:
        self.window.set_program(True)
        self.store.set_board(board(**more))
        app.processEvents()

    # ---- the small view ----

    def test_a_reply_comes_without_taking_the_focus_and_goes_after_its_reading_time(self) -> None:
        self.window.show_reply(SHORT, {"task": "Sidebar order"})
        self.assertTrue(self.small.isVisible())
        self.assertTrue(self.small.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(self.small.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertEqual(texts(self.small._inner), ["Sidebar order", SHORT])
        self.assertAlmostEqual(self.small._wait_ms, 1000 * reading_seconds(SHORT), delta=100)
        self.assertTrue(self.window.showing_reply)
        self.small._timer.timeout.emit()
        self.assertFalse(self.small.isVisible())
        self.assertFalse(self.window.showing_reply)

    def test_the_reading_time_can_be_fixed_or_until_closed_and_waits_for_the_mouse(self) -> None:
        self.window.seconds = 30
        self.window.show_reply(SHORT)
        self.assertAlmostEqual(self.small._wait_ms, 30_000, delta=100)
        QApplication.sendEvent(self.small, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        self.assertFalse(self.small._timer.isActive())
        QApplication.sendEvent(self.small, QEvent(QEvent.Leave))
        self.assertAlmostEqual(self.small._timer.interval(), 10_000, delta=100)
        self.window.set_auto_close(False)
        self.window.show_reply(SHORT)
        self.assertFalse(self.small._timer.isActive())

    def test_replies_that_follow_are_added_and_only_the_last_few_stay(self) -> None:
        for number in range(6):
            self.window.show_reply(f"Reply {number}")
        self.assertEqual(texts(self.small._inner), [f"Reply {number}" for number in range(2, 6)])

    def test_it_is_as_high_as_its_text_also_when_it_shrinks(self) -> None:
        def height(text: str) -> int:
            self.window.end_replies()
            self.window.show_reply(text)
            app.processEvents()
            return self.small.height()
        short = height(SHORT)
        self.assertGreater(height(LONG), short)
        self.assertEqual(height(SHORT), short)
        self.window.show_reply(LONG)  # while it is open
        self.assertGreater(self.small.height(), short)

    def test_places_and_dragging(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        moved = []
        self.window.on_moved = lambda x, y: moved.append((x, y))
        for place in ("Bottom centre", "Top right"):
            self.window.set_place(place)
            self.window.show_reply(SHORT)
            panel = self.small.geometry().adjusted(GLOW, GLOW, -GLOW, -GLOW)
            if place.startswith("Bottom"):
                self.assertAlmostEqual(panel.bottom(), screen.bottom() - EDGE, delta=1)
                self.assertAlmostEqual(panel.center().x(), screen.center().x(), delta=1)
            else:
                self.assertAlmostEqual(panel.top(), screen.top() + EDGE, delta=1)
                self.assertAlmostEqual(panel.right(), screen.right() - EDGE, delta=1)
        start = QPoint(40, 14)
        QTest.mousePress(self.small.header, Qt.LeftButton, Qt.NoModifier, start)
        self.small.move(120, 60)
        QTest.mouseRelease(self.small.header, Qt.LeftButton, Qt.NoModifier, start)
        self.assertEqual(moved, [(120, 60)])
        self.assertEqual(self.small.place, DROPPED)
        self.window.end_replies()
        self.window.show_reply(SHORT)
        self.assertEqual((self.small.x(), self.small.y()), (120, 60))
        self.window.set_place(DROPPED, (-90_000, -90_000))  # that screen is gone
        self.assertTrue(screen.contains(self.small.geometry().center()))

    # ---- questions ----

    def test_a_question_comes_by_itself_and_stays_until_it_is_answered(self) -> None:
        self.connect(mood="needs-you", questions=[question()])
        self.assertTrue(self.small.isVisible())
        self.assertFalse(self.small.waiting)
        self.assertFalse(self.window.showing_reply)  # so Escape still belongs to the other programs
        self.window.show_reply("Something else.")
        self.small._timer.timeout.emit()
        self.assertTrue(self.small.isVisible())
        self.window.end_replies()  # Escape while the voice talks
        self.assertTrue(self.small.isVisible())
        self.small.question_box.flow.buttons[0].click()
        self.assertEqual(self.answers, [("q1", "yes")])
        self.assertFalse(self.small.question_box.flow.buttons[1].isEnabled())
        self.assertIn("sent", self.small.question_box.flow.buttons[0].text())
        self.store.set_board(board())
        self.assertFalse(self.small.isVisible())

    def test_closing_answers_nothing_and_the_same_question_does_not_come_back(self) -> None:
        self.connect(questions=[question()])
        self.small.close_button.click()
        self.assertFalse(self.small.isVisible())
        self.assertEqual(self.answers, [])
        self.store.set_board(board(questions=[question()]))
        self.assertFalse(self.small.isVisible())
        self.assertEqual(self.full.question_box.question["id"], "q1")  # it is still open there
        self.store.set_board(board(questions=[question(), question("q2")]))
        self.assertTrue(self.small.isVisible())
        self.assertEqual(self.small.question_box.question["id"], "q2")

    def test_the_buttons_are_always_in_sight(self) -> None:
        many = [{"id": f"c{n}", "label": f"A rather long choice {n}", "style": "plain"} for n in range(6)]
        self.connect(questions=[question(text=LONG, choices=many, details=[f"Session {n}" for n in range(30)])])
        flow = self.small.question_box.flow
        for button in flow.buttons:
            corner = button.mapTo(self.small, button.rect().bottomRight())
            self.assertTrue(QRect(GLOW, GLOW, self.small.width() - 2 * GLOW, self.small.height() - 2 * GLOW).contains(corner), corner)
        self.assertLessEqual(self.small.height() - 2 * GLOW, QGuiApplication.primaryScreen().availableGeometry().height())

    def test_an_answer_nobody_hears_is_not_taken_as_given(self) -> None:
        self.connect(questions=[question()])
        self.window.on_answer = lambda *answer: False
        self.small.question_box.flow.buttons[0].click()
        self.assertTrue(self.small.question_box.flow.buttons[0].isEnabled())
        self.assertTrue(any("Not sent" in text for text in texts(self.small)))

    def test_an_answer_without_a_reaction_can_be_given_again(self) -> None:
        self.connect(questions=[question()])
        self.small.question_box.flow.buttons[1].click()
        self.window._again.timeout.emit()
        self.assertTrue(self.small.question_box.flow.buttons[1].isEnabled())
        self.small.question_box.flow.buttons[1].click()
        self.assertEqual(len(self.answers), 2)

    def test_edit_and_say_it_again_are_done_here_and_never_sent(self) -> None:
        choices = [{"id": "edit", "label": "Edit", "style": "plain"}, {"id": "again", "label": "Say it again", "style": "plain"}]
        self.connect(questions=[question(heard="finished decisions", understood="finished sessions", choices=choices)])
        self.window.talk_button = lambda: "Mouse 4"
        self.small.question_box.flow.buttons[1].click()
        self.assertIn("Press Mouse 4 and say it again.", texts(self.small))
        self.small.question_box.flow.buttons[0].click()
        self.assertTrue(self.full.isVisible())
        self.assertEqual(self.full.input.toPlainText(), "finished sessions")
        self.assertEqual(self.answers, [])
        self.assertIsNotNone(self.full.question_box)  # the program closes it, not this window

    def test_the_words_of_a_question_are_not_shown_twice(self) -> None:
        self.connect(questions=[question()])
        self.window.show_reply("Apply both fixes? (q1)")
        self.assertEqual(sum("Apply both fixes" in text for text in texts(self.small)), 1)

    # ---- the full view ----

    def test_tasks_are_in_groups_and_open_with_what_is_known(self) -> None:
        day = 24 * 3600 * 1000
        self.connect(tasks=[task("done", "done", finishedAt=now_ms()), task("old", "done", finishedAt=now_ms() - 2 * day),
                            task("busy", "working", report={"status": "progress", "summary": "Half way"}), task("bad", "problem"),
                            task("ask", "needs-you", said="Fix it", understood="Fix the bug", session="Fixes",
                                 additions=[{"text": "make it blue", "at": 5, "delivered": False}])],
                     questions=[question(taskId="ask"), question("q2", title="Delete a session", kind="delete")])
        self.assertEqual([text for text in texts(self.full.tasks) if text in ("Problem", "Needs you", "Working", "Done today", "Stopped today")],
                         ["Problem", "Needs you", "Working", "Done today"])
        self.assertEqual(list(self.full.cards), ["bad", "q2", "ask", "busy", "done"])
        opened = []
        self.window.on_open_task = lambda name: opened.append(name) or True
        self.full.open()
        QTest.mouseClick(self.full.cards["ask"], Qt.LeftButton)
        shown = texts(self.full.cards["ask"])
        for text in ("Fix it", "Fix the bug", "make it blue  (waiting to be delivered)", "Fixes"):
            self.assertIn(text, shown)
        self.full.cards["ask"].open_button.click()
        self.assertEqual(opened, ["ask"])
        QTest.keyClick(self.full.cards["ask"], Qt.Key_Space)
        self.assertNotIn("Fix it", texts(self.full.cards["ask"]))
        QTest.mouseClick(self.full.cards["q2"], Qt.LeftButton)
        self.assertEqual(self.full.question_box.question["id"], "q2")

    def test_the_keyboard_focus_never_lands_on_an_answer_by_itself(self) -> None:
        delete = question(choices=[{"id": "delete", "label": "Delete it", "style": "danger"}])
        self.connect(tasks=[task("ask", "needs-you"), task("busy", "working")], questions=[delete])
        self.window.open_full()
        app.processEvents()
        def safe() -> None:
            self.assertNotIn(self.full.focusWidget(), self.full.question_box.flow.buttons)
        safe()
        self.full.cards["ask"].setFocus()
        self.store.set_board(board(tasks=[task("busy", "working")], questions=[delete]))
        safe()
        self.full.cards["busy"].setFocus()
        self.full.show_tab(1)
        app.processEvents()
        safe()
        self.full.question_box.flow.buttons[0].setFocus()  # the owner went there
        self.store.set_board(board(tasks=[], questions=[question("q9")]))  # and another question took its place
        safe()

    def test_messages_from_both_sides_are_there_after_a_restart(self) -> None:
        self.connect(messages=[{"id": "m1", "who": "you", "text": "Start my timer.", "at": 5, "how": "typed"},
                               {"id": "m2", "who": "manager", "text": "<b>It</b> runs & ends.", "at": 6, "task": "Timer"}])
        wanted = [("mine", "Start my timer."), ("message", "<b>It</b> runs & ends.")]
        self.assertEqual(self.full.shown_messages(), wanted)
        self.start()
        self.assertEqual(self.full.shown_messages(), wanted)
        self.assertFalse(self.small.isVisible())
        self.store.add_message("manager", "One more.")
        self.assertEqual(self.full.shown_messages(), [*wanted, ("message", "One more.")])

    def test_typing(self) -> None:
        sent: list[str] = []
        self.window.on_send = sent.append
        self.window.open_full()
        box = self.full.input
        self.assertFalse(self.full.send_button.isEnabled())
        QTest.keyClick(box, Qt.Key_Return)
        QTest.keyClicks(box, "First line")
        QTest.keyClick(box, Qt.Key_Return, Qt.ShiftModifier)
        QTest.keyClicks(box, "second line")
        self.assertEqual(sent, [])
        QTest.keyClick(box, Qt.Key_Return)
        QTest.keyClicks(box, "two")
        QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
        QTest.keyClicks(box, "three")
        self.full.send_button.click()
        self.assertEqual(sent, ["First line\nsecond line", "two", "three"])
        self.assertEqual(box.toPlainText(), "")
        QTest.keyClick(box, Qt.Key_Escape)
        self.assertFalse(self.full.isVisible())

    def test_without_a_program_it_is_a_plain_chat(self) -> None:
        self.window.open_full()
        self.assertEqual(self.full.tab, 1)
        self.assertIn("Not connected", texts(self.full))
        self.assertEqual(self.window.mood, "calm")
        self.window.set_program(True)  # an older program that knows no board
        self.assertNotIn("Not connected", texts(self.full))
        self.store.add_message("you", "Hello")
        self.assertEqual(self.full.shown_messages(), [("mine", "Hello")])

    def test_a_board_from_before_is_marked_and_its_questions_do_not_come_up(self) -> None:
        self.connect(mood="problem", tasks=[task("busy", "working")], questions=[question()])
        self.window.set_program(False)
        self.assertFalse(self.small.isVisible())
        self.assertEqual(self.window.mood, "calm")
        self.assertTrue(any("Not connected" in text for text in texts(self.full.tasks)))
        self.window.set_program(True)
        self.assertFalse(self.small.isVisible())
        self.store.set_board(board(questions=[question()]))
        self.assertTrue(self.small.isVisible())

    def test_a_reply_goes_to_the_full_view_when_that_is_open(self) -> None:
        self.window.open_full()
        self.window.show_reply(SHORT, {"task": "Sidebar order"})
        self.assertFalse(self.small.isVisible())
        self.assertIn(SHORT, texts(self.full._talk))
        self.full.hide()
        self.window.show_reply("Next.")
        self.assertEqual(texts(self.small._inner), ["Next."])

    def test_the_full_view_remembers_its_place_and_size(self) -> None:
        places = []
        self.window.on_full_moved = places.append
        self.window.open_full()
        self.full.setGeometry(QRect(30, 40, 760, 560))
        self.full._settled.timeout.emit()
        self.assertEqual(places[-1], [30, 40, 760, 560])
        before = self.full.geometry()
        self.full.max_button.click()
        self.assertEqual(self.full.geometry(), QGuiApplication.primaryScreen().availableGeometry())
        self.assertEqual(self.full.place_now(), [30, 40, 760, 560])
        self.full.max_button.click()
        self.assertEqual(self.full.geometry(), before)
        self.start()
        self.full.put([30, 40, 760, 560])
        self.window.open_full()
        self.assertEqual(self.full.geometry(), before)
        for wrong in ([], ["a", 1, 2, 3], [-90_000, 0, 760, 560], [0, 0, 10, 10]):
            self.start()
            self.full.put(wrong)
            self.window.open_full()
            self.assertGreaterEqual(self.full.width(), FULL_LEAST.width())
            self.assertIsNotNone(QGuiApplication.screenAt(self.full.geometry().center()))

    # ---- voice buttons and moods ----

    def test_the_voice_button_and_text_only_report_clicks_but_not_changes_from_outside(self) -> None:
        voice, quiet = [], []
        self.window.on_voice, self.window.on_quiet = voice.append, quiet.append
        self.window.set_voice(False)
        self.assertEqual([view.voice_button.isChecked() for view in (self.small, self.full)], [False, False])
        self.assertTrue(self.full.quiet_box.isChecked())
        self.assertEqual((voice, quiet), ([], []))
        self.small.voice_button.click()
        self.full.quiet_box.click()
        self.assertEqual((voice, quiet), ([True], [False]))
        self.assertEqual(self.small.voice_button.accessibleName(), "Voice on")

    def test_listening_and_talking_win_over_the_board(self) -> None:
        self.connect(mood="problem")
        self.assertEqual(self.window.mood, "problem")
        self.window.set_talking(True)
        self.assertEqual((self.window.mood, self.full.robot.speaking), ("talking", True))
        self.window.set_talking(True, {"mood": "happy"})
        self.assertEqual(self.window.mood, "happy")
        self.window.set_listening(True)
        self.assertEqual(self.window.mood, "listening")
        self.assertEqual(self.full.robot._level(), 0.25)  # the microphone
        self.window.set_listening(False)
        self.assertEqual(self.full.robot._level(), 0.5)  # the voice
        self.window.set_talking(False)
        self.assertEqual((self.window.mood, self.full.robot.speaking), ("problem", False))
        self.assertEqual(self.full.mood_label.text(), "Problem")

    def test_the_mood_of_a_reply_that_is_only_shown(self) -> None:
        self.window.show_reply("Finished.", {"mood": "happy"}, silent=True)
        self.assertEqual(self.window.mood, "happy")
        self.window.end_replies()
        self.assertEqual(self.window.mood, "calm")


if __name__ == "__main__":
    unittest.main()
