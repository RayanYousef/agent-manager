"""Notes on a plan or a report: the bar beside a selection, the card to write in, the list of all notes, and what became of them.

Behaviour, words and keys follow the notes of the owner's Planning plugin for DeepSeek Harness: C comment, R change to, D remove,
A question, V good, X not good; Enter ends a note, Shift+Enter begins a new line, Ctrl+Enter sends everything.

Nothing is kept here: every note is in the store (reviews.py) from the moment it is made, and its words follow the typing. A note is
never an approval of the whole plan.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import reviews
from plan_text import CHANGED, COLOURS, GONE, PlanText, Reading, became
from review_parts import GHOST, PLAIN, Box, Pill, empty, named, several, text

NAMES = {reviews.COMMENT: "Comment", reviews.REPLACE: "Change to", reviews.DELETE: "Remove", reviews.QUESTION: "Question", reviews.APPROVE: "Good",
         reviews.REJECT: "Not good"}
KEYS = {0x43: reviews.COMMENT, 0x52: reviews.REPLACE, 0x44: reviews.DELETE, 0x41: reviews.QUESTION, 0x56: reviews.APPROVE, 0x58: reviews.REJECT}  # the places of C R D A V X
HINTS = {reviews.COMMENT: "Your comment. Type it or say it, then press Enter", reviews.REPLACE: "The text to use instead, then press Enter",
         reviews.QUESTION: "What do you want to know? Then press Enter"}
TIPS = {reviews.COMMENT: "Say something about this part", reviews.REPLACE: "Write what should stand here instead", reviews.DELETE: "This part should go",
        reviews.QUESTION: "Ask something about this part", reviews.APPROVE: "This part is good. It does not approve the plan",
        reviews.REJECT: "I do not agree with this part"}
SHORT = 90  # letters of a part in a list
HIGHEST = 230  # of the open list
AT_FIRST = 30  # notes on the text before that are shown at once; a click shows the others


def short(words: str, most: int = SHORT) -> str:
    words = " ".join(words.split())
    return words if len(words) <= most else f"{words[:most - 1].rstrip()}…"


class Dot(QWidget):
    """The colour of a kind of note."""

    def __init__(self, kind: str) -> None:
        super().__init__()
        self._colour = QColor(COLOURS[kind])
        self.setFixedSize(10, 18)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._colour)
        p.drawEllipse(QPointF(5, self.height() / 2), 4, 4)


class _Floating(QFrame):
    """Something small that stands over the text."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("floating")
        self.setStyleSheet("QFrame#floating { background: #1B202C; border: 1px solid #38435B; border-radius: 11px; }")
        self.setCursor(Qt.ArrowCursor)
        self.setAttribute(Qt.WA_NoMousePropagation, True)
        self.hide()

    def stand(self, text_widget: PlanText, start: int, end: int) -> None:
        """Below the part it is about, or above it when there is no room; always inside what is seen from left to right."""
        self.adjustSize()
        place, (top, edge) = text_widget.bounds(start, end), text_widget.sight()
        last = text_widget.line_at(end)
        x = min(max(8, round(last.x()) - self.width() // 2), text_widget.width() - self.width() - 8)
        y = place.bottom() + 7
        if y + self.height() > round(edge) + 14 and place.top() - self.height() - 7 >= max(0, top):
            y = place.top() - self.height() - 7
        text_widget.make_room(y + self.height() + 8)  # else the end of the text would cut it off
        self.move(max(8, x), y)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self.isHidden():  # itself, not the window around it
            self.parentWidget().make_room(0)


class NoteBar(_Floating):
    """What can be done with the selected part."""

    picked = Signal(str)

    def __init__(self, parent: QWidget, scale: float) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(6, 6, 6, 6)
        self._grid.setSpacing(5)
        self._buttons: list[Pill] = []
        letters = {kind: chr(native) for native, kind in KEYS.items()}
        for kind in reviews.NOTES:
            thumb = {reviews.APPROVE: "good", reviews.REJECT: "bad"}.get(kind, "")
            made = Pill("" if thumb else NAMES[kind], ("#202634", "#2E3648", QColor(COLOURS[kind]).lighter(135).name()), thumb, letters[kind], high=round(30 * scale), size=13 * scale, keyboard=True)
            made.setToolTip(f"{TIPS[kind]} ({letters[kind]})")
            made.setAccessibleName(NAMES[kind])
            made.clicked.connect(lambda _on=False, kind=kind: self.picked.emit(kind))
            self._buttons.append(made)
        self._across = 0
        self._arrange(len(self._buttons))

    def _arrange(self, across: int) -> None:
        if across != self._across:
            self._across = across
            for made in self._buttons:
                self._grid.removeWidget(made)
            for at, made in enumerate(self._buttons):
                self._grid.addWidget(made, at // across, at % across)

    def stand(self, text_widget: PlanText, start: int, end: int) -> None:
        sizes, room = [made.sizeHint().width() + 5 for made in self._buttons], text_widget.width() - 16
        wide = lambda across: sum(max(sizes[column::across]) for column in range(across)) + 12
        self._arrange(next((across for across in (6, 3) if wide(across) <= room), 2))
        self._grid.activate()
        super().stand(text_widget, start, end)


class NoteCard(_Floating):
    """One note: its words, and the buttons to end or remove it."""

    WIDE = 380

    def __init__(self, parent: QWidget, note: dict, locked: bool, scale: float) -> None:
        super().__init__(parent)
        self.note, self.box = note, None
        self.setFixedWidth(round(self.WIDE * min(scale, 1.2)))
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 9, 9, 9)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(Dot(note["kind"]))
        head.addWidget(text(NAMES[note["kind"]], "name", wrap=False))
        head.addStretch(1)
        self.remove, self.done = (Pill(words, GHOST if words == "Remove note" else PLAIN, high=round(27 * scale), size=12 * scale, keyboard=True) for words in ("Remove note", "Done"))
        for made in (self.remove, self.done):
            made.setVisible(not locked or made is self.done)
            head.addWidget(made)
        column.addLayout(head)
        if note["kind"] in reviews.WRITTEN:
            self.box = Box(note["text"], HINTS[note["kind"]], f"{NAMES[note['kind']]}: {short(note['quote'])}")
            self.box.setReadOnly(locked)
            column.addWidget(self.box)


class NotedText(PlanText):
    """The text with its notes. It reports what the owner does; the window keeps it in the store and calls `show_state`."""

    added = Signal(str, int, int)  # the kind, from, to
    wrote = Signal(str, str)  # the note, its words
    removed = Signal(str)
    left = Signal()  # the owner is done with a note: the keyboard goes back to the window
    writing = Signal()  # the box of a note opened or has grown: it may stand below what is seen

    def __init__(self, request: dict, scale: float = 1) -> None:
        super().__init__(request, scale, "The plan" if request.get("plan") else "The report")
        self.keep: Callable[[], None] = lambda: None  # what was typed a moment ago goes into the store, and comes back with `show_state`
        self.notes: list[dict] = []
        self.gone: list[str] = []  # notes whose part is no longer in the text
        self.locked = False
        self.card: NoteCard | None = None
        self.bar = NoteBar(self, scale)
        self.bar.picked.connect(self._pick)
        self.chosen.connect(self._offer)
        self.pressed.connect(self._press)
        self.ready.connect(self._stand)
        self.moved.connect(self._stand)

    # ---- the newest state ----

    def show_state(self, request: dict) -> None:
        locked = request["state"] != reviews.WAITING
        if locked != self.locked:
            self.locked = locked
            self.close_card()
        if request["notes"] is not self.notes:
            self.notes = request["notes"]
            self.gone = self.show_notes(self.notes)
            if self.card is not None and not any(note["id"] == self.card.note["id"] for note in self.notes):
                self.close_card()
        if self.locked:
            self.bar.hide()

    # ---- the bar ----

    def _offer(self, start: int, end: int) -> None:
        self.close_card()
        if not self.locked and end - start <= reviews.MOST_QUOTE:
            self.bar.stand(self, start, end)
            self.bar.show()
            self.bar.raise_()

    def _pick(self, kind: str) -> None:
        start, end = self.selection
        self.bar.hide()
        if end > start:
            self.select(0, 0)
            self.added.emit(kind, start, end)

    def _press(self, note_id: str) -> None:
        self.bar.hide()
        if note_id:
            self.open_card(note_id, focus=not self.locked)
        else:
            self.close_card()
            self.left.emit()

    def put_down(self) -> None:
        """The owner went on to something else: the keys of the bar no longer mean this part."""
        if not self.bar.isHidden():
            self.bar.hide()
            self.select(0, 0)

    def key(self, native: int) -> bool:
        """A key of the bar, while it is open."""
        if self.bar.isHidden() or native not in KEYS:
            return False
        self._pick(KEYS[native])
        return True

    def escape(self) -> bool:
        """Closes the bar or the card. False when there was neither."""
        if self.bar.isHidden() and self.card is None:
            return False
        self.bar.hide()
        self.select(0, 0)
        if self.card is not None:
            self._escaped()
        return True

    # ---- the card ----

    def open_card(self, note_id: str, focus: bool = False, cursor: int = -1) -> bool:
        self.keep()  # else it could show older words than the owner has just typed
        note = next((note for note in self.notes if note["id"] == note_id), None)
        mark = next((mark for mark in self.marks if mark.id == note_id), None)
        self.close_card()
        if note is None or mark is None:
            return False
        card = self.card = NoteCard(self, note, self.locked, self.scale)
        card.remove.clicked.connect(lambda _on=False: self._remove(note_id))
        card.done.clicked.connect(lambda _on=False: self._done())
        if card.box is not None:
            card.box.written.connect(lambda words: self.wrote.emit(note_id, words))
            card.box.done.connect(self._done)
            card.box.left.connect(self._escaped)
            card.box.document().documentLayout().documentSizeChanged.connect(lambda _size: self._grew())
        self.show_now(note_id)
        card.show()
        self._stand()
        card.raise_()
        if focus and card.box is not None:
            card.box.setFocus(Qt.OtherFocusReason)
            at = card.box.textCursor()
            at.setPosition(min(cursor, len(card.box.toPlainText()))) if cursor >= 0 else at.movePosition(at.MoveOperation.End)
            card.box.setTextCursor(at)
            self.writing.emit()
        return True

    def _grew(self) -> None:
        self._stand()
        if self.card is not None and self.card.box is not None and self.card.box.hasFocus():
            self.writing.emit()

    def _stand(self) -> None:
        """The card stays at its part, also when the text above it got another height or its box has grown."""
        if self.card is not None and (mark := next((mark for mark in self.marks if mark.id == self.card.note["id"]), None)) is not None:
            self.card.stand(self, mark.start, mark.end)
        elif self.bar.isVisible():
            self.bar.stand(self, *self.selection)

    def close_card(self) -> None:
        card, self.card = self.card, None
        self.show_now("")
        if card is not None:
            card.hide()
            card.deleteLater()

    def _done(self) -> None:
        self.close_card()
        self.left.emit()

    def _escaped(self) -> None:
        """Escape in an empty note takes it back."""
        card = self.card
        if card is not None and card.box is not None and not card.box.toPlainText().strip() and not self.locked:
            self._remove(card.note["id"])
        else:
            self._done()

    def _remove(self, note_id: str) -> None:
        self.close_card()
        self.removed.emit(note_id)
        self.left.emit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "bar"):
            self._stand()


# ---- all notes ----

class NoteLine(QWidget):
    """One note in the list. A click goes to its part."""

    def __init__(self, note: dict, gone: bool, locked: bool, pick: Callable[[], None], remove: Callable[[], None], scale: float) -> None:
        super().__init__()
        self._pick, self.note = pick, note
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        row.setSpacing(8)
        row.addWidget(Dot(note["kind"]), 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(text(f"{NAMES[note['kind']]}: “{short(note['quote'])}”", "small"))
        self._written = text("", "body")
        words.addWidget(self._written)
        self.write(note)
        if gone:
            words.addWidget(text("This part is no longer in the text. The note goes along anyway.", "warn"))
        for at in range(words.count()):
            words.itemAt(at).widget().setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addLayout(words, 1)
        if not locked:
            made = Pill("", (None, None, "#9CA7BC"), "no", high=round(26 * scale), keyboard=True)
            made.setToolTip("Remove note")
            made.setAccessibleName("Remove note")
            made.clicked.connect(lambda _on=False: remove())
            row.addWidget(made, 0, Qt.AlignTop)

    def write(self, note: dict) -> None:
        """The words of the note as they are now."""
        self.note = note
        self._written.setText(short(note["text"], 220))
        self._written.setVisible(bool(note["text"].strip()))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pick()

    def enterEvent(self, _event) -> None:
        self.update()

    leaveEvent = enterEvent

    def paintEvent(self, _event) -> None:
        if self.underMouse():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(147, 197, 253, 18))
            p.drawRoundedRect(QRectF(self.rect()), 7, 7)


class NotesStrip(QWidget):
    """All notes above the foot: a line that opens the list. It is only there while there are notes."""

    picked = Signal(str)
    removed = Signal(str)

    def __init__(self, scale: float = 1, room: int = 0) -> None:
        super().__init__()
        self._scale, self._shown, self.opened = scale, (), False
        self._lines: dict[str, NoteLine] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(max(16, room), 6, max(16, room), 6)
        column.setSpacing(4)
        self.fold = Pill("", GHOST, "next", high=round(28 * scale), size=12 * scale, keyboard=True)
        self.fold.clicked.connect(lambda _on=False: self.open(not self.opened))
        column.addWidget(self.fold, 0, Qt.AlignLeft)
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._area.setFrameShape(QFrame.NoFrame)
        self._area.setFocusPolicy(Qt.NoFocus)
        self._area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._area.viewport().setAutoFillBackground(False)
        holder = QWidget()
        self._area.setWidget(holder)
        holder.setAutoFillBackground(False)
        self._rows = QVBoxLayout(holder)
        self._rows.setContentsMargins(0, 0, 4, 0)
        self._rows.setSpacing(2)
        self._area.hide()
        column.addWidget(self._area)
        self.hide()

    def open(self, on: bool) -> None:
        self.opened = on
        self._shown = ()
        self.show_state(*self._last)

    _last: tuple = ({"notes": [], "state": reviews.WAITING}, [])

    def show_state(self, request: dict, gone: list[str]) -> None:
        self._last = (request, gone)
        notes, locked = request["notes"], request["state"] != reviews.WAITING
        self.setVisible(bool(notes))
        self.fold.set(several(len(notes), "note") + (f", {len(gone)} without its part" if gone else ""))
        self.fold.sign = "down" if self.opened else "next"
        self.fold.update()
        self._area.setVisible(self.opened and bool(notes))
        shown = (tuple((note["id"], note["kind"], note["quote"], note["start"]) for note in notes), tuple(gone), locked, self.opened)
        if not self.opened:
            return
        if shown == self._shown:  # only what was typed in one of them
            changed = [note for note in notes if self._lines[note["id"]].note is not note]
            for note in changed:
                self._lines[note["id"]].write(note)
            if changed:
                self._fit()
            return
        self._shown = shown
        empty(self._rows)
        self._lines = {}
        for note in sorted(notes, key=lambda note: note["start"]):
            made = NoteLine(note, note["id"] in gone, locked, lambda key=note["id"]: self.picked.emit(key), lambda key=note["id"]: self.removed.emit(key), self._scale)
            self._lines[note["id"]] = made
            self._rows.addWidget(made)
            made.show()  # what is not shown yet has no height
        self._rows.addStretch(1)
        self._fit()

    def _fit(self) -> None:
        if self.opened and self._rows.count():
            wide = max(200, self.width() - self.layout().contentsMargins().left() - self.layout().contentsMargins().right() - 10)
            self._area.setFixedHeight(min(HIGHEST, self._rows.totalHeightForWidth(wide) + 4))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != self.width():
            self._fit()


# ---- a new version ----

class Changes(QFrame):
    """At the top of a new version: each note on the text before, and what stands there now."""

    show_place = Signal(int)

    def __init__(self, before: dict, notes: list[dict], now: Reading, replies: list[dict], scale: float = 1) -> None:
        super().__init__()
        self.setObjectName("card")
        self._said, self._scale = {reply["note"]: reply["text"] for reply in replies}, scale
        found = became(Reading(before), now, notes)
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 11, 12, 13)
        column.setSpacing(9)
        head = QHBoxLayout()
        head.addWidget(text(f"What became of your {several(len(notes), 'note')}", "blockHead", wrap=False))
        head.addStretch(1)
        self.fold = Pill("Hide", GHOST, high=round(27 * scale), size=12 * scale, keyboard=True)
        head.addWidget(self.fold)
        column.addLayout(head)
        self.rows = QWidget()
        self._rows = QVBoxLayout(self.rows)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(10)
        self._add(found[:AT_FIRST])
        if others := found[AT_FIRST:]:
            more = Pill(f"Show the other {len(others)}", GHOST, high=round(27 * scale), size=12 * scale, keyboard=True)
            more.clicked.connect(lambda _on=False: (more.hide(), self._add(others)))
            self._rows.addWidget(more, 0, Qt.AlignLeft)
        column.addWidget(self.rows)
        self.fold.clicked.connect(lambda _on=False: self._fold())

    def _add(self, found: list[tuple[dict, str, str, int]]) -> None:
        said, scale = self._said, self._scale
        for note, state, words, at in found:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(Dot(note["kind"]), 0, Qt.AlignTop)
            inside = QVBoxLayout()
            inside.setSpacing(2)
            inside.addWidget(text(f"{NAMES[note['kind']]}: “{short(note['quote'], 160)}”", "small", select=True))
            if note["text"].strip():
                inside.addWidget(text(named("You wrote", note["text"].strip()), "body", select=True))
            if state == CHANGED:
                inside.addWidget(text(named("Now", short(words, 400)), "ok", select=True))
            else:
                inside.addWidget(text("This part is gone." if state == GONE else "This part is as it was.", "ok" if state == GONE and note["kind"] == reviews.DELETE else "soft"))
            if note["id"] in said:
                inside.addWidget(text(named("Answer", said[note["id"]]), "body", select=True))
            row.addLayout(inside, 1)
            if at >= 0:
                made = Pill("Show", GHOST, high=round(27 * scale), size=12 * scale, keyboard=True)
                made.clicked.connect(lambda _on=False, at=at: self.show_place.emit(at))
                row.addWidget(made, 0, Qt.AlignTop)
            self._rows.addLayout(row)

    def _fold(self) -> None:
        self.rows.setVisible(self.rows.isHidden())
        self.fold.set("Show" if self.rows.isHidden() else "Hide")
