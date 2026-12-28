"""Right to left or left to right: decided for each paragraph by most of its words.

Qt gives a whole text the direction of its first letter. An Arabic paragraph that begins with "In Arabic:" was then laid
out from left to right, and its parts stood in the wrong order. A text without any Arabic is never touched here.

No hidden direction marks go into a text the owner can copy: the direction is a property of the paragraph on the screen.
"""
from __future__ import annotations

import re
from html import escape
from unicodedata import bidirectional

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QLabel, QTextEdit

FEW = 3  # a sentence with fewer words, such as "OK.", gets no line of its own
ISOLATE, RIGHT_ISOLATE, END = "\u2068", "\u2067", "\u2069"  # around a part whose direction must not reach its neighbours
SENTENCE = re.compile(r"[.!?؟…][\"”’»')\]]*( )")


def _direction(word: str) -> str:
    """"R" or "L" from the first letter of a word, "" for one without letters, such as a number."""
    for letter in word:
        kind = bidirectional(letter)
        if kind in ("R", "AL"):
            return "R"
        if kind == "L":
            return "L"
    return ""


def has_arabic(text: str) -> bool:
    """Something in it is written from right to left."""
    return any(bidirectional(letter) in ("R", "AL") for letter in text if letter > "\u0590")


def right_to_left(paragraph: str) -> bool:
    """Most of its words are Arabic. As many of both: the first word decides."""
    if not has_arabic(paragraph):
        return False
    found = [each for each in map(_direction, paragraph.split()) if each]
    right = found.count("R")
    return right * 2 > len(found) or (right * 2 == len(found) and found[0] == "R")


def layout_direction(text: str) -> Qt.LayoutDirection:
    return Qt.RightToLeft if right_to_left(text) else Qt.LeftToRight


def in_paragraphs(text: str) -> str:
    """A reply that came as one line: a sentence in the other direction begins a new line. No letter moves its place."""
    if not has_arabic(text):
        return text
    made, start, now = list(text), 0, None
    for end in [found.start(1) for found in SENTENCE.finditer(text)] + [len(text)]:
        sentence = text[start:end]
        if now is None:
            now = right_to_left(sentence)
        elif right_to_left(sentence) != now and len(sentence.split()) >= FEW:
            now = not now
            made[start - 1] = "\n"
        start = end + 1
    return "".join(made)


def apart(parts: list[str], between: str) -> str:
    """Short facts in one line, each in its own direction. Only for a text that cannot be copied."""
    return between.join(f"{ISOLATE}{part}{END}" if has_arabic(part) else part for part in parts)


def on_button(text: str) -> str:
    """The text of a button, which cannot be copied and has no direction of its own in Qt."""
    return f"{RIGHT_ISOLATE}{text}{END}" if right_to_left(text) else text


class Text(QLabel):
    """A text as it is: nothing in it is read as markup. Each of its paragraphs has its own direction.

    `left`: a line of facts, which stays left to right whatever is in it.
    """

    def __init__(self, text: str = "", left: bool = False) -> None:
        super().__init__()
        self._left = left
        self._text = ""
        self.setTextFormat(Qt.PlainText)
        self.setText(text)

    def setText(self, text: str) -> None:
        self._text = text
        rich = has_arabic(text)
        wanted = Qt.RichText if rich else Qt.PlainText
        if self.textFormat() != wanted:
            super().clear()
            self.setTextFormat(wanted)
        # Qt's own label has one direction for everything, and only its rich text can have one for each paragraph.
        super().setText("".join(
            f'<p dir="{"rtl" if right_to_left(line) and not self._left else "ltr"}" style="margin:0; white-space:pre-wrap;'
            f'{"" if line else " -qt-paragraph-type:empty;"}">{escape(line) or "<br/>"}</p>' for line in text.split("\n")) if rich else text)

    def text(self) -> str:
        return self._text

    def show_spoken(self, on: bool) -> None:
        """What is selected is what the voice says now: its letters get a colour and nothing behind them, so all of the
        text stays as easy to read. `on` False: a selection looks like one again."""
        if on == bool(self.property("spoken")):
            return
        # The colours are in the style sheet of the window. Set here, they were lost when that one took another colour.
        self.setProperty("spoken", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        self.show_spoken(False)  # the owner may select something now, and has to see it
        super().mousePressEvent(event)


def follow_typing(box: QTextEdit) -> None:
    """Gives every paragraph in a text box its direction while the owner types. A change is one more step for Undo."""
    busy = False

    def look() -> None:
        nonlocal busy
        document = box.document()
        if busy or document.isRedoAvailable():  # after Undo: a change now would take Redo away
            return
        block = document.begin()
        while block.isValid():
            wanted = layout_direction(block.text()) if has_arabic(block.text()) else Qt.LayoutDirectionAuto
            if block.blockFormat().layoutDirection() != wanted:
                cursor = QTextCursor(block)
                shape = block.blockFormat()
                shape.setLayoutDirection(wanted)
                busy = True
                cursor.setBlockFormat(shape)
                busy = False
            block = block.next()

    box.textChanged.connect(look)
