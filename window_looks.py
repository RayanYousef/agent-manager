"""The four looks of the assistant's small view, and the small parts that only the smaller ones have.

`SmallView` in assistant_window.py is one window for all four. This file says how wide each look is and what it shows
while nobody has to read everything: today's window, a slim one, only the sentence that is spoken, or only a sign.
"""
from __future__ import annotations

import math
import re
from typing import Callable, NamedTuple

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from directions import layout_direction
from names import APP_NAME
from robot_view import MOODS, _with
from wave_view import HALF, WaveView

CARD, SENTENCE, SIGN = "card", "sentence", "sign"  # what is on screen
HOVER_MS = 200  # the mouse rests this long on the sign before the text opens, so passing over it opens nothing
DRAG_FROM = 4  # the mouse moves this far with the button down: a drag, and no click
MOVE_TIP = "Drag to move"
MOUSE_MS = 150  # how often the mouse is looked at while the text is open only because it is there
SENTENCE_END = re.compile(r"(?<=[.!?؟…])\s+|\n+")


class Look(NamedTuple):
    name: str
    note: str  # for the settings
    wide: int  # of the panel, while there is text to read
    small: str = CARD  # what it shows while a reply is spoken and nothing is asked
    lines: int = 0  # lines of a spoken reply in sight; 0: as many as fit
    size: tuple[int, int] = (408, 362)  # of the panel with a usual reply, for the picture in the settings


NOW = "now"
LOOKS = {
    NOW: Look("Now", "The large window, with the voice wave or the avatar.", 408),
    "one-sentence": Look("One sentence", "Only the sentence that is read now. Clicks go through its text. Drag the dots or the wave to move it, "
                         "click there for the whole reply.", 380, SENTENCE, size=(380, 63)),
    "slim": Look("Slim window", "A narrower window without the large wave. It shows four lines and moves along with the voice. "
                 "Click the wave for the whole reply.", 320, CARD, 4, (320, 128)),
    "small-sign": Look("Only a small sign", "A small sign while it talks. Point at it to read the reply. A click keeps the reply open.", 380, SIGN,
                       size=(170, 34)),
}


def compact_style(look: str) -> str:
    """What the smaller looks change in `assistant_window.style`. The slim one has room for smaller letters only."""
    return ("QLabel#text { font-size: 15px; } QLabel#older { font-size: 14px; }" if LOOKS[look].lines else "") + """
    QPushButton { padding: 5px 12px; }
    QPushButton:focus { padding: 4px 11px; }
    QPushButton#head { padding: 2px 6px; }
    QPushButton#voice { padding: 2px 6px; border-color: transparent; }
    QPushButton#voice:hover { background: rgba(255, 255, 255, 24); }
    QPushButton#voice:!checked { border-color: #EF4444; }
    """


def first_sentence(text: str) -> str:
    return next((part.strip() for part in SENTENCE_END.split(text) if part and part.strip()), "")


class MiniWave(WaveView):
    """The voice wave with a few bars, on the panel itself."""

    def __init__(self, level: Callable[[], float], bars: int, high: int) -> None:
        super().__init__(level)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self._half = bars // 2
        self.setFixedSize(round(bars * 4.5), high)

    def mousePressEvent(self, event) -> None:
        event.accept()  # else the header behind it takes the press as the beginning of a drag, and never hears of its end

    def heights(self) -> list[float]:
        rest, most = 3.0, self.height() - 2
        stride = max(1, HALF // (3 * self._half))  # so a word is seen moving outwards, also with few bars
        return [rest + (most - rest) * self._levels[index * stride] * math.cos(math.pi / 2 * index / (self._half + 1)) ** 0.7
                for index in range(self._half + 1)]

    def paintEvent(self, _event) -> None:
        colour = QColor(MOODS[self.mood][1])
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        middle, centre = self.height() / 2, self.width() / 2
        for index, high in enumerate(self.heights()):
            p.setBrush(_with(colour, 1 - 0.5 * index / self._half))
            for side in (1, -1) if index else (1,):
                p.drawRoundedRect(QRectF(centre + side * index * 4.5 - 1.25, middle - high / 2, 2.5, high), 1.25, 1.25)
        p.end()


class Dots(QWidget):
    """Six dots: here the window can be held and moved. They light up while the mouse is over the window."""

    def __init__(self) -> None:
        super().__init__()
        self.lit = False
        self.setFixedSize(9, 18)
        self.setToolTip(MOVE_TIP)

    def light(self, on: bool) -> None:
        if on != self.lit:
            self.lit = on
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF" if self.lit else "#8FB0BE"))
        for column in (1.75, 7.25):
            for row in (3.5, 9, 14.5):
                p.drawEllipse(QRectF(column - 1.5, row - 1.5, 3, 3))
        p.end()


class OneLine(QLabel):
    """A short text in one line, cut with "…" where there is no room for it."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self._whole = ""

    def set_whole(self, text: str) -> None:
        if text != self._whole:
            self._whole = text
            self.setLayoutDirection(layout_direction(text))
            self.updateGeometry()
            self._cut()

    @property
    def whole(self) -> str:
        return self._whole

    def _cut(self) -> None:
        cut = self.fontMetrics().elidedText(self._whole, Qt.ElideRight, max(0, self.width()))
        self.setText(cut)
        self.setToolTip(self._whole if cut != self._whole else "")

    def sizeHint(self) -> QSize:
        self.ensurePolished()
        return QSize(self.fontMetrics().horizontalAdvance(self._whole) + 3, self.fontMetrics().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(24, self.fontMetrics().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._cut()


class Grip(QWidget):
    """The part of a window that takes the mouse while the rest lets clicks through to what is behind it.

    Windows can only make a whole window click-through. So this is a second one, above the wave or the sign. It is painted
    almost, but not quite, see-through: Windows sends the mouse past a part that is fully see-through.
    """

    clicked = Signal()
    rested = Signal()  # the mouse stays on it
    dropped = Signal()

    def __init__(self, held: QWidget, flags) -> None:
        super().__init__(held, flags)
        self._held = held
        self._from: tuple[QPoint, QPoint] | None = None  # the mouse and the window when the button went down
        self._moved = False
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)  # else only the active window has them, and this one never is
        self.setCursor(Qt.SizeAllCursor)
        self.setWindowTitle(f"{APP_NAME}: handle")
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(HOVER_MS)
        self._rest.timeout.connect(self.rested)

    @property
    def held(self) -> bool:
        """The button is down on it."""
        return self._from is not None

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(4, 16, 26, 1))
        p.end()

    def enterEvent(self, event) -> None:
        self._rest.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._rest.stop()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._rest.stop()
        self._from = None
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._rest.stop()
            self._from, self._moved = (event.globalPosition().toPoint(), self._held.pos()), False

    def mouseMoveEvent(self, event) -> None:
        if self._from is None:
            return
        way = event.globalPosition().toPoint() - self._from[0]
        if self._moved or way.manhattanLength() >= DRAG_FROM:
            self._moved = True
            self._held.move(self._from[1] + way)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._from is not None:
            self._from = None
            (self.dropped if self._moved else self.clicked).emit()
