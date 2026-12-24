"""The assistant window: a small view that comes by itself, and a full view the owner opens.

- `SmallView` shows what the manager says and its open question. It stays on top and never takes the
  keyboard focus. A reply closes after a reading time, but never before the voice has finished; a question
  stays until it is answered or closed.
- `FullView` has the tasks, all messages, the character, and a box to type in.
- `Assistant` holds both together: it chooses the mood and decides what is shown where.

What is shown comes from an `AssistantStore`. The look follows design/design-spec.md, section "Assistant window".
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
    QVBoxLayout, QWidget,
)

from assistant_board import AssistantStore
from characters import Character
from robot_view import MOODS, RobotView, _with

SMALL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
FULL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
GLOW = 16  # room around the panel for its light
CUT = 26  # the cut corners: top right and bottom left
EDGE = 16  # between the window and the edge of the screen
SMALL_W, VIEW_H = 408, 328
FULL_W, FULL_H = 920, 690
FULL_LEAST = QSize(700, 520)
KEPT = 4  # replies shown at once in the small view
DROPPED = "Where I dropped it"
PLACES = ("Bottom centre", "Top centre", "Bottom right", "Top right", DROPPED)
AFTER_VOICE_SECONDS = 3  # a reply stays at least this long after the voice has finished
VOICE_SILENT_SECONDS = 200  # a voice that gives no sign of life for this long hangs (the slowest one starts in 180)
WATCH_MS = 200  # how often the voice is looked at while a reply is on screen
EDIT, AGAIN = "edit", "again"  # choices of a question that Voice Hub handles itself
ANSWER_MS = 10_000  # after this long an answer that changed nothing may be given again

GROUPS = (("problem", "Problem", "#FF4A40"), ("needs-you", "Needs you", "#FFAA32"), ("working", "Working", "#4FD8FF"),
          ("done", "Done today", "#46F0A0"), ("stopped", "Stopped today", "#8FA3AE"))
QUIET_LINES = {"problem": "Something went wrong", "needs-you": "Waiting for your answer", "working": "Working",
               "done": "Done", "stopped": "Stopped"}


def reading_seconds(text: str) -> float:
    """Time to read a text at an easy pace, with a few seconds to notice it first."""
    return 4 + len(text.split()) / 3.0


def clock(at: int) -> str:
    """The time of a message, with the day when it was not today."""
    when = datetime.fromtimestamp(at / 1000)
    return f"{when:%H:%M}" if when.date() == datetime.now().date() else f"{when.day} {when:%b %H:%M}"


def style(colour: str) -> str:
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
    QLabel#group {{ font-size: 13.5px; font-weight: 600; color: #A9C3CF; }}
    QLabel#cardName {{ font-size: 15px; font-weight: 600; }}
    QLabel#cardLine {{ font-size: 14px; color: #B4CBD6; }}
    QLabel#term {{ font-size: 13px; color: #8FB0BE; }}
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
    QPlainTextEdit {{ font-size: 16px; color: #FFFFFF; background: rgba(255, 255, 255, 18); border: 1px solid rgba(255, 255, 255, 51);
                      border-radius: 4px; padding: 4px 6px; selection-background-color: #2F6BFF; }}
    QPlainTextEdit:focus {{ border: 1px solid {colour}; }}
    QToolTip {{ background: #0B1B26; color: #EAF6FB; border: 1px solid #2B4552; padding: 4px 6px; }}
    """


def words(text: str, name: str, select: bool = False) -> QLabel:
    """A text as it is: nothing in it is read as markup."""
    made = QLabel(text)
    made.setObjectName(name)
    made.setTextFormat(Qt.PlainText)
    made.setWordWrap(True)
    if select:
        made.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return made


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
        self._place(self.width(), True)

    def showEvent(self, _event) -> None:
        self._place(self.width(), True)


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
        if titled:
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
        for choice in question.get("choices", []):
            label = choice["label"].replace("&", "&&")
            button = QPushButton(f"{label}  ·  sent" if choice["id"] == sent else label)
            button.setObjectName(choice["style"])
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.StrongFocus if focus else Qt.NoFocus)
            button.setAutoDefault(False)
            button.setEnabled(not sent)
            button.clicked.connect(lambda _on=False, choice=choice: self.chosen.emit(question["id"], choice["id"]))
            self.flow.add(button)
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
        self.setStyleSheet(style(self.colour.name()))

    def set_colour(self, colour: str) -> None:
        if QColor(colour) != self.colour:
            self.colour = QColor(colour)
            self.setStyleSheet(style(colour))
            self._drawn = None
            self.update()

    def _shape(self, inset: float) -> QPolygonF:
        r = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        return QPolygonF([r.topLeft(), QPointF(r.right() - CUT, r.top()), QPointF(r.right(), r.top() + CUT), r.bottomRight(),
                          QPointF(r.left() + CUT, r.bottom()), QPointF(r.left(), r.bottom() - CUT)])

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

    def _show_voice(self) -> None:
        on = self.voice_button.isChecked()
        picture, name = ("🔊", "Voice on") if on else ("🔇", "Voice off")
        self.voice_button.setText(picture if self.short else f"{picture} {name}")
        self.voice_button.setAccessibleName(name)
        self.voice_button.setToolTip("Replies are spoken. Click to silence them now." if on
                                     else "Replies play silently. Click to hear them now.")

    def set_voice(self, on: bool) -> None:
        """Show the voice as on or off after a change elsewhere, without reporting it back."""
        self.voice_button.blockSignals(True)
        self.voice_button.setChecked(on)
        self.voice_button.blockSignals(False)
        self._show_voice()

    def set_character(self, character: Character | None) -> None:
        self.robot.set_character(character)
        self.robot.setVisible(character is not None)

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
    """Comes by itself and never takes the keyboard focus."""

    closed = Signal()  # after it went away, for whatever reason
    dismissed = Signal()  # the owner closed it
    open_full = Signal()
    moved = Signal(int, int)
    chosen = Signal(str, str)
    timed_out = Signal()
    short = True

    def __init__(self, level: Callable[[], float]) -> None:
        super().__init__(SMALL_FLAGS)
        self.setWindowTitle("Voice Hub assistant")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.place = PLACES[0]
        self.spot: tuple[int, int] | None = None  # used with DROPPED
        self.setFixedWidth(SMALL_W + 2 * GLOW)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(GLOW + 1, GLOW + 1, GLOW + 1, GLOW + 1)
        outer.setSpacing(0)
        header, row = self._build_header()
        self.open_button = self._head_button("Open", "Open the tasks and all messages", self.open_full.emit)
        row.addWidget(self.open_button)
        self.close_button = self._head_button("✕", "Close. A question stays on the board", self._dismiss)
        row.addWidget(self.close_button)
        outer.addWidget(header)
        self.robot = RobotView(level)
        self.robot.setFixedHeight(VIEW_H)
        self.robot.setCursor(Qt.PointingHandCursor)
        self.robot.setToolTip("Open the tasks and all messages")
        self.robot.clicked.connect(self.open_full)
        outer.addWidget(self.robot)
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
        self._newest: QWidget | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.timed_out)
        self._wait_ms = 0
        self._held = False  # the voice is not finished: no time counts
        self._over = False  # the mouse is over the window
        self.question_box: QuestionBox | None = None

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

    def fill(self, replies: list[tuple[str, str]], question: dict | None, sent: str = "", note: str = "", more: int = 0) -> None:
        """`replies` are (task, text), the newest last. The question comes below them."""
        empty(self._rows)
        empty(self._buttons)
        self._newest = None
        for index, (task, text) in enumerate(replies):
            newest = index == len(replies) - 1
            head = words(task, "task") if newest and task else None
            if head is not None:
                self._rows.addWidget(head)
            body = words(text, "text" if newest else "older", select=True)
            self._rows.addWidget(body)
            if newest:
                self._newest = head or body
        self.question_box = None
        if question is not None:
            if replies:
                self._rows.addSpacing(6)
            self.question_box = QuestionBox(question, sent, note)
            self.question_box.chosen.connect(self.chosen)
            self._rows.addWidget(self.question_box)
            self._newest = self.question_box
            if self.question_box.flow.buttons:
                self._buttons.addWidget(self.question_box.flow)
        self._pinned.setVisible(self.question_box is not None and bool(self.question_box.flow.buttons))
        if more:
            self._rows.addWidget(words(f"{more} more {'question is' if more == 1 else 'questions are'} waiting. Press Open to see "
                                       f"{'it' if more == 1 else 'them'}.", "quiet"))
        self._rows.addStretch(1)
        reveal(self._rows)
        reveal(self._buttons)
        self.fit()
        self._to_newest()

    def _to_newest(self) -> None:
        """The beginning of what is new is in sight, not its end."""
        if self._newest is not None:
            self._scroll.verticalScrollBar().setValue(max(0, self._newest.y() - 5))

    def appear(self) -> None:
        self.fit()
        self.show()
        self.raise_()
        self._to_newest()

    def _text_height(self) -> int:
        self._rows.activate()
        wide = SMALL_W - 2
        return max(self._rows.heightForWidth(wide) if self._rows.hasHeightForWidth() else 0, self._rows.minimumSize().height())

    def fit(self) -> None:
        """As high as its text, at most the screen, and at its place."""
        screen = (self.screen() if self.place == DROPPED and self.isVisible() else QGuiApplication.primaryScreen()).availableGeometry()
        above = self.header.sizeHint().height() + (VIEW_H if not self.robot.isHidden() else 0) + 2 * GLOW + 2
        if not self._pinned.isHidden():
            self._pinned.setFixedHeight(self._buttons.itemAt(0).widget().heightForWidth(SMALL_W - 40) + 20)
            above += self._pinned.height()
        most = max(90, min(int(screen.height() * 0.4), screen.height() - above))
        text = min(max(64, self._text_height()), most)
        self._scroll.setFixedHeight(text)
        self.layout().activate()
        self.resize(self.width(), above + text)
        self.move(self._where(screen))

    def _where(self, screen: QRect) -> QPoint:
        if self.place == DROPPED and self.spot is not None:
            spot = QPoint(*self.spot)
            there = QGuiApplication.screenAt(spot + QPoint(self.width() // 2, 30))
            if there is not None:
                room = there.availableGeometry()
                return QPoint(spot.x(), max(room.top() - GLOW, min(spot.y(), room.bottom() + GLOW - self.height())))
        near = EDGE - GLOW  # the light may touch the edge of the screen; the panel keeps its distance
        x = screen.center().x() - self.width() // 2 if "centre" in self.place else screen.right() - self.width() - near
        y = screen.bottom() - self.height() - near if self.place.startswith("Bottom") else screen.top() + near
        return QPoint(x, y)

    def dropped(self) -> None:
        self.place, self.spot = DROPPED, (self.x(), self.y())
        self.moved.emit(self.x(), self.y())

    # The mouse over the window means it is being read: wait, then give a few more seconds.
    def enterEvent(self, event) -> None:
        self._over = True
        self._timer.stop()
        super().enterEvent(event)

    def hideEvent(self, event) -> None:
        self._over = False  # a hidden window may never hear that the mouse left
        super().hideEvent(event)

    def leaveEvent(self, event) -> None:
        self._over = False
        if self._wait_ms and not self._held and self.isVisible():
            self._timer.start(max(3000, self._wait_ms // 3))
        super().leaveEvent(event)


class TaskCard(QFrame):
    """One task: its name and last news. A click opens what is known about it."""

    toggled = Signal(str)
    open_session = Signal(str)

    def __init__(self, task: dict, colour: str, line: str, is_open: bool) -> None:
        super().__init__()
        self.task_id = task["id"]
        self._colour = QColor(colour)
        self._open = is_open
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"{task['name']}: {line}")
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 9, 12, 10)
        column.setSpacing(2)
        column.addWidget(words(task["name"], "cardName"))
        shown = words(line, "cardLine")
        column.addWidget(shown)
        if not is_open:
            return
        self.setCursor(Qt.ArrowCursor)
        report = task.get("report", {})
        details = [
            ("You said" + (" (typed)" if task.get("how") == "typed" else ""), task.get("said", "")),
            ("I understood", task.get("understood", "")),
            *((f"Added {clock(extra['at'])}" if extra.get("at") else "Added", extra["text"] + ("" if extra["delivered"] else "  (waiting to be delivered)"))
              for extra in task["additions"]),
            ("Last report" + (f", {clock(report['at'])}" if report.get("at") else ""), report.get("summary", "")),
            ("Its question", report.get("question", "")),
            ("Next step", report.get("next", "")),
            ("Where", "  ·  ".join(part for part in (task.get("session"), task.get("place")) if part)),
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
    chosen = Signal(str, str)
    open_session = Signal(str)
    moved = Signal(list)
    shown = Signal(bool)

    def __init__(self, level: Callable[[], float]) -> None:
        super().__init__(FULL_FLAGS)
        self.setWindowTitle("Voice Hub assistant: tasks and messages")
        self.setMinimumSize(FULL_LEAST)
        self.resize(FULL_W, FULL_H)
        self.maximized = False
        self._normal: QRect | None = None  # where it was before maximizing
        self._placed = False
        self._open_task = ""
        self._tasks_drawn: Any = None
        self._messages_drawn: Any = None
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
        middle.addWidget(left, 11)

        right = QWidget()
        beside = QVBoxLayout(right)
        beside.setContentsMargins(0, 0, 0, 0)
        beside.setSpacing(0)
        self.robot = RobotView(level)
        self.robot.setMinimumHeight(200)
        beside.addWidget(self.robot, 5)
        self._talk = Pages()
        self._talk.rows.setContentsMargins(18, 12, 14, 12)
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
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Speak, or type a request")
        self.input.setAccessibleName("Type a request")
        self.input.setToolTip("Enter sends. Shift+Enter starts a new line. Escape closes.")
        self.input.setFixedHeight(58)
        self.input.setTabChangesFocus(True)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(self._update_send)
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
        today = datetime.now().date()
        now = (tasks, questions, connected, sent, self._open_task, today)
        if now == self._tasks_drawn:
            return
        self._tasks_drawn = (list(tasks), list(questions), connected, dict(sent), self._open_task, today)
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
            mine = [task for task in tasks if task["state"] == state]
            if state in ("done", "stopped"):
                mine = [task for task in mine if datetime.fromtimestamp((task.get("finishedAt") or task.get("changedAt") or 0) / 1000).date() == today]
            mine.sort(key=lambda task: -(task.get("changedAt") or 0))
            others = loose if state == "needs-you" else []
            if not mine and not others:
                continue
            any_shown = True
            rows.addWidget(words(title, "group"))
            for question in others:
                holder = {"id": question["id"], "name": question["title"], "additions": []}
                card = TaskCard(holder, colour, question.get("text") or QUIET_LINES[state], False)
                card.toggled.connect(self._show_question)
                rows.addWidget(card)
                self.cards[question["id"]] = card
            for task in mine:
                question = asked.get(task["id"])
                line = (question or {}).get("text") or task.get("report", {}).get("summary") or QUIET_LINES[state]
                card = TaskCard(task, colour, line if len(line) < 160 else line[:157].rstrip() + "…", task["id"] == self._open_task)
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
        if messages == self._messages_drawn:
            return
        before = self._messages_drawn or []
        rows = self.messages.rows
        if before and messages[: len(before)] == before:  # only new ones: the rest stays, with any selected text
            rows.takeAt(rows.count() - 1)
            new = messages[len(before):]
        else:
            self._leave(self.messages)
            empty(rows)
            new = messages
        self._messages_drawn = list(messages)
        if not messages:
            rows.addWidget(words("Nothing said yet. Speak with your request button or type below.", "quiet"))
        for message in new:
            mine = message["who"] == "you"
            holder = QFrame()
            holder.setObjectName("mine" if mine else "message")
            column = QVBoxLayout(holder)
            column.setContentsMargins(12, 7, 12, 9)
            column.setSpacing(2)
            facts = ["You" if mine else name, "typed" if mine and message.get("how") == "typed" else "", message.get("task", ""), clock(message["at"]),
                     "nobody was listening" if message.get("unheard") else ""]
            column.addWidget(words("  ·  ".join(fact for fact in facts if fact), "term"))
            column.addWidget(words(message["text"], "text", select=True))
            line = QHBoxLayout()
            line.setContentsMargins(28 if mine else 0, 0, 0 if mine else 28, 0)
            line.addWidget(holder)
            rows.addLayout(line)
        rows.addStretch(1)
        reveal(rows)

    def shown_messages(self) -> list[tuple[str, str]]:
        return [(holder.objectName(), holder.findChildren(QLabel)[1].text())
                for holder in self.messages.widget().findChildren(QFrame) if holder.objectName() in ("mine", "message") and not holder.isHidden()]

    # ---- under the character ----

    def fill_talk(self, task: str, text: str, question: dict | None, sent: str, note: str) -> None:
        rows = self._talk.rows
        self._leave(self._talk, self._pinned)
        empty(rows)
        empty(self._buttons)
        self.question_box = None
        if question is not None:
            self.question_box = QuestionBox(question, sent, note, focus=True)
            self.question_box.chosen.connect(self.chosen)
            rows.addWidget(self.question_box)
            if self.question_box.flow.buttons:
                self._buttons.addWidget(self.question_box.flow)
        else:
            if task:
                rows.addWidget(words(task, "task"))
            rows.addWidget(words(text, "text", select=True))
        self._pinned.setVisible(question is not None and bool(question.get("choices")))
        rows.addStretch(1)
        reveal(rows)
        reveal(self._buttons)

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
            if event.key() == Qt.Key_Escape:
                self.hide()
                return True
        if watched is getattr(self, "header", None) and event.type() == QEvent.MouseButtonDblClick:
            self.toggle_maximize()
            return True
        return super().eventFilter(watched, event)


class Assistant(QObject):
    """Both views, what they show and in which mood. Everything here runs on the window's thread."""

    def __init__(self, store: AssistantStore, voice_level: Callable[[], float] = lambda: 0.0,
                 microphone_level: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__()
        self.store = store
        # What the app does with what the owner does here.
        self.on_send: Callable[[str], None] = lambda text: None
        self.on_answer: Callable[[str, str], bool] = lambda question, choice: False  # False: nobody is listening
        self.on_open_task: Callable[[str], bool] = lambda task: False
        self.talk_button: Callable[[], str] = lambda: "your request button"  # its name, for "Say it again"
        self.on_voice: Callable[[bool], None] = lambda on: None
        self.on_quiet: Callable[[bool], None] = lambda on: None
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
        self._replies: list[tuple[str, str]] = []  # in the small view: (task, text)
        self._last: tuple[str, str] | None = None  # the newest reply, for the full view
        self._closed: set[str] = set()  # questions whose window the owner closed
        self._sent: dict[str, tuple[str, float]] = {}  # question: (choice, when)
        self._note: dict[str, str] = {}  # question: what happened to the answer
        level = lambda: microphone_level() if self._listening else voice_level()
        self.small, self.full = SmallView(level), FullView(level)
        for view in (self.small, self.full):
            view.voice_button.clicked.connect(lambda on, view=view: self._voice_clicked(view, bool(on)))
            view.chosen.connect(self._answer)
        self.small.open_full.connect(self.open_full)
        self.small.dismissed.connect(self._dismissed)
        self.small.timed_out.connect(self._timed_out)
        self.small.closed.connect(self._paint_mood)
        self.small.moved.connect(lambda x, y: self.on_moved(x, y))
        self.full.refill = self.refresh
        self.full.send.connect(lambda text: self.on_send(text))
        self.full.quiet.connect(lambda on: self.on_quiet(on))
        self.full.open_session.connect(self._open_task)
        self.full.moved.connect(lambda place: self.on_full_moved(place))
        self.full.shown.connect(self._full_shown)
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._answer_again)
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

    def set_effects(self, on: bool) -> None:
        for view in (self.small, self.full):
            view.robot.set_effects(on)

    def set_place(self, place: str, spot: tuple[int, int] | None = None) -> None:
        self.small.place = place if place in PLACES else PLACES[0]
        if spot is not None:
            self.small.spot = spot
        if self.small.isVisible():
            self.small.fit()

    def set_voice(self, on: bool) -> None:
        for view in (self.small, self.full):
            view.set_voice(on)
        self.full.set_quiet(not on)

    def _voice_clicked(self, view: Panel, on: bool) -> None:
        view._show_voice()
        self.on_voice(on)

    # ---- what is shown ----

    @property
    def name(self) -> str:
        return self.store.board["name"] or "Assistant"

    def _open_questions(self) -> list[dict]:
        return self.store.board["questions"] if self.connected else []

    def changed(self, what: str) -> None:
        """The store changed. A new question brings the small view."""
        if what == "board":
            self._fresh = True
        questions = self._open_questions()
        ids = {question["id"] for question in questions}
        self._closed &= ids
        self._sent = {key: value for key, value in self._sent.items() if key in ids}
        self._note = {key: value for key, value in self._note.items() if key in ids}
        self.refresh()
        if what in ("board", "program") and not self.full.isVisible() and not self.small.isVisible() and self._waiting_question() is not None:
            self.small.appear()
            self._paint_mood()

    def _waiting_question(self) -> dict | None:
        """The newest open question the small view should show."""
        return next((question for question in reversed(self._open_questions()) if question["id"] not in self._closed), None)

    def show_reply(self, text: str, about: dict | None = None, silent: bool = False) -> None:
        """A reply is spoken or only shown. The full view has it already when it is open."""
        about = about or {}
        text = " ".join(text.split())
        if not text:
            return
        self._last = (about.get("task", ""), text)
        self._silent_mood = about.get("mood", "") if silent else ""
        if self.full.isVisible():
            self.refresh()
            return
        if not self.small.isVisible():
            self._replies = []
        self._replies = (self._replies + [self._last])[-KEPT:]
        self._fill_small()
        self.small.appear()
        self._paint_mood()
        self._begin_time()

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

    def _dismissed(self) -> None:
        self._closed |= {question["id"] for question in self._open_questions()}
        self._replies = []
        self._silent_mood = ""

    def refresh(self) -> None:
        board = self.store.board
        self._fill_small()
        if self.small.isVisible() and not self._replies and self._waiting_question() is None:
            self.small.go()
        questions = self._open_questions()
        self.full.fill_tasks(board["tasks"], questions, self.connected, {key: choice for key, (choice, _) in self._sent.items()})
        self.full.fill_messages(board["messages"], self.name)
        question = next((question for question in questions if question["id"] == self.full.wanted_question), questions[-1] if questions else None)
        if question is not None:
            self.full.fill_talk("", "", question, self._sent.get(question["id"], ("", 0))[0], self._note.get(question["id"], ""))
        else:
            self.full.fill_talk(*(self._last or self._standing_by()), None, "", "")
        self._paint_mood()

    def _standing_by(self) -> tuple[str, str]:
        if not self.program:
            return "Not connected", "No assistant program is listening now. What you send is kept here, but nobody answers."
        return "Standing by", "Nothing needs you right now."

    def _fill_small(self) -> None:
        question = self._waiting_question()
        replies = self._replies
        if question is not None and replies and replies[-1][1].casefold() in (question.get("text", "").casefold(), question["title"].casefold()):
            replies = replies[:-1]  # the same words are in the question
        waiting = [each for each in self._open_questions() if each["id"] not in self._closed]
        self.small.fill(replies, question, self._sent.get(question["id"], ("", 0))[0] if question else "",
                        self._note.get(question["id"], "") if question else "", max(0, len(waiting) - 1))

    def _paint_mood(self) -> None:
        mood, speaking = self.mood, self._listening or self._talking
        for view in (self.small, self.full):
            view.set_mood(mood, speaking, self.name)
        self.on_showing(self.showing_reply)

    # ---- what the owner does ----

    def open_full(self) -> None:
        self.small.go()
        self._replies = []
        if not self.connected and not self.store.board["tasks"] and not self.full.isVisible():
            self.full.show_tab(1)  # without an assistant program this is a plain chat
        self.refresh()
        self.full.open()

    def _full_shown(self, on: bool) -> None:
        if on:
            self._closed |= {question["id"] for question in self._open_questions()}  # seen here
        self._paint_mood()

    def _answer(self, question_id: str, choice: str) -> None:
        question = self.store.question(question_id)
        if question is None or question_id in self._sent:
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
        if not self.on_answer(question_id, choice):
            self._note[question_id] = "Not sent: no program is listening now. The question stays open."
            self.refresh()
            return
        self._sent[question_id] = (choice, time.monotonic())
        self._note.pop(question_id, None)
        self._again.start(ANSWER_MS)
        self.refresh()

    def _answer_again(self) -> None:
        """The program did not take the question off the board: the owner may press again."""
        for question_id in list(self._sent):
            self._note[question_id] = "No reaction yet. You can press again."
        self._sent.clear()
        self.refresh()

    def _open_task(self, task_id: str) -> None:
        if not self.on_open_task(task_id):
            self._last = ("Not connected", "The session cannot be opened: no program is listening now.")
            self.refresh()

    def close(self) -> None:
        self.small.go()
        self.full.hide()
