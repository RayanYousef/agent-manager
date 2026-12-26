"""Arabic and English together: every paragraph has its own direction, and nothing hidden goes into copied text."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QTextDocument  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QTextEdit  # noqa: E402

import testwindow  # noqa: E402
from testassistantwindow import app, board, question  # noqa: E402

from assistant_board import AssistantStore  # noqa: E402
from assistant_window import Assistant, mark, words  # noqa: E402
from directions import Text, apart, follow_typing, has_arabic, in_paragraphs, on_button, right_to_left  # noqa: E402

SHOWN = "In Arabic: «بكرة الساعة تسعة ونص عندي ميتنج مع فريق AcmeLabs، وبعد كده عايز أراجع تلات sessions في الـ Harness.»"
ARABIC = "بكرة الساعة تسعة ونص عندي ميتنج مع الفريق."
ENGLISH = "Tomorrow at 9:30 I have a meeting with the team."
ENGLISH_FIRST = "AcmeLabs عندها ميتنج بكرة الساعة 9:30 مع Sam."
QUOTE = "The owner said «بكرة الساعة تسعة» and then opened the Harness."
MARKS = set("\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
RIGHT, LEFT = Qt.RightToLeft, Qt.LeftToRight


def drawn(label: Text) -> list[tuple[str, Qt.LayoutDirection]]:
    """The paragraphs Qt makes of what the label holds, with the direction of each."""
    document = QTextDocument()
    document.setHtml(super(Text, label).text())
    block, found = document.begin(), []
    while block.isValid():
        found.append((block.text(), block.textDirection()))
        block = block.next()
    return found


class RuleTest(unittest.TestCase):
    def test_most_words_decide_not_the_first_letter(self) -> None:
        for text, right in ((SHOWN, True), (ARABIC, True), (ENGLISH_FIRST, True), (ENGLISH, False), (QUOTE, False), ("", False),
                            ("9:30", False), ("اسمه AcmeLabs", True), ("AcmeLabs ممتاز", False)):
            self.assertEqual(right_to_left(text), right, text)

    def test_a_long_address_counts_as_one_word(self) -> None:
        self.assertTrue(right_to_left("افتح الملف https://example.com/a/very/long/address/in/latin/letters.html"))

    def test_a_reply_in_one_line_gets_a_line_for_each_language(self) -> None:
        one = f"{ENGLISH} {SHOWN} Read them from the window."
        made = in_paragraphs(one)
        self.assertEqual(made.split("\n"), [ENGLISH, SHOWN, "Read them from the window."])
        self.assertEqual(len(made), len(one))  # the voice counts letters
        self.assertEqual(in_paragraphs(f"{ENGLISH} {ENGLISH}"), f"{ENGLISH} {ENGLISH}")
        self.assertNotIn("\n", in_paragraphs(f"{ARABIC} OK. {ARABIC}"))

    def test_a_growing_reply_keeps_its_beginning(self) -> None:
        pieces, before = [ENGLISH, "تمام.", ARABIC, "OK.", QUOTE, ENGLISH_FIRST], ""
        for count in range(1, len(pieces) + 1):
            now = in_paragraphs(" ".join(pieces[:count]))
            self.assertTrue(now.startswith(before))
            before = now

    def test_facts_and_buttons_only_change_with_arabic(self) -> None:
        self.assertEqual(apart(["You", "Sidebar", "22:01"], " · "), "You · Sidebar · 22:01")
        self.assertEqual(apart(["You", "مهمة", "22:01"], " · "), "You · \u2068مهمة\u2069 · 22:01")
        self.assertEqual(on_button("Yes, do it"), "Yes, do it")
        self.assertEqual(on_button("تمام"), "\u2067تمام\u2069")


class LabelTest(unittest.TestCase):
    def test_each_paragraph_has_its_own_direction(self) -> None:
        label = words(f"{ENGLISH}\n\n{SHOWN}\n{QUOTE}\n{ENGLISH_FIRST}", "text", select=True)
        self.assertEqual(drawn(label), [(ENGLISH, LEFT), ("", LEFT), (SHOWN, RIGHT), (QUOTE, LEFT), (ENGLISH_FIRST, RIGHT)])

    def test_english_is_drawn_by_the_plain_label_as_before(self) -> None:
        label = words("a <b>bold</b> & plain", "text")
        self.assertEqual(label.textFormat(), Qt.PlainText)
        label.setText(ARABIC)
        self.assertEqual(label.textFormat(), Qt.RichText)
        label.setText(ENGLISH)
        self.assertEqual((label.textFormat(), super(Text, label).text()), (Qt.PlainText, ENGLISH))

    def test_nothing_is_read_as_markup(self) -> None:
        text = f"<b>x</b> &amp;  two spaces {ARABIC}"
        self.assertEqual(drawn(words(text, "text"))[0][0], text)

    def test_copied_text_is_the_text(self) -> None:
        text = f"{ENGLISH}\n\n{SHOWN}"
        label = words(text, "text", select=True)
        label.resize(300, 300)
        label.show()
        label.setSelection(0, len(text))
        self.assertEqual(label.selectedText().replace("\u2029", "\n"), text)
        label.setFocus()
        app.clipboard().clear()
        QTest.keyClick(label, Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(app.clipboard().text(), text)
        self.assertFalse(MARKS & set(app.clipboard().text()))
        label.close()

    def test_the_spoken_sentence_is_marked_in_the_right_place(self) -> None:
        label = words(f"{ENGLISH}\n{ENGLISH_FIRST}\n{ARABIC}", "text", select=True)
        mark(label, ENGLISH_FIRST, 0)
        self.assertEqual(label.selectedText(), ENGLISH_FIRST)
        mark(label, "", 0)
        self.assertFalse(label.hasSelectedText())


class TypingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.box = QTextEdit()
        self.box.setAcceptRichText(False)
        follow_typing(self.box)

    def directions(self) -> list[Qt.LayoutDirection]:
        document = self.box.document()
        return [document.findBlockByNumber(number).textDirection() for number in range(document.blockCount())]

    def test_each_paragraph_and_changes(self) -> None:
        self.box.setPlainText(f"{ENGLISH_FIRST}\n{ENGLISH}\n{ARABIC}")
        self.assertEqual(self.directions(), [RIGHT, LEFT, RIGHT])
        self.assertEqual(self.box.toPlainText(), f"{ENGLISH_FIRST}\n{ENGLISH}\n{ARABIC}")
        self.box.setPlainText(ENGLISH)
        self.assertEqual(self.directions(), [LEFT])

    def test_undo_and_redo_still_work(self) -> None:
        cursor = self.box.textCursor()
        cursor.insertText("AcmeLabs ")
        self.assertEqual(self.directions(), [LEFT])
        cursor.insertText("عندها ميتنج")
        self.assertEqual(self.directions(), [RIGHT])
        whole = self.box.toPlainText()
        self.box.undo()  # the direction
        self.box.undo()  # the letters
        self.assertNotEqual(self.box.toPlainText(), whole)
        self.box.redo()
        self.box.redo()
        self.assertEqual((self.box.toPlainText(), self.directions()), (whole, [RIGHT]))


class EverywhereTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = AssistantStore(folder / "assistant.json")
        self.window = Assistant(self.store, lambda: 0.5, lambda: 0.25)
        self.store.on_change = self.window.changed
        self.addCleanup(self.window.close)
        self.window.set_program(True)

    def test_the_reply_in_both_views(self) -> None:
        self.store.set_board(board())
        self.window.show_reply(f"{ENGLISH} {SHOWN}", {"message_id": "m1"})
        wanted = [(ENGLISH, LEFT), (SHOWN, RIGHT)]
        self.assertEqual(drawn(self.window.small._reply), wanted)
        self.window.open_full()
        self.assertEqual(drawn(self.window.full._reply), wanted)

    def test_messages_and_questions(self) -> None:
        said = [{"id": "a", "who": "you", "text": ENGLISH_FIRST, "at": 1, "task": "مهمة"}, {"id": "b", "who": "manager", "text": SHOWN, "at": 2}]
        asked = question(text=SHOWN, heard=ARABIC, choices=[{"id": "a", "label": ENGLISH_FIRST, "style": "plain"}, {"id": "b", "label": "No", "style": "plain"}])
        self.store.set_board(board(messages=said, questions=[asked]))
        self.window.open_full()
        self.window.full.show_tab(1)
        for name, text in (("a", ENGLISH_FIRST), ("b", SHOWN)):
            self.assertEqual(drawn(self.window.full.message_label(name)), [(text, RIGHT)])
        box = self.window.full.question_box
        self.assertEqual([button.text() for button in box.flow.buttons], [on_button(ENGLISH_FIRST), "No", "Dismiss"])
        self.assertIn([(SHOWN, RIGHT)], [drawn(label) for label in box.findChildren(Text)])

    def test_shift_enter_begins_a_paragraph_with_its_own_direction(self) -> None:
        self.window.open_full()
        box, sent = self.window.full.input, []
        self.window.on_send = sent.append
        box.insertPlainText(ENGLISH_FIRST)
        QTest.keyClick(box, Qt.Key_Return, Qt.ShiftModifier)
        box.insertPlainText(ENGLISH)
        document = box.document()
        self.assertEqual([document.findBlockByNumber(number).textDirection() for number in range(2)], [RIGHT, LEFT])
        QTest.keyClick(box, Qt.Key_Return)
        self.assertEqual(sent, [f"{ENGLISH_FIRST}\n{ENGLISH}"])

    def test_the_dictated_sentences(self) -> None:
        for name in ("_load_character", "_set_mic", "_apply_microphone", "_show_source_cost"):
            self.enterContext(patch.object(testwindow.voice_hub.App, name))
        made = testwindow.window(self.enterContext(tempfile.TemporaryDirectory()))
        for text in (ENGLISH, ENGLISH_FIRST, QUOTE, ARABIC):
            made._add_sentence(text)
        document = made._history.document()
        self.assertEqual([document.findBlockByNumber(number).textDirection() for number in range(document.blockCount())], [LEFT, RIGHT, LEFT, RIGHT])
        self.assertFalse(has_arabic(ENGLISH) or MARKS & set(made._history.toPlainText()))


if __name__ == "__main__":
    unittest.main()
