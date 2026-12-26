"""The small sign on top of every window: red "Dictating" or "Listening" while recording, amber "Processing" after.

It can also show the words the app heard, in a dark bar under the sign. It never takes
the keyboard focus, so it cannot disturb the typing. It can be dragged to another place
with the mouse and stays there; with `movable` off, mouse clicks pass through it instead.
The look follows `design/design-spec.md`, section 7.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from directions import layout_direction
from names import APP_NAME

PAD = 16  # see-through room around the shapes, so the soft glow is not cut off
PILL_W, PILL_H = 172, 38
BAR_W, BAR_H = 560, 36
GAP = 8
WORDS_SHOWN = 70  # how many letters of the heard text fit in the bar

LOOKS = {
    # state: fill, border, glow, dot, text
    "recording": (QColor(34, 15, 19, 230), QColor(239, 68, 68, 217), QColor(239, 68, 68), QColor("#EF4444"), QColor("#FFFFFF")),
    "processing": (QColor(36, 27, 14, 230), QColor(245, 158, 11, 217), QColor(245, 158, 11), QColor("#F59E0B"), QColor("#FEF3C7")),
}


EDGE = 12  # room between the sign and the edge of the screen
DROPPED = "Where I dropped it"
PLACES = ("Top centre", "Top left", "Top right", "Bottom centre", "Bottom left", "Bottom right", DROPPED)

FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus


class Overlay(QWidget):
    def __init__(self, read_level: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__(None, FLAGS)
        self.movable = True  # read each time the sign appears
        self.corner = PLACES[0]  # one of PLACES
        self.place: tuple[int, int] | None = None  # where the user dropped it, used with DROPPED
        self.on_moved: Callable[[int, int], None] = lambda x, y: None  # called when a drag ends
        self._grip: QPoint | None = None  # where on the sign the mouse holds it during a drag
        self.setWindowTitle(f"{APP_NAME}: recording")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(BAR_W + 2 * PAD, PAD + PILL_H + GAP + BAR_H + PAD)
        self._read_level = read_level  # a function that returns the loudness right now, 0 to 1
        self._state = "recording"
        self._title = "Dictating"
        self._words = ""
        self._step = 0  # counts ticks, drives the pulse and the dots
        self._bars = [0.0] * 4
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(14)
        self._font.setWeight(QFont.DemiBold)
        self._words_font = QFont("Segoe UI")
        self._words_font.setPixelSize(13)
        # One timer, and only while the sign is on screen.
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.finished.connect(self._faded)
        self._leaving = False

    def show_sign(self, processing: bool = False, title: str = "Dictating") -> None:
        """The red sign with `title`, or the amber "Processing" sign when `processing` is true."""
        self._state, self._title = "processing" if processing else "recording", title
        self._leaving = False
        if not self.isVisible():
            self.setWindowFlags(FLAGS if self.movable else FLAGS | Qt.WindowTransparentForInput)
            self.setCursor(Qt.OpenHandCursor)
            self.move(self._spot())
            self.setWindowOpacity(0.0)
            self.show()
            self._fade.stop()
            self._fade.setDuration(140)
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.start()
        elif self._fade.state() == QPropertyAnimation.Running:
            self._fade.stop()
            self.setWindowOpacity(1.0)
        self._timer.start()
        self.update()

    def _spot(self) -> QPoint:
        """Where the sign goes: the chosen place, or the top centre when that place is off the screens."""
        if self.corner == DROPPED and self.place is not None:
            middle = QPoint(self.place[0] + self.width() // 2, self.place[1] + PAD + PILL_H // 2)
            if QGuiApplication.screenAt(middle) is not None:
                return QPoint(*self.place)
        screen = QGuiApplication.primaryScreen().availableGeometry()
        corner = self.corner.lower()
        if "left" in corner:
            x = screen.x() + EDGE - PAD
        elif "right" in corner:
            x = screen.right() - EDGE + PAD - self.width()
        else:
            x = screen.x() + (screen.width() - self.width()) // 2
        if "bottom" in corner:
            y = screen.bottom() - EDGE + PAD - self.height()
        else:
            y = screen.y() + EDGE - PAD
        return QPoint(x, y)

    def put(self, corner: str) -> None:
        """Move the sign to one of PLACES, now if it is showing."""
        self.corner = corner
        if self.isVisible():
            self.move(self._spot())

    # ---- dragging; the window never takes the focus, so the text cursor stays where it is ----

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._grip = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._grip is not None:
            self.move(event.globalPosition().toPoint() - self._grip)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._grip is not None:
            self._grip = None
            self.setCursor(Qt.OpenHandCursor)
            self.place = (self.x(), self.y())
            self.corner = DROPPED
            self.on_moved(self.x(), self.y())

    def hide_sign(self) -> None:
        self._words = ""
        if not self.isVisible():
            return
        self._leaving = True
        self._fade.stop()
        self._fade.setDuration(110)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _faded(self) -> None:
        if self._leaving:
            self._timer.stop()
            self.hide()

    def set_words(self, text: str) -> None:
        """Shows the end of `text` in the bar under the sign. Empty text hides the bar."""
        if len(text) > WORDS_SHOWN:
            text = "…" + text[-WORDS_SHOWN:].split(" ", 1)[-1]  # start at a whole word
        if text != self._words:
            self._words = text
            self.update()

    def _tick(self) -> None:
        self._step += 1
        if self._state == "recording":
            level = self._read_level()
            # The four bars: the middle ones react more, like a small meter.
            for index, share in enumerate((0.6, 1.0, 0.85, 0.5)):
                self._bars[index] += 0.5 * (level * share - self._bars[index])
        self.update()

    def paintEvent(self, _event) -> None:
        fill, border, glow, dot, text_color = LOOKS[self._state]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        corner = self.corner.lower()
        if "left" in corner:
            pill_x = PAD
        elif "right" in corner:
            pill_x = self.width() - PAD - PILL_W
        else:
            pill_x = (self.width() - PILL_W) / 2
        # At the bottom the sign sits under the words, so the sign itself stays at the edge.
        low = "bottom" in corner
        pill = QRectF(pill_x, PAD + BAR_H + GAP if low else PAD, PILL_W, PILL_H)

        # Soft glow: a few wider and fainter outlines around the pill.
        p.setBrush(Qt.NoBrush)
        for spread, alpha in ((9, 10), (6, 18), (3, 30)):
            color = QColor(glow)
            color.setAlpha(alpha)
            p.setPen(QPen(color, spread * 2))
            p.drawRoundedRect(pill, PILL_H / 2, PILL_H / 2)
        p.setPen(QPen(border, 1.5))
        p.setBrush(fill)
        p.drawRoundedRect(pill, PILL_H / 2, PILL_H / 2)

        # The dot with its breathing ring.
        beat = abs((self._step % 22) - 11) / 11  # 0..1..0 about once a second
        centre = QPointF(pill.left() + 14 + 9, pill.center().y())
        ring = QColor(dot)
        ring.setAlphaF(0.16 + 0.22 * beat)
        p.setPen(Qt.NoPen)
        p.setBrush(ring)
        p.drawEllipse(centre, 8 + 3 * beat, 8 + 3 * beat)
        p.setBrush(dot)
        p.drawEllipse(centre, 5, 5)

        p.setPen(text_color)
        p.setFont(self._font)
        left = pill.left() + 14 + 18 + 10
        if self._state == "processing":
            words = "Processing" + "." * ((self._step // 7) % 4)  # the dots move, the word stays put
        else:
            words = self._title
        p.drawText(QRectF(left, pill.top(), pill.width(), pill.height()), Qt.AlignVCenter | Qt.AlignLeft, words)

        if self._state == "recording":
            x = left + QFontMetrics(self._font).horizontalAdvance(self._title) + 12
            p.setPen(Qt.NoPen)
            for index, level in enumerate(self._bars):
                height = 6 + min(1.0, level) * 12
                p.setBrush(QColor("#FCA5A5") if index in (1, 2) else QColor("#EF4444"))
                p.drawRoundedRect(QRectF(x + index * 5.5, pill.center().y() - height / 2, 2.5, height), 1.25, 1.25)

        if self._words:
            bar = QRectF(PAD, PAD if low else PAD + PILL_H + GAP, BAR_W, BAR_H)
            p.setPen(QPen(QColor(148, 163, 184, 51), 1))
            p.setBrush(QColor(17, 21, 30, 224))
            p.drawRoundedRect(bar, 12, 12)
            p.setPen(QColor("#E8ECF4"))
            p.setFont(self._words_font)
            p.setLayoutDirection(layout_direction(self._words))
            p.drawText(bar.adjusted(16, 0, -16, 0), Qt.AlignCenter, self._words)
