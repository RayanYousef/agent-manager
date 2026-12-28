"""The assistant window: what comes by itself, what stays, what a button does, and which mood is shown."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QEnterEvent, QGuiApplication, QImage, QPalette, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from assistant_board import AssistantStore, now_ms  # noqa: E402
from assistant_window import DROPPED, EDGE, FULL_LEAST, GLOW, VIEW_H, WAVE_H, Assistant, QuestionBox, letters_height, reading_seconds  # noqa: E402
from characters import Character  # noqa: E402
from window_looks import LOOKS, NOW  # noqa: E402

app = QApplication.instance() or QApplication([])

SENTENCES = " ".join(f"This is sentence number {n} of a reply that is read out loud." for n in range(1, 9)) + " "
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
        self.small = self.window.small
        self.addCleanup(self.window.close)

    @property
    def full(self):
        """The full view as the owner would find it now: a closed one is drawn when it opens."""
        if self.window._stale:
            self.window.fill_full()
        return self.window.full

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

    def test_an_old_problem_and_the_parts_of_a_task_look_like_what_they_are(self) -> None:
        hour, now = 3_600_000, now_ms()
        self.connect(tasks=[
            task("new", "problem", report={"status": "blocked", "summary": "No access", "at": now - hour}),
            task("old", "problem", report={"status": "blocked", "summary": "I could not see it", "at": now - 20 * hour}),
            task("failed", "problem", finishedAt=now - 48 * hour, report={"status": "failed", "summary": "It broke", "at": now - 48 * hour}),
            task("plan", "needs-you", report={"status": "progress", "summary": "Half way"}),
            task("parts", "working", was="Readable text", renamedAt=now, steps=[{"text": "The text is readable", "at": now}, {"text": "It reads aloud", "at": now}],
                 report={"status": "progress", "summary": "It reads aloud", "next": "The quick helper", "at": now}),
            task("renamed", "working", was="Long ago", renamedAt=now - 30 * hour, report={"status": "progress", "summary": "Half way", "at": now})])
        self.assertEqual([text for text in texts(self.full.tasks) if text in ("Problem", "Needs you", "Working", "Left open", "Done today", "Stopped today")],
                         ["Problem", "Needs you", "Working", "Left open"])
        self.assertEqual(set(self.full.cards), {"new", "plan", "parts", "renamed", "old"})  # what failed the day before yesterday is over
        self.assertEqual(texts(self.full.cards["parts"]), ["Parts", "Finished, part 2: It reads aloud", "Now: The quick helper", "Before: Readable text"])
        self.assertEqual(texts(self.full.cards["plan"]), ["Plan", "Its request waits behind the round sign"])
        self.assertTrue(any(text.startswith("Stands still since") for text in texts(self.full.cards["old"])))
        self.assertEqual(texts(self.full.cards["renamed"]), ["Renamed", "Finished: Half way"])
        self.full.show_task("parts")
        self.full.refill()
        self.assertIn("The text is readable", texts(self.full.cards["parts"]))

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

    def test_a_board_from_before_is_marked_and_its_questions_come_back_unless_closed(self) -> None:
        self.connect(mood="problem", tasks=[task("busy", "working")], questions=[question()])
        self.window.set_program(False)
        self.assertFalse(self.small.isVisible())
        self.assertEqual(self.window.mood, "calm")
        self.assertTrue(any("Not connected" in text for text in texts(self.full.tasks)))
        self.window.set_program(True)
        self.assertFalse(self.small.isVisible())
        self.store.set_board(board(questions=[question()]))
        self.assertTrue(self.small.isVisible(), "a short break of the connection must not hide it")
        self.small.close_button.click()
        self.window.set_program(False)
        self.window.set_program(True)
        self.store.set_board(board(questions=[question()]))
        self.assertFalse(self.small.isVisible(), "the owner closed it: it waits behind the round sign")
        self.store.set_board(board(questions=[question(), {**question(), "id": "new"}]))
        self.assertTrue(self.small.isVisible(), "a new one comes")

    def asked(self) -> list[str]:
        """The ids of the questions at the side, from the top."""
        return [box.question["id"] for box in self.small.findChildren(QuestionBox) if box.isVisibleTo(self.small)]

    def test_every_open_question_stands_at_the_side_with_its_session_and_buttons(self) -> None:
        """26 December 2026, 23:33: two sessions had asked, and only one question could be seen."""
        self.connect(questions=[question("one", session="The shop", place="shops"), question("two", session="The film", place="films"), question("three")])
        self.assertEqual(sorted(self.asked()), ["one", "three", "two"])
        shown = " ".join(texts(self.small))
        self.assertIn("The shop", shown)
        self.assertIn("The film", shown)
        box = next(box for box in self.small.findChildren(QuestionBox) if box.question["id"] == "two")
        next(button for button in box.flow.buttons if button.text() == "Yes").click()
        self.assertEqual(self.answers[-1][:2], ("two", "yes"))

    def test_closing_is_for_what_was_there_and_a_new_question_comes(self) -> None:
        closed = []
        self.window.on_closed = lambda ids: closed.append(set(ids))
        self.connect(questions=[question("one")])
        self.small.close_button.click()
        self.assertEqual((self.small.isVisible(), closed), (False, [{"one"}]))
        self.store.set_board(board(questions=[question("one"), question("two")]))
        self.assertEqual((self.asked(), self.small.isVisible()), (["two"], True))
        self.assertIn("1 more waits behind the round sign.", texts(self.small))

    def test_a_question_that_came_a_moment_before_the_click_stays(self) -> None:
        self.connect(questions=[question("one")])
        self.window.show_reply("The first one waits.", {}, silent=True)
        self.store.set_board(board(questions=[question("one"), question("two")]))
        self.small.close_button.click()
        app.processEvents()
        self.assertEqual((self.asked(), self.small.isVisible(), self.window._closed), (["two"], True, {"one"}))
        self.small.close_button.click()  # it is alone there now, so this click is for it
        app.processEvents()
        self.assertEqual((self.small.isVisible(), self.window._closed), (False, {"one", "two"}))
        self.window.show_reply(question("one")["text"], {"message_id": "m9"}, silent=True)
        self.assertEqual(self.asked(), ["one"])
        self.small.close_button.click()
        app.processEvents()
        self.assertFalse(self.small.isVisible(), "a window that has just opened closes too")

    def test_a_question_that_was_closed_comes_back_when_a_reply_is_about_it(self) -> None:
        self.connect(tasks=[{**task("t1", "needs-you"), "name": "Tea shop"}], questions=[question("one", taskId="t1"), question("two", task="Film")])
        self.small.close_button.click()
        self.window.show_reply("Something else is done.", {"task": "Garden", "message_id": "m1"}, silent=True)
        self.assertEqual(self.asked(), [])
        self.window.show_reply("The tea shop needs your answer.", {"task": "Tea shop", "message_id": "m2"}, silent=True)
        self.assertEqual(self.asked(), ["one"])
        self.window._joined.clear()  # a while later
        self.small.close_button.click()
        for text in ("Two things are new.", f"Two things are new. {question('two')['text']}"):  # said sentence by sentence
            self.window.show_reply(text, {"message_id": "m3"}, silent=True)
        self.assertEqual(self.asked(), ["two"])

    def test_a_short_break_of_the_connection_loses_no_question(self) -> None:
        self.connect(questions=[question("one"), question("two")])
        for _time in range(3):
            self.window.set_program(False)
            self.window.set_program(True)
            self.store.set_board(board(questions=[question("one"), question("two")]))
        self.assertEqual((self.small.isVisible(), sorted(self.asked())), (True, ["one", "two"]))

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

    # ---- nothing slow while a reply appears ----

    def test_a_closed_full_view_is_not_drawn_until_it_opens(self) -> None:
        full = self.window.full
        with patch.object(full, "fill_tasks") as tasks, patch.object(full, "fill_messages") as messages, \
                patch.object(full, "fill_talk") as talk, patch.object(full, "set_mood") as mood:
            self.connect(mood="thinking", tasks=[task("busy", "working")], messages=self.said(100))
            self.window.show_reply(SHORT)
            self.store.add_message("manager", SHORT)
            self.window.set_talking(True)
            for drawn in (tasks, messages, talk, mood):
                drawn.assert_not_called()
        self.window.set_talking(False)
        self.window.open_full()
        self.assertEqual((list(full.cards), full.mood_label.text()), (["busy"], "Thinking"))
        self.store.set_board(board(mood="happy", tasks=[task("new", "working")]))  # open: at once
        self.assertEqual((list(full.cards), full.mood_label.text()), (["new"], "Happy"))
        full.hide()
        self.store.set_board(board(mood="tired"))
        full.show()  # however it is shown
        self.assertEqual((list(full.cards), full.mood_label.text()), ([], "Tired"))

    @staticmethod
    def said(count: int, first: int = 0) -> list[dict]:
        return [{"id": f"m{n}", "who": "you" if n % 2 else "manager", "text": f"Message {n}", "at": now_ms() - 60_000 + n}
                for n in range(first, first + count)]

    def rows(self) -> list:
        rows = self.window.full.messages.rows
        return [rows.itemAt(index).layout().itemAt(0).widget() for index in range(rows.count() - 1)]

    def test_a_long_list_of_messages_grows_by_one_row_and_loses_one(self) -> None:
        self.connect(messages=self.said(100))
        self.window.open_full()
        self.full.show_tab(1)
        self.assertLess(len(self.rows()), 30)  # the newest first, so the tab opens at once
        while self.full._older.isActive():
            self.full._older.timeout.emit()
        before = self.rows()
        self.assertEqual(len(before), 100)
        self.store.add_message("manager", "One more")
        after = self.rows()
        self.assertEqual((after[:99], len(after)), (before[1:], 100))
        self.assertEqual(self.full.shown_messages()[-1], ("message", "One more"))
        changed = self.said(100, 1)
        changed[40]["unheard"] = True  # one row in the middle is another now
        self.window.full.fill_messages(changed[:-1] + [{**changed[-1], "text": "Two more"}], self.window.name)
        self.assertEqual(sum(new is not old for new, old in zip(self.rows(), after)), 2)
        self.window.full.fill_messages(self.said(3, 500), "Someone")
        self.assertEqual([text for _who, text in self.full.shown_messages()], ["Message 500", "Message 501", "Message 502"])
        self.window.full.fill_messages([], "Someone")
        self.assertTrue(any("Nothing said yet" in text for text in texts(self.full.messages)))

    def test_a_message_that_was_not_heard_says_so_in_words_that_fit_who_said_it(self) -> None:
        mine, reply, heard = self.said(3, 1)
        self.connect(messages=[{**mine, "unheard": True}, {**reply, "unheard": True}, heard])
        self.window.open_full()
        self.full.show_tab(1)
        above = [row.findChildren(QLabel)[0].text() for row in self.rows()]
        self.assertTrue(above[0].endswith("nobody was listening"), above)
        self.assertTrue(above[1].endswith("you did not hear this"), above)
        self.assertNotIn("hear", above[2])

    def test_leaving_the_messages_halfway_and_coming_back_shows_them_all_once(self) -> None:
        self.connect(messages=self.said(100))
        self.window.open_full()
        self.full.show_tab(1)
        self.full._older.timeout.emit()
        self.full.show_tab(0)
        self.full._older.timeout.emit()
        self.assertFalse(self.full._older.isActive())
        for number in range(3):
            self.store.add_message("manager", f"Later {number}")
        self.full.show_tab(1)
        while self.full._older.isActive():
            self.full._older.timeout.emit()
        wanted = [f"Message {number}" for number in range(3, 100)] + ["Later 0", "Later 1", "Later 2"]
        self.assertEqual([row.findChildren(QLabel)[1].text() for row in self.rows()], wanted)

    def test_what_is_being_read_stays_in_place_when_messages_come(self) -> None:
        self.connect(messages=self.said(100))
        self.window.open_full()
        self.full.show_tab(1)
        while self.full._older.isActive():
            self.full._older.timeout.emit()
        app.processEvents()
        bar = self.full.messages.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(bar.maximum() // 2)
        read = self.rows()[50]
        place = lambda: read.mapTo(self.full.messages.viewport(), QPoint(0, 0)).y()
        before = place()
        self.store.add_message("manager", "One more")
        app.processEvents()
        self.assertEqual(place(), before)

    def test_the_mood_does_not_go_through_the_list_of_messages(self) -> None:
        self.window.open_full()
        self.full.show_tab(1)
        self.assertNotIn(self.full.messages, self.full.tinted)
        self.assertFalse(any(part.isAncestorOf(self.full.messages) for part in self.full.tinted))
        self.connect(mood="problem")
        self.assertIn("#FF4A40", self.full.send_button.styleSheet())

    # ---- without the avatar ----

    def test_the_wave_takes_the_place_of_the_character_and_the_messages_move_up(self) -> None:
        body = QImage(80, 80, QImage.Format_ARGB32_Premultiplied)
        self.window.set_character(Character("Test", body))
        self.window.show_reply(SHORT)
        high = self.small.height()
        self.assertFalse(self.small.robot.isHidden())
        self.assertTrue(self.small.wave.isHidden())
        self.window.set_character(None)  # live, while a reply is on the screen
        self.assertEqual(high - self.small.height(), VIEW_H - WAVE_H)
        self.window.open_full()
        app.processEvents()
        self.assertTrue(self.full.robot.isHidden())
        self.assertEqual(self.full._talk.y(), self.full.wave.geometry().bottom() + 1)  # no empty space
        self.window.set_character(Character("Test", body))
        app.processEvents()
        self.assertTrue(self.full.wave.isHidden())
        self.assertEqual(self.full._talk.y(), self.full.robot.geometry().bottom() + 1)

    def test_the_wave_gets_the_mood_and_the_same_sound(self) -> None:
        self.connect(mood="needs-you")
        self.assertEqual((self.small.wave.mood, self.small.wave.speaking), ("needs-you", False))
        self.window.set_listening(True)
        self.assertEqual((self.small.wave.mood, self.small.wave.speaking, self.small.wave._level()), ("listening", True, 0.25))
        self.window.set_listening(False)
        self.window.set_talking(True)
        self.assertEqual(self.small.wave._level(), 0.5)
        self.window.set_talking(False)
        self.window.show_reply("In a meeting.", silent=True)
        self.assertFalse(self.small.wave.speaking)

    def test_the_avatar_switch_in_the_full_view(self) -> None:
        asked = []
        self.window.on_avatar = asked.append
        self.window.set_avatar(True)
        self.assertEqual((self.full.avatar_box.isChecked(), asked), (True, []))
        self.full.avatar_box.click()
        self.assertEqual(asked, [False])
        self.window.set_avatar(False, possible=False)  # no character on this PC
        self.assertTrue(self.full.avatar_box.isHidden())

    # ---- voice buttons and moods ----

    def test_the_voice_button_and_text_only_report_clicks_but_not_changes_from_outside(self) -> None:
        voice, quiet = [], []
        self.window.on_voice, self.window.on_quiet = voice.append, quiet.append
        self.window.set_voice(False)  # muted: not the same as text only
        self.assertEqual([view.voice_button.isChecked() for view in (self.small, self.full)], [False, False])
        self.assertFalse(self.full.quiet_box.isChecked())
        self.assertEqual([view.voice_button.accessibleName() for view in (self.small, self.full)], ["Muted", "Muted"])
        self.window.set_voice(False, text_only=True)
        self.assertTrue(self.full.quiet_box.isChecked())
        self.assertEqual([view.voice_button.accessibleName() for view in (self.small, self.full)], ["Text only", "Text only"])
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

    # ---- a reply that is spoken while it is written, and what stays in view ----

    def test_a_growing_reply_is_one_text_and_is_not_drawn_again(self) -> None:
        self.window.show_reply("It runs.", {"message_id": "m1"})
        label = self.small._reply
        self.window.show_reply("It runs. It began at nine.", {"message_id": "m1"})
        self.assertEqual(texts(self.small._inner), ["It runs. It began at nine."])
        self.assertIs(self.small._reply, label)
        self.window.show_reply("News.", {"message_id": "m2"})
        self.window.show_reply("It runs. It began at nine. All is well.", {"message_id": "m1"})  # with something in between
        self.assertEqual(texts(self.small._inner), ["It runs. It began at nine. All is well.", "News."])

    def test_a_reply_that_goes_on_after_its_window_went_is_whole_and_a_closed_one_stays_away(self) -> None:
        self.window.show_reply("It runs.", {"message_id": "m1"})
        self.small._timer.timeout.emit()
        self.assertFalse(self.small.isVisible())
        self.window.show_reply("It runs. It began at nine.", {"message_id": "m1"})
        self.assertEqual(texts(self.small._inner), ["It runs. It began at nine."])
        self.small.close_button.click()
        self.window.show_reply("It runs. It began at nine. All is well.", {"message_id": "m1"})
        self.assertFalse(self.small.isVisible())
        self.window.show_reply("Something else.", {"message_id": "m2"})
        self.assertTrue(self.small.isVisible())

    def shown(self, label, start: int, end: int, area) -> bool:
        top, bottom = (label.mapTo(area.viewport(), QPoint(0, letters_height(label, letter))).y() for letter in (start, end))
        line = label.fontMetrics().lineSpacing()
        return top - line >= 0 and bottom <= area.viewport().height()

    def wheel(self, area, steps: int) -> None:
        middle = QPointF(area.viewport().rect().center())
        event = QWheelEvent(middle, area.viewport().mapToGlobal(middle), QPoint(), QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier,
                            Qt.NoScrollPhase, False)
        QApplication.sendEvent(area.viewport(), event)

    def test_each_new_reply_begins_at_the_top_of_the_small_view(self) -> None:
        for number in range(3):
            self.window.show_reply(f"Reply {number}. " + SENTENCES, {"message_id": f"m{number}"})
            label = self.small._reply
            self.assertLess(abs(label.mapTo(self.small._scroll.viewport(), QPoint(0, 0)).y()), 14, number)

    def test_the_view_follows_the_voice_through_a_long_reply_but_never_up(self) -> None:
        for where in ("small", "full"):
            with self.subTest(where=where):
                if where == "full":
                    self.window.open_full()
                view, about = getattr(self.window, where), {"message_id": where}
                area = view._scroll if where == "small" else view._talk
                self.window.show_reply(SENTENCES * 4, about)
                text, start = view._reply.text(), 0
                self.assertLess(area.verticalScrollBar().value(), 10)
                while (end := text.find(".", start) + 1) > 0:
                    self.window.follow_voice(about, start, end)
                    self.assertTrue(self.shown(view._reply, start, end, area), (start, end))
                    start = end + 1
                low = area.verticalScrollBar().value()
                self.assertGreater(low, 0)
                self.window.follow_voice(about, 0, 20)
                self.window.follow_voice({"message_id": "another"}, 0, 20)
                self.assertEqual(area.verticalScrollBar().value(), low)

    def test_who_scrolled_up_is_left_alone_until_they_come_back_or_say_something(self) -> None:
        self.connect()
        about, bar = {"message_id": "m1"}, self.small._scroll.verticalScrollBar()
        self.window.show_reply(SENTENCES * 4, about)
        letters = len(self.small._reply.text())
        self.window.follow_voice(about, letters - 60, letters - 20)
        self.wheel(self.small._scroll, 3)
        reading = bar.value()
        self.window.follow_voice(about, letters - 20, letters)
        self.window.show_reply(SENTENCES * 5, about)  # it grows
        self.window.show_reply("Another one. " + SENTENCES, {"message_id": "m2"})
        self.store.set_board(board())
        self.assertEqual(bar.value(), reading)
        for _ in range(40):
            self.wheel(self.small._scroll, -3)
        self.assertEqual(bar.value(), bar.maximum())
        self.window.show_reply("A third one. " + SENTENCES, {"message_id": "m3"})
        self.assertGreater(bar.value(), reading)
        self.wheel(self.small._scroll, 3)
        self.assertTrue(self.small.follower.held)
        self.store.add_message("you", "And now?", "spoken")
        self.assertFalse(self.small.follower.held)

    def test_a_board_that_comes_while_a_reply_is_read_moves_nothing(self) -> None:
        self.connect()
        about, bar = {"message_id": "m1"}, self.small._scroll.verticalScrollBar()
        self.window.show_reply(SENTENCES * 4, about)
        letters = len(self.small._reply.text())
        self.window.follow_voice(about, letters - 20, letters)
        low = bar.value()
        self.store.set_board(board(mood="thinking", tasks=[task("t1", "working")]))
        self.window.show_reply(self.small._reply.text() + " More.", about)
        self.assertEqual(bar.value(), low)

    def test_the_spoken_sentence_is_marked_in_both_views_and_only_there(self) -> None:
        text = "It runs. All is well. It runs."
        self.connect(messages=[{"id": "m1", "who": "manager", "text": "It **runs**.\n\nAll is well.\n\nIt runs.", "at": now_ms()}])
        about = {"message_id": "m1"}
        for where in ("small", "full"):
            if where == "full":
                self.window.open_full()
                self.window.full.show_tab(1)
            self.window.show_reply(text, about)
            self.window.set_talking(True, about)
            label = getattr(self.window, where)._reply
            size = label.size()
            for start, end in ((0, 8), (9, 21), (22, 30)):
                self.window.follow_voice(about, start, end, text[start:end])
                self.assertEqual((label.selectionStart(), label.selectedText()), (start, text[start:end]))
            self.assertEqual(label.size(), size)  # nothing jumps
        row = self.window.full.message_label("m1")
        self.assertEqual((row.selectionStart(), row.selectedText()), (28, "It runs."))  # the second one, not the first
        self.window.set_talking(False)
        self.assertFalse(label.hasSelectedText() or row.hasSelectedText())

    def test_the_mark_stays_while_the_reply_grows_and_leaves_a_selection_of_the_owner(self) -> None:
        about = {"message_id": "m1"}
        self.window.show_reply("It runs.", about)
        self.window.follow_voice(about, 0, 8, "It runs.")
        self.window.show_reply("It runs. All is well.", about)
        label = self.small._reply
        self.assertEqual(label.selectedText(), "It runs.")
        self.connect(mood="thinking")
        self.assertEqual(label.selectedText(), "It runs.")
        label.setSelection(9, 3)
        self.window.follow_voice(about, 9, 21, "All is well.")
        self.window.set_talking(False)
        self.assertEqual(label.selectedText(), "All")

    def test_an_answer_is_as_easy_to_read_while_it_is_spoken_and_when_a_newer_one_came(self) -> None:
        def light(colour: QColor) -> float:
            parts = [part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in colour.getRgbF()[:3]]
            return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

        def contrast(one: QColor, other: QColor) -> float:
            high, low = sorted((light(one), light(other)), reverse=True)
            return (high + 0.05) / (low + 0.05)

        ink = lambda label: label.palette().color(QPalette.WindowText).name()
        about, arabic = {"message_id": "m2"}, "\u0627\u0644\u0637\u0644\u0628\u0627\u062a \u062e\u0644\u0635\u062a."
        for look in LOOKS:
            with self.subTest(look):
                self.window.end_replies()
                self.small.set_look(look)
                self.small.opened = look != NOW
                self.window.show_reply("The first answer.", {"message_id": "m1"})
                app.processEvents()
                first = ink(self.small._reply), self.small._reply.font().pixelSize()
                self.window.show_reply(f"It runs. {arabic}", about)
                app.processEvents()
                old, new = [label for label in self.small._inner.findChildren(QLabel) if label.text() in ("The first answer.", self.small._reply.text())]
                self.assertEqual([(ink(label), label.font().pixelSize()) for label in (old, new)], [first, first])
                size = new.size()
                self.window.follow_voice(about, 9, 20, arabic)
                self.assertEqual(new.selectedText(), arabic)
                colours = new.palette()
                self.assertEqual(colours.color(QPalette.Highlight).alpha(), 0)  # nothing behind the letters
                for under in ("#04101A", "#111C26"):  # the panel, and a message on it
                    self.assertGreater(contrast(colours.color(QPalette.HighlightedText), QColor(under)), 9)
                    self.assertGreater(contrast(QColor(first[0]), QColor(under)), 9)
                self.assertEqual((ink(new), new.size()), (first[0], size))  # the rest of the text stays as it was
                self.window.show_reply(f"It runs. {arabic} And more.", about)  # it grows while it is spoken
                self.assertEqual((ink(new), new.selectedText()), (first[0], arabic))
                self.small.set_mood("problem", True, "Phantom")  # another colour of the window
                self.assertEqual(new.palette().color(QPalette.Highlight).alpha(), 0)
                self.assertEqual(ink(new), first[0])
                self.window.set_talking(False)
                self.assertFalse(new.hasSelectedText())
                self.assertEqual(ink(new), first[0])

    def test_what_the_owner_selects_looks_selected_also_in_a_text_that_is_spoken(self) -> None:
        about = {"message_id": "m1"}
        self.window.show_reply("It runs. All is well.", about)
        label = self.small._reply
        usual = label.palette().color(QPalette.Highlight)
        self.window.follow_voice(about, 0, 8, "It runs.")
        self.assertNotEqual(label.palette().color(QPalette.Highlight), usual)
        QTest.mousePress(label, Qt.LeftButton, Qt.NoModifier, QPoint(2, 5))
        label.setSelection(9, 3)
        self.window.follow_voice(about, 9, 21, "All is well.")
        self.assertEqual((label.selectedText(), label.palette().color(QPalette.Highlight)), ("All", usual))

    def test_a_phrase_without_a_message_is_not_marked(self) -> None:
        self.window.show_reply("On it.")
        self.window.follow_voice({}, 0, 6, "On it.")
        self.assertFalse(self.small._reply.hasSelectedText())

    def test_text_only_shows_the_end_of_a_reply_that_grows(self) -> None:
        self.window.show_reply(SENTENCES * 2, {"message_id": "m1"}, silent=True)
        bar = self.small._scroll.verticalScrollBar()
        self.assertLess(bar.value(), 10)
        self.window.show_reply(SENTENCES * 4, {"message_id": "m1"}, silent=True)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertGreater(bar.value(), 0)

    def test_what_the_owner_says_and_opening_the_window_show_the_newest_message(self) -> None:
        said = [{"id": f"m{n}", "who": "manager", "text": f"Message {n}. " + SENTENCES, "at": now_ms() - 1000 * (30 - n)} for n in range(30)]
        self.connect(messages=said)
        self.window.open_full()
        self.window.full.show_tab(1)
        QTest.qWait(150)
        bar = self.window.full.messages.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        self.wheel(self.window.full.messages, 5)
        self.assertLess(bar.value(), bar.maximum() - 50)
        self.store.add_message("you", "And now?", "spoken")
        QTest.qWait(30)
        self.assertEqual(bar.value(), bar.maximum())
        self.wheel(self.window.full.messages, 5)
        self.window.full.hide()
        self.window.open_full()
        QTest.qWait(30)
        self.assertEqual(bar.value(), bar.maximum())

    def test_the_mood_of_a_reply_that_is_only_shown(self) -> None:
        self.window.show_reply("Finished.", {"mood": "happy"}, silent=True)
        self.assertEqual(self.window.mood, "happy")
        self.window.end_replies()
        self.assertEqual(self.window.mood, "calm")


if __name__ == "__main__":
    unittest.main()
