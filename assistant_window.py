"""The assistant window: a small view that comes by itself, and a full view the owner opens.

- `SmallView` shows what the manager says and its open question. It stays on top and never takes the
  keyboard focus. A reply closes after a reading time, but never before the voice has finished; a question
  stays until it is answered or closed.
- `FullView` has the tasks, all messages, the character, and a box to type in.
- Both show the character, or a voice wave in its place while there is none (`Panel.set_character`).
- The small view has four looks (window_looks.py): the large one, and three that cover less of the screen.
- `Assistant` holds both together: it chooses the mood and decides what is shown where.

What is shown comes from an `AssistantStore`. The look follows design/design-spec.md, section "Assistant window".
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Callable, NamedTuple

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
    QTextEdit, QToolTip, QVBoxLayout, QWidget,
)

from assistant_board import AssistantStore, Who, now_ms, plain
from characters import Character
from directions import Text, apart, follow_typing, in_paragraphs, on_button
from marking import find_sentence, letters
from names import APP_NAME
from review_parts import DISMISS_SAYS, tip
from robot_view import MOODS, RobotView, _with
from wave_view import WaveView
from window_looks import CARD, DRAG_FROM, LOOKS, MOUSE_MS, MOVE_TIP, NOW, SENTENCE, SIGN, Dots, Grip, MiniWave, OneLine, compact_style, first_sentence

SMALL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
FULL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
GLOW = 16  # room around the panel for its light
CUT = 26  # the cut corners: top right and bottom left
EDGE = 16  # between the window and the edge of the screen
SMALL_CUT = 14  # the cut corners of the smaller looks
SMALL_FOOT = 10  # below the few lines of the slim look, so the last one is clear of the cut corner
VIEW_H = 328
WAVE_H, FULL_WAVE_H = 92, 132  # the voice wave, lower than the character: the messages move up
FULL_W, FULL_H = 920, 690
FULL_LEAST = QSize(700, 520)
KEPT = 4  # replies shown at once in the small view
DROPPED = "Where I dropped it"
PLACES = ("Bottom centre", "Top centre", "Bottom right", "Top right", DROPPED)
AFTER_VOICE_SECONDS = 3  # a reply stays at least this long after the voice has finished
VOICE_SILENT_SECONDS = 200  # a voice that gives no sign of life for this long hangs (the slowest one starts in 180)
NO_VOICE_MS = 3_000  # no voice by then: the smaller looks show the whole reply
TIP_AFTER = 5  # looks of MOUSE_MS over the sentence before the tip comes
WATCH_MS = 200  # how often the voice is looked at while a reply is on screen
EDIT, AGAIN = "edit", "again"  # choices of a question that Voice Hub handles itself
DISMISS = "#dismiss"  # the button every question has beside its own
OPEN = "#open:"  # and before the id of a request: the button that opens it in the review window
REQUEST = "r:"  # a request stands here like a question under this and its id
log = logging.getLogger("assistant-window")

SPOKEN = "#5CDBFF"  # the letters that are spoken now: at least 10 to 1 on the panel and on a message
GO_THERE = "open"  # the button of a question that opens its session, and answers nothing
JUST_SECONDS = 1.0  # a question that came this short before a click on ✕ was not what the owner closed
ANSWER_MS = 10_000  # after this long an answer that changed nothing may be given again
AT_ONCE, A_TIME = 16, 6  # messages drawn when the list opens, and older ones added at each step after that

GROUPS = (("problem", "Problem", "#FF4A40"), ("needs-you", "Needs you", "#FFAA32"), ("working", "Working", "#4FD8FF"),
          ("left", "Left open", "#8FA3AE"), ("done", "Done today", "#46F0A0"), ("stopped", "Stopped today", "#8FA3AE"))
FRESH_MS = 3 * 3_600_000  # after this a problem nobody acted on is no news any more; the page of the voice manager uses the same time
RENAMED_MS = 24 * 3_600_000  # so long a task shows the name it had before
QUIET_LINES = {"problem": "Something went wrong", "needs-you": "Waiting for your answer", "working": "Working",
               "done": "Done", "stopped": "Stopped"}


def group_of(task: dict, now: int) -> str:
    """The group of GROUPS a task stands in, or an empty text when it is over since before today."""
    state, ended = task["state"], task.get("finishedAt")
    if state == "problem":
        if now - (ended or task.get("report", {}).get("at") or task.get("changedAt") or now) < FRESH_MS:
            return state
        if not ended:
            return "left"
        state = "stopped"  # it is over, without a result
    if state in ("done", "stopped") and datetime.fromtimestamp((ended or task.get("changedAt") or 0) / 1000).date() != datetime.fromtimestamp(now / 1000).date():
        return ""
    return state


def lines_of(task: dict, question: dict | None, now: int) -> list[str]:
    """What the closed card of a task says: what it asks, how it ended, or what is finished of it and what is in work."""
    report, state = task.get("report", {}), task["state"]
    steps = [step["text"] for step in task.get("steps", ())] or ([report["summary"]] if report.get("status") == "progress" and report.get("summary") else [])
    if question or state == "needs-you":
        lines = [(question or {}).get("text") or "Its request waits behind the round sign"]
    elif state == "working" and steps:
        lines = [f"Finished{f', part {len(steps)}' if len(steps) > 1 else ''}: {steps[-1]}"] + ([f"Now: {report['next']}"] if report.get("next") else [])
    else:
        lines = [report.get("summary") or QUIET_LINES[state]]
        if state == "problem" and report.get("at"):
            lines.append(f"Stands still since {clock(report['at'])}" if not task.get("finishedAt") else f"Ended {clock(task['finishedAt'])}")
    if task.get("was") and now - task.get("renamedAt", 0) < RENAMED_MS:
        lines.append(f"Before: {task['was']}")
    return [line if len(line) < 160 else line[:157].rstrip() + "…" for line in lines]


def reading_seconds(text: str) -> float:
    """Time to read a text at an easy pace, with a few seconds to notice it first."""
    return 4 + len(text.split()) / 3.0


def clock(at: int) -> str:
    """The time of a message, with the day when it was not today."""
    when = datetime.fromtimestamp(at / 1000)
    return f"{when:%H:%M}" if when.date() == datetime.now().date() else f"{when.day} {when:%b %H:%M}"


def style(colour: str) -> str:
    """The look of everything in a view. Setting it goes through every widget below, about 3 ms for each message."""
    c = QColor(colour)
    def light(alpha: float) -> str:
        return f"rgba({c.red()}, {c.green()}, {c.blue()}, {round(alpha * 255)})"
    return f"""
    QWidget {{ font-family: "Segoe UI Variable Text", "Segoe UI"; color: #EAF6FB; }}
    QLabel {{ background: transparent; border: none; }}
    QLabel#name {{ font-size: 15px; font-weight: 600; }}
    QLabel#mood {{ font-size: 14px; font-weight: 600; color: {colour}; }}
    QLabel#task {{ font-size: 14px; font-weight: 600; color: {colour}; }}
    QLabel#text {{ font-size: 16px; color: #F2FAFD; }}
    QLabel#older {{ font-size: 15px; color: #8FB0BE; }}
    QLabel#quiet {{ font-size: 13.5px; color: #A9C3CF; }}
    QFrame#between {{ background: #1E3A47; border: none; }}
    QLabel#group {{ font-size: 13.5px; font-weight: 600; color: #A9C3CF; }}
    QLabel#cardName {{ font-size: 15px; font-weight: 600; }}
    QLabel#cardLine {{ font-size: 14px; color: #B4CBD6; }}
    QLabel#term {{ font-size: 13px; color: #8FB0BE; }}
    QLabel[spoken="true"] {{ selection-color: {SPOKEN}; selection-background-color: transparent; }}
    QLabel#said {{ font-size: 14px; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 0; }}
    QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 60); border-radius: 4px; min-height: 28px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
    QFrame#message {{ background: rgba(255, 255, 255, 13); border-radius: 4px; }}
    QFrame#mine {{ background: rgba(64, 120, 220, 90); border-radius: 4px; }}
    QPushButton {{ font-size: 14px; border-radius: 4px; min-height: 0; padding: 7px 14px; font-weight: 400;
                   color: #FFFFFF; border: 1px solid {light(0.6)}; background: {light(0.12)}; }}
    QPushButton:hover {{ background: {light(0.26)}; }}
    QPushButton:focus {{ border: 2px solid #FFFFFF; padding: 6px 13px; }}
    QPushButton:disabled {{ color: #8FA3AE; border-color: rgba(255, 255, 255, 40); background: rgba(255, 255, 255, 10); }}
    QPushButton#primary {{ background: {colour}; color: #04101A; font-weight: 600; }}
    QPushButton#danger {{ background: #E5382E; color: #FFFFFF; border-color: #FF7A70; font-weight: 600; }}
    QPushButton#danger:hover {{ background: #F04B40; }}
    QPushButton#primary:disabled, QPushButton#danger:disabled {{ color: #8FA3AE; background: rgba(255, 255, 255, 16); border-color: rgba(255, 255, 255, 40); }}
    QPushButton#head {{ color: #DCEBF2; background: transparent; border: 1px solid transparent; padding: 3px 8px; font-size: 13.5px; }}
    QPushButton#head:hover {{ color: #FFFFFF; background: rgba(255, 255, 255, 24); }}
    QPushButton#voice {{ color: #DFF6FF; background: transparent; border: 1px solid {light(0.5)}; padding: 3px 9px; font-size: 13.5px; }}
    QPushButton#voice:!checked {{ color: #FFC2BD; border-color: #EF4444; background: rgba(239, 68, 68, 45); }}
    QPushButton#tab {{ color: #A9C3CF; background: transparent; border: none; border-bottom: 2px solid rgba(255, 255, 255, 26);
                       border-radius: 0; padding: 9px 6px; font-size: 14.5px; }}
    QPushButton#tab:hover {{ color: #FFFFFF; }}
    QPushButton#tab:checked {{ color: #FFFFFF; border-bottom: 2px solid {colour}; font-weight: 600; }}
    QCheckBox {{ font-size: 13.5px; color: #C9DDE6; spacing: 6px; }}
    QTextEdit {{ font-size: 16px; color: #FFFFFF; background: rgba(255, 255, 255, 18); border: 1px solid rgba(255, 255, 255, 51);
                      border-radius: 4px; padding: 4px 6px; selection-background-color: #2F6BFF; }}
    QTextEdit:focus {{ border: 1px solid {colour}; }}
    QToolTip {{ background: #0B1B26; color: #EAF6FB; border: 1px solid #2B4552; padding: 4px 6px; }}
    """


def words(text: str, name: str, select: bool = False, left: bool = False) -> QLabel:
    """A text as it is: nothing in it is read as markup. `left`: a line of facts, always from left to right."""
    made = Text(text, left)
    made.setObjectName(name)
    made.setWordWrap(True)
    if select:
        made.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return made


def line_between() -> QFrame:
    made = QFrame()
    made.setObjectName("between")
    made.setFixedHeight(1)
    return made


def asker(who: Who) -> str:
    """Who asks, in one line: the workspace, the session, and through whom it came."""
    return apart([part for part in (who.place, who.name) if part], "  ›  ") + (f"  ·  through {who.by}" if who.by else "")


def empty(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            empty(item.layout())
            item.layout().deleteLater()


class Follower:
    """Keeps what is new in sight in a list that scrolls, unless the owner scrolled up to read.

    The owner is followed again when they return to the end, or with `release`.
    """

    def __init__(self, area: QScrollArea) -> None:
        self._area, self._bar = area, area.verticalScrollBar()
        self.held = False  # the owner reads something further up
        self.whole_lines = False  # where only a few lines are in sight, none of them is cut in half
        self._bar.actionTriggered.connect(self._moved)  # only what the owner does, not what the program does

    def _moved(self, _action: int) -> None:
        to = self._bar.sliderPosition()
        if to >= self._bar.maximum() - 4:
            self.held = False
        elif to < self._bar.value():
            self.held = True

    def release(self) -> None:
        self.held = False

    def settle(self) -> None:
        """The list takes its new height now. Qt would do it a moment later, and until then it ends too early."""
        self._area.widget().layout().activate()
        QApplication.sendEvent(self._area, QEvent(QEvent.LayoutRequest))

    def begin(self, row: QWidget | None) -> None:
        """Something new came: its beginning is at the top, or its end at the bottom when it is short."""
        self.settle()
        if row is not None and not self.held:
            self._bar.setValue(max(0, row.y() - 5))

    def to_end(self) -> None:
        self.settle()
        if not self.held:
            self._bar.setValue(self._bar.maximum())

    def read(self, label: QLabel, start: int, end: int) -> None:
        """These letters of `label` are spoken now: scroll down until they are in sight. It never scrolls up."""
        self.settle()
        if self.held:
            return
        top, bottom = (label.y() + letters_height(label, letter) for letter in (start, end))
        line = label.fontMetrics().lineSpacing()
        high = self._area.viewport().height()
        wanted = min(bottom + line - high, top - 2 * line)  # one line more than is spoken; its beginning stays in sight
        if self.whole_lines:
            up, most = -(-(wanted - label.y()) // line), (self._bar.maximum() - label.y()) // line
            wanted = label.y() + min(up, most) * line if min(up, most) > 0 else 0
        self._bar.setValue(max(self._bar.value(), wanted))


def mark(label: Text | None, sentence: str, before: int) -> None:
    """Marks the sentence that is spoken now, or none for an empty one. Only this label is painted again.

    It is the label's own selection: nothing is laid out again, and the text cannot jump. A selection of the owner stays.
    """
    if label is None:
        return
    now = (label.selectionStart(), label.selectedText()) if label.hasSelectedText() else None
    if now is not None and now != label.property("marked"):
        label.show_spoken(False)
        return  # the owner selected this
    place = find_sentence(label.text(), sentence, before) if sentence else None
    if place is not None:
        wanted = (place[0], label.text()[place[0]:place[1]])
        label.show_spoken(True)
        if wanted != now:
            label.setSelection(place[0], place[1] - place[0])
            label.setProperty("marked", (label.selectionStart(), label.selectedText()))
    elif now is not None:
        label.setSelection(0, 0)
        label.setProperty("marked", None)
        label.show_spoken(False)


def letters_height(label: QLabel, letters: int) -> int:
    """How far down in a text its first `letters` letters end."""
    room = QRect(0, 0, max(1, label.contentsRect().width()), 1_000_000)
    return label.fontMetrics().boundingRect(room, int(Qt.TextWordWrap), label.text()[:max(1, letters)]).height()


def reveal(layout: QLayout) -> None:
    """Shows new rows at once. Qt would do it a moment later, and until then they count as having no height."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is not None and item.widget().parentWidget() is not None:
            item.widget().show()
        elif item.layout() is not None:
            reveal(item.layout())
    layout.activate()


class Flow(QWidget):
    """Buttons side by side, going on in the next row when one is full."""

    def __init__(self, gap: int = 8) -> None:
        super().__init__()
        self._gap = gap
        self.buttons: list[QPushButton] = []
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def add(self, button: QPushButton) -> None:
        button.setParent(self)
        self.buttons.append(button)
        self.updateGeometry()

    def _place(self, width: int, move: bool) -> int:
        x = y = row = 0
        for button in self.buttons:
            size = button.sizeHint()
            wide = min(size.width(), width)
            if x and x + wide > width:
                x, y, row = 0, y + row + self._gap, 0
            if move:
                button.setGeometry(x, y, wide, size.height())
            x, row = x + wide + self._gap, max(row, size.height())
        return y + row

    def heightForWidth(self, width: int) -> int:
        return self._place(max(1, width), False)

    def hasHeightForWidth(self) -> bool:
        return True

    def sizeHint(self) -> QSize:
        return QSize(200, self.heightForWidth(max(200, self.width())))

    def minimumSizeHint(self) -> QSize:
        return QSize(60, self.heightForWidth(max(60, self.width())))

    def resizeEvent(self, _event) -> None:
        self._settle()

    def showEvent(self, _event) -> None:
        self._settle()

    def _settle(self) -> None:
        """Places the buttons and takes the height of all their rows. The layout above keeps the height from before the
        width was known, which is one row, and the second row was cut off."""
        high = self._place(self.width(), True)
        if self.buttons and self.minimumHeight() != high:
            self.setFixedHeight(high)


class QuestionBox(QWidget):
    """One open question. `chosen(question id, choice id)`.

    Its buttons are in `flow`, for the view to put below the part that scrolls: they are always in sight.
    """

    chosen = Signal(str, str)

    def __init__(self, question: dict, sent: str = "", note: str = "", focus: bool = False, titled: bool = True) -> None:
        super().__init__()
        self.question = question
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(5)
        column.addWidget(words(asker(question["who"]), "older", left=True))
        if titled or not question.get("text"):
            column.addWidget(words(question["title"], "task"))
        for key, start in (("heard", "I heard: "), ("understood", "I understood: ")):
            if question.get(key):
                column.addWidget(words(f"{start}“{question[key]}”", "older"))
        if question.get("text"):
            column.addWidget(words(question["text"], "text", select=not focus))
        listed = [detail for detail in question.get("details", []) if detail and detail not in question.get("text", "")]
        if listed:
            column.addWidget(words("\n".join(f"•  {detail}" for detail in listed), "said"))
        self.flow = Flow()
        # What else waits from the same session: one card has all of it.
        for request in question.get("requests", []):
            if question["id"] != f"{REQUEST}{request['id']}":
                column.addWidget(words(f"Also waits: {request['title']}", "older"))
        opens = [{"id": f"{OPEN}{request['id']}", "label": request["button"], "style": "primary" if question["id"].startswith(REQUEST) else "plain"} for request in question.get("requests", [])]
        for choice in [*question.get("choices", []), *opens]:
            label = choice["label"].replace("&", "&&")
            button = QPushButton(on_button(f"{label}  ·  sent" if choice["id"] == sent else label))
            button.setObjectName(choice["style"])
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.StrongFocus if focus else Qt.NoFocus)
            button.setAutoDefault(False)
            button.setEnabled(not sent)
            button.clicked.connect(lambda _on=False, choice=choice: self.chosen.emit(question["id"], choice["id"]))
            self.flow.add(button)
        leave = QPushButton("Dismiss")
        leave.setObjectName("plain")
        leave.setCursor(Qt.PointingHandCursor)
        leave.setFocusPolicy(Qt.StrongFocus if focus else Qt.NoFocus)
        leave.setAutoDefault(False)
        leave.setEnabled(not sent)
        leave.setToolTip(tip(f"{DISMISS_SAYS} The round sign brings it back."))
        leave.clicked.connect(lambda _on=False: self.chosen.emit(question["id"], DISMISS))
        self.flow.add(leave)
        if note:
            column.addWidget(words(note, "quiet"))


class Panel(QWidget):
    """The dark panel with its two cut corners and the light around it, in the colour of the mood."""

    def __init__(self, flags) -> None:
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.colour = QColor(MOODS["calm"][1])
        self._drawn: QPixmap | None = None
        self._grab: QPoint | None = None  # where the mouse holds the window during a drag
        self.cut = CUT
        self.extra_style = ""  # what a look changes in `style`
        self.tinted: list[QWidget] = []  # the parts that show the colour of the mood; none: all of it
        self.setStyleSheet(style(self.colour.name()))

    def set_colour(self, colour: str) -> None:
        if QColor(colour) != self.colour:
            self.colour = QColor(colour)
            look = style(colour) + self.extra_style
            for part in self.tinted or [self]:
                part.setStyleSheet(look)
            self._drawn = None
            self.update()

    def _shape(self, inset: float) -> QPolygonF:
        r = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        cut = self.cut
        return QPolygonF([r.topLeft(), QPointF(r.right() - cut, r.top()), QPointF(r.right(), r.top() + cut), r.bottomRight(),
                          QPointF(r.left() + cut, r.bottom()), QPointF(r.left(), r.bottom() - cut)])

    def paintEvent(self, _event) -> None:
        ratio = self.devicePixelRatioF()
        if self._drawn is None or self._drawn.size() != self.size() * ratio:
            self._drawn = QPixmap(self.size() * ratio)
            self._drawn.setDevicePixelRatio(ratio)
            self._drawn.fill(Qt.transparent)
            p = QPainter(self._drawn)
            p.setRenderHint(QPainter.Antialiasing)
            for step in range(14):  # the light: many thin layers, from almost nothing outside to stronger at the edge
                p.setPen(QPen(_with(self.colour, 0.006 + 0.0042 * step), GLOW * 2 - 2 - 2.2 * step, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolygon(self._shape(GLOW))
            edge = QLinearGradient(GLOW, GLOW, self.width() - GLOW, self.height() - GLOW)
            for at, strength in ((0, 1.0), (0.45, 0.35), (1, 0.9)):
                edge.setColorAt(at, _with(self.colour, strength))
            p.setBrush(QColor("#04101A"))
            p.setPen(QPen(edge, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.MiterJoin))
            p.drawPolygon(self._shape(GLOW))
            p.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._drawn)
        p.end()

    def resizeEvent(self, event) -> None:
        self._drawn = None
        super().resizeEvent(event)

    # ---- the header: a dot, the name, the mood, and what the view adds ----

    short = False  # only the picture on the Voice button, where there is little room
    text_only = False  # no voice is made at all; without it a voice that is off is only muted

    def _build_header(self) -> tuple[QWidget, QHBoxLayout]:
        self.header = header = QWidget()
        header.setCursor(Qt.SizeAllCursor)
        header.installEventFilter(self)
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 7, CUT + 2, 7)
        row.setSpacing(8)
        self._dot = QLabel()
        self._dot.setFixedSize(9, 9)
        row.addWidget(self._dot)
        self.title = QLabel("Assistant")
        self.title.setObjectName("name")
        self.title.setTextFormat(Qt.PlainText)
        row.addWidget(self.title)
        self.mood_label = QLabel()
        self.mood_label.setObjectName("mood")
        row.addWidget(self.mood_label)
        row.addStretch(1)
        self.voice_button = QPushButton()
        self.voice_button.setObjectName("voice")
        self.voice_button.setCheckable(True)
        self.voice_button.setChecked(True)
        self.voice_button.setCursor(Qt.PointingHandCursor)
        self.voice_button.setFocusPolicy(Qt.NoFocus)
        row.addWidget(self.voice_button)
        self._show_voice()
        return header, row

    def _head_button(self, text: str, tip: str, action) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("head")
        button.setCursor(Qt.PointingHandCursor)
        button.setFocusPolicy(Qt.NoFocus)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.clicked.connect(lambda _on=False: action())
        return button

    def set_mood(self, mood: str, speaking: bool, name: str) -> None:
        word, colour = MOODS[mood]
        self.set_colour(colour)
        self.title.setText(name)
        self.mood_label.setText(word)
        self._dot.setStyleSheet(f"background: {colour}; border-radius: 4px;")
        self.robot.set_mood(mood, speaking)
        self.wave.set_mood(mood, speaking)

    def _show_voice(self) -> None:
        on = self.voice_button.isChecked()
        picture, name = ("🔊", "Voice on") if on else ("🔇", "Text only" if self.text_only else "Muted")
        self.voice_button.setText(picture if self.short else f"{picture} {name}")
        self.voice_button.setAccessibleName(name)
        self.voice_button.setToolTip("Replies are spoken. Click to mute them now." if on
                                     else "Replies are only shown as text. Click to hear them." if self.text_only
                                     else "Replies play without sound. Click to hear them now.")

    def set_voice(self, on: bool, text_only: bool = False) -> None:
        """Show the voice as on, muted or text only after a change elsewhere, without reporting it back."""
        self.text_only = text_only
        self.voice_button.blockSignals(True)
        self.voice_button.setChecked(on)
        self.voice_button.blockSignals(False)
        self._show_voice()

    def set_character(self, character: Character | None) -> None:
        """None: the voice wave takes its place."""
        self.robot.set_character(character)
        self.robot.setVisible(character is not None)
        self.wave.setVisible(character is None)

    def set_effects(self, on: bool) -> None:
        self.robot.set_effects(on)
        self.wave.set_effects(on)

    # ---- dragging by the header ----

    def dropped(self) -> None:
        """The owner moved the window."""

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "header", None):
            kind = event.type()
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and self._may_move():
                self._grab = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if kind == QEvent.MouseMove and self._grab is not None:
                self.move(event.globalPosition().toPoint() - self._grab)
                return True
            if kind == QEvent.MouseButtonRelease and self._grab is not None:
                self._grab = None
                self.dropped()
                return True
        return super().eventFilter(watched, event)

    def _may_move(self) -> bool:
        return True


class SmallView(Panel):
    """Comes by itself and never takes the keyboard focus.

    `look` says how much of the screen it covers. Its parts are always all there; `_arrange` shows the ones that are
    needed: the card with the text, or in two of the looks only the spoken sentence or a sign (`shape`). There clicks go
    through the window, and a `Grip` above the wave or the sign takes the mouse. A question always brings the card.
    """

    closed = Signal()  # after it went away, for whatever reason
    shown = Signal(bool)
    dismissed = Signal()  # the owner closed it
    open_full = Signal()
    moved = Signal(int, int)
    chosen = Signal(str, str)
    timed_out = Signal()
    look = NOW
    _reply: QLabel | None = None  # these are asked for while the window is still being built, see `eventFilter`
    _sign: QWidget | None = None
    _held_by: tuple = ()
    _press: tuple[QPoint, QPoint] | None = None
    drawn_again = Signal()  # the rows are new, so a mark on the spoken sentence is gone
    short = True

    def __init__(self, level: Callable[[], float]) -> None:
        super().__init__(SMALL_FLAGS)
        self.setWindowTitle(APP_NAME)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.place = PLACES[0]
        self.spot: tuple[int, int] | None = None  # used with DROPPED
        self.shape = CARD  # what is on screen now
        self.opened = False  # the owner wants to read all of it, until the window goes
        self.peeking = False  # all of it is there only while the mouse is over it
        self.silent = False  # the reply is only shown: no voice will read it
        self.followed = False  # the voice told where it is in the newest reply
        self._sentence = ""  # the one that is spoken now, as it is written in the reply
        self._short = False  # the rows hold only the question, without the whole reply above it
        self._character = False
        self._held_by: tuple = ()  # the parts that move the window, see `eventFilter`
        self._press: tuple[QPoint, QPoint] | None = None  # the mouse and the window when the button went down
        self._pointed = 0  # how long the mouse has been over the window, in looks
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)  # else only the active window has tips, and this one never is
        self._signs: tuple[QWidget, ...] = ()  # never covered, see `keep_clear_of`
        self._sign_spot = QRect()
        self.setFixedWidth(self._wide + 2 * GLOW)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(GLOW + 1, GLOW + 1, GLOW + 1, GLOW + 1)
        outer.setSpacing(0)
        header, row = self._build_header()
        self.mini, self.about = MiniWave(level, 11, 18), OneLine("task")
        self.mini.setCursor(Qt.PointingHandCursor)
        self.mini.setToolTip(f"Click for the whole reply, or only a part of it. {MOVE_TIP}")
        self.mini.clicked.connect(self.toggle)
        self.dots = Dots()
        row.insertWidget(0, self.dots)
        row.insertWidget(1, self.mini)
        row.insertWidget(2, self.about)
        self.open_button = self._head_button("Open", "Open the tasks and all messages", self.open_full.emit)
        row.addWidget(self.open_button)
        self.close_button = self._head_button("✕", "Close. A question goes on waiting behind the round sign", self._dismiss)
        row.addWidget(self.close_button)
        outer.addWidget(header)
        self.robot, self.wave = RobotView(level), WaveView(level)
        for picture, high in ((self.robot, VIEW_H), (self.wave, WAVE_H)):
            picture.setFixedHeight(high)
            picture.setCursor(Qt.PointingHandCursor)
            picture.setToolTip(f"Click to open the tasks and all messages. {MOVE_TIP}")
            picture.clicked.connect(self.open_full)
            outer.addWidget(picture)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._inner = QWidget()
        self._rows = QVBoxLayout(self._inner)
        self._rows.setContentsMargins(20, 12, 18, 14)
        self._rows.setSpacing(6)
        self._scroll.setWidget(self._inner)
        outer.addWidget(self._scroll)
        self._pinned = QWidget()
        self._buttons = QVBoxLayout(self._pinned)
        self._buttons.setContentsMargins(20, 2, 18, 18)
        outer.addWidget(self._pinned)
        self._build_small_parts(level, outer)
        self.follower = Follower(self._scroll)
        self._newest: QWidget | None = None
        self._reply: QLabel | None = None  # the text of the newest reply
        self._above: QLabel | None = None  # the spoken sentence above a question, in the smaller looks
        self._drawn_look = ""  # the look the parts were arranged for
        self._filled: tuple | None = None  # what `fill` got the last time
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.timed_out)
        self._wait_ms = 0
        self._held = False  # the voice is not finished: no time counts
        self._over = False  # the mouse is over the window
        self.question_box: QuestionBox | None = None
        self._held_by = (self.header, self.mini, self.robot, self.wave, self._inner, self._scroll.viewport(), self._pinned)
        for part in self._held_by:
            if part is not self.header:  # it has the filter already
                part.installEventFilter(self)
        self._arrange()

    # ---- the smaller looks ----

    @property
    def _wide(self) -> int:
        return LOOKS[self.look].wide

    @property
    def whole(self) -> bool:
        """The whole reply is on screen, as far as it fits: today's window, or it was opened, or no voice reads it."""
        return self.look == NOW or self.opened or self.peeking or self.silent or not self.voice_button.isChecked()

    def _build_small_parts(self, level: Callable[[], float], outer: QVBoxLayout) -> None:
        self.strip, self.sign = QWidget(), QWidget()
        row = QHBoxLayout(self.strip)
        row.setContentsMargins(14, 8, 16, 9)
        row.setSpacing(10)
        self.strip_dots, self.strip_wave = Dots(), MiniWave(level, 9, 24)
        row.addWidget(self.strip_dots, 0, Qt.AlignVCenter)
        row.addWidget(self.strip_wave, 0, Qt.AlignVCenter)
        self.said = words("", "text")
        row.addWidget(self.said, 1, Qt.AlignVCenter)
        row = QHBoxLayout(self.sign)
        row.setContentsMargins(15, 0, 15, 0)
        row.setSpacing(9)
        self.sign.setFixedHeight(32)
        self.sign_dots, self.sign_wave = Dots(), MiniWave(level, 13, 20)
        row.addWidget(self.sign_dots)
        row.addWidget(self.sign_wave)
        self.sign_about = OneLine("task")
        self.sign_about.setMaximumWidth(220)
        row.addWidget(self.sign_about)
        for part in (self.strip, self.sign):
            outer.addWidget(part)
            part.hide()
        self.grip = Grip(self, SMALL_FLAGS)
        self.grip.clicked.connect(self.toggle)
        self.grip.dropped.connect(self.dropped)
        self.grip.rested.connect(self._peek)
        self._mouse = QTimer(self)  # runs only while the text is open because the mouse is there
        self._mouse.setInterval(MOUSE_MS)
        self._mouse.timeout.connect(self._look_for_mouse)
        self._pointing = QTimer(self)  # runs only while the window is on screen
        self._pointing.setInterval(MOUSE_MS)
        self._pointing.timeout.connect(self._show_the_handle)

    def set_look(self, look: str) -> None:
        """At once, also for what is on screen."""
        look = look if look in LOOKS else NOW
        if look == self.look:
            return
        self.look = look
        self.opened = False
        self._end_peek()
        self.extra_style = "" if look == NOW else compact_style(look)
        self.setStyleSheet(style(self.colour.name()) + self.extra_style)
        self.again()

    def again(self) -> None:
        """What is on screen follows a change of the look, of the voice, or of what the owner wants to read."""
        if self._filled is not None and self._short != self._is_short(self._filled[1]) or self.look != self._drawn_look:
            filled = self._filled or ([], None, "", "", (), 0)
            self._filled = None
            self.fill(*filled)
            self.drawn_again.emit()
        else:
            self.fit()
            self.follower.settle()

    def toggle(self) -> None:
        """The wave was clicked: the whole reply, or the small view again. What the mouse opened stays open now.

        The sign goes back only when the mouse has left, or it would open again at once.
        """
        self.opened = not self.opened
        self._end_peek()
        if not self.opened and LOOKS[self.look].small == SIGN and self._under_mouse():
            self.peeking = True
            self._mouse.start()
        self.again()
        if self.opened and self._reply is not None and self._sentence:
            place = find_sentence(self._reply.text(), self._sentence)
            if place is not None:
                self.follower.read(self._reply, *place)

    def _peek(self) -> None:
        """The mouse rests on the sign."""
        if self.shape == SIGN:
            self.peeking = True
            self.again()
            self._mouse.start()

    def _end_peek(self) -> None:
        self.peeking = False
        self._mouse.stop()

    def _show_the_handle(self) -> None:
        """The dots light up while the mouse is anywhere over the window. Clicks go through the sentence, so whoever wants
        to drag it there is told where to hold it: Windows never says that the mouse is over that part."""
        over = self._under_mouse()
        for dots in (self.dots, self.strip_dots, self.sign_dots):
            dots.light(over)
        self._pointed = self._pointed + 1 if over else 0
        if self._pointed == TIP_AFTER and self.shape == SENTENCE and not self.grip.underMouse():
            QToolTip.showText(self.grip.geometry().bottomLeft() + QPoint(0, 2), "Drag the dots to move this window", self.grip)

    def _under_mouse(self) -> bool:
        return self.geometry().adjusted(GLOW, GLOW, -GLOW, -GLOW).contains(QCursor.pos())

    def _look_for_mouse(self) -> None:
        """A window that changed under a mouse that rests does not always hear that it came or went."""
        inside = self._under_mouse()
        if inside != self._over:
            self._mouse_came() if inside else self._mouse_left()
        if not inside and self._grab is None:
            self._end_peek()
            self.again()

    def say(self, sentence: str, before: int = 0) -> None:
        """The voice begins this sentence of the newest reply. `before`: letters spoken before it."""
        self.followed = True
        text = self._filled[0][-1][1] if self._filled is not None and self._filled[0] else ""
        place = find_sentence(text, sentence, before)
        self._show_sentence(text[place[0]:place[1]] if place is not None else sentence)

    def _show_sentence(self, sentence: str) -> None:
        self._sentence = sentence
        shown = [label for label in (self.said, self._above) if label is not None and label.text() != sentence]
        for label in shown:
            label.setText(sentence)
        if shown and self.isVisible() and (self.shape == SENTENCE or self._above is not None):
            self.fit()

    def _is_short(self, question: dict | None) -> bool:
        return question is not None and not self.whole

    def _arrange(self) -> None:
        """Shows the parts that belong to the look, and lets clicks through where there is nothing to press."""
        now = self.look == NOW
        asked = self._filled is not None and self._filled[1] is not None
        shape = CARD if self.whole or asked else LOOKS[self.look].small
        card = shape == CARD
        for part, there in ((self.header, card), (self.robot, card and now and self._character), (self.wave, card and now and not self._character),
                            (self._scroll, card), (self._pinned, card and self._buttons.count() > 0),
                            (self.strip, shape == SENTENCE), (self.sign, shape == SIGN),
                            (self._dot, now), (self.title, now), (self.mood_label, now), (self.mini, not now), (self.about, not now)):
            if part.isHidden() == there:
                part.setVisible(there)
        if (shape, self.look) != (self.shape, self._drawn_look):
            self.shape, self._drawn_look = shape, self.look
            self.cut = CUT if now else SMALL_CUT
            self.header.layout().setContentsMargins(*((14, 7, CUT + 2, 7) if now else (14, 0, SMALL_CUT + 6, 0)))
            self.header.layout().setSpacing(8 if now else 4)
            self.header.setMinimumHeight(0 if now else 32)
            self.header.setMaximumHeight(16_777_215 if now else 32)
            self._rows.setContentsMargins(*((20, 12, 18, 14) if now else (14, 2, 14, 12)))
            self._buttons.setContentsMargins(*((20, 2, 18, 18) if now else (14, 0, 14, 14)))
            self._drawn = None
            self._let_through()

    def _let_through(self) -> None:
        """Clicks go to the program behind the window while it shows only a sentence or a sign."""
        window, through = self.windowHandle(), self.shape != CARD
        if window is not None and bool(window.flags() & Qt.WindowTransparentForInput) != through:
            window.setFlag(Qt.WindowTransparentForInput, through)
            self.repaint()  # Windows forgets the picture, and with it where the window can be clicked
        self._place_grip()

    def _place_grip(self) -> None:
        if self.shape == CARD or not self.isVisible():
            self.grip.hide()
            return
        edges = self.strip.layout().contentsMargins()
        wide = (self.width() - 2 * GLOW if self.shape == SIGN else
                edges.left() + self.strip_dots.width() + self.strip_wave.width() + 2 * self.strip.layout().spacing())
        self.grip.setToolTip(MOVE_TIP if self.shape == SIGN else f"{MOVE_TIP}. Click for the whole reply")
        self.grip.setGeometry(self.x() + GLOW, self.y() + GLOW, wide, self.height() - 2 * GLOW)
        if not self.grip.isVisible():
            self.grip.show()
            self.grip.raise_()

    def _shape(self, inset: float) -> QPolygonF:
        if self.shape != SIGN:
            return super()._shape(inset)
        path, r = QPainterPath(), QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        return path.toFillPolygon()

    def set_mood(self, mood: str, speaking: bool, name: str) -> None:
        super().set_mood(mood, speaking, name)
        for wave in (self.mini, self.strip_wave, self.sign_wave):
            wave.set_mood(mood, speaking)
        self._name_task()

    def set_effects(self, on: bool) -> None:
        super().set_effects(on)
        for wave in (self.mini, self.strip_wave, self.sign_wave):
            wave.set_effects(on)

    def set_character(self, character: Character | None) -> None:
        super().set_character(character)
        self._character = character is not None
        self._arrange()

    def _show_voice(self) -> None:
        super()._show_voice()
        if self.look != NOW:
            self.again()  # without a voice nothing is read out, so all of it has to be there

    def _name_task(self) -> None:
        """What it is about, in the header of the smaller looks and on the sign."""
        replies, question = self._filled[:2] if self._filled is not None else ([], None)
        about = question["title"] if question is not None else replies[-1][0] if replies else ""
        self.about.set_whole(about or self.title.text())
        self.sign_about.set_whole(about or self.title.text())

    def _dismiss(self) -> None:
        self.dismissed.emit()
        self.go()

    def go(self) -> None:
        self.wait(0)
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def wait(self, ms: int) -> None:
        """Close after this long; 0: stay. With the mouse over it, the time begins when the mouse leaves."""
        self._wait_ms = ms
        self._held = False
        if ms and not self._over:
            self._timer.start(ms)
        else:
            self._timer.stop()

    def hold(self) -> None:
        """Stay until `wait` is called again: the voice is still speaking, or about to."""
        self._held = True
        self._timer.stop()

    @property
    def waiting(self) -> bool:
        return self._wait_ms > 0

    def fill(self, replies: list[tuple[str, str]], question: dict | None, sent: str = "", note: str = "",
             others: tuple[tuple[dict, str, str], ...] = (), closed: int = 0) -> None:
        """`replies` are (task, text), the newest last. The question comes below them, and below it `others`, each a question, the
        choice that is on its way and a note: every open question is there, with its session and its own buttons. `closed`: so many
        more wait that the owner closed here.

        The same again changes nothing, and a reply that has grown only gets its new text: it is spoken while it is
        written, so this comes with every sentence. What is being read then stays where it is.
        """
        before, self._filled = self._filled, (list(replies), question, sent, note, others, closed)
        if before == self._filled:
            return
        if replies and (before is None or not before[0] or not self._same_reply(before[0][-1], replies[-1])):
            self.followed = False
            self._show_sentence(first_sentence(replies[-1][1]))
        if before is not None and self._reply is not None and before[1:] == self._filled[1:] and self._grown(before[0], replies):
            self._reply.setText(replies[-1][1])
            self.fit()
            self.follower.settle()
            return
        came = before is None or len(replies) > len(before[0]) or replies[-1:] != before[0][-1:] or question != before[1]
        place = self._scroll.verticalScrollBar().value()
        empty(self._rows)
        empty(self._buttons)
        self._newest = self._reply = self._above = None
        now, self._short = self.look == NOW, self._is_short(question)
        if self._short:
            if replies and LOOKS[self.look].small != SIGN:
                self._above = words(self._sentence, "text")
                self._rows.addWidget(self._above)
            replies = replies if self._above is not None else []
        for index, (task, text) in enumerate([] if self._short else replies):
            if index:  # an answer looks the same when a newer one comes: a line tells them apart, not a weaker colour
                self._rows.addWidget(line_between())
            newest = index == len(replies) - 1
            # the smaller looks have the task in the header, unless that has the question's
            head = words(task, "task") if newest and task and (now or question is not None and task != question["title"]) else None
            if head is not None:
                self._rows.addWidget(head)
            body = words(text, "text", select=True)
            self._rows.addWidget(body)
            if newest:
                self._newest, self._reply = head or body, body
                body.installEventFilter(self)
        self.question_box = None
        if question is not None:
            if replies:
                self._rows.addSpacing(6)
            self.question_box = QuestionBox(question, sent, note, titled=now)
            self.question_box.chosen.connect(self.chosen)
            self._rows.addWidget(self.question_box)
            self._newest = self.question_box
            if others:  # the buttons stand with their own question
                self._rows.addWidget(self.question_box.flow)
            elif self.question_box.flow.buttons:
                self._buttons.addWidget(self.question_box.flow)
        for other, choice, said in others:
            self._rows.addSpacing(8)
            self._rows.addWidget(line_between())
            self._rows.addSpacing(4)
            box = QuestionBox(other, choice, said, titled=now)
            box.chosen.connect(self.chosen)
            self._rows.addWidget(box)
            self._rows.addWidget(box.flow)
        self._name_task()
        self._arrange()
        if closed:
            self._rows.addWidget(words(f"{closed} more {'waits' if closed == 1 else 'wait'} behind the round sign.", "quiet"))
        self._rows.addStretch(1)
        reveal(self._rows)
        reveal(self._buttons)
        self.fit()
        if came:
            self.follower.begin(self._newest)
        if not came or self.follower.held:
            self.follower.settle()
            self._scroll.verticalScrollBar().setValue(place)

    @staticmethod
    def _same_reply(before: tuple[str, str], reply: tuple[str, str]) -> bool:
        """It is the reply from before, or has grown."""
        return reply[0] == before[0] and reply[1].startswith(before[1])

    @staticmethod
    def _grown(before: list[tuple[str, str]], replies: list[tuple[str, str]]) -> bool:
        return (bool(replies) and len(replies) == len(before) and before[:-1] == list(replies[:-1])
                and replies[-1][0] == before[-1][0] and replies[-1][1].startswith(before[-1][1]))

    def follow_voice(self, start: int, end: int) -> None:
        """These letters of the newest reply are spoken now."""
        if self._reply is not None and self.isVisible():
            self.follower.read(self._reply, start, end)

    def to_end(self) -> None:
        """The end of a reply that nobody reads out."""
        self.follower.to_end()

    def appear(self) -> None:
        opening = not self.isVisible()
        self.fit()
        self.show()
        self.raise_()
        if opening:
            self.follower.release()
            self.follower.begin(self._newest)

    def _text_height(self) -> int:
        self._rows.activate()
        wide = self._wide - 2
        return max(self._rows.heightForWidth(wide) if self._rows.hasHeightForWidth() else 0, self._rows.minimumSize().height())

    def fit(self) -> None:
        """As high as its text, at most the screen, and at its place."""
        self._arrange()
        screen = (self.screen() if self.place == DROPPED and self.isVisible() else QGuiApplication.primaryScreen()).availableGeometry()
        size = self._card_size(screen) if self.shape == CARD else self._small_size()
        self.setFixedWidth(size.width())
        self.layout().activate()
        self.resize(size)
        if self._grab is None and not self.grip.held:  # not out of the owner's hand
            self.move(self._where(screen))
        self._place_grip()

    def _small_size(self) -> QSize:
        """Of the sentence or the sign."""
        self.layout().setContentsMargins(GLOW + 1, GLOW + 1, GLOW + 1, GLOW + 1)
        if self.shape == SIGN:
            return QSize(self.sign.sizeHint().width() + 2 * GLOW + 2, self.sign.height() + 2 * GLOW + 2)
        beside, line = self.strip.layout(), self.said.fontMetrics().lineSpacing()
        edges = beside.contentsMargins()
        room = self._wide - 2 - edges.left() - edges.right() - 2 * beside.spacing() - self.strip_wave.width() - self.strip_dots.width()
        high = max(2 * line, self.said.heightForWidth(room))  # two lines at least, so it does not jump at every sentence
        self.strip.setFixedHeight(high + edges.top() + edges.bottom())
        return QSize(self._wide + 2 * GLOW, self.strip.height() + 2 * GLOW + 2)

    def _card_size(self, screen: QRect) -> QSize:
        picture = 0 if self.look != NOW else VIEW_H if self._character else WAVE_H
        above = self.header.sizeHint().height() + picture + 2 * GLOW + 2
        if not self._pinned.isHidden():
            edges = self._buttons.contentsMargins()
            self._pinned.setFixedHeight(self._buttons.itemAt(0).widget().heightForWidth(self._wide - 2 - edges.left() - edges.right())
                                        + edges.top() + edges.bottom())
            above += self._pinned.height()
        many = self._filled is not None and len(self._filled) > 4 and bool(self._filled[4])
        most = max(90, min(int(screen.height() * (0.6 if many else 0.4)), screen.height() - above))
        high, foot = max(64 if self.look == NOW else 0, self._text_height()), 0
        few = LOOKS[self.look].lines if not self.whole and self.question_box is None and self._reply is not None else 0
        if few:
            few = few * self._reply.fontMetrics().lineSpacing() + 4
            foot = SMALL_FOOT if high > few else 0
            most = min(most, few)
        self.follower.whole_lines = bool(foot)
        self.layout().setContentsMargins(GLOW + 1, GLOW + 1, GLOW + 1, GLOW + 1 + foot)
        # Not "as needed": a bar that is still there from a lower window makes the text narrower and higher, and so it stays.
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if high > most else Qt.ScrollBarAlwaysOff)
        self._scroll.setFixedHeight(min(high, most))
        return QSize(self._wide + 2 * GLOW, above + min(high, most) + foot)

    def keep_clear_of(self, *signs: QWidget) -> None:
        """These windows are never covered: the ones that say the microphone is listened to. One is shown at a time."""
        self._signs = signs
        for sign in signs:
            sign.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if watched in self._signs and event.type() in (QEvent.Show, QEvent.Move, QEvent.Resize) and self.isVisible():
            QTimer.singleShot(0, self.fit)
        text = self._reply is not None and watched is self._reply
        if watched in self._held_by or text and (self._press is not None or self._marked_now()):
            return self._hold(watched, event)
        return QWidget.eventFilter(self, watched, event)

    def mousePressEvent(self, event) -> None:
        self._hold(self, event)  # its own edge, which belongs to no part

    def mouseMoveEvent(self, event) -> None:
        self._hold(self, event)

    def mouseReleaseEvent(self, event) -> None:
        self._hold(self, event)

    def _marked_now(self) -> bool:
        """The voice reads the reply, and the mark is a selection. Qt would drag that text away instead of the window."""
        return self._reply.hasSelectedText() and self._reply.property("marked") == (self._reply.selectionStart(), self._reply.selectedText())

    def _hold(self, part: QWidget, event) -> bool:
        """The window is moved by every part that is no button and no text to select. A press that does not move is still a
        click, so the waves keep theirs. Returns whether the part must not see the event."""
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint(), self.pos()
            return part not in (self.mini, self.robot, self.wave)  # these wait for the release
        if self._press is None:
            return False
        if kind == QEvent.MouseMove:
            way = event.globalPosition().toPoint() - self._press[0]
            if self._grab is not None or way.manhattanLength() >= DRAG_FROM:
                self._grab = self._press[0] - self._press[1]
                self.move(self._press[1] + way)
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            moved = self._grab is not None or self.pos() != self._press[1]
            self._press = self._grab = None
            if self.peeking and (moved or part is not self.mini):
                self.opened = True  # a click or a drag: the owner wants to keep it
                self._end_peek()
            if moved:
                self.dropped()
            return moved or part not in (self.mini, self.robot, self.wave)
        return False

    def _where(self, screen: QRect) -> QPoint:
        """At its place, but below or above the sign that must stay in sight."""
        spot = self._place_wanted(screen)
        shown = next((sign for sign in self._signs if sign.isVisible()), None)
        if shown is not None:
            self._sign_spot = shown.geometry().adjusted(-30, -12, 30, 12)
        elif not self.isVisible():
            self._sign_spot = QRect()
        panel = QRect(spot, self.size()).adjusted(GLOW, GLOW, -GLOW, -GLOW)
        if self._sign_spot.isValid() and panel.intersects(self._sign_spot):
            above = self._sign_spot.center().y() > screen.center().y()
            spot.setY(self._sign_spot.top() - self.height() + GLOW if above else self._sign_spot.bottom() + 1 - GLOW)
        return spot

    def _place_wanted(self, screen: QRect) -> QPoint:
        if self.place == DROPPED and self.spot is not None:
            spot = QPoint(*self.spot)
            # A wide text can open where a small sign was dropped, so the corner counts too.
            there = QGuiApplication.screenAt(spot + QPoint(self.width() // 2, 30)) or QGuiApplication.screenAt(spot + QPoint(GLOW + 20, 30))
            if there is not None:
                room = there.availableGeometry()
                x = spot.x() if self.look == NOW else max(room.left() - GLOW, min(spot.x(), room.right() + GLOW + 1 - self.width()))
                return QPoint(x, max(room.top() - GLOW, min(spot.y(), room.bottom() + GLOW - self.height())))
        near = EDGE - GLOW  # the light may touch the edge of the screen; the panel keeps its distance
        x = screen.center().x() - self.width() // 2 if "centre" in self.place else screen.right() - self.width() - near
        y = screen.bottom() - self.height() - near if self.place.startswith("Bottom") else screen.top() + near
        return QPoint(x, y)

    def dropped(self) -> None:
        self.place, self.spot = DROPPED, (self.x(), self.y())
        self.moved.emit(self.x(), self.y())

    # The mouse over the window means it is being read: wait, then give a few more seconds.
    def enterEvent(self, event) -> None:
        self._mouse_came()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._mouse_left()
        super().leaveEvent(event)

    def _mouse_came(self) -> None:
        self._over = True
        self._timer.stop()

    def _mouse_left(self) -> None:
        self._over = False
        if self._wait_ms and not self._held and self.isVisible():
            self._timer.start(max(3000, self._wait_ms // 3))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._let_through()
        self._pointing.start()
        self.shown.emit(True)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._place_grip()

    def hideEvent(self, event) -> None:
        self._over = False  # a hidden window may never hear that the mouse left
        self._press = self._grab = None  # nor that the button was let go
        self._pointing.stop()
        self._pointed = 0
        self.opened = False
        self._end_peek()
        self.grip.hide()
        super().hideEvent(event)
        self.shown.emit(False)


class TaskCard(QFrame):
    """One task: its name and last news. A click opens what is known about it."""

    toggled = Signal(str)
    open_session = Signal(str)

    def __init__(self, task: dict, colour: str, lines: list[str], is_open: bool) -> None:
        super().__init__()
        self.task_id = task["id"]
        self._colour = QColor(colour)
        self._open = is_open
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"{task['name']}: {' '.join(lines)}")
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 9, 12, 10)
        column.setSpacing(2)
        column.addWidget(words(task["name"], "cardName"))
        for line in lines:
            column.addWidget(words(line, "cardLine"))
        if not is_open:
            return
        self.setCursor(Qt.ArrowCursor)
        report = task.get("report", {})
        details = [
            ("You said" + (" (typed)" if task.get("how") == "typed" else ""), task.get("said", "")),
            ("I understood", task.get("understood", "")),
            *((f"Added {clock(extra['at'])}" if extra.get("at") else "Added", extra["text"] + ("" if extra["delivered"] else "  (waiting to be delivered)"))
              for extra in task["additions"]),
            *((f"Finished {clock(step['at'])}" if step.get("at") else "Finished", step["text"]) for step in task.get("steps", ())),
            ("Last report" + (f", {clock(report['at'])}" if report.get("at") else ""), report.get("summary", "")),
            ("Its question", report.get("question", "")),
            ("Next step", report.get("next", "")),
            ("Where", "  ·  ".join(part for part in (task.get("session"), task.get("place")) if part)),
            ("Name before", task.get("was", "")),
            ("Started", clock(task["startedAt"]) if task.get("startedAt") else ""),
        ]
        for term, text in details:
            if text:
                column.addSpacing(6)
                column.addWidget(words(term, "term"))
                column.addWidget(words(text, "said", select=True))
        column.addSpacing(8)
        go = QPushButton("Open the session")
        go.setCursor(Qt.PointingHandCursor)
        go.setAutoDefault(False)
        go.clicked.connect(lambda _on=False: self.open_session.emit(self.task_id))
        self.open_button = go
        column.addWidget(go, 0, Qt.AlignLeft)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 190 if self.hasFocus() else 26), 1))
        p.setBrush(QColor(255, 255, 255, 23 if self._open or self.underMouse() else 12))
        p.drawRoundedRect(body, 4, 4)
        p.fillRect(QRectF(0, 1, 3, self.height() - 2), self._colour)

    def enterEvent(self, _event) -> None:
        self.update()

    def leaveEvent(self, _event) -> None:
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.toggled.emit(self.task_id)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.toggled.emit(self.task_id)
        else:
            super().keyPressEvent(event)


class Pages(QScrollArea):
    """A list that scrolls, with rows as wide as the list."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        self.rows = QVBoxLayout(inner)
        self.rows.setContentsMargins(14, 10, 10, 12)
        self.rows.setSpacing(7)
        self.setWidget(inner)


class FullView(Panel):
    """The tasks, the messages, the character and a box to type in. The owner opens it."""

    send = Signal(str)
    quiet = Signal(bool)
    avatar = Signal(bool)
    chosen = Signal(str, str)
    open_session = Signal(str)
    moved = Signal(list)
    shown = Signal(bool)
    turned = Signal(int)  # the other tab is open

    def __init__(self, level: Callable[[], float]) -> None:
        super().__init__(FULL_FLAGS)
        self.setWindowTitle(f"{APP_NAME}: tasks and messages")
        self.setMinimumSize(FULL_LEAST)
        self.resize(FULL_W, FULL_H)
        self.maximized = False
        self._normal: QRect | None = None  # where it was before maximizing
        self._placed = False
        self._open_task = ""
        self._tasks_drawn: Any = None
        self._said: tuple[list[dict], str] = ([], "")  # the messages and the assistant's name, as last told
        self._messages_drawn: list[tuple] = []  # one entry for each row that is there, see `_entry`
        self.cards: dict[str, TaskCard] = {}
        self.question_box: QuestionBox | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(GLOW + 1, GLOW + 1, GLOW + 1, GLOW + 1)
        outer.setSpacing(0)
        header, row = self._build_header()
        self.quiet_box = QCheckBox("Text only")
        self.quiet_box.setToolTip("No voice: replies only appear as text")
        self.quiet_box.setCursor(Qt.PointingHandCursor)
        self.quiet_box.clicked.connect(lambda on: self.quiet.emit(bool(on)))
        row.addWidget(self.quiet_box)
        self.avatar_box = QCheckBox("Show the avatar")
        self.avatar_box.setToolTip("Off: a voice wave instead of the character")
        self.avatar_box.setCursor(Qt.PointingHandCursor)
        self.avatar_box.clicked.connect(lambda on: self.avatar.emit(bool(on)))
        row.addWidget(self.avatar_box)
        self.max_button = self._head_button("□", "Maximize", self.toggle_maximize)
        row.addWidget(self.max_button)
        self.close_button = self._head_button("✕", "Close (Escape)", self.hide)
        row.addWidget(self.close_button)
        outer.addWidget(header)

        middle = QHBoxLayout()
        middle.setSpacing(0)
        left = QWidget()
        side = QVBoxLayout(left)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        tabs = QHBoxLayout()
        tabs.setContentsMargins(14, 8, 10, 0)
        tabs.setSpacing(4)
        self.tabs: list[QPushButton] = []
        for index, name in enumerate(("Tasks", "Messages")):
            tab = QPushButton(name)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
            tab.setCursor(Qt.PointingHandCursor)
            tab.setAutoDefault(False)
            tab.clicked.connect(lambda _on=False, index=index: self.show_tab(index))
            tabs.addWidget(tab, 1)
            self.tabs.append(tab)
        side.addLayout(tabs)
        self.tasks, self.messages = Pages(), Pages()
        side.addWidget(self.tasks, 1)
        side.addWidget(self.messages, 1)
        self._at_end = True
        bar = self.messages.verticalScrollBar()
        bar.valueChanged.connect(lambda value: setattr(self, "_at_end", value >= bar.maximum() - 4))
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high) if self._at_end else None)  # keep the newest in view
        self._older = QTimer(self)  # adds the older messages a few at a time, so the window never stands still
        self._older.setInterval(10)
        self._older.timeout.connect(self._add_older)
        middle.addWidget(left, 11)

        right = QWidget()
        beside = QVBoxLayout(right)
        beside.setContentsMargins(0, 0, 0, 0)
        beside.setSpacing(0)
        self.robot = RobotView(level)
        self.robot.setMinimumHeight(200)
        beside.addWidget(self.robot, 5)
        self.wave = WaveView(level)
        self.wave.setFixedHeight(FULL_WAVE_H)
        beside.addWidget(self.wave)
        self._talk = Pages()
        self._talk.rows.setContentsMargins(18, 12, 14, 12)
        self.follower = Follower(self._talk)
        self._reply: QLabel | None = None  # the text under the character
        self._talk_drawn: tuple | None = None
        beside.addWidget(self._talk, 3)
        self._pinned = QWidget()
        self._buttons = QVBoxLayout(self._pinned)
        self._buttons.setContentsMargins(18, 4, 14, 14)
        beside.addWidget(self._pinned)
        middle.addWidget(right, 10)
        outer.addLayout(middle, 1)

        row = QHBoxLayout()
        row.setContentsMargins(CUT + 6, 10, 12, 10)
        row.setSpacing(8)
        self.input = QTextEdit()  # not QPlainTextEdit: that one has a single direction for all its paragraphs
        self.input.setAcceptRichText(False)
        self.input.setPlaceholderText("Speak, or type a request")
        self.input.setAccessibleName("Type a request")
        self.input.setToolTip("Enter sends. Shift+Enter starts a new line. Escape closes.")
        self.input.setFixedHeight(58)
        self.input.setTabChangesFocus(True)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(self._update_send)
        follow_typing(self.input)
        row.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("primary")
        self.send_button.setCursor(Qt.PointingHandCursor)
        self.send_button.setAutoDefault(False)
        self.send_button.clicked.connect(self._send)
        row.addWidget(self.send_button, 0, Qt.AlignVCenter)
        self.grip = QSizeGrip(self)
        self.grip.setStyleSheet("background: transparent;")
        self.grip.setFixedSize(16, 16)
        row.addWidget(self.grip, 0, Qt.AlignRight | Qt.AlignBottom)
        outer.addLayout(row)
        self._settled = QTimer(self)  # a drag or a resize ended: the place is remembered once, not for every step
        self._settled.setSingleShot(True)
        self._settled.timeout.connect(lambda: self.moved.emit(self.place_now()))
        # Not the list of messages: nothing in it has the mood's colour, and it is the one that grows long.
        self.tinted = [header, *self.tabs, self.tasks, self._talk, self._pinned, self.input, self.send_button]
        self._update_send()
        self.show_tab(0)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setPen(QPen(_with(self.colour, 0.3), 1))
        top = self.header.geometry().bottom() + 0.5
        p.drawLine(QPointF(GLOW + 1, top), QPointF(self.width() - GLOW - 1, top))
        low = self.input.geometry().top() - 10.5
        p.drawLine(QPointF(GLOW + 1, low), QPointF(self.width() - GLOW - 1, low))
        p.end()

    # ---- tabs ----

    def show_tab(self, index: int) -> None:
        self._leave(self.messages if index == 0 else self.tasks)
        self.tabs[index].setChecked(True)
        self.tasks.setVisible(index == 0)
        self.messages.setVisible(index == 1)
        if index == 1:
            self._draw_messages()
            self.to_newest()
        self.turned.emit(index)

    def to_newest(self) -> None:
        """The newest message is in view, and stays there while more come."""
        self._at_end = True
        self.messages.verticalScrollBar().setValue(self.messages.verticalScrollBar().maximum())

    @property
    def tab(self) -> int:
        return 0 if self.tabs[0].isChecked() else 1

    # ---- the tasks ----

    def show_task(self, task_id: str) -> None:
        self._open_task = task_id
        self._tasks_drawn = None
        self.show_tab(0)

    def fill_tasks(self, tasks: list[dict], questions: list[dict], connected: bool, sent: dict[str, str]) -> None:
        at = now_ms()
        where = {task["id"]: group_of(task, at) for task in tasks}  # it changes with the time too
        now = (tasks, questions, connected, sent, self._open_task, where)
        if now == self._tasks_drawn:
            return
        self._tasks_drawn = (list(tasks), list(questions), connected, dict(sent), self._open_task, where)
        place = self.tasks.verticalScrollBar().value()
        rows = self.tasks.rows
        self._leave(self.tasks)
        empty(rows)
        self.cards = {}
        if not connected and tasks:
            rows.addWidget(words("Not connected. This is how it was when the assistant was last here.", "quiet"))
        asked = {question["taskId"]: question for question in questions if question.get("taskId")}
        loose = [question for question in questions if question.get("taskId") not in {task["id"] for task in tasks}]
        any_shown = False
        for state, title, colour in GROUPS:
            mine = [task for task in tasks if where[task["id"]] == state]
            mine.sort(key=lambda task: -(task.get("changedAt") or 0))
            others = loose if state == "needs-you" else []
            if not mine and not others:
                continue
            any_shown = True
            rows.addWidget(words(title, "group"))
            for question in others:
                holder = {"id": question["id"], "name": asker(question["who"]), "additions": []}
                card = TaskCard(holder, colour, [question.get("text") or QUIET_LINES[state]], False)
                card.toggled.connect(self._show_question)
                rows.addWidget(card)
                self.cards[question["id"]] = card
            for task in mine:
                card = TaskCard(task, colour, lines_of(task, asked.get(task["id"]), at), task["id"] == self._open_task)
                card.toggled.connect(self._toggle_task)
                card.open_session.connect(self.open_session)
                rows.addWidget(card)
                self.cards[task["id"]] = card
        if not any_shown:
            rows.addWidget(words("No tasks right now." if connected else
                                 "No tasks. They appear here while an assistant program is connected.", "quiet"))
        rows.addStretch(1)
        reveal(rows)
        self.tasks.verticalScrollBar().setValue(place)

    def _toggle_task(self, task_id: str) -> None:
        self._open_task = "" if self._open_task == task_id else task_id
        self.refill()
        if task_id in self.cards:
            self.cards[task_id].setFocus()
            QTimer.singleShot(0, self, lambda: self.tasks.ensureWidgetVisible(self.cards[task_id], 0, 8) if task_id in self.cards else None)

    def _show_question(self, question_id: str) -> None:
        self.wanted_question = question_id
        self.refill()

    wanted_question = ""  # the open question the owner clicked in the list
    refill: Callable[[], None] = staticmethod(lambda: None)  # draws again; set by `Assistant`

    # ---- the messages ----

    def fill_messages(self, messages: list[dict], name: str) -> None:
        """Takes the messages. They are drawn when their tab is open, and only what changed is drawn again."""
        self._said = (list(messages), name)
        if self.tab == 1:
            self._draw_messages()

    def _entry(self, message: dict, name: str) -> tuple[bool, str, str]:
        """What a row shows: whether the owner said it, the line above, the text. The same entry needs no new row."""
        mine = message["who"] == "you"
        facts = ["You" if mine else name, "typed" if mine and message.get("how") == "typed" else "", message.get("task", ""), clock(message["at"]),
                 "" if not message.get("unheard") else "nobody was listening" if mine else "you did not hear this"]
        return mine, apart([fact for fact in facts if fact], "  ·  "), message["text"]

    def _draw_messages(self) -> None:
        messages, name = self._said
        wanted = [self._entry(message, name) for message in messages]
        drawn, rows = self._messages_drawn, self.messages.rows
        if drawn == wanted and rows.count():
            return
        # The oldest message goes when a new one comes: find where the rows that are there begin in the new list.
        places = {entry: index for index, entry in reversed(list(enumerate(wanted)))}
        gone = next((index for index, entry in enumerate(drawn) if entry in places), len(drawn))
        start = places[drawn[gone]] if gone < len(drawn) else len(wanted)
        kept = drawn[gone:]
        other = [index for index, (old, new) in enumerate(zip(kept, wanted[start:])) if old != new]
        if not kept or len(other) + abs(len(wanted) - start - len(kept)) > AT_ONCE:
            self._leave(self.messages)
            empty(rows)
            self._messages_drawn = []
            start = max(0, len(wanted) - AT_ONCE)
            if not wanted:
                rows.addWidget(words("Nothing said yet. Press your assistant button and speak, or type below.", "quiet"))
            rows.addStretch(1)
            reveal(rows)
            self._put(0, wanted[start:])
        else:
            self._above(lambda: self._drop(0, gone))
            for index in other:
                if self._messages_drawn[index][:2] == wanted[start + index][:2]:  # the same message with another text
                    self._rewrite(index, wanted[start + index])
                    continue
                self._drop(index, 1)
                self._put(index, [wanted[start + index]])
            self._drop(len(wanted) - start, len(kept) - (len(wanted) - start))
            self._put(len(self._messages_drawn), wanted[start + len(kept):])
        if start:
            self._older.start()
        else:
            self._older.stop()

    def _put(self, at: int, entries: list[tuple[bool, str, str]]) -> None:
        """New rows from the place `at` on. All others stay as they are, with any selected text."""
        rows = self.messages.rows
        for index, (mine, facts, text) in enumerate(entries, at):
            holder = QFrame()
            holder.setObjectName("mine" if mine else "message")
            column = QVBoxLayout(holder)
            column.setContentsMargins(12, 7, 12, 9)
            column.setSpacing(2)
            column.addWidget(words(facts, "term", left=True))
            column.addWidget(words(text, "text", select=True))
            line = QHBoxLayout()
            line.setContentsMargins(28 if mine else 0, 0, 0 if mine else 28, 0)
            line.addWidget(holder)
            rows.insertLayout(index, line)
            holder.show()
        self._messages_drawn[at:at] = entries
        rows.activate()

    def _rewrite(self, at: int, entry: tuple[bool, str, str]) -> None:
        """A reply that is spoken while it is written grows with every sentence: only its text changes."""
        holder = self.messages.rows.itemAt(at).layout().itemAt(0).widget()
        holder.layout().itemAt(1).widget().setText(entry[2])
        self._messages_drawn[at] = entry

    def _drop(self, at: int, count: int) -> None:
        if count <= 0:
            return
        self._leave(self.messages)
        for _ in range(count):
            line = self.messages.rows.takeAt(at).layout()
            empty(line)
            line.deleteLater()
        del self._messages_drawn[at: at + count]

    def _add_older(self) -> None:
        """A few more of the older messages, above the ones that are there. What is being read does not move."""
        messages, name = self._said
        left = len(messages) - len(self._messages_drawn)
        if left <= 0 or self.tab != 1 or not self.isVisible():
            self._older.stop()  # it goes on from here when the list is seen again
            return
        self._above(lambda: self._put(0, [self._entry(message, name) for message in messages[max(0, left - A_TIME): left]]))

    def _above(self, change: Callable[[], None]) -> None:
        """Rows come or go at the top. Scrolled up, what is being read stays where it is; at the end, the end stays."""
        inner, bar, rows = self.messages.widget(), self.messages.verticalScrollBar(), self.messages.rows
        value, at_end, before = bar.value(), self._at_end, rows.heightForWidth(inner.width())
        change()
        rows.activate()
        if not at_end:
            after = rows.heightForWidth(inner.width())
            inner.resize(inner.width(), max(after, self.messages.viewport().height()))  # now, not at the next event
            bar.setValue(max(0, value + after - before))

    def message_label(self, message_id: str) -> QLabel | None:
        """The text of a message, when its row is drawn."""
        messages, _name = self._said
        first = len(messages) - len(self._messages_drawn)
        at = next((index for index in range(len(messages) - 1, max(first, 0) - 1, -1) if messages[index]["id"] == message_id), None)
        if at is None or self.tab != 1:
            return None
        return self.messages.rows.itemAt(at - first).layout().itemAt(0).widget().layout().itemAt(1).widget()

    def shown_messages(self) -> list[tuple[str, str]]:
        self._draw_messages()
        return [("mine" if mine else "message", text) for mine, _facts, text in self._messages_drawn]

    # ---- under the character ----

    def fill_talk(self, task: str, text: str, question: dict | None, sent: str, note: str) -> None:
        before, self._talk_drawn = self._talk_drawn, (task, text, question, sent, note)
        if before == self._talk_drawn:
            return
        if before is not None and self._reply is not None and question is None and before[0] == task and before[2] is None and text.startswith(before[1]):
            self._reply.setText(text)  # the reply that is spoken has grown: what is being read stays where it is
            self.follower.settle()
            return
        rows = self._talk.rows
        self._leave(self._talk, self._pinned)
        empty(rows)
        empty(self._buttons)
        self.question_box = self._reply = None
        if question is not None:
            self.question_box = QuestionBox(question, sent, note, focus=True)
            self.question_box.chosen.connect(self.chosen)
            rows.addWidget(self.question_box)
            if self.question_box.flow.buttons:
                self._buttons.addWidget(self.question_box.flow)
        else:
            if task:
                rows.addWidget(words(task, "task"))
            self._reply = words(text, "text", select=True)
            rows.addWidget(self._reply)
        self._pinned.setVisible(question is not None)
        rows.addStretch(1)
        reveal(rows)
        reveal(self._buttons)
        self.follower.release()  # something else is under the character now
        self.follower.settle()
        self._talk.verticalScrollBar().setValue(0)

    def follow_voice(self, start: int, end: int) -> None:
        if self._reply is not None and self.isVisible():
            self.follower.read(self._reply, start, end)

    def _leave(self, *parts: QWidget) -> None:
        """Before rows are drawn again: a row that has the keyboard focus gives it to the text box. Left alone, Qt
        would hand it to the next button, and that may be "Delete it"."""
        at = self.focusWidget()
        if at is not None and any(part.isAncestorOf(at) for part in parts):
            self.input.setFocus()

    # ---- typing ----

    def _send(self) -> None:
        text = self.input.toPlainText().strip()
        if text:
            self.input.clear()
            self.send.emit(text)

    def _update_send(self) -> None:
        self.send_button.setEnabled(bool(self.input.toPlainText().strip()))

    def write(self, text: str) -> None:
        """Puts a text in the box for the owner to change."""
        self.input.setPlainText(text)
        self.input.selectAll()
        self.input.setFocus()

    def set_quiet(self, on: bool) -> None:
        """Follow the voice setting when it changes elsewhere, without reporting it back."""
        self.quiet_box.blockSignals(True)
        self.quiet_box.setChecked(on)
        self.quiet_box.blockSignals(False)

    # ---- the window ----

    def place_now(self) -> list[int]:
        where = self._normal if self.maximized and self._normal is not None else self.geometry()
        return [where.x(), where.y(), where.width(), where.height()]

    def put(self, place: list) -> None:
        """Back to where it was, when that is still on a screen."""
        try:
            where = QRect(*(int(value) for value in place))
        except (TypeError, ValueError):
            return
        screen = QGuiApplication.screenAt(where.topLeft() + QPoint(where.width() // 2, GLOW + 20))
        if screen is None or where.width() < FULL_LEAST.width() or where.height() < FULL_LEAST.height():
            return
        self.setGeometry(where)
        self._placed = True

    def open(self) -> None:
        if not self._placed:
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.resize(min(FULL_W, screen.width()), min(FULL_H, screen.height()))
            self.move(screen.right() - self.width() - EDGE + GLOW, screen.top() + EDGE - GLOW)
            self._placed = True
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def _may_move(self) -> bool:
        return not self.maximized

    def dropped(self) -> None:
        self._placed = True
        self._settled.start(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible() and not self.maximized and hasattr(self, "_settled"):
            self._settled.start(500)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.shown.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.shown.emit(False)

    def toggle_maximize(self) -> None:
        if self.maximized:
            self.maximized = False
            if self._normal is not None:
                self.setGeometry(self._normal)
            self.max_button.setText("□")
            self.max_button.setToolTip("Maximize")
        else:
            self._normal = self.geometry()
            self.maximized = True
            self.setGeometry((self.screen() or QGuiApplication.primaryScreen()).availableGeometry())
            self.max_button.setText("❐")
            self.max_button.setToolTip("Restore")
        self.grip.setVisible(not self.maximized)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "input", None) and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
                self._send()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.input.textCursor().insertBlock()  # a paragraph with its own direction; Qt would only break the line
                self.input.ensureCursorVisible()
                return True
            if event.key() == Qt.Key_Escape:
                self.hide()
                return True
        if watched is getattr(self, "header", None) and event.type() == QEvent.MouseButtonDblClick:
            self.toggle_maximize()
            return True
        return super().eventFilter(watched, event)


class Reply(NamedTuple):
    task: str
    text: str
    id: str  # of its message; empty when the program named none


class Assistant(QObject):
    """Both views, what they show and in which mood. Everything here runs on the window's thread."""

    def __init__(self, store: AssistantStore, voice_level: Callable[[], float] = lambda: 0.0,
                 microphone_level: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__()
        self.store = store
        # What the app does with what the owner does here.
        self.on_send: Callable[[str], None] = lambda text: None
        self.on_answer: Callable[..., bool] = lambda question, choice, details="": False  # False: nobody is listening
        self.on_open_task: Callable[[str], bool] = lambda task: False
        self.on_visible: Callable[[], None] = lambda: None  # a view opened or closed, or the owner can read something else now
        self.talk_button: Callable[[], str] = lambda: "your assistant button"  # its name, for "Say it again"
        self.on_voice: Callable[[bool], None] = lambda on: None
        self.on_quiet: Callable[[bool], None] = lambda on: None
        self.on_avatar: Callable[[bool], None] = lambda on: None
        self.on_moved: Callable[[int, int], None] = lambda x, y: None  # the small view was dropped somewhere
        self.on_full_moved: Callable[[list], None] = lambda place: None
        self.voice_busy: Callable[[], bool] = lambda: False  # a reply is spoken, being made, or waits in the queue
        self.seconds = -1  # how long a reply stays: -1 the reading time of its text, more: that many seconds
        self.auto_close = True  # False: a reply stays until the owner closes it
        self._voice_level = voice_level
        self._read_until = 0.0  # time.monotonic() until which the newest reply stays, whatever the voice does
        self._waited = False  # the reply on screen is held by the voice
        self._sign: tuple | None = None  # the last sign of life of the voice, and when it came
        self._sign_at = 0.0
        self.on_showing: Callable[[bool], None] = lambda on: None  # a reply is on screen, so Escape may close it
        self.program = False  # some program is listening for requests
        self._fresh = False  # and it sent its board since it came
        self._listening = self._talking = False
        self._about: dict = {}  # of the reply that is spoken now
        self._silent_mood = ""  # the mood of a reply that is only shown
        self._replies: list[Reply] = []  # in the small view
        self._last: tuple[str, str] | None = None  # the newest reply, for the full view
        self._last_id = ""  # and the id of its message
        self._put_away: set[str] = set()  # ids of replies the owner closed: they do not open again when they go on
        self._spoken: tuple[str, str, int] | None = None  # the sentence that is heard now: (message, sentence, letters before it)
        self._marked: list[QLabel] = []
        self._own = ""  # the last message the owner sent from here
        # An open question stands at the side from the moment it is asked until it is answered, put away, or closed with ✕. These
        # were closed: they wait behind the round sign, also after a restart, and come back when a reply is about them.
        self._closed: set[str] = set()
        self._quiet: set[str] = set()  # these came to the round sign only, not to the side
        self.on_closed: Callable[[set[str]], None] = lambda closed: None
        self._called: set[str] = set()  # requests a reply was about: they stand at the side like a question
        self.requests_of: Callable[[dict], list[dict]] = lambda question: []  # the requests that wait in the card of this question
        self.requests_about: Callable[[str], list[dict]] = lambda task: []  # and the ones of the session of this task
        self.waiting_request: Callable[[str], dict | None] = lambda request: None  # one that still waits, as a question
        self.on_open_request: Callable[[str], None] = lambda request: None
        self._was_shown: tuple = ()
        self._stood = False  # the side window was open already at the last look
        self._joined: dict[str, float] = {}  # questions that came into the open window, and when
        self.put_away: Callable[[str], bool] = lambda question: False  # the owner set it aside, dismissed it, or left it for later
        self.is_dismissed: Callable[[str], bool] = lambda question: False  # it is gone here, until the program takes it off its board
        self.on_dismiss: Callable[[str], None] = lambda question: None
        self._sent: dict[str, tuple[str, float]] = {}  # question: (choice, when)
        self._note: dict[str, str] = {}  # question: what happened to the answer
        self._stale = False  # something changed while the full view was closed
        level = lambda: microphone_level() if self._listening else voice_level()
        self.small, self.full = SmallView(level), FullView(level)
        for view in (self.small, self.full):
            view.voice_button.clicked.connect(lambda on, view=view: self._voice_clicked(view, bool(on)))
            view.chosen.connect(self.answer)
        self.small.open_full.connect(self.open_full)
        self.small.dismissed.connect(self._dismissed)
        self.small.timed_out.connect(self._timed_out)
        self.small.closed.connect(self._paint_mood)
        self.small.closed.connect(self._note_shown)
        self.small.moved.connect(lambda x, y: self.on_moved(x, y))
        self.small.drawn_again.connect(self._mark)
        self.full.refill = self.refresh
        self.full.send.connect(lambda text: self.on_send(text))
        self.full.quiet.connect(lambda on: self.on_quiet(on))
        self.full.avatar.connect(lambda on: self.on_avatar(on))
        self.full.open_session.connect(self.open_task)
        self.full.moved.connect(lambda place: self.on_full_moved(place))
        self.full.shown.connect(self._full_shown)
        for told in (self.full.shown, self.full.turned, self.small.shown):
            told.connect(lambda _about: self.on_visible())
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._answer_again)
        self._heard = QTimer(self)
        self._heard.setSingleShot(True)
        self._heard.setInterval(NO_VOICE_MS)
        self._heard.timeout.connect(self._nobody_reads)
        self._watch = QTimer(self)  # runs only while a reply that closes by itself is on screen
        self._watch.setInterval(WATCH_MS)
        self._watch.timeout.connect(self._look)
        self.set_character(None)
        self.refresh()

    # ---- state from the app ----

    @property
    def mood(self) -> str:
        """Listening and talking win: Voice Hub knows them first. Otherwise the program's mood, while it is there."""
        if self._listening:
            return "listening"
        if self._talking:
            return self._about.get("mood") or "talking"
        if self._silent_mood and self.small.isVisible():
            return self._silent_mood
        return self.store.board["mood"] if self.connected else "calm"

    def set_listening(self, on: bool) -> None:
        self._listening = on
        self._paint_mood()

    def set_talking(self, on: bool, about: dict | None = None) -> None:
        self._talking, self._about = on, about or {}
        if not on:
            self._spoken = None
            self._mark()
        self._paint_mood()

    @property
    def connected(self) -> bool:
        """A program that keeps a board is there. A saved board from before is only the last known state."""
        return self.program and self._fresh

    def set_program(self, on: bool) -> None:
        """Programs started or stopped listening."""
        if on != self.program:
            self.program = on
            if not on:
                self._fresh = False
                self._sent.clear()
            self.refresh()
            self.changed("program")

    def set_character(self, character: Character | None) -> None:
        for view in (self.small, self.full):
            view.set_character(character)
        if self.small.isVisible():
            self.small.fit()

    def set_look(self, look: str) -> None:
        """How much of the screen the small view covers, one of window_looks.LOOKS. At once."""
        self.small.set_look(look)

    def _nobody_reads(self) -> None:
        """No voice came for the reply on screen: nothing would ever show the rest of it."""
        if self.showing_reply and not self.small.followed and not self.voice_busy():
            self.small.silent = True
            self.small.again()

    def set_effects(self, on: bool) -> None:
        for view in (self.small, self.full):
            view.set_effects(on)

    def set_avatar(self, on: bool, possible: bool = True) -> None:
        """Show the avatar switch as on or off, without reporting it back. `possible`: there is a character to show."""
        self.full.avatar_box.setVisible(possible)
        self.full.avatar_box.setChecked(on)  # `clicked` comes only from the owner

    def set_place(self, place: str, spot: tuple[int, int] | None = None) -> None:
        self.small.place = place if place in PLACES else PLACES[0]
        if spot is not None:
            self.small.spot = spot
        if self.small.isVisible():
            self.small.fit()

    def set_voice(self, on: bool, text_only: bool = False) -> None:
        """`on`: a reply is heard. Off is either text only, where no voice is made, or muted."""
        for view in (self.small, self.full):
            view.set_voice(on, text_only)
        self.full.set_quiet(text_only)

    def _voice_clicked(self, view: Panel, on: bool) -> None:
        view.text_only = False  # a click only mutes or brings the voice back
        view._show_voice()
        self.on_voice(on)

    # ---- what is shown ----

    @property
    def name(self) -> str:
        return self.store.board["name"] or "Assistant"

    def open_questions(self) -> list[dict]:
        return [question for question in self.store.board["questions"] if not self.is_dismissed(question["id"])] if self.connected else []

    def changed(self, what: str) -> None:
        """The store changed. A new question brings the small view."""
        if what == "board":
            self._fresh = True
        ids = {question["id"] for question in self.store.board["questions"]} if self.connected else set()
        if self.connected and not self._closed <= ids:
            self._closed &= ids
            self.on_closed(self._closed)
        if self.connected:
            quiet = {question["id"] for question in self.store.board["questions"] if question.get("quiet")}
            self._window_over(quiet - self._quiet)  # once: a reply about it may bring it to the side later
            self._quiet = quiet
        self._sent = {key: value for key, value in self._sent.items() if key in ids}
        self._note = {key: value for key, value in self._note.items() if key in ids}
        if what == "messages":
            self._follow_own()
        self.refresh()
        if what in ("board", "program"):
            self._show_questions()

    def _show_questions(self) -> None:
        """The side window comes when a question waits that the owner has not closed. The large window has them all."""
        if not self.full.isVisible() and not self.small.isVisible() and self._waiting_question() is not None:
            self._fill_small()  # what it showed before can be over
            self.small.appear()
            self._paint_mood()
            self._note_shown()

    def were_closed(self, closed: set[str]) -> None:
        """From before a restart: these questions wait behind the round sign."""
        self._closed |= closed

    def _note_shown(self) -> None:
        """For the log: which questions stand at the side. Only their ids: what they say is nobody's business there."""
        there = self.small.isVisible()
        shown = tuple(question["id"] for question in self._for_window()) if there else ()
        now = time.monotonic()
        self._joined = {key: self._joined.get(key, now) for key in shown if key in self._joined or (self._stood and key not in self._was_shown)}
        self._stood = there
        if shown != self._was_shown:
            self._was_shown = shown
            log.info("questions at the side: %s; closed by the owner: %s", ", ".join(shown) or "none", ", ".join(sorted(self._closed)) or "none")

    def _follow_own(self) -> None:
        """The owner said or typed something: wherever they were reading, the newest is in view again."""
        newest = self.store.board["messages"][-1] if self.store.board["messages"] else {}
        if newest.get("who") == "you" and newest.get("local") and newest["id"] != self._own:
            self._own = newest["id"]
            self.small.follower.release()
            self.full.follower.release()
            self.full.to_newest()

    def _waiting_question(self) -> dict | None:
        """The newest open question the small view should show."""
        return next(reversed(self._for_window()), None)

    def _for_window(self) -> list[dict]:
        """The open questions the owner has neither closed nor put away, and the requests a reply was about. A request in the card of
        such a question stands with it."""
        found = [question for question in self.open_questions() if question["id"] not in self._closed and not self.put_away(question["id"])]
        found = [{**question, "requests": requests} if (requests := self.requests_of(question)) else question for question in found]
        inside = {request["id"] for question in found for request in question.get("requests", [])}
        called = {key: self.waiting_request(key) for key in sorted(self._called)}
        self._called = {key for key, request in called.items() if request is not None}
        first = []
        for key, request in called.items():  # one for each card
            if request is not None and key not in inside:
                first.append(request)
                inside |= {part["id"] for part in request["requests"]}
        return first + found

    def _call_up(self, reply: Reply) -> None:
        """A reply is about something that waits: its card stands beside it, also when the owner had closed it."""
        tasks = [task for task in self.store.board["tasks"] if reply.task and task["name"] == reply.task]
        ids, sessions = {task["id"] for task in tasks}, {task["sessionId"] for task in tasks if task.get("sessionId")}
        about = lambda question: bool(reply.task) and (reply.task in (question.get("task"), question["who"].name) or question.get("taskId") in ids or question.get("sessionId") in sessions) \
            or bool(question.get("text")) and plain(question["text"]) in plain(reply.text)
        back = {question["id"] for question in self.open_questions() if about(question)} & self._closed
        if back:
            self._closed -= back
            self.on_closed(self._closed)
        self._called |= {request["id"] for request in self.requests_about(reply.task)} if reply.task else set()

    def _mark(self) -> None:
        """Marks the sentence that is heard now where it is shown, and takes the mark off the one before."""
        said, sentence, before = self._spoken or ("", "", 0)
        labels = [label for label, there in (
            (self.small._reply, bool(said) and self.small.isVisible() and bool(self._replies) and self._replies[-1].id == said),
            (self.full._reply, bool(said) and self.full.isVisible() and self._last_id == said),
            (self.full.message_label(said) if said and self.full.isVisible() else None, True)) if there and label is not None]
        for label in self._marked:
            if label not in labels and shiboken6.isValid(label):
                mark(label, "", 0)
        for label in labels:
            mark(label, sentence, before)
        self._marked = labels

    def follow_voice(self, about: dict, start: int, end: int, sentence: str = "") -> None:
        """The voice is at these letters of a reply: they stay in sight, and the sentence is marked."""
        said = about.get("message_id", "")
        whole = self._last[1] if self._last is not None and self._last_id == said else ""
        self._spoken = (said, sentence, len(letters(whole[:start]))) if said and sentence else None
        self._mark()
        if self._replies and self._replies[-1].id == said:
            if sentence:
                self.small.say(sentence, self._spoken[2] if self._spoken is not None else 0)
            self.small.follow_voice(start, end)
        if self._last is not None and self._last_id == said:
            self.full.follow_voice(start, end)

    def show_reply(self, text: str, about: dict | None = None, silent: bool = False) -> None:
        """A reply is spoken or only shown. The full view has it already when it is open.

        A reply that is spoken while it is written comes again with its id and its whole text so far.
        """
        about = about or {}
        text = in_paragraphs(" ".join(text.split()))
        if not text:
            return
        reply = Reply(about.get("task", ""), text, about.get("message_id", ""))
        goes_on = bool(reply.id) and reply.id == self._last_id
        self._last, self._last_id = (reply.task, reply.text), reply.id
        self._silent_mood = about.get("mood", "") if silent else ""
        if not (reply.id and reply.id in self._put_away):
            self._call_up(reply)
        if self.full.isVisible():
            self.refresh()
            if silent and goes_on:
                self.full.follower.to_end()
            self.on_visible()
            return
        if reply.id and reply.id in self._put_away:
            return
        if not self.small.isVisible():
            self._replies = []
        place = next((index for index, known in enumerate(self._replies) if reply.id and known.id == reply.id), None)
        if place is None:
            self._replies = (self._replies + [reply])[-KEPT:]
        else:
            self._replies = [reply if index == place else known for index, known in enumerate(self._replies)]
        self.small.silent = silent
        self._fill_small()
        self.small.appear()
        self._note_shown()
        if not silent and not self.small.followed:
            self._heard.start()
        if silent and place is not None:
            self.small.to_end()
        if self._spoken is not None:
            self._mark()
        self._paint_mood()
        self._begin_time()
        self.on_visible()

    # ---- when a reply goes ----
    # Its time counts from the moment it is shown. The voice may need longer: to be made, to wait for the
    # reply before it, to speak. So nothing closes while there is a voice, and for a moment after it.

    def _begin_time(self) -> None:
        """The newest reply gets its full time, or none when replies stay until they are closed."""
        self._waited = False
        if not self.auto_close:
            self._watch.stop()
            self.small.wait(0)
            return
        text = self._replies[-1][1]
        self._read_until = time.monotonic() + (reading_seconds(text) if self.seconds < 0 else self.seconds)
        self._watch.start()
        self._count()
        self._look()

    def _count(self, least: float = 0) -> None:
        self.small.wait(max(1, round(1000 * max(least, self._read_until - time.monotonic()))))

    def _look(self) -> None:
        """Hold the reply while there is a voice, and let the time go on when it has finished."""
        if not self.showing_reply or not self.auto_close:
            self._watch.stop()
        elif self._voice_alive():
            self._waited = True
            self.small.hold()
        elif self._waited:
            self._waited = False
            self._count(AFTER_VOICE_SECONDS)

    def _voice_alive(self) -> bool:
        """The voice is not finished. One that hangs, with no change at all for minutes, counts as finished."""
        if not self.voice_busy():
            self._sign = None
            return False
        now, sign = time.monotonic(), (self._talking, round(self._voice_level(), 3), len(self._replies))
        if sign != self._sign:
            self._sign, self._sign_at = sign, now
        return now - self._sign_at < VOICE_SILENT_SECONDS

    def _timed_out(self) -> None:
        self._look()  # the voice may have begun since the last look
        if not self._waited:
            self.end_replies()

    def set_auto_close(self, on: bool) -> None:
        """The owner's switch. It counts for a reply on the screen too."""
        if on != self.auto_close:
            self.auto_close = on
            if self.showing_reply:
                self._begin_time()

    def end_replies(self) -> None:
        """The replies were read, or the voice was stopped. An open question stays."""
        self._watch.stop()
        self._waited = False
        self._replies = []
        self._silent_mood = ""
        if self._waiting_question() is None:
            self.small.go()
        else:
            self.small.wait(0)
            self._fill_small()
        self._paint_mood()

    @property
    def showing_reply(self) -> bool:
        """The small view shows a reply, so Escape may close it. A question alone does not take the Escape key."""
        return self.small.isVisible() and bool(self._replies)

    def _window_over(self, questions: set[str]) -> None:
        """The owner closed these, or put them away: they wait behind the round sign, also after a restart."""
        if not questions <= self._closed:
            self._closed |= questions
            self.on_closed(self._closed)

    def _dismissed(self) -> None:
        """✕ on the side window: it closes what stood there. What came in just before the click stays."""
        just = {key for key, at in self._joined.items() if time.monotonic() - at < JUST_SECONDS}
        self._window_over({question["id"] for question in self._for_window() if not question["id"].startswith(REQUEST)} - just)
        self._called &= {key[len(REQUEST):] for key in just if key.startswith(REQUEST)}
        if just:
            QTimer.singleShot(0, self, self._show_questions)
        log.info("the owner closed the side window")
        self._put_away = {reply.id for reply in self._replies if reply.id}
        self._replies = []
        self._silent_mood = ""

    def refresh(self) -> None:
        self._window_over({question["id"] for question in self.store.board["questions"] if self.put_away(question["id"])})
        self._fill_small()
        if self.small.isVisible() and not self._replies and self._waiting_question() is None:
            self.small.go()
        self._stale = True
        if self.full.isVisible():
            self.fill_full()
        if self._spoken is not None:
            self._mark()  # what was drawn again, or has grown, lost it
        self._paint_mood()
        self._note_shown()

    def fill_full(self) -> None:
        """Brings the full view up to date. Never for a closed one: with a long list that takes a third of a second
        of the window's thread, and every reply waited for it. It is done when the view opens."""
        self._stale = False
        board = self.store.board
        questions = self.open_questions()
        self.full.fill_tasks(board["tasks"], questions, self.connected, {key: choice for key, (choice, _) in self._sent.items()})
        self.full.fill_messages(board["messages"], self.name)
        question = next((question for question in questions if question["id"] == self.full.wanted_question), questions[-1] if questions else None)
        if question is not None:
            self.full.fill_talk("", "", question, self._sent.get(question["id"], ("", 0))[0], self._note.get(question["id"], ""))
        else:
            self.full.fill_talk(*(self._last or self._standing_by()), None, "", "")
        self.full.set_mood(self.mood, self._listening or self._talking, self.name)

    def _standing_by(self) -> tuple[str, str]:
        if not self.program:
            return "Not connected", "No assistant program is listening now. What you send is kept here, but nobody answers."
        return "Standing by", "Nothing needs you right now."

    def _fill_small(self) -> None:
        question, replies = self._waiting_question(), self._replies
        if question is not None and replies and plain(replies[-1][1]) in (plain(question.get("text", "")), plain(question["title"])):
            replies = replies[:-1]  # the same words are in the question
        waiting, state = self._for_window(), lambda each: (self._sent.get(each["id"], ("", 0))[0], self._note.get(each["id"], ""))
        behind = sum(1 for each in self.open_questions() if each["id"] in self._closed and not self.put_away(each["id"]))
        self.small.fill([(reply.task, reply.text) for reply in replies], question, *(state(question) if question else ("", "")),
                        tuple((each, *state(each)) for each in reversed(waiting[:-1])), behind)

    def _paint_mood(self) -> None:
        mood, speaking = self.mood, self._listening or self._talking
        self.small.set_mood(mood, speaking, self.name)
        if self.full.isVisible():
            self.full.set_mood(mood, speaking, self.name)
        else:
            self._stale = True
        self.on_showing(self.showing_reply)

    # ---- what the owner does ----

    def open_full(self) -> None:
        self.small.go()
        self._replies = []
        if not self.connected and not self.store.board["tasks"] and not self.full.isVisible():
            self.full.show_tab(1)  # without an assistant program this is a plain chat
        self.refresh()
        if self._stale:
            self.fill_full()  # before it is seen
        if not self.full.isVisible():
            self.full.to_newest()
        self.full.open()

    def _full_shown(self, on: bool) -> None:
        if on and self._stale:
            self.fill_full()
        elif not on:
            self._show_questions()
        self._paint_mood()

    def answer_sent(self, question_id: str) -> str:
        """The choice that is on its way to the program, or nothing."""
        return self._sent.get(question_id, ("", 0))[0]

    def answer_notes(self) -> dict[str, str]:
        """What happened to an answer that did not get through, per question."""
        return dict(self._note)

    def shown_replies(self) -> list[Reply]:
        """The replies the owner can read now."""
        if self.full.isVisible():
            return [Reply("", self._last[1], self._last_id)] if self._last is not None else []
        return list(self._replies) if self.small.isVisible() else []

    def reads_messages(self) -> bool:
        """The list of all messages is open."""
        return self.full.isVisible() and self.full.tab == 1

    def answer(self, question_id: str, choice: str, details: str = "") -> None:
        if choice.startswith(OPEN):
            self.on_open_request(choice[len(OPEN):])
            return
        if choice == DISMISS and question_id.startswith(REQUEST):
            self.on_dismiss(question_id)
            return
        question = self.store.question(question_id)
        if question is None or question_id in self._sent or self.is_dismissed(question_id):
            return
        if choice == DISMISS:
            self.on_dismiss(question_id)
            return
        # These two are done here and never sent. What the owner then types or says goes out as a normal
        # request, and the program closes the question when it gets that.
        if choice == EDIT:
            self.open_full()
            self.full.write(question.get("understood") or question.get("heard") or "")
            return
        if choice == AGAIN:
            self._note[question_id] = f"Press {self.talk_button()} and say it again."
            self.refresh()
            return
        if not self.on_answer(question_id, choice, **({"details": details} if details else {})):
            self._note[question_id] = "Not sent: no program is listening now. The question stays open."
            self.refresh()
            return
        if choice == GO_THERE:
            return  # it only shows the session: the question waits on, here and there
        self._sent[question_id] = (choice, time.monotonic())
        self._note.pop(question_id, None)
        self._again.start(ANSWER_MS)
        self.refresh()
        self.on_visible()  # it no longer counts in the round sign

    def _answer_again(self) -> None:
        """The program did not take the question off the board: the owner may press again."""
        for question_id in list(self._sent):
            self._note[question_id] = "No reaction yet. You can press again."
        self._sent.clear()
        self.refresh()
        self.on_visible()

    def open_task(self, task_id: str) -> None:
        if not self.on_open_task(task_id):
            self._last = ("Not connected", "The session cannot be opened: no program is listening now.")
            self.refresh()

    def close(self) -> None:
        self.small.go()
        self.full.hide()
