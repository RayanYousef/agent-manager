"""The review window: every look answers the same store, with the mouse and with the keyboard."""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMenu  # noqa: E402

import reviews  # noqa: E402
from assistant_board import clean_board  # noqa: E402
from review_parts import named  # noqa: E402
from review_window import DESK, LIST, LOOKS, ONE, OUTLINE, SUMMARY, ReviewWindow, Short  # noqa: E402
from reviews import ASK, OTHER, ReviewStore  # noqa: E402

qt = QApplication.instance() or QApplication([])
Y, N, D, O, E = 0x59, 0x4E, 0x44, 0x4F, 0x45
SHOP = {
    "from": {"name": "Claude Code", "place": "shop"}, "title": "Is this right?", "task": "Checkout", "after": "Then I build it.",
    "blocks": [{"type": "text", "text": "It is <b>fast</b> now."}, {"type": "table", "head": ["Page", "Now"], "rows": [["Front", "1.4 s"]]}],
    "items": [
        {"id": "tea", "text": "The shop sells tea.", "group": "Shop"}, {"id": "days", "text": "الطلبات بتتشحن يوم الاتنين.", "group": "Shop"},
        {"id": "guest", "kind": "choice", "text": "An account?", "group": "Pages", "options": [{"id": "no", "label": "No"}, {"id": "later", "label": "Later"}], "suggested": "later"},
        {"id": "line", "kind": "text", "text": "A last sentence?", "group": "Pages"}, {"id": "copy", "kind": "step", "text": "Copy the photos."},
    ],
}


def request(**changes) -> dict:
    return {**copy.deepcopy(SHOP), **changes}


def key(window, code: int, native: int = 0, more=Qt.NoModifier) -> None:
    to = window.focusWidget() if window.focusWidget() is not None else window
    QApplication.sendEvent(to, QKeyEvent(QEvent.KeyPress, code, more, 0, native, 0, chr(native).lower() if native and not more else ""))


class Case(unittest.TestCase):
    look = DESK

    def setUp(self) -> None:
        self.store = ReviewStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json")
        self.window = ReviewWindow(self.store, self.look)
        self.store.on_change = lambda _what, key: self.window.refresh_from_store(key)
        self.id = self.store.add(request())["id"]
        self.window.open(self.id, keyboard=True)
        self.addCleanup(self.window.hide)
        qt.processEvents()

    def in_each(self):
        for look in LOOKS:
            self.window.set_look(look)
            qt.processEvents()
            yield look

    def answers(self) -> dict:
        return self.store.get(self.id)["answers"]

    def words(self, inside=None) -> list[str]:
        qt.processEvents()  # Qt shows new labels a moment later
        return [label.text() for label in (inside or self.window).findChildren(QLabel) if label.isVisibleTo(self.window)]


class EveryLookTest(Case):
    def test_a_request_is_answered_and_sent_in_each_look(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"In {look}"))["id"]
            self.window.open(made, keyboard=True)
            self.window.go_to("tea")
            key(self.window, Qt.Key_Y, Y)
            self.window.go_to("days")
            key(self.window, Qt.Key_N, N)
            box = self.window._points()["days"].box
            box.insertPlainText("يوم الجمعة")
            self.window.go_to("guest")
            key(self.window, Qt.Key_2, 0x32)
            self.window.go_to("line")
            self.window._points()["line"].answer_box.insertPlainText("Thank you!")
            key(self.window, Qt.Key_Return, 0, Qt.ControlModifier)
            told = self.store.told(made)
            self.assertEqual((told["state"], told["not_answered"]), ("sent", []))
            self.assertEqual([(each["item"], each["answer"], each["details"]) for each in told["answers"]],
                             [("tea", "yes", ""), ("days", "no", "يوم الجمعة"), ("guest", "later", ""), ("line", "Thank you!", "")])
            self.assertIn("Claude Code has your answers", self.window.notice.findChild(QLabel).text())

    def test_changing_the_look_loses_nothing(self) -> None:
        self.window.go_to("guest")
        key(self.window, Qt.Key_1, 0x31)
        self.window.go_to("line")
        self.window._points()["line"].answer_box.insertPlainText("Typed a moment ago")
        for _look in self.in_each():
            self.window.go_to("line")
            self.assertEqual(self.answers()["line"]["answer"], "Typed a moment ago")
            self.assertEqual(self.window._points()["line"].answer_box.toPlainText(), "Typed a moment ago")
            self.window.go_to("guest")
            self.assertTrue(self.window._points()["guest"].buttons["no"].isChecked())

    def test_what_a_program_sends_is_only_text(self) -> None:
        for look in self.in_each():
            if look == ONE:
                self.window.go_to("#report")
            self.assertIn("It is <b>fast</b> now.", self.window.plan.reading.text)
            self.assertEqual({label.textFormat() for label in self.window.findChildren(QLabel) if "<b>" in label.text()} - {Qt.PlainText}, set())

    def test_the_arabic_keyboard_works_too(self) -> None:
        for _look in self.in_each():
            self.window.go_to("tea")
            before = self.answers().get("tea", {}).get("answer", "")
            key(self.window, 0x063A, Y)  # the key says ghain, and it stands where Y is
            self.assertNotEqual(self.answers().get("tea", {}).get("answer", ""), before)

    def test_a_point_that_is_changed_while_the_window_is_open(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"Changed in {look}"))["id"]
            self.window.open(made)
            self.store.answer(made, "tea", "yes")
            self.window.go_to("line")
            box = self.window._points()["line"].answer_box
            box.setFocus()
            box.insertPlainText("I am writing")
            body = request(title=f"Changed in {look}")
            body["items"][0]["text"] = "The shop sells coffee."
            self.store.change(made, body)
            self.assertEqual(self.answers(), {"line": {"answer": "I am writing", "by": "click"}})
            self.assertEqual(self.window.version, 2)
            self.window.go_to("tea")
            shown = " ".join(self.words())
            self.assertIn("Before: The shop sells tea.", shown)
            self.assertIn("Your earlier answer: Yes", shown)

    def test_send_does_nothing_when_a_point_changed_a_moment_before(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"Late in {look}"))["id"]
            self.window.open(made)
            self.store.answer(made, "tea", "yes")
            told, self.store.on_change = self.store.on_change, lambda *_: None  # the news of it is still on its way
            body = request(title=f"Late in {look}")
            body["items"][1]["text"] = "Friday."
            self.store.change(made, body)
            self.store.on_change = told
            self.window.foot.send.click()
            self.assertEqual(self.store.told(made)["state"], "waiting")
            self.assertIn("Nothing was sent yet.", self.words(self.window.notice))
            self.window._program_at = time.monotonic()  # a busy PC may have needed longer than that until here
            self.window.foot.send.click()
            self.assertEqual(self.store.told(made)["state"], "waiting", "it was on the screen for too short a time")
            self.window._program_at -= 1
            self.window.foot.send.click()
            self.assertEqual(self.store.told(made)["state"], "sent")

    def test_after_approve_notes_or_answers_the_button_that_closes_is_in_sight(self) -> None:
        text = "\n\n".join(f"Paragraph {at} of a long message." for at in range(80))
        plan = {"document": text, "blocks": [], "items": [], "plan": True}
        ways = {"approve": plan, "notes": plan, "answers": {"document": text, "blocks": []}}
        for full in (False, True):
            self.window.set_full(full)
            for look in self.in_each():
                for way, body in ways.items():
                    with self.subTest(full=full, look=look, way=way):
                        made = self.id = self.store.add(request(title=f"{way} {look} {full}", **body))["id"]
                        self.window.open(made)
                        self.window.resize(1200, 700)  # the screen of the tests is narrower than any real one
                        qt.processEvents()
                        for other in self.store.open():
                            if other["id"] != made:
                                self.store.withdraw(other["id"])
                        if way == "notes":
                            self.store.add_note(made, self.window.version, reviews.DELETE, **self.window.plan.reading.note_at(0, 9))
                        elif way == "answers":
                            self.store.answer(made, "tea", "yes")
                        area = self.window.doc or self.window._page_area
                        end = time.monotonic() + 2
                        while (area.verticalScrollBar().maximum() < 100 or (self.window.doc and self.window.doc._queue)) and time.monotonic() < end:
                            QTest.qWait(10)
                        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                        qt.processEvents()
                        self.assertGreater(area.verticalScrollBar().value(), 0)
                        (self.window.foot.approve if way == "approve" else self.window.foot.send).click()
                        qt.processEvents()
                        told, button = self.store.told(made), self.window.notice.button
                        self.assertEqual((told["state"], self.store.get(made).get("approved", False)), ("sent", way == "approve"))
                        self.assertEqual(button.text(), "Close")
                        self.assertEqual(button.visibleRegion().boundingRect().size(), button.size(), "all of it is seen")
                        self.assertTrue(self.window.isVisible(), "it does not close by itself")
                        button.click()
                        self.assertFalse(self.window.isVisible())

    def test_set_aside_is_one_click_and_can_be_undone_or_answered(self) -> None:
        for look in self.in_each():
            made = self.store.add(request(title=f"Away in {look}"))["id"]
            self.window.open(made)
            self.store.answer(made, "tea", "yes")
            foot = self.window.foot
            self.assertEqual([each.isHidden() for each in (foot.later, foot.aside, foot.put_back, foot.dismiss)], [False, False, True, False])
            foot.aside.click()
            self.assertEqual((self.store.told(made)["state"], self.window.current, self.window.isVisible()), ("set-aside", self.id, True), "the next one comes")
            self.assertIn(f"“Away in {look}” is set aside, at the bottom of the list.", self.words(self.window.urgent))
            self.window.urgent.button.click()
            self.assertEqual((self.store.told(made)["state"], self.window.current, self.window.urgent.isHidden()), ("waiting", made, True))
            self.window.foot.aside.click()
            self.window.open_request(made)
            foot = self.window.foot
            self.assertEqual([each.isHidden() for each in (foot.later, foot.aside, foot.put_back, foot.dismiss, foot.send)], [True, True, False, False, False])
            self.assertIn("You set this aside.", " ".join(self.words(self.window.notice)))
            self.window.foot.send.click()
            self.assertEqual((self.store.told(made)["state"], self.store.told(made)["answers"][0]["answer"]), ("sent", "yes"))

    def test_the_line_about_what_was_put_away_is_never_old_and_undo_goes_first(self) -> None:
        for look in self.in_each():
            made = self.store.add(request(title=f"Moved in {look}"))["id"]
            urgent = self.store.add(request(title=f"Urgent in {look}", now=True))["id"]
            self.window.open_request(made)
            self.window.foot.dismiss.click()
            self.window.open_request(self.id) if self.window.current != self.id else None
            self.window._gone = (made, "It is dismissed.")
            self.window.refresh()
            self.assertEqual(self.window.urgent.button.text(), "Undo", "the urgent one waits for these seconds")
            self.store.undismiss(made)
            self.window.refresh()
            self.assertEqual(self.window.urgent.button.text(), "Open")
            self.store.withdraw(urgent)
            self.window.refresh()
            self.assertTrue(self.window.urgent.isHidden(), "it was brought back elsewhere")
            self.store.withdraw(made)

    def test_a_renamed_session_has_its_new_name_in_every_sentence(self) -> None:
        self.store.requests[self.id].update({"from": {"name": "Untitled", "id": "s1"}, "session": {"id": "s1", "title": "Checkout"}})
        self.store.withdraw(self.id)
        self.window.refresh()
        self.assertIn("Checkout took this back. Nothing was sent.", self.words(self.window.notice))

    def test_dismiss_is_one_click_and_can_be_undone(self) -> None:
        for look in self.in_each():
            for put in (lambda: None, lambda: self.store.set_aside(made)):
                made = self.store.add(request(title=f"Gone in {look}"))["id"]
                put()
                self.window.open_request(made)
                self.window.go_to("line")
                self.window._points()["line"].answer_box.insertPlainText("Typed")
                self.window.foot.dismiss.click()
                self.assertEqual((self.window.current, made in [each["id"] for each in self.window._listed() + self.window._away()]), (self.id, False))
                self.assertIn(f"“Gone in {look}” is dismissed.", self.words(self.window.urgent))
                self.assertEqual(self.window.urgent.button.text(), "Undo")
                self.window.urgent.button.click()
                self.assertEqual((self.window.current, self.answers_of(made)["line"]["answer"], self.window.urgent.isHidden()), (made, "Typed", True))
                self.window.foot.dismiss.click()
                self.store.finish_dismissed(all_of_them=True)
                self.assertEqual((self.store.told(made)["state"], self.window.current, self.window.isVisible(), self.window.urgent.isHidden()), ("removed", self.id, True, True))

    def answers_of(self, made: str) -> dict:
        return self.store.get(made)["answers"]

    def test_the_last_one_dismissed_stays_with_undo_and_then_the_window_closes(self) -> None:
        for _look in self.in_each():
            self.window.foot.dismiss.click()
            shown = " ".join(self.words(self.window.notice))
            self.assertIn("You dismissed this.", shown)
            self.assertIn("Nobody gets a message. It is neither yes nor no.", shown)
            self.assertEqual([each.isHidden() for each in (self.window.foot.dismiss, self.window.foot.later, self.window.foot.send)], [True] * 3)
            self.window.notice.button.click()
            self.assertTrue(reviews.waits(self.store.get(self.id)) and self.window.notice.isHidden())
        self.window.foot.dismiss.click()
        self.store.finish_dismissed(all_of_them=True)
        self.assertFalse(self.window.isVisible())

    def test_who_asks_stands_on_every_request_and_follows_a_new_title(self) -> None:
        for look in self.in_each():
            asks = {"from": {"name": "Phantom"}, "session": {"id": look, "title": "🍵 The shop", "place": "shops"}}
            made = self.store.add(request(**asks, title=f"In {look}"))["id"]
            self.window.open(made)
            self.assertEqual((self.window.who.who, self.window.who.isVisibleTo(self.window)), (("shops", "🍵 The shop", "Phantom"), True))
            self.assertIn("Through Phantom", self.window.about.text())
            shown = [line.who.name for line in self.window.rail.cards[made].who] if self.window.rail is not None else [self.window.menu.currentText()]
            self.assertIn("🍵 The shop", " ".join(shown))
            self.assertIn("shops", self.window.rail.cards[made].accessibleName() if self.window.rail is not None else shown[0])
            board = {"version": 1, "name": "Phantom", "sessions": [{"id": look, "title": f"New in {look}", "place": "moved"}]}
            self.store.sessions_are(clean_board(board))
            self.assertEqual(self.window.who.who[:2], ("moved", f"New in {look}"))
            self.assertIn(f"New in {look}", self.window.rail.cards[made].accessibleName() if self.window.rail is not None else self.window.menu.currentText())

    def test_the_buttons_say_what_they_do(self) -> None:
        for _look in self.in_each():
            foot = self.window.foot
            self.assertEqual([words in made.toolTip() for made, words in ((foot.later, "comes up again"), (foot.aside, "without an answer"), (foot.dismiss, "neither yes nor no"))], [True] * 3)

    def later(self) -> None:
        """The button opens the choice of times; the first one is "when I am back"."""
        self.window.foot.later.click()
        menu = self.window.findChildren(QMenu)[-1]
        menu.actions()[0].trigger()
        menu.close()

    def test_later_closes_it_and_says_when_it_comes_again(self) -> None:
        for look in self.in_each():
            made = self.store.add(request(title=f"Later in {look}"))["id"]
            self.window.open(made)
            self.later()
            self.assertEqual((self.window.current, self.store.get(made)["later"]["back"], self.store.told(made)["state"]), (self.id, True, "waiting"))
            self.assertIn("comes up again when you are back, after ", " ".join(self.words(self.window.urgent)))
            self.window.open_request(made)
            self.assertIn("You left this for later.", self.words(self.window.notice))
            self.window.foot.put_back.click()
            self.assertTrue(reviews.waits(self.store.get(made)))
            self.store.withdraw(made)
            self.window.open_request(self.id)

    def test_the_last_one_put_away_closes_the_window(self) -> None:
        for work in (lambda: self.window.foot.aside.click(), self.later):
            self.window.open(self.id)
            work()
            self.assertEqual((self.window.isVisible(), self.window.open()), (False, False))
            self.store.put_back(self.id)

    def test_the_x_changes_nothing(self) -> None:
        self.window._since -= 60
        before = copy.deepcopy(self.store.get(self.id))
        self.window.close_button.click()
        self.assertEqual((self.window.isVisible(), self.store.get(self.id)), (False, before))

    def test_other_and_explain_are_answers_of_their_own(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"Other in {look}"))["id"]
            self.window.open(made)
            for item, answer in (("tea", OTHER), ("guest", OTHER)):
                self.window.go_to(item)
                done = self.window.foot.count.text()
                key(self.window, 0x0647, O)  # also with the Arabic keyboard
                point = self.window._points()[item]
                self.assertEqual(self.window.foot.count.text(), done, "it counts when there are words")
                self.assertTrue(point.box.hasFocus() or self.window.focusWidget() is point.box)
                self.window.focusWidget().insertPlainText("Only green")
                self.window.flush()
                self.assertNotEqual(self.window.foot.count.text(), done)
                self.assertFalse(self.window._go_on.isActive(), "it does not go on while the owner writes")
            self.window.go_to("days")
            self.window._points()["days"].buttons[ASK].click()
            self.assertEqual({item: draft["answer"] for item, draft in self.answers().items()}, {"tea": OTHER, "guest": OTHER, "days": ASK})
            self.window._points()["days"].buttons["yes"].click()
            self.assertEqual(self.answers()["days"]["answer"], "yes")
            self.window.go_to("tea")
            key(self.window, Qt.Key_O, O)
            self.assertEqual(self.answers()["tea"], {"by": "click", "details": "Only green"}, "again takes it back, and keeps the words")


class PlaceTest(Case):
    """The switch in the header and the full size: nothing is lost, and the owner stays where they are."""

    def long(self) -> str:
        items = [{"id": f"p{n}", "text": f"Point number {n}. " * (1 + n % 4), "group": f"Group {n // 9}"} for n in range(137)]
        return self.store.add({"from": "A", "title": "Long", "items": items})["id"]

    def all_rows(self) -> None:
        while self.window.doc is not None and self.window.doc._queue:
            qt.processEvents()
        qt.processEvents()

    def test_the_switch_shows_the_look_and_tells_which_one_was_picked(self) -> None:
        told = []
        self.window.on_look = told.append
        for look in (LIST, ONE, DESK):
            self.window.switch.buttons[look].click()
            chosen = [name for name, button in self.window.switch.buttons.items() if button.accessibleDescription() == "chosen"]
            self.assertEqual((self.window.look, chosen), (look, [look]))
        self.assertEqual(told, [LIST, ONE, DESK])
        self.window.switch.buttons[DESK].click()
        self.window.set_look(LIST)  # from the settings
        self.assertEqual(len(told), 3)

    def test_what_is_being_typed_goes_on_in_every_look_and_size(self) -> None:
        for item, name in (("line", "answer_box"), ("tea", "box")):
            self.window.go_to(item)
            point = self.window._points()[item]
            box = point.answer_box if name == "answer_box" else (point.show_details(focus=True), point.box)[1]
            box.setFocus()
            box.insertPlainText("half a sentence")
            cursor = box.textCursor()
            cursor.setPosition(4)
            box.setTextCursor(cursor)
            for change in (lambda: self.window.set_look(LIST), lambda: self.window.set_full(True), lambda: self.window.set_look(ONE),
                           lambda: self.window.set_full(False), lambda: self.window.set_look(DESK)):
                change()
                now = getattr(self.window._points()[item], name)
                self.assertIs(self.window.focusWidget(), now)
                self.assertEqual((now.toPlainText(), now.textCursor().position(), self.window.now_item), ("half a sentence", 4, item))

    def test_a_click_in_the_header_leaves_the_cursor_where_the_owner_writes(self) -> None:
        self.window.go_to("tea")
        QTest.mouseClick(self.window._points()["tea"].details_button, Qt.LeftButton)
        for button in (self.window.switch.buttons[LIST], self.window.full_button, self.window.switch.buttons[ONE], self.window.full_button, self.window.switch.buttons[DESK]):
            QTest.keyClicks(self.window.focusWidget(), "a")
            QTest.mouseClick(button, Qt.LeftButton)
            self.assertIs(self.window.focusWidget(), self.window._points()["tea"].box)
        self.assertEqual(self.answers()["tea"]["details"], "aaaaa")
        QTest.mouseClick(self.window._points()["days"], Qt.LeftButton)
        self.assertIs(self.window.focusWidget(), self.window, "a click elsewhere gives the keys back to the points")

    def test_a_change_that_is_drawn_by_the_switch_is_looked_at_before_it_counts(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.window.go_to("line")
        self.window._points()["line"].answer_box.setFocus()
        told, self.store.on_change = self.store.on_change, lambda *_: None
        body = request()
        next(item for item in body["items"] if item["id"] == "line")["text"] = "May I delete everything?"
        self.store.change(self.id, body)
        self.window.set_full(True)
        self.assertIs(self.window.focusWidget(), self.window, "the next letters were meant for the old question")
        self.window.send()
        self.assertEqual(self.store.told(self.id)["state"], "waiting")
        self.window.set_look(ONE)
        self.window.go_to("copy")
        body["items"] = [item for item in body["items"] if item["id"] != "copy"]
        self.store.change(self.id, body)
        self.window.set_full(False)
        self.assertIn(self.window.now_item, [page[0] for page in self.window._pages(self.store.get(self.id))])
        self.store.on_change = told

    def test_a_box_that_is_gone_gets_no_cursor_back(self) -> None:
        self.window.go_to("line")
        self.window._points()["line"].answer_box.setFocus()
        self.window.left_box = self.window._points()["line"].answer_box
        self.window.open_request(self.store.add(request(title="Another"))["id"])
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QTest.mouseClick(self.window.header, Qt.LeftButton)
        self.assertIs(self.window.focusWidget(), self.window)

    def test_a_request_that_is_gone_a_report_and_a_filter_of_nothing(self) -> None:
        self.store.answer(self.id, "tea", "no")
        self.window._filter("No")
        self.window.set_look(ONE)
        self.window.go_to(SUMMARY)
        body = request()
        body["items"] = body["items"][1:]
        self.store.change(self.id, body)
        self.window.set_look(DESK)
        self.assertFalse(self.window.doc.nothing.isHidden(), "it says that nothing fits")
        self.window.open(self.store.add(request(title="Long report", blocks=[{"type": "text", "text": "Words. " * 900}] * 3))["id"])
        qt.processEvents()
        self.window.doc.verticalScrollBar().setValue(20)
        self.assertEqual(self.window.doc.first_in_sight(), ("", 0))
        del self.store.requests[self.window.current]
        self.window.set_look(LIST)
        self.window.set_full(True)

    def test_a_long_list_stays_where_it_is_while_the_note_on_the_whole_is_written(self) -> None:
        self.window.open(self.long())
        self.all_rows()
        self.window.go_to("p75")
        self.window.strip.box.setFocus()
        self.window.set_look(LIST)
        self.window.set_look(DESK)
        self.all_rows()
        self.assertTrue(self.window.doc.in_sight(self.window.doc.rows["p75"]))
        self.assertIs(self.window.focusWidget(), self.window.strip.box)

    def test_a_comment_is_kept_too(self) -> None:
        self.window.strip.box.setFocus()
        self.window.strip.box.insertPlainText("All fine")
        for look in (ONE, LIST, DESK):
            self.window.set_look(look)
            box = self.window.strip.box
            self.assertEqual((self.window.focusWidget() is box, box.toPlainText()), (True, "All fine"))

    def test_the_place_in_a_long_list_stays_while_the_rows_above_are_made(self) -> None:
        made = self.long()
        self.window.open(made)
        self.all_rows()
        for change in (lambda: self.window.set_look(LIST), lambda: self.window.set_full(True), lambda: self.window.set_look(DESK), lambda: self.window.set_full(False)):
            self.window.go_to("p75")
            qt.processEvents()
            change()
            begun = len(self.window.doc.rows)
            first = self.window.doc.first_in_sight()
            self.assertLess(begun, 60, "only what is seen is made at once")
            self.assertTrue(self.window.doc.in_sight(self.window.doc.rows["p75"]))
            self.all_rows()
            self.assertEqual((len(self.window.doc.rows), self.window.doc.first_in_sight()), (137, first))
            tops = [self.window.doc._top_of(self.window.doc.rows[f"p{at}"]) for at in range(137)]
            self.assertEqual(tops, sorted(set(tops)), "each row in its place")
        self.window.go_to("p136")
        self.window.set_full(True)
        bar = self.window.doc.verticalScrollBar()
        self.assertGreater(bar.value(), 0)
        self.assertLessEqual(min(self.window.doc._top_of(row) for row in self.window.doc.rows.values()), bar.value(), "no empty room above")

    def test_the_filter_stays_also_over_one_at_a_time(self) -> None:
        self.store.answer(self.id, "tea", "no")
        self.window._filter("No")
        for look in (LIST, ONE, DESK):
            self.window.set_look(look)
        self.assertEqual((self.window.doc.filter, self.window.doc.order()), ("No", ["tea"]))
        self.assertTrue(self.window.doc.rows["days"].isHidden() if "days" in self.window.doc.rows else True)

    def test_full_size_and_back_with_the_button_the_keys_and_the_title_bar(self) -> None:
        told, before = [], self.window.geometry()
        self.window.on_full = told.append
        double = lambda: QApplication.sendEvent(self.window.header, QMouseEvent(QEvent.MouseButtonDblClick, QPointF(200, 20), QPointF(200, 20), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        for go in (self.window.full_button.click, lambda: key(self.window, Qt.Key_F11), double):
            go()
            self.assertTrue(self.window.full)
            self.assertGreaterEqual(self.window.width(), self.window.screen().availableGeometry().width())
            go()
            self.assertEqual((self.window.full, self.window.geometry()), (False, before))
        self.assertEqual(told, [True, False] * 3)

    def test_escape_leaves_the_full_size_first_also_while_typing(self) -> None:
        self.window.set_full(True)
        self.window.go_to("line")
        box = self.window._points()["line"].answer_box
        box.setFocus()
        box.insertPlainText("Thank you")
        QApplication.sendEvent(box, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertEqual((self.window.full, self.window.isVisible(), self.answers()["line"]["answer"]), (False, True, "Thank you"))
        QApplication.sendEvent(self.window, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier, "", True))
        self.assertTrue(self.window.isVisible(), "held down it is one press")

    def test_the_last_size_is_remembered_and_the_normal_place_is_not_touched(self) -> None:
        places = []
        self.window.on_place = places.append
        self.window.set_full(True)
        self.window._keep.stop()
        QTest.qWait(450)
        self.assertEqual(places, [])
        self.window.hide()
        self.window.open(self.id, small=True)
        self.assertFalse(self.window.full, "it opened by itself")
        self.window.hide()
        self.window.open(self.id)
        self.assertTrue(self.window.full)
        again = ReviewWindow(self.store, LIST, {}, full=True)
        again.open(self.id)
        self.assertTrue(again.full)
        again.hide()


class DeskTest(Case):
    def test_each_request_stands_with_its_own_questions_under_it(self) -> None:
        many = [{"id": f"p{n}", "text": f"Point {n}", "group": "First" if n < 5 else "Second"} for n in range(OUTLINE + 3)]
        other = self.store.add(request(title="A long one", blocks=[], items=many))["id"]
        plain = self.store.add(request(title="No groups", blocks=[], items=[{"id": f"p{n}", "text": f"Plain {n}"} for n in range(9)]))["id"]
        cards = self.window.rail.cards
        lines = lambda which: [(line.words.words, line.count.text()) for line, _kind, _items in cards[which].lines[which]]
        self.assertEqual([each[0] for each in lines(self.id)], ["The report", "1 step", "The shop sells tea.", "الطلبات بتتشحن يوم الاتنين.", "An account?", "A last sentence?"])
        self.assertEqual(lines(other), [("First", "0/5"), ("Second", "0/4")])
        self.assertEqual(lines(plain)[-1], ("and 4 more", "0/4"))
        QTest.mouseClick(cards[other].lines[other][1][0], Qt.LeftButton)
        self.assertEqual((self.window.current, self.window.now_item), (other, "p5"))

    def test_an_urgent_request_stands_first(self) -> None:
        now = self.store.add(request(title="Quick", now=True))["id"]
        self.assertEqual(list(self.window.rail.cards), [now, self.id])

    def test_after_sending_the_next_one_is_a_click_away(self) -> None:
        other = self.store.add(request(title="Next"))["id"]
        self.store.answer(self.id, "tea", "yes")
        self.window.foot.send.click()
        self.assertEqual(self.window.notice.button.text(), "Next request")
        self.window.notice.button.click()
        self.assertEqual(self.window.current, other)
        self.window.hide()
        self.window.open()
        self.assertNotIn(self.id, self.window.rail.cards, "a finished one is gone when the window opens again")

    def test_taken_back_and_expired_say_so(self) -> None:
        self.store.withdraw(self.id, "I found it myself.")
        self.assertIn("I found it myself.", self.words(self.window.notice))
        self.assertTrue(self.window.foot.send.isHidden())
        self.assertFalse(self.window._points()["tea"].buttons["yes"].isEnabled())

    def test_a_report_without_questions_is_only_read(self) -> None:
        made = self.store.add(request(title="Only a report", items=[]))["id"]
        self.window.open(made)
        self.assertEqual(self.window.foot.send.text(), "Done reading")
        self.window.foot.send.click()
        self.assertEqual((self.store.told(made)["state"], self.window.current), ("read", self.id), "read, and the next one comes")

    def test_a_report_that_was_open_is_read_when_it_is_left_or_closed(self) -> None:
        for number, leave in enumerate((self.window.hide, lambda: self.window.open_request(self.id), self.window.close_button.click)):
            made = self.store.add(request(title=f"Status {number}", items=[]))["id"]
            self.window.open(made)
            leave()
            self.assertEqual(self.store.told(made)["state"], "waiting", "nobody reads that fast")
            self.window.open(made)
            self.window._since -= 5
            leave()
            self.assertEqual(self.store.told(made)["state"], "read")
            self.window.open(self.id)

    def test_a_report_is_not_read_when_the_app_closes_or_when_it_has_just_changed(self) -> None:
        made = self.store.add(request(title="Status", items=[]))["id"]
        self.window.open(made)
        self.window._since -= 5
        self.store.change(made, request(title="A new status", items=[]))
        self.window.hide()
        self.assertEqual(self.store.told(made)["state"], "waiting")
        self.window.open(made)
        self.window._since -= 5
        self.window.quits = True
        self.window.hide()
        self.assertEqual(self.store.told(made)["state"], "waiting")

    def test_the_section_is_folded_and_its_cards_are_made_when_it_opens(self) -> None:
        old = [self.store.add(request(title=f"Old {number}"))["id"] for number in range(3)]
        for key in old:
            self.store.set_aside(key)
        rail = self.window.rail
        self.assertEqual((rail.fold.isHidden(), rail.fold.text(), list(rail.cards), rail.stay.isHidden()), (False, "Set aside  3", [self.id], True))
        self.assertEqual(self.window.waiting.text(), "1 waiting")
        rail.fold.click()
        self.assertEqual((set(rail.cards), rail.stay.isHidden()), ({self.id, *old}, False))
        self.assertIn("30 days", rail.stay.text())
        self.assertEqual((rail.cards[old[0]].lines[old[0]], rail.cards[old[0]].state.text()), ([], "Set aside"))
        self.window.set_look(LIST)
        names = [self.window.menu.itemText(at) for at in range(self.window.menu.count())]
        self.assertEqual((len(names), names[1], names[2][:12]), (5, "", "Set aside · "), "below a line")
        self.window.set_look(DESK)
        self.assertIn(old[0], self.window.rail.cards, "it stays open")
        self.window.rail.fold.click()
        self.assertEqual(list(self.window.rail.cards), [self.id])

    def test_a_long_section_is_made_in_parts(self) -> None:
        for number in range(45):
            made = self.store.add(request(title=f"Old {number}", **{"from": {"name": f"Program {number}"}}))["id"]
            self.store.set_aside(made)
        rail = self.window.rail
        rail.fold.click()
        self.assertEqual((len(rail.cards), rail.more.isHidden()), (41, False))
        rail.more.click()
        self.assertEqual((len(rail.cards), rail.more.isHidden()), (46, True))


class ListTest(Case):
    look = LIST

    def test_yes_to_a_group_undo_and_the_filter(self) -> None:
        shop = self.window.doc.sections[0]
        self.assertEqual((shop.rest.text(), shop.count.text()), ("Yes to these 2", "0 / 2"))
        shop.rest.click()
        self.assertEqual(sorted(self.answers()), ["days", "tea"])
        self.window.foot.undo.click()
        self.assertEqual(self.answers(), {})
        self.store.answer(self.id, "tea", "no")
        self.window._filter("No")
        self.assertEqual(self.window.doc.order(), ["tea"])
        self.window._filter("Open")
        self.assertEqual(self.window.doc.order(), ["days", "guest", "line"])

    def test_a_no_asks_what_is_right_and_enter_goes_on(self) -> None:
        self.window.go_to("tea")
        key(self.window, Qt.Key_N, N)
        row = self.window._points()["tea"]
        self.assertIn("What is right?", row.box.placeholderText())
        row.box.insertPlainText("Coffee")
        key(row.box, Qt.Key_Return)
        self.assertEqual(self.answers()["tea"], {"answer": "no", "by": "click", "details": "Coffee"})
        self.assertEqual(self.window.now_item, "days")

    def test_a_point_changed_under_the_hand_opens_no_box_and_breaks_nothing(self) -> None:
        for look in (ONE, DESK):
            self.window.set_look(look)
            for press in (OTHER, ASK, "no"):
                with self.subTest((look, press)):
                    made = self.id = self.store.add(request(title=f"Under the hand {look} {press}"))["id"]
                    self.window.open(made)
                    self.window.go_to("tea")
                    told, self.store.on_change = self.store.on_change, lambda *_: None  # the news of it is still on its way
                    body = request(title=f"Under the hand {look} {press}")
                    body["items"][0]["text"] = "Delete everything?"
                    self.store.change(made, body)
                    self.store.on_change = told
                    self.window._points()["tea"].buttons[press].click()
                    self.assertEqual((self.answers(), self.window._points()["tea"].box), ({}, None))
                    self.window._points()["tea"].buttons[press].click()
                    self.assertEqual((self.answers(), self.window._points()["tea"].box), ({}, None), "on the screen for too short a time")

    def test_what_was_said_is_marked_until_it_is_clicked(self) -> None:
        self.store.fill(self.id, {"answers": [{"item": "tea", "answer": "yes"}]})
        row = self.window._points()["tea"]
        self.assertFalse(row.chip.isHidden())
        self.store.answer(self.id, "tea", "no")
        self.assertTrue(row.chip.isHidden())

    def test_a_memory_list_of_140_points_opens_fast_and_answers_fast(self) -> None:
        items = [{"id": f"p{n}", "text": f"Point number {n} about how the shop works and what the owner likes.", "group": f"Group {n // 20}", "source": "a note"} for n in range(140)]
        made = self.store.add(request(title="Memory", blocks=[], items=items))["id"]
        for look, most in ((DESK, 0.9), (LIST, 0.9), (ONE, 0.9)):
            with self.subTest(look):
                self.window.hide()
                self.window.set_look(look)
                begun = time.perf_counter()
                self.window.open(made)
                qt.processEvents()
                self.assertLess(time.perf_counter() - begun, most)
                for _ in range(40):
                    qt.processEvents()
                self.window.go_to("p139")
                begun = time.perf_counter()
                key(self.window, Qt.Key_N, N)
                self.window._points()["p139"].box.insertPlainText("Not any more")
                self.window.flush()
                self.assertLess(time.perf_counter() - begun, 0.5)
                self.assertEqual(self.store.get(made)["answers"]["p139"], {"answer": "no", "by": "click", "details": "Not any more"})
                self.store.answer(made, "p139", "")
                self.store.details(made, "p139", "")


class LateNewsTest(Case):
    """As in the app: the window hears of a change only when its thread has time."""

    def setUp(self) -> None:
        super().setUp()
        self.store.on_change = lambda _what, key: QTimer.singleShot(0, self.window, lambda: self.window.refresh_from_store(key))

    def test_ctrl_enter_right_after_the_first_words_sends_them(self) -> None:
        for look in self.in_each():
            made = self.store.add(request(title=f"Words in {look}"))["id"]
            self.window.open(made)
            self.window.go_to("line")
            self.window._points()["line"].answer_box.insertPlainText("Thank you")
            self.window.send()
            told = self.store.told(made)
            self.assertEqual((told["state"], [each["answer"] for each in told.get("answers", [])]), ("sent", ["Thank you"]))

    def test_typing_does_not_become_an_answer_to_a_new_question(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"New question in {look}"))["id"]
            self.window.open(made)
            self.window.go_to("line")
            self.window._points()["line"].answer_box.insertPlainText("Thank you")
            body = request(title=f"New question in {look}")
            next(item for item in body["items"] if item["id"] == "line")["text"] = "May I delete everything?"
            self.store.change(made, body)
            qt.processEvents()
            self.assertEqual(self.answers(), {})
            self.window.go_to("line")
            self.assertIn("Your earlier answer: Thank you", " ".join(self.words()))

    def test_a_key_pressed_while_the_point_changes_is_no_answer_to_the_new_text(self) -> None:
        for look in self.in_each():
            made = self.id = self.store.add(request(title=f"Key in {look}"))["id"]
            self.window.open(made)
            self.window.go_to("tea")
            body = request(title=f"Key in {look}")
            body["items"][0]["text"] = "Delete everything?"
            self.store.change(made, body)
            key(self.window, Qt.Key_Y, 0x59)
            qt.processEvents()
            self.assertEqual((self.answers(), self.window.now_item), ({}, "tea"))
            self.window._program_at = time.monotonic()
            key(self.window, Qt.Key_Y, 0x59)
            self.assertEqual(self.answers(), {}, "it was on the screen for too short a time")
            self.window._program_at -= 1
            key(self.window, Qt.Key_Y, 0x59)
            self.assertEqual(self.answers()["tea"]["answer"], "yes")

    def test_typing_stops_when_the_question_itself_changes(self) -> None:
        self.window.go_to("line")
        box = self.window._points()["line"].answer_box
        box.setFocus()
        body = request()
        next(item for item in body["items"] if item["id"] == "line")["text"] = "May I delete everything?"
        self.store.change(self.id, body)
        qt.processEvents()
        self.assertFalse(self.window._points()["line"].answer_box.hasFocus())

    def test_a_late_fill_is_seen_before_it_is_sent(self) -> None:
        made = self.id
        self.store.answer(made, "tea", "yes")
        qt.processEvents()
        self.store.fill(made, {"answers": [{"item": "days", "answer": "yes"}]})
        self.window.send()
        self.assertEqual(self.store.told(made)["state"], "waiting")
        qt.processEvents()
        self.window._program_at -= 1
        self.window.send()
        self.assertEqual(self.store.told(made)["state"], "sent")


class SmallThingsTest(Case):
    def changed(self, title: str, item: str) -> str:
        made = self.store.add(request(title=title))["id"]
        self.store.answer(made, item, "yes")
        body = request(title=title)
        next(each for each in body["items"] if each["id"] == item)["text"] = "New text."
        self.store.change(made, body)
        return made

    def test_the_button_of_a_notice_belongs_to_the_open_request(self) -> None:
        one, two = self.changed("One", "tea"), self.changed("Two", "days")
        self.window.open(one)
        self.window.open_request(two)
        self.window.notice.button.click()
        self.assertEqual((self.window.current, self.window.now_item), (two, "days"))

    def test_details_can_still_be_read_after_sending(self) -> None:
        self.store.answer(self.id, "tea", "no")
        self.store.details(self.id, "tea", "It sells coffee")
        self.window.send()
        self.window.open_request(self.id)
        row = self.window._points()["tea"]
        self.assertEqual((row.box.toPlainText(), row.box.isReadOnly(), row.details_button.isEnabled()), ("It sells coffee", True, False))

    def test_enter_presses_the_button_the_tab_key_went_to(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.window.foot.send.setFocus(Qt.TabFocusReason)
        QApplication.sendEvent(self.window.foot.send, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
        self.assertEqual(self.store.told(self.id)["state"], "sent")

    def test_enter_held_down_is_one_press(self) -> None:
        self.store.set_aside(self.id)
        for again, waits in ((True, False), (True, False), (False, True)):
            QApplication.sendEvent(self.window.foot.put_back, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "", again))
            self.assertEqual(reviews.waits(self.store.get(self.id)), waits)

    def test_ctrl_tab_opens_the_next_request(self) -> None:
        other = self.store.add(request(title="Another"))["id"]
        QApplication.sendEvent(self.window, QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.ControlModifier))
        self.assertEqual(self.window.current, other)
        QApplication.sendEvent(self.window, QKeyEvent(QEvent.KeyPress, Qt.Key_Backtab, Qt.ControlModifier | Qt.ShiftModifier))
        self.assertEqual(self.window.current, self.id)

    def test_a_changed_report_is_pointed_out_until_it_was_seen(self) -> None:
        body = request(blocks=[{"type": "text", "text": "It costs 500."}])
        self.store.change(self.id, body)
        self.store.answer(self.id, "tea", "yes")
        body["blocks"][0]["text"] = "It costs 900."
        self.store.change(self.id, body)
        self.assertIn("changed the text around your answers", " ".join(self.words(self.window.notice)))
        self.window.notice.button.click()
        self.assertTrue(self.window.notice.isHidden())

    def test_a_filter_of_a_long_list_does_not_make_all_rows_at_once(self) -> None:
        made = self.store.add({"from": "A", "title": "Long", "items": [{"id": f"p{at}", "text": f"Point {at}"} for at in range(200)]})["id"]
        self.store.answer(made, "p150", "no")
        self.window.open(made)
        self.window._filter("No")
        self.assertLess(len(self.window.doc.rows), 100)
        self.assertEqual(self.window.doc.order(), ["p150"])
        self.assertGreater(self.window.doc.rows["p150"].height(), 20, "what fits is there at once")
        self.window._filter("All")
        self.window.go_to("p20")
        tops = [self.window.doc.rows[f"p{at}"].y() for at in range(21)]
        self.assertEqual(tops, sorted(set(tops)), "each row in its place")
        self.assertGreater(self.window.doc.rows["p150"].y(), tops[-1])
        self.window._filter("No")
        self.window.go_to("p150")
        self.assertFalse(self.window.doc.rows["p150"].isHidden())
        self.assertTrue(self.window.doc.rows["p0"].isHidden())
        self.window.hide()
        self.assertFalse(self.window.doc._later.isActive(), "a closed window makes no rows")

    def test_an_arabic_reason_begins_in_its_own_line(self) -> None:
        self.assertEqual((named("Why", "It is cheap"), named("Why", "ده أرخص كتير")), ("Why: It is cheap", "Why:\nده أرخص كتير"))


class OneTest(Case):
    look = ONE

    def test_an_answer_goes_on_to_the_next_point_and_the_summary_is_last(self) -> None:
        self.window.go_to("tea")
        self.window.big.buttons["yes"].click()
        for _ in range(100):  # a busy PC needs longer than the 220 ms
            if self.window.now_item != "tea":
                break
            QTest.qWait(50)
        self.assertEqual(self.window.now_item, "days")
        self.window.go_to(SUMMARY)
        self.assertTrue(any("The shop sells tea." == each.words for each in self.window._page_area.widget().findChildren(Short)))
        self.window.step(1)
        self.assertEqual(self.window.now_item, SUMMARY)

    def test_the_summary_follows_the_answers(self) -> None:
        self.window.go_to(SUMMARY)
        said = lambda: [each.words for each in self.window._page_area.widget().findChildren(Short) if each.words in ("Yes", "open")]
        before = said()
        self.window.foot.rest.click()
        self.assertGreater(said().count("Yes"), before.count("Yes"))
        self.window.foot.undo.click()
        self.assertEqual(said(), before)
        self.store.withdraw(self.id)
        self.assertTrue(self.window.strip.box.isReadOnly())


if __name__ == "__main__":
    unittest.main()
