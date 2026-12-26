"""The voice wave of the assistant window: it takes the character's place while the avatar is off.

It shows real sound only: the owner's microphone while a request is recorded, the voice while it speaks.
When nobody talks it is a still line in the colour of the mood, and no timer runs. The mood is chosen by the window.
"""
from __future__ import annotations

import math
from collections import deque
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

import robot_view
from robot_view import MOODS, _with

STEP_MS = 40  # between two pictures, only while there is sound to show
HALF = 30  # bars on each side of the middle one
REST = 3.0  # the height of a bar without sound
STILL = 0.35  # how strong the wave looks while someone speaks and nothing may move


class WaveView(QWidget):
    """The newest sound is in the middle and runs to both sides."""

    clicked = Signal()

    def __init__(self, level: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__()
        self._level = level  # how loud the voice, or the owner, is right now: 0 to 1
        self.mood = "calm"
        self.speaking = False
        self.effects = True  # the owner's switch
        self._levels: deque[float] = deque([0.0] * (HALF + 1), maxlen=HALF + 1)  # the newest first
        self._back: QPixmap | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(STEP_MS)
        self._timer.timeout.connect(self._step)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAccessibleName("The assistant's voice and mood")

    def set_mood(self, mood: str, speaking: bool = False) -> None:
        if (mood, speaking) == (self.mood, self.speaking):
            return
        if MOODS[mood][1] != MOODS[self.mood][1]:
            self._back = None
        self.mood, self.speaking = mood, speaking
        self.setAccessibleDescription(MOODS[mood][0])
        self._pace()

    def set_effects(self, on: bool) -> None:
        self.effects = on
        self._pace()

    @property
    def moving(self) -> bool:
        return self._timer.isActive()

    def _pace(self) -> None:
        moves = self.effects and robot_view.animations_on()
        if not moves:
            self._quiet(STILL if self.speaking else 0.0)
        if self.isVisible() and moves and (self.speaking or any(self._levels)):
            if not self._timer.isActive():
                if self.speaking:
                    self._quiet(0.0)
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _quiet(self, level: float) -> None:
        self._levels.extend([level] * (HALF + 1))

    def _step(self) -> None:
        heard = max(0.0, min(1.0, self._level())) if self.speaking else 0.0
        last = self._levels[0]
        new = heard if heard > last else last + (heard - last) * 0.45  # up at once, down softly
        self._levels.appendleft(new if new > 0.01 else 0.0)
        if not self.speaking and not any(self._levels):
            self._timer.stop()  # the last sound has left: it rests
        self.update()

    def showEvent(self, _event) -> None:
        self._pace()

    def hideEvent(self, _event) -> None:
        self._timer.stop()
        self._quiet(0.0)
        self._back = None  # a hidden window keeps no pictures in memory

    def resizeEvent(self, _event) -> None:
        self._back = None

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def heights(self) -> list[float]:
        """The height of each bar now, from the middle outwards. The ends are lower, so the wave runs out softly."""
        most = self.height() - 26
        return [REST + (most - REST) * level * math.cos(math.pi / 2 * index / (HALF + 1)) ** 0.7 for index, level in enumerate(self._levels)]

    def paintEvent(self, _event) -> None:
        colour = QColor(MOODS[self.mood][1])
        ratio = self.devicePixelRatioF()
        if self._back is None or self._back.devicePixelRatio() != ratio:
            self._back = self._draw_back(colour, ratio)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._back)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        step = (self.width() - 44) / (2 * HALF + 1)
        wide, middle, centre = step * 0.56, self.height() / 2, self.width() / 2
        for index, high in enumerate(self.heights()):
            p.setBrush(_with(colour, 0.95 - 0.55 * index / HALF))
            for side in (1, -1) if index else (1,):
                p.drawRoundedRect(QRectF(centre + side * index * step - wide / 2, middle - high / 2, wide, high), wide / 2, wide / 2)
        p.end()

    def _draw_back(self, colour: QColor, ratio: float) -> QPixmap:
        made = QPixmap(self.size() * ratio)
        made.setDevicePixelRatio(ratio)
        made.fill(QColor("#051521"))
        p = QPainter(made)
        light = QRadialGradient(QPointF(0, 0), 1)
        light.setColorAt(0, _with(colour, 0.26))
        light.setColorAt(1, _with(colour, 0))
        p.save()
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(self.width() * 0.55, self.height() * 0.85)
        p.fillRect(QRectF(-1, -1, 2, 2), light)
        p.restore()
        p.fillRect(QRectF(0, self.height() - 1.2, self.width(), 1.2), _with(colour, 0.3))
        p.end()
        return made
