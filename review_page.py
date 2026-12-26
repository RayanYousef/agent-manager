"""The settings of the review window and of the round sign (Replies page)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from look_page import LookButton, LookPicker
from review_window import DESK, LIST, LOOKS

MOST_MINUTES = 15


def minutes_in_words(minutes: int) -> str:
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


class ReviewLookButton(LookButton):
    """One look of the review window, to scale on a small screen."""

    def _size(self) -> tuple[int, int]:
        return self.look.size.width(), self.look.size.height()

    def _draw_window(self, p: QPainter, screen: QRectF, scale: float) -> None:
        wide, high = (each * scale for each in self._size())
        window = QRectF(screen.center().x() - wide / 2, screen.center().y() - high / 2, wide, high)
        p.setPen(QPen(QColor("#3F4D6B"), 1))
        p.setBrush(QColor("#11141C"))
        p.drawRoundedRect(window, 2.5, 2.5)
        p.setPen(Qt.NoPen)
        inside, foot = window.adjusted(3, 3, -3, -9), window.bottom() - 6
        if self.key == DESK:
            for at in range(3):  # requests, each with its questions
                card = QRectF(inside.x(), inside.y() + at * inside.height() / 3, inside.width() * 0.3, inside.height() / 3 - 2)
                p.setBrush(QColor("#2B3A5C" if at == 0 else "#1C2331"))
                p.drawRoundedRect(card, 1, 1)
                p.setBrush(QColor("#93A4C4"))
                for line in range(2):
                    p.drawRect(QRectF(card.x() + 3, card.y() + 3.5 + line * 3.5, card.width() - 6, 1))
            inside = inside.adjusted(inside.width() * 0.3 + 4, 0, 0, 0)
        if self.key in (DESK, LIST):
            rows = 5
            for at in range(rows):
                y = inside.y() + (at + 0.25) * inside.height() / rows
                p.setBrush(QColor("#C7D0E0"))
                p.drawRect(QRectF(inside.x(), y, inside.width() * 0.58, 1.3))
                p.setBrush(QColor("#22C55E" if at < 2 else "#2E3648"))
                p.drawRoundedRect(QRectF(inside.right() - inside.width() * 0.32, y - 2, inside.width() * 0.14, 4.5), 1, 1)
                p.setBrush(QColor("#2E3648"))
                p.drawRoundedRect(QRectF(inside.right() - inside.width() * 0.15, y - 2, inside.width() * 0.14, 4.5), 1, 1)
        else:
            p.setBrush(QColor("#C7D0E0"))
            p.drawRect(QRectF(inside.x() + 3, inside.center().y() - 9, inside.width() - 6, 1.6))
            p.drawRect(QRectF(inside.x() + 3, inside.center().y() - 5, inside.width() * 0.6, 1.6))
            for at, colour in enumerate(("#22C55E", "#2E3648")):
                p.setBrush(QColor(colour))
                p.drawRoundedRect(QRectF(inside.x() + 3 + at * inside.width() / 2, inside.center().y() + 2, inside.width() / 2 - 6, 8), 1.5, 1.5)
        p.setBrush(QColor("#3B82F6"))
        p.drawRoundedRect(QRectF(window.right() - wide * 0.24 - 3, foot, wide * 0.24, 4), 1, 1)


def look_picker(current: str) -> LookPicker:
    return LookPicker(current, LOOKS, DESK, ReviewLookButton)
