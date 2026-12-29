"""Reads a plan or a report aloud, sentence by sentence, and knows which part of the text is heard now.

`Script` turns a text into short natural sentences, each with its places in the text: a row of a table and an entry of a list
become a sentence, a heading its own one. Links, ids, paths and code are left out.

`ReadAloud` gives the voice only a few sentences ahead (`AHEAD`), and the next one when one begins to sound. So a text of 100 pages
costs no more than a short one, and nothing here looks again and again: the voice tells what happens. Whatever stops the voice, such
as the owner who begins to speak or presses Escape, pauses the reading at its place.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from difflib import SequenceMatcher
from typing import Any, Callable, NamedTuple
from unicodedata import category

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QTextCursor, QTextListFormat, QTextTable

from plan_text import Part, Reading, units, words_of
from speaker import is_arabic

AHEAD = 3  # sentences the voice gets before the one that is heard has ended: the next ones are made while it plays
AFTER_OTHERS_MS = 1200  # a reply that is spoken between two sentences may go on after its first part
MOST_FAILED = 3  # so many sentences without a sound one after another: the voice does not work
OFF, READING, PAUSED, ENDED, FAILED = "", "reading", "paused", "ended", "failed"

SENTENCE = re.compile(r"(?<=[.!?؟…])[\"”’»')\]]*\s+|\n+")
SHORT_FORMS = ("e.g.", "i.e.", "etc.", "vs.", "approx.", "dr.", "mr.", "mrs.", "no.", "z.b.")
LINK = re.compile(r"(?:https?://|www\.)\S*[^\s).,;:!?]|\b[\w.+-]+@[\w-]+\.[\w.]+")
PLACE = re.compile(r"(?:\b[A-Za-z]:[\\/]|~/|\./|\\\\)\S*[^\s).,;:!?]|(?<![\w/])/?(?:[\w.-]+/){2,}[\w.-]*")
ID = re.compile(r"\b(?:[A-Za-z]+[-_])?(?=[0-9a-f-]*\d)(?=[0-9a-f-]*[a-f])[0-9a-f]{7,}(?:-[0-9a-f]{4,})*\b", re.I)
PLAIN_WORDS = re.compile(r"[^\W\d_]+(?:[ '’-][^\W\d_]+)*[.,!?]?")  # code that is only words, such as `Approve`
CAMEL = re.compile(r"[a-z][A-Z]")
FILE = re.compile(r"([^\W_][\w-]*)\.[A-Za-z]\w{0,4}")
SIGNS = {"→": " to ", "⇒": " to ", "←": " from ", "≥": " at least ", "≤": " at most ", "≈": " about ", "≠": " not ", "×": " by "}
YES, NO = "✓✔✅☑", "✗✘❌☒"


Spot = tuple[int, int]  # a sentence: the number of its part of the text, and its number in there


class Piece(NamedTuple):
    """One sentence that is read."""

    words: str
    spans: tuple[tuple[int, int], ...]  # its places in the text; the cells of a table row are several

    @property
    def start(self) -> int:
        return self.spans[0][0]

    @property
    def end(self) -> int:
        return self.spans[-1][1]


class Section(NamedTuple):
    title: str
    level: int
    start: int  # the place of the heading in the text


# ---- from the text to what is said ----

def clean(words: str, arabic: bool = False) -> str:
    """Words as they are said: without links, paths, ids and signs that nobody says. `arabic`: they stand in an Arabic text."""
    arabic = arabic or is_arabic(words)
    for what in (LINK, PLACE, ID):
        words = what.sub(" ", words)
    made = []
    for letter in words:
        if letter in SIGNS:
            made.append("، " if arabic else SIGNS[letter])
        elif letter in YES or letter in NO:
            made.append((" أيوه " if letter in YES else " لأ ") if arabic else " yes " if letter in YES else " no ")
        elif letter in "—·•|":
            made.append("، " if arabic else ", ")
        elif letter in "_\\" or letter.isspace():
            made.append(" ")
        elif letter in "*#`~^<>{}[]=" or category(letter) in ("So", "Cf", "Co", "Cs", "Sk"):
            made.append("" if category(letter) in ("Cf", "Sk") else " ")
        else:
            made.append(letter)
    words = " ".join("".join(made).split())
    words = re.sub(r"\(\s*[,،;:.\s]*\)|\"\s*\"|“\s*”", "", words)
    words = re.sub(r"\s+([,.;:!?،؛؟)])", r"\1", words)
    words = re.sub(r"([,،;:])(?:\s*[,،;:])+", r"\1", words)
    return re.sub(r"^[\s,.;:،-]+", "", " ".join(words.split()))


def _said(words: str) -> bool:
    return any(letter.isalnum() for letter in words)


def _ended(words: str) -> str:
    """With a full stop, so that the voice goes down at the end."""
    words = words.rstrip(" ,;:،؛-–")
    return words if words.endswith((".", "!", "?", "؟", "…")) else f"{words}."


def _spoken(block, start: int, end: int, arabic: bool = False) -> str:
    """What is said of these letters of a paragraph. Of code only plain words and the names of files are read."""
    made, at = [], block.begin()
    while not at.atEnd():
        piece = at.fragment()
        begin = piece.position() - block.position()
        shape, inside = piece.charFormat(), units(piece.text())[max(0, start - begin):max(0, end - begin)]
        if inside:
            words = words_of(inside)
            if shape.fontFixedPitch() and (file := FILE.fullmatch(words.strip())):
                words = re.sub(r"[_-]", " ", file[1])  # "plan_notes.py" is the plan notes
            elif shape.fontFixedPitch() and (CAMEL.search(words) or not PLAIN_WORDS.fullmatch(words.strip())):
                words = " "
            made.append(words)
        at += 1
    return clean("".join(made), arabic)


def _sentences(text: str) -> list[tuple[int, int]]:
    """Where the sentences of a paragraph begin and end."""
    found, start = [], 0
    for gap in SENTENCE.finditer(text):
        end = gap.start() + len(gap[0].rstrip()) if gap[0].strip() else gap.start()
        last = text[start:end].rsplit(None, 1)[-1:] or [""]
        if last[0].lower().lstrip("(") in SHORT_FORMS or re.fullmatch(r"\d{1,3}\.", text[start:end].strip()):
            continue
        found.append((start, end))
        start = gap.end()
    return [(start, end) for start, end in [*found, (start, len(text.rstrip()))] if text[start:end].strip()]


def _rows(table: QTextTable, part: Part, head: bool) -> list[tuple[str, tuple[tuple[int, int], ...]]]:
    """Each row as one sentence: its first cell, then every other one with the name of its column."""
    def cell(row: int, column: int) -> tuple[str, tuple[int, int]]:
        at, words, block = table.cellAt(row, column), [], None
        block, last = at.firstCursorPosition().block(), at.lastCursorPosition().position()
        while block.isValid() and block.position() <= last:
            words.append(_spoken(block, 0, block.length(), arabic))
            block = block.next()
        return " ".join(word for word in words if word), (part.start + at.firstPosition(), part.start + last)

    arabic = is_arabic(" ".join(table.cellAt(0, column).firstCursorPosition().block().text() for column in range(table.columns())))
    names = [cell(0, column)[0].rstrip(".:") for column in range(table.columns())] if head else [""] * table.columns()
    made = []
    for row in range(int(head), table.rows()):
        said, spans = [], []
        for column in range(table.columns()):
            words, span = cell(row, column)
            if span[1] > span[0]:
                spans.append(span)
            if _said(words):
                said.append(f"{names[column]} {words}".strip().rstrip(".,") if column else words.rstrip(".,:"))
        if said:
            made.append((_ended(("، " if is_arabic(" ".join(said)) else ", ").join(said)), tuple(spans)))
    return made


def _part_pieces(part: Part, code_says: str) -> list[Piece]:
    pieces: list[Piece] = []

    def add(words: str, *spans: tuple[int, int]) -> None:
        if _said(words) and spans:
            pieces.append(Piece(_ended(words), spans))

    block, code_from, table_now = part.document.begin(), -1, None
    while block.isValid():
        text, at = units(block.text()).replace("\u2028", "\n").replace("\u00a0", " "), part.start + block.position()
        if part._is_code(block):
            code_from = at if code_from < 0 else code_from
            if not part._is_code(block.next()):
                add(code_says, (code_from, at + len(text)))
                code_from = -1
            block = block.next()
            continue
        table = QTextCursor(block).currentTable()
        if table is not None:
            if table_now is None or table != table_now:
                for words, spans in _rows(table, part, part.special != "no-head"):
                    add(words, *spans)
            table_now, block = table, block.next()
            continue
        if block.blockFormat().headingLevel():
            add(re.sub(r"^(\d+(?:\.\d+)*)[.)]\s+", r"\1, ", _spoken(block, 0, len(text))), (at, at + len(text.rstrip())))
        elif text.strip():
            listed = block.textList()
            numbered = listed is not None and listed.format().style() == QTextListFormat.Style.ListDecimal
            for index, (start, end) in enumerate(_sentences(text)):
                words = _spoken(block, start, end)
                if numbered and not index and _said(words):
                    words = f"{listed.itemNumber(block) + max(1, listed.format().start())}{'،' if is_arabic(words) else ','} {words}"
                add(words, (at + start, at + end))
        block = block.next()
    return pieces


# What only Markdown has: a table, a heading, a list, bold, code, a link with a name.
MARKDOWN = re.compile(r"^\s*(?:\||#{1,6}\s|[-*+]\s|\d{1,2}[.)]\s)|\*\*|`|\]\(", re.MULTILINE)


def for_the_ear(text: str) -> str:
    """A text that a program wants spoken, without the signs of Markdown. A plain text stays as it is, and costs nothing."""
    return (Script(Reading({"document": text})).whole() or text) if MARKDOWN.search(text) else text


class Script:
    """A text as it is read. Its parts are only made into sentences when the voice comes to them."""

    def __init__(self, reading: Reading) -> None:
        self._reading = reading
        self._made: dict[int, list[Piece]] = {}
        self._code_says = "هنا فيه كود." if is_arabic(reading.text[:4000]) else "Here is some code."
        self.sections = [Section(" ".join(words_of(words).split()), level, at) for at, words, level in reading.paragraphs() if level]
        self._starts = [section.start for section in self.sections]
        self.end = len(reading.text)  # behind the last letter

    def _of(self, part: int) -> list[Piece]:
        if part not in self._made:
            self._made[part] = _part_pieces(self._reading.parts[part], self._code_says)
        return self._made[part]

    def whole(self) -> str:
        """Everything that is said, in one text."""
        return " ".join(piece[0] for part in range(len(self._reading.parts)) for piece in self._of(part))

    def piece(self, at: Spot) -> Piece:
        return self._of(at[0])[at[1]]

    def _from(self, part: int, index: int) -> Spot | None:
        while part < len(self._reading.parts):
            if index < len(self._of(part)):
                return part, index
            part, index = part + 1, 0
        return None

    def first(self, place: int = 0) -> Spot | None:
        """The first sentence from this place in the text on."""
        part = self._reading.part_at(place) if self._reading.parts else 0
        return self._from(part, next((at for at, piece in enumerate(self._of(part)) if piece.start >= place), len(self._of(part)))) if self._reading.parts else None

    def after(self, at: Spot) -> Spot | None:
        return self._from(at[0], at[1] + 1)

    def section_at(self, place: int) -> int:
        """The heading above this place, -1 for none."""
        return bisect_right(self._starts, place) - 1

    def end_of(self, section: int) -> int:
        """Where a section ends, with the ones inside it."""
        level = self.sections[section].level
        return next((each.start for each in self.sections[section + 1:] if each.level <= level), self.end)


def _alike(words: str) -> str:
    return " ".join(re.findall(r"\w+", words.casefold()))


def section_named(sections: list[Section], name: str) -> int | None:
    """The heading that is meant, which may be said a little differently."""
    wanted, names = _alike(name), [_alike(section.title) for section in sections]
    if not wanted:
        return None
    without = [re.sub(r"^[\d ]+", "", each) for each in names]  # "2. Costs" is also "Costs"
    for fits in (lambda at: wanted in (names[at], without[at]), lambda at: without[at].startswith(wanted), lambda at: f" {wanted} " in f" {names[at]} "):
        if (found := next((at for at in range(len(names)) if fits(at)), None)) is not None:
            return found
    close = [SequenceMatcher(None, wanted, each).ratio() for each in without]
    best = max(range(len(close)), key=close.__getitem__, default=None)
    return best if best is not None and close[best] >= 0.7 else None


# ---- reading ----

class ReadAloud(QObject):
    """The one text that is read now. Everything here runs on the window's thread."""

    changed = Signal()  # it began, paused, went on or ended
    moved = Signal()  # another sentence is heard

    def __init__(self) -> None:
        super().__init__()
        # Set by the app. `say(words, about)` queues one sentence, `hush` stops the voice without a call of `stopped`, `others` is
        # true while a reply is spoken.
        self.say: Callable[[str, dict], Any] = lambda words, about: None
        self.hush: Callable[[], Any] = lambda: None
        self.others: Callable[[], bool] = lambda: False
        self.on_state: Callable[[dict | None], Any] = lambda state: None  # what programs may know, on every change and sentence
        self.state = OFF
        self.request: dict = {}
        self.script: Script | None = None
        self.at: Spot | None = None  # the sentence that is heard now
        self.last = 0  # the place in the text where the reading ends
        self.only: int | None = None  # one section is read, not the rest of the text
        self._turn = 0  # sentences of an older start do not count
        self._next: Spot | None = None  # the first one the voice does not have yet
        self._ahead = 0  # so many it has beside the one that is heard
        self._failed = 0
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(AFTER_OTHERS_MS)
        self._soon.timeout.connect(self._feed)

    # ---- what the owner or a program wants ----

    def load(self, request: dict, reading: Reading | None = None) -> None:
        """The text to read. The same one keeps its place."""
        if self.reads(request):
            return
        self.close()
        self.request = request
        self.script = Script(reading or Reading(request))

    @property
    def sections(self) -> list[Section]:
        return self.script.sections if self.script is not None else []

    def reads(self, request: dict) -> bool:
        return bool(self.request) and (self.request["id"], self.request["version"]) == (request.get("id"), request.get("version"))

    def start(self, section: int | None = None, only: bool = False, wait: bool = False) -> None:
        """From the start or from a heading to the end; `only`: just that section, with the ones inside it. `wait`: a reply that is
        spoken now is not cut off."""
        if self.script is not None:
            self.only = section if only else None
            self._begin(self.script.first(self.sections[section].start if section is not None else 0),
                        self.script.end_of(section) if only and section is not None else self.script.end, wait)

    def _begin(self, at: Spot | None, last: int, wait: bool = False) -> None:
        if at is None:
            return
        self._turn += 1  # what is stopped now is not the reading that begins
        if self.state == READING or not (wait and self.others()):
            self.hush()
        self.at = self._next = at
        self.last, self._failed, self._ahead = last, 0, 0
        self._be(READING)
        self._feed()
        self.moved.emit()

    def pause(self) -> None:
        if self.state == READING:
            self._stop(PAUSED)

    def _stop(self, state: str) -> None:
        self._turn += 1
        self._soon.stop()
        self.hush()
        self._be(state)

    def go_on(self) -> None:
        """After a pause from the beginning of the sentence; after a section with what follows it."""
        if self.state in (PAUSED, FAILED):
            self._begin(self.at, self.last)
        elif self.can_go_on:
            at, self.only = self.script.first(self.last), None
            self._begin(at, self.script.end)

    @property
    def can_go_on(self) -> bool:
        """Something follows the section that was read."""
        return self.state == ENDED and self.last < self.script.end

    def again(self) -> None:
        """The section that is read now once more, and then on as before."""
        if self.state == ENDED:
            self.start(self.only, only=self.only is not None)
        elif self.script is not None:
            self._begin(self.script.first(self.sections[self.section].start if self.section >= 0 else 0), self.last)

    def toggle(self) -> None:
        if self.state == READING:
            self.pause()
        elif self.state in (PAUSED, FAILED):
            self.go_on()
        else:
            self.start()

    def close(self) -> None:
        """The window shows something else, or the owner has heard enough."""
        if self.state == READING:
            self._turn += 1
            self.hush()
        self._soon.stop()
        was, self.state, self.request, self.script, self.at, self.only = self.state, OFF, {}, None, None, None
        if was:
            self._tell()
            self.changed.emit()

    # ---- where it is ----

    @property
    def piece(self) -> Piece | None:
        return self.script.piece(self.at) if self.state in (READING, PAUSED, FAILED) else None

    @property
    def section(self) -> int:
        """The heading above what is heard, -1 for none."""
        return -1 if not self.state else self.only if self.state == ENDED and self.only is not None else self.script.section_at(self.script.piece(self.at).start)

    @property
    def heading(self) -> str:
        return self.sections[self.section].title if self.section >= 0 else ""

    # ---- what the voice tells ----

    def _mine(self, about: dict) -> bool:
        return about.get("reading") == self._turn and self.state == READING

    def placed(self, about: dict) -> None:
        """A sentence begins to sound."""
        if self._mine(about):
            self._failed = 0
            if about["piece"] != self.at:
                self.at = about["piece"]
                self.moved.emit()
                self._tell()
            self._feed()

    def done(self, about: dict, status: str) -> None:
        """The voice is through with something: a sentence of the text, or a reply that stood between two of them."""
        if self.state != READING:
            return
        if not self._mine(about):
            if not about.get("reading"):
                self._soon.start()
            return
        if status == "interrupted":
            return  # `stopped` tells it
        self._ahead -= 1
        self._failed = self._failed + 1 if status == "failed" else 0
        following = self.script.after(about["piece"])
        if self._failed >= MOST_FAILED:
            self._stop(FAILED)
        elif following is None or self.script.piece(following).start >= self.last:
            self._be(ENDED)
        else:
            self._feed()

    def stopped(self) -> None:
        """The voice was stopped, not from here: the owner speaks, pressed Escape, or a program wants to say something at once."""
        if self.state == READING:
            self._turn += 1
            self._soon.stop()
            self._be(PAUSED)

    def _feed(self) -> None:
        if self.state != READING or self.others():
            return
        while self._ahead < AHEAD and self._next is not None and (piece := self.script.piece(self._next)).start < self.last:
            at, self._next = self._next, self.script.after(self._next)
            self._ahead += 1
            self.say(piece.words, {"voice_only": True, "reading": self._turn, "piece": at})

    def _be(self, state: str) -> None:
        self.state = state
        self._tell()
        self.changed.emit()

    def _tell(self) -> None:
        self.on_state(None if not self.state else {"id": self.request["id"], "state": self.state, **({"heading": self.heading} if self.heading else {}),
                                                   **({"sentence": self.piece.words} if self.piece is not None else {})})
