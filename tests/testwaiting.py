"""The round sign, "While you were away", and when the review window opens by itself."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMenu  # noqa: E402

import reviews  # noqa: E402
import waiting  # noqa: E402
from assistant_board import AssistantStore, now_ms  # noqa: E402
from assistant_window import DISMISS, Assistant  # noqa: E402
from away_view import Decision  # noqa: E402
from review_parts import Pill, WhoLine  # noqa: E402
from settings import Settings  # noqa: E402

qt = QApplication.instance() or QApplication([])
CHOICES = [{"id": "yes", "label": "Yes, do it", "style": "primary"}, {"id": "no", "label": "Wait", "style": "plain"}]
LIST = {"from": {"name": "Claude Code"}, "title": "Two decisions", "items": [{"id": "a", "text": "One?"}, {"id": "b", "text": "Two?"}]}


def question(name: str = "q1") -> dict:
    return {"id": name, "title": "Website", "text": f"Start with 12? ({name})", "choices": CHOICES, "at": 1}


def of(session: str, name: str = "q1") -> dict:
    """A question of a session."""
    return {**question(name), "sessionId": session, "session": f"Session {session}", "place": "shops", "by": "Phantom"}


def key(window, code: int, native: int = 0) -> None:
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        QApplication.sendEvent(window, QKeyEvent(kind, code, Qt.NoModifier, 0, native, 0))


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(folder / "settings.json")
        self.store = AssistantStore(folder / "assistant.json")
        self.assistant = Assistant(self.store)
        self.answers: list[tuple] = []
        self.assistant.on_answer = lambda question, choice, details="": self.answers.append((question, choice, details)) or True
        self.assistant.set_program(True)
        self.idle, self.call, self.game, self.said = 0.0, False, False, []
        self.enterContext(patch.object(waiting.seen, "idle_seconds", lambda: self.idle))
        self.enterContext(patch.object(waiting, "SAY_MS", 0))
        self.enterContext(patch.object(waiting.threading, "Thread", Now))
        made = self.waiting = waiting.Waiting(folder, self.assistant, lambda *_a, **_f: None, self.settings.get, self.settings.set, lambda work: work())
        made.presence._idle, made.presence._pad = lambda: self.idle, lambda: False
        made.in_call, made.covered = lambda: self.call, lambda: self.game
        made.say, made.can_say = self.said.append, lambda: True
        self.settings.on_change = lambda _key: made.apply()
        self.store.on_change = lambda what: (self.assistant.changed(what), made.board_changed())
        self.addCleanup(self.assistant.close)
        self.addCleanup(made.close)
        self.board()

    def board(self, **more) -> None:
        self.store.set_board({"version": 1, "name": "Phantom", **more})
        qt.processEvents()

    def away(self) -> None:
        self.idle = 100
        self.waiting.presence._last -= 100
        self.waiting.look()

    def back(self) -> None:
        self.idle = 0
        self.waiting.look()
        qt.processEvents()

    @property
    def sign(self) -> tuple[bool, int, int]:
        sign = self.waiting.sign
        return sign.isVisible(), sign.decisions, sign.news


def asks(session: str, title: str, **more) -> dict:
    """A request of a session."""
    return {"from": {"name": f"Session {session}", "place": "shops", "id": session}, "title": title, "items": [{"id": title, "text": f"{title}?"}], **more}


class OneCardTest(Case):
    """However much a session asks, it is one card and one in the number of the sign."""

    def cards(self) -> list[Decision]:
        self.waiting.open_view()
        qt.processEvents()
        return [card for card in self.waiting.view.findChildren(Decision) if card.isVisibleTo(self.waiting.view)]

    def test_a_quiet_question_waits_in_the_card_of_its_session_and_no_window_comes(self) -> None:
        self.board(questions=[{**of("s1"), "quiet": True}, {**of("s2", "q2"), "quiet": True}])
        self.assertFalse(self.assistant.small.isVisible() or self.assistant.full.isVisible() or self.waiting._seen(self.waiting._window))
        self.assertEqual(len(self.waiting.cards(self.waiting.decisions())), 2)
        self.assertTrue(self.waiting.sign.isVisible())
        self.board(questions=[{**of("s1"), "quiet": True}])  # the other one was answered in its own session
        self.assertEqual(len(self.waiting.cards(self.waiting.decisions())), 1)
        self.assistant.answer("q1", "open")  # shows the session, and is no answer
        self.assertEqual(self.answers, [("q1", "open", "")])
        self.assertEqual(len(self.waiting.cards(self.waiting.decisions())), 1)
        # A reply about it brings it to the side, and the next board leaves it there.
        self.assistant.show_reply("Session s1 waits for you.", {"task": "Session s1"})
        self.assertTrue(self.assistant.small.isVisible())
        self.board(questions=[{**of("s1"), "quiet": True}], mood="needs-you")
        self.assertEqual([each["id"] for each in self.assistant._for_window()], ["q1"])
        self.board()
        self.assertEqual(self.waiting.decisions(), [])

    def test_three_requests_of_one_session_are_one_card(self) -> None:
        for title in ("One", "Two", "Three"):
            self.waiting.reviews.add(asks("s1", title))
        self.assertEqual((self.sign[1], len(self.cards())), (1, 1))
        self.waiting.open_window()
        self.assertEqual((len({id(card) for card in self.waiting.window.rail.cards.values()}), self.waiting.window.waiting.text()), (1, "1 waiting"))

    def test_three_versions_of_one_request_are_one_request(self) -> None:
        plan = lambda words: asks("s1", "The rules", items=[], plan=True, document=words)
        made = {self.waiting.reviews.add(plan(words))["id"] for words in ("Four.", "Five.", "Six.")}
        self.assertEqual((len(made), self.sign[1], len(self.cards())), (1, 1, 1))

    def test_two_sessions_with_two_each_are_two_cards(self) -> None:
        for session in ("s1", "s2"):
            for title in ("One", "Two"):
                self.waiting.reviews.add(asks(session, title))
        self.assertEqual((self.sign[1], len(self.cards())), (2, 2))
        self.waiting.open_window()
        self.assertEqual((len({id(card) for card in self.waiting.window.rail.cards.values()}), self.waiting.window.waiting.text()), (2, "2 waiting"))

    def test_the_small_question_and_the_request_of_a_session_are_one_card(self) -> None:
        made = self.waiting.reviews.add(asks("s1", "The list"))["id"]
        self.board(questions=[of("s1")])
        self.assertEqual((self.sign[1], len(self.cards())), (1, 1))
        self.assertEqual([request["id"] for request in self.assistant.small.question_box.question["requests"]], [made], "and at the side too")
        self.assistant.answer("q1", f"#open:{made}")
        self.assertTrue(self.waiting.window.isVisible())
        self.assertIn("q1/yes", self.waiting.window.parts.buttons)
        self.waiting.window.parts.buttons["q1/yes"].click()
        self.assertEqual((self.answers, self.sign[1], self.waiting.reviews.told(made)["state"]), ([("q1", "yes", "")], 1, "waiting"), "the request still waits")

    def test_dismiss_at_the_side_is_for_the_whole_card_and_tells_nobody(self) -> None:
        told = self.waiting.reviews._publish = Mock()
        made = self.waiting.reviews.add(asks("s1", "The list"))["id"]
        self.board(questions=[of("s1"), of("s2", "q2")])
        self.assistant.answer("q1", DISMISS)
        qt.processEvents()
        self.assertEqual((self.sign[1], sorted(self.waiting.reviews.dismissed())), (1, ["q:q1", made]))
        self.waiting.reviews.finish_dismissed(all_of_them=True)
        self.assertEqual((self.answers, [call.args[0] for call in told.call_args_list]), ([], ["review.dismissed", "assistant.action"]), "only what its program notes")

    def test_undo_brings_the_whole_card_back_also_when_the_program_is_away(self) -> None:
        made = [self.waiting.reviews.add(asks("s1", title))["id"] for title in ("One", "Two")]
        self.board(questions=[of("s1"), of("s1", "q2"), of("s2", "q3")])
        for key in ("q:q1", "q:q2", *made):
            self.waiting.reviews.dismiss("q:q1")
            qt.processEvents()
            self.assertEqual((self.sign[1], len(self.waiting._dismissed())), (1, 1), "one line to bring it back")
            self.assistant.set_program(False)
            self.assertTrue(self.waiting.reviews.undismiss(key))
            self.assistant.set_program(True)
            self.board(questions=[of("s1"), of("s1", "q2"), of("s2", "q3")])
            self.assertEqual((self.sign[1], self.waiting.reviews.dismissed(), len(self.waiting.reviews.waiting()), self.waiting.reviews.marks), (2, [], 2, {}))

    def test_a_reply_about_a_session_with_two_requests_shows_one_card(self) -> None:
        self.board(tasks=[{"id": "t1", "name": "The rules", "state": "working", "session": "Session s1", "sessionId": "s1"}])
        made = {self.waiting.reviews.add(asks("s1", title))["id"] for title in ("One", "Two")}
        self.assistant.show_reply("Both wait.", {"task": "The rules"}, True)
        shown = self.assistant._for_window()
        self.assertEqual((len(shown), {part["id"] for part in shown[0]["requests"]}), (1, made))
        said = " ".join(label.text() for label in self.assistant.small.question_box.findChildren(QLabel))
        self.assertTrue("One" in said and "Two" in said)

    def test_the_side_window_shows_what_is_true_when_the_large_one_closes(self) -> None:
        made = self.waiting.reviews.add(asks("s1", "The list"))["id"]
        self.board(questions=[of("s1")])
        self.assistant.open_full()
        self.waiting.reviews.withdraw(made)
        self.assistant.full.hide()
        qt.processEvents()
        self.assertEqual((self.assistant.small.isVisible(), self.assistant.small.question_box.question.get("requests", [])), (True, []))

    def test_an_answer_without_a_reaction_can_be_given_again_in_the_review_window(self) -> None:
        self.waiting.open_window(self.waiting.reviews.add(asks("s1", "The list"))["id"])
        self.board(questions=[of("s1")])
        buttons = self.waiting.window.parts.buttons
        buttons["q1/yes"].click()
        self.assertFalse(self.waiting.window.parts.buttons["q1/yes"].isEnabled())
        self.assistant._answer_again()
        self.waiting._assistant_visible()
        self.assertTrue(self.waiting.window.parts.buttons["q1/yes"].isEnabled())

    def test_the_list_offers_an_answer_without_a_reaction_again(self) -> None:
        self.board(questions=[of("s1")])
        self.waiting.open_view()
        self.waiting.view.answered.emit("q1", "yes", "")
        qt.processEvents()
        self.assertEqual(self.sign[1], 0)
        self.assistant._answer_again()
        self.waiting._assistant_visible()
        qt.processEvents()
        self.assertTrue([button for button in self.waiting.view.findChildren(Pill) if button.text() == "Yes, do it" and button.isVisibleTo(self.waiting.view)])

    def test_a_reply_about_a_task_brings_the_request_of_its_session_to_the_side(self) -> None:
        self.board(tasks=[{"id": "t1", "name": "The rules", "state": "working", "session": "Session s1", "sessionId": "s1"}])
        made = self.waiting.reviews.add(asks("s1", "The list"))["id"]
        self.assertFalse(self.assistant.small.isVisible(), "a request alone is only in the number")
        self.assistant.show_reply("The list needs your answer.", {"task": "The rules"}, True)
        qt.processEvents()
        self.assertEqual((self.assistant.small.isVisible(), self.assistant.small.question_box.question["id"]), (True, f"r:{made}"))
        self.waiting.reviews.withdraw(made)
        qt.processEvents()
        self.assertIsNone(self.assistant.small.question_box)


class PutAwayTest(Case):
    """Set aside and later, for requests and for the small questions of the board."""

    def pill(self, words: str, at: int = 0) -> Pill:
        qt.processEvents()
        return [button for button in self.waiting.view.findChildren(Pill) if button.text() == words and button.isVisibleTo(self.waiting.view)][at]

    def shown(self) -> list[str]:
        qt.processEvents()
        return [label.text() for label in self.waiting.view.findChildren(QLabel) if label.isVisibleTo(self.waiting.view)]

    def test_what_is_set_aside_leaves_the_sign_and_never_comes_by_itself(self) -> None:
        made = self.waiting.reviews.add({**LIST, "now": True})["id"]
        self.waiting.window.hide()
        self.waiting.reviews.set_aside(made)
        self.assertEqual(self.sign, (True, 0, 0))
        self.waiting.reviews.change(made, {**LIST, "title": "Changed", "now": True})
        self.waiting.reviews.get(made)["aside"] -= 86_400_000
        self.away()
        self.back()
        self.assertEqual((self.sign, self.waiting.window.isVisible(), self.said), ((True, 0, 0), False, []))

    def test_later_comes_with_the_owner_as_a_number_without_a_window(self) -> None:
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.open_view()
        self.pill("Later").click()
        menu = self.waiting.view.findChild(QMenu)
        self.assertEqual(self.sign[1], 1, "the times come first")
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual(self.sign, (True, 0, 0))
        self.waiting.view.hide()
        self.away()
        self.back()
        self.assertEqual(self.sign[1], 0, "the hour is not over")
        self.waiting.reviews.get(made)["later"]["at"] = now_ms() - 1
        self.waiting.look()
        self.assertEqual(self.sign[1], 0, "the owner was not away since")
        self.away()
        self.back()
        self.assertEqual((self.sign[1], self.waiting.window.isVisible(), self.waiting.view.isVisible()), (1, False, False))

    def test_one_timer_for_the_next_one_that_is_due(self) -> None:
        made = [self.waiting.reviews.add({**LIST, "title": str(number)})["id"] for number in range(2)]
        timer = self.waiting._wake_timer
        self.waiting.reviews.later(made[0])
        self.assertFalse(timer.isActive(), "that one comes with the owner")
        self.waiting.reviews.later(made[0], reviews.HOUR)
        self.assertAlmostEqual(timer.interval(), 3_600_500, delta=5000)
        self.waiting.reviews.later(made[1], reviews.TOMORROW)
        self.assertAlmostEqual(timer.interval(), 3_600_500, delta=5000)
        self.waiting.reviews.get(made[0])["later"]["at"] = now_ms() - 1
        self.waiting._wake()
        self.assertEqual((self.sign[1], timer.isActive()), (1, True))
        self.waiting.reviews.set_aside(made[1])
        self.assertFalse(timer.isActive())

    def test_a_small_question_waits_behind_the_sign_from_the_start_and_after_a_restart(self) -> None:
        self.board(questions=[question()])
        self.assertEqual((self.assistant.small.isVisible(), self.sign), (True, (True, 1, 0)))
        again = Assistant(self.store)
        self.addCleanup(again.close)
        made = waiting.Waiting(self.waiting.news._path.parent, again, lambda *_a, **_f: None, self.settings.get, self.settings.set, lambda work: work())
        self.addCleanup(made.close)
        self.store.on_change = lambda what: (again.changed(what), made.board_changed())
        again.set_program(True)
        self.board(questions=[question()])
        self.assertEqual((again.small.isVisible(), made.decisions()), (True, ["q:q1"]), "the owner has neither answered nor closed it")
        again.small.close_button.click()
        self.board(questions=[question()])
        self.assertEqual((again.small.isVisible(), made.decisions(), waiting.seen.News(self.waiting.news._path).closed), (False, ["q:q1"], {"q1"}))
        self.board(questions=[question(), question("q2")])
        self.assertEqual((again.small.isVisible(), again.small.question_box.question["id"]), (True, "q2"))

    def test_a_small_question_is_set_aside_and_put_back(self) -> None:
        self.board(questions=[of("s1"), of("s2", "q2")])
        self.waiting.open_view()
        self.pill("Set aside").click()
        self.assertEqual((self.sign[1], list(self.waiting.reviews.marks), self.assistant._waiting_question()["id"]), (1, ["q:q1"], "q2"))
        self.pill("Set aside").click()
        self.assertEqual((self.sign[1], self.assistant.small.isVisible(), self.answers), (0, False, []))
        self.pill("Later and set aside  2").click()
        self.assertEqual(self.shown().count("Set aside"), 2)
        self.pill("Put back").click()
        self.assertEqual(self.sign[1], 1)
        self.assertEqual(len(self.waiting.reviews.marks), 1)
        self.board(questions=[])
        self.assertEqual((self.sign[1], self.waiting.reviews.marks), (0, {}), "answered elsewhere: the mark goes with it")

    def test_one_click_dismisses_both_kinds_everywhere_and_can_be_undone(self) -> None:
        told = self.waiting.reviews._publish = Mock()
        self.board(questions=[question()])
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.open_view()
        self.assertIn("Phantom", [line.who.name for line in self.waiting.view.findChildren(WhoLine)])
        self.pill("Dismiss").click()
        self.pill("Dismiss").click()
        self.assertEqual((self.sign, self.assistant.small.isVisible(), self.assistant.open_questions()), ((True, 0, 0), False, []))
        self.assertEqual([words for words in self.shown() if "dismissed" in words], ["“Two decisions” is dismissed.", "“Start with 12? (q1)” is dismissed."])
        self.pill("Undo", 1).click()
        self.assertEqual((self.sign[1], self.assistant.small.isVisible()), (1, False), "its window does not come again")
        self.assertEqual(self.answers, [])
        self.pill("Dismiss").click()
        self.assertTrue(self.waiting._undo_timer.isActive())
        told.assert_not_called()
        for at in (self.waiting.reviews.get(made)["dismissed"], ):
            at["at"] -= 60_000
        self.waiting.reviews.marks["q:q1"]["dismissed"] -= 60_000
        self.waiting._finish_dismissed()
        self.assertEqual([(call.args[0], call.kwargs.get("action", "")) for call in told.call_args_list], [("review.dismissed", ""), ("assistant.action", "dismissed")])
        self.assertEqual((self.waiting._undo_timer.isActive(), [words for words in self.shown() if "dismissed" in words]), (False, []))
        self.board(questions=[question()])
        self.assertEqual((self.sign, self.assistant.small.isVisible(), self.answers), ((True, 0, 0), False, []), "an older program leaves it on its board")
        self.board()
        self.assertEqual(self.waiting.reviews.marks, {})

    def test_a_question_is_dismissed_in_its_own_window_too(self) -> None:
        self.board(questions=[question()], tasks=[])
        self.assertIn("Phantom", [label.text() for label in self.assistant.small.question_box.findChildren(QLabel)])
        next(button for button in self.assistant.small.question_box.flow.buttons if button.text() == "Dismiss").click()
        self.assertEqual((self.sign[1], self.assistant.small.isVisible(), self.waiting.reviews.dismissed()), (0, False, ["q:q1"]))
        self.waiting.open_view()
        self.pill("Undo").click()
        self.assertEqual(self.sign[1], 1)

    def test_the_sign_leads_to_the_undo_of_a_question_while_a_request_waits(self) -> None:
        self.waiting.reviews.add(LIST)
        for way in (self.waiting.open_from_sign, self.waiting.open_waiting):
            self.board(questions=[question()], tasks=[])
            self.waiting.reviews.dismiss("q:q1")
            way()
            self.assertTrue(self.waiting.view.isVisible())
            self.pill("Undo").click()
            self.waiting.view.leave()
            self.assertEqual(self.waiting.reviews.marks, {})

    def test_a_dismissed_question_takes_no_answer_from_another_view(self) -> None:
        self.board(questions=[question()], tasks=[])
        self.waiting.reviews.dismiss("q:q1")
        self.assistant.answer("q1", "yes")
        self.assertEqual(self.answers, [])

    def test_the_undo_of_a_question_leaves_the_screen_by_itself(self) -> None:
        self.board(questions=[question()], tasks=[])
        self.waiting.open_view()
        self.pill("Dismiss").click()
        self.assertTrue([words for words in self.shown() if "dismissed" in words])
        self.waiting.reviews.marks["q:q1"]["dismissed"] -= 60_000
        self.waiting._finish_dismissed()
        self.assertFalse([words for words in self.shown() if "dismissed" in words])

    def test_words_typed_a_moment_ago_are_kept_when_it_is_dismissed_elsewhere(self) -> None:
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.open_window(made)
        self.waiting.window._typed["a"] = lambda: self.waiting.reviews.details(made, "a", "typed")
        self.waiting._put(made, "dismiss")
        self.waiting._put(made, "undo")
        self.assertEqual(self.waiting.reviews.get(made)["answers"]["a"]["details"], "typed")

    def test_who_asks_and_through_whom_stands_on_a_small_question(self) -> None:
        self.board(questions=[{**question(), "session": "إصلاح الشريط", "place": "plugins", "by": "Phantom"}], tasks=[])
        line = next(label.text() for label in self.assistant.small.question_box.findChildren(QLabel) if "›" in label.text())
        self.assertTrue(line.startswith("plugins  ›  ") and line.endswith("  ·  through Phantom"), line)

    def test_what_was_dismissed_before_the_app_closed_is_finished_at_the_start(self) -> None:
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.reviews.dismiss(made)
        self.waiting.start()
        self.assertEqual(self.waiting.reviews.told(made)["state"], "removed")

    def test_an_answered_question_leaves_the_sign_at_once_and_comes_back_without_a_reaction(self) -> None:
        self.board(questions=[question()])
        self.assistant.answer("q1", "yes")
        qt.processEvents()
        self.assertEqual((self.answers, self.sign[1]), ([("q1", "yes", "")], 0))
        self.assistant._answer_again()
        qt.processEvents()
        self.assertEqual(self.sign[1], 1)

    def test_a_question_left_for_later_comes_back_as_a_number_only(self) -> None:
        for put in (lambda: self.waiting.reviews.later("q:q1", reviews.HOUR), lambda: self.waiting.reviews.set_aside("q:q1")):
            self.board()
            self.board(questions=[question()])
            self.assertTrue(self.assistant.small.isVisible())
            put()
            self.assertFalse(self.assistant.small.isVisible())
            self.waiting.reviews.put_back("q:q1")
            self.board(questions=[question()], notes=True)
            self.assertEqual((self.sign[1], self.assistant.small.isVisible()), (1, False), "its window comes only once")
            self.waiting.reviews.marks = {}

    def test_two_questions_closed_together_do_not_come_again_after_a_restart(self) -> None:
        self.board(questions=[question(), question("q2")])
        self.assistant._dismissed()
        self.assertEqual(waiting.seen.News(self.waiting.news._path).closed, {"q1", "q2"})

    def test_what_is_left_for_later_comes_after_sleep_or_a_changed_clock(self) -> None:
        for moved in (lambda: self.waiting.hold("asleep", False), self.waiting.pc.on_clock):
            made = self.waiting.reviews.add(LIST)["id"]
            self.waiting.reviews.later(made, reviews.TOMORROW)
            self.assertEqual(self.sign[1], 0)
            self.waiting.reviews.get(made)["later"]["at"] = now_ms() - 1
            moved()
            self.assertEqual(self.sign[1], 1)
            self.waiting.reviews.withdraw(made)

    def test_a_mark_stays_while_the_program_is_away(self) -> None:
        self.board(questions=[question()])
        self.waiting.reviews.set_aside("q:q1")
        self.assistant.set_program(False)
        self.waiting.board_changed()
        self.assistant.set_program(True)
        self.waiting.board_changed()
        self.assertIn("q:q1", self.waiting.reviews.marks)
        self.board(questions=[question()])
        self.assertEqual((self.sign[1], self.assistant.small.isVisible()), (0, False))

    def test_a_report_open_when_the_app_closes_is_not_read(self) -> None:
        made = self.waiting.reviews.add({**LIST, "items": [], "blocks": [{"type": "text", "text": "Fine."}], "asked": True})["id"]
        self.waiting.window._since -= 60
        self.waiting.close()
        self.assertEqual(self.waiting.reviews.told(made)["state"], "waiting")


class Now:
    """A thread that does its work at once."""

    def __init__(self, target, **_more) -> None:
        self.start = target


class SignTest(Case):
    def test_it_is_always_there_also_when_nothing_waits(self) -> None:
        self.waiting.look()
        self.assertEqual((self.sign, self.waiting.sign.accessibleName()), ((True, 0, 0), "Nothing waits for you"))

    def test_it_stays_beside_every_other_window_and_after_they_are_closed(self) -> None:
        """The owner closed the review window while a reply was shown, and the sign was gone: on 26 December 2026 at 16:05."""
        made = self.waiting.reviews.add({**LIST, "asked": True})["id"]
        self.assistant.show_reply("I am speaking.", {}, True)
        qt.processEvents()
        self.assertTrue(self.assistant.small.isVisible() and self.waiting.window.isVisible())
        self.assertEqual(self.sign, (True, 1, 0))
        self.waiting.window.hide()
        qt.processEvents()
        self.assertEqual(self.sign, (True, 1, 0), "with the reply still open")
        self.waiting.open_view()
        self.assertTrue(self.sign[0])
        self.waiting.view.hide()
        self.waiting.reviews.withdraw(made)
        self.assertEqual(self.sign[:2], (True, 0))

    def test_only_the_owner_hides_it_and_it_stays_hidden(self) -> None:
        self.waiting.sign.hidden.emit()
        self.assertEqual((self.sign[0], self.settings.get("away_sign")), (False, False))
        self.waiting.reviews.add(LIST)
        self.away()
        self.back()
        self.assertFalse(self.sign[0])
        self.waiting.reviews.add({**LIST, "title": "Urgent", "now": True})
        self.assertEqual((self.sign[0], self.waiting.window.isVisible()), (False, True), "what is urgent still opens")
        self.settings.set("away_sign", True)
        self.assertTrue(self.sign[0])

    def test_the_menu_of_the_sign_says_how_it_comes_back(self) -> None:
        sign = self.waiting.sign
        QApplication.sendEvent(sign, QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(30, 30), sign.mapToGlobal(QPoint(30, 30))))
        menu = sign.findChild(QMenu)
        names = [action.text() for action in menu.actions() if action.text()]
        self.assertEqual(names, ["Open", "Hide this sign", "Back again: tray menu, or Replies"])
        menu.actions()[1].trigger()
        menu.close()
        self.assertFalse(self.settings.get("away_sign"))

    def test_a_request_is_only_a_number(self) -> None:
        self.waiting.reviews.add(LIST)
        self.assertEqual(self.sign, (True, 1, 0))
        self.assertFalse(self.waiting.window.isVisible())
        self.assertTrue(self.waiting.sign.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(self.waiting.sign.testAttribute(Qt.WA_ShowWithoutActivating))

    def test_an_open_question_is_in_the_sign_as_soon_as_its_window_is_closed(self) -> None:
        self.board(questions=[question()])
        self.assertTrue(self.assistant.small.isVisible())
        self.assertEqual(self.sign, (True, 1, 0))
        self.assistant.small._dismiss()
        self.waiting.look()
        self.assertEqual(self.sign, (True, 1, 0))
        self.board()
        self.assertEqual(self.sign, (True, 0, 0))

    def test_news_counts_only_when_the_owner_was_away(self) -> None:
        self.board(messages=[{"id": "a", "who": "manager", "text": "One", "at": now_ms()}])
        self.assertEqual(self.sign, (True, 0, 0))
        self.away()
        self.board(messages=[{"id": "a", "who": "manager", "text": "One", "at": now_ms()}, {"id": "b", "who": "manager", "text": "Two", "at": now_ms()}])
        self.assertEqual(self.sign, (True, 0, 1))
        self.back()
        self.assertEqual((self.sign, self.said), ((True, 0, 1), []), "coming back to news is quiet")

    def test_no_sign_in_a_game_or_when_it_is_switched_off(self) -> None:
        self.waiting.reviews.add(LIST)
        self.game = True
        self.waiting.look()
        self.assertFalse(self.sign[0])
        self.game, self.call = False, True
        self.waiting.pc.on_microphone()
        self.assertTrue(self.sign[0], "it is there in a call")
        self.settings.set("away_sign", False)
        self.assertFalse(self.sign[0])

    def test_not_now_closes_the_view_and_keeps_the_number(self) -> None:
        self.waiting.reviews.add(LIST)
        self.waiting.open_view()
        self.waiting.not_now()
        self.assertEqual((self.sign, self.waiting.view.isVisible()), ((True, 1, 0), False))

    def test_a_click_opens_what_waits_and_else_the_last_requests(self) -> None:
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.sign.clicked.emit()
        self.assertTrue(self.waiting.window.isVisible())
        self.waiting.window.hide()
        self.board(questions=[question()])
        self.waiting.sign.clicked.emit()
        self.assertTrue(self.waiting.view.isVisible(), "a question of the assistant is answered there")
        self.waiting.view.hide()
        self.board()
        self.waiting.reviews.withdraw(made)
        self.waiting.sign.clicked.emit()
        self.assertFalse(self.waiting.window.isVisible())
        shown = [label.text() for label in self.waiting.view.findChildren(QLabel)]
        self.assertTrue({"LAST REQUESTS", "Two decisions", "Taken back"} <= set(shown))
        next(button for button in self.waiting.view.findChildren(Pill) if button.text() == "Read it again").click()
        self.assertEqual((self.waiting.window.isVisible(), self.waiting.window.current, self.waiting.view.isVisible()), (True, made, False))
        self.assertFalse(self.waiting.window._points()["a"].buttons["yes"].isEnabled())

    def test_a_click_opens_and_a_drag_moves_it(self) -> None:
        self.waiting.reviews.add(LIST)
        sign, start = self.waiting.sign, self.waiting.sign.pos()

        def mouse(kind, by: int, button=Qt.LeftButton) -> None:
            spot = QPointF(30 + by, 30 + by)
            QApplication.sendEvent(sign, QMouseEvent(kind, QPointF(30, 30), QPointF(start) + spot, button, button, Qt.NoModifier))
        mouse(QEvent.MouseButtonPress, 0)
        mouse(QEvent.MouseMove, -80)
        mouse(QEvent.MouseButtonRelease, -80)
        self.assertEqual((self.settings.get("away_sign_x"), self.waiting.view.isVisible()), (start.x() - 80, False))
        QTest.mouseClick(sign, Qt.LeftButton)
        self.assertTrue(self.waiting.window.isVisible())


class BackTest(Case):
    def test_one_line_when_a_decision_waits_and_only_once_for_it(self) -> None:
        self.away()
        self.waiting.reviews.add(LIST)
        self.back()
        self.assertEqual(self.said, ["One decision waits for you."])
        self.assertFalse(self.waiting.window.isVisible())
        self.away()
        self.back()
        self.assertEqual(len(self.said), 1)
        self.away()
        self.waiting.reviews.add({**LIST, "title": "Another"})
        self.back()
        self.assertEqual(self.said[1:], ["2 decisions wait for you."])

    def test_it_stays_silent_in_a_call_and_says_it_the_next_time(self) -> None:
        self.away()
        self.waiting.reviews.add(LIST)
        self.call = True
        self.back()
        self.assertEqual(self.said, [])
        self.call = False
        self.away()
        self.back()
        self.assertEqual(len(self.said), 1)

    def test_it_can_be_switched_off(self) -> None:
        self.settings.set("away_say", False)
        self.away()
        self.waiting.reviews.add(LIST)
        self.back()
        self.assertEqual(self.said, [])

    def test_a_reply_that_ended_while_nobody_was_there_is_news(self) -> None:
        self.store.add_message("manager", "The page is ready.", message_id="m1")
        self.waiting.voice_ended({"message_id": "m1"}, heard=True)
        self.assertEqual(self.sign, (True, 0, 0))
        self.away()
        self.store.add_message("manager", "The other page too.", message_id="m2")
        self.waiting.voice_ended({"message_id": "m2"}, heard=True)
        self.assertEqual(self.sign, (True, 0, 1))

    def test_a_muted_reply_nobody_could_read_is_news(self) -> None:
        self.store.add_message("manager", "The page is ready.", message_id="m1")
        self.waiting.voice_ended({"message_id": "m1"}, heard=False)
        self.assertEqual(self.sign, (True, 0, 1))


class OpeningTest(Case):
    def test_it_opens_when_the_owner_asked_for_it_and_never_takes_the_keyboard(self) -> None:
        self.waiting.reviews.add({**LIST, "asked": True})
        window = self.waiting.window
        self.assertTrue(window.isVisible())
        self.assertTrue(window.testAttribute(Qt.WA_ShowWithoutActivating))
        window.hide()
        made = self.waiting.reviews.add({**LIST, "title": "Another"})["id"]
        self.assertFalse(window.isVisible())
        self.waiting.reviews.show(made)
        self.assertEqual((window.isVisible(), window.current), (True, made))

    def test_an_urgent_one_opens_but_not_in_a_game_or_a_call(self) -> None:
        self.call = True
        made = self.waiting.reviews.add({**LIST, "now": True})["id"]
        self.assertFalse(self.waiting.window.isVisible())
        self.call = False
        self.waiting.pc.on_microphone()
        self.assertEqual((self.waiting.window.isVisible(), self.waiting.window.current), (True, made))
        self.waiting.window.hide()
        self.waiting.pc.on_microphone()
        self.assertFalse(self.waiting.window.isVisible(), "once closed it does not come back by itself")

    def test_an_urgent_one_does_not_take_the_place_of_what_is_being_answered(self) -> None:
        first = self.waiting.reviews.add({**LIST, "asked": True})["id"]
        self.waiting.reviews.add({**LIST, "title": "Quick", "now": True})
        window = self.waiting.window
        self.assertEqual(window.current, first)
        self.assertFalse(window.urgent.isHidden())
        window.urgent.button.click()
        self.assertNotEqual(window.current, first)

    def test_urgent_can_be_switched_off(self) -> None:
        self.settings.set("review_urgent", False)
        self.waiting.reviews.add({**LIST, "now": True})
        self.assertEqual((self.waiting.window.isVisible(), self.sign[0]), (False, True))


class RememberedTest(Case):
    def test_the_look_and_the_size_picked_in_the_window_are_the_setting(self) -> None:
        self.waiting.reviews.add({**LIST, "asked": True})
        qt.processEvents()
        window = self.waiting.window
        window.switch.buttons["list"].click()
        window.set_full(True)
        self.assertEqual((self.settings.get("review_look"), self.settings.get("review_full")), ("list", True))
        self.settings.set("review_look", "one")
        self.assertEqual((window.look, window.full), ("one", True))

    def test_what_opens_by_itself_does_not_fill_the_screen(self) -> None:
        self.settings.set("review_full", True)
        self.waiting.reviews.add({**LIST, "now": True})
        qt.processEvents()
        self.assertEqual((self.waiting.window.isVisible(), self.waiting.window.full), (True, False))
        self.assertTrue(self.settings.get("review_full"))

    def test_words_typed_a_moment_ago_are_kept_when_the_app_closes(self) -> None:
        made = self.waiting.reviews.add({**LIST, "asked": True})["id"]
        qt.processEvents()
        point = self.waiting.window._points()["a"]
        point.show_details()
        point.box.insertPlainText("Half a sen")
        self.waiting.close()
        saved = reviews.ReviewStore(self.waiting.reviews._path)
        self.assertEqual(saved.get(made)["answers"], {"a": {"details": "Half a sen"}})


class ViewTest(Case):
    def pills(self) -> list[Pill]:
        return [pill for card in self.waiting.view.cards for pill in card.choices]

    def words(self) -> list[str]:
        return [label.text() for label in self.waiting.view.findChildren(QLabel) if not label.isHidden()]

    def test_a_question_is_answered_there_with_details(self) -> None:
        self.board(questions=[question()], notes=True)
        self.assistant.small._dismiss()
        self.waiting.open_view()
        view = self.waiting.view
        key(view, Qt.Key_D, 0x44)
        view._boxes["q1"].insertPlainText("But only on the front page")
        key(view, Qt.Key_1, 0x31)
        self.assertEqual(self.answers, [("q1", "yes", "But only on the front page")])
        self.board(notes=True)
        self.assertIn("Answered: Yes, do it", self.words())
        self.assertEqual(self.sign[1], 0)

    def test_a_program_that_takes_no_details_gets_no_box_for_them(self) -> None:
        self.board(questions=[question()])
        self.waiting.open_view()
        self.assertIsNone(self.waiting.view.cards[0].details)

    def test_the_button_of_a_request_opens_the_review_window_instead(self) -> None:
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.open_view()
        self.assertEqual(self.pills()[0].text(), "Open the 2 questions")
        self.pills()[0].click()
        self.assertEqual((self.waiting.window.current, self.waiting.window.isVisible(), self.waiting.view.isVisible()), (made, True, False))

    def test_news_is_seen_when_it_closes_and_a_decision_stays(self) -> None:
        self.waiting.reviews.add(LIST)
        self.away()
        self.board(messages=[{"id": "a", "who": "manager", "text": "الموقع خلص", "at": now_ms()}],
                   tasks=[{"id": "t", "name": "Newsletter", "state": "problem", "finishedAt": now_ms(), "report": {"status": "failed", "summary": "It was not sent."}}])
        self.back()
        self.assertEqual(self.sign, (True, 1, 2))
        self.waiting.open_view()
        self.assertEqual(self.sign, (True, 1, 2), "it counts until the view is closed")
        for words in ("Newsletter", "Failed", "It was not sent.", "الموقع خلص"):
            self.assertIn(words, self.words())
        key(self.waiting.view, Qt.Key_Escape)
        self.assertEqual(self.sign, (True, 1, 0))

    def test_a_long_message_is_cut_until_the_owner_wants_all(self) -> None:
        self.away()
        self.board(messages=[{"id": "a", "who": "manager", "text": "word " * 200, "at": now_ms()}])
        self.back()
        self.waiting.open_view()
        next(pill for pill in self.waiting.view.findChildren(Pill) if pill.text() == "Show all of it").click()
        self.assertIn(("word " * 200).strip(), self.words())

    def test_the_tray_opens_it_also_when_nothing_waits(self) -> None:
        self.waiting.open_waiting()
        self.assertIn("Nothing new. You have seen everything.", self.words())


class NothingLostTest(Case):
    def news(self) -> None:
        self.away()
        self.board(messages=[{"id": "m1", "who": "manager", "text": "The list is ready.", "at": now_ms()}])
        self.back()
        self.waiting.open_view()

    def test_not_now_and_opening_a_request_keep_the_news(self) -> None:
        self.news()
        self.waiting.not_now()
        self.assertEqual(len(self.waiting._news_now()[1]), 1)
        self.waiting.open_view()
        self.waiting.open_window(self.waiting.reviews.add(LIST)["id"])
        self.assertEqual((self.waiting.view.isVisible(), len(self.waiting._news_now()[1])), (False, 1))
        self.waiting.window.hide()
        self.waiting.open_view()
        key(self.waiting.view, Qt.Key_Escape)
        self.assertEqual(self.waiting._news_now()[1], [], "the owner put it away")

    def test_what_is_no_longer_urgent_does_not_open(self) -> None:
        self.game = True
        self.waiting.look()
        made = self.waiting.reviews.add({**LIST, "now": True})["id"]
        self.waiting.reviews.change(made, LIST)
        self.game = False
        self.waiting.pc.on_screen()
        self.assertFalse(self.waiting._seen(self.waiting._window))
        self.game = True
        self.waiting.reviews.change(made, {**LIST, "now": True})
        self.settings.set("review_urgent", False)
        self.game = False
        self.waiting.pc.on_screen()
        self.assertFalse(self.waiting._seen(self.waiting._window))

    def test_a_shown_reply_without_an_id_is_seen(self) -> None:
        self.store.add_message("manager", "Deploy done.")
        self.assistant.show_reply("Deploy done.", {}, True)
        QTest.qWait(20)
        self.assistant.small.hide()
        QTest.qWait(20)
        self.assertEqual(self.waiting._news_now()[1], [])


class CostTest(Case):
    """Nothing looks again and again: Windows tells, and only while something waits."""

    def timers(self) -> list[QTimer]:
        return [timer for timer in self.waiting.findChildren(QTimer) if timer.isActive()]

    def watched(self) -> dict:
        told: dict = {}
        for name in ("screen", "microphone", "pad"):
            setattr(self.waiting.pc, name, lambda on, name=name: told.__setitem__(name, on))
        return told

    def test_every_timer_runs_out_and_none_runs_while_the_owner_is_away(self) -> None:
        self.waiting.start()
        qt.processEvents()
        self.assertEqual([timer.isSingleShot() for timer in self.timers()], [True])
        self.assertGreater(self.timers()[0].interval(), 59_000)
        self.away()
        self.assertEqual(self.timers(), [])
        self.assertTrue(self.waiting.away)
        self.waiting.away = False  # what the hook does before it posts this
        self.waiting.input_came()
        self.assertEqual((self.waiting.presence.here, self.waiting.away, len(self.timers())), (True, False, 1))

    def test_windows_tells_about_the_screen_and_calls_only_while_something_waits(self) -> None:
        told = self.watched()
        self.settings.set("away_sign", False)
        self.assertEqual(told, {"screen": False}, "without a sign and with nothing that waits nobody needs to know")
        told.clear()
        self.settings.set("away_sign", True)
        self.assertEqual(told, {"screen": True})
        made = self.waiting.reviews.add(LIST)["id"]
        self.assertEqual(told, {"screen": True, "microphone": True})
        self.game = True
        self.waiting.pc.on_screen()
        self.assertFalse(self.sign[0])
        self.game = False
        self.waiting.pc.on_screen()
        self.assertTrue(self.sign[0])
        self.waiting.reviews.withdraw(made)
        self.assertEqual(told, {"screen": True, "microphone": False})

    def test_a_look_at_the_wrong_moment_does_not_keep_the_sign_away(self) -> None:
        self.waiting.look()
        self.game = True
        self.waiting.pc.on_screen()
        self.assertEqual((self.sign[0], self.waiting._again_timer.isActive()), (False, True))
        self.game = False
        self.waiting._again_timer.timeout.emit()
        self.assertEqual((self.sign[0], self.waiting._again_timer.isActive()), (True, False))

    def test_the_sign_comes_back_when_windows_says_busy_a_moment_too_long(self) -> None:
        self.game = True
        self.waiting.pc.on_screen()
        self.waiting._again_timer.timeout.emit()
        self.waiting._again_timer.stop()
        self.waiting.pc.on_screen()  # the film is over, and Windows still says "busy"
        self.assertEqual((self.sign[0], self.waiting._again_timer.isActive()), (False, True))
        self.game = False
        self.waiting._again_timer.timeout.emit()
        self.assertTrue(self.sign[0])
        self.game = True
        self.waiting.look()
        self.waiting._again_timer.stop()
        self.waiting.paint()
        self.assertFalse(self.waiting._again_timer.isActive(), "one more look, not one after the other")

    def test_the_sign_goes_above_other_programs_but_not_over_the_windows_of_the_owner(self) -> None:
        raised: list[int] = []
        self.waiting.look()
        self.waiting.sign.raise_ = lambda: raised.append(1)
        self.waiting.pc.on_screen()
        self.assertEqual(raised, [1])
        self.waiting.reviews.add({**LIST, "asked": True})
        self.waiting.window.setGeometry(self.waiting.sign.frameGeometry().adjusted(-600, -600, 20, 20))
        self.waiting.pc.on_screen()
        self.assertEqual(raised, [1], "it would cover the buttons")

    def test_what_opens_from_the_sign_does_not_cover_it(self) -> None:
        room = qt.primaryScreen().availableGeometry()
        side = self.waiting.sign.width()
        for x, y in ((room.right() - side, room.bottom() - side), (room.left(), room.top()), (room.right() - side, room.top()), (room.left(), room.bottom() - side)):
            self.waiting.sign.move(x, y)
            self.waiting.open_view()
            self.assertFalse(self.waiting.view.frameGeometry().intersects(self.waiting.sign.frameGeometry()), (x, y))
            self.assertTrue(room.contains(self.waiting.view.frameGeometry()))

    def test_the_sign_at_rest_is_not_drawn_again(self) -> None:
        self.waiting.look()
        qt.processEvents()
        drawn, first = [], self.waiting.sign.paintEvent
        self.waiting.sign.paintEvent = lambda event: (drawn.append(1), first(event))
        self.assertEqual(self.waiting.sign.findChildren(QTimer), [])
        for _ in range(5):
            self.waiting.look()
            QTest.qWait(10)
        self.assertEqual(drawn, [])

    def test_a_game_pad_is_listened_to_only_while_the_owner_is_away(self) -> None:
        told = self.watched()
        self.away()
        self.assertEqual(told, {"pad": True})
        self.assertFalse(self.waiting.pc.on_pad(), "a pad that sends without a touch is no owner")
        self.waiting.presence._pad = lambda: True
        self.assertTrue(self.waiting.pc.on_pad())
        self.assertEqual(told, {"pad": False})

    def test_the_windows_are_made_when_needed_and_let_go_after(self) -> None:
        self.assertEqual((self.waiting._window, self.waiting._view), (None, None))
        made = self.waiting.reviews.add(LIST)["id"]
        self.waiting.apply()
        self.assertEqual((self.waiting._window, self.waiting._view), (None, None))
        self.waiting.open_window(made)
        self.waiting.window.go_to("a")
        self.waiting._drop_windows()
        self.assertTrue(self.waiting.window.isVisible(), "never one that is open")
        self.waiting.reviews.answer(made, "a", "yes")
        self.waiting.window.hide()
        self.assertTrue(self.waiting._drop_timer.isActive())
        self.waiting._drop_windows()
        self.assertIsNone(self.waiting._window)
        self.waiting.open_window(made)
        self.assertTrue(self.waiting.window.isVisible())
        self.assertEqual(self.waiting.reviews.requests[made]["answers"]["a"]["answer"], "yes")

    def test_a_request_is_closed_when_its_time_is_over(self) -> None:
        self.waiting.reviews.add({**LIST, "expires_minutes": 5})
        self.assertAlmostEqual(self.waiting._expire_timer.interval(), 301_000, delta=2000)
        with patch.object(reviews, "now_ms", lambda: now_ms() + 600_000):
            self.waiting._expire()
        self.assertEqual(self.waiting.reviews.waiting(), [])
        self.assertFalse(self.waiting._expire_timer.isActive())

    def test_what_is_read_on_the_screen_is_seen_at_once(self) -> None:
        self.away()
        self.board(messages=[{"id": "m1", "who": "manager", "text": "The list is ready.", "at": now_ms()}])
        self.assertEqual(self.sign[1:], (0, 1))
        self.back()
        self.assistant.show_reply("The list is ready.", {"message_id": "m1"}, True)
        qt.processEvents()
        QTest.qWait(20)
        self.assistant.small.hide()
        QTest.qWait(20)
        self.assertEqual(self.sign, (True, 0, 0))

if __name__ == "__main__":
    unittest.main()
