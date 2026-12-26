"""The small round sign: a number for what waits for the owner. A click opens what waits.

Amber with a mark: decisions wait. Dark and quiet: only news. With a tick and no number: nothing waits. It is always there, also
beside the other windows, until the owner hides it (right-click, or the settings): they decided that on 26 December 2026. It never
takes the keyboard, stands where the owner dragged it, and is only drawn when something in it changes.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from names import APP_NAME
from review_parts import draw_sign, several

SIZE, PAD = 44, 12  # the circle, and the room around it for its light and the small mark
EDGE = 20  # between the circle and the edge of the screen
TASKBAR = 48
NOWHERE = -100000


class AwaySign(QWidget):
    clicked = Signal()
    moved = Signal(int, int)  # the owner dropped it here
    hidden = Signal()  # the owner does not want to see it any more

    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setWindowTitle(f"{APP_NAME}: what waits for you")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(SIZE + 2 * PAD, SIZE + 2 * PAD)
        self.decisions = self.news = -1  # nothing was shown yet
        self.spot = (NOWHERE, NOWHERE)
        self._pressed: QPoint | None = None
        self._dragged = False
        self._font = QFont("Segoe UI")
        self._font.setWeight(QFont.Bold)
        QGuiApplication.instance().screenRemoved.connect(self._screens_changed)
        QGuiApplication.instance().primaryScreenChanged.connect(self._screens_changed)

    def show_count(self, decisions: int, news: int) -> None:
        if (decisions, news) != (self.decisions, self.news):
            self.decisions, self.news = decisions, news
            words = " and ".join(part for part in (f"{several(decisions, 'decision')} for you" if decisions else "", f"{news} new" if news else "") if part) or "Nothing waits for you"
            self.setToolTip(f"{words}\nClick to look, drag to move, right-click to hide")
            self.setAccessibleName(words)
            self.update()
        if not self.isVisible():
            self.move(self._place())
            self.show()

    def stay_on_top(self) -> None:
        """Above other windows that are always on top. It takes neither the front nor the keyboard."""
        if self._pressed is None and QApplication.activePopupWidget() is None:
            self.raise_()

    def _screens_changed(self, *_screen) -> None:
        if self.isVisible() and self._pressed is None:
            QTimer.singleShot(0, self, lambda: self.move(self._place()))  # when Windows has ended with it

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.addAction("Open", self.clicked.emit)
        menu.addAction("Hide this sign", self.hidden.emit)
        menu.addSeparator()
        menu.addAction("Back again: tray menu, or Replies").setEnabled(False)
        menu.popup(event.globalPos())
        menu.activateWindow()  # the owner clicked for it; without the keyboard a click elsewhere would not close it

    def _place(self) -> QPoint:
        """Where the owner dropped it, when that is on a screen; else the lower right corner."""
        middle = QPoint(*self.spot) + QPoint(self.width() // 2, self.height() // 2)
        if self.spot[0] != NOWHERE and (screen := QGuiApplication.screenAt(middle)) is not None and screen.availableGeometry().contains(middle):
            return QPoint(*self.spot)
        screen = QGuiApplication.primaryScreen()
        room = screen.availableGeometry()
        bar = TASKBAR if room == screen.geometry() else 0  # a taskbar that hides itself comes over the sign
        return QPoint(room.right() - EDGE - SIZE - PAD, room.bottom() - bar - EDGE - SIZE - PAD)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pressed, self._dragged = event.globalPosition().toPoint() - self.pos(), False

    def mouseMoveEvent(self, event) -> None:
        if self._pressed is None:
            return
        wanted = event.globalPosition().toPoint() - self._pressed
        if self._dragged or (wanted - self.pos()).manhattanLength() >= QApplication.startDragDistance():
            self._dragged = True
            self.move(wanted)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._pressed is None:
            return
        self._pressed = None
        if self._dragged:
            self.spot = (self.x(), self.y())
            self.moved.emit(*self.spot)
        else:
            self.clicked.emit()

    def enterEvent(self, _event) -> None:
        self.update()

    leaveEvent = enterEvent

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        middle, needs = QPointF(self.width() / 2, self.height() / 2), self.decisions > 0
        light = QRadialGradient(middle, SIZE / 2 + PAD)
        glow = QColor("#FFAA32") if needs else QColor(0, 0, 0)
        glow.setAlpha(110)
        light.setColorAt(0.6, glow)
        glow.setAlpha(0)
        light.setColorAt(1, glow)
        p.setPen(Qt.NoPen)
        p.setBrush(light)
        p.drawEllipse(middle, SIZE / 2 + PAD, SIZE / 2 + PAD)
        p.setBrush(QColor(("#FFB852" if self.underMouse() else "#FFAA32") if needs else ("#232B3B" if self.underMouse() else "#171B24")))
        p.setPen(QPen(QColor("#FFD28A" if needs else "#55658A"), 2 if needs else 1.4))
        p.drawEllipse(middle, SIZE / 2 - 1, SIZE / 2 - 1)
        count = self.decisions or self.news
        self._font.setPixelSize(17 if count < 100 else 14)
        p.setFont(self._font)
        p.setPen(QColor("#0E1016" if needs else "#E8ECF4"))
        if count > 0:
            p.drawText(QRectF(self.rect()), Qt.AlignCenter, str(count) if count < 1000 else "999")
        else:
            p.translate(middle)
            p.scale(1.7, 1.7)
            draw_sign(p, "yes", QPointF(0, 0), QColor("#8B96AD"))
        if needs:  # not only by its colour
            mark = QPointF(middle.x() + 16, middle.y() - 16)
            p.setPen(QPen(QColor("#FFAA32"), 1.5))
            p.setBrush(QColor("#0E1016"))
            p.drawEllipse(mark, 8, 8)
            self._font.setPixelSize(12)
            p.setFont(self._font)
            p.drawText(QRectF(mark.x() - 8, mark.y() - 8.5, 16, 16), Qt.AlignCenter, "!")
