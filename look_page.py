"""The choice between the looks of the reply window, each with a small picture of the screen (Replies page)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ui_widgets import label
from window_looks import LOOKS, NOW, SENTENCE, SIGN

SCREEN = (1536, 864)  # the screen in the pictures; the windows in them are drawn to scale


class LookButton(QAbstractButton):
    """One look: its window to scale on a small screen, its name, and how much of the screen it covers."""

    def __init__(self, key: str, look) -> None:
        super().__init__()
        self.key, self.look = key, look
        wide, high = self._size()
        share = 100 * wide * high / (SCREEN[0] * SCREEN[1])
        self.share = f"{share:.0f}% of the screen" if share >= 1 else "Under 1%"
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(self.look.name)
        self.setAccessibleDescription(f"{self.look.note} {self.share}.")
        self.setMinimumWidth(110)

    def _size(self) -> tuple[int, int]:
        return self.look.size

    def _screen(self) -> QRectF:
        wide = self.width() - 16
        return QRectF(8, 8, wide, wide * SCREEN[1] / SCREEN[0])

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return round((width - 16) * SCREEN[1] / SCREEN[0]) + 8 + 50

    def sizeHint(self) -> QSize:
        return QSize(150, self.heightForWidth(150))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.setFixedHeight(self.heightForWidth(self.width()))

    def enterEvent(self, _event) -> None:
        self.update()

    def leaveEvent(self, _event) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        keys = bool(self.property("keys"))  # the keyboard is on it, see ui_widgets.KeyboardFocus
        p.setPen(QPen(QColor("#FFFFFF" if keys else "#3B82F6" if on else "#2A3140"), 2 if on or keys else 1))
        p.setBrush(QColor("#17233A" if on else "#1B212C" if self.underMouse() else "#141922"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        screen = self._screen()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#D9DFE7"))
        p.drawRoundedRect(screen, 3, 3)
        p.setBrush(QColor("#A9B4C2"))
        for row in range(7):  # the work behind it
            p.drawRect(QRectF(screen.x() + screen.width() * 0.08, screen.y() + screen.height() * (0.12 + row * 0.115), screen.width() * (0.84 if row % 3 else 0.55), 2))
        self._draw_window(p, screen, screen.width() / SCREEN[0])
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.setPen(QColor("#FFFFFF" if on else "#E8ECF4"))
        p.drawText(QRectF(6, screen.bottom() + 6, self.width() - 12, 20), Qt.AlignCenter, self.look.name)
        font.setPixelSize(13)
        font.setWeight(QFont.Normal)
        p.setFont(font)
        p.setPen(QColor("#A3AEC0"))
        p.drawText(QRectF(6, screen.bottom() + 25, self.width() - 12, 18), Qt.AlignCenter, self.share)
        p.end()

    def _draw_window(self, p: QPainter, screen: QRectF, scale: float) -> None:
        wide, high = (each * scale for each in self._size())
        window = QRectF(screen.x() + 9 * scale, screen.y() + 20 * scale, wide, high)
        p.setPen(QPen(QColor("#4FD8FF"), 1))
        p.setBrush(QColor("#04101A"))
        p.drawRoundedRect(window, high / 2 if self.look.small == SIGN else 1.5, high / 2 if self.look.small == SIGN else 1.5)
        self._draw_inside(p, window)

    def _draw_inside(self, p: QPainter, window: QRectF) -> None:
        """The wave and the lines of text, only to be told apart at this size."""
        p.setPen(Qt.NoPen)
        if self.look.small != "card":
            p.setBrush(QColor("#4FD8FF"))
            p.drawRect(QRectF(window.x() + 2.5, window.center().y() - 0.75, 3.5, 1.5))
        if self.look.small == SIGN:
            return
        if self.look.small == SENTENCE:
            lines, left, top = 2, 8, 1.6
        elif self.key == NOW:
            p.setBrush(QColor("#4FD8FF"))
            for bar in range(9):
                tall = window.height() * (0.05 + 0.03 * (4 - abs(bar - 4)))
                p.drawRect(QRectF(window.x() + window.width() * (0.14 + bar * 0.085), window.y() + window.height() * 0.26 - tall / 2, 1.4, tall))
            lines, left, top = 5, 3, window.height() * 0.48
        else:
            lines, left, top = 3, 3, window.height() * 0.34
        p.setBrush(QColor("#C9DDE6"))
        gap = (window.height() - top - 1) / lines
        for line in range(lines):
            p.drawRect(QRectF(window.x() + left, window.y() + top + line * gap, (window.width() - left - 3) * (0.6 if line == lines - 1 else 1), 1))


class LookPicker(QWidget):
    """All looks side by side, and in words what the chosen one does. `picked` gives its key."""

    picked = Signal(str)

    def __init__(self, current: str, looks: dict = LOOKS, first: str = NOW, button: type[LookButton] = LookButton) -> None:
        super().__init__()
        self._looks, self._first = looks, first
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        group = QButtonGroup(self)  # one of them, also with the arrow keys
        self.buttons: dict[str, LookButton] = {}
        for key, look in looks.items():
            made = self.buttons[key] = button(key, look)
            made.clicked.connect(lambda _on=False, key=key: self._pick(key))
            group.addButton(made)
            row.addWidget(made, 1, Qt.AlignTop)
        column.addLayout(row)
        self.note = label("", "quiet", wrap=True)
        column.addWidget(self.note)
        self.show_look(current)

    def _pick(self, key: str) -> None:
        self.show_look(key)
        self.picked.emit(key)

    def show_look(self, key: str) -> None:
        key = key if key in self._looks else self._first
        self.buttons[key].setChecked(True)
        self.note.setText(self._looks[key].note)
