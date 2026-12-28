"""The review window: the owner answers what programs ask, in one of three looks.

- "desk": every request on the left with its session and its own questions under it, the open one on the right. The default.
- "list": one request, all its points in one long list.
- "one": one point at a time, with large buttons.

A plan or a report stands above the points, as one text on which the owner leaves notes (plan_text.py, plan_notes.py). In "one" it is
the first page.

All three draw the same `ReviewStore` and keep nothing themselves, so changing the look loses nothing: the switch in the header
builds the other look at the same point (`Place`). In full size every look is built again with larger letters and with a column
at the side, so that the lines stay short enough to read. The window opens without
taking the keyboard (see waiting.py for when it opens at all). The look follows design/design-spec.md, section "Review window".
"""
from __future__ import annotations

import time
from html import escape
from typing import Callable, NamedTuple

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPen, QScreen, QTextCursor
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

import reviews
from assistant_window import Flow
from directions import apart, on_button, right_to_left
from names import APP_NAME
from plan_notes import Changes, NotedText, NotesStrip
from read_aloud import ENDED, FAILED, OFF, PAUSED, READING as READS, ReadAloud
from review_ask import Asker
from review_parts import (AMBER, ASIDE_SAYS, BLUE, DISMISS_SAYS, GHOST, GREEN, LATER_SAYS, PLAIN, RED, SEND, SHADE, VIOLET, BigPoint, Box, Frame, Mark, Pill, Point,
                          Row, WhoLine, again_words, clock, day_of, empty, ended_words, later_menu, line, mark_of, several, sheet, text, tip)
from plan_text import SPOKEN, TOP
from reviews import ReviewStore
from ui_widgets import Menu


class Look(NamedTuple):
    name: str
    size: QSize
    least: QSize
    note: str
    scale: float  # in full size: how much larger the letters are
    most: int  # and how wide the points get at most, so that the eye finds the next line


class Place(NamedTuple):
    """Where the owner is in a request, for when the window is built again."""

    now: str = ""  # the point the keys work on, or a page of the look "one"
    seen: bool = True  # it was in sight
    top: str = ""  # the first point in sight; "" at the very top
    offset: int = 0  # and how far below the edge it began
    box: str = ""  # what the owner was writing in: "answer", "details", "comment" or "note"
    cursor: tuple[int, int] = (0, 0)
    item: dict | None = None  # and the point as it was drawn while they wrote
    filter: str = "All"
    chosen: frozenset[str] = frozenset()
    text: tuple[int, int] | None = None  # in the plan or report: the first letter in sight, and how far below the edge
    note: str = ""  # the note whose card is open


DESK, LIST, ONE = "desk", "list", "one"
LOOKS = {
    DESK: Look("Desk", QSize(1000, 690), QSize(760, 480), "All requests on the left, each with its workspace, its session and its own questions. The open one is on the right, with its report or plan.", 1.15, 1060),
    LIST: Look("List", QSize(780, 680), QSize(620, 460), "One request with all its points in one list. Good for going through many points quickly.", 1.15, 1060),
    ONE: Look("One at a time", QSize(660, 740), QSize(610, 480), "One point fills the window, with large buttons. It goes on to the next one by itself.", 1.25, 900),
}
SIGN_ROOM = 80  # in full size: room for the round sign at the lower right corner
SIDE = 350  # the column on the left in full size
READING = 900  # the widest a plan or a report gets in full size; a paragraph of the other texts gets 780
CLEAR_MS = 250
AT_ONCE = 8  # rows made before the window is seen; the others follow
STEP_SECONDS = 0.008  # how long the making of rows may take at a time
TYPED_MS = 400  # what is typed is kept this long after the last key, and at once before anything else happens
TYPED_MOST = 1.0  # seconds: also while the owner types on and on, in case the app is killed
LOOK_SECONDS = 0.5  # what a program changed must have been on the screen for so long before Send counts
NEXT_MS = 220  # in "one": how long the chosen answer is seen before the next point comes
OUTLINE = 6  # so many questions stand under a request; of a longer one its groups, or the first few
READ_SECONDS = 2.0  # a report that was open for so long is read when the owner closes it
AWAY_AT_ONCE = 40  # so many cards of the section "Set aside" are made at a time
REPORT, SUMMARY = "#report", "#summary"  # pages of the look "one" that are no point
ALL, OPEN, NO = "All", "Open", "No"
Y_KEY, N_KEY, D_KEY, Z_KEY, O_KEY, E_KEY, P_KEY = 0x59, 0x4E, 0x44, 0x5A, 0x4F, 0x45, 0x50  # Windows' names for the places of these keys: they also work with the Arabic keyboard


def kind_of(request: dict) -> str:
    """In a word what it is, for the small label above its title."""
    kinds = {item["kind"] for item in request["items"]}
    return "Plan" if reviews.STEP in kinds or request.get("plan") else "Report" if reviews.has_text(request) else "Question" if len(request["items"]) == 1 else "List" if len(request["items"]) > 8 else "Questions"


class Short(QWidget):
    """A text in one line, cut at its end when there is no room."""

    def __init__(self, words: str, colour: str, size: int = 13, bold: bool = False, left: bool = False) -> None:
        """`left`: our own words, with a name in them that may be Arabic."""
        super().__init__()
        self.words, self._colour, self._left = words, colour, left
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(size)
        self._font.setWeight(QFont.DemiBold if bold else QFont.Normal)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(QFontMetrics(self._font).height() + 2)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set(self, words: str | None = None, colour: str | None = None) -> None:
        self.words, self._colour = self.words if words is None else words, colour or self._colour
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(QFontMetrics(self._font).horizontalAdvance(self.words) + 2, self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(20, self.height())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setFont(self._font)
        p.setPen(QColor(self._colour))
        words = " ".join(self.words.split())
        shown = QFontMetrics(self._font).elidedText(words, Qt.ElideRight, self.width())
        right = right_to_left(words) and not self._left
        p.drawText(self.rect(), Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft) | Qt.AlignAbsolute, on_button(shown) if right else shown)


# ---- the whole request as one list (looks A and C) ----

class Stack(QWidget):
    """Rows below each other. Each has its height from itself, so a change in one row measures only that row: with Qt's own
    layout every answer in a list of 140 points measured all of them again, a tenth of a second each time."""

    def __init__(self, gap: int) -> None:
        super().__init__()
        self._gap = gap
        self._heights: dict[Row, int] = {}
        self._dirty: set[Row] = set()
        self.held: set[Row] = set()  # made above what the owner sees, and not in their place yet
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self.settle)

    def add(self, row: Row, seen: bool = True, hold: bool = False) -> None:
        row.installEventFilter(self)
        last = next(reversed(self._heights), None)
        self._heights[row] = 0
        if last is not None and last.number > row.number:  # with a filter the points that fit are made first
            self._heights = dict(sorted(self._heights.items(), key=lambda each: each[0].number))
        self._dirty.add(row)
        if hold and seen:
            self.held.add(row)
            row.move(0, -20_000)
        if seen:
            row.show()  # its style is made here, and not all at once later
            self._soon.start()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.LayoutRequest and watched in self._heights:
            self._dirty.add(watched)
            self._soon.start()
        return super().eventFilter(watched, event)

    def dirty(self, rows: set[Row]) -> None:
        self._dirty |= rows
        self.settle()

    def settle(self) -> None:
        """Puts every row in its place now."""
        self._soon.stop()
        wide, y, again = self.width(), 0, False
        now = {row for row in self._dirty if not row.isHidden()}  # a hidden one is measured when it is shown
        for row in now:
            row.layout().activate()
            self._heights[row] = max(row.heightForWidth(wide), row.minimumSizeHint().height())
        self._dirty -= now
        for row, high in self._heights.items():
            if row.isHidden() or row in self.held:
                continue
            y += self._gap if y else 0
            place = QRect(0, y, wide, high)
            if row.geometry() != place:
                again = again or row.y() > 0  # one that is only new needs no painting of the others
                row.setGeometry(place)
            y += high
        if self.minimumHeight() != y or self.maximumHeight() != y:
            self.setFixedHeight(y)
        if again:
            self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != self.width():
            self._dirty.update(self._heights)
            self.settle()

    def paintEvent(self, _event) -> None:
        if self._gap == 1:  # the lines between the rows
            p = QPainter(self)
            for row in self._heights:
                if not row.isHidden() and row.y() > 0:
                    p.fillRect(12, row.y() - 1, self.width() - 24, 1, QColor("#222836"))


class Section(QWidget):
    """A group of points: its name, how many are answered, "yes to these", and a card with the rows."""

    def __init__(self, name: str, title: str, steps: bool = False, scale: float = 1) -> None:
        super().__init__()
        self.name, self.steps = name, steps
        self.rows: list[Row] = []
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        self.head = QWidget()
        self.head.setFixedHeight(round(30 * scale))
        head = QHBoxLayout(self.head)
        head.setContentsMargins(2, 0, 2, 0)
        head.addWidget(text(title.upper(), "caption", wrap=False))
        head.addStretch(1)
        self.rest = Pill("", GHOST, high=round(28 * scale), size=13 * scale)
        head.addWidget(self.rest)
        self.count = text("", "clock", wrap=False)
        head.addWidget(self.count)
        column.addWidget(self.head)
        self.card = QFrame()
        if not steps:
            self.card.setObjectName("card")
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(*((0, 0, 0, 0) if steps else (1, 1, 1, 1)))
        self.stack = Stack(8 if steps else 1)
        inside.addWidget(self.stack)
        column.addWidget(self.card)

    def add(self, row: Row, seen: bool = True, hold: bool = False) -> None:
        self.rows.append(row)
        self.stack.add(row, seen, hold)

    def show_state(self, request: dict) -> None:
        if self.steps:
            self.rest.hide()
            self.count.setText("")
            return
        done, total = reviews.progress(request, self.name)
        left = len(reviews.for_rest(request, self.name)) if request["state"] == reviews.WAITING else 0
        self.count.setText(f"{done} / {total}")
        self.rest.set(f"Yes to these {left}")
        self.rest.setVisible(left > 1)


class Document(QScrollArea):
    """Everything of one request below each other. The rows are made step by step, so a long list opens at once.

    Built again at a place in the middle, the rows from there on are made first. Those above are made after them, out of sight,
    and get their place together: what the owner reads stays where it is.
    """

    made = Signal(Row)  # a new row, for the window to connect
    read = Signal(NotedText)  # the text of the request, for the window to connect
    rest = Signal(str)  # "yes to these" of a group

    def __init__(self, scale: float = 1, most: int = 0) -> None:
        super().__init__()
        self._scale, self._most = scale, most  # `most`: the widest the points get, 0 for no limit
        self._around = 0  # the number of the point it was built at
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self._holder = QWidget()
        self.setWidget(self._holder)
        self._holder.setAutoFillBackground(False)
        outer = QVBoxLayout(self._holder)
        outer.setContentsMargins(20, 14, 20, 18)
        outer.setSpacing(0)
        self._outer = outer
        self.top = QVBoxLayout()  # what the look puts above the points
        outer.addLayout(self.top)
        self._column = QVBoxLayout()
        self._column.setSpacing(12)
        outer.addLayout(self._column)
        outer.addStretch(1)
        self.request: dict = {}
        self.plan: NotedText | None = None
        self.rows: dict[str, Row] = {}
        self.sections: list[Section] = []
        self.filter = ALL
        self._chosen: set[str] = set()  # the points that fitted when the filter was picked
        self._queue: list[tuple[Section, dict, int]] = []
        self._later = QTimer(self)
        self._later.setInterval(5)
        self._later.timeout.connect(self._make_some)

    def resizeEvent(self, event) -> None:
        if self._most:
            room = side_room(self.width(), self._most)
            self._outer.setContentsMargins(room, 18, room, 24)
        super().resizeEvent(event)

    def load(self, request: dict, at: Place = Place(), again: bool = False) -> None:
        """`at`: where the owner was in the same request; `again`: `take_place` comes next."""
        self._later.stop()
        self.setUpdatesEnabled(False)
        empty(self._column)
        self.request, self.rows, self.sections, self._queue, self.filter, self._chosen = request, {}, [], [], at.filter, at.chosen & {item["id"] for item in request["items"]}
        self.plan = None
        if reviews.has_text(request):
            self.plan = NotedText(request, self._scale)
            self.plan.setMaximumWidth(READING if self._most else 16_777_215)
            self._column.addWidget(self.plan)
            self.read.emit(self.plan)
        by_group: dict[str, Section] = {}
        names = reviews.groups(request)
        for number, item in enumerate(request["items"], 1):
            steps = item["kind"] == reviews.STEP
            key = "#steps" if steps else item.get("group", "")
            if key not in by_group:
                title = "The steps. A comment is optional" if steps else key or ("Your answers" if names == [""] else "Other points")
                made = by_group[key] = Section(key, title, steps, self._scale)
                made.rest.clicked.connect(lambda _on=False, key=key: self.rest.emit(key))
                self.sections.append(made)
                self._column.addWidget(made)
            self._queue.append((by_group[key], item, number))
        self.nothing = text("No point fits here.", "soft")
        self.nothing.setAlignment(Qt.AlignCenter)
        self.nothing.hide()
        self._column.addWidget(self.nothing)
        self._around = next((number for _section, item, number in self._queue if item["id"] == at.top), 0)
        if self._around or self.filter != ALL:  # what is seen, then what follows, then what stands above, from below
            self._queue.sort(key=lambda each: (not self._shown(each[1]), each[2] < self._around, each[2] if each[2] >= self._around else -each[2]))
            self._fit_sections()
        self._make(1 if again else AT_ONCE)  # built again: `take_place` makes as many as are seen
        self.show_state(request)
        self.setUpdatesEnabled(True)

    def _shown(self, item: dict) -> bool:
        return self.filter == ALL or item["id"] in self._chosen

    def _fit_sections(self) -> None:
        """Only the groups with a point that fits the filter."""
        fits = {id(section) for section, item, _number in self._queue if self._shown(item)}
        for section in self.sections:
            section.setVisible(id(section) in fits or any(self._shown(row.item) for row in section.rows))
        self.nothing.setVisible(self.filter != ALL and not self._chosen)

    # ---- the place in it ----

    def _top_of(self, widget: QWidget) -> int:
        return widget.mapTo(self._holder, QPoint(0, 0)).y()

    def first_in_sight(self) -> tuple[str, int]:
        """The first point that is seen, and how far below the edge it begins. Nothing when only the top is seen."""
        edge, found = self.verticalScrollBar().value(), None
        end = edge + self.viewport().height()
        if edge > 0:
            for key, row in self.rows.items():
                if not row.isHidden() and row not in row.parentWidget().held and (top := self._top_of(row)) + row.height() > edge and top < end and (found is None or top < found[1]):
                    found = (key, top)
        return ("", 0) if found is None else (found[0], found[1] - edge)

    def in_sight(self, widget: QWidget) -> bool:
        top, edge = self._top_of(widget), self.verticalScrollBar().value()
        return top + widget.height() > edge and top < edge + self.viewport().height()

    def _measure(self) -> None:
        """Every height as it is now. Qt would do it a moment later."""
        for section in self.sections:
            section.stack.settle()
            section.card.layout().activate()
            section.layout().activate()
        self._holder.layout().activate()
        QApplication.sendEvent(self, QEvent(QEvent.LayoutRequest))

    def settle_asked(self) -> None:
        """The points with questions to the helper get the height of what was written now."""
        for section in self.sections:
            if asked := {row for row in section.rows if row.asking is not None}:
                section.stack.dirty(asked)

    def _release(self) -> None:
        """The rows above get their place, and what the owner sees stays where it is."""
        if not any(section.stack.held for section in self.sections):
            return
        key, offset = self.first_in_sight()
        for section in self.sections:
            section.stack.held.clear()
        self._measure()
        if key:
            self.verticalScrollBar().setValue(self._top_of(self.rows[key]) - offset)

    def take_place(self, at: Place) -> None:
        """Goes to where the owner was, as far as the new size allows, and makes the rows that are seen there."""
        bar, high = self.verticalScrollBar(), self.viewport().height()
        while True:
            for section in self.sections:
                section.stack.held.clear()
            self._measure()
            row = self.rows.get(at.top)
            wanted = 0 if row is None else self._top_of(row) - at.offset
            bar.setValue(wanted)
            if not self._queue or not self._shown(self._queue[0][1]):
                break
            made = [each for each in self.rows.values() if not each.isHidden()]
            if self._queue[0][2] >= self._around:  # rows from there on: is the window full of them?
                last = max(made, key=lambda each: each.number)
                if self._top_of(last) + last.height() >= max(0, wanted) + high:
                    break
            elif min(self._top_of(each) for each in made) <= bar.value():
                break  # at the end of the list, and what is above it fills the window
            self._make(2)
        if at.seen and (now := self.row(at.now)) is not None and self._shown(now.item):
            self._measure()
            self.ensureWidgetVisible(now, 0, 0)

    def _make(self, count: int) -> None:
        for section, item, number in self._queue[:count]:
            row = self.rows[item["id"]] = Row(self.request, item, number, section.stack, self._scale)
            section.add(row, self._shown(item), hold=number < self._around)
            self.made.emit(row)
        self._queue = self._queue[count:]
        if self._queue and not self._later.isActive():
            self._later.start()
        elif not self._queue:
            self._later.stop()

    def _make_some(self) -> None:
        """A few more, and then the window's thread is free again: the mouse of the whole PC waits for it."""
        end = time.perf_counter() + STEP_SECONDS
        while self._queue and time.perf_counter() < end:
            self._make(1)
        for section in self.sections:
            section.stack.settle()
        if not self._queue or self.verticalScrollBar().value() < self.viewport().height():
            self._release()  # all are made, or the owner is about to see them

    def row(self, item_id: str) -> Row | None:
        """The row of a point, made now when its turn had not come."""
        if item_id not in self.rows:
            at = next((index for index, (_section, item, _number) in enumerate(self._queue) if item["id"] == item_id), None)
            if at is None:
                return None
            self._make(at + 1)
        self._release()
        return self.rows[item_id]

    def show_state(self, request: dict) -> None:
        self.request = request
        if self.plan is not None:
            self.plan.show_state(request)
        for row in self.rows.values():
            row.show_state(request)
        for section in self.sections:
            section.show_state(request)

    def _fits(self, item: dict, wanted: str) -> bool:
        answer = reviews.answer_of(self.request, item)
        return wanted == ALL or (wanted == OPEN and reviews.counts(item) and not answer) or (wanted == NO and item["kind"] == reviews.YES_NO and answer == "no")

    def choose(self, wanted: str) -> None:
        """Shows only some of the points. A point answered after that stays until the next click, so nothing jumps away."""
        self.filter, self._chosen = wanted, {item["id"] for item in self.request["items"] if self._fits(item, wanted)}
        self._release()
        self._around = 0
        self._queue.sort(key=lambda each: (each[1]["id"] not in self._chosen, each[2]))
        self._make(min(AT_ONCE, sum(1 for _section, item, _number in self._queue if item["id"] in self._chosen)))
        for section in self.sections:
            for row in section.rows:
                row.setVisible(row.item["id"] in self._chosen)
            section.stack.settle()
        self._fit_sections()
        self.verticalScrollBar().setValue(0)

    def show_box(self, box: QWidget) -> None:
        self._measure()
        self.ensureWidgetVisible(box, 0, 20)

    def order(self) -> list[str]:
        """The points as they stand there now, for the arrow keys."""
        return [item["id"] for item in self.request["items"] if self._shown(item)]

    def pause(self, on: bool) -> None:
        """A closed window makes no rows."""
        if on:
            self._later.stop()
        elif self._queue:
            self._later.start()

    def bring(self, item_id: str) -> None:
        row = self.row(item_id)
        if row is not None:
            self._measure()
            self.ensureWidgetVisible(row, 0, 70)


def side_room(width: int, most: int) -> int:
    """The empty room on both sides of a column that is `most` wide at most."""
    return max(SIGN_ROOM, (width - most) // 2)


# ---- the requests on the left (look C) ----

class OutlineLine(QWidget):
    """One question, or one group, under a request."""

    def __init__(self, words: str, mark: str | None, count: str, pick: Callable[[], None], scale: float = 1) -> None:
        super().__init__()
        self._pick = pick
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(words)
        self.setToolTip(f"<p style='white-space:pre-wrap'>{escape(words)}</p>")
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 2, 6, 2)
        row.setSpacing(7)
        self.mark = Mark(round(13 * scale))
        self.mark.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.mark.set(mark or "")
        row.addWidget(self.mark)
        if mark is None:
            self.mark.hide()  # only now: without a parent it would be a window of its own for a moment
        self.words = Short(words, "#A9B4C8", round(12 * scale))
        row.addWidget(self.words, 1)
        self.count = text(count, "clock", wrap=False)
        self.count.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.count)
        self.now = False

    def show_state(self, mark: str | None, count: str, now: bool) -> None:
        self.mark.set(mark or "")
        self.count.setText(count)
        if now != self.now:
            self.now = now
            self.words.set(colour="#FFFFFF" if now else "#A9B4C8")
            self.update()

    def enterEvent(self, _event) -> None:
        self.update()

    leaveEvent = enterEvent

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pick()

    def paintEvent(self, _event) -> None:
        if self.now or self.underMouse():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(147, 197, 253, 38 if self.now else 18))
            p.drawRoundedRect(QRectF(self.rect()), 6, 6)


Lines = list[tuple[OutlineLine, str, list[dict]]]  # the line, its kind, its points


def outline_of(request: dict, most: int) -> list[tuple[str, str, list[dict]]]:
    """What is in a request, in lines: its report, its steps, and its questions, or their groups when they are more than `most`."""
    found = [("The plan" if request.get("plan") else "The report", "report", [])] if reviews.has_text(request) else []
    steps = [item for item in request["items"] if item["kind"] == reviews.STEP]
    if steps:
        found.append((several(len(steps), "step"), "steps", steps))
    points = [item for item in request["items"] if reviews.counts(item)]
    names = reviews.groups(request)
    if len(points) > most and len(names) > 1:
        return found + [(name or "Other points", "group", [item for item in points if item.get("group", "") == name]) for name in names]
    shown = points if len(points) <= most else points[:most - 1]
    found += [(item["text"], "point", [item]) for item in shown]
    if len(shown) < len(points):
        found.append((f"and {len(points) - len(shown)} more", "group", points[len(shown):]))
    return found


def show_outline(lines: Lines, request: dict, now_item: str) -> None:
    for made, kind, items in lines:
        count = f"{sum(1 for item in items if reviews.answer_of(request, item))}/{len(items)}" if kind == "group" else ""
        made.show_state(mark_of(request, items[0]) if kind == "point" else None, count, any(item["id"] == now_item for item in items))


class Contents(QWidget):
    """What is in the open request, at the side of the look "list" in full size. A click goes there."""

    picked = Signal(str)
    MOST = 14  # so many questions; of a longer list its groups

    def __init__(self, scale: float) -> None:
        super().__init__()
        self._scale, self._of, self._lines = scale, None, []
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(2)

    def show_state(self, request: dict, now_item: str) -> None:
        if self._of != (of := (request["id"], request["version"])):
            self._of, self._lines = of, []
            empty(self._column)
            for words, kind, items in outline_of(request, self.MOST):
                made = OutlineLine(words, "" if kind == "point" else None, "", lambda first=items[0]["id"] if items else "": self.picked.emit(first), self._scale)
                self._lines.append((made, kind, items))
                self._column.addWidget(made)
        show_outline(self._lines, request, now_item)


class PartHead(QWidget):
    """The title of one request in a card that has several, and how far it is. A click opens it."""

    def __init__(self, request: dict, pick: Callable[[], None], scale: float) -> None:
        super().__init__()
        self._pick = pick
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(request["title"])
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 3, 0, 0)
        row.setSpacing(6)
        self.title, self.state = text(request["title"], "body"), text("", "chip", wrap=False)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.title, 1)
        row.addWidget(self.state, 0, Qt.AlignTop)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pick()


class RailCard(QFrame):
    """One session on the left: its workspace and name, and everything it asks in one card. Each request in it with its title, how
    far it is, and its questions."""

    picked = Signal(str, str)  # the request, and a point in it or ""

    def __init__(self, requests: list[dict], scale: float = 1) -> None:
        super().__init__()
        self.requests, self.kind, self.chosen = requests, self.kind_of(requests), False
        self.setCursor(Qt.PointingHandCursor)
        asks, first, several_here = reviews.who(requests[0]), requests[0], len(requests) > 1
        self.setAccessibleName(f"{asks.line}: {', '.join(request['title'] for request in requests)}")
        column = QVBoxLayout(self)
        column.setContentsMargins(13, 9, 9, 9)
        column.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.who = [WhoLine(asks, 12 * scale, "place" if asks.place else "name")]
        top.addWidget(self.who[0], 1)
        if any(request.get("now") for request in requests):
            top.addWidget(text("Now", "chipWarn", wrap=False))
        top.addWidget(text(clock(max(request.get("updated") or request["at"] for request in requests)), "clock", wrap=False))
        column.addLayout(top)
        if asks.place:  # below it, so that the title of the session has the whole width
            self.who.append(WhoLine(asks, 13 * scale, "name"))
            column.addWidget(self.who[1])
        self.states: dict[str, QLabel] = {}
        self.lines: dict[str, Lines] = {}
        for request in requests:
            if several_here:
                head = PartHead(request, lambda key=request["id"]: self.picked.emit(key, ""), scale)
                self.states[request["id"]] = head.state
                column.addWidget(head)
            else:
                title = text(request["title"], "body" if asks.place else "name")
                title.setAttribute(Qt.WA_TransparentForMouseEvents)
                column.addWidget(title)
                self.states[request["id"]] = text("", "chip", wrap=False)
            by = reviews.who(request).by
            facts = apart([part for part in (f"through {by}" if by else "", f"new version {clock(request['updated'])}" if request.get("updated") else "") if part], "  ·  ")
            if facts or not several_here:
                below = QHBoxLayout()
                below.addWidget(Short(facts, "#8B96AD", round(12 * scale)), 1)
                if not several_here:
                    below.addWidget(self.states[request["id"]])
                column.addLayout(below)
            lines = self.lines[request["id"]] = []
            inside = QVBoxLayout()
            inside.setContentsMargins(0, 3, 0, 0)
            inside.setSpacing(1)
            for words, kind, items in outline_of(request, OUTLINE) if self._shows_inside(request) else ():
                made = OutlineLine(words, "" if kind == "point" else None, "", lambda key=request["id"], first=items[0]["id"] if items else "": self.picked.emit(key, first), scale)
                lines.append((made, kind, items))
                inside.addWidget(made)
            column.addLayout(inside)

    @property
    def request(self) -> dict:
        """The first one in it: the one that waits longest."""
        return self.requests[0]

    @property
    def state(self) -> QLabel:
        return self.states[self.request["id"]]

    @staticmethod
    def _shows_inside(request: dict) -> bool:
        """What was put away or left for later shows no questions under it."""
        return not (reviews.put_away(request) or request.get("later"))

    @classmethod
    def kind_of(cls, requests: list[dict]) -> tuple:
        """A card is made again when this is another."""
        return tuple((request["id"], request["version"], cls._shows_inside(request), reviews.who(request)) for request in requests)

    def show_state(self, requests: list[dict], chosen: str, now_item: str) -> None:
        """`chosen`: the request that is open."""
        self.requests = requests
        for request in requests:
            state = self.states[request["id"]]
            done, total = reviews.progress(request)
            changed = len(reviews.changed_items(request))
            words, name = (ended_words(request) if not reviews.waits(request) else (f"{changed} changed", "chipWarn") if changed
                           else (f"{done} / {total}" if total else several(notes, "note") if (notes := reviews.notes_in(request)) else "to approve" if request.get("plan") else "to read", "chip"))
            if words != state.text():
                state.setText(words)
                state.setObjectName(name)
                state.style().unpolish(state)
                state.style().polish(state)
            show_outline(self.lines[request["id"]], request, now_item if request["id"] == chosen else "")
        if (here := any(request["id"] == chosen for request in requests)) != self.chosen:
            self.chosen = here
            self.update()

    def enterEvent(self, _event) -> None:
        self.update()

    leaveEvent = enterEvent

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.picked.emit(self.request["id"], "")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        place = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.chosen:
            fill = QLinearGradient(place.topLeft(), place.bottomLeft())
            fill.setColorAt(0, QColor("#263048"))
            fill.setColorAt(1, QColor("#1E2636"))
            p.setBrush(fill)
            p.setPen(QPen(QColor("#3F4D6B"), 1))
        else:
            p.setBrush(QColor("#1B2130" if self.underMouse() else "#161A24"))
            p.setPen(QPen(QColor("#252C3B"), 1))
        p.drawRoundedRect(place, 10, 10)
        colour = {reviews.SENT: "#22C55E", reviews.EXPIRED: "#F59E0B", reviews.WITHDRAWN: "#6F7B91"}.get(
            self.request["state"], "#6F7B91" if not reviews.waits(self.request) else "#FFAA32" if self.request.get("now") else "#60A5FA")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(colour))
        p.drawRoundedRect(QRectF(4, 11, 3, self.height() - 22 if self.chosen else 14), 1.5, 1.5)


class Rail(QScrollArea):
    """All requests of the desk, one card for each session, the ones that need an answer now on top. At the bottom, folded, what the
    owner put away."""

    picked = Signal(str, str)
    folded = Signal(bool)  # the owner opened or closed the section

    def __init__(self, scale: float = 1) -> None:
        super().__init__()
        self._scale = scale
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        holder = QWidget()
        self.setWidget(holder)
        holder.setAutoFillBackground(False)
        self._column = QVBoxLayout(holder)
        self._column.setContentsMargins(10, 2, 8, 12)
        self._column.setSpacing(8)
        self._waiting, self._away = QVBoxLayout(), QVBoxLayout()
        for made in (self._waiting, self._away):
            made.setSpacing(8)
            self._column.addLayout(made)
        self.fold = Pill("", GHOST, "next", high=round(30 * scale), size=12 * scale, keyboard=True)
        self.fold.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.fold.clicked.connect(lambda _on=False: self.folded.emit(self.fold.sign == "next"))
        self.stay = text(f"They stay here for {reviews.KEEP_DAYS} days. Open one to answer it, to put it back or to dismiss it.", "small")
        self.more = Pill("Show more", GHOST, high=round(28 * scale), size=12 * scale, keyboard=True)
        self.more.clicked.connect(lambda _on=False: self._show_more())
        self._column.insertWidget(1, self.fold)
        self._column.insertWidget(2, self.stay)
        self._column.addWidget(self.more, 0, Qt.AlignLeft)
        self._column.addStretch(1)
        self._made: tuple[list[RailCard], list[RailCard]] = ([], [])  # of each part: a card can go from one to the other
        self.together: Callable[[list[dict]], list[list[dict]]] = lambda requests: [[request] for request in requests]  # by their session
        self._most, self._last = AWAY_AT_ONCE, ([], [], "", "", False)

    def show_state(self, requests: list[dict], away: list[dict], chosen: str, now_item: str, unfolded: bool) -> None:
        """`away`: what the owner put away. Its cards are only made while the section is open."""
        self._last = (requests, away, chosen, now_item, unfolded)
        put_away = self.together(away)
        shown = put_away[:self._most] if unfolded else []
        for at, (layout, wanted) in enumerate(((self._waiting, self.together(requests)), (self._away, shown))):
            cards = self._made[at]
            if [RailCard.kind_of(parts) for parts in wanted] != [card.kind for card in cards]:
                empty(layout)
                cards.clear()
                for parts in wanted:
                    card = RailCard(parts, self._scale)
                    card.picked.connect(self.picked)
                    cards.append(card)
                    layout.addWidget(card)
            for card, parts in zip(cards, wanted):
                card.show_state(parts, chosen, now_item)
        read = sum(1 for parts in put_away if all(request.get("read") for request in parts))
        names = [f"{words}  {count}" for words, count in (("Set aside", len(put_away) - read), ("Read", read)) if count]
        self.fold.set("  ·  ".join(names))
        self.fold.sign = "down" if unfolded else "next"
        self.fold.update()
        self.fold.setVisible(bool(away))
        self.stay.setVisible(bool(shown))
        self.more.setVisible(len(shown) < len(put_away) and unfolded)

    @property
    def cards(self) -> dict[str, RailCard]:
        """Every request, and the card it stands in."""
        return {request["id"]: card for part in self._made for card in part for request in card.requests}

    def _show_more(self) -> None:
        self._most += AWAY_AT_ONCE
        self.show_state(*self._last)

    def bring(self, request_id: str) -> None:
        if (card := self.cards.get(request_id)) is not None:
            self.widget().layout().activate()
            self.ensureWidgetVisible(card, 0, 8)


# ---- one point at a time (look B) ----

class Numbers(QWidget):
    """The points as small numbers, in rows. A click goes there."""

    picked = Signal(str)
    WIDE, HIGH, GAP = 34, 28, 6
    LOOKS = {"": ("#11141B", "#2E3648", "#9CA7BC"), "yes": GREEN, "no": RED, "words": BLUE, "ask": VIOLET, "warning": ("#261E11", "#F59E0B", "#FCD34D")}

    def __init__(self, scale: float = 1) -> None:
        super().__init__()
        self.WIDE, self.HIGH = round(self.WIDE * scale), round(self.HIGH * scale)
        self.pages: list[tuple[str, str, str]] = []  # key, words, state
        self.now = ""
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(round(12 * scale))
        self._font.setWeight(QFont.DemiBold)
        self.setCursor(Qt.PointingHandCursor)

    def _places(self, width: int) -> list[QRectF]:
        x = y = 0
        found = []
        for _key, words, _state in self.pages:
            wide = max(self.WIDE, QFontMetrics(self._font).horizontalAdvance(words) + 18)
            if x and x + wide > width:
                x, y = 0, y + self.HIGH + self.GAP
            found.append(QRectF(x, y, wide, self.HIGH))
            x += wide + self.GAP
        return found

    def show_state(self, pages: list[tuple[str, str, str]], now: str) -> None:
        self.pages, self.now = pages, now
        self._fit()
        self.update()

    def _fit(self) -> None:
        places = self._places(max(1, self.width()))
        high = round(places[-1].bottom()) + 1 if places else 1
        if self.minimumHeight() != high:
            self.setFixedHeight(high)

    def resizeEvent(self, _event) -> None:
        self._fit()

    def place_of(self, key: str) -> QRectF | None:
        return next((place for (each, _words, _state), place in zip(self.pages, self._places(self.width())) if each == key), None)

    def mouseReleaseEvent(self, event) -> None:
        found = next((page[0] for page, place in zip(self.pages, self._places(self.width())) if place.contains(event.position())), None)
        if event.button() == Qt.LeftButton and found is not None:
            self.picked.emit(found)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._font)
        for (key, words, state), place in zip(self.pages, self._places(self.width())):
            fill, edge, colour = self.LOOKS[state]
            now = key == self.now
            p.setPen(QPen(QColor("#FFFFFF" if now else edge), 2 if now else 1))
            p.setBrush(QColor("#293245" if now and not state else fill))
            p.drawRoundedRect(place.adjusted(1, 1, -1, -1), 6, 6)
            p.setPen(QColor("#FFFFFF" if now else colour))
            p.drawText(place, Qt.AlignCenter, words)


class SummaryLine(QWidget):
    """One point with its answer, on the last page of the look "one". A click goes there."""

    def __init__(self, request: dict, item: dict, number: int, pick: Callable[[], None], scale: float = 1) -> None:
        super().__init__()
        self._pick = pick
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(9)
        mark = Mark(16)
        mark.set(mark_of(request, item))
        count = text(str(number), "number", wrap=False)
        count.setFixedWidth(round(24 * scale))
        row.addWidget(count)
        row.addWidget(mark)
        row.addWidget(Short(item["text"], "#E8ECF4", round(13 * scale)), 1)
        draft = request["answers"].get(item["id"], {})
        answer = reviews.answer_words(item, reviews.answer_of(request, item)) or ("comment" if draft.get("details") else "" if item["kind"] == reviews.STEP else "open")
        details = draft.get("details", "") if draft.get("answer") else ""
        more = "" if not details else f": {details}" if reviews.mark_in(item, draft["answer"]) else " · with details"
        said = Short(answer + more, "#8B96AD" if answer == "open" else "#93C5FD", round(13 * scale))
        said.setFixedWidth(round(170 * scale))
        row.addWidget(said)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pick()


# ---- the parts all looks have ----

class Notice(QFrame):
    """What happened to the request, above its points: sent, taken back, expired, or nothing was sent because a point changed."""

    def __init__(self) -> None:
        super().__init__()
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(13, 9, 10, 9)
        self._row.setSpacing(10)
        self._shown: tuple = ()
        self._action: Callable[[], None] | None = None
        self.button: Pill | None = None
        self.hide()

    def show_words(self, good: bool | None = False, head: str = "", words: str = "", button: str = "", action: Callable[[], None] | None = None) -> None:
        """`good`: green, else a warning; None: only to know."""
        self._action = action  # the same words can mean another request
        if (good, head, words, button) == self._shown:
            return
        self._shown = (good, head, words, button)
        empty(self._row)
        self.button = None
        self.setVisible(bool(head))
        if not head:
            return
        box, first, then = ("noteBox", "name", "soft") if good is None else ("okBox", "okHead", "ok") if good else ("warnBox", "warnHead", "warn")
        self.setObjectName(box)
        self.style().unpolish(self)
        self.style().polish(self)
        column = QVBoxLayout()
        column.setSpacing(2)
        column.addWidget(text(head, first))
        if words:
            column.addWidget(text(words, then))
        self._row.addLayout(column, 1)
        if button and action is not None:
            self.button = Pill(button, PLAIN if good is None else SEND if good else AMBER, high=32, keyboard=True)
            self.button.clicked.connect(lambda _on=False: self._action())
            self._row.addWidget(self.button)


class Parts(QFrame):
    """In the card of a session that wants more than the open request: its other requests, and its small questions with their buttons.
    So everything of one session is in one place. It is only there when there is something else."""

    picked = Signal(str)  # another request of the card
    chosen = Signal(str, str)  # a question of the board, and the choice

    def __init__(self, scale: float = 1) -> None:
        super().__init__()
        self.setObjectName("noteBox")
        self._scale, self._shown = scale, ()
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(13, 9, 10, 10)
        self._column.setSpacing(7)
        self.buttons: dict[str, Pill] = {}  # by the id of the request, or the id of the question and the choice
        self.hide()

    def show_state(self, requests: list[dict], current: str, questions: list[tuple[dict, str]]) -> None:
        """`questions`: each with the choice that is on its way."""
        shown = ([(request["id"], request["title"], request["state"], reviews.waits(request)) for request in requests], current, repr(questions))
        if shown == self._shown:
            return
        self._shown = shown
        empty(self._column)
        self.buttons = {}
        for question, sent in questions:
            self._column.addWidget(text("THIS SESSION ALSO ASKS" if not self.buttons else "AND", "captionNeeds", wrap=False))
            self._column.addWidget(text(question.get("text") or question["title"], "point"))
            flow = Flow()
            for choice in question.get("choices", []):
                look = {"primary": SEND, "danger": RED}.get(choice["style"], PLAIN)
                button = Pill(f"{choice['label']}  ·  sent" if choice["id"] == sent else choice["label"], look, high=round(32 * self._scale), size=13 * self._scale, keyboard=True)
                button.setEnabled(not sent)
                button.clicked.connect(lambda _on=False, key=question["id"], choice=choice["id"]: self.chosen.emit(key, choice))
                self.buttons[f"{question['id']}/{choice['id']}"] = button
                flow.add(button)
            if flow.buttons:
                self._column.addWidget(flow)
        if len(requests) > 1:
            self._column.addWidget(text(f"{len(requests)} REQUESTS OF THIS SESSION", "caption", wrap=False))
            for number, request in enumerate(requests, 1):
                over = "" if reviews.waits(request) else f"  ·  {ended_words(request)[0]}"
                title = " ".join(request["title"].split())
                button = Pill(f"{number}  {title if len(title) <= 60 else title[:59].rstrip() + '…'}{over}", PLAIN if request["id"] == current else GHOST, high=round(30 * self._scale), size=12.5 * self._scale, keyboard=True)
                button.clicked.connect(lambda _on=False, key=request["id"]: self.picked.emit(key))
                self.buttons[request["id"]] = button
                self._column.addWidget(button, 0, Qt.AlignLeft)
        self.setVisible(bool(questions) or len(requests) > 1)


class ReadBar(QWidget):
    """Above the notes while the text is read aloud: which section it is, and the buttons for it."""

    def __init__(self, scale: float, room: Callable[[int], int]) -> None:
        super().__init__()
        self._room, self._scale = room, scale
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 7, 16, 0)
        row.setSpacing(6)
        small = lambda words, sign, look=GHOST, key="": Pill(words, look, sign, key=key, high=round(28 * scale), size=12 * scale, keyboard=True)
        self.words = Short("", SPOKEN, round(13 * scale), left=True)
        self.show_place = small("Show the place", "", BLUE)
        self.main, self.again, self.start, self.stop = small("Pause", "pause", PLAIN, "P"), small("Again", "again"), small("Start", "back"), small("", "no")
        self.start.setToolTip(tip("Reads the whole text from the start."))
        self.stop.setAccessibleName("Stop reading")
        self.stop.setToolTip(tip("Stops reading aloud."))
        row.addWidget(self.words, 1)
        row.addStretch()  # while the words are hidden
        for made in (self.show_place, self.main, self.again, self.start, self.stop):
            row.addWidget(made)
        self.show_place.hide()
        self.hide()

    def show_state(self, reader: ReadAloud | None) -> None:
        """`reader`: None while this request is not read."""
        if reader is None or reader.state == OFF:
            self.hide()
            return
        state, heading, part = reader.state, apart([reader.heading], ""), reader.only is not None
        self.words.set(f"Reading: {heading}" if state == READS and heading else "Reading" if state == READS else f"Paused: {heading}" if state == PAUSED and heading
                       else "Paused" if state == PAUSED else "The voice did not work" if state == FAILED else f"End of “{heading}”" if part else "Read to the end",
                       "#FCA5A5" if state == FAILED else SPOKEN if state == READS else "#A9B4C8")
        self.main.sign = "pause" if state == READS else "play"
        self.main.set("Pause" if state == READS else "Try again" if state == FAILED else "Go on")
        self.main.update()
        self.main.setVisible(state != ENDED or reader.can_go_on)
        self.again.setToolTip(tip("Reads this section again." if state != ENDED or part else "Reads the whole text again."))
        self.again.setVisible(state == ENDED or reader.section >= 0)
        self.start.setVisible(state != ENDED or part)
        self.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        room = self._room(self.width())
        self.layout().setContentsMargins(room, 7, room, 0)
        self._fit()

    def offer_place(self, on: bool) -> None:
        """The way back to the sentence that is read."""
        if self.show_place.isHidden() == on:
            self.show_place.setVisible(on)
            self._fit()

    def _fit(self) -> None:
        """In a narrow window the way back stands in the place of the words."""
        left = self.width() - 2 * self.layout().contentsMargins().left()
        self.words.setVisible(self.show_place.isHidden() or left > 480 * self._scale)


class Foot(QWidget):
    """How far it is, and the buttons that count for the whole request. They are always in sight."""

    def __init__(self, steps: bool, scale: float = 1, most: int = 0) -> None:
        super().__init__()
        self.done, self._most = 0.0, most
        high, size = round(38 * scale), 13 * scale
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 11, 16, 11)
        column.setSpacing(7)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.back = Pill("Back", PLAIN, "back", high=high, size=size, keyboard=True)
        self.skip = Pill("Next", PLAIN, "next", high=high, size=size, keyboard=True)
        for made in (self.back, self.skip):
            row.addWidget(made)
            made.setVisible(steps)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.count = text("", "name", wrap=False)
        self.after = text("", "small")
        words.addWidget(self.count)
        words.addWidget(self.after)
        if not steps:
            row.addLayout(words, 1)
        else:
            row.addStretch(1)
        self.undo = Pill("Undo", GHOST, high=high, size=size, keyboard=True)
        self.rest = Pill("", GHOST, high=high, size=size, keyboard=True)
        self.send = Pill("Send", SEND, key="Ctrl+Enter", high=high, size=size + 1, keyboard=True)
        self.approve = Pill("Approve", GREEN, "yes", high=high, size=size + 1, keyboard=True)
        self.approve.setToolTip("<p>Approves the whole plan. Your notes go along with it.</p>")
        for made in (self.undo, self.rest, self.approve, self.send):
            row.addWidget(made)
        column.addLayout(row)
        if steps:
            column.addLayout(words)
        below = QHBoxLayout()
        below.setSpacing(10)
        self.keys = text("", "small", wrap=False)
        below.addWidget(self.keys)
        below.addStretch(1)
        below.setSpacing(6)
        small = lambda words, opens=False: Pill(words, GHOST, high=round(26 * scale), size=12 * scale, keyboard=True, opens=opens)
        self.later, self.aside, self.put_back, self.dismiss = small("Later", True), small("Set aside"), small("Put back"), small("Dismiss")
        for made, note in ((self.later, LATER_SAYS), (self.aside, ASIDE_SAYS), (self.put_back, "It waits for you again."), (self.dismiss, DISMISS_SAYS)):
            made.setToolTip(tip(note))
            below.addWidget(made)
        below.addSpacing(10)  # the corner that changes the size of the window
        column.addLayout(below)

    def resizeEvent(self, event) -> None:
        if self._most:
            room = side_room(self.width(), self._most)
            self.layout().setContentsMargins(room, 13, room, 13)
        super().resizeEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(QRectF(0, 0, self.width(), 3), QColor("#1E2534"))
        p.fillRect(QRectF(0, 0, self.width() * self.done, 3), QColor("#3B82F6"))


class Filter(QWidget):
    """All, open, or no."""

    picked = Signal(str)

    def __init__(self, scale: float = 1) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.buttons = {name: Pill(name, GHOST, high=round(30 * scale), size=13 * scale, keyboard=True) for name in (ALL, OPEN, NO)}
        for name, made in self.buttons.items():
            made.clicked.connect(lambda _on=False, name=name: self.picked.emit(name))
            row.addWidget(made)
        row.addStretch(1)

    def show_state(self, request: dict, chosen: str) -> None:
        done, total = reviews.progress(request)
        noes = sum(1 for item in request["items"] if item["kind"] == reviews.YES_NO and reviews.answer_of(request, item) == "no")
        for name, count in ((ALL, total), (OPEN, total - done), (NO, noes)):
            self.buttons[name].set(f"{name}  {count}", BLUE if name == chosen else GHOST)
        self.setVisible(total > OUTLINE)


class Switch(QFrame):
    """The looks beside each other, the present one marked."""

    picked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("switch")
        self.setCursor(Qt.ArrowCursor)
        self.setAccessibleName("How the requests are shown")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.buttons = {}
        for key, look in LOOKS.items():
            made = self.buttons[key] = Pill(look.name, self.QUIET, high=26, keyboard=True)
            made.setToolTip(f"<p>{escape(look.note)}</p>")
            made.clicked.connect(lambda _on=False, key=key: self.picked.emit(key))
            row.addWidget(made)

    QUIET = (None, None, "#A9B4C8")

    def show_look(self, look: str) -> None:
        for key, made in self.buttons.items():
            made.set(look=BLUE if key == look else self.QUIET)
            made.setAccessibleDescription("chosen" if key == look else "")


class ReviewWindow(Frame):
    """The window with all its looks. `store` has the requests; everything here runs on the window's thread."""

    def __init__(self, store: ReviewStore, look: str = DESK, places: dict | None = None, full: bool = False, reader: ReadAloud | None = None) -> None:
        """`reader`: reads a plan or a report aloud. The one of the app speaks, and stays when the window is let go."""
        super().__init__("your answers", LOOKS[DESK].least)
        self.reader = reader or ReadAloud()
        self.reader.changed.connect(self._read_changed)
        self.reader.moved.connect(self._read_moved)
        self._to_mark = False  # the next sentence is brought into sight wherever the owner is
        self.store = store
        self.look = look if look in LOOKS else DESK
        self.places = dict(places or {})
        self.on_place: Callable[[dict], None] = lambda places: None
        self.on_look: Callable[[str], None] = lambda look: None  # the owner picked another look in the window
        self.on_full: Callable[[bool], None] = lambda on: None
        self.on_seen: Callable[[], None] = lambda: None  # it opened or closed
        # The small questions of the board: one that belongs to the session of the open request stands in the same card.
        self.questions: Callable[[], list[dict]] = list
        self.answer_question: Callable[[str, str], None] = lambda question, choice: None
        self.answer_sent: Callable[[str], str] = lambda question: ""
        self._like_full = full  # how the owner left it: so it opens the next time
        self.current = ""  # the request on the right
        self.version = self.fills = 0  # what is drawn of it: only this is sent
        self._program_at = 0.0  # when something a program changed was drawn here
        self._looked: set[tuple] = set()  # changes the owner has gone to, which need no new answer
        self.now_item = ""  # the point the keys work on, or a page of the look "one"
        self._filtered: tuple[str, str, frozenset] = ("", ALL, frozenset())  # the filter of a request, while the look "one" is open
        self._could_ask = False  # a helper was there when it was last drawn
        self._session: list[str] = []  # requests seen since the window opened: a finished one stays until it closes
        self._refused = False  # Send came too late, so nothing was sent
        self._unfolded = False  # the section "Set aside" is open
        self._gone: tuple[str, str] = ("", "")  # what the owner has just put away: its id, and what to say about it
        self._since = 0.0  # when what is on the right was drawn
        self.quits = False  # the app closes the window, not the owner
        self._typed: dict[tuple[str, str, str], Callable[[], object]] = {}
        self._keep = QTimer(self)
        self._keep.setSingleShot(True)
        self._keep.setInterval(TYPED_MS)
        self._keep.timeout.connect(self.flush)
        self._go_on = QTimer(self)
        self._go_on.setSingleShot(True)
        self._go_on.setInterval(NEXT_MS)
        self._go_on.timeout.connect(lambda: self.step(1))
        self._see = QTimer(self)
        self._see.setSingleShot(True)
        self._see.setInterval(0)
        self._see.timeout.connect(self._see_box)
        self._placed = QTimer(self)
        self._placed.setSingleShot(True)
        self._placed.setInterval(TYPED_MS)
        self._placed.timeout.connect(self._keep_size)
        self.setFocusPolicy(Qt.StrongFocus)
        self.moved.connect(self._moved)
        self.head.addWidget(text(APP_NAME, "windowTitle", wrap=False))
        self.head.addStretch(1)
        self.switch = Switch()
        self.switch.picked.connect(self._pick_look)
        self.head.addWidget(self.switch)
        self.full_button = Pill("Full size", PLAIN, "larger", key="F11", high=30, keyboard=True)
        self.full_button.clicked.connect(lambda _on=False: self.set_full(not self.full))
        self.doubled.connect(lambda: self.set_full(not self.full))
        self.head.addWidget(self.full_button)
        self.head.addWidget(self.close_button)
        self.urgent = Notice()
        around = QVBoxLayout()
        around.setContentsMargins(12, 0, 12, 0)
        around.addWidget(self.urgent)
        self.outer.addLayout(around)
        self.doc: Document | None = None
        self._body = QWidget()
        self.outer.addWidget(self._body, 1)
        self._build()

    # ---- the three looks ----

    def set_look(self, look: str) -> None:
        look = look if look in LOOKS else DESK
        if look == self.look:
            return
        place, before = self._place(), self.geometry()
        self.look = look
        self._again_at(place, before, corner=not self.full)

    def _pick_look(self, look: str) -> None:
        if look != self.look:
            self.set_look(look)
            self.on_look(look)

    def set_full(self, on: bool) -> None:
        """The whole screen, or the size and place from before."""
        self._like_full = on
        if on != self.full:
            place = self._place()
            if self._placed.isActive():  # the owner has just changed the normal size
                self._placed.stop()
                self._keep_size()
            before, self.full = self.geometry(), on
            self._again_at(place, before)
        self.on_full(on)

    def _again_at(self, place: Place, before: QRect, corner: bool = False) -> None:
        """Builds the window again and goes on at the same point. `before`: where it was; `corner`: only the look changed, so the
        corner with the buttons stays there."""
        shown = self.isVisible() and self.current in self.store.requests
        self.setUpdatesEnabled(False)
        self._build()
        self._sit(before)
        if shown and corner:
            self._keep_corner(before)
        if shown:
            self._load(place.now, place)
            self._body.show()
            self.layout().activate()
            if self.doc is not None:
                self.doc.take_place(place)
            if place.text is not None and self.plan is not None:
                self.plan.go_to(*place.text)
            self._write_on(place)
            if self.rail is not None:
                self.rail.bring(self.current)
        self.setUpdatesEnabled(True)

    def _sit(self, before: QRect | None = None) -> None:
        """Its place on the screen. `before`: where it was until now; else full size goes to the screen of the normal place."""
        screen = self._screen_at(before) if before is not None else self.screen_of(self.places.get(self.look, []))[1]
        self.fill(self.full, screen)
        if not self.full:
            self.put(self.places.get(self.look, []), LOOKS[self.look].size)

    def _screen_at(self, before: QRect) -> QScreen:
        return QGuiApplication.screenAt(before.center()) or self.screen()

    def _keep_corner(self, before: QRect) -> None:
        """With another look the corner with the buttons stays under the mouse, as far as the screen allows."""
        now, room = self.geometry(), self._screen_at(before).availableGeometry().adjusted(-SHADE, -SHADE, SHADE, SHADE)
        now.moveTopRight(before.topRight())
        now.moveLeft(max(room.left(), min(now.left(), room.right() - now.width() + 1)))
        now.moveTop(max(room.top(), min(now.top(), room.bottom() - now.height() + 1)))
        self.setGeometry(now)

    def _place(self) -> Place:
        """Where the owner is, with what they typed until now kept."""
        self.flush()
        found, box = Place(self.now_item), self.focusWidget()
        writing = next(((key, name) for key, point in self._points().items() for name, each in (("answer", point.answer_box), ("details", point.box), ("ask", point.asking and point.asking.box))
                        if each is not None and each is box), None)
        if writing is not None:
            found = found._replace(now=writing[0], box=writing[1], item=self._points()[writing[0]].item)
        elif box is not None and box is self.strip.box:
            found = found._replace(box="comment")
        if (plan := self.plan) is not None:
            if plan.card is not None:
                found = found._replace(note=plan.card.note["id"], box="note" if plan.card.box is not None and plan.card.box is box else found.box)
            top, end = plan.sight()
            if 0 < top < plan.height() - 60:
                found = found._replace(text=plan.place())
        if found.box:
            cursor = box.textCursor()
            found = found._replace(cursor=(cursor.anchor(), cursor.position()))
        if self.doc is not None:
            top, offset = self.doc.first_in_sight()
            now = self.doc.rows.get(found.now)
            found = found._replace(seen=found.box not in ("", "comment") or (now is not None and not now.isHidden() and self.doc.in_sight(now)),
                                   top=top, offset=offset, filter=self.doc.filter, chosen=frozenset(self.doc._chosen))
            self._filtered = (self.current, found.filter, found.chosen)
        elif found.now == REPORT:
            pass  # `text` has the place
        elif found.now != SUMMARY:
            keys = [item["id"] for item in self.store.requests[self.current]["items"]] if self.current in self.store.requests else []
            at = keys.index(found.now) if found.now in keys else 0
            found = found._replace(top=keys[at - 1] if at > 1 else "")  # in a list the point before it is seen too
        if self.doc is None and self._filtered[0] == self.current and self._filtered[1] != ALL:  # the look "one" has no filter, but the owner had picked one
            if found.now in self._filtered[2] or found.now.startswith("#"):
                found = found._replace(filter=self._filtered[1], chosen=self._filtered[2], top=found.top if found.top in self._filtered[2] else "")
        return found

    def _write_on(self, place: Place) -> None:
        """The cursor goes back into the box the owner was writing in."""
        if place.note and self.plan is not None:
            self.plan.open_card(place.note, focus=place.box == "note", cursor=place.cursor[1])
        if place.box == "note":
            return
        if place.box == "comment":
            box = self.strip.box
        else:
            point = self._points().get(place.now) if place.box else None
            if point is not None and place.item is not None and not reviews.same_point(place.item, point.item):
                return  # the next letters were meant for the old question
            if point is not None and place.box == "details":
                point.show_details()
            box = None if point is None else point.answer_box if place.box == "answer" else point.asking and point.asking.box if place.box == "ask" else point.box
        if box is None or box.isReadOnly():
            return
        box.setFocus(Qt.OtherFocusReason)
        cursor, last = box.textCursor(), len(box.toPlainText())
        cursor.setPosition(min(place.cursor[0], last))
        cursor.setPosition(min(place.cursor[1], last), QTextCursor.KeepAnchor)
        box.setTextCursor(cursor)
        if self.doc is not None and place.box != "comment":  # that one is always in sight
            self.doc.show_box(box)

    def _build(self) -> None:
        """Makes the parts of this look. What they show comes from the store with the next `refresh`."""
        look = LOOKS[self.look]
        self.setMinimumSize(look.least + QSize(2 * SHADE, 2 * SHADE))
        self.scale, self._most = (look.scale, look.most) if self.full else (1, 0)
        if self.doc is not None:
            self.doc.pause(True)
        old, self._body = self._body, QWidget()
        self.outer.replaceWidget(old, self._body)
        old.hide()
        QTimer.singleShot(CLEAR_MS, old, old.deleteLater)  # a long list takes a moment to clear away, so not before the new one is seen
        if self.full:
            self._body.setStyleSheet(sheet(self.scale))
        self.switch.show_look(self.look)
        self.full_button.sign = "smaller" if self.full else "larger"
        self.full_button.set("Normal size" if self.full else "Full size")
        self.contents: Contents | None = None
        self.menu = Menu()
        self.menu.setAccessibleName("Which request")
        self.menu.activated.connect(lambda _at: self.open_request(self.menu.currentData()))
        self.doc = None
        self.rail: Rail | None = None
        self.numbers: Numbers | None = None
        self.big: BigPoint | None = None
        self._summary: QVBoxLayout | None = None
        self.parts = Parts(self.scale)
        self.parts.picked.connect(lambda key: self.open_request(key) if key != self.current else None)
        self.parts.chosen.connect(lambda question, choice: (self.answer_question(question, choice), self.refresh()))
        self.notice, self.foot, self.filter = Notice(), Foot(self.look == ONE, self.scale, self._most), Filter(self.scale)
        room = (lambda width, most=self._most: side_room(width, most)) if self.full else lambda width: 16
        self.listen = Pill("Read aloud", GHOST, "play", key="P", high=round(26 * self.scale), size=12 * self.scale, keyboard=True)
        self.listen.setToolTip(tip("Reads the text to you and marks the sentence you hear. The small button at a heading reads only that section."))
        self.listen.clicked.connect(lambda _on=False: self.toggle_reading())
        self.reading = ReadBar(self.scale, room)
        self.reading.main.clicked.connect(lambda _on=False: self.toggle_reading(go_on=True))
        self.reading.again.clicked.connect(lambda _on=False: self.reader.again())
        self.reading.start.clicked.connect(lambda _on=False: self.read_aloud())
        self.reading.show_place.clicked.connect(lambda _on=False: self.show_mark())
        self.reading.stop.clicked.connect(lambda _on=False: (self.reader.close(), self.setFocus(Qt.OtherFocusReason)))
        self.strip = NotesStrip(self.scale, room)
        self.strip.picked.connect(self._to_note)
        self.strip.removed.connect(self._remove_note)
        self.strip.wrote.connect(self._commented)
        self.strip.left.connect(lambda: (self.flush(), self.setFocus(Qt.OtherFocusReason)))
        self._page_plan: NotedText | None = None  # in the look "one"
        # In the narrow column at the side the session gets a line of its own.
        self._narrow = self.full and self.look != DESK
        self.who, self.who_name = WhoLine(size=14 * self.scale, part="place" if self._narrow else ""), WhoLine(size=14 * self.scale, part="name")
        self.title = text("", "head")
        self.why = text("", "soft")
        self.when = text("", "clock", wrap=False)
        self.kind = text("", "chipBlue", wrap=False)
        self.about = text("", "small", left=True, wrap=self.full)
        {DESK: self._build_desk, LIST: self._build_list, ONE: self._build_one}[self.look]()
        foot = self.foot
        foot.send.clicked.connect(lambda _on=False: self.send())
        foot.approve.clicked.connect(lambda _on=False: self.send(approve=True))
        foot.undo.clicked.connect(lambda _on=False: (self.flush(), self.store.undo(self.current)))
        foot.rest.clicked.connect(lambda _on=False: (self.flush(), self.store.rest(self.current, None, self.version)))
        foot.later.clicked.connect(lambda _on=False: later_menu(self, self.leave_for_later).popup(foot.later.mapToGlobal(QPoint(0, foot.later.height()))))
        foot.aside.clicked.connect(lambda _on=False: self.set_aside())
        foot.put_back.clicked.connect(lambda _on=False: (self.flush(), self.store.put_back(self.current), self.refresh()))
        foot.dismiss.clicked.connect(lambda _on=False: self.dismiss())
        foot.back.clicked.connect(lambda _on=False: self.step(-1))
        foot.skip.clicked.connect(lambda _on=False: self.step(1))
        self.filter.picked.connect(self._filter)

    def _titles(self, big: bool) -> QVBoxLayout:
        """What the request is, who asks and why."""
        self.title.setObjectName("big" if big else "head")
        column = QVBoxLayout()
        column.setSpacing(4)
        asks = QHBoxLayout()
        asks.setSpacing(8)
        asks.addWidget(self.who, 1)
        asks.addWidget(self.listen, 0, Qt.AlignRight)
        column.addLayout(asks)
        column.addWidget(self.who_name)
        facts = QHBoxLayout()
        facts.setSpacing(8)
        for made in (self.kind, self.when) if self.full else (self.kind, self.about, self.when):
            facts.addWidget(made)
        facts.addStretch(1)
        column.addLayout(facts)
        if self.full:
            column.addWidget(self.about)  # the column at the side is narrow
            for made in (self.title, self.why):
                made.setMaximumWidth(780)
        column.addWidget(self.title)
        column.addWidget(self.why)
        return column

    def _document(self) -> Document:
        doc = self.doc = Document(self.scale, self._most)
        doc.made.connect(self._connect)
        doc.read.connect(self._connect_plan)
        doc.rest.connect(lambda group: (self.flush(), self.store.rest(self.current, group, self.version)))
        doc.verticalScrollBar().valueChanged.connect(self._look_for_mark)
        return doc

    def _build_desk(self) -> None:
        row = QHBoxLayout(self._body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        left = QWidget()
        left.setFixedWidth(SIDE if self.full else 292)
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 10, 0, 0)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(16, 0, 14, 0)
        head.addWidget(text("REQUESTS", "caption", wrap=False))
        head.addStretch(1)
        self.waiting = text("", "chip", wrap=False)
        head.addWidget(self.waiting)
        column.addLayout(head)
        self.rail = Rail(self.scale)
        self.rail.picked.connect(self._rail_picked)
        self.rail.folded.connect(self._unfold)
        self.rail.together = self._cards
        column.addWidget(self.rail, 1)
        row.addWidget(left)
        row.addWidget(self._between())
        right = QVBoxLayout()
        right.setSpacing(0)
        doc = self._document()
        doc.top.setSpacing(12)
        doc.top.setContentsMargins(0, 0, 0, 12)
        doc.top.addLayout(self._titles(big=True))
        doc.top.addWidget(self.parts)
        doc.top.addWidget(self.notice)
        doc.top.addWidget(self.filter)
        right.addWidget(doc, 1)
        right.addWidget(self.reading)
        right.addWidget(self.strip)
        right.addWidget(self.foot)
        row.addLayout(right, 1)

    @staticmethod
    def _between() -> QFrame:
        made = QFrame()
        made.setStyleSheet("background: #1E2330; border: none;")
        made.setFixedWidth(1)
        return made

    def _beside(self) -> tuple[QVBoxLayout, QVBoxLayout]:
        """Full size: what the request is stands in a column at the side, and the points have the rest."""
        row = QHBoxLayout(self._body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        area, inside = self._area(), QWidget()
        area.setFixedWidth(SIDE)
        side = QVBoxLayout(inside)
        side.setContentsMargins(18, 16, 18, 16)
        side.setSpacing(12)
        side.addWidget(self.menu)
        side.addLayout(self._titles(big=True))
        side.addWidget(self.parts)
        side.addWidget(self.notice)
        area.setWidget(inside)
        inside.setAutoFillBackground(False)
        row.addWidget(area)
        row.addWidget(self._between())
        right = QVBoxLayout()
        right.setSpacing(0)
        row.addLayout(right, 1)
        return side, right

    @staticmethod
    def _area() -> QScrollArea:
        made = QScrollArea()
        made.setWidgetResizable(True)
        made.setFocusPolicy(Qt.NoFocus)
        made.setFrameShape(QFrame.NoFrame)
        made.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        made.viewport().setAutoFillBackground(False)
        return made

    def _build_list(self) -> None:
        if self.full:
            side, right = self._beside()
            side.addWidget(self.filter)
            self.contents = Contents(self.scale)
            self.contents.picked.connect(lambda key: self._rail_picked(self.current, key))
            side.addWidget(self.contents)
            side.addStretch(1)
            right.addWidget(self._document(), 1)
            right.addWidget(self.reading)
            right.addWidget(self.strip)
            right.addWidget(self.foot)
            return
        column = QVBoxLayout(self._body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        band = QVBoxLayout()
        band.setContentsMargins(20, 11, 20, 10)
        band.setSpacing(9)
        band.addWidget(self.menu)
        band.addLayout(self._titles(big=False))
        band.addWidget(self.parts)
        band.addWidget(self.notice)
        band.addWidget(self.filter)
        column.addLayout(band)
        column.addWidget(line())
        column.addWidget(self._document(), 1)
        column.addWidget(self.reading)
        column.addWidget(self.strip)
        column.addWidget(self.foot)

    def _build_one(self) -> None:
        self.numbers = Numbers(self.scale)
        self.numbers.picked.connect(self.go_to)
        self._numbers_area, self._page_area = self._area(), self._area()
        self._numbers_area.setWidget(self.numbers)
        self.numbers.setAutoFillBackground(False)
        if self.full:
            side, column = self._beside()
            side.addWidget(self._numbers_area, 1)
        else:
            column = QVBoxLayout(self._body)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            band = QVBoxLayout()
            band.setContentsMargins(16, 10, 16, 10)
            band.setSpacing(8)
            band.addWidget(self.menu)
            band.addLayout(self._titles(big=False))
            band.addWidget(self._numbers_area)
            band.addWidget(self.parts)
            band.addWidget(self.notice)
            column.addLayout(band)
            column.addWidget(line())
        column.addWidget(self._page_area, 1)
        self._page_area.verticalScrollBar().valueChanged.connect(self._look_for_mark)
        column.addWidget(self.reading)
        column.addWidget(self.strip)
        column.addWidget(self.foot)

    # ---- opening ----

    def _listed(self) -> list[dict]:
        """The requests to show: those that wait, urgent ones first, those left for later, and those that were finished while the
        window is open. In each of these the requests of one workspace and one session stand together."""
        for request in self.store.open():
            if request["id"] not in self._session and not request.get("aside"):
                self._session.append(request["id"])
        found = [self.store.requests[key] for key in self._session if key in self.store.requests]
        return reviews.by_session([request for request in found if not reviews.put_away(request) and request["state"] != reviews.DISMISSED])

    def _away(self) -> list[dict]:
        """What the owner put away, the newest first."""
        return sorted((request for request in list(self.store.requests.values()) if reviews.put_away(request)), key=lambda request: -request["aside"])

    def _cards(self, requests: list[dict]) -> list[list[dict]]:
        """These requests by their session, in the order they have."""
        found: dict[str, list[dict]] = {}
        for request in requests:
            found.setdefault(self.store.card(request), []).append(request)
        return list(found.values())

    def _left(self, listed: list[dict]) -> list[dict]:
        """What waits beside the open request: first the rest of its card."""
        now = self.store.requests.get(self.current)
        here = self.store.card(now) if now is not None else ""
        return sorted((request for request in listed if reviews.waits(request) and request["id"] != self.current), key=lambda request: self.store.card(request) != here)

    def _next(self) -> str:
        """The request to go on with, or nothing."""
        return next((request["id"] for request in self._left(self._listed())), "")

    def _asked_too(self, request: dict) -> list[tuple[dict, str]]:
        """The small questions of the same session, each with the choice that is on its way."""
        here = self.store.card(request)
        return [(question, self.answer_sent(question["id"])) for question in self.questions() if self.store.card(question) == here] if request["state"] == reviews.WAITING else []

    def board_changed(self) -> None:
        """The questions of a session stand in its card. A helper can have come or gone."""
        if self.isVisible() and self._could_ask != self.store.helper():
            self.show_answer(self.current)
        if self.isVisible() and (request := self.store.requests.get(self.current)) is not None:
            self._show_parts(request, self._listed())

    def _show_parts(self, request: dict, listed: list[dict]) -> None:
        here = self.store.card(request)
        group = [each for each in (self._away() if reviews.put_away(request) else listed) if self.store.card(each) == here]
        self.parts.show_state(group, self.current, self._asked_too(request))

    def open(self, request_id: str = "", keyboard: bool = False, small: bool = False) -> bool:
        """Opens it with this request, or the first one that waits. `keyboard`: the owner clicked for it. `small`: it opens by
        itself, so not in full size this time. False: there is nothing."""
        fresh = not self.isVisible()
        if fresh:
            self._session = [request_id] if request_id in self.store.requests else []  # also one that is over, to read it again
            self._gone, self._unfolded = ("", ""), False
        listed, known = self._listed(), self.store.requests
        if request_id not in known and not (self.store.waiting() if fresh else listed or self.current in known):
            return False
        if fresh and self.full != (full := self._like_full and not small):
            self.full = full
            self._build()
        wanted = request_id if request_id in known else ""
        if wanted or fresh or self.current not in known:
            self.open_request(wanted or listed[0]["id"])
        else:
            self.refresh()
        if fresh:
            self._sit()
        self.appear(keyboard)
        if self.rail is not None:
            self.rail.bring(self.current)
        return True

    def open_request(self, request_id: str, item_id: str = "") -> None:
        if request_id not in self.store.requests:
            return
        self.flush()
        if request_id != self.current:
            self._gone = ("", "")
            self._was_read()
        self.current = request_id
        if request_id not in self._session:
            self._session.append(request_id)
        self._unfolded = self._unfolded or reviews.put_away(self.store.requests[request_id])
        self._refused = False
        self._load(item_id)

    def _load(self, item_id: str = "", place: Place | None = None) -> None:
        """Draws the open request anew. `place`: it is the same one, and goes on there."""
        self._go_on.stop()
        request = self.store.requests[self.current]
        if place is not None and (request["version"], request["fills"]) != (self.version, self.fills):
            self._program_at = time.monotonic()  # it changed, and is only drawn now
        if place is None:
            self._since = time.monotonic()
        self.version, self.fills = request["version"], request["fills"]
        if not self.reader.reads(request):
            self.reader.close()  # another request, or its text is another one now
        self.store.saw(self.current, self.version)
        items = [item["id"] for item in request["items"]]
        first = next((item["id"] for item in request["items"] if reviews.counts(item) and not reviews.answer_of(request, item)), items[0] if items else "")
        self.now_item = item_id if item_id in items else first
        if self.look == ONE and not item_id and (reviews.has_text(request) or not items):
            self.now_item = REPORT if reviews.has_text(request) else SUMMARY
        if self.look == ONE and place is not None:
            page = self._page_for(place, request)
            self.now_item = page if page in [each[0] for each in self._pages(request)] else self.now_item
        if self.doc is not None:
            self.doc.load(request, place or Place(), place is not None)
            self.doc.verticalScrollBar().setValue(0)
        else:
            self._show_page()
        self.refresh()
        if item_id and self.doc is not None and place is None:
            self.doc.bring(self.now_item)
        if self.isVisible():
            self.store.on_screen = self.current

    @staticmethod
    def _page_for(place: Place, request: dict) -> str:
        """The page of the look "one" that shows what the owner saw in a list: the point they worked on, or the one they read."""
        if place.text is not None or place.note:
            return REPORT
        if place.seen or not place.top:
            return place.now if place.seen else REPORT if reviews.has_text(request) else place.now
        return place.top

    @property
    def answering(self) -> bool:
        """The owner has a request open here that still waits."""
        return self.isVisible() and self.store.requests.get(self.current, {}).get("state") == reviews.WAITING

    def refresh_from_store(self, request_id: str) -> None:
        """A request changed. A closed window draws nothing: it does that when it opens."""
        if self.isVisible():
            self.refresh()

    def show_answer(self, request_id: str) -> None:
        """The helper wrote some more. Only its words are drawn, until the answer is whole."""
        request = self.store.requests.get(request_id)
        if not self.isVisible() or request_id != self.current or request is None or request["version"] != self.version:
            return
        box = self.focusWidget()
        follows = isinstance(box, Box) and box is not self.strip.box and not box.visibleRegion().isEmpty()
        if not any(reviews.pending(each) for each in request["questions"]):
            self.refresh()  # a question that has its answer is no open note any more
        for point in self._points().values():
            point.show_questions(request)
        if self.doc is not None:
            self.doc.settle_asked()
        elif self.big is not None:
            part = self.big
            while part is not self._page_area.viewport():
                if part.layout() is not None:
                    part.layout().activate()
                part = part.parentWidget()
            QApplication.sendEvent(self._page_area, QEvent(QEvent.LayoutRequest))
        if self.plan is not None:
            self.plan.show_questions(request)
        self._could_ask = self.store.helper()
        if follows:
            self._see.start()

    # ---- drawing what is new ----

    def refresh(self) -> None:
        """Something changed in the store. Only the parts that changed are drawn again."""
        self.flush()
        listed = self._listed()
        request = self.store.requests.get(self.current)
        if request is None:
            if self.isVisible() and any(reviews.waits(each) for each in listed):
                self.open_request(listed[0]["id"])
            elif self.isVisible():
                self.hide()
            return
        if request["version"] != self.version:
            self._program_at = time.monotonic()
            self._again()
            return
        if request["fills"] != self.fills:
            self._program_at, self.fills = time.monotonic(), request["fills"]
        self._show_heads(request, listed)
        if self.doc is not None:
            self.doc.show_state(request)
        else:
            self._show_numbers(request)
            if self.big is not None:
                self.big.show_state(request)
            if self._page_plan is not None:
                self._page_plan.show_state(request)
            self._fill_summary(request)
        self.strip.show_state(request, self.plan.gone if self.plan is not None else [] if reviews.has_text(request) else [note["id"] for note in request["notes"]])
        if self.rail is not None:
            self.rail.show_state(listed, self._away(), self.current, self.now_item, self._unfolded)
        self._show_foot(request)
        self._show_notice(request, listed)
        self._mark_now()
        self._show_reading()

    def _again(self) -> None:
        """The program changed the request: drawn anew at the same place, and what the owner is writing goes on."""
        writing = next(((item_id, box is point.answer_box, box.textCursor().position(), point.item) for item_id, point in self._points().items()
                        for box in (point.box, point.answer_box) if box is not None and box.hasFocus()), None)
        spot, now = self.doc.verticalScrollBar().value() if self.doc is not None else 0, self.now_item
        card = self.plan.card if self.plan is not None else None
        note = ("", False, 0) if card is None else (card.note["id"], card.box is not None and card.box.hasFocus(), card.box.textCursor().position() if card.box is not None else 0)
        place = self._place()
        self._load(now if not now.startswith("#") else "")
        if self.doc is not None:
            self.doc.bring(self.now_item)
            self.doc.verticalScrollBar().setValue(spot)
        elif now == REPORT != self.now_item and reviews.has_text(self.store.requests[self.current]):
            self.go_to(REPORT)
        if self.plan is not None:
            if place.text is not None:
                self.plan.go_to(*place.text)
            if note[0] and not self.plan.open_card(*note) and note[1]:
                self.setFocus(Qt.OtherFocusReason)  # its part is gone: the note keeps the words, in the list of notes
        if writing is not None and (point := self._points().get(writing[0])) is not None and not reviews.same_point(writing[3], point.item):
            self.setFocus(Qt.OtherFocusReason)  # the next letters were meant for the old question
        elif writing is not None and point is not None:
            if writing[1]:
                point.begin_writing()
            else:
                point.show_details(focus=True)
            box = point.answer_box if writing[1] else point.box
            if box is not None:
                cursor = box.textCursor()
                cursor.setPosition(min(writing[2], len(box.toPlainText())))
                box.setTextCursor(cursor)
        elif place.box == "ask":
            self._write_on(place)

    @property
    def plan(self) -> NotedText | None:
        """The plan or report that is drawn now."""
        return self.doc.plan if self.doc is not None else self._page_plan

    def _points(self) -> dict[str, Point]:
        return dict(self.doc.rows) if self.doc is not None else {self.big.item["id"]: self.big} if self.big is not None else {}

    def _show_heads(self, request: dict, listed: list[dict]) -> None:
        asks = reviews.who(request)
        self.who.set(asks)
        self.who_name.set(asks)
        self.who.setVisible(not self._narrow or bool(asks.place))
        self.who_name.setVisible(self._narrow)
        self.title.setText(request["title"])
        self.why.setText(request.get("why", ""))
        self.why.setVisible(bool(request.get("why")))
        self.kind.setText(kind_of(request))
        self.about.setText(apart([part for part in (f"Through {asks.by}" if asks.by else "", request.get("task", "")) if part], "  ·  "))
        self.about.setVisible(bool(self.about.text()))
        self.when.setText(f"New version {clock(request['updated'])}" if request.get("updated") else clock(request["at"]))
        if self.contents is not None:
            self.contents.show_state(request, self.now_item)
        if self.rail is None:
            name = lambda each: f"{apart([part for part in reviews.who(each)[:2] if part], '  ›  ')}:  {each['title']}"
            away = self._away()
            away = [each for at, each in enumerate(away) if at < AWAY_AT_ONCE or each is request]
            names = [(f"Later · {name(each)}" if each.get("later") else name(each), each["id"]) for each in listed]
            names += [("", None)] * bool(names and away) + [(f"{ended_words(each)[0]} · {name(each)}", each["id"]) for each in away]  # below a line
            if names != [(self.menu.itemText(at), self.menu.itemData(at)) for at in range(self.menu.count())]:
                self.menu.clear()
                for name, key in names:
                    if key is None:
                        self.menu.insertSeparator(self.menu.count())
                    else:
                        self.menu.addItem(name, key)
            self.menu.setCurrentIndex(max(0, self.menu.findData(self.current)))
            self.menu.setVisible(len(names) > 1)
        else:
            self.waiting.setText(f"{len(self._cards([each for each in listed if reviews.waits(each)]))} waiting")
        self._show_parts(request, listed)
        if self.doc is not None:
            self.filter.show_state(request, self.doc.filter)

    def _changed_plan(self, request: dict) -> bool:
        """The text of a plan changed after the owner had it on the screen, and they have not said yet that they saw that."""
        return bool(request.get("plan") and request["around"]) and (self.current, "", request["around"]) not in self._looked

    def _show_foot(self, request: dict) -> None:
        foot, open_now = self.foot, request["state"] == reviews.WAITING
        done, total = reviews.progress(request)
        rest, comments = len(reviews.for_rest(request)), sum(1 for draft in request["answers"].values() if draft.get("details"))
        notes, plan = reviews.notes_in(request), bool(request.get("plan"))
        foot.done = done / total if total else 1.0
        ways = "Select any part of the text to leave a note"
        foot.count.setText(" · ".join([*([f"{done} of {total} answered"] if total else []), *([several(notes, "note")] if notes else [])]) if total or notes
                           else "Nothing to answer here" if not reviews.has_text(request) or not open_now else f"Approve it, or s{ways[1:]}" if plan else ways)
        foot.after.setText(request.get("after", "") if open_now and not reviews.is_report(request) else "")
        foot.after.setVisible(bool(foot.after.text()))
        foot.undo.setVisible(open_now and self.store.can_undo(self.current))
        foot.rest.set(f"Yes to the other {rest}" if done else f"Yes to all {rest}")
        foot.rest.setVisible(open_now and rest > 1)
        away, waits = reviews.put_away(request), reviews.waits(request)
        words = ("Done reading" if reviews.is_report(request) and not comments else f"Send {several(notes, 'note')}" if notes and not done and not comments else "Send" if done == total
                 else f"Send {done}, leave {total - done} open" if done else "Send the comments" if comments and not notes else "Send")
        foot.send.set(words, on=open_now and (done > 0 or comments > 0 or notes > 0 or reviews.is_report(request)))
        foot.send.setVisible(open_now and not request.get("read"))
        foot.approve.sign = "warning" if self._changed_plan(request) else "yes"
        if self._changed_plan(request):
            foot.approve.set("The plan changed: look first", PLAIN)
        else:
            foot.approve.set(f"Approve with {several(notes, 'note')}" if notes else "Approve", GREEN)
        foot.approve.setVisible(open_now and plan)
        for made, on in ((foot.later, waits), (foot.aside, open_now and not away), (foot.put_back, open_now and not waits), (foot.dismiss, open_now or away)):
            made.setVisible(on)
        kinds = {item["kind"] for item in request["items"]}
        last = "Esc normal size" if self.full else "Esc close"
        keys = [*(["Y / N / O answer"] if reviews.YES_NO in kinds else []), *(["1–9 / O pick"] if reviews.CHOICE in kinds else []),
                *(["E explain"] if kinds & {reviews.YES_NO, reviews.CHOICE} else []), "D details", *(["↑ ↓ move"] if self.look != ONE else []), last]
        foot.keys.setText("    ".join(keys if request["items"] else [last]))
        foot.keys.setVisible(open_now)
        foot.update()

    def _show_notice(self, request: dict, listed: list[dict]) -> None:
        left = self._left(listed)
        button, action = ("", None)
        if request["state"] == reviews.DISMISSED:
            button, action = "Undo", lambda: self._bring_back(self.current)
        elif request["state"] != reviews.WAITING:
            button = "Next request" if left else "Close"
            action = (lambda: self.open_request(left[0]["id"])) if left else self.hide
        asks = reviews.who(request)
        name = asks.by or asks.name
        if request["state"] == reviews.DISMISSED:
            self.notice.show_words(None, "You dismissed this. It is hidden.", "Nobody gets a message. It is neither yes nor no.", button, action)
        elif request["state"] == reviews.SENT and request.get("declined"):
            self.notice.show_words(True, f"{name} knows that you will not answer.", "", button, action)
        elif request["state"] == reviews.SENT:
            has = "your answers and notes" if request["items"] and reviews.notes_in(request) else "your answers" if request["items"] else "your notes" if reviews.notes_in(request) else "it"
            said = "" if not request.get("plan") else f"You approved this plan at {clock(request['sent_at'])}. " if request.get("approved") else "The plan is not approved. "
            self.notice.show_words(True, f"{said}{name} has {has}." if said else f"Sent at {clock(request['sent_at'])}. {name} has {has}.", request.get("after", ""), button, action)
        elif request["state"] == reviews.WITHDRAWN:
            self.notice.show_words(False, f"{name} took this back. Nothing was sent.", request.get("reason", ""), button, action)
        elif request["state"] == reviews.EXPIRED:
            self.notice.show_words(False, "This waited too long and expired. Nothing was sent.", "", button, action)
        elif self._refused:
            self.notice.show_words(False, "Nothing was sent yet.", f"{name} changed something a moment before you pressed Send. Look at it, then send again.")
        elif (changed := [item["id"] for item in reviews.changed_items(request)]) and not (self.look == ONE and self.now_item in changed):
            self.notice.show_words(False, f"{name} changed {several(len(changed), 'point')}. Please answer again.", "", "Show", lambda: self.go_to(changed[0]))
        elif steps := [key for item in request["items"] if item.get("was") and not reviews.counts(item) and (key := (self.current, item["id"], item["text"])) not in self._looked]:
            self.notice.show_words(False, f"{name} changed {several(len(steps), 'step')} of the plan.", "", "Show", lambda: self._look_at(steps[0], steps[0][1]))
        elif request["around"] and (key := (self.current, "", request["around"])) not in self._looked:
            said = "this plan. Read it again before you approve it" if request.get("plan") else "the text around your answers. Read it again before you send"
            self.notice.show_words(False, f"{name} changed {said}.", "", "I have seen it", lambda: self._look_at(key))
        elif request.get("aside"):
            until = f"It stays here until {day_of(request['aside'] + reviews.KEEP_DAYS * reviews.DAY_MS)}."
            self.notice.show_words(None, "You have read this." if request.get("read") else "You set this aside. It has no answer.",
                                   until if request.get("read") else f"{until} You can still answer and send it.")
        elif request.get("later"):
            self.notice.show_words(None, "You left this for later.", f"It comes up again {again_words(request['later'])}.")
        else:
            self.notice.show_words()
        urgent = next((each for each in left if each.get("now")), None)
        gone = self.store.requests.get(self._gone[0])
        back = lambda: self._bring_back(self._gone[0])
        if gone is not None and gone["state"] == reviews.DISMISSED:  # first: this can be undone only for some seconds
            self.urgent.show_words(None, self._gone[1], "", "Undo", back)
        elif urgent is not None and request["state"] == reviews.WAITING and not request.get("now"):
            self.urgent.show_words(False, f"{reviews.who(urgent).name} needs an answer now", urgent["title"], "Open", lambda: self.open_request(urgent["id"]))
        elif gone is not None and not reviews.waits(gone):  # not when it was brought back elsewhere
            self.urgent.show_words(None, self._gone[1], "", "Put back", back)
        else:
            self.urgent.show_words()

    def _look_at(self, key: tuple, item_id: str = "") -> None:
        self._looked.add(key)
        if item_id:
            self.go_to(item_id)
        elif self.look == ONE and reviews.has_text(self.store.requests[self.current]):
            self.go_to(REPORT)
        else:
            self.refresh()

    # ---- reading aloud ----

    def read_aloud(self, section: int | None = None, only: bool = False, wait: bool = False) -> bool:
        """Reads the text of the open request, from the start or from a heading; `only`: just that section. `wait`: a program wants
        it, so it cuts off no reply and takes nobody out of what they write."""
        request = self.store.requests.get(self.current)
        if request is None or not reviews.has_text(request):
            return False
        if self.doc is None and self.now_item != REPORT and not (wait and isinstance(self.focusWidget(), Box)):
            self.go_to(REPORT)
        self.reader.load(request, self.plan.reading if self.plan is not None else None)
        self._to_mark = True
        self.reader.start(section, only, wait)
        return True

    def toggle_reading(self, go_on: bool = False) -> None:
        """The key P. `go_on`: also after the end of a section."""
        request = self.store.requests.get(self.current, {})
        if not self.reader.reads(request) or (self.reader.state in (OFF, ENDED) and not (go_on and self.reader.can_go_on)):
            self.read_aloud()
        elif self.reader.state == READS:
            self.reader.pause()
        else:
            self._to_mark = self.plan is not None
            self.reader.go_on()

    def _read_section(self, head: int) -> None:
        """The button at a heading, by its place in the text."""
        request = self.store.requests[self.current]
        self.reader.load(request, self.plan.reading)
        self.read_aloud(next(at for at, section in enumerate(self.reader.sections) if section.start == head), only=True)

    def _show_reading(self) -> None:
        """The mark in the text, and the bar, as the reading is now."""
        request, plan = self.store.requests.get(self.current), self.plan
        reader = self.reader if request is not None and self.reader.reads(request) and self.reader.state else None
        piece = reader.piece if reader is not None else None
        if plan is not None:
            plan.show_spoken(piece.spans if piece is not None else (), reader.sections[reader.section].start if piece is not None and reader.section >= 0 else -1)
        reads = reader is not None and reader.state == READS
        self.listen.sign = "pause" if reads else "play"
        self.listen.set("Pause" if reads else "Go on" if piece is not None else "Read aloud")
        self.listen.update()
        self.listen.setVisible(request is not None and reviews.has_text(request))
        self.reading.show_state(reader)
        self._look_for_mark()

    def _read_changed(self) -> None:
        if self.isVisible():
            self._show_reading()

    def _read_moved(self) -> None:
        """Another sentence is heard. The text follows only an owner who had the one before in sight."""
        if not self.isVisible():
            return
        follows, self._to_mark = self._to_mark or self._mark_seen(), False
        self._show_reading()
        if follows and not self._busy_in_text():
            self.show_mark(calmly=True)

    def _busy_in_text(self) -> bool:
        """The owner writes or marks something in the document, which must not move away under their hand."""
        plan, box = self.plan, self.focusWidget()
        return plan is not None and (plan.card is not None or not plan.bar.isHidden()) or (isinstance(box, Box) and box is not self.strip.box)

    def _mark_seen(self) -> bool:
        """Some of the sentence that is read is in sight."""
        plan = self.plan
        if plan is None or not plan.spoken:
            return False
        place, (top, end) = plan.bounds(plan.spoken[0][0], plan.spoken[-1][1]), plan.sight()
        return place.bottom() - TOP > top and place.top() - TOP < end

    def _look_for_mark(self) -> None:
        """The way back is only there while the mark is out of sight."""
        reader = self.reader
        away = not self.reading.isHidden() and reader.state in (READS, PAUSED, FAILED) and not self._mark_seen()
        self.reading.offer_place(away)

    def show_mark(self, calmly: bool = False) -> None:
        """Goes to what is read now. `calmly`: only when it is not whole in sight, so the text stands still for some sentences."""
        if self.plan is None and self.doc is None:
            self.go_to(REPORT)
        plan = self.plan
        if plan is None or not plan.spoken:
            return
        place, (top, end) = plan.bounds(plan.spoken[0][0], plan.spoken[-1][1]), plan.sight()
        if not calmly or place.top() - TOP < top + 4 or place.bottom() - TOP > end - 12:
            plan.go_to(plan.spoken[0][0], round((end - top) * 0.2))

    # ---- the look "one" ----

    def _pages(self, request: dict) -> list[tuple[str, str, str]]:
        found = [(REPORT, "Plan" if request.get("plan") else "Report", "words" if request["notes"] else "")] if reviews.has_text(request) else []
        found += [(item["id"], str(number), mark_of(request, item)) for number, item in enumerate(request["items"], 1)]
        return found + ([(SUMMARY, "Summary", "")] if len(request["items"]) != 0 else [])

    def _show_numbers(self, request: dict) -> None:
        self.numbers.show_state(self._pages(request), self.now_item)
        if self.full:
            self._numbers_area.setMinimumHeight(min(200, self.numbers.minimumHeight() + 2))
        else:
            self._numbers_area.setFixedHeight(min(96, self.numbers.minimumHeight() + 2))
        if (place := self.numbers.place_of(self.now_item)) is not None:
            self._numbers_area.ensureVisible(round(place.center().x()), round(place.center().y()), 0, 24)

    def _show_page(self) -> None:
        """The point, the report or the summary that is open now."""
        request = self.store.requests[self.current]
        self.big = self._summary = self._page_plan = None
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(16, 16, 16, 16)
        column.setSpacing(12)
        if self.full:  # a column in the middle
            page, column = column, QVBoxLayout()
            middle = QWidget()
            middle.setMaximumWidth(self._most)
            middle.setLayout(column)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(12)
            across = QHBoxLayout()
            across.addStretch(1)
            across.addWidget(middle, 100)
            across.addStretch(1)
            page.addStretch(1)
            page.addLayout(across)
            page.addStretch(2)
        found = next(((item, number) for number, item in enumerate(request["items"], 1) if item["id"] == self.now_item), None)
        if found is not None:
            self.big = BigPoint(request, *found, len(request["items"]), self.scale)
            self._connect(self.big)
            column.addWidget(self.big)
        elif self.now_item == REPORT:
            plan = self._page_plan = NotedText(request, self.scale)
            column.addWidget(plan)
            self._connect_plan(plan)
            plan.show_state(request)
        else:
            card = QFrame()
            card.setObjectName("card")
            inside = QVBoxLayout(card)
            inside.setContentsMargins(1, 6, 1, 6)
            inside.setSpacing(0)
            self._summary, self._summed = inside, None
            self._fill_summary(request)
            column.addWidget(card)
        if not self.full:
            column.addStretch(1)
        self._page_area.setWidget(holder)  # the one before is deleted by this
        holder.setAutoFillBackground(False)  # setWidget turned it on

    def _fill_summary(self, request: dict) -> None:
        """The answers on the last page, as they are now."""
        if self._summary is None:
            return
        if self._summed is request["answers"]:  # a new answer is always a new dict
            return
        self._summed = request["answers"]
        empty(self._summary)
        for number, item in enumerate(request["items"], 1):
            self._summary.addWidget(SummaryLine(request, item, number, lambda key=item["id"]: self.go_to(key), self.scale))

    def go_to(self, key: str) -> None:
        """Another page of the look "one", or another point of the others."""
        self._go_on.stop()
        self.flush()
        self.setFocus(Qt.OtherFocusReason)  # else the next key would go into the box of the point before
        self.now_item = key
        if self.plan is not None:
            self.plan.put_down()
        if self.doc is None:
            self._show_page()
        self.refresh()
        if self.doc is not None:
            self.doc.bring(key)

    # ---- the point the keys work on ----

    def _order(self) -> list[str]:
        request = self.store.requests[self.current]
        return self.doc.order() if self.doc is not None else [page[0] for page in self._pages(request)]

    def step(self, by: int) -> None:
        order = self._order()
        if order:
            at = order.index(self.now_item) + by if self.now_item in order else 0
            if 0 <= at < len(order):
                self.go_to(order[at])

    def _mark_now(self) -> None:
        for key, point in self._points().items():
            point.set_now(self.doc is not None and key == self.now_item)

    def _pick(self, item_id: str) -> None:
        if self.plan is not None:
            self.plan.put_down()
        if item_id != self.now_item:
            self.now_item = item_id
            self._mark_now()
            if self.rail is not None:
                self.rail.show_state(self._listed(), self._away(), self.current, self.now_item, self._unfolded)
            if self.contents is not None:
                self.contents.show_state(self.store.requests[self.current], self.now_item)

    def _rail_picked(self, request_id: str, item_id: str) -> None:
        if request_id != self.current:
            self.open_request(request_id, item_id)
        elif item_id:
            self.go_to(item_id)
        elif self.doc is not None:
            self.doc.verticalScrollBar().setValue(0)

    def _filter(self, wanted: str) -> None:
        self.doc.choose(wanted)
        self.filter.show_state(self.store.requests[self.current], wanted)
        order = self.doc.order()
        if order and self.now_item not in order:
            self._pick(order[0])

    # ---- what the owner does ----

    def _connect(self, point: Point) -> None:
        point.asker = Asker(self.store, self.current, self.refresh)
        point.show_questions(self.store.requests[self.current])
        point.answered.connect(lambda _item, answer, keyboard: self._answered(point.item, answer, keyboard))
        point.wrote.connect(lambda item, words, on=self.current: self._later((on, item, "answer"), lambda: self.store.write(on, item, words, point.item)))
        point.detailed.connect(lambda item, words, on=self.current: self._later((on, item, "details"), lambda: self.store.details(on, item, words, point.item)))
        point.picked.connect(self._pick)
        point.went_on.connect(self._went_on)
        point.writing.connect(self._see.start)
        point.set_now(self.doc is not None and point.item["id"] == self.now_item)

    def _connect_plan(self, plan: NotedText) -> None:
        on = self.current
        request = self.store.requests[on]
        plan.asker = Asker(self.store, on, self.refresh)
        plan.added.connect(lambda kind, start, end: self._add_note(plan, kind, start, end))
        plan.wrote.connect(lambda note, words: self._later((on, note, "note"), lambda: self.store.write_note(on, note, words)))
        plan.keep = lambda: (self.flush(), plan.show_state(self.store.requests.get(on, request)))
        plan.removed.connect(self._remove_note)
        plan.writing.connect(self._see.start)
        plan.left.connect(lambda: (self.flush(), self.setFocus(Qt.OtherFocusReason)))
        plan.play.connect(self._read_section)
        if (former := self.store.former(request)) is not None and (former[1] or former[2]):
            changes = Changes(former[0], former[1], plan.reading, request.get("replies", []), self.scale, former[2])
            changes.setMaximumWidth(plan.maximumWidth())
            changes.show_place.connect(lambda at: plan.go_to(at))
            above = plan.parentWidget().layout() if self.doc is None else self.doc._column
            above.insertWidget(max(0, above.indexOf(plan)), changes) if above.indexOf(plan) >= 0 else above.addWidget(changes)

    def _add_note(self, plan: NotedText, kind: str, start: int, end: int) -> None:
        self.flush()
        made = self.store.add_note(self.current, self.version, kind, **plan.reading.note_at(start, end))
        self.refresh()
        if made and plan is self.plan:
            if kind in reviews.WRITTEN:
                plan.open_card(made, focus=True)
            else:
                self.setFocus(Qt.OtherFocusReason)

    def _remove_note(self, note: str) -> None:
        self.flush()
        self.store.remove_note(self.current, note)
        self.refresh()

    def _to_note(self, note: str) -> None:
        """From the list of notes to its part of the text."""
        if not reviews.has_text(self.store.requests[self.current]):
            return
        if self.doc is None and self.now_item != REPORT:
            self.go_to(REPORT)
        plan = self.plan
        if plan is not None and (mark := next((mark for mark in plan.marks if mark.id == note), None)) is not None:
            plan.go_to(mark.start, 90)
            plan.open_card(note, focus=True)

    def _see_box(self) -> None:
        """The box that has just opened may stand below what is seen."""
        box = self.focusWidget()
        if isinstance(box, Box) and self.doc is not None:
            self.doc.show_box(box)
        elif isinstance(box, Box):
            self._page_area.widget().layout().activate()
            self._page_area.ensureWidgetVisible(box, 0, 20)

    def _commented(self, words: str) -> None:
        on = self.current
        self._later((on, "", "comment"), lambda: self.store.comment(on, words))
        if bool(words.strip()) != bool(self.store.requests.get(on, {}).get("comment")):
            self.flush()  # with the first letter Send can be pressed

    def _later(self, key: tuple[str, str, str], work: Callable[[], object]) -> None:
        if not self._typed:
            self._typed_since = time.monotonic()
        self._typed[key] = work
        if time.monotonic() - self._typed_since < TYPED_MOST or not self._keep.isActive():
            self._keep.start()

    def flush(self) -> None:
        """Keeps what was typed until now."""
        self._keep.stop()
        while self._typed:
            self._typed.pop(next(iter(self._typed)))()

    def _answered(self, item: dict, answer: str, keyboard: bool) -> None:
        """`item`: the point as it is drawn. The answer belongs to that text and to no newer one."""
        self.flush()
        if item.get("was") and time.monotonic() - self._program_at < LOOK_SECONDS:
            return  # it changed under the owner's hand
        kept = self.store.answer(self.current, item["id"], answer, item)
        self.refresh()
        if not kept:
            return
        point = self._points().get(item["id"])
        if point is not None and point.writes_after(answer):
            point.show_details(focus=True)  # the words, or what is right instead: write it, or press Enter
        elif answer:
            if self.look == ONE:
                self._go_on.start()
            elif keyboard:
                self.step(1)

    def _went_on(self, item_id: str) -> None:
        self.setFocus(Qt.OtherFocusReason)
        if item_id == self.now_item:
            self.step(1)

    def send(self, approve: bool = False) -> None:
        """`approve`: with the button that approves the plan. Ctrl+Enter and Send never do."""
        self.flush()
        request = self.store.requests.get(self.current)
        if request is not None and reviews.is_report(request):
            if self.store.read(self.current, self.version):
                self._go_away("")
            return
        if request is not None and request["state"] == reviews.WAITING:
            self._show_foot(request)  # with what was typed a moment ago
        button = self.foot.approve if approve else self.foot.send
        if not button.isEnabled() or button.isHidden():
            return
        if approve and self._changed_plan(request):
            self._to_notice()
            return
        self._refused = time.monotonic() - self._program_at < LOOK_SECONDS or not self.store.send(self.current, self.version, self.fills, approve)
        self.setFocus(Qt.OtherFocusReason)
        self.refresh()
        if self._refused:
            self._to_notice()
        else:
            self._see_notice()

    def _see_notice(self) -> None:
        """Sent or approved: the line above that says so has the button that closes, however far down the owner was."""
        area = self.notice.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:  # else it always stands there
            area.widget().layout().activate()
            ends = self.notice.mapTo(area.widget(), QPoint(0, self.notice.height())).y()
            area.verticalScrollBar().setValue(max(0, ends + 20 - area.viewport().height()))  # the very top, unless a long title is in the way

    def _to_notice(self) -> None:
        """What a program changed is told above the text, which can be far from the buttons."""
        if self.doc is not None:
            self.doc.verticalScrollBar().setValue(0)
        elif reviews.has_text(self.store.requests[self.current]) and self.now_item != REPORT and self._changed_plan(self.store.requests[self.current]):
            self.go_to(REPORT)

    def _go_away(self, said: str, following: str = "") -> None:
        """The open request was put away: the next one that waits, or the window closes. `following`: another one to go on with."""
        gone = self.current
        if not (following := following or self._next()):
            self.hide()
            return
        self.open_request(following)
        self._gone = (gone, said) if said else ("", "")
        self.setFocus(Qt.OtherFocusReason)
        self.refresh()

    def _title_now(self) -> str:
        request = self.store.requests[self.current]
        title = " ".join((reviews.who(request).name if len(self.store.dismissed_with(self.current) or self.store.together(self.current)) > 1 else request["title"]).split())
        return title if len(title) <= 60 else f"{title[:59].rstrip()}…"

    def set_aside(self) -> None:
        """Without an answer to the bottom of the list, with everything that is marked."""
        self.flush()
        if self.store.set_aside(self.current):
            self._go_away(f"“{self._title_now()}” is set aside, at the bottom of the list.")

    def leave_for_later(self, when: str = reviews.BACK) -> None:
        self.flush()
        if self.store.later(self.current, when):
            self._go_away(f"“{self._title_now()}” comes up again {again_words(self.store.requests[self.current]['later'])}.")

    def _bring_back(self, request_id: str) -> None:
        self.store.undismiss(request_id) or self.store.put_back(request_id)
        self.open_request(request_id)

    def dismiss(self) -> None:
        """One click, without an answer, for the whole card. The next one comes; after the last one this stays, with "Undo", until it
        is deleted."""
        self.flush()
        gone, title, away = self.current, self._title_now(), [request["id"] for request in self._away()]
        if not self.store.dismiss(gone):
            return
        # From the ones that were put away it goes on with their next one.
        at, left = away.index(gone) if gone in away else 0, [request["id"] for request in self._away()]
        following = left[min(at, len(left) - 1)] if gone in away and left else self._next()
        if following:
            self._go_away(f"“{title}” is dismissed.", following)
        else:
            self.setFocus(Qt.OtherFocusReason)
            self.refresh()

    def _unfold(self, on: bool) -> None:
        self._unfolded = on
        self.refresh()

    def _was_read(self) -> None:
        """The owner leaves a report they had open for a moment: it is read and needs no Send."""
        request = self.store.requests.get(self.current)
        if request is not None and not self.quits and reviews.is_report(request) and request["version"] == self.version and time.monotonic() - self._since >= READ_SECONDS:
            self.store.read(self.current, self.version)

    # ---- keys ----

    def keyPressEvent(self, event) -> None:
        key, native, control = event.key(), event.nativeVirtualKey(), bool(event.modifiers() & Qt.ControlModifier)
        point = self._points().get(self.now_item)
        if key in (Qt.Key_Escape, Qt.Key_F11) and event.isAutoRepeat():
            return  # held down it is still one press
        plan, plain = self.plan, not control and not event.modifiers() & Qt.AltModifier and not event.isAutoRepeat()
        if plan is not None and ((plain and plan.key(native)) or (key == Qt.Key_Escape and plan.escape())):
            return
        if plain and native == P_KEY and not self.listen.isHidden():
            self.toggle_reading()
        elif key == Qt.Key_F11 or (key == Qt.Key_Escape and self.full):
            self.set_full(not self.full)
        elif key == Qt.Key_Escape:
            self.hide()
        elif key in (Qt.Key_Return, Qt.Key_Enter) and control:
            self.send()
        elif control and key in (Qt.Key_Tab, Qt.Key_Backtab):
            self._other_request(1 if key == Qt.Key_Tab else -1)
        elif control and native == Z_KEY:
            self.flush()
            self.store.undo(self.current)
        elif control or event.modifiers() & Qt.AltModifier:
            super().keyPressEvent(event)
        elif key in (Qt.Key_Down, Qt.Key_Up) or (self.look == ONE and key in (Qt.Key_Right, Qt.Key_Left)):
            self.step(1 if key in (Qt.Key_Down, Qt.Key_Right) else -1)
        elif point is None or event.isAutoRepeat():
            super().keyPressEvent(event)
        elif native in (Y_KEY, N_KEY) and point.item["kind"] == reviews.YES_NO:
            point.choose("yes" if native == Y_KEY else "no", keyboard=True)
        elif native in (O_KEY, E_KEY) and reviews.has_buttons(point.item):
            point.choose(reviews.OTHER if native == O_KEY else reviews.ASK, keyboard=True)
        elif native == D_KEY and point.item["kind"] != reviews.TEXT:
            point.show_details(focus=True)
        elif 0x31 <= native <= 0x39 or 0x61 <= native <= 0x69:
            point.choose_number(native & 0x0F)
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if not point.begin_writing():
                self.step(1)
        else:
            super().keyPressEvent(event)

    def _other_request(self, by: int) -> None:
        listed = [request["id"] for request in self._listed()]
        if len(listed) > 1:
            self.open_request(listed[(listed.index(self.current) + by) % len(listed) if self.current in listed else 0])
            if self.rail is not None:
                self.rail.bring(self.current)

    # ---- the window ----

    def _keep_size(self) -> None:
        self._moved([self.x(), self.y(), self.width(), self.height()])

    def _moved(self, place: list) -> None:
        self.places[self.look] = place
        self.on_place(dict(self.places))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible() and not self.full:
            self._placed.start()  # once, after the last of many small steps

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._among_others()
        self._since = time.monotonic()
        self.store.on_screen = self.current
        if self.doc is not None:
            self.doc.pause(False)
        self.on_seen()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.flush()
        if not event.spontaneous():  # Windows hides it too, when it is made small
            self._was_read()
            self._gone = ("", "")
            self.reader.close()
            self.store.leave()
        if self.doc is not None:
            self.doc.pause(True)
        self.store.on_screen = ""
        self._go_on.stop()
        self._see.stop()
        self.on_seen()
