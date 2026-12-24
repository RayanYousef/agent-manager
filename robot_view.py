"""Draws the character of the assistant window: its mood, its lights and the screen around it.

The mood is chosen by the window, never here. While something moves, one timer redraws at a low rate;
it stops when the view is hidden, when the effects are off, and when Windows has animations turned off.
What does not change from picture to picture is drawn once per mood and size, and kept.
"""
from __future__ import annotations

import ctypes
import math
import random
import time
from typing import Callable

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient, QTransform
from PySide6.QtWidgets import QWidget

from characters import Character

# Each mood: the word on screen and its colour.
MOODS = {
    "calm": ("Calm", "#4FD8FF"),
    "listening": ("Listening", "#4FD8FF"),
    "thinking": ("Thinking", "#A878FF"),
    "talking": ("Talking", "#4FD8FF"),
    "happy": ("Happy", "#46F0A0"),
    "needs-you": ("Needs you", "#FFAA32"),
    "problem": ("Problem", "#FF4A40"),
    "tired": ("Tired", "#7C9CE0"),
}
LIVELY_MS, QUIET_MS = 50, 100  # between two pictures: while someone speaks or a mood is strong, and otherwise
BARS = 64
FIGURE = 1.27  # the figure is this much larger than the view is high, so it fills it like a portrait
GLITCH_SECONDS = 0.35


def animations_on() -> bool:
    """Windows' own switch "Animation effects"."""
    on = ctypes.c_int(1)
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    except (AttributeError, OSError):
        return True
    return bool(on.value)


class RobotView(QWidget):
    clicked = Signal()

    def __init__(self, level: Callable[[], float] = lambda: 0.0) -> None:
        super().__init__()
        self._level = level  # how loud the voice, or the owner, is right now: 0 to 1
        self.character: Character | None = None
        self.mood = "calm"
        self.speaking = False  # the light and the bars follow `level`, whatever the mood is
        self.effects = True  # the owner's switch
        self._moves = True
        self._loud = 0.0
        self._began = time.monotonic()  # when this mood began
        self._kept: dict = {}  # what is drawn once: see `_once`
        self._noise = self._make_noise()
        self._blink = -1.0
        self._next_blink = 2.5
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAccessibleName("The assistant's mood")

    # ---- what to show ----

    def set_character(self, character: Character | None) -> None:
        self.character = character
        self._kept.clear()
        self._pace()

    def set_mood(self, mood: str, speaking: bool = False) -> None:
        if (mood, speaking) == (self.mood, self.speaking):
            return
        if mood != self.mood:
            self._began = time.monotonic()
            self._blink, self._next_blink = -1.0, 2.5
            self._kept.clear()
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
        """Runs the timer only while it is needed, and no faster than this mood needs."""
        self._moves = self.effects and animations_on()
        if self.isVisible() and self._moves and self.character is not None:
            self._timer.start(LIVELY_MS if self.speaking or self.mood in ("listening", "talking", "happy", "problem") else QUIET_MS)
        else:
            self._timer.stop()
        self.update()

    def showEvent(self, _event) -> None:
        self._began = time.monotonic()
        self._pace()

    def hideEvent(self, _event) -> None:
        self._timer.stop()
        self._kept.clear()  # a hidden window keeps no pictures in memory

    def resizeEvent(self, _event) -> None:
        self._kept.clear()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    # ---- drawn once ----

    def _once(self, name, make: Callable[[], QPixmap]) -> QPixmap:
        if name not in self._kept:
            self._kept[name] = make()
        return self._kept[name]

    def _canvas(self, width: float, height: float) -> QPixmap:
        ratio = self.devicePixelRatioF()
        made = QPixmap(max(1, math.ceil(width * ratio)), max(1, math.ceil(height * ratio)))
        made.setDevicePixelRatio(ratio)
        made.fill(Qt.transparent)
        return made

    def _scaled(self, picture: QImage, width: float, height: float, colour: QColor | None = None) -> QPixmap:
        """A picture at the size it is shown, in one colour when it is a light."""
        made = self._canvas(width, height)
        p = QPainter(made)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        ratio = self.devicePixelRatioF()
        small = picture.scaled(round(width * ratio), round(height * ratio), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        p.drawImage(QRectF(0, 0, width, height), small)
        if colour is not None:
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(QRectF(0, 0, width, height), colour)
        p.end()
        return made

    def _soft_sides(self, body: QPixmap, side: float) -> QPixmap:
        """In a view wider than the figure the straight sides of its picture would show: they fade out there."""
        if side >= self.width() + 24:
            return body
        p = QPainter(body)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        fade = QLinearGradient(0, 0, side, 0)
        for at, strength in ((0, 0.0), (0.09, 1.0), (0.91, 1.0), (1, 0.0)):
            fade.setColorAt(at, QColor(0, 0, 0, round(255 * strength)))
        p.fillRect(QRectF(0, 0, side, side), fade)
        p.end()
        return body

    def _light(self, name: str, picture: QImage, width: float, height: float, colour: QColor) -> tuple[QPixmap, float, float]:
        """A light cut down to the part that shines, with where that part is. Small ones cost almost nothing."""
        def make():
            whole = picture.convertToFormat(QImage.Format_Alpha8)
            alpha = np.frombuffer(whole.constBits(), np.uint8).reshape(whole.height(), whole.bytesPerLine())[:, : whole.width()]
            rows, columns = np.flatnonzero(alpha.max(axis=1) > 6), np.flatnonzero(alpha.max(axis=0) > 6)
            if not len(rows) or not len(columns):
                return self._canvas(1, 1), 0.0, 0.0
            left, top = int(columns[0]), int(rows[0])
            part = picture.copy(left, top, int(columns[-1]) - left + 1, int(rows[-1]) - top + 1)
            sx, sy = width / picture.width(), height / picture.height()
            return self._scaled(part, part.width() * sx, part.height() * sy, colour), left * sx, top * sy
        return self._once(name, make)

    def _glow(self, name: str, colour: QColor, width: float, height: float) -> QPixmap:
        def make():
            made = self._canvas(width, height)
            p = QPainter(made)
            p.scale(width / 100, height / 100)
            glow = QRadialGradient(50, 50, 50)
            for at, strength in ((0, 0.8), (0.42, 0.25), (0.7, 0)):
                glow.setColorAt(at, _with(colour, strength))
            p.fillRect(QRectF(0, 0, 100, 100), glow)
            p.end()
            return made
        return self._once(name, make)

    def _back(self, colour: QColor) -> QPixmap:
        """Behind the figure: a dark screen with a grid and the mood's light."""
        def make():
            w, h = self.width(), self.height()
            made = self._canvas(w, h)
            p = QPainter(made)
            p.fillRect(self.rect(), QColor("#051521"))
            p.setPen(QPen(_with(colour, 0.09), 1))
            for x in range(23, w, 24):
                p.drawLine(QPointF(x + 0.5, 0), QPointF(x + 0.5, h))
            for y in range(23, h, 24):
                p.drawLine(QPointF(0, y + 0.5), QPointF(w, y + 0.5))
            light = QRadialGradient(w / 2, h * 0.42, max(w, h) * 0.62)
            light.setColorAt(0, _with(colour, 0.34))
            light.setColorAt(1, _with(colour, 0))
            p.fillRect(self.rect(), light)
            p.end()
            return made
        return self._once("back", make)

    def _front(self, colour: QColor) -> QPixmap:
        """In front of the figure: fine lines, dark edges and the four corners."""
        def make():
            w, h = self.width(), self.height()
            made = self._canvas(w, h)
            p = QPainter(made)
            below = QRadialGradient(w / 2, h * 0.8, w * 0.6)
            below.setColorAt(0, _with(colour, 0.12))
            below.setColorAt(1, _with(colour, 0))
            p.fillRect(self.rect(), below)
            for y in range(0, h, 3):
                p.fillRect(QRectF(0, y, w, 1), QColor(0, 0, 0, 62))
            edge = QColor("#020A11")
            for x1, y1, x2, y2, area in ((0, 0, 46, 0, QRectF(0, 0, 46, h)), (w, 0, w - 46, 0, QRectF(w - 46, 0, 46, h)),
                                         (0, 0, 0, 40, QRectF(0, 0, w, 40)), (0, h, 0, h - 52, QRectF(0, h - 52, w, 52))):
                shade = QLinearGradient(x1, y1, x2, y2)
                shade.setColorAt(0, _with(edge, 0.85))
                shade.setColorAt(1, _with(edge, 0))
                p.fillRect(area, shade)
            p.setPen(QPen(_with(colour, 0.85), 2, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
            for x, y, dx, dy in ((11, 11, 1, 1), (w - 11, 11, -1, 1), (11, h - 11, 1, -1), (w - 11, h - 11, -1, -1)):
                p.drawPolyline([QPointF(x + 19 * dx, y), QPointF(x, y), QPointF(x, y + 19 * dy)])
            p.end()
            return made
        return self._once("front", make)

    @staticmethod
    def _make_noise() -> list[QPixmap]:
        """A few pictures of static, shown in turn."""
        rng = np.random.default_rng(3)
        made = []
        for _ in range(4):
            grey = rng.integers(0, 256, (144, 196), dtype=np.uint8)
            picture = QImage(grey.tobytes(), 196, 144, 196, QImage.Format_Grayscale8)
            made.append(QPixmap.fromImage(picture))
        return made

    # ---- drawing ----

    def paintEvent(self, _event) -> None:
        now = time.monotonic()
        age = now - self._began
        t = now if self._moves else 0.0
        word_colour = QColor(MOODS[self.mood][1])
        heard = max(0.0, min(1.0, self._level())) if self.speaking and self._moves else 0.0
        # Up at once, down softly: speech looks right that way.
        self._loud = heard if heard > self._loud else self._loud + (heard - self._loud) * 0.35
        loud = self._loud if self._moves else 0.35 if self.speaking else 0.0
        p = QPainter(self)
        p.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._back(word_colour))
        glitch = self._moves and (age < GLITCH_SECONDS or now % (2.5 if self.mood == "problem" else 6.5) < 0.12)
        if self.character is not None:
            self._draw_figure(p, t, loud, word_colour, glitch)
        p.drawPixmap(0, 0, self._front(word_colour))
        if self._moves:
            strength = 0.16 if glitch else 0.07 if self.mood == "problem" else 0.035
            p.setOpacity(strength)
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.drawPixmap(self.rect(), self._noise[int(now * 12) % len(self._noise)])
            p.setOpacity(1.0)
        self._draw_bars(p, t, loud, word_colour)
        edge = QRectF(0, self.height() - 1.2, self.width(), 1.2)  # a clean line below, over the last half point
        p.fillRect(edge, QColor("#04101A"))
        p.fillRect(edge, _with(word_colour, 0.3))
        p.end()

    def _state(self, t: float, loud: float) -> dict[str, float]:
        """How strong each light is and how the figure moves, for this mood at this moment."""
        s = dict(chest=0.6, eyes=0.95, lines=0.7, forehead=0.8, x=math.sin(t * 0.7) * 3, y=math.sin(t * 1.3) * 4,
                 turn=math.sin(t * 0.5) * 0.5, size=1.0, hx=0.0, hy=0.0, nod=math.sin(t * 0.9) * 0.5, shake=0.0)
        mood = self.mood
        if mood == "listening":
            s.update(chest=0.35 + loud * 0.65, size=1.03, hy=1.5, nod=s["nod"] - 1.5 - loud)
        elif mood == "thinking":
            s.update(chest=0.45 + 0.3 * math.sin(t * 2.4), forehead=0.5 + 0.5 * math.sin(t * 7), lines=0.4 + 0.35 * math.sin(t * 2.4 - 1),
                     turn=s["turn"] + 1.4, eyes=0.7, hy=-3, nod=s["nod"] + 1.5 * math.sin(t * 0.8))
        elif mood == "talking":
            s.update(size=1.02, nod=s["nod"] + math.sin(t * 2.1) * 1.3)
        elif mood == "happy":
            s.update(chest=0.75 + 0.25 * math.sin(t * 4), lines=1.0, y=s["y"] - abs(math.sin(t * 3.4)) * 8 + 3,
                     turn=s["turn"] + math.sin(t * 3.4) * 1.3, size=1.02, hy=-2, nod=s["nod"] + math.sin(t * 3.4) * 3.4)
        elif mood == "needs-you":
            pulse = 0.62 + 0.38 * math.sin(t * 4)
            s.update(chest=pulse, forehead=pulse, lines=pulse * 0.9, size=1.09, y=s["y"] + 6, nod=s["nod"] + 3.2, hy=1)
        elif mood == "problem":
            flicker = random.random() if self._moves else 0.7
            s.update(chest=0.7 + flicker * 0.3, eyes=1.0, forehead=0.6 + flicker * 0.4, lines=0.75 + flicker * 0.25,
                     size=1.17 + math.sin(t * 2) * 0.012, y=s["y"] + 14, shake=1.0, hy=6, nod=s["nod"] + math.sin(t * 1.6) * 1.2)
        elif mood == "tired":
            s.update(chest=0.18 + 0.1 * math.sin(t * 1.1), eyes=0.6, forehead=0.12, lines=0.16, y=13 + math.sin(t * 0.8) * 2,
                     turn=s["turn"] - 1.8, size=0.985, x=s["x"] * 0.5, hy=10 + math.sin(t * 0.8) * 1.5, nod=s["nod"] - 3)
        if self.speaking and mood != "listening":  # the real voice, in the light, the lines and the head
            s.update(chest=0.35 + loud * 0.65, lines=max(0.3, min(1.0, 0.45 + loud * 0.55)), hy=s["hy"] + loud * 2.6, y=s["y"] + loud * 1.5,
                     size=s["size"] + loud * 0.012)
        return s

    def _draw_figure(self, p: QPainter, t: float, loud: float, colour: QColor, glitch: bool) -> None:
        character = self.character
        side = min(self.height() * FIGURE, self.width() * 1.25)
        s = self._state(t, loud)
        now = time.monotonic() - self._began
        if now > self._next_blink:
            self._blink, self._next_blink = now, now + 2.6 + random.random() * 3.8
        eyes = s["eyes"] * (0.05 if self._moves and 0 < now - self._blink < 0.13 else 1.0)
        shake = [(random.random() - 0.5) * 2 * s["shake"] if self._moves else 0.0 for _ in range(2)]
        # The figure sits as in a portrait: its middle above the middle of the view, cut off by its lower edge.
        frame = QTransform()
        frame.translate(self.width() / 2 + s["x"] + shake[0], self.height() * 0.70 + s["y"] + shake[1])
        frame.rotate(s["turn"])
        frame.scale(s["size"], s["size"])
        frame.translate(-side / 2, -side * 0.70)
        p.save()
        p.setTransform(frame, True)
        lights = character.lights
        body = self._once("body", lambda: self._soft_sides(self._scaled(character.body, side, side), side))
        if glitch:
            self._ghost(p, body, 0, 0)
        # The lines on the body are large, so the body is kept with them at a few strengths.
        if "lines" in lights:
            step = max(0, min(8, round(s["lines"] * 8)))
            body = self._once(("body", step), lambda: self._lit(body, lights["lines"], side, colour, step / 8))
        p.drawPixmap(0, 0, body)
        p.setCompositionMode(QPainter.CompositionMode_Screen)
        self._shine(p, "chest", lights.get("chest"), side, side, colour, s["chest"])
        self._shine(p, "chest_hot", lights.get("chest_hot"), side, side, QColor("#FFFFFF"), s["chest"] * (0.35 if self.mood == "problem" else 0.8))
        if character.chest_at is not None:
            size = (90 + s["chest"] * 110) * side / 420
            p.setOpacity(max(0.0, min(1.0, s["chest"] * 0.5)))
            x, y = character.chest_at[0] * side, character.chest_at[1] * side
            p.drawPixmap(QRectF(x - size / 2, y - size / 2, size, size), self._glow("chest glow", colour, 200, 200), QRectF())
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(1.0)

        face = character.face(self.mood if not (self.speaking and self.mood == "calm") else "talking", open_mouth=self.speaking and loud > 0.42)
        if face is not None:
            left, top, w, h = (part * side for part in character.head)
            unit = side / 420
            p.translate(left + s["hx"] * unit, top + s["hy"] * unit)
            p.translate(w * character.pivot[0], h * character.pivot[1])
            p.rotate(s["nod"])
            p.translate(-w * character.pivot[0], -h * character.pivot[1])
            head = self._once(("head", id(face)), lambda: self._scaled(face.picture, w, h))
            if glitch:
                self._ghost(p, head, 0, 0)
            p.drawPixmap(0, 0, head)
            p.setCompositionMode(QPainter.CompositionMode_Screen)
            self._shine(p, ("eyes", id(face)), face.eyes, w, h, colour, eyes)
            self._shine(p, ("forehead", id(face)), face.forehead, w, h, colour, s["forehead"])
            p.setOpacity(max(0.0, min(1.0, eyes * 0.5)))
            for x, y in character.eyes_at:
                p.drawPixmap(QPointF(x * w - 29 * unit, y * h - 16 * unit), self._glow("eye glow", colour, 58 * unit, 32 * unit))
        p.restore()

    def _shine(self, p: QPainter, name, picture: QImage | None, w: float, h: float, colour: QColor, strength: float) -> None:
        if picture is None or strength <= 0.01:
            return
        light, x, y = self._light(("light", name), picture, w, h, colour)
        p.setOpacity(min(1.0, strength))
        p.drawPixmap(QPointF(x, y), light)
        p.setOpacity(1.0)

    def _lit(self, body: QPixmap, lines: QImage, side: float, colour: QColor, strength: float) -> QPixmap:
        made = QPixmap(body)
        p = QPainter(made)
        p.setCompositionMode(QPainter.CompositionMode_Screen)
        self._shine(p, "lines", lines, side, side, colour, strength)
        p.end()
        return made

    def _ghost(self, p: QPainter, picture: QPixmap, x: float, y: float) -> None:
        """A short tear in the picture: it stands beside itself for a moment."""
        p.setOpacity(0.24)
        shift = 5 + random.random() * 7
        p.drawPixmap(QPointF(x - shift, y), picture)
        p.drawPixmap(QPointF(x + shift, y), picture)
        p.setOpacity(1.0)

    def _draw_bars(self, p: QPainter, t: float, loud: float, colour: QColor) -> None:
        """The sound bars at the bottom. They move only with a real voice."""
        wide = self.width() - 76
        step = wide / BARS
        middle = self.height() - 26
        p.setPen(Qt.NoPen)
        p.setBrush(_with(colour, 0.9))
        p.setRenderHint(QPainter.Antialiasing, False)
        for index in range(BARS):
            envelope = math.sin(math.pi * index / (BARS - 1))
            wave = abs(math.sin(index * 0.9 + t * 11) * 0.6 + math.sin(index * 0.37 - t * 7) * 0.4)
            height = 1.6 + 29 * envelope * loud * wave
            p.drawRect(QRectF(38 + index * step, middle - height / 2, step * 0.5, height))


def _with(colour: QColor, alpha: float) -> QColor:
    made = QColor(colour)
    made.setAlphaF(max(0.0, min(1.0, alpha)))
    return made
