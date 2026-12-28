"""A plan or a report to read, as one long text of which any part can be selected.

The text comes from a program, as Markdown or as blocks. It is only drawn: HTML in it stays letters, pictures are named and never
loaded, and a link does nothing.

Laying out 30 pages takes Qt most of a second, half of it for Arabic letters. So the text is made of many small parts. Where they
begin is known at once; each is laid out when it is seen, or in a free moment after that. A part above what the owner reads that
gets another height moves the scroll bar with it, so the text under their eyes stays where it is.

Places in the text are counted in UTF-16 units, as Qt does it. `text` is a string with one letter for each unit; `words_of` makes
real words of a piece of it.
"""
from __future__ import annotations

import re
import time
from array import array
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from functools import cached_property
from typing import Iterable, NamedTuple

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (QAbstractTextDocumentLayout, QColor, QFont, QGuiApplication, QPainter, QPalette, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat, QTextFrameFormat, QTextLength, QTextTable)
from PySide6.QtWidgets import QApplication, QScrollArea, QSizePolicy, QWidget

import reviews
from directions import layout_direction

PART = 700  # letters: a part ends at the next paragraph after so many
STEP_SECONDS = 0.008  # how long laying out may take at a time: the mouse of the whole PC waits for this thread
SIDE, TOP = 18, 14  # between the edge of the card and the text
BUTTON = 26  # the button beside a heading that reads its section
SPOKEN = "#5CDBFF"  # the letters that are read aloud now, as in the answers (assistant_window.py): at least 10 to 1
AROUND = 160  # letters of the paragraph around a note that its program gets
MARKDOWN = QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML
SPECIAL = re.compile(r"([\\`*_{}\[\]<>()#+\-.!|~&=:])")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
LINK = re.compile(r" {0,3}\[([^\]\n]+)\]:\s*\S")  # where a link of another place in the text leads
WORD = re.compile(r"\w+")
LIST = re.compile(r" {0,3}(?:[-*+]|\d{1,9}[.)])\s")
COLOURS = {reviews.COMMENT: "#F59E0B", reviews.REPLACE: "#3B82F6", reviews.DELETE: "#EF4444", reviews.QUESTION: "#A78BFA", reviews.APPROVE: "#22C55E",
           reviews.REJECT: "#EF4444"}


class Mark(NamedTuple):
    """A note at its place in this text."""

    id: str
    kind: str
    start: int
    end: int


# ---- the text in parts ----

def _fence(words: str, open_now: str) -> str:
    """The code fence that is open after this line, "" for none."""
    if found := FENCE.match(words):
        if not open_now:
            return "" if found[1][0] == "`" and "`" in words[found.end():] else found[1]  # code inside a line can begin it too
        if found[1].startswith(open_now) and not words.strip().strip(open_now[0]):
            return ""
    return open_now


def with_links(parts: list[str]) -> list[str]:
    """Each part gets the places its links name somewhere else in the text."""
    known, open_after = {}, []
    for part in parts:
        fence = ""
        for words in part.split("\n"):
            fence = _fence(words, fence)
            if not fence and (found := LINK.match(words)):
                known.setdefault(found[1].casefold(), words)
        open_after.append(bool(fence))
    if not known:
        return parts
    made = []
    for part, code in zip(parts, open_after):
        used = {label.casefold() for label in re.findall(r"\[([^\[\]\n]+)\]", part)} if not code else set()
        more = [words for label, words in known.items() if label in used and words not in part]
        made.append(part + "\n\n" + "\n".join(more) if more else part)
    return made


def split(markdown: str) -> list[str]:
    """Markdown in parts that mean the same on their own: never inside a code block, a list or a table."""
    parts, now, size, fence, in_list = [], [], 0, "", False
    lines = markdown.split("\n")
    for at, words in enumerate(lines):
        now.append(words)
        size += len(words) + 1
        fence = _fence(words, fence)
        if fence:
            continue
        if words.strip():
            in_list = in_list or bool(LIST.match(words))
            continue
        following = next((line for line in lines[at + 1:] if line.strip()), "")
        in_list = in_list and (following.startswith((" ", "\t")) or bool(LIST.match(following)))
        if (size >= PART or (following.startswith("#") and size > PART // 3)) and not in_list and not following.startswith((" ", "\t")):
            parts.append("\n".join(now))
            now, size = [], 0
    if now and (not parts or "".join(now).strip()):
        parts.append("\n".join(now))
    return parts


def _plain(words: str) -> str:
    """Words of a block as Markdown that shows exactly these words."""
    made = []
    for line in words.split("\n"):
        bare = line.lstrip(" \t")
        # Markdown would take a line that begins with four spaces for code, and leave out fewer.
        made.append("\u00a0" * len(line[:len(line) - len(bare)].expandtabs(4)) + SPECIAL.sub(r"\\\1", bare))
    return "  \n".join(made)


def of_blocks(blocks: list[dict]) -> list[tuple[str, str]]:
    """The blocks of a report: Markdown, and what is special about the part."""
    made = []
    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            made.append((f"## {_plain(' '.join(block['text'].split()))}", ""))
        elif kind == "list":
            made.append(("\n".join("- " + _plain(" ".join(entry.split())) for entry in block["items"]), ""))
        elif kind == "table":
            rows = [*([block["head"]] if block.get("head") else [[""]]), *block["rows"]]
            wide = max(map(len, rows), default=1) or 1
            line = lambda row: "| " + " | ".join(_plain(" ".join(cell.split())) for cell in [*row, *[""] * (wide - len(row))]) + " |"
            made.append(("\n".join([line(rows[0]), "|" + " --- |" * wide, *map(line, rows[1:])]), "" if block.get("head") else "no-head"))
        else:
            made.append((_plain(block["text"]), "warning" if kind == "warning" else ""))
    return made


class _Quiet(QTextDocument):
    """A text that loads nothing."""

    def loadResource(self, _kind, _name):
        return None


def units(words: str) -> str:
    """One letter for each UTF-16 unit, so that a place in it is a place for Qt."""
    return words if max(words, default="") <= "\uffff" else "".join(map(chr, array("H", words.encode("utf-16-le", "surrogatepass"))))


def words_of(piece: str) -> str:
    return piece if max((letter for letter in piece if letter >= "\ud800"), default="") == "" else piece.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


class Part:
    """Some paragraphs of the text."""

    def __init__(self, markdown: str, special: str, start: int) -> None:
        document = self.document = _Quiet()
        document.setUndoRedoEnabled(False)
        document.setDocumentMargin(0)
        document.setMarkdown(markdown, MARKDOWN)
        self.special, self.start, self.laid, self.dressed = special, start, 0, False
        self.heading = document.begin().blockFormat().headingLevel() > 0
        self.code: list[tuple[int, int]] = []  # the first and the last block of each piece of code, by their numbers
        if "![" in markdown:
            self._name_pictures()
        if special == "no-head":
            for frame in document.rootFrame().childFrames():
                if isinstance(frame, QTextTable):
                    frame.removeRows(0, 1)
        self.text = units(document.toPlainText())
        self.top = self.high = 0.0
        self.letters = len(self.text)

    def _name_pictures(self) -> None:
        while not (found := self.document.find("\ufffc")).isNull():
            about = found.charFormat().property(int(QTextFormat.Property.ImageAltText)) or found.charFormat().toImageFormat().name()
            found.insertText(f"[Picture: {about or 'without a name'}]", QTextCharFormat())

    # ---- how it looks ----

    @staticmethod
    def _is_code(block) -> bool:
        shape = block.blockFormat()
        return block.isValid() and any(shape.hasProperty(int(each)) for each in (QTextFormat.Property.BlockCodeFence, QTextFormat.Property.BlockCodeLanguage))

    def dress(self, scale: float) -> None:
        """Sizes, colours and directions. None of this moves a letter to another place."""
        self.dressed, document = True, self.document
        font = QFont("Segoe UI")
        font.setPixelSize(round(14 * scale))
        document.setDefaultFont(font)
        block, code_before = document.begin(), False
        while block.isValid():
            shape, words = block.blockFormat(), block.text()
            level, cursor = shape.headingLevel(), QTextCursor(block)
            code = self._is_code(block)
            shape.setTopMargin(12 * scale if level and block.position() else 0)
            if level:  # room for the button at its end
                (shape.setLeftMargin if layout_direction(words) == Qt.RightToLeft else shape.setRightMargin)(BUTTON * scale + 8)
            shape.setBottomMargin(0 if code else (6 if level else 3 if block.textList() is not None else 0 if cursor.currentTable() is not None else 9) * scale)
            if not code:
                shape.setLineHeight(118, int(QTextBlockFormat.LineHeightTypes.ProportionalHeight.value))
            quote = shape.property(int(QTextFormat.Property.BlockQuoteLevel))
            if quote:
                shape.setLeftMargin(16 * scale)
            if not words and not code and not shape.hasProperty(int(QTextFormat.Property.BlockTrailingHorizontalRulerWidth)) and cursor.currentTable() is None:
                shape.setLineHeight(1, int(QTextBlockFormat.LineHeightTypes.FixedHeight.value))  # Qt puts an empty line after every table
                shape.setBottomMargin(0)
            if code:
                shape.setLayoutDirection(Qt.LeftToRight)
                shape.setLeftMargin(12 * scale)
                shape.setRightMargin(12 * scale)
                shape.setBackground(Qt.NoBrush)  # its ground is drawn behind the whole piece
                shape.setTopMargin(0 if code_before else 10 * scale)
                shape.setBottomMargin(0 if self._is_code(block.next()) else 14 * scale)
                self.code = [*self.code[:-1], (self.code[-1][0], block.blockNumber())] if code_before else [*self.code, (block.blockNumber(), block.blockNumber())]
            else:
                shape.setLayoutDirection(layout_direction(words))
            cursor.setBlockFormat(shape)
            whole = QTextCharFormat()
            if level:
                whole.setProperty(int(QTextFormat.Property.FontSizeAdjustment), {1: 2, 2: 1}.get(level, 0))  # 1.5 and 1.2 times as large
                whole.setFontWeight(QFont.DemiBold)
                whole.setForeground(QColor("#F3F5F8"))
            elif quote:
                whole.setForeground(QColor("#A9B4C8"))
            elif self.special == "warning":
                whole.setForeground(QColor("#FCD34D"))
            if level or quote or self.special == "warning":
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(whole)
            self._dress_pieces(block, code, scale)
            code_before, block = code, block.next()
        for frame in document.rootFrame().childFrames():
            if isinstance(frame, QTextTable):
                self._dress_table(frame, scale)

    def _dress_pieces(self, block, code: bool, scale: float) -> None:
        """Code and links inside a paragraph."""
        found, at = [], block.begin()
        while not at.atEnd():
            piece = at.fragment()
            shape = piece.charFormat()
            if code or shape.fontFixedPitch() or shape.isAnchor():
                found.append((piece.position(), piece.length(), shape.isAnchor() and not code))
            at += 1
        for start, length, link in found:
            shape = QTextCharFormat()
            if link:
                shape.setForeground(QColor("#8FB4F5"))
            else:
                shape.setFontFamilies(["Cascadia Mono", "Consolas"])
                shape.setProperty(int(QTextFormat.Property.FontPixelSize), round(12.5 * scale))
                shape.setForeground(QColor("#C7D2E8"))
                if not code:
                    shape.setBackground(QColor("#1E2433"))
            cursor = QTextCursor(self.document)
            cursor.setPosition(start)
            cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(shape)

    def _dress_table(self, table: QTextTable, scale: float) -> None:
        shape = table.format()
        shape.setBorder(1)
        shape.setBorderCollapse(True)
        shape.setBorderBrush(QColor("#2E3648"))
        shape.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        shape.setCellPadding(6 * scale)
        shape.setCellSpacing(0)
        shape.setTopMargin(2 * scale)
        shape.setBottomMargin(11 * scale)
        shape.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        right = [layout_direction(table.cellAt(0, column).firstCursorPosition().block().text()) for column in range(table.columns())]
        shape.setLayoutDirection(Qt.RightToLeft if right.count(Qt.RightToLeft) * 2 > len(right) else Qt.LeftToRight)
        table.setFormat(shape)
        if self.special != "no-head":
            for column in range(table.columns()):
                cell = table.cellAt(0, column)
                look = cell.format()
                look.setBackground(QColor("#1B202C"))
                cell.setFormat(look)

    # ---- its size ----

    def lay(self, width: float, scale: float) -> None:
        if not self.dressed:
            self.dress(scale)
        inner = width - (28 if self.special == "warning" else 0)
        self.document.setPageSize(QSizeF(inner, -1))
        self.laid = width
        high = self.document.documentLayout().documentSize().height()
        self.high = high + (12 if self.special == "warning" else 0)

    def code_places(self) -> list[QRectF]:
        """The ground behind each piece of code, inside this part."""
        layout, blocks = self.document.documentLayout(), self.document
        return [QRectF(0, top := layout.blockBoundingRect(blocks.findBlockByNumber(first)).top() - 7, self.laid,
                       layout.blockBoundingRect(blocks.findBlockByNumber(last)).bottom() + 7 - top) for first, last in self.code]

    @property
    def origin(self) -> QPointF:
        """Where its first letter stands inside the text."""
        return QPointF(14, self.top + 8) if self.special == "warning" else QPointF(0, self.top)

    def cursor(self, start: int, end: int) -> QTextCursor:
        """These places of the whole text, as far as they are in here."""
        made = QTextCursor(self.document)
        made.setPosition(min(max(start - self.start, 0), self.letters))
        made.setPosition(min(max(end - self.start, 0), self.letters), QTextCursor.MoveMode.KeepAnchor)
        return made

    def line_at(self, place: int) -> QRectF:
        """The line of a letter; its left edge is where the letter begins."""
        inside = min(max(place - self.start, 0), self.letters)
        block = self.document.findBlock(inside)
        around, line = self.document.documentLayout().blockBoundingRect(block), block.layout().lineForTextPosition(inside - block.position())
        if not line.isValid():
            return QRectF(around.topLeft() + self.origin, around.size())
        x = line.cursorToX(inside - block.position())
        x = x[0] if isinstance(x, tuple) else x
        return QRectF(around.x() + x + self.origin.x(), around.y() + line.y() + self.origin.y(), 1, line.height())


class Reading:
    """The letters of a text and their places, without any drawing."""

    def __init__(self, request: dict) -> None:
        pieces = [(piece, "") for piece in with_links(split(request["document"]))] if request.get("document") else of_blocks(request.get("blocks") or [])
        self.parts, at = [], 0
        for markdown, special in pieces:
            part = Part(markdown, special, at)
            self.parts.append(part)
            at += part.letters + 1
        self.text = "\n".join(part.text for part in self.parts)
        self._starts = [part.start for part in self.parts]

    def part_at(self, place: int) -> int:
        return max(0, bisect_right(self._starts, place) - 1)

    def paragraphs(self) -> list[tuple[int, str, int]]:
        """Every paragraph with letters: where it begins, its text, and its level when it is a heading."""
        return self._paragraphs

    @cached_property
    def _paragraphs(self) -> list[tuple[int, str, int]]:
        found = []
        for part in self.parts:
            block = part.document.begin()
            while block.isValid():
                words = units(block.text()).replace("\u2028", "\n").replace("\u00a0", " ")  # the same letters as in `text`
                if words.strip():
                    found.append((part.start + block.position(), words, block.blockFormat().headingLevel()))
                block = block.next()
        return found

    @cached_property
    def _begins(self) -> list[int]:
        return [at for at, _words, _level in self._paragraphs]

    @cached_property
    def _heads(self) -> list[str]:
        """The heading above each paragraph."""
        found, now = [], ""
        for _at, words, level in self._paragraphs:
            found.append(now)
            now = words_of(words).strip() if level else now
        return found

    def _paragraph(self, place: int) -> int:
        return max(0, bisect_right(self._begins, place) - 1)

    def places(self, quote: str) -> list[int]:
        """Everywhere these letters stand."""
        return list(_all(self.text, quote)) if quote else []

    def note_at(self, start: int, end: int) -> dict:
        """What a program needs to find a part of its text again: the exact words, and what stands around them."""
        quote = self.text[start:end]
        found = self.places(quote)
        made = {"quote": words_of(quote), "start": start, "nth": bisect_left(found, start), "of": max(1, len(found))}
        if self._paragraphs:
            index = self._paragraph(start)
            at, words, level = self._paragraphs[index]
            if words.strip() != quote.strip() and end <= at + len(words) and not level:
                cut = max(0, min(start - at - AROUND // 3, len(words) - AROUND))
                made["around"] = ("…" if cut else "") + words_of(words[cut:cut + AROUND]).strip() + ("…" if cut + AROUND < len(words) else "")
            if self._heads[index]:
                made["heading"] = self._heads[index]
        return made

    def find(self, note: dict) -> tuple[int, int] | None:
        """Where the part of a note is in this text; None when it is no longer there. The same words in another paragraph are
        another part: a note must never jump to something the owner did not mean."""
        quote, many = units(note["quote"]), note.get("of", 1)
        if self.text.startswith(quote, note["start"]):
            return note["start"], note["start"] + len(quote)
        found = self.places(quote)
        if not found or not self._paragraphs:
            return None
        same = found[note["nth"]] if len(found) == many and note.get("nth", 0) < many else -1
        around = units(note.get("around", ""))
        if around and any(_alone(around, at, len(quote)) for at in _all(around, quote)):
            found = [at for at in found if _alone(self.text, at, len(quote))]  # "red" is not in "bored"
        tokens = lambda words: set(WORD.findall(words_of(words).casefold()))
        rest = tokens(re.sub(r"^…\S*|\S*…$", "", around)) - tokens(quote)  # the words beside it; the cut ones do not count
        best = None
        for at in sorted(found, key=lambda place: abs(place - note["start"]))[:MOST_PLACES]:
            index = self._paragraph(at)
            _begin, words, level = self._paragraphs[index]
            if around:
                alike = len(rest & tokens(words)) / len(rest) if rest else 1.0
            else:  # it was a whole paragraph, more than one, or in a heading
                alike = 1.0 if "\n" in quote or level or words.strip() == quote else 0.0
            head = self._heads[index] == note.get("heading", "")
            fits = alike > 0.5 and (many == 1 or head or at == same) or (many == 1 and head and len(quote.split()) >= 3)
            rank = (alike > 0.5, head, at == same, alike)
            if fits and (best is None or rank > best[0]):
                best = rank, at
        return None if best is None else (best[1], best[1] + len(quote))


MOST_PLACES = 200  # of the same words: the nearest ones


def _all(words: str, piece: str) -> Iterable[int]:
    at = words.find(piece)
    while at >= 0:
        yield at
        at = words.find(piece, at + 1)


def _alone(words: str, at: int, size: int) -> bool:
    """These letters begin and end where a word does."""
    end = at + size
    return not (at > 0 and words[at - 1].isalnum() and words[at].isalnum()) and not (end < len(words) and words[end].isalnum() and words[end - 1].isalnum())


NEAR = 30  # so many paragraphs are looked at to find the new text of one
SAME, CHANGED, GONE = "same", "changed", "gone"


def became(before: Reading, now: Reading, notes: list[dict]) -> list[tuple[dict, str, str, int]]:
    """For each note on the text before: whether its part is the same, changed or gone, the words that stand there now, and where."""
    old, new = before.paragraphs(), now.paragraphs()
    said = lambda text: {index: frozenset(words.casefold().split()) for index, (_at, words, _level) in enumerate(text)}
    old_words, new_words = said(old), said(new)  # by their words, not letter by letter: that would take seconds for a long text
    steps = SequenceMatcher(None, [words for _at, words, _level in old], [words for _at, words, _level in new], autojunk=False).get_opcodes()
    made = []
    for note in notes:
        start, end = before.find(note) or (0, 0)  # it can be from a text before that one
        inside = [index for index, (at, words, _level) in enumerate(old) if at < end and at + len(words) > start]
        if not inside:
            made.append((note, GONE, "", -1))
            continue
        there: list[int] = []
        same = True
        for index in inside:
            step, first, last, begin, stop = next(each for each in steps if each[1] <= index < each[2])
            if step == "equal":
                there.append(begin + index - first)
                continue
            same = False
            if step == "replace":
                likeness = lambda one, at: 2 * len(old_words[one] & new_words[at]) / max(1, len(old_words[one]) + len(new_words[at]))
                middle = begin + (index - first) * (stop - begin) // (last - first)
                nearest = max(range(max(begin, middle - NEAR), min(stop, middle + NEAR)), key=lambda at: likeness(index, at))
                # A paragraph that went leaves its neighbours: what stands there now can be the new text of one of them.
                others = [likeness(one, nearest) for one in range(max(first, index - NEAR), min(last, index + NEAR)) if one != index]
                if last - first == stop - begin == 1 or (own := likeness(index, nearest)) >= 0.4 and own >= max(others, default=0):
                    there.append(nearest)
        if same:
            made.append((note, SAME, "", new[there[0]][0]))
        elif there:
            there = sorted(set(there))
            words = "\n".join(words_of(new[at][1]) for at in there)
            quote = units(note["quote"])
            still = any(quote in new[at][1] for at in there)
            made.append((note, SAME if still else CHANGED, "" if still else words, new[there[0]][0]))
        else:
            made.append((note, GONE, "", -1))
    return made


# ---- the text on the screen ----

class PlanText(QWidget):
    """The whole text, as high as it needs to be: what scrolls is the area around it."""

    chosen = Signal(int, int)  # the owner selected this part
    pressed = Signal(str)  # a click on a note, or on none: ""
    ready = Signal()  # everything has its height
    moved = Signal()  # some of it has another place now
    play = Signal(int)  # the owner wants to hear the section under this heading, by its place in the text

    def __init__(self, request: dict, scale: float = 1, name: str = "") -> None:
        super().__init__()
        self.reading, self.scale = Reading(request), scale
        self.marks: list[Mark] = []
        self.now = ""  # the note whose card is open
        self._found: dict[tuple, tuple[int, int] | None] = {}  # where the notes are: the text never changes, only their words
        self._room = 0  # what stands over the text needs so much height
        self.spoken: tuple[tuple[int, int], ...] = ()  # what the voice reads now
        self.heads = [at for at, _words, level in self.reading.paragraphs() if level]  # each has a button to hear its section
        self.head_now = -1  # the heading above what is read
        self._over = -1  # the heading whose button is under the mouse
        self.setMouseTracking(True)
        self.open_to = True  # it can be selected to leave a note
        self._from = self._to = 0  # what is selected
        self._dragging = False
        self._mouse = QPointF()
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.IBeamCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._soon = QTimer(self)
        self._soon.setInterval(4)
        self._soon.timeout.connect(self._lay_some)
        self._roll = QTimer(self)  # only while the mouse drags a selection out of the window
        self._roll.setInterval(30)
        self._roll.timeout.connect(self._drag_on)
        for part in self.reading.parts:
            part.high = self._guess(part, 640)
        self._stack()

    # ---- the heights ----

    def _guess(self, part: Part, width: float) -> float:
        return (part.letters * 7.2 / max(width, 100) + part.text.count("\n") * 0.7 + 1) * 21 * self.scale

    @property
    def _wide(self) -> float:
        return max(120, self.width() - 2 * SIDE)

    def _stack(self) -> None:
        y = 0.0
        for before, part in zip([None, *self.reading.parts], self.reading.parts):
            y += 0 if before is None else (18 if part.heading else 10) * self.scale  # Qt leaves out what stands after the last paragraph
            part.top = y
            y += part.high
        high = max(round(y) + 2 * TOP, self._room)
        if self.minimumHeight() != high or self.maximumHeight() != high:
            self.setFixedHeight(high)

    def make_room(self, high: int) -> None:
        """For a card over the end of a short text, which would be cut off there. 0: it is gone."""
        if high != self._room:
            self._room = high
            self._stack()

    def area(self) -> QScrollArea | None:
        at = self.parentWidget()
        while at is not None and not isinstance(at, QScrollArea):
            at = at.parentWidget()
        return at

    def sight(self) -> tuple[float, float]:
        """What is seen of it: from here to there."""
        area = self.area()
        if area is None:
            return 0, self.height()
        top = self.mapFrom(area.viewport(), area.viewport().rect().topLeft()).y() - TOP
        return top, top + area.viewport().height()

    def _in(self, top: float, end: float) -> list[Part]:
        return [part for part in self.reading.parts if part.top + part.high >= top and part.top <= end]

    def _lay(self, parts: Iterable[Part], until: float = 0) -> bool:
        """Lays these out, and keeps what is seen where it is. True when something changed its height."""
        top, wide = self.sight()[0], self._wide
        moved, changed = 0.0, False
        for part in parts:
            if part.laid == wide:
                continue
            before, end = part.high, part.top + part.high
            part.lay(wide, self.scale)
            if part.high != before:
                changed = True
                if end <= top:
                    moved += part.high - before
            if until and time.perf_counter() >= until:
                break
        if changed:
            self._stack()
            if moved:
                self._roll_by(round(moved))
            self.moved.emit()
        return changed

    def _roll_by(self, by: int) -> None:
        area = self.area()
        if area is not None:
            wanted = area.verticalScrollBar().value() + by
            self.fit_area()
            area.verticalScrollBar().setValue(wanted)

    def fit_area(self) -> None:
        """The area around it takes the new height now. Qt would do it a moment later."""
        area, at = self.area(), self.parentWidget()
        while at is not None and at is not area:
            if at.layout() is not None:
                at.layout().activate()
            at = at.parentWidget()
        if area is not None:
            QApplication.sendEvent(area, QEvent(QEvent.Type.LayoutRequest))

    def _lay_seen(self) -> None:
        for _again in range(4):  # what was laid out can bring others into sight
            top, end = self.sight()
            if not self._lay([part for part in self._in(top - 60, end + 60) if part.laid != self._wide]):
                break

    def _lay_some(self) -> None:
        """What is not seen yet: first what follows, then what stands above."""
        left = [part for part in self.reading.parts if part.laid != self._wide]
        if not left:
            self._soon.stop()
            self.ready.emit()
            return
        top = self.sight()[0]
        after = [part for part in left if part.top + part.high > top]
        self._lay(after or left[::-1], time.perf_counter() + STEP_SECONDS)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != self.width():
            seen = self.place() if event.oldSize().width() > 0 and self.isVisible() else None
            for part in self.reading.parts:
                if part.laid:
                    part.high *= max(0.5, min(2.0, part.laid / self._wide)) if part.laid != self._wide else 1
                else:
                    part.high = self._guess(part, self._wide)
            self._stack()
            if seen is not None and seen[0]:
                self.go_to(*seen)
            if self.isVisible():
                self._soon.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._soon.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._soon.stop()
        self._roll.stop()

    # ---- places ----

    def line_at(self, place: int) -> QRectF:
        """The line of this letter, in the coordinates of the widget."""
        part = self.reading.parts[self.reading.part_at(place)]
        self._lay([part])
        return part.line_at(place).translated(SIDE, TOP)

    def place(self) -> tuple[int, int]:
        """The first letter in sight, and how far below the edge its line begins."""
        top = self.sight()[0]
        if top <= 0 or not self.reading.parts:
            return 0, 0
        at = self._hit(QPointF(SIDE, top + TOP + 2))
        return at, round(self.line_at(at).y() - TOP - top)

    def go_to(self, place: int, offset: int = 60) -> None:
        """Scrolls so that this letter stands so far below the edge."""
        area = self.area()
        if area is None:
            return
        for _again in range(3):
            y = self.line_at(place).y()
            self.fit_area()
            inside = self.mapTo(area.widget(), QPointF(0, y).toPoint()).y()
            area.verticalScrollBar().setValue(inside - offset)
            if not self._lay([part for part in self._in(*self.sight()) if part.laid != self._wide]):
                break

    def _on_text(self, point: QPointF) -> bool:
        """There is a letter under this point, not the empty room beside a line."""
        inside = QPointF(point.x() - SIDE, point.y() - TOP)
        return any(part.document.documentLayout().hitTest(inside - part.origin, Qt.ExactHit) >= 0 for part in self._in(inside.y(), inside.y()))

    def _hit(self, point: QPointF) -> int:
        """The place in the text under a point of the widget."""
        inside = QPointF(point.x() - SIDE, point.y() - TOP)
        parts = self.reading.parts
        part = next((each for each in parts if inside.y() < each.top + each.high), parts[-1])
        self._lay([part])
        at = part.document.documentLayout().hitTest(inside - part.origin, Qt.FuzzyHit)
        return part.start + min(max(at, 0), part.letters)

    # ---- the notes in it ----

    def show_notes(self, notes: list[dict]) -> list[str]:
        """Marks the notes. Returns the ids of those whose part is no longer in the text."""
        made, gone = [], []
        for note in notes:
            key = tuple(note.get(part) for part in ("id", "start", "quote", "nth", "of"))
            if key not in self._found:
                self._found[key] = self.reading.find(note)
            if (found := self._found[key]) is None:
                gone.append(note["id"])
            else:
                made.append(Mark(note["id"], note["kind"], *found))
        if made != self.marks:
            self.marks = made
            self.update()
        return gone

    def show_now(self, note_id: str) -> None:
        if note_id != self.now:
            self.now = note_id
            self.update()

    # ---- reading aloud ----

    def show_spoken(self, spans: tuple[tuple[int, int], ...], head: int = -1) -> None:
        """Marks what the voice reads now. Only the lines of it, and the ones from before, are painted again."""
        if spans == self.spoken and head == self.head_now:
            return
        for start, end in (*self.spoken, *spans):
            place = self.bounds(start, end)
            self.update(0, place.top() - 2, self.width(), place.height() + 4)
        self.spoken = spans
        for each in {head, self.head_now} - {-1} if head != self.head_now else ():
            self.update(self._button_at(each).toAlignedRect().adjusted(-2, -2, 2, 2))
        self.head_now = head

    def _button_at(self, head: int) -> QRectF:
        """Where the button of a heading stands: at the end of its first line."""
        line, size = self.line_at(head), BUTTON * self.scale
        part = self.reading.parts[self.reading.part_at(head)]
        left = part.document.findBlock(head - part.start).textDirection() == Qt.RightToLeft
        return QRectF(SIDE - 6 if left else self.width() - SIDE + 6 - size, line.center().y() - size / 2, size, size)

    def _button_under(self, point: QPointF) -> int:
        """The heading whose button is under this point, -1 for none."""
        y = point.y() - TOP
        for part in self._in(y, y):
            for head in self.heads[bisect_left(self.heads, part.start):bisect_right(self.heads, part.start + part.letters)]:
                if self._button_at(head).contains(point):
                    return head
        return -1

    def _hover(self, head: int) -> None:
        if head != self._over:
            for each in {head, self._over} - {-1}:
                self.update(self._button_at(each).toAlignedRect().adjusted(-2, -2, 2, 2))
            self._over = head
            self.setCursor(Qt.PointingHandCursor if head >= 0 else Qt.IBeamCursor)
            self.setToolTip("Read this section aloud" if head >= 0 else "")

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hover(-1)

    def _draw_button(self, p: QPainter, head: int) -> None:
        place, now, over = self._button_at(head), head == self.head_now, head == self._over
        p.setPen(QPen(QColor(SPOKEN if now else "#56627E" if over else "#2E3648"), 1))
        p.setBrush(QColor("#293245" if over else "#1B202C"))
        p.drawEllipse(place.adjusted(1.5, 1.5, -1.5, -1.5))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SPOKEN if now else "#FFFFFF" if over else "#A9B4C8"))
        middle, high = place.center(), place.height() * 0.17
        p.drawPolygon([middle + QPointF(-high * 0.75, -high), middle + QPointF(-high * 0.75, high), middle + QPointF(high * 1.1, 0)])

    # ---- selecting ----

    @property
    def selection(self) -> tuple[int, int]:
        """What is selected, without the empty letters at its ends."""
        start, end = sorted((self._from, self._to))
        text = self.reading.text
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        return start, end

    def select(self, start: int, end: int) -> None:
        if (start, end) != (self._from, self._to):
            self._from, self._to = start, end
            self.update()

    def _around(self, place: int, what: QTextCursor.SelectionType) -> tuple[int, int]:
        part = self.reading.parts[self.reading.part_at(place)]
        cursor = part.cursor(place, place)
        cursor.select(what)
        return part.start + cursor.selectionStart(), part.start + cursor.selectionEnd()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or not self.reading.parts:
            return super().mousePressEvent(event)
        if (head := self._button_under(event.position())) >= 0:
            self.play.emit(head)
            return
        at = self._hit(event.position())
        if event.modifiers() & Qt.ShiftModifier and self._from != self._to:
            self.select(self._from, at)
        elif time.monotonic() - getattr(self, "_doubled", 0) < QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000:
            self.select(*self._around(at, QTextCursor.SelectionType.BlockUnderCursor))  # a third click takes the paragraph
            self._doubled = 0
            return
        else:
            self.select(at, at)
        self._dragging = True
        self._mouse = event.position()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.reading.parts and self._button_under(event.position()) < 0:
            self._doubled = time.monotonic()
            self.select(*self._around(self._hit(event.position()), QTextCursor.SelectionType.WordUnderCursor))

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging:
            self._hover(self._button_under(event.position()))
            return
        self._mouse = event.position()
        self.select(self._from, self._hit(self._mouse))
        top, end = self.sight()
        outside = not top <= self._mouse.y() - TOP <= end
        if outside != self._roll.isActive():
            self._roll.start() if outside else self._roll.stop()

    def _drag_on(self) -> None:
        """The mouse is held below or above the window: the text goes on under it."""
        area, (top, end) = self.area(), self.sight()
        if area is None or not self._dragging:
            return self._roll.stop()
        y = self._mouse.y() - TOP
        by = (y - end if y > end else y - top) / 3
        bar, before = area.verticalScrollBar(), area.verticalScrollBar().value()
        bar.setValue(before + round(max(-60, min(60, by))))
        self._mouse += QPointF(0, bar.value() - before)
        self.select(self._from, self._hit(self._mouse))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        if not self._dragging and self._button_under(event.position()) >= 0:
            return
        self._dragging = False
        self._roll.stop()
        start, end = self.selection
        if end > start:
            self.chosen.emit(start, end)
            return
        at = self._hit(event.position())
        over = [mark for mark in self.marks if mark.start <= at <= mark.end] if self._on_text(event.position()) else []
        self.pressed.emit(min(over, key=lambda mark: mark.end - mark.start).id if over else "")

    def keyPressEvent(self, event) -> None:
        start, end = self.selection
        if event.modifiers() & Qt.ControlModifier and event.nativeVirtualKey() == 0x43 and end > start:
            QGuiApplication.clipboard().setText(words_of(self.reading.text[start:end]))
        else:
            event.ignore()  # the window has the other keys

    # ---- drawing ----

    @staticmethod
    def _selected(part: Part, start: int, end: int, look: QTextCharFormat) -> QAbstractTextDocumentLayout.Selection:
        made = QAbstractTextDocumentLayout.Selection()
        made.cursor, made.format = part.cursor(start, end), look
        return made

    def _look(self, mark: Mark) -> QTextCharFormat:
        look, colour = QTextCharFormat(), QColor(COLOURS[mark.kind])
        look.setUnderlineColor(colour)
        look.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline if mark.kind == reviews.REJECT else QTextCharFormat.UnderlineStyle.SingleUnderline)
        look.setFontStrikeOut(mark.kind == reviews.DELETE)
        colour.setAlpha(110 if mark.id == self.now else 48)
        look.setBackground(colour)
        return look

    def paintEvent(self, event) -> None:
        self._lay_seen()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#262D3D"), 1))
        p.setBrush(QColor("#171B24"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        seen = QRectF(event.rect()).translated(-SIDE, -TOP)
        chosen = QTextCharFormat()
        chosen.setBackground(QColor("#2563EB"))
        chosen.setForeground(QColor("#FFFFFF"))
        said = QTextCharFormat()
        said.setForeground(QColor(SPOKEN))
        start, end = sorted((self._from, self._to))
        for part in self._in(seen.top(), seen.bottom()):
            last = part.start + part.letters
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.ColorRole.Text, QColor("#E8ECF4"))
            context.palette.setColor(QPalette.ColorRole.WindowText, QColor("#2E3648"))  # a line across the text
            context.clip = seen.translated(-part.origin)
            context.selections = [self._selected(part, mark.start, mark.end, self._look(mark)) for mark in self.marks if mark.start < last and mark.end > part.start] + [
                self._selected(part, *span, said) for span in self.spoken if span[0] < last and span[1] > part.start] + (
                [self._selected(part, start, end, chosen)] if start < last + 1 and end > part.start and end > start else [])
            p.save()
            if part.special == "warning":
                p.setPen(QPen(QColor("#6B4B18"), 1))
                p.setBrush(QColor("#261E11"))
                p.drawRoundedRect(QRectF(SIDE, TOP + part.top, self._wide, part.high), 9, 9)
            p.translate(part.origin + QPointF(SIDE, TOP))
            p.setClipRect(context.clip)
            p.setPen(QPen(QColor("#222836"), 1))
            p.setBrush(QColor("#0E1118"))
            for place in part.code_places():
                p.drawRoundedRect(place, 8, 8)
            part.document.documentLayout().draw(p, context)
            p.restore()
            for head in self.heads[bisect_left(self.heads, part.start):bisect_right(self.heads, last)]:
                self._draw_button(p, head)

    def bounds(self, start: int, end: int) -> QRect:
        """From the first to the last line of a part of the text; the right edge is where it ends."""
        first, last = self.line_at(start), self.line_at(end)
        return QRect(round(min(first.x(), last.x())), round(first.y()), max(1, round(abs(last.x() - first.x()))), max(1, round(last.bottom() - first.y())))
