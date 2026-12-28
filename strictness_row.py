"""The slider "How strict it is" in the card Always listening, and what each position does with the owner's own cases.

It counts when the slider moves, when the list changes, and when it comes into sight. Never in between.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget

import strictness
from strictness import LEVELS, Count, level
from ui_widgets import SliderRow, label

SMALL_SAMPLE = 300  # so many cases are still few
STOPS, MISSES = "#22C55E", "#F59E0B"


class Bar(QWidget):
    """A part of a whole, and in a fainter colour how much more it may be."""

    def __init__(self, color: str) -> None:
        super().__init__()
        self._color, self.part, self.maybe = QColor(color), 0.0, 0.0
        self.setFixedHeight(8)
        self.setMinimumWidth(120)

    def set(self, part: float, maybe: float = 0.0) -> None:
        self.part, self.maybe = part, maybe
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#252C3B"))
        painter.drawRoundedRect(QRectF(self.rect()), 4, 4)
        faint = QColor(self._color)
        faint.setAlpha(80)
        for part, color in ((self.part + self.maybe if self.maybe else 0.0, faint), (self.part, self._color)):
            if part > 0:
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(0, 0, max(8.0, self.width() * part), 8), 4, 4)


def rule(number: int) -> str:
    """The three limits in plain words."""
    now = level(number)
    text = f"It starts when the sound is more than {now.sure:g} sure and the voice at least {now.alike:g} like yours."
    if now.written > 10:
        return text + " Your word must also be in the written text, or you are asked first. Not in the middle of a talk with it."
    return text + (f" Under {now.written:g} sure, your word must also be in the written text, or you are asked first." if now.written else " Then everything is sent.")


def between(least: int, maybe: int) -> str:
    return f"{least} to {least + maybe}" if maybe else str(least)


def beside(cases: list[dict], number: int) -> str:
    """What one step to each side would do, so nobody has to try it."""
    parts = []
    for step, side in ((-1, "left"), (1, "right")):
        if 1 <= number + step <= len(LEVELS):
            found = strictness.count(cases, number + step)
            parts.append(f"One step to the {side}: stops {between(found.stopped, found.maybe_stopped)}, "
                         f"misses {between(found.missed, found.maybe_missed)}.")
    return " ".join(parts)


def warning(found: Count) -> str:
    """How far these numbers can be trusted."""
    total = found.wrong + found.real
    parts = [f"Only {total} cases, so a small sample: it can turn out differently. Each mark in the list below makes it better."] if total < SMALL_SAMPLE else []
    if unknown := found.maybe_stopped + found.maybe_missed:
        parts.append(f"For {unknown} older ones nobody can say it: the list did not keep yet how sure the sound became. That is the faint part.")
    if found.easier:
        parts.append("This is easier than when some of them were heard. How many more false starts that brings, the list cannot know.")
    return " ".join(parts)


class StrictnessRow(QWidget):
    picked = Signal(int)  # the level, from 1

    def __init__(self, number: int, cases: Callable[[], list[dict]] = list) -> None:
        super().__init__()
        self.cases = cases
        self._stale = True
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.row = SliderRow("How strict it is", "", 1, len(LEVELS), number, lambda step: f"{step} of {len(LEVELS)}",
                             ends=("Hears me easily", "Strictest"))
        self.slider = self.row.slider
        self.slider.setAccessibleDescription("Further to the right it starts less often by mistake, and misses more of your calls")
        self.row.moved.connect(self._moved)
        column.addWidget(self.row)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.bars, self.numbers = [], []
        for line, (words, color) in enumerate((("False starts it stops", STOPS), ("Real calls it misses", MISSES))):
            bar, number_of = Bar(color), label("", "strong")
            grid.addWidget(label(words, "rowTitle"), line, 0)
            grid.addWidget(bar, line, 1, Qt.AlignVCenter)
            grid.addWidget(number_of, line, 2)
            self.bars.append(bar)
            self.numbers.append(number_of)
        self.counts = QWidget()
        inside = QVBoxLayout(self.counts)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(6)
        inside.addLayout(grid)
        self.beside = label("", "quiet", wrap=True)
        inside.addWidget(self.beside)
        column.addWidget(self.counts)
        self.rule, self.note = label("", "quiet", wrap=True), label("", "quiet", wrap=True)
        column.addWidget(self.rule)
        column.addWidget(self.note)

    @property
    def number(self) -> int:
        return self.slider.value()

    def _moved(self, number: int) -> None:
        self.picked.emit(number)
        self._count()

    def show_number(self, number: int) -> None:
        """The setting was changed elsewhere."""
        self.slider.setValue(number)

    def refresh(self) -> None:
        """The list changed."""
        self._stale = True
        if self.isVisible():
            self._count()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._stale:
            self._count()

    def _count(self) -> None:
        self._stale = False
        cases, number = self.cases(), self.number
        found = strictness.count(cases, number)
        self.rule.setText(rule(number))
        self.counts.setVisible(bool(cases))
        for bar, words, part, maybe, whole in zip(self.bars, self.numbers, (found.stopped, found.missed), (found.maybe_stopped, found.maybe_missed),
                                                  (found.wrong, found.real)):
            bar.set(part / whole if whole else 0.0, maybe / whole if whole else 0.0)
            words.setText(f"{between(part, maybe)} of {whole}")
        self.beside.setText(beside(cases, number))
        self.note.setText(warning(found) if cases else "What it does with your own calls is shown here once there are some in the list below.")
        self.note.setVisible(bool(self.note.text()))
