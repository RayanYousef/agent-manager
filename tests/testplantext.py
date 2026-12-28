"""A plan to read, and the notes on it: places in the text, what a program gets, and what became of a note."""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea  # noqa: E402

import reviews  # noqa: E402
from plan_text import CHANGED, GONE, SAME, PlanText, Reading, became, split, units, words_of  # noqa: E402
from review_window import DESK, LIST, LOOKS, ONE, ReviewWindow  # noqa: E402
from reviews import ReviewStore, clean_request  # noqa: E402

qt = QApplication.instance() or QApplication([])
C, R, D, A, V, X = 0x43, 0x52, 0x44, 0x41, 0x56, 0x58
TEXT = """# Move the photos 😀

The front page loads *eleven* photos. That costs two seconds.

## Steps

1. Copy every photo.
2. Make three sizes.
3. Delete the old copies after a week.

| Page | Now |
| --- | --- |
| Front | 1.4 s |

الطلبات بتتشحن يوم الاتنين والخميس.

```python
def pay(order):

    return card(order)
```

The shop stays open."""
PLAN = {"from": {"name": "Claude Code"}, "title": "The photos", "document": TEXT, "plan": True}


def plan(**changes) -> dict:
    return {**copy.deepcopy(PLAN), **changes}


def key(window, code: int, native: int = 0, more=Qt.NoModifier) -> None:
    to = window.focusWidget() if window.focusWidget() is not None else window
    QApplication.sendEvent(to, QKeyEvent(QEvent.KeyPress, code, more, 0, native, 0, ""))


class TextTest(unittest.TestCase):
    def test_a_part_never_ends_inside_a_list_a_table_or_code(self) -> None:
        long = "\n\n".join(["Words. " * 120, "- one\n\n- two\n\n  more of two", "```\na\n\n# no heading\n\nb\n```", "| a | b |\n| --- | --- |\n| 1 | 2 |", "The end."] * 3)
        parts = split(long)
        self.assertGreater(len(parts), 3)
        self.assertEqual("\n".join(parts), long)
        for part in parts:
            self.assertEqual(part.count("```") % 2, 0)
            self.assertEqual("- one" in part, "more of two" in part)

    def test_every_place_is_the_place_qt_means_also_after_an_emoji(self) -> None:
        read = Reading(plan())
        for part in read.parts:
            self.assertEqual(part.document.characterCount() - 1, part.letters)
        start = read.text.index("eleven")
        part = read.parts[read.part_at(start)]
        self.assertEqual(part.cursor(start, start + 6).selectedText(), "eleven")
        self.assertEqual(words_of(units("a 😀 b")[2:4]), "😀")

    def test_nothing_in_it_is_run_or_loaded(self) -> None:
        read = Reading({"document": "<script>alert(1)</script> <b>x</b> ![a cat](file:///C:/secret.png) [here](https://example.com)"})
        self.assertEqual(read.text, "<script>alert(1)</script> <b>x</b> [Picture: a cat] here")

    def test_blocks_are_shown_letter_by_letter(self) -> None:
        blocks = [{"type": "heading", "text": "# Head"}, {"type": "text", "text": "1. *no* list | `x`\nsecond"}, {"type": "list", "items": ["- dash", "<i>"]},
                  {"type": "table", "rows": [["a|b", "c"]]}, {"type": "table", "head": ["H"], "rows": [["x", "y"]]}, {"type": "warning", "text": "Careful!"}]
        text = Reading(clean_request({"from": "x", "title": "t", "blocks": blocks})).text
        for words in ("# Head", "1. *no* list | `x`\nsecond", "- dash\n<i>", "a|b\nc", "H\n\nx\ny", "Careful!"):
            self.assertIn(words, text)

    def test_a_program_gets_the_exact_words_and_where_they_stand(self) -> None:
        read = Reading({"document": "# One\n\nTea is good.\n\n## Two\n\nTea is cheap. We sell tea and Tea."})
        start = read.text.index("Tea", 20)
        self.assertEqual(read.note_at(start, start + 3), {"quote": "Tea", "start": start, "nth": 1, "of": 3, "around": "Tea is cheap. We sell tea and Tea.", "heading": "Two"})
        whole = read.text.index("Tea is good.")
        self.assertNotIn("around", read.note_at(whole, whole + 12))

    def test_a_long_paragraph_around_a_note_is_cut_beside_it(self) -> None:
        read = Reading({"document": "word " * 200 + "HERE " + "word " * 200})
        start = read.text.index("HERE")
        around = read.note_at(start, start + 4)["around"]
        self.assertTrue(len(around) < 170 and "HERE" in around and around[0] == around[-1] == "…")

    def test_a_note_is_found_again_in_a_changed_text(self) -> None:
        read = Reading(plan())
        start = read.text.index("two seconds")
        note = read.note_at(start, start + 11)
        self.assertEqual(read.find(note), (start, start + 11))
        moved = Reading(plan(document="A new first line.\n\n" + TEXT))
        found = moved.find(note)
        self.assertEqual(moved.text[found[0]:found[1]], "two seconds")
        self.assertIsNone(Reading(plan(document=TEXT.replace("two seconds", "much time"))).find(note))

    def test_one_short_word_elsewhere_is_not_the_same_part(self) -> None:
        note = Reading({"document": "It is red."}).note_at(6, 9)
        self.assertIsNone(Reading({"document": "Bored. The red one and the red two."}).find(note))

    def test_a_note_never_jumps_to_a_part_the_owner_did_not_mean(self) -> None:
        def moved(before: str, words: str, now: str, nth: int = 0):
            read, new = Reading({"document": before}), Reading({"document": now})
            note = read.note_at(read.places(words)[nth], read.places(words)[nth] + len(words))
            found = new.find(note)
            return None if found is None else (new.text[found[0]:found[1]], new.note_at(*found).get("heading"))

        self.assertIsNone(moved("It is red.", "red", "It is blue. Bored."), "inside another word")
        prices = "## Pricing\n\nCost is $10.\n\n## Shipping\n\nFee is $5."
        self.assertIsNone(moved(prices, "$10", prices.replace("$10", "free").replace("$5", "$10")), "another section")
        twice = "## One\n\nCopy all the files first.\n\n## Two\n\nThen copy all the files again."
        self.assertIsNone(moved(twice.replace("Copy", "copy"), "copy all the files", twice.replace("Copy", "copy").replace("Then copy all the files again.", "Rest."), 1), "the other copy")
        redis = "## Step 1\n\nUse Redis for caching."
        self.assertEqual(moved(redis, "Use Redis", "New.\n\n" + redis + "\n\n## Step 2\n\nUse Redis for queues."), ("Use Redis", "Step 1"))
        self.assertEqual(moved("# A\n\nالطلبات بتتشحن يوم الاتنين.", "يوم الاتنين", "# A\n\nجديد.\n\nالطلبات بتتشحن يوم الاتنين."), ("يوم الاتنين", "A"))

    def test_the_same_letters_that_overlap_are_counted(self) -> None:
        read = Reading({"document": "ababab"})
        note = read.note_at(2, 5)
        self.assertEqual((note["nth"], note["of"]), (1, 2))

    def test_code_inside_a_line_begins_no_code_block(self) -> None:
        text = "```foo``` is code in a line.\n\n" + "Some words here.\n\n" * 200 + "```\na\n\nb\n```\n\nEnd."
        parts = split(text)
        self.assertGreater(len(parts), 3)
        self.assertTrue(any("```\na\n\nb\n```" in part for part in parts))

    def test_a_link_finds_its_place_in_another_part(self) -> None:
        read = Reading({"document": "Read the [API spec][api] first.\n\n" + "Some words here.\n\n" * 100 + "[api]: https://example.com/api"})
        self.assertGreater(len(read.parts), 1)
        self.assertTrue(read.text.startswith("Read the API spec first."))
        self.assertNotIn("example.com", read.text)

    def test_lines_inside_a_paragraph_and_spaces_at_its_beginning(self) -> None:
        blocks = lambda last: {"blocks": [{"type": "text", "text": f"Line one\nLine two {last}"}, {"type": "text", "text": "    x = (1)\n\ty"}]}
        before, now = Reading(blocks("old")), Reading(blocks("new"))
        self.assertIn("    x = (1)\n    y", before.text)
        note = {"id": "n1", "kind": "comment", **before.note_at(0, len("Line one\nLine two"))}
        self.assertEqual((note["quote"], became(before, now, [note])[0][1]), ("Line one\nLine two", CHANGED))
        self.assertEqual([words for _at, words, _level in Reading({"document": "ten\u00a0euros"}).paragraphs()], ["ten euros"], "as in the text itself")

    def test_what_became_of_a_note_from_an_older_text_and_far_down_a_list(self) -> None:
        first = Reading({"document": "Tea is good.\n\nWe sell coffee."})
        note = {"id": "n1", "kind": "comment", **first.note_at(first.text.index("coffee"), first.text.index("coffee") + 6)}
        second, third = ("Something new stands here now.\n\n" + words for words in ("Tea is good.\n\nWe sell coffee.", "Tea is good.\n\nWe sell juice."))
        self.assertEqual(became(Reading({"document": second}), Reading({"document": third}), [note])[0][1:3], (CHANGED, "We sell juice."))
        items = lambda more: "\n".join(f"- item{n} colour{n} {more}" for n in range(80))
        before = Reading({"document": items("old")})
        at = before.text.index("item65")
        found = became(before, Reading({"document": items("new")}), [{"id": "n1", "kind": "comment", **before.note_at(at, at + 19)}])
        self.assertEqual(found[0][1:3], (CHANGED, "item65 colour65 new"))

    def test_what_became_of_each_note(self) -> None:
        read = Reading(plan())
        note = lambda words, kind="comment": {"id": words[:5], "kind": kind, **read.note_at(read.text.index(words), read.text.index(words) + len(words))}
        notes = [note("after a week"), note("Make three sizes."), note("eleven"), note("1.4 s"), note("The shop stays open.", "delete")]
        now = Reading(plan(document=TEXT.replace("after a week", "after a month").replace("2. Make three sizes.\n3.", "2.").replace("1.4 s", "0.6 s").replace("\n\nThe shop stays open.", "")))
        found = became(read, now, notes)
        self.assertEqual([(state, words) for _note, state, words, _at in found],
                         [(CHANGED, "Delete the old copies after a month."), (GONE, ""), (SAME, ""), (CHANGED, "0.6 s"), (GONE, "")])
        self.assertTrue(now.text.startswith("Delete", found[0][3]))

    def test_what_became_of_a_note_when_everything_changed(self) -> None:
        note = {"id": "n1", "kind": "comment", **Reading({"document": "Tea."}).note_at(0, 3)}
        self.assertEqual(became(Reading({"document": "Tea."}), Reading({"document": "Something else entirely.\n\nAnd more."}), [note])[0][1], GONE)


class SelectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.widget = PlanText({"document": "\n\n".join([TEXT] * 6)})
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.resize(600, 400)
        self.area.setWidget(self.widget)
        self.area.show()
        self.addCleanup(self.area.hide)
        qt.processEvents()

    def mouse(self, kind: QEvent.Type, at: QPointF, held=Qt.LeftButton) -> None:
        QApplication.sendEvent(self.widget, QMouseEvent(kind, at, self.widget.mapToGlobal(at), Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton, held, Qt.NoModifier))

    def spot(self, words: str, end: bool = False) -> QPointF:
        at = self.widget.reading.text.index(words) + (len(words) if end else 0)
        line = self.widget.line_at(at)
        return QPointF(line.x() + 0.5, line.center().y())

    def test_the_mouse_selects_the_words_under_it(self) -> None:
        chosen = []
        self.widget.chosen.connect(lambda start, end: chosen.append(self.widget.reading.text[start:end]))
        for words in ("two seconds", "Make three sizes.", "1.4 s"):
            self.mouse(QEvent.MouseButtonPress, self.spot(words))
            self.mouse(QEvent.MouseMove, self.spot(words, end=True))
            self.mouse(QEvent.MouseButtonRelease, self.spot(words, end=True), Qt.NoButton)
        self.assertEqual(chosen, ["two seconds", "Make three sizes.", "1.4 s"])

    def test_a_double_click_takes_a_word_and_a_third_the_paragraph(self) -> None:
        at = self.spot("seconds") + QPointF(8, 0)
        self.mouse(QEvent.MouseButtonPress, at)
        self.mouse(QEvent.MouseButtonRelease, at, Qt.NoButton)
        self.mouse(QEvent.MouseButtonDblClick, at)
        start, end = self.widget.selection
        self.assertEqual(self.widget.reading.text[start:end], "seconds")
        self.mouse(QEvent.MouseButtonPress, at)
        start, end = self.widget.selection
        self.assertEqual(self.widget.reading.text[start:end], "The front page loads eleven photos. That costs two seconds.")

    def test_the_text_in_sight_stays_when_the_width_changes(self) -> None:
        self.widget.go_to(self.widget.reading.text.rindex("The shop"), 50)
        before = self.widget.place()
        self.area.resize(900, 400)
        qt.processEvents()
        after = self.widget.place()
        self.assertEqual(self.widget.reading.part_at(before[0]), self.widget.reading.part_at(after[0]))

    def test_a_long_text_is_there_at_once_and_a_hidden_one_does_nothing(self) -> None:
        long = PlanText({"document": "\n\n".join([TEXT] * 60)})
        self.area.takeWidget()
        self.area.setWidget(long)
        qt.processEvents()
        laid = sum(1 for part in long.reading.parts if part.laid)
        self.assertLess(laid, len(long.reading.parts))
        self.area.hide()
        self.assertFalse(long._soon.isActive() or long._roll.isActive())
        self.area.show()
        for _again in range(2000):
            qt.processEvents()
            if not long._soon.isActive():
                break
            time.sleep(0.002)
        self.assertTrue(all(part.laid for part in long.reading.parts))


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json"
        self.store = ReviewStore(self.path)
        self.id = self.store.add(plan())["id"]

    def note(self, kind: str = "comment", words: str = "two seconds") -> str:
        read = Reading(self.store.get(self.id))
        start = read.text.index(words)
        return self.store.add_note(self.id, self.store.get(self.id)["version"], kind, **read.note_at(start, start + len(words)))

    def test_what_is_refused(self) -> None:
        for changes, words in ((plan(document="x" * 300_001), "more than"), (plan(blocks=[{"type": "text", "text": "a"}]), "only one"), (plan(document=5), "must be a text"),
                               ({"from": "x", "title": "t", "items": [{"id": "a", "text": "b"}], "plan": True}, "needs a document"), (plan(document="  \n "), "is empty")):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                clean_request(changes)

    def test_notes_go_back_together_and_approve_nothing(self) -> None:
        one, two = self.note("approve"), self.note("delete", "Make three sizes.")
        self.store.write_note(self.id, one, "ignored words are kept too")
        self.assertEqual((one, two), ("n1", "n2"))
        self.assertNotIn("notes", self.store.told(self.id), "nothing is told before Send")
        self.assertTrue(self.store.send(self.id, 1, 0))
        told = self.store.told(self.id)
        self.assertEqual((told["approved"], [(note["kind"], note["quote"], note["where"]["heading"]) for note in told["notes"]]),
                         (False, [("approve", "two seconds", "Move the photos 😀"), ("delete", "Make three sizes.", "Steps")]))
        self.assertEqual((self.store.listed()["requests"][0]["notes"], self.store.listed()["requests"][0]["approved"]), (2, False))

    def test_only_the_button_approves(self) -> None:
        self.store.send(self.id, 1, 0, approve=True)
        self.assertTrue(ReviewStore(self.path).told(self.id)["approved"])
        report = self.store.add(plan(plan=False, title="A report"))["id"]
        self.store.send(report, 1, 0, approve=True)
        self.assertNotIn("approved", self.store.told(report), "there was nothing to approve")

    def test_notes_survive_a_restart_with_half_typed_words(self) -> None:
        self.store.write_note(self.id, self.note(), "half a sent")
        self.store = ReviewStore(self.path)
        self.assertEqual([(note["text"], note["quote"]) for note in self.store.get(self.id)["notes"]], [("half a sent", "two seconds")])
        self.assertEqual(self.note(), "n2")
        self.store.remove_note(self.id, "n1")
        self.assertEqual([note["id"] for note in self.store.get(self.id)["notes"]], ["n2"])

    def test_a_note_on_an_older_text_is_refused_and_a_change_keeps_the_others(self) -> None:
        self.note()
        self.store.change(self.id, plan(document=TEXT.replace("two seconds", "one second")))
        self.assertEqual(self.store.add_note(self.id, 1, "comment", quote="x", start=0), "")
        before, notes, _whole = self.store.former(self.store.get(self.id))
        self.assertEqual((before["document"] == TEXT, [note["id"] for note in notes], self.store.get(self.id)["around"]), (True, ["n1"], 2))
        self.store = ReviewStore(self.path)
        self.assertEqual(self.store.former(self.store.get(self.id))[0]["document"], TEXT)

    def test_a_plan_that_was_seen_and_changed_says_so_without_any_note(self) -> None:
        self.store.change(self.id, plan(document="Never seen."))
        self.assertEqual(self.store.get(self.id)["around"], 0)
        self.store.saw(self.id, 2)
        self.store = ReviewStore(self.path)
        self.store.change(self.id, plan(document="Something else."))
        self.assertEqual(self.store.get(self.id)["around"], 3)

    def test_notes_stay_when_a_program_takes_the_text_away(self) -> None:
        note = self.note()
        self.store.change(self.id, plan(document=None, plan=False, items=[{"id": "a", "text": "Yes?"}]))
        self.store.write_note(self.id, note, "typed a moment ago")
        self.store.send(self.id, 2, 0)
        self.assertEqual([told["text"] for told in self.store.told(self.id)["notes"]], ["typed a moment ago"])

    def test_a_note_on_a_report_that_was_read_can_be_sent(self) -> None:
        self.id = self.store.add(plan(plan=False, title="A report"))["id"]
        self.store.read(self.id)
        self.note()
        self.assertEqual((self.store.told(self.id)["state"], self.store.send(self.id, 1, 0), len(self.store.told(self.id)["notes"])), ("waiting", True, 1))

    def test_the_newest_words_are_read_when_the_app_was_killed_while_it_saved(self) -> None:
        self.store.write_note(self.id, self.note(), "newest")
        os.replace(self.path, self.path.with_suffix(".new"))
        self.assertEqual(ReviewStore(self.path).get(self.id)["notes"][0]["text"], "newest")

    def test_a_new_request_can_follow_the_one_before(self) -> None:
        self.note()
        self.store.send(self.id, 1, 0)
        after = self.store.get(self.store.add(plan(title="Again", follows=self.id, replies=[{"note": "n1", "text": "Measured."}]))["id"])
        self.assertEqual((self.store.former(after)[0]["id"], after["replies"]), (self.id, [{"note": "n1", "text": "Measured."}]))
        alone = self.store.get(self.store.add(plan(title="Alone", follows="r-none"))["id"])
        self.assertIsNone(self.store.former(alone))

    def test_a_note_on_the_whole_goes_alone_or_with_the_others_and_never_approves(self) -> None:
        self.store.comment(self.id, "Shorter, please.\nأقصر من كده")
        self.assertNotIn("general_note", self.store.told(self.id), "nothing is told before Send")
        self.store = ReviewStore(self.path)
        self.note()
        self.store.send(self.id, 1, 0)
        told = self.store.told(self.id)
        self.assertEqual((told["approved"], told["comment"], len(told["notes"])), (False, "Shorter, please.\nأقصر من كده", 1))
        self.assertEqual(told["general_note"], {"id": "whole", "about": "the whole document", "text": told["comment"]})
        self.assertEqual(self.store.listed()["requests"][0]["notes"], 2)

    def test_a_note_on_the_whole_makes_a_read_report_wait_again(self) -> None:
        self.id = self.store.add(plan(plan=False, title="A report"))["id"]
        self.store.read(self.id)
        self.assertTrue(self.store.comment(self.id, "Good, but long"))
        self.assertEqual(self.store.told(self.id)["state"], "waiting")
        self.assertFalse(self.store.read(self.id), "there is something to send")
        self.store.comment(self.id, " ")
        self.assertTrue(self.store.read(self.id))

    def test_a_new_version_knows_the_note_on_the_whole_of_the_text_before(self) -> None:
        self.store.comment(self.id, "Too long")
        self.store.change(self.id, plan(document="Short."))
        self.store.comment(self.id, "Too short now")
        self.store = ReviewStore(self.path)
        before, notes, whole = self.store.former(self.store.get(self.id))
        self.assertEqual((before["document"], notes, whole), (TEXT, [], "Too long"))
        self.store.comment(self.id, "")
        self.assertEqual(self.store.former(self.store.get(self.id))[2], "", "it was taken back")
        self.store.comment(self.id, "Too short now")
        self.store.send(self.id, 2, 0)
        after = self.store.get(self.store.add(plan(title="Again", follows=self.id))["id"])
        self.assertEqual(self.store.former(after)[1:], ([], "Too short now"))

    def test_a_plan_or_a_report_with_notes_is_not_only_read(self) -> None:
        self.assertFalse(self.store.read(self.id), "a plan waits for an answer")
        report = self.store.add(plan(plan=False, title="A report"))["id"]
        self.id = report
        self.note()
        self.assertFalse(self.store.read(report))
        self.store.remove_note(report, "n1")
        self.assertTrue(self.store.read(report))

    def test_notes_go_with_what_is_set_aside_and_nothing_changes_after_send(self) -> None:
        self.note()
        self.store.set_aside(self.id)
        self.assertEqual(len(self.store.get(self.id)["notes"]), 1)
        self.store.send(self.id, 1, 0)
        self.assertEqual((self.note(), self.store.write_note(self.id, "n1", "late"), self.store.remove_note(self.id, "n1")), ("", False, False))

    def test_a_damaged_note_costs_only_its_request(self) -> None:
        with self.assertRaises(Exception):
            ReviewStore._note({"id": "n1", "kind": "nonsense", "quote": "x", "start": 0, "version": 1})


class WindowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ReviewStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json")
        self.window = ReviewWindow(self.store, DESK)
        self.store.on_change = lambda _what, key: self.window.refresh_from_store(key)
        self.id = self.store.add(plan())["id"]
        self.window.open(self.id, keyboard=True)
        self.addCleanup(self.window.hide)
        qt.processEvents()

    def each(self):
        for look in LOOKS:
            for full in (False, True):
                self.window.set_look(look)
                self.window.set_full(full)
                qt.processEvents()
                yield f"{look} {full}"
        self.window.set_full(False)

    def select(self, words: str) -> None:
        text = self.window.plan
        start = text.reading.text.index(words)
        text.select(start, start + len(words))
        text.chosen.emit(start, start + len(words))

    @property
    def notes(self) -> list[dict]:
        return self.store.get(self.id)["notes"]

    def test_a_note_with_the_keys_in_every_look_and_size(self) -> None:
        for number, name in enumerate(self.each()):
            with self.subTest(name):
                self.select("two seconds")
                self.assertFalse(self.window.plan.bar.isHidden())
                key(self.window, 0, C)
                self.assertTrue(self.window.plan.bar.isHidden())
                QTest.keyClicks(self.window.focusWidget(), f"Why {number}?")
                key(self.window, Qt.Key_Return)
                self.assertEqual((self.notes[-1]["text"], self.notes[-1]["quote"], self.window.plan.card), (f"Why {number}?", "two seconds", None))
        self.assertEqual(len(self.notes), 6)

    def test_every_kind_has_its_key_and_the_ones_without_words_no_box(self) -> None:
        for native, kind in ((C, "comment"), (R, "replace"), (D, "delete"), (A, "question"), (V, "approve"), (X, "reject")):
            self.select("eleven")
            key(self.window, 0, native)
            self.assertEqual((self.notes[-1]["kind"], self.window.plan.card is not None), (kind, kind in reviews.WRITTEN))
            self.window.plan.escape()
        self.window._program_at = 0
        self.window.send()
        self.assertFalse(self.store.told(self.id)["approved"], "six notes, and none of them approves")

    def test_the_letters_mean_nothing_without_a_selection(self) -> None:
        for native in (C, R, D, A, V, X):
            key(self.window, 0, native)
        self.assertEqual(self.notes, [])

    def test_half_typed_words_go_on_in_every_look_and_size(self) -> None:
        self.select("two seconds")
        key(self.window, 0, C)
        written = ""
        for number, name in enumerate(self.each()):
            with self.subTest(name):
                QTest.keyClicks(self.window.focusWidget(), str(number))
                written += str(number)
                self.window.flush()
                self.assertEqual((self.notes[0]["text"], self.window.plan.card.box.toPlainText()), (written, written))

    def test_closing_keeps_the_words_and_escape_takes_back_only_an_empty_note(self) -> None:
        self.select("two seconds")
        key(self.window, 0, C)
        QTest.keyClicks(self.window.focusWidget(), "half")
        self.window.hide()
        self.assertEqual(self.notes[0]["text"], "half")
        self.window.open(self.id, keyboard=True)
        self.window._to_note("n1")
        key(self.window, Qt.Key_Escape)
        self.assertEqual((len(self.notes), self.window.isVisible()), (1, True))
        self.select("eleven")
        key(self.window, 0, C)
        key(self.window, Qt.Key_Escape)
        self.assertEqual((len(self.notes), self.window.isVisible()), (1, True))

    def test_a_note_opened_again_at_once_has_the_newest_words(self) -> None:
        self.store.on_change = lambda _what, _key: None  # in the app the window hears of a change a moment later
        self.select("two seconds")
        key(self.window, 0, C)
        for more, open_again in (("a", lambda: self.window._to_note("n1")), ("b", lambda: self.window.plan.pressed.emit("n1"))):
            QTest.keyClicks(self.window.focusWidget(), more)
            open_again()
        self.assertEqual((self.window.plan.card.box.toPlainText(), self.notes[0]["text"]), ("ab", "ab"))

    def test_escape_closes_the_bar_before_the_window(self) -> None:
        self.select("eleven")
        key(self.window, Qt.Key_Escape)
        self.assertEqual((self.window.plan.bar.isHidden(), self.window.isVisible()), (True, True))
        key(self.window, Qt.Key_Escape)
        self.assertFalse(self.window.isVisible())

    def test_the_buttons_say_what_goes_out_and_only_one_of_them_approves(self) -> None:
        foot = self.window.foot
        self.assertEqual((foot.approve.text(), foot.approve.isHidden(), foot.send.isEnabled()), ("Approve", False, False))
        self.select("eleven")
        key(self.window, 0, D)
        self.assertEqual((foot.approve.text(), foot.send.text(), foot.send.isEnabled()), ("Approve with 1 note", "Send 1 note", True))
        key(self.window, Qt.Key_Return, 0, Qt.ControlModifier)
        self.assertEqual((self.store.told(self.id)["state"], self.store.told(self.id)["approved"]), ("sent", False))
        self.assertIn("The plan is not approved. Claude Code has your notes.", [label.text() for label in self.window.notice.findChildren(QLabel)])
        self.assertTrue(self.window.foot.approve.isHidden())

    def test_approving_sends_the_notes_along(self) -> None:
        self.select("eleven")
        key(self.window, 0, D)
        self.window.foot.approve.click()
        told = self.store.told(self.id)
        self.assertEqual((told["approved"], len(told["notes"])), (True, 1))

    def test_a_plan_that_changed_a_moment_ago_is_not_approved(self) -> None:
        self.store.change(self.id, plan(document=TEXT + "\n\nAnd I delete everything."))
        self.window.foot.approve.click()
        self.assertEqual(self.store.told(self.id)["state"], "waiting")

    def test_a_plan_that_changed_is_approved_only_after_a_look(self) -> None:
        for number, name in enumerate(self.each()):
            with self.subTest(name):
                self.id = self.store.add(plan(title=name, document=TEXT + "\n\nMore words.\n" * 60, items=[{"id": "p1", "text": "Yes?"}]))["id"]
                self.window.open_request(self.id)
                qt.processEvents()
                if self.window.look == ONE:
                    self.window.go_to("p1")
                self.store.change(self.id, plan(title=name, document="Delete it all.\n\n" + TEXT + "\n\nMore words.\n" * 60, items=[{"id": "p1", "text": "Yes?"}]))
                self.window._program_at = 0
                if self.window.doc is not None:
                    self.window.doc.verticalScrollBar().setValue(500)
                self.assertEqual(self.window.foot.approve.text(), "The plan changed: look first")
                self.window.foot.approve.click()
                qt.processEvents()
                self.assertEqual((self.store.told(self.id)["state"], self.window.foot.approve.text()), ("waiting", "The plan changed: look first"))
                self.assertTrue(self.window.plan is not None and not self.window.notice.isHidden())
                if self.window.doc is not None:
                    self.assertEqual(self.window.doc.verticalScrollBar().value(), 0)
                self.window.notice.button.click()
                self.assertEqual(self.window.foot.approve.text(), "Approve")
                self.window.foot.approve.click()
                self.assertTrue(self.store.told(self.id)["approved"])

    def test_typing_on_and_on_is_kept_too(self) -> None:
        self.select("two seconds")
        key(self.window, 0, C)
        end = time.monotonic() + 1.8
        while time.monotonic() < end:
            QTest.keyClicks(self.window.focusWidget(), "a")
            QTest.qWait(40)
        self.assertGreater(len(self.notes[0]["text"]), 5)

    def test_escape_in_full_size_ends_a_note_as_in_the_normal_one(self) -> None:
        self.window.set_full(True)
        self.select("eleven")
        key(self.window, 0, C)
        key(self.window, Qt.Key_Escape)
        self.assertEqual((self.notes, self.window.full), ([], True))
        self.select("eleven")
        key(self.window, 0, C)
        QTest.keyClicks(self.window.focusWidget(), "why")
        key(self.window, Qt.Key_Escape)
        self.assertEqual((self.notes[0]["text"], self.window.full, self.window.plan.card), ("why", True, None))

    def test_the_keys_of_the_bar_end_when_the_owner_goes_to_a_point(self) -> None:
        self.id = self.store.add(plan(title="Both", items=[{"id": "p1", "text": "Yes?"}]))["id"]
        self.window.open_request(self.id)
        self.select("eleven")
        self.window._points()["p1"].picked.emit("p1")
        key(self.window, 0, D)
        self.assertEqual((self.notes, self.window.plan.bar.isHidden()), ([], True))

    def test_the_bar_and_the_card_are_whole_on_a_short_text_and_a_narrow_window(self) -> None:
        self.id = self.store.add(plan(title="Short", document="Only one line."))["id"]
        self.window.open_request(self.id)
        for wide in (1000, self.window.minimumWidth()):
            self.window.resize(wide, 620)
            qt.processEvents()
            text = self.window.plan
            before = text.height()
            self.select("Only one line.")
            self.assertTrue(text.rect().contains(text.bar.geometry()), (wide, text.rect(), text.bar.geometry()))
            key(self.window, 0, C)
            QTest.qWait(20)
            self.assertTrue(text.rect().contains(text.card.geometry()), (wide, text.rect(), text.card.geometry()))
            area = self.window.doc.viewport()
            box = text.card.box
            self.assertTrue(area.rect().contains(QRect(box.mapTo(area, QPoint(0, 0)), box.size())))
            key(self.window, Qt.Key_Escape)
            self.assertEqual(text.height(), before)

    def test_a_click_beside_the_words_closes_a_note(self) -> None:
        self.select("The shop stays open.")
        key(self.window, 0, D)
        text, pressed = self.window.plan, []
        text.pressed.connect(pressed.append)
        line = text.line_at(text.marks[0].end)
        for x in (line.x() - 4, line.x() + 200):
            for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
                at = QPointF(x, line.center().y())
                QApplication.sendEvent(text, QMouseEvent(kind, at, text.mapToGlobal(at), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(pressed, ["n1", ""])

    def test_typing_in_one_of_many_notes_makes_no_list_again(self) -> None:
        for words in ("eleven", "two seconds"):
            self.select(words)
            key(self.window, 0, D)
        strip = self.window.strip
        strip.open(True)
        lines = dict(strip._lines)
        self.store.write_note(self.id, "n2", "new words")
        self.assertEqual({name: strip._lines[name] is line for name, line in lines.items()}, {"n1": True, "n2": True})
        self.assertIn("new words", [label.text() for label in strip.findChildren(QLabel)])

    def test_a_change_while_a_note_is_written_keeps_the_words(self) -> None:
        for look in (DESK, ONE):
            with self.subTest(look):
                self.window.set_look(look)
                self.select("two seconds")
                key(self.window, 0, C)
                QTest.keyClicks(self.window.focusWidget(), "kept")
                self.store.change(self.id, plan(document="New.\n\n" + TEXT, why=look))
                self.assertEqual(self.window.plan.card.box.toPlainText(), "kept")
                note = self.window.plan.card.note["id"]
                self.store.change(self.id, plan(document=TEXT.replace("two seconds", "little"), why=look))
                self.assertIsNone(self.window.plan.card)
                self.assertIn(note, self.window.plan.gone)
                self.assertEqual(next(each["text"] for each in self.notes if each["id"] == note), "kept")
                self.store.change(self.id, plan())

    def test_the_list_of_notes_goes_to_the_part_and_removes(self) -> None:
        for name in self.each():
            with self.subTest(name):
                self.select("The shop stays open.")
                key(self.window, 0, D)
                strip = self.window.strip
                self.assertFalse(strip.fold.isHidden())
                strip.open(True)
                self.assertGreater(strip._area.height(), 20)
                strip.picked.emit(self.notes[-1]["id"])
                self.assertEqual(self.window.plan.card.note["id"], self.notes[-1]["id"])
                strip.removed.emit(self.notes[-1]["id"])
                self.assertEqual((self.notes, strip.fold.isHidden(), self.window.plan.card), ([], True, None))

    def test_a_new_version_says_what_became_of_the_notes(self) -> None:
        self.select("after a week")
        key(self.window, 0, C)
        QTest.keyClicks(self.window.focusWidget(), "Too early")
        self.window.send()
        made = self.store.add(plan(title="Again", follows=self.id, document=TEXT.replace("after a week", "after a month"), replies=[{"note": "n1", "text": "You are right."}]))["id"]
        for name in self.each():
            with self.subTest(name):
                self.window.open_request(made)
                qt.processEvents()
                shown = [label.text() for label in self.window.findChildren(QLabel)]
                for words in ("What became of your 1 note", "You wrote: Too early", "Now: Delete the old copies after a month.", "Answer: You are right."):
                    self.assertIn(words, shown)

    def test_a_note_on_the_whole_in_every_look_and_size_alone_and_with_others(self) -> None:
        long = "\n\n".join([TEXT] * 6)
        for name in self.each():
            for others in (False, True):
                for approve in (False, True):
                    with self.subTest(name, others=others, approve=approve):
                        self.id = self.store.add(plan(title=f"{name} {others} {approve}", document=long))["id"]
                        self.window.open_request(self.id)
                        self.window.resize(1200, 760)
                        qt.processEvents()
                        if others:
                            self.select("two seconds")
                            key(self.window, 0, D)
                        area = self.window.doc or self.window._page_area
                        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                        qt.processEvents()
                        box = self.window.strip.box
                        self.assertEqual((box.toPlainText(), box.visibleRegion().boundingRect().size()), ("", box.size()), "always in sight, and empty for this one")
                        box.setFocus()
                        QTest.keyClicks(box, "S")
                        self.assertTrue(self.window.foot.send.isEnabled(), "from the first letter")
                        QTest.keyClicks(box, "horter")
                        key(self.window, Qt.Key_Return, 0, Qt.ShiftModifier)
                        box.insertPlainText("خليها أقصر")
                        blocks = [box.document().findBlockByNumber(at).textDirection() for at in (0, 1)]
                        self.assertEqual(blocks, [Qt.LeftToRight, Qt.RightToLeft])
                        key(self.window, Qt.Key_Return)
                        self.assertFalse(box.hasFocus())
                        words = "2 notes" if others else "1 note"
                        self.assertEqual((self.window.foot.send.text(), self.window.foot.approve.text()), (f"Send {words}", f"Approve with {words}"))
                        self.window._program_at = 0
                        (self.window.foot.approve if approve else self.window.foot.send).click()
                        told = self.store.told(self.id)
                        self.assertEqual((told["state"], told["approved"], told["general_note"]["text"], len(told["notes"])), ("sent", approve, "Shorter\nخليها أقصر", int(others)))
                        self.assertTrue(box.isReadOnly() and not box.isHidden())

    def test_the_words_on_the_whole_never_go_to_another_request(self) -> None:
        other = self.store.add(plan(title="Another"))["id"]
        box = self.window.strip.box
        box.setFocus()
        QTest.keyClicks(box, "For the first")
        self.window.open_request(other)  # with the cursor still in the box
        self.assertEqual(self.window.strip.box.toPlainText(), "")
        QTest.keyClicks(self.window.strip.box, "Second")
        self.window.open_request(self.id)
        self.assertEqual((self.window.strip.box.toPlainText(), self.store.get(self.id)["comment"], self.store.get(other)["comment"]), ("For the first", "For the first", "Second"))
        self.store.change(self.id, plan(document="Changed while they write."))
        self.window.strip.box.setFocus()
        QTest.keyClicks(self.window.strip.box, "!")
        self.window.hide()
        self.assertIn("!", self.store.get(self.id)["comment"])

    def test_a_new_version_answers_the_note_on_the_whole(self) -> None:
        self.store.comment(self.id, "Too long")
        self.store.change(self.id, plan(document="Shorter."))
        shown = lambda: [label.text() for label in self.window.findChildren(QLabel)]
        self.assertIn("Not sent yet. It goes along when you send.", shown())
        self.window._program_at = 0
        self.window.send()
        for replies, words in (([], "No answer to it came with this version."), ([{"note": "whole", "text": "Half as long now."}], "Answer: Half as long now.")):
            made = self.store.add(plan(title=f"Again {len(replies)}", document="Short.", follows=self.id, replies=replies))["id"]
            for name in self.each():
                with self.subTest(name, words=words):
                    self.window.open_request(made)
                    for each in ("What became of your 1 note", "On the whole document", "You wrote: Too long", words):
                        self.assertIn(each, shown())

    def test_a_report_with_a_note_needs_send_and_one_without_is_only_read(self) -> None:
        report = self.id = self.store.add(plan(plan=False, title="A report"))["id"]
        self.window.open_request(report)
        self.assertEqual((self.window.foot.send.text(), self.window.foot.approve.isHidden()), ("Done reading", True))
        self.select("eleven")
        key(self.window, 0, V)
        self.window._since -= 60
        self.window.hide()
        self.assertEqual(self.store.told(report)["state"], "waiting", "the note was not sent yet")

    def test_the_card_of_a_note_is_closed_and_locked_after_send(self) -> None:
        self.select("eleven")
        key(self.window, 0, C)
        self.window.send()
        self.assertIsNone(self.window.plan.card)
        self.window.plan.pressed.emit("n1")
        self.assertTrue(self.window.plan.card.box.isReadOnly() and self.window.plan.card.remove.isHidden())
        self.select("photos")
        self.assertTrue(self.window.plan.bar.isHidden())


if __name__ == "__main__":
    unittest.main()
