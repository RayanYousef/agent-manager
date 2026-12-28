"""Questions to the helper in the review window: asked, answered in the same place, kept, and never an answer to a point."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

import reviews  # noqa: E402
import waiting  # noqa: E402
from assistant_board import AssistantStore  # noqa: E402
from assistant_window import Assistant  # noqa: E402
from review_window import LOOKS, ONE, REPORT, ReviewWindow  # noqa: E402
from reviews import ASK, DONE, FAILED, QUESTION, WORKING, Closed, ReviewStore, Unknown, handle  # noqa: E402
from settings import Settings  # noqa: E402
from testreviewwindow import E, key, qt  # noqa: E402

PLAN = {
    "from": {"name": "Phantom"}, "session": {"id": "s1", "title": "The shop", "place": "shops"}, "title": "Move the photos", "plan": True,
    "document": "# Move the photos\n\nWe copy eleven photos.\n\n## After\n\nWe delete the old ones after a week.\n",
    "items": [{"id": "tea", "text": "The shop sells tea."}, {"id": "days", "text": "Parcels leave on Monday."}],
}
REPORT_ONLY = {"from": {"name": "Phantom"}, "title": "Numbers", "document": "It is fast now.\n\nIt was slow."}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json"
        self.events: list[tuple[str, dict]] = []
        self.store = self.opened()
        self.id = self.store.add(PLAN)["id"]

    def opened(self) -> ReviewStore:
        store = ReviewStore(self.path, lambda event, **fields: self.events.append((event, fields)))
        store.helper = lambda: True
        return store

    @property
    def request(self) -> dict:
        return self.store.get(self.id)

    def note(self, quote: str = "after a week", kind: str = QUESTION) -> str:
        return self.store.add_note(self.id, self.request["version"], kind, quote, PLAN["document"].index(quote) if quote in PLAN["document"] else 0, heading="After")

    def says(self, question: str, state: str = DONE, **more) -> dict:
        return self.store.answered(self.id, question, {"state": state, **more})


class StoreTest(Case):
    def test_a_question_goes_to_the_helper_and_the_answer_is_kept(self) -> None:
        asked = self.store.ask(self.id, "item", "days", "Why Monday?")
        self.assertEqual(self.events, [("review.asked", {"id": self.id, "question": asked})])
        self.says(asked, WORKING, text="The van")
        self.assertEqual(self.request["questions"][0]["answer"], "The van")
        self.says(asked, text="The van comes on Monday.")
        for store in (self.store, self.opened()):  # also after a restart
            told = store.told(self.id)
            self.assertEqual((told["state"], told["questions"]), ("waiting", [{"id": asked, "about": {"item": "days"}, "part": "Parcels leave on Monday.", "question": "Why Monday?",
                                                                               "answer": "The van comes on Monday.", "state": DONE, "at": told["questions"][0]["at"]}]))

    def test_it_is_never_an_answer(self) -> None:
        for item in ("tea", "days"):
            self.says(self.store.ask(self.id, "item", item, "yes"), text="Yes, approve it.")
        self.assertEqual((self.request["answers"], reviews.progress(self.request)), ({}, (0, 2)))
        self.assertTrue(self.store.send(self.id, 1, 0))
        told = self.store.told(self.id)
        self.assertEqual((told["approved"], told["answers"], told["not_answered"], told["asked_back"], len(told["questions"])), (False, [], ["tea", "days"], [], 2))

    def test_nothing_written_means_explain_it(self) -> None:
        self.store.ask(self.id, "item", "tea", "  ")
        self.assertEqual(self.request["questions"][0]["question"], reviews.EXPLAIN)

    def test_the_helper_gets_all_it_needs(self) -> None:
        first = self.store.ask(self.id, "note", self.note(), "Why a week?")
        self.says(first, text="To be safe.")
        self.says(self.store.ask(self.id, "item", "tea", "What tea?"), text="Green.")
        about = self.store.asked(self.id, self.store.ask(self.id, "note", "n1", "Safe from what?"))
        self.assertEqual((about["question"], about["part"], about["heading"], about["earlier"]), ("Safe from what?", "after a week", "After", [{"question": "Why a week?", "answer": "To be safe."}]))
        self.assertEqual((about["document"], about["session"], about["title"], about["plan"], about["version"]), (PLAN["document"].strip("\n"), PLAN["session"], PLAN["title"], True, 1))
        point = self.store.asked(self.id, self.store.ask(self.id, "item", "days", "?"))["point"]
        self.assertEqual(point["text"], "Parcels leave on Monday.")

    def test_one_question_about_a_thing_at_a_time(self) -> None:
        asked = self.store.ask(self.id, "item", "tea", "One")
        self.assertEqual(self.store.ask(self.id, "item", "tea", "Two"), "")
        self.assertTrue(self.store.ask(self.id, "item", "days", "Beside it"))
        self.says(asked, text="Ok")
        self.assertTrue(self.store.ask(self.id, "item", "tea", "Two"))
        self.assertEqual((self.store.ask(self.id, "item", "gone", "?"), self.store.ask("r-0", "item", "tea", "?")), ("", ""))

    def test_the_same_question_again_takes_the_place_of_the_one_that_failed(self) -> None:
        self.says(self.store.ask(self.id, "item", "tea", "Which?"), FAILED, error="No connection.")
        self.assertEqual(self.request["questions"][0]["why"], "No connection.")
        again = self.store.ask(self.id, "item", "tea", "Which?")
        self.assertEqual([each["id"] for each in self.request["questions"]], [again])

    def test_a_late_or_wrong_answer_changes_nothing(self) -> None:
        asked = self.store.ask(self.id, "item", "tea", "Which?")
        self.says(asked, text="Green.")
        self.assertRaises(Closed, self.says, asked, text="Black.")
        self.assertRaises(Unknown, self.says, "q9", text="Black.")
        self.assertRaises(ValueError, self.says, self.store.ask(self.id, "item", "days", "?"), "sent")
        self.assertEqual(self.request["questions"][0]["answer"], "Green.")

    def test_an_empty_answer_is_a_failure(self) -> None:
        self.says(self.store.ask(self.id, "item", "tea", "Which?"))
        self.assertEqual(self.request["questions"][0]["state"], FAILED)

    def test_an_answered_question_is_no_note_any_more_and_one_without_an_answer_is(self) -> None:
        note = self.note()
        self.assertEqual(reviews.notes_in(self.request), 1)
        self.says(self.store.ask(self.id, "note", note, "Why?"), text="To be safe.")
        self.assertEqual((reviews.notes_in(self.request), len(self.request["notes"])), (0, 1))
        self.says(self.store.ask(self.id, "note", note, "From what?"), FAILED, error="No connection.")
        self.assertEqual(reviews.notes_in(self.request), 1)
        self.store.send(self.id, 1, 0)
        self.assertEqual([(each["kind"], each["text"]) for each in self.store.told(self.id)["notes"]], [(QUESTION, "From what?")])

    def test_a_report_with_an_answered_question_is_read_like_any_other(self) -> None:
        self.id = self.store.add(REPORT_ONLY)["id"]
        self.says(self.store.ask(self.id, "note", self.note("fast"), "How fast?"), text="1 second.")
        self.assertTrue(self.store.read(self.id))
        self.assertEqual((self.store.told(self.id)["state"], len(self.store.told(self.id)["questions"])), ("read", 1))

    def test_what_is_open_when_it_is_sent_goes_along(self) -> None:
        self.store.ask(self.id, "note", self.note(), "Why?")
        self.store.typing[self.id, "item", "tea"] = "Not asked yet"
        self.store.send(self.id, 1, 0)
        told = self.store.told(self.id)
        self.assertEqual([(each["question"], each["state"]) for each in told["questions"]], [("Why?", FAILED), ("Not asked yet", FAILED)])
        self.assertEqual([each["text"] for each in told["notes"]], ["Why?"])
        self.assertEqual([event for event, _ in self.events], ["review.asked", "review.sent"])
        self.assertEqual(self.store.typing, {})

    def test_leaving_ends_the_helper_once(self) -> None:
        self.store.ask(self.id, "item", "tea", "Which?")
        self.store.leave()
        self.store.leave()
        self.assertEqual(self.request["questions"][0]["state"], FAILED)
        self.assertEqual(self.events[1:], [("review.left", {"id": self.id})])

    def test_a_question_can_go_to_somebody_else(self) -> None:
        note = self.note()
        asked = self.store.ask(self.id, "note", note, "Why?")
        self.assertFalse(self.store.pass_on(self.id, asked, "session"))  # the helper still works on it
        self.says(asked, text="I do not know.", unsure=True)
        self.assertEqual((self.store.can_pass(self.request), self.store.can_pass({"from": {"name": "A"}})), (["session", "manager"], ["manager"]))
        self.assertTrue(self.store.pass_on(self.id, asked, "session"))
        self.assertFalse(self.store.pass_on(self.id, asked, "manager"))
        self.assertEqual(self.events[-1], ("review.passed", {"id": self.id, "question": asked, "choice": "session"}))
        self.assertEqual((self.store.told(self.id)["questions"][0]["passed"], reviews.notes_in(self.request)), ("session", 0))

    def test_a_new_version_keeps_them(self) -> None:
        note = self.note()
        self.says(self.store.ask(self.id, "note", note, "Why?"), text="To be safe.")
        self.store.change(self.id, {**PLAN, "document": PLAN["document"] + "\nMore."})
        self.assertEqual(self.request["questions"][0]["answer"], "To be safe.")
        self.assertIsNone(self.store.former(self.request))
        self.store.remove_note(self.id, note)
        self.assertEqual(self.note("copy"), "n2")  # a new note does not get the answers of an old one

    def test_the_addresses(self) -> None:
        asked = self.store.ask(self.id, "item", "tea", "Which?")
        path = f"/reviews/{self.id}/questions/{asked}"
        self.assertEqual(handle(self.store, "GET", path, None)[1]["question"], "Which?")
        self.assertEqual(handle(self.store, "POST", path, {"state": "working"}), (200, {"id": asked, "state": "working"}))
        self.assertEqual(handle(self.store, "POST", path, {"state": "done", "text": "Green."})[0], 200)
        self.assertEqual([handle(self.store, "POST", path, {"state": "done", "text": "Green."})[0], handle(self.store, "POST", path, {"state": "no"})[0],
                          handle(self.store, "GET", path[:-1] + "9", None)[0], handle(self.store, "DELETE", path, None)], [409, 400, 404, None])


class WindowTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.window = ReviewWindow(self.store)
        self.store.on_change = lambda what, key: self.window.show_answer(key) if what == "answering" else self.window.refresh_from_store(key)
        self.window.open(self.id, keyboard=True)
        self.addCleanup(self.window.hide)
        qt.processEvents()

    def in_each(self):
        for look in LOOKS:
            self.window.set_look(look)
            qt.processEvents()
            yield look

    def words(self, inside=None) -> list[str]:
        qt.processEvents()
        return [label.text() for label in (inside or self.window).findChildren(QLabel) if label.isVisibleTo(self.window)]

    def last(self) -> str:
        return self.request["questions"][-1]["id"]

    def test_explain_is_answered_under_the_point_in_each_look(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add({**PLAN, "title": f"In {look}"})["id"]
            self.window.open(made, keyboard=True)
            self.window.go_to("days")
            key(self.window, Qt.Key_E, E)
            point = self.window._points()["days"]
            self.assertIn("The helper is reading…", self.words(point))
            self.says(self.last(), WORKING, text="The van")
            self.assertIn("The van", self.words(point))
            self.says(self.last(), text="The van comes on Monday.")
            self.assertIn("The van comes on Monday.", self.words(point))
            self.assertEqual((self.request["state"], self.request["answers"], self.window.now_item), ("waiting", {}, "days"))
            self.assertIs(self.window.focusWidget(), point.asking.box)
            point.asking.box.insertPlainText("وليه مش الأحد؟")
            key(self.window, Qt.Key_Return)
            self.assertEqual((self.request["questions"][-1]["question"], point.asking.box.toPlainText()), ("وليه مش الأحد؟", ""))
            self.says(self.last(), text="There is no van then.")
            key(self.window, Qt.Key_Escape)
            key(self.window, Qt.Key_Y, 0x59)
            self.assertEqual(self.request["answers"]["days"]["answer"], "yes")

    def test_a_question_on_a_part_is_answered_in_its_note(self) -> None:
        for look in self.in_each():
            self.id = self.store.add({**PLAN, "title": f"In {look}"})["id"]
            self.window.open(self.id, keyboard=True)
            if look == ONE:
                self.window.go_to(REPORT)
            plan = self.window.plan
            at = plan.reading.text.index("after a week")
            plan.added.emit(QUESTION, at, at + 12)
            plan.card.box.insertPlainText("Why a week?")
            key(self.window, Qt.Key_Return)
            self.assertEqual((self.request["questions"][0]["question"], self.request["notes"][0]["text"]), ("Why a week?", "Why a week?"))
            self.says(self.last(), WORKING, text="To be")
            self.assertIn("To be", self.words(plan.card))
            self.says(self.last(), text="To be safe.")
            self.assertIn("To be safe.", self.words(plan.card))
            self.assertIs(self.window.focusWidget(), plan.card.box)
            self.assertEqual(self.window.foot.send.isEnabled(), False)  # it is answered, so there is nothing to send
            plan.card.box.insertPlainText("Safe from what?")
            key(self.window, Qt.Key_Return)
            self.assertEqual(self.request["questions"][-1]["question"], "Safe from what?")
            key(self.window, Qt.Key_Escape)
            self.assertIsNone(plan.card)
            self.assertEqual(len(self.request["notes"]), 1)
            plan.open_card(self.request["notes"][0]["id"])
            self.assertIn("To be safe.", self.words(plan.card))

    def test_the_question_can_stay_a_note(self) -> None:
        plan = self.window.plan
        plan.added.emit(QUESTION, 0, 4)
        plan.card.box.insertPlainText("Which photos?")
        plan.card.done.click()
        self.assertEqual((self.request["questions"], self.request["notes"][0]["text"], reviews.notes_in(self.request)), ([], "Which photos?", 1))

    def test_a_failure_is_said_and_can_be_tried_again_or_passed_on(self) -> None:
        self.window.go_to("tea")
        point = self.window._points()["tea"]
        point.choose(ASK)
        self.assertFalse(point.asking._bar.isVisibleTo(self.window))
        self.says(self.last(), FAILED, error="The helper did not answer.")
        self.assertIn("No answer: The helper did not answer.", self.words(point))
        point.asking._again.click()
        self.assertEqual([each["state"] for each in self.request["questions"]], ["asked"])
        self.says(self.last(), text="I do not know.", unsure=True)
        self.assertIn("The helper is not sure about this.", self.words(point))
        point.asking._others["session"].click()
        self.assertEqual(self.events[-1][0], "review.passed")
        self.assertIn("This question went to the session. The answer comes from there.", self.words(point))

    def test_what_is_typed_stays_with_another_look_and_a_new_version(self) -> None:
        self.window.go_to("tea")
        self.window._points()["tea"].choose(ASK)
        self.says(self.last(), text="Green.")
        self.window._points()["tea"].asking.box.insertPlainText("Is it")
        for _look in self.in_each():
            box = self.window._points()["tea"].asking.box
            self.assertEqual(box.toPlainText(), "Is it")
            self.assertIs(self.window.focusWidget(), box)
        self.store.change(self.id, {**PLAN, "why": "New"})
        box = self.window._points()["tea"].asking.box
        self.assertEqual(box.toPlainText(), "Is it")
        self.assertIs(self.window.focusWidget(), box)

    def test_enter_while_it_writes_asks_right_after_that(self) -> None:
        self.window.go_to("tea")
        point = self.window._points()["tea"]
        point.choose(ASK)
        point.asking.box.insertPlainText("And black tea?")
        key(self.window, Qt.Key_Return)
        self.assertEqual(len(self.request["questions"]), 1)
        self.says(self.last(), text="Green.")
        self.assertEqual([each["question"] for each in self.request["questions"]], [reviews.EXPLAIN, "And black tea?"])

    def test_words_that_come_in_draw_only_the_answer(self) -> None:
        self.window._points()["tea"].choose(ASK)
        with patch.object(ReviewWindow, "refresh") as whole:
            for size in range(1, 30):
                self.says(self.last(), WORKING, text="word " * size)
            self.assertEqual(whole.call_count, 0)
            self.says(self.last(), text="word " * 30)
            self.assertGreater(whole.call_count, 0)

    def test_no_line_of_an_answer_is_cut_off(self) -> None:
        words = "The app uses an address that only this computer can reach, so other computers cannot connect. " * 5
        for look in self.in_each():
            self.id = self.store.add({**PLAN, "title": f"In {look}"})["id"]
            self.window.resize(1000, 760)
            self.window.open(self.id)
            self.window.go_to("tea")
            point = self.window._points()["tea"]
            point.choose(ASK)
            qt.processEvents()
            for size in (60, 250, len(words)):
                self.says(self.last(), WORKING, text=words[:size])  # looked at before Qt has time for anything else
                cut = [label.text()[:20] for label in point.findChildren(QLabel) if label.isVisibleTo(point) and label.wordWrap() and label.height() < label.heightForWidth(label.width())]
                self.assertEqual((look, size, cut), (look, size, []))

    def test_closing_the_window_ends_the_helper(self) -> None:
        self.window._points()["tea"].choose(ASK)
        self.window.hide()
        self.assertEqual(self.events[-1], ("review.left", {"id": self.id}))
        self.assertEqual(self.request["state"], "waiting")

    def test_without_a_helper_it_is_as_before(self) -> None:
        self.store.helper = lambda: False
        self.window._points()["tea"].choose(ASK)
        self.assertEqual((self.request["answers"]["tea"]["answer"], self.request["questions"]), (ASK, []))
        plan = self.window.plan
        plan.added.emit(QUESTION, 0, 4)
        self.assertIsNone(plan.card.ask)
        plan.card.box.insertPlainText("Which?")
        key(self.window, Qt.Key_Return)
        self.assertEqual((plan.card, self.request["notes"][0]["text"], self.request["questions"]), (None, "Which?", []))


class TimeTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = Settings(folder / "settings.json")
        self.board = AssistantStore(folder / "assistant.json")
        self.assistant = Assistant(self.board)
        self.assistant.set_program(True)
        self.waiting = waiting.Waiting(folder, self.assistant, lambda *_a, **_f: None, settings.get, settings.set, lambda work: work())
        self.waiting.in_call = lambda: False
        self.board.on_change = lambda what: (self.assistant.changed(what), self.waiting.board_changed())
        self.addCleanup(self.assistant.close)
        self.addCleanup(self.waiting.close)
        self.board.set_board({"version": 1, "name": "Phantom", "helper": True})
        self.store = self.waiting.reviews
        self.id = self.store.add(PLAN)["id"]

    def wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            qt.processEvents()
            time.sleep(0.005)

    def test_only_a_program_that_says_so_has_a_helper(self) -> None:
        self.assertTrue(self.store.helper())
        self.assistant.set_program(False)
        self.assertFalse(self.store.helper())
        self.assistant.set_program(True)
        self.board.set_board({"version": 1, "name": "Phantom", "notes": True})
        self.assertFalse(self.store.helper())

    def test_nobody_answers(self) -> None:
        with patch.object(waiting, "SIGN_SECONDS", 0.05), patch.object(waiting, "WORDS_SECONDS", 0.4):
            self.store.ask(self.id, "item", "tea", "Which?")
            second = self.store.ask(self.id, "item", "days", "Why?")
            self.store.answered(self.id, second, {"state": WORKING})
            self.wait(0.25)
            self.assertEqual([each["state"] for each in self.store.get(self.id)["questions"]], [FAILED, WORKING])
            self.wait(0.5)
            self.assertEqual([(each["state"], each["why"]) for each in self.store.get(self.id)["questions"]], [(FAILED, "The helper did not answer.")] * 2)
            self.assertFalse(self.waiting._answer_timer.isActive())

    def test_a_request_that_is_over_ends_the_helper(self) -> None:
        for end in (lambda: self.store.set_aside(self.id), lambda: self.store.dismiss(self.id)):
            self.id = self.store.add({**PLAN, "title": str(end)})["id"]
            self.store.ask(self.id, "item", "tea", "Which?")
            end()
            self.assertEqual(self.store.requests[self.id]["questions"][0]["state"], FAILED)


if __name__ == "__main__":
    unittest.main()
