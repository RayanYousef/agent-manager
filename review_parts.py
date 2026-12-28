"""The building blocks of the review window and of "While you were away": the frame, the buttons, and one point with its answer.

The look follows design/design-spec.md, section "Review window". Everything a program sends is shown as plain text.
"""
from __future__ import annotations

import ctypes
import re
from datetime import datetime
from html import escape
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPen, QScreen
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QLayout, QMenu, QSizeGrip, QSizePolicy, QTextEdit, QVBoxLayout, QWidget

from shiboken6 import isValid

import reviews
from assistant_board import Who
from directions import Text, follow_typing, on_button, right_to_left
from names import APP_NAME
from ui_widgets import FONT, MONO, app_tile

if TYPE_CHECKING:
    from review_ask import Asker, Asking

FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
RADIUS, SHADE = 14, 10  # the round corners, and the room around the panel for its shadow
EDGE = 16  # between a window and the edge of the screen
LINE = "#93C5FD"  # the edge of what the keyboard is on
LATER_SAYS = "Choose when it comes up again. Until then it waits quietly, with everything you marked."
ASIDE_SAYS = f"Puts it at the bottom of the list, without an answer. It stays there for {reviews.KEEP_DAYS} days with everything you marked, and you can still answer it."
DISMISS_SAYS = f"Only hides it, with everything this session asks. Nobody gets a message, and it is neither yes nor no. You can undo it for {reviews.UNDO_MS // 1000} seconds."
EXPLAIN_SAYS = "I do not understand this: explain it, and ask me again"
EXPLAIN_NOW = "Explains this here, right away. You can ask more. It answers nothing for you"
FROM_VOICE, FROM_REST = "From your voice, please check", "From “yes to the rest”"

SHEET = f"""
    QWidget {{ font-family: {FONT}; }}
    QLabel {{ background: transparent; }}
    QLabel#windowTitle {{ color: #F3F5F8; font-size: 13px; font-weight: 600; }}
    QLabel#windowPlace {{ color: #9CA7BC; font-size: 13px; }}
    QLabel#big {{ color: #F3F5F8; font-size: 18px; font-weight: 600; }}
    QLabel#head {{ color: #F3F5F8; font-size: 16px; font-weight: 600; }}
    QLabel#soft {{ color: #9CA7BC; font-size: 13px; }}
    QLabel#small {{ color: #8B96AD; font-size: 12px; }}
    QLabel#name {{ color: #F3F5F8; font-size: 13px; font-weight: 600; }}
    QLabel#clock {{ color: #8B96AD; font-family: {MONO}; font-size: 12px; }}
    QLabel#caption {{ color: #8B96AD; font-size: 11.5px; font-weight: 600; letter-spacing: 0.7px; }}
    QLabel#captionNeeds {{ color: #FCD34D; font-size: 11.5px; font-weight: 600; letter-spacing: 0.7px; }}
    QLabel#number {{ color: #8B96AD; font-family: {MONO}; font-size: 12px; }}
    QLabel#point {{ color: #F3F5F8; font-size: 14.5px; }}
    QLabel#pointBig {{ color: #F3F5F8; font-size: 19px; font-weight: 600; }}
    QLabel#body {{ color: #E8ECF4; font-size: 14px; }}
    QLabel#blockHead {{ color: #F3F5F8; font-size: 15px; font-weight: 600; }}
    QLabel#cellHead {{ color: #9CA7BC; font-size: 11.5px; font-weight: 600; background: #141822; padding: 7px 11px; }}
    QLabel#cell {{ color: #E8ECF4; font-size: 13.5px; padding: 7px 11px; border-top: 1px solid #222836; }}
    QLabel#warn {{ color: #FCD34D; font-size: 13px; }}
    QLabel#warnHead {{ color: #FCD34D; font-size: 13px; font-weight: 600; }}
    QLabel#okHead {{ color: #4ADE80; font-size: 13.5px; font-weight: 600; }}
    QLabel#ok {{ color: #BBF7D0; font-size: 13px; }}
    QLabel#outline {{ color: #9CA7BC; font-size: 12.5px; }}
    QLabel#outlineNow {{ color: #FFFFFF; font-size: 12.5px; font-weight: 600; }}
    QLabel#chip {{ background: #1E2433; border: 1px solid #2E3648; border-radius: 6px; color: #9CA7BC; font-size: 12px; padding: 1px 7px; }}
    QLabel#chipBlue {{ background: #1B2B45; border: 1px solid #355C96; border-radius: 6px; color: #93C5FD; font-size: 11.5px; font-weight: 600; padding: 1px 7px; }}
    QLabel#chipWarn {{ background: #261E11; border: 1px solid #6B4B18; border-radius: 6px; color: #FCD34D; font-size: 12px; font-weight: 500; padding: 1px 7px; }}
    QLabel#chipOk {{ background: #12261E; border: 1px solid #1F4A35; border-radius: 6px; color: #4ADE80; font-size: 12px; font-weight: 600; padding: 1px 7px; }}
    QLabel#chipBad {{ background: #261418; border: 1px solid #7F242C; border-radius: 6px; color: #FCA5A5; font-size: 12px; font-weight: 600; padding: 1px 7px; }}
    QFrame#card, QFrame#step {{ background: #171B24; border: 1px solid #262D3D; border-radius: 12px; }}
    QFrame#table {{ background: #11141B; border: 1px solid #222836; border-radius: 9px; }}
    QFrame#warnBox {{ background: #261E11; border: 1px solid #6B4B18; border-radius: 9px; }}
    QFrame#okBox {{ background: #12261E; border: 1px solid #1F4A35; border-radius: 9px; }}
    QFrame#noteBox {{ background: #171B24; border: 1px solid #2E3648; border-radius: 9px; }}
    QFrame#line {{ background: #222836; border: none; min-height: 1px; max-height: 1px; }}
    QTextEdit {{ background: #11141B; border: 1px solid #2E3648; border-radius: 8px; padding: 5px 8px; color: #F3F5F8; font-size: 14px;
                 selection-background-color: #2563EB; }}
    QTextEdit:focus {{ border: 1px solid #3B82F6; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 0; }}
    QScrollBar::handle:vertical {{ background: #3A445A; border-radius: 4px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: #56627E; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
    QToolTip {{ background: #1B202C; color: #F3F5F8; border: 1px solid #38435B; padding: 4px 6px; }}
    QFrame#switch {{ background: #11141B; border: 1px solid #2E3648; border-radius: 10px; }}
"""


def sheet(scale: float) -> str:
    """The style sheet with larger letters, for a part of a window in full size."""
    return re.sub(r"font-size: ([\d.]+)px", lambda found: f"font-size: {float(found[1]) * scale:.1f}px", SHEET)


def clock(at: int) -> str:
    """The time of today, or the day before it."""
    when = datetime.fromtimestamp(at / 1000)
    return f"{when:%H:%M}" if when.date() == datetime.now().date() else f"{when.day} {when:%b %H:%M}"


def day_of(at: int) -> str:
    when = datetime.fromtimestamp(at / 1000)
    return f"{when.day} {when:%B}"


def ended_words(request: dict) -> tuple[str, str]:
    """How a request stands that does not wait now, for its small label, and the look of that."""
    if request["state"] == reviews.DISMISSED:
        return "Dismissed", "chip"
    if request["state"] == reviews.WAITING:
        return ("Later", "chipBlue") if request.get("later") else ("Read" if request.get("read") else "Set aside", "chip")
    if request.get("declined"):
        return "Not answered", "chip"
    return {reviews.SENT: ("Sent", "chipOk"), reviews.EXPIRED: ("Expired", "chipWarn")}.get(request["state"], ("Taken back", "chip"))


def again_words(later: dict) -> str:
    """When something left for later comes up again."""
    when, now = datetime.fromtimestamp(later["at"] / 1000), datetime.now()
    day = "" if when.date() == now.date() else "tomorrow " if (when.date() - now.date()).days == 1 else f"on {when.day} {when:%B} "
    return f"when you are back, after {day}{when:%H:%M}" if later["back"] else f"{day}at {when:%H:%M}"


def later_menu(parent: QWidget, pick: Callable[[str], None]) -> QMenu:
    """When it comes up again, to choose."""
    menu = QMenu(parent)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    names = {reviews.BACK: "When I am back, after 1 hour at the earliest", reviews.HOUR: "In 1 hour", reviews.EVENING: "This evening", reviews.TOMORROW: "Tomorrow"}
    for key, when in reviews.later_times(datetime.now()).items():
        menu.addAction(names[key] if key == reviews.BACK else f"{names[key]}, {when:%H:%M}", lambda key=key: pick(key))
    return menu


def tip(words: str) -> str:
    """A text for a tooltip: in several lines, and never read as HTML."""
    return f"<p style='white-space:pre-wrap'>{escape(words)}</p>"


def several(count: int, one: str) -> str:
    return f"{count} {one if count == 1 else one + 's'}"


def text(words: str, name: str, left: bool = False, select: bool = False, wrap: bool = True) -> Text:
    made = Text(words, left)
    made.setObjectName(name)
    made.setWordWrap(wrap)
    if select:
        made.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return made


def named(name: str, words: str) -> str:
    """"Why: ..." in one line, or below each other when the words run the other way: each paragraph has its own direction."""
    return f"{name}:\n{words}" if right_to_left(words) else f"{name}: {words}"


def line() -> QFrame:
    made = QFrame()
    made.setObjectName("line")
    return made


def empty(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if (widget := item.widget()) is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            empty(item.layout())
            item.layout().deleteLater()


# ---- the buttons, drawn in code: a list of 140 points has 420 of them, and a style sheet is slow for that many ----

PLAIN = ("#202634", "#2E3648", "#E8ECF4")
GHOST = (None, "#2E3648", "#9CA7BC")
GREEN = ("#12261E", "#22C55E", "#4ADE80")
RED = ("#261418", "#EF4444", "#FCA5A5")
BLUE = ("#162338", "#3B82F6", "#DBEAFE")
AMBER = ("#FFAA32", "#FFD28A", "#0E1016")
SEND = ("#2563EB", "#3B82F6", "#FFFFFF")
OFF = ("#1E2A3F", "#1E2A3F", "#7F8BA3")
LINK = (None, None, "#8FB4F5")
VIOLET = ("#231B38", "#8B5CF6", "#DDD6FE")  # "Explain": the owner asks back


class Pill(QAbstractButton):
    """A button with a small sign, its words, and the key that does the same. `opens`: a menu, so an arrow stands behind the words."""

    def __init__(self, words: str, look: tuple = PLAIN, sign: str = "", key: str = "", high: int = 32, size: float = 13, keyboard: bool = False, opens: bool = False) -> None:
        super().__init__()
        self.opens = opens
        self.look, self.sign, self.key, self.high = look, sign, key, high
        self._font, self._small = QFont("Segoe UI"), QFont("Cascadia Mono")
        self._font.setPixelSize(round(size))
        self._font.setWeight(QFont.DemiBold)
        self._small.setPixelSize(11)
        self.setText(words)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus if keyboard else Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set(self, words: str | None = None, look: tuple | None = None, on: bool | None = None) -> None:
        if words is not None and words != self.text():
            self.setText(words)
            self.updateGeometry()
        if look is not None and look != self.look:
            self.look = look
            self.update()
        if on is not None:
            self.setEnabled(on)

    def _wide(self) -> tuple[int, int, int]:
        """The sign, the words, the key: how much room each of them takes."""
        return (18 if self.sign else 0, QFontMetrics(self._font).horizontalAdvance(on_button(self.text())),
                QFontMetrics(self._small).horizontalAdvance(self.key) + 17 if self.key else 0)

    def sizeHint(self) -> QSize:
        return QSize(sum(self._wide()) + (16 if self.opens else 0) + (12 if self.look == LINK else 24), self.high)

    minimumSizeHint = sizeHint

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            if not event.isAutoRepeat():  # held down it is still one press
                self.click()  # else the window would take Enter for something else
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        """Only the Tab key brings the keyboard here. Qt also hands it on when the window opens or another button is hidden."""
        if event.reason() not in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self.window().setFocus(Qt.OtherFocusReason)
        super().focusInEvent(event)

    def enterEvent(self, _event) -> None:
        self.update()

    def leaveEvent(self, _event) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fill, edge, words = OFF if not self.isEnabled() and self.look in (SEND, AMBER) else self.look
        place = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        over = self.underMouse() and self.isEnabled()
        if not self.isEnabled() and self.look not in (SEND, AMBER):
            p.setOpacity(0.55)
        if fill is not None or over:
            colour = QColor(fill or "#1D2230")
            p.setBrush(colour.lighter(118) if over and fill else colour)
        else:
            p.setBrush(Qt.NoBrush)
        keys = self.hasFocus()
        p.setPen(QPen(QColor(LINE if keys else edge), 1.5 if keys else 1) if edge or keys else Qt.NoPen)
        p.drawRoundedRect(place, 9, 9)
        sign, wide, _key = self._wide()
        x, middle = (self.width() - sum(self._wide()) - (16 if self.opens else 0)) / 2, self.height() / 2
        colour = QColor(words)
        if self.sign:
            draw_sign(p, self.sign, QPointF(x + 6, middle), colour)
        if self.opens:
            draw_sign(p, "down", QPointF(x + sign + wide + 11, middle + 1), colour)
        p.setPen(colour)
        p.setFont(self._font)
        p.drawText(QRectF(x + sign, 0, wide + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, on_button(self.text()))
        if self.key:
            p.setFont(self._small)
            room = QRectF(x + sign + wide + 8, middle - 8, self._wide()[2] - 8, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 75))
            p.drawRoundedRect(room, 4, 4)
            colour.setAlpha(190)
            p.setPen(colour)
            p.drawText(room, Qt.AlignCenter, self.key)


def draw_sign(p: QPainter, sign: str, at: QPointF, colour: QColor) -> None:
    """The small signs: yes, no, words, warning, open, next, back, down, dot, ask, folder, good, bad, larger, smaller, play, pause, again."""
    p.save()
    p.translate(at)
    pen = QPen(colour, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    line_to = lambda *points: p.drawPolyline([QPointF(*point) for point in points])
    if sign == "yes":
        line_to((-4, 0.3), (-1.3, 3), (4, -3))
    elif sign == "no":
        line_to((-3, -3), (3, 3))
        line_to((-3, 3), (3, -3))
    elif sign == "words":
        line_to((-4.5, -4), (4.5, -4), (4.5, 2), (-1, 2), (-3.4, 4.4), (-3.4, 2), (-4.5, 2), (-4.5, -4))
    elif sign == "warning":
        line_to((0, -4.6), (5, 4), (-5, 4), (0, -4.6))
        line_to((0, -1.2), (0, 1.2))
        p.drawPoint(QPointF(0, 2.7))
    elif sign == "open":
        line_to((-1, -3.5), (-4, -3.5), (-4, 4), (3.5, 4), (3.5, 1))
        line_to((0.5, -0.2), (4.5, -4.2))
        line_to((1.6, -4.4), (4.6, -4.4), (4.6, -1.4))
    elif sign == "next":
        line_to((-1.8, -3.6), (1.8, 0), (-1.8, 3.6))
    elif sign == "back":
        line_to((1.8, -3.6), (-1.8, 0), (1.8, 3.6))
    elif sign == "down":
        line_to((-3.6, -1.8), (0, 1.8), (3.6, -1.8))
    elif sign == "folder":
        line_to((-5, -3.6), (-1.6, -3.6), (-0.4, -2), (5, -2), (5, 3.8), (-5, 3.8), (-5, -3.6))
    elif sign == "ask":
        line_to((-2.6, -2.4), (-1.6, -4.2), (0.6, -4.6), (2.5, -3.2), (2.3, -1.2), (0, 0.4), (0, 1.6))
        p.drawPoint(QPointF(0, 4.4))
    elif sign in ("good", "bad"):  # a thumb, up or down
        p.scale(1.15, 1.15 if sign == "good" else -1.15)
        line_to((-4.4, -0.6), (-4.4, 4.2), (-2.4, 4.2), (-2.4, -0.6), (-4.4, -0.6))
        line_to((-2.4, -0.6), (-0.2, -4.4), (1.2, -3.8), (0.7, -1.2), (4.4, -1.2), (3.6, 4.2), (-2.4, 4.2))
    elif sign == "larger":  # the corners of a frame, pointing outwards
        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            line_to((4.6 * x, 1.6 * y), (4.6 * x, 4.6 * y), (1.6 * x, 4.6 * y))
    elif sign == "smaller":  # and inwards
        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            line_to((4.8 * x, 1.6 * y), (1.6 * x, 1.6 * y), (1.6 * x, 4.8 * y))
    elif sign == "play":
        p.setBrush(colour)
        line_to((-2.6, -3.8), (3.6, 0), (-2.6, 3.8), (-2.6, -3.8))
    elif sign == "pause":
        line_to((-2, -3.4), (-2, 3.4))
        line_to((2, -3.4), (2, 3.4))
    elif sign == "again":  # most of a circle, with the head of an arrow
        p.drawArc(QRectF(-4.2, -4.2, 8.4, 8.4), 60 * 16, 300 * 16)
        line_to((-1, -6.2), (2.1, -3.7), (-1, -1.4))
    elif sign == "dot":
        p.setPen(Qt.NoPen)
        p.setBrush(colour)
        p.drawEllipse(QPointF(0, 0), 2.6, 2.6)
    p.restore()


class WhoLine(QWidget):
    """Who asks, in one line that is cut when there is no room: the workspace, and the session in it. `part`: only one of the two."""

    PLACE, NAME, QUIET = "#93C5FD", "#F3F5F8", "#6F7B91"

    def __init__(self, who: Who = Who("", ""), size: float = 13, part: str = "") -> None:
        super().__init__()
        self.who, self._part = who, part
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(round(size))
        self._font.setWeight(QFont.DemiBold)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(QFontMetrics(self._font).height() + 4)
        self.set(who)

    def set(self, who: Who) -> None:
        self.who = who
        told = f"Workspace: {who.place}\nSession: {who.name}" if who.place else who.name
        self.setToolTip(tip(told + (f"\nAsked by {who.by} for this session" if who.by else "")))
        self.setAccessibleName(told.replace("\n", ", "))
        self.updateGeometry()
        self.update()

    @property
    def _parts(self) -> tuple[str, str]:
        flat = lambda words: " ".join(words.split())
        return "" if self._part == "name" else flat(self.who.place), "" if self._part == "place" else flat(self.who.name)

    def sizeHint(self) -> QSize:
        wide = QFontMetrics(self._font).horizontalAdvance
        place, name = self._parts
        return QSize((20 + wide(place) + 4 if place else 0) + (18 if place and name else 0) + (wide(name) + 4 if name else 0), self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(60, self.height())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._font)
        metrics, (place, name), x, high = QFontMetrics(self._font), self._parts, 0, self.height()

        def write(words: str, colour: str, room: int) -> int:
            shown = on_button(metrics.elidedText(words, Qt.ElideRight, max(0, room)))
            p.setPen(QColor(colour))
            p.drawText(QRectF(x, 0, max(0, room) + 2, high), Qt.AlignVCenter | Qt.AlignLeft | Qt.AlignAbsolute, shown)
            return min(max(0, room), metrics.horizontalAdvance(shown)) + 2

        if place:
            draw_sign(p, "folder", QPointF(7, high / 2), QColor(self.PLACE))
            x = 20
            left = self.width() - x - (18 if name else 0)
            # The session has the most room; the workspace gives way only as far as both do not fit.
            x += write(place, self.PLACE, max(left - metrics.horizontalAdvance(name) - 6, round(left * 0.4)) if name else left)
            if name:
                draw_sign(p, "next", QPointF(x + 8, high / 2 + 1), QColor(self.QUIET))
                x += 18
        if name:
            write(name, self.NAME, self.width() - x - 2)


class Mark(QWidget):
    """The small round mark of a point: open, yes, no, answered in words, the owner asks back, or changed."""

    LOOKS = {"": ("#11141B", "#3A4358", ""), "yes": ("#12261E", "#22C55E", "yes"), "no": ("#261418", "#EF4444", "no"),
             "words": ("#162338", "#3B82F6", "dot"), "ask": ("#231B38", "#A78BFA", "ask"), "warning": ("#261E11", "#F59E0B", "warning")}

    def __init__(self, size: int = 18) -> None:
        super().__init__()
        self.state = ""
        self.setFixedSize(size, size)

    def set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fill, edge, sign = self.LOOKS[self.state]
        p.setPen(QPen(QColor(edge), 1))
        p.setBrush(QColor(fill))
        p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        if sign:
            p.translate(self.width() / 2, self.height() / 2)
            p.scale(self.width() / 23, self.height() / 23)
            draw_sign(p, sign, QPointF(0, 0), QColor(edge))


def mark_of(request: dict, item: dict) -> str:
    """How a point stands, for its mark."""
    draft = request["answers"].get(item["id"], {})
    answer = draft.get("answer", "")
    if item.get("was") and not reviews.answer_of(request, item):
        return "warning"
    if mark := reviews.mark_in(item, answer):
        return "ask" if mark == reviews.ASK else "words" if reviews.answer_of(request, item) else ""
    if item["kind"] == reviews.YES_NO:
        return answer
    return "words" if answer or (item["kind"] == reviews.STEP and draft.get("details")) else ""


# ---- a box to write in ----

class Box(QTextEdit):
    """A small text box that grows with its text. `written` follows the typing; Enter goes on, Shift+Enter begins a new line."""

    written = Signal(str)
    done = Signal()  # Enter
    left = Signal()  # Escape

    def __init__(self, words: str, hint: str, name: str, highest: int = 200) -> None:
        super().__init__()
        self._highest = highest
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setPlaceholderText(hint)
        self.setAccessibleName(name)
        self.setPlainText(words)
        follow_typing(self)
        self._told = words
        self.textChanged.connect(self._tell)
        self.document().documentLayout().documentSizeChanged.connect(lambda _size: self._grow())
        self._grow()

    def _tell(self) -> None:
        words = self.toPlainText()
        if words != self._told:  # a new direction of a paragraph is no new text
            self._told = words
            self.written.emit(words)

    def _grow(self) -> None:
        high = min(self._highest, max(38, round(self.document().size().height()) + 14))
        if self.height() != high or self.minimumHeight() != high:
            self.setFixedHeight(high)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if high == self._highest else Qt.ScrollBarAlwaysOff)

    def put(self, words: str) -> None:
        """A text from elsewhere, such as from the owner's voice. What is being typed here is left alone."""
        if words != self.toPlainText() and not self.hasFocus():
            self.start(words)

    def start(self, words: str) -> None:
        """The text of something else: whatever stood here belongs to what was open before."""
        self._told = words
        self.setPlainText(words)

    def keyPressEvent(self, event) -> None:
        enter = event.key() in (Qt.Key_Return, Qt.Key_Enter)
        if event.key() in (Qt.Key_Escape, Qt.Key_F11) and event.isAutoRepeat():
            return  # held down it is one press
        if enter and event.modifiers() & Qt.ControlModifier or event.key() == Qt.Key_F11 or (event.key() == Qt.Key_Escape and getattr(self.window(), "full", False)):
            event.ignore()  # Send, or another size of the window: the typing goes on after that
        elif enter and event.modifiers() & Qt.ShiftModifier:
            self.textCursor().insertBlock()
            self.ensureCursorVisible()
        elif enter:
            self.done.emit()
        elif event.key() == Qt.Key_Escape:
            self.window().setFocus(Qt.OtherFocusReason)  # so its keys work again
            self.left.emit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if isinstance(frame := self.window(), Frame):
            frame.left_box = self if event.reason() == Qt.MouseFocusReason else None

    def wheelEvent(self, event) -> None:
        if self.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff:
            event.ignore()  # the list behind it scrolls
        else:
            super().wheelEvent(event)


# ---- one of several options ----

class OptionButton(QAbstractButton):
    """An option in full width: its number, its name, a note below, and whether the program suggests it."""

    def __init__(self, number: int | str, option: dict, suggested: bool) -> None:
        """`number`: its number, or the letter for "Other"."""
        super().__init__()
        self.option, self.number, self.suggested = option, number, suggested
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(option["label"])
        self.setAccessibleDescription(option.get("note", ""))
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        row = QHBoxLayout(self)
        row.setContentsMargins(42, 8, 11, 8)
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(1)
        for part, name in ((option["label"], "name"), (option.get("note", ""), "small")):
            if part:
                made = text(part, name)
                made.setAttribute(Qt.WA_TransparentForMouseEvents)
                words.addWidget(made)
        row.addLayout(words, 1)
        if suggested:
            tag = text("Suggested", "chipBlue", wrap=False)
            tag.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(tag, 0, Qt.AlignTop)
        self._font = QFont("Cascadia Mono" if isinstance(number, int) else "Segoe UI")  # there an O looks like a zero
        self._font.setPixelSize(11)

    def nextCheckState(self) -> None:
        """What is chosen is decided by the store, not by the click."""

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return max(38, self.layout().totalHeightForWidth(width))

    def sizeHint(self) -> QSize:
        return QSize(200, self.heightForWidth(max(200, self.width())))

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 38)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.height() != (high := self.heightForWidth(self.width())):
            self.setFixedHeight(high)

    def enterEvent(self, _event) -> None:
        self.update()

    def leaveEvent(self, _event) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(QPen(QColor("#3B82F6" if on else "#2E3648"), 1.4 if on else 1))
        p.setBrush(QColor("#162338" if on else "#1D2230" if self.underMouse() and self.isEnabled() else "#11141B"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 9, 9)
        key = QRectF(11, 10, 20, 18)
        p.setPen(QPen(QColor("#3B82F6" if on else "#2E3648"), 1))
        p.setBrush(QColor("#2563EB" if on else "#1E2433"))
        p.drawRoundedRect(key, 5, 5)
        p.setPen(QColor("#FFFFFF" if on else "#9CA7BC"))
        p.setFont(self._font)
        p.drawText(key, Qt.AlignCenter, str(self.number))


# ---- one point ----

class Point(QFrame):
    """One point with its answer. The window tells it the newest state with `show_state`; it only reports what the owner does."""

    answered = Signal(str, str, bool)  # item, answer, with the keyboard
    wrote = Signal(str, str)  # item, the answer in words
    detailed = Signal(str, str)
    picked = Signal(str)  # a click on it: it is the point the keys work on
    went_on = Signal(str)  # Enter in one of its boxes
    writing = Signal()  # a box opened for the owner to write in

    def __init__(self, request: dict, item: dict, number: int, parent: QWidget | None = None, scale: float = 1) -> None:
        super().__init__(parent)
        self.item, self.number, self.scale = item, number, scale  # `scale`: how much larger the letters are
        self.draft: dict | None = None
        self.locked = False
        self.now = False
        self.open_details = False
        self.open_again = False  # it was changed, and has no new answer yet
        self.mark = Mark(round(18 * scale))
        self.buttons: dict[str, Pill | OptionButton] = {}  # by the answer they give
        self.box: Box | None = None  # details
        self.answer_box: Box | None = None
        self.asker: Asker | None = None  # set by the window: a helper can answer questions about it here
        self.asking: Asking | None = None
        self._asked: tuple = ()  # the questions as they were drawn
        self.more = QVBoxLayout()  # where the box for details goes
        self.more.setContentsMargins(0, 0, 0, 0)
        self.below = QVBoxLayout()  # the questions to the helper: the whole width, also below the buttons
        self.below.setContentsMargins(0, 0, 0, 0)
        self.details_button = self._pill(self._details_words, GHOST, "words", high=self.high)
        self.details_button.clicked.connect(lambda _on=False: self.toggle_details())
        self.quiet = [self.details_button] if item["kind"] != reviews.TEXT else []  # the buttons beside the answers
        if reviews.has_buttons(item):
            ask = self.buttons[reviews.ASK] = self._pill("Explain", GHOST, "ask", high=self.high)
            ask.setToolTip(EXPLAIN_SAYS)
            ask.clicked.connect(lambda _on=False: self.choose(reviews.ASK))
            self.quiet.insert(0, ask)
        self.chip = text("", "chip", wrap=False)
        self._build()
        self.show_state(request)

    high = 27  # of the quiet buttons
    text_name = "point"

    def _build(self) -> None:
        raise NotImplementedError

    @property
    def _details_words(self) -> str:
        return "Comment" if self.item["kind"] == reviews.STEP else "Details"

    # ---- its parts ----

    def _pill(self, words: str, look: tuple, sign: str = "", key: str = "", high: int = 32, size: float = 13) -> Pill:
        return Pill(words, look, sign, key, round(high * self.scale), size * self.scale)

    def _was(self) -> QFrame | None:
        """What a program changed: the old text, and the answer that no longer counts."""
        was = self.item.get("was")
        if not was:
            return None
        made = QFrame()
        made.setObjectName("warnBox")
        column = QVBoxLayout(made)
        column.setContentsMargins(11, 8, 11, 8)
        column.setSpacing(3)
        column.addWidget(text("This point was changed. Please answer again." if reviews.counts(self.item) else "This step was changed.", "warnHead"))
        if " ".join(was["text"].split()) != " ".join(self.item["text"].split()):
            column.addWidget(text(named("Before", was["text"]), "warn"))
        else:
            column.addWidget(text("The answers to choose from, or what stands beside them, are new.", "warn"))
        column.addWidget(text(named("Your earlier answer", was["answer"] or "none"), "warn"))
        return made

    def _yes_no(self, high: int) -> list[Pill]:
        for answer, words, sign in (("yes", "Yes", "yes"), ("no", "No", "no"), (reviews.OTHER, "Other", "")):
            made = self.buttons[answer] = self._pill(words, PLAIN, sign, words[0], high, 13 if high < 40 else 15)
            made.clicked.connect(lambda _on=False, answer=answer: self.choose(answer))
        self.buttons[reviews.OTHER].setToolTip("Neither yes nor no: say it in your own words")
        return [self.buttons[answer] for answer in ("yes", "no", reviews.OTHER)]

    def _options(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(6)
        other = {"id": reviews.OTHER, "label": "Other", "note": "None of these: say it in your own words"}
        for number, option in [*enumerate(self.item["options"], 1), ("O", other)]:
            made = self.buttons[option["id"]] = OptionButton(number, option, option["id"] == self.item.get("suggested"))
            made.clicked.connect(lambda _on=False, answer=option["id"]: self.choose(answer))
            column.addWidget(made)
        return column

    def _writing(self) -> Box:
        self.answer_box = Box("", self.item.get("hint") or "Write your answer", self.item["text"])
        self.answer_box.written.connect(lambda words: self.wrote.emit(self.item["id"], words))
        self.answer_box.done.connect(lambda: self.went_on.emit(self.item["id"]))
        self.answer_box.selectionChanged.connect(lambda: self.picked.emit(self.item["id"]))
        return self.answer_box

    def _reason(self) -> Text | None:
        return text(named("Why", self.item["why"]), "small") if self.item.get("why") else None

    # ---- what the owner does ----

    def choose(self, answer: str, keyboard: bool = False) -> None:
        """The same answer again takes it back. "Explain" is no answer while a helper can explain it here."""
        if self.locked:
            return
        self.picked.emit(self.item["id"])
        if answer == reviews.ASK and self.asker is not None and self.asker.can() and (self.draft or {}).get("answer") != reviews.ASK:
            self._explain()
            return
        given = "" if self.draft and self.draft.get("answer") == answer else answer
        self.answered.emit(self.item["id"], given, keyboard)  # this point may be gone after that: a program can have changed it

    def _explain(self) -> None:
        """The first time it asks at once. After that it puts the questions away, or shows them again."""
        if self.asking is None:
            self.asker.ask("item", self.item["id"], "")
        else:
            self.asking.setVisible(self.asking.isHidden())
        if self.asking is not None and not self.asking.isHidden():
            self.asking.box.setFocus(Qt.OtherFocusReason)
            self.writing.emit()

    def show_questions(self, request: dict) -> None:
        """The questions to the helper about this point."""
        if self.asker is None:
            return
        now = (request["questions"], self.asker.can())
        if self._asked and now[0] is self._asked[0] and now[1] == self._asked[1]:
            return
        if reviews.ASK in self.buttons and (not self._asked or now[1] != self._asked[1]):
            self.buttons[reviews.ASK].setToolTip(EXPLAIN_NOW if now[1] else EXPLAIN_SAYS)
        self._asked = now
        questions = reviews.asked_about(request, "item", self.item["id"])
        if self.asking is None and questions:
            from review_ask import Asking  # it is made of the parts in this file
            self.asking = Asking(self.asker, "item", self.item["id"], self.item["text"], self.scale)
            self.below.addWidget(self.asking)
            self.asking.show()
            self.asking.box.left.connect(lambda: self.picked.emit(self.item["id"]))
        if self.asking is not None:
            self.asking.show_state(questions)

    def writes_after(self, answer: str) -> bool:
        """After this answer there is a box to write in (what is right instead?), so the window does not go on by itself."""
        return bool(reviews.mark_in(self.item, answer)) or (self.item["kind"] == reviews.YES_NO and answer == "no")

    def choose_number(self, number: int) -> bool:
        if self.item["kind"] != reviews.CHOICE or not 1 <= number <= len(self.item["options"]):
            return False
        self.choose(self.item["options"][number - 1]["id"], keyboard=True)
        return True

    def toggle_details(self) -> None:
        self.picked.emit(self.item["id"])
        if self.box is not None and self.box.isVisible() and not self.box.toPlainText().strip():
            self._drop_box()
        else:
            self.show_details(focus=True)

    def show_details(self, focus: bool = False) -> None:
        """The box is made only when it is needed."""
        if self.locked and not (self.draft or {}).get("details"):
            return
        self.open_details = True
        if self.box is None:
            words = (self.draft or {}).get("details", "")
            self.box = Box(words, self._details_hint(), f"{self._details_words}: {self.item['text']}")
            self.box.written.connect(lambda words: self.detailed.emit(self.item["id"], words))
            self.box.done.connect(self._details_done)
            self.box.left.connect(lambda: None if self.box is None or self.box.toPlainText().strip() else self._drop_box())
            self.more.addWidget(self.box)
            self.box.show()  # Qt would do it a moment later, and what is hidden does not get the keyboard
        self.box.setPlaceholderText(self._details_hint())
        if focus:
            self.box.setFocus(Qt.OtherFocusReason)
            self.writing.emit()

    def _details_hint(self) -> str:
        if mark := reviews.mark_in(self.item, (self.draft or {}).get("answer", "")):
            return "What is your answer? Type it or say it. Enter goes on." if mark == reviews.OTHER else "What is not clear? You can leave it empty. Enter goes on."
        if self.item["kind"] == reviews.YES_NO and (self.draft or {}).get("answer") == "no":
            return "What is right? You can leave it empty. Enter goes on."
        return "What should be different in this step?" if self.item["kind"] == reviews.STEP else "Add something to your answer. Enter goes on."

    def _details_done(self) -> None:
        if self.box is not None:
            self.box.clearFocus()
            if not self.box.toPlainText().strip():
                self._drop_box()
        self.went_on.emit(self.item["id"])

    def _drop_box(self) -> None:
        self.open_details = False
        box, self.box = self.box, None
        if box is not None:
            box.hide()
            self.more.removeWidget(box)
            box.deleteLater()

    def begin_writing(self) -> bool:
        """The cursor goes into the box for the answer, when there is one."""
        if self.answer_box is None or self.locked:
            return False
        self.answer_box.setFocus(Qt.OtherFocusReason)
        return True

    # ---- the newest state ----

    def show_state(self, request: dict) -> None:
        self.show_questions(request)
        draft, locked = request["answers"].get(self.item["id"], {}), request["state"] != reviews.WAITING
        if draft == self.draft and locked == self.locked:
            return
        self.draft, self.locked = dict(draft), locked
        self.open_again = bool(self.item.get("was")) and not reviews.answer_of(request, self.item)
        answer, details = draft.get("answer", ""), draft.get("details", "")
        self.mark.set(mark_of(request, self.item))
        for key, made in self.buttons.items():
            on = key == answer
            if isinstance(made, Pill):
                made.set(look={"yes": GREEN, "no": RED, reviews.ASK: VIOLET}.get(key, BLUE) if on else GHOST if key == reviews.ASK else PLAIN, on=not locked)
                made.setAccessibleDescription("chosen" if on else "")
            else:
                made.setChecked(on)
                made.setEnabled(not locked)
        if self.answer_box is not None:
            self.answer_box.put(answer)
            self.answer_box.setReadOnly(locked)
        by = {reviews.VOICE: FROM_VOICE, reviews.REST: FROM_REST}.get(draft.get("by", ""), "") if answer or details else ""
        self.chip.setVisible(bool(by))
        if by and by != self.chip.text():
            self.chip.setText(by)
            self.chip.setObjectName("chipWarn" if by == FROM_VOICE else "chip")
            self.chip.style().unpolish(self.chip)
            self.chip.style().polish(self.chip)
        self.details_button.set(look=BLUE if details else GHOST, on=not locked)
        if details and self.box is None:
            self.show_details()
        if self.box is not None:
            self.box.setPlaceholderText(self._details_hint())
            self.box.put(details)
            self.box.setReadOnly(locked)
            if not details and not self.open_details:
                self._drop_box()

    def set_now(self, on: bool) -> None:
        """The keys work on this point."""
        if on != self.now:
            self.now = on
            self.update()

    def mousePressEvent(self, event) -> None:
        self.picked.emit(self.item["id"])
        super().mousePressEvent(event)


class Row(Point):
    """A point in a list (looks A and C)."""

    def _build(self) -> None:
        step = self.item["kind"] == reviews.STEP
        if step:
            self.setObjectName("step")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        number = text(str(self.number), "number", wrap=False)
        number.setFixedWidth(round(24 * self.scale))
        number.setAlignment(Qt.AlignRight | Qt.AlignTop)
        number.setContentsMargins(0, 7, 0, 0)
        top.addWidget(number, 0, Qt.AlignTop)
        mark = QVBoxLayout()
        mark.setContentsMargins(0, 6, 0, 0)
        mark.addWidget(self.mark)
        mark.addStretch(1)
        top.addLayout(mark)
        middle = QVBoxLayout()
        middle.setContentsMargins(0, 4, 0, 0)  # the first line stands beside the buttons
        middle.setSpacing(5)
        middle.addWidget(text(self.item["text"], self.text_name))
        if (was := self._was()) is not None:
            middle.addWidget(was)
        facts = QHBoxLayout()
        facts.setSpacing(7)
        if self.item.get("source"):
            facts.addWidget(text(self.item["source"], "small", wrap=False))
        facts.addWidget(self.chip)
        facts.addStretch(1)
        middle.addLayout(facts)
        kind = self.item["kind"]
        if kind == reviews.CHOICE:
            middle.addLayout(self._options())
        elif kind == reviews.TEXT:
            middle.addWidget(self._writing())
        if (reason := self._reason()) is not None:
            middle.addWidget(reason)
        middle.addLayout(self.more)
        middle.addStretch(1)
        top.addLayout(middle, 1)
        buttons = QVBoxLayout()  # the answers, and below them what else can be said
        buttons.setSpacing(5)
        answers, more = QHBoxLayout(), QHBoxLayout() if kind != reviews.CHOICE else QVBoxLayout()
        for made in self._yes_no(32) if kind == reviews.YES_NO else []:
            answers.addWidget(made)
        for made in self.quiet:
            more.addWidget(made, 0, Qt.AlignRight)
        for each in (answers, more):
            each.setSpacing(5)
            buttons.addLayout(each)
        more.insertStretch(0, 1) if kind != reviews.CHOICE else None
        buttons.addStretch(1)
        top.addLayout(buttons)
        outer.addLayout(top)
        self.below.setContentsMargins(round(24 * self.scale) + self.mark.width() + 16, 0, 0, 0)  # below the text of the point
        outer.addLayout(self.below)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        step = self.item["kind"] == reviews.STEP
        if self.open_again:
            p.fillRect(self.rect(), QColor(245, 158, 11, 14))
        if self.now and step:
            p.setPen(QPen(QColor(LINE), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 11, 11)
        elif self.now:
            p.fillRect(self.rect(), QColor(147, 197, 253, 17))
            p.fillRect(0, 0, 3, self.height(), QColor(LINE))


class BigPoint(Point):
    """One point alone, with large buttons (look B)."""

    high = 36
    text_name = "pointBig"

    def __init__(self, request: dict, item: dict, number: int, total: int, scale: float = 1) -> None:
        self.total = total
        super().__init__(request, item, number, scale=scale)

    def _build(self) -> None:
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        if self.item.get("group"):
            head.addWidget(text(self.item["group"], "chip", wrap=False))
        head.addWidget(text(f"{'Step' if self.item['kind'] == reviews.STEP else 'Point'} {self.number} of {self.total}", "small", wrap=False))
        head.addWidget(self.chip)
        head.addStretch(1)
        if self.item.get("source"):
            head.addWidget(text(self.item["source"], "small", wrap=False))
        column.addLayout(head)
        if (was := self._was()) is not None:
            column.addWidget(was)
        column.addWidget(text(self.item["text"], self.text_name, select=False))
        kind = self.item["kind"]
        if kind == reviews.YES_NO:
            row = QHBoxLayout()
            row.setSpacing(10)
            for made in self._yes_no(48):
                made.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                row.addWidget(made)
            column.addLayout(row)
        elif kind == reviews.CHOICE:
            column.addLayout(self._options())
        elif kind == reviews.TEXT:
            column.addWidget(self._writing())
        if (reason := self._reason()) is not None:
            column.addWidget(reason)
        if self.quiet:
            more = QHBoxLayout()
            more.setSpacing(8)
            for made in self.quiet:
                more.addWidget(made)
            more.addStretch(1)
            column.addLayout(more)
        column.addLayout(self.more)
        column.addLayout(self.below)


# ---- the frame of a window ----

class Frame(QWidget):
    """A dark window with round corners and a header to drag it by. It shows itself without taking the keyboard.

    In full size (`fill`) it takes the whole screen but the taskbar, and behaves like a window of its own: other programs can come
    in front of it, and Alt+Tab finds it again. In its normal size it stays on top of them.
    """

    moved = Signal(list)  # x, y, width, height, after the owner moved it or changed its size
    doubled = Signal()  # a double click on the header

    def __init__(self, title: str, least: QSize) -> None:
        super().__init__(None, FLAGS)
        self.setWindowTitle(f"{APP_NAME}: {title}")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        self.setObjectName("frame")
        self.setStyleSheet(SHEET)
        self.setMinimumSize(least + QSize(2 * SHADE, 2 * SHADE))
        self._grab: QPoint | None = None
        self.full = False
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(SHADE + 1, SHADE + 1, SHADE + 1, SHADE + 1)
        self.outer.setSpacing(0)
        self.header = QWidget()
        self.header.setFixedHeight(46)
        self.header.setCursor(Qt.SizeAllCursor)
        self.header.installEventFilter(self)
        self.header.setFocusPolicy(Qt.ClickFocus)  # so that a click there can give the cursor back, see eventFilter
        self.left_box: Box | None = None  # the mouse has just taken the cursor out of it
        self.head = QHBoxLayout(self.header)
        self.head.setContentsMargins(14, 0, 8, 0)
        self.head.setSpacing(9)
        tile = QLabel()
        tile.setPixmap(app_tile(22))
        self.head.addWidget(tile)
        self.outer.addWidget(self.header)
        self.outer.addWidget(line())
        self.close_button = Pill("", (None, None, "#9CA7BC"), "no", high=30)
        self.close_button.setFixedWidth(36)
        self.close_button.setToolTip("Close. Nothing is lost.")
        self.close_button.setAccessibleName("Close")
        self.close_button.clicked.connect(lambda _on=False: self.hide())
        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(16, 16)

    def fill(self, on: bool, on_screen: QScreen | None = None) -> None:
        """Full size, or not. The place and size of the normal window is up to who calls this."""
        self.full, self._grab = on, None
        edge = 0 if on else SHADE + 1
        self.outer.setContentsMargins(edge, edge, edge, edge)
        self.grip.setVisible(not on)
        self.header.setCursor(Qt.ArrowCursor if on else Qt.SizeAllCursor)
        if on:
            screen = on_screen or self.screen() or QGuiApplication.primaryScreen()
            room = screen.availableGeometry()
            if room == screen.geometry():  # a taskbar that hides itself; a window over everything looks like a game to Windows
                room.adjust(0, 0, 0, -1)
            self.setGeometry(room)
        self._among_others()

    def _among_others(self) -> None:
        """In full size it is one of the windows of the PC, else it stays on top. Changing it with Qt would close and open the window."""
        if QGuiApplication.platformName() != "windows" or not self.testAttribute(Qt.WA_WState_Created):
            return
        user, window = ctypes.WinDLL("user32"), ctypes.c_void_p(int(self.winId()))
        user.GetWindowLongPtrW.argtypes, user.GetWindowLongPtrW.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_ssize_t
        user.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        user.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_int] * 4, ctypes.c_uint]
        style, tool, own = user.GetWindowLongPtrW(window, -20), 0x80, 0x40000  # WS_EX_TOOLWINDOW, WS_EX_APPWINDOW
        user.SetWindowLongPtrW(window, -20, (style & ~tool | own) if self.full else (style & ~own | tool))
        user.SetWindowPos(window, ctypes.c_void_p(-2 if self.full else -1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x20)  # same place, no keyboard

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if self.full:
            p.fillRect(self.rect(), QColor("#10131A"))
            return
        p.setRenderHint(QPainter.Antialiasing)
        panel = QRectF(self.rect()).adjusted(SHADE, SHADE, -SHADE, -SHADE)
        p.setPen(Qt.NoPen)
        for ring in range(SHADE, 0, -2):
            p.setBrush(QColor(0, 0, 0, 16))
            p.drawRoundedRect(panel.adjusted(-ring, -ring + 2, ring, ring), RADIUS + ring, RADIUS + ring)
        fill = QLinearGradient(panel.topLeft(), panel.bottomLeft())
        fill.setColorAt(0, QColor("#13161E"))
        fill.setColorAt(1, QColor("#0E1016"))
        p.setBrush(fill)
        p.setPen(QPen(QColor("#323B50"), 1))
        p.drawRoundedRect(panel.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.grip.move(self.width() - SHADE - 18, self.height() - SHADE - 18)
        self.grip.raise_()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.header:
            kind = event.type()
            if kind == QEvent.FocusIn:  # the owner moves the window or presses one of its buttons, and goes on writing
                box, self.left_box = self.left_box, None
                (box if box is not None and isValid(box) else self).setFocus(Qt.OtherFocusReason)
                return True
            if kind == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                self._grab = None
                self.doubled.emit()
                return True
            if self.full:
                return super().eventFilter(watched, event)  # nothing to drag
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._grab = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if kind == QEvent.MouseMove and self._grab is not None:
                self.move(event.globalPosition().toPoint() - self._grab)
                return True
            if kind == QEvent.MouseButtonRelease and self._grab is not None:
                self._grab = None
                self.tell_place()
                return True
        return super().eventFilter(watched, event)

    def focusInEvent(self, event) -> None:
        self.left_box = None  # the click was meant to leave the box
        super().focusInEvent(event)

    def tell_place(self) -> None:
        where = self.geometry()
        self.moved.emit([where.x(), where.y(), where.width(), where.height()])

    def put(self, place: list, size: QSize) -> None:
        """Back to where the owner left it, when that is on a screen; else in the middle of the main screen."""
        where, screen = self.screen_of(place)
        if screen is None:
            screen = QGuiApplication.primaryScreen()
            room = screen.availableGeometry()
            size = size + QSize(2 * SHADE, 2 * SHADE)
            where = QRect(QPoint(0, 0), size.boundedTo(room.size()))
            where.moveCenter(room.center())
        self.setGeometry(QRect(where.topLeft(), where.size().boundedTo(screen.availableGeometry().size())))

    @staticmethod
    def screen_of(place: list) -> tuple[QRect, QScreen | None]:
        """A saved place, and the screen its header is on; none when that screen is gone."""
        try:
            where = QRect(*(int(value) for value in place))
        except (TypeError, ValueError):
            where = QRect()
        return where, QGuiApplication.screenAt(where.topLeft() + QPoint(where.width() // 2, SHADE + 20)) if where.isValid() else None

    def appear(self, keyboard: bool) -> None:
        """In front of the others. `keyboard`: the owner clicked for it, so the keys may work here at once."""
        if not self.isVisible():
            self.show()
        self.raise_()
        if keyboard:
            self.activateWindow()

