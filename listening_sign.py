"""The small sign: short messages, and two steady parts that the owner can switch on.

The owner did not want anything standing on the screen (26 December 2026), so with `steady_signs` off, as it is at first,
only messages come here and go away by themselves: what became of the talk, and a problem that lasts (`problem_part`).
With `steady_signs` on it is there as long as the microphone or the PC's sound is kept, in up to two parts, each with its
own click:
- green: Voice Hub listens for the owner's word (always_listening.py). A click switches that off.
- violet: the last moments of talk are kept (talk_memory.py). A click pauses that, and a click on the grey one goes on.

The big sign (overlay.py) takes its place while something is recorded.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

import talk_memory
from always_listening import LISTENING, LOADING, PAUSED, PROBLEM
from names import APP_NAME
from overlay import EDGE, FLAGS, PAD, PILL_H, Overlay

HEIGHT = 26
BETWEEN = 6  # the gap between the two parts
GREY = ("#151923", "#262D3D", "#6F7B91", "#9CA7BC")
AMBER = ("#261E11", "#6B4B18", "#F59E0B", "#FCD34D")
VIOLET = ("#1C1730", "#40346B", "#A78BFA", "#DDD6FE")
LOOKS = {  # state: fill, border, dot, text
    LISTENING: ("#12261E", "#1F4A35", "#22C55E", "#BBF7D0"),
    LOADING: ("#151923", "#262D3D", "#60A5FA", "#9CA7BC"),
    PAUSED: GREY,
    PROBLEM: AMBER,
}
LISTEN, TALK, WAKE = "listen", "talk", "wake"  # WAKE: a request was not sent, see wake_log.py
PAUSE, PLAY = "pause", "play"


@dataclass(frozen=True)
class Part:
    name: str  # LISTEN, TALK or WAKE
    words: str
    look: tuple[str, str, str, str]
    symbol: str = ""  # what a click does: PAUSE, PLAY or ""
    tip: str = ""


def listening_part(state: str, word: str, tip: str = "") -> Part:
    words = {LISTENING: f"Say “{word}”", LOADING: "Getting ready to listen", PAUSED: "Not listening now"}.get(state, "Cannot listen")
    return Part(LISTEN, words, LOOKS[state], tip=tip)


def in_short(seconds: int) -> str:
    return f"{seconds // 60} min" if seconds >= 60 and seconds % 60 == 0 else f"{seconds} s"


def talk_part(state: str, seconds: int, problem: str = "") -> Part:
    """How the talk memory is now. `problem`: only a part of the talk is kept."""
    if state == talk_memory.KEEPING:
        about = f"The last {in_short(seconds)} of talk are kept, in memory only. Nothing is sent until you ask."
        return Part(TALK, f"Keeping {in_short(seconds)}", AMBER if problem else VIOLET, PAUSE, f"{about} {problem}".strip() + "\nClick to pause and forget it.")
    return Part(TALK, "Talk memory paused", GREY, PLAY, "Nothing of the talk is kept.\nClick to go on.")


def problem_part(name: str, problem: str) -> Part:
    """A message: the first words of the problem, all of it under the mouse. A click does nothing."""
    return Part(name, problem.partition(":")[0].rstrip("."), AMBER, tip=problem)


def not_sent_part(word: str) -> Part:
    return Part(WAKE, "Not sent. Click to send it", AMBER, tip=f"“{word}” is not in the text, so it may not have been meant for the assistant.\nClick here or say “send it”. "
                                                               "It also stays in the list on the Talking page.")


class ListeningSign(QWidget):
    clicked = Signal()  # on the green part
    talk_clicked = Signal()
    wake_clicked = Signal()

    def __init__(self) -> None:
        super().__init__(None, FLAGS)
        self.setWindowTitle(f"{APP_NAME} is listening")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        self.setCursor(Qt.PointingHandCursor)
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(12)
        self._font.setWeight(QFont.DemiBold)
        self.parts: list[tuple[Part, QRectF]] = []

    @property
    def words(self) -> str:
        return "  ".join(part.words for part, _place in self.parts)

    def show_parts(self, parts: list[Part], beside: Overlay) -> None:
        """Shows these parts at the place the owner chose for the big sign. None: it is gone."""
        if not parts:
            self.parts = []
            self.hide()
            return
        measure, x, placed = QFontMetrics(self._font), 0, []
        for part in parts:
            width = measure.horizontalAdvance(part.words) + 40 + (18 if part.symbol else 0)
            placed.append((part, QRectF(x, 0, width, HEIGHT)))
            x += width + BETWEEN
        self.parts = placed
        self.setFixedSize(x - BETWEEN, HEIGHT)
        self.move(self._spot(beside))
        self.update()
        if not self.isVisible():
            self.show()

    def _spot(self, beside: Overlay) -> QPoint:
        """In the middle of the place where the big sign would be."""
        corner, spot = beside.corner.lower(), beside._spot()
        low = "bottom" in corner
        y = spot.y() + (beside.height() - PAD - PILL_H if low else PAD) + (PILL_H - HEIGHT if low else 0)
        if "left" in corner:
            x = spot.x() + PAD
        elif "right" in corner:
            x = spot.x() + beside.width() - PAD - self.width()
        else:
            x = spot.x() + (beside.width() - self.width()) // 2
        middle = QPoint(x + self.width() // 2, y + HEIGHT // 2)
        if QGuiApplication.screenAt(middle) is None:  # never out of sight
            screen = QGuiApplication.primaryScreen().availableGeometry()
            return QPoint(screen.center().x() - self.width() // 2, screen.y() + EDGE)
        return QPoint(x, y)

    def _part_at(self, spot: QPointF) -> Part | None:
        return next((part for part, place in self.parts if place.contains(spot)), None)

    def event(self, event) -> bool:
        if event.type() == QEvent.ToolTip:
            part = self._part_at(QPointF(event.pos()))
            QToolTip.showText(event.globalPos(), part.tip if part is not None else "", self)
            return True
        return super().event(event)

    def mouseReleaseEvent(self, event) -> None:
        part = self._part_at(event.position())
        if event.button() == Qt.LeftButton and part is not None:
            {TALK: self.talk_clicked, WAKE: self.wake_clicked}.get(part.name, self.clicked).emit()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self._font)
        for part, place in self.parts:
            fill, border, dot, words = (QColor(color) for color in part.look)
            fill.setAlpha(225)
            painter.setPen(QPen(border, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(place.adjusted(0.5, 0.5, -0.5, -0.5), HEIGHT / 2, HEIGHT / 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(dot)
            painter.drawEllipse(QPointF(place.x() + 15, HEIGHT / 2), 4, 4)
            right, middle = place.right() - 14, HEIGHT / 2
            painter.setBrush(words)
            if part.symbol == PAUSE:
                painter.drawRect(QRectF(right - 7, middle - 4, 2.5, 8))
                painter.drawRect(QRectF(right - 2.5, middle - 4, 2.5, 8))
            elif part.symbol == PLAY:
                painter.drawPolygon(QPolygonF([QPointF(right - 7, middle - 4.5), QPointF(right - 7, middle + 4.5), QPointF(right, middle)]))
            painter.setPen(words)
            painter.drawText(place.adjusted(26, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, part.words)
