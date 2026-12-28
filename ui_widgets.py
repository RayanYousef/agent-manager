"""The building blocks of the window: colours, the style sheet, and the small custom controls.

The look follows `design/design-spec.md`. Nothing here animates while the window is
hidden or idle, so the app stays cheap to run all day.
"""
from __future__ import annotations

from collections import deque
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QAbstractScrollArea, QApplication, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

FONT = '"Segoe UI Variable Text", "Segoe UI"'
MONO = '"Cascadia Mono", "Consolas"'

# Colours of the hero card (the big status card) for each state: top, bottom, border, dot, title, hint.
HERO = {
    "ready": ("#191E29", "#141821", "#283144", "#22C55E", "#F3F5F8", "#9CA7BC"),
    "loading": ("#191E29", "#141821", "#283144", "#60A5FA", "#E8ECF4", "#9CA7BC"),
    "recording": ("#261318", "#1B1115", "#7F242C", "#EF4444", "#FCA5A5", "#D6B4BA"),
    "processing": ("#251D11", "#1A1610", "#785219", "#F59E0B", "#FCD34D", "#D4C29E"),
    "problem": ("#261418", "#1B1115", "#7F242C", "#EF4444", "#FCA5A5", "#D6B4BA"),
}

# Coloured notes (banner or badge): fill, border, dot, text.
TONES = {
    "ok": ("#12261E", "#1F4A35", "#22C55E", "#4ADE80"),
    "warning": ("#261E11", "#6B4B18", "#F59E0B", "#FCD34D"),
    "problem": ("#261418", "#7F242C", "#EF4444", "#FCA5A5"),
    "checking": ("#151923", "#262D3D", "#60A5FA", "#9CA7BC"),
}


def style_sheet(chevron: Path) -> str:
    """The style of the standard controls. `chevron` is the small arrow picture for dropdowns."""
    arrow = str(chevron).replace("\\", "/")
    return f"""
    QWidget {{ color: #E8ECF4; font-family: {FONT}; font-size: 13px; }}
    QToolTip {{ background: #171B24; color: #E8ECF4; border: 1px solid #2E3648; padding: 4px 6px; }}

    QLabel#intro {{ color: #9CA7BC; font-size: 12.5px; }}
    QLabel#group {{ color: #7B869E; font-size: 10.5px; font-weight: 600; letter-spacing: 0.7px; }}
    QLabel#rowTitle {{ color: #E8ECF4; font-size: 13px; font-weight: 500; }}
    QLabel#rowSub {{ color: #7B869E; font-size: 11.5px; }}
    QLabel#strong {{ color: #F3F5F8; font-size: 13px; font-weight: 600; }}
    QLabel#heading {{ color: #F3F5F8; font-size: 16px; font-weight: 600; }}
    QLabel#quiet {{ color: #7B869E; font-size: 12px; }}
    QLabel#strong:disabled, QLabel#value:disabled, QLabel#quiet:disabled, QLabel#tick:disabled {{ color: #566075; }}
    QLabel#tick {{ color: #6F7B91; font-size: 11px; }}
    QLabel#value {{ color: #60A5FA; font-size: 13px; font-weight: 600; }}
    QLabel#footer {{ color: #6F7B91; font-size: 11px; }}
    QLabel#title {{ color: #E8ECF4; font-size: 13px; font-weight: 600; }}
    QLabel#mono {{ color: #F3F5F8; font-family: {MONO}; font-size: 13.5px; }}
    QLabel#path {{ color: #7DD3FC; font-family: {MONO}; font-size: 12.5px; }}
    QLabel#saved {{ color: #4ADE80; font-size: 11.5px; }}
    QLabel#badge {{ background: #1E2433; border: 1px solid #2E3648; border-radius: 7px; color: #C7D0E0;
                    font-size: 11.5px; font-weight: 500; padding: 4px 10px; }}

    QFrame#divider {{ background: #222836; max-height: 1px; min-height: 1px; border: none; }}
    QFrame#inset {{ background: #11141B; border: 1px solid #222836; border-radius: 10px; }}

    QComboBox {{ background: #11141B; border: 1px solid #2E3648; border-radius: 9px; padding: 0 12px;
                 min-height: 34px; color: #E8ECF4; }}
    QComboBox:hover {{ border-color: #404C66; }}
    QComboBox:focus, QComboBox:on {{ border-color: #3B82F6; }}
    QComboBox:disabled {{ color: #6F7B91; }}
    QComboBox::drop-down {{ border: none; width: 30px; }}
    QComboBox::down-arrow {{ image: url("{arrow}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{ background: #171B24; border: 1px solid #2E3648; border-radius: 8px;
                                   padding: 4px; outline: 0; selection-background-color: #293245;
                                   selection-color: #F3F5F8; }}
    QComboBox QAbstractItemView::item {{ min-height: 30px; padding-left: 8px; border-radius: 6px; }}

    QLineEdit {{ background: #11141B; border: 1px solid #2E3648; border-radius: 9px; padding: 0 12px;
                 min-height: 34px; color: #F3F5F8; selection-background-color: #2563EB; }}
    QLineEdit:hover {{ border-color: #404C66; }}
    QLineEdit:focus {{ border-color: #3B82F6; }}

    QListWidget {{ background: #11141B; border: 1px solid #222836; border-radius: 10px; padding: 4px; outline: 0; }}
    QListWidget:focus {{ border-color: #3B82F6; }}
    QListWidget::item {{ min-height: 28px; padding: 0 8px; border-radius: 6px; color: #E8ECF4; }}
    QListWidget::item:hover {{ background: #1D2230; }}
    QListWidget::item:selected {{ background: #293245; color: #F3F5F8; }}

    QTextEdit {{ background: #11141B; border: 1px solid #222836; border-radius: 10px; padding: 8px 10px;
                 color: #E8ECF4; selection-background-color: #2563EB; }}

    QSlider {{ min-height: 22px; }}
    QSlider::groove:horizontal {{ height: 5px; background: #252C3B; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ border-radius: 2px;
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3B82F6, stop:1 #60A5FA); }}
    QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -6px 0; border-radius: 8px;
                                  background: #F8FAFC; border: 2px solid #3B82F6; }}
    QSlider::sub-page:horizontal:disabled {{ background: #2E3648; }}
    QSlider::handle:horizontal:disabled {{ background: #7B869E; border-color: #3A4358; }}

    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}
    QScrollBar::handle:vertical {{ background: #31394C; border-radius: 3px; min-height: 24px; }}
    QScrollBar::handle:vertical:hover {{ background: #444F68; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}

    QPushButton {{ border-radius: 9px; min-height: 36px; padding: 0 14px; font-weight: 600; }}
    QPushButton#primary {{ color: #FFFFFF; border: 1px solid #2563EB;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3B82F6, stop:1 #2563EB); }}
    QPushButton#primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #4F8FF7, stop:1 #2E6EEB); }}
    QPushButton#primary:pressed {{ background: #1D4ED8; }}
    QPushButton#primary:disabled {{ background: #1E2A3F; color: #6F7B91; border-color: #1E2A3F; }}
    QPushButton#danger {{ color: #FFFFFF; border: 1px solid #DC2626;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EF4444, stop:1 #DC2626); }}
    QPushButton#danger:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F25555, stop:1 #E02E2E); }}
    QPushButton#danger:pressed {{ background: #B91C1C; }}
    QPushButton#secondary {{ color: #E8ECF4; background: #202634; border: 1px solid #2E3648; }}
    QPushButton#secondary:hover {{ background: #293143; border-color: #404C66; }}
    QPushButton#secondary:pressed {{ background: #1A1F2B; }}
    QPushButton#link {{ background: transparent; border: 1px solid transparent; border-radius: 6px; min-height: 24px; padding: 0 6px;
                        color: #60A5FA; font-size: 12px; font-weight: 500; text-align: left; }}
    QPushButton#link:hover {{ color: #93C5FD; text-decoration: underline; }}

    QPushButton#nav {{ background: transparent; border: 1px solid transparent; border-radius: 8px; min-height: 34px;
                       padding: 0 10px; color: #8F9BB0; font-size: 13px; font-weight: 500; text-align: left; }}
    QPushButton#nav:hover {{ background: #1D2230; }}
    QPushButton#nav:checked {{ color: #F3F5F8; font-weight: 600; border: 1px solid #38435B;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #293245, stop:1 #202736); }}

    QFrame#segments {{ background: #161A23; border: 1px solid #252B38; border-radius: 12px; }}
    QPushButton#segment {{ background: transparent; border: 1px solid transparent; border-radius: 8px; min-height: 30px;
                           padding: 0 8px; color: #8F9BB0; font-size: 13px; font-weight: 500; }}
    QPushButton#segment:hover {{ background: #1D2230; }}
    QPushButton#segment:checked {{ color: #F3F5F8; font-weight: 600; border: 1px solid #38435B;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #293245, stop:1 #202736); }}

    QPushButton[keys="true"], QComboBox[keys="true"] {{ border: 1px solid #93C5FD; }}

    QRadioButton {{ color: #F3F5F8; font-size: 13px; font-weight: 600; spacing: 12px; }}
    QRadioButton:disabled {{ color: #7B869E; }}
    QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; border: 1px solid #4A5672; background: #11141B; }}
    QRadioButton[keys="true"] {{ color: #93C5FD; text-decoration: underline; }}
    QRadioButton::indicator:hover {{ border-color: #60A5FA; }}
    QRadioButton::indicator:checked {{ border: 1px solid #3B82F6;
        background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 #F8FAFC, stop:0.42 #F8FAFC, stop:0.5 #2563EB, stop:1 #2563EB); }}

    QPushButton#chrome {{ background: transparent; border: none; border-radius: 6px; min-height: 28px;
                          min-width: 34px; max-width: 34px; padding: 0; color: #9CA7BC; font-size: 15px; font-weight: 400; }}
    QPushButton#chrome:hover {{ background: #222836; color: #F3F5F8; }}
    QPushButton#chromeClose {{ background: transparent; border: none; border-radius: 6px; min-height: 28px;
                               min-width: 34px; max-width: 34px; padding: 0; color: #9CA7BC; font-size: 15px; font-weight: 400; }}
    QPushButton#chromeClose:hover {{ background: #DC2626; color: #FFFFFF; }}

    QMenu {{ background: #171B24; border: 1px solid #2E3648; padding: 4px; }}
    QMenu::item {{ padding: 6px 22px; border-radius: 5px; }}
    QMenu::item:selected {{ background: #293245; }}
    QMenu::separator {{ height: 1px; background: #222836; margin: 4px 6px; }}
    """


# ---- small pictures drawn in code, so the app ships no image files ----


def _canvas(size: int) -> tuple[QPixmap, QPainter]:
    pixmap = QPixmap(size * 2, size * 2)  # drawn at twice the size so it stays sharp on scaled screens
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    return pixmap, painter


def glyph(name: str, color: str, size: int = 16) -> QIcon:
    """A simple line icon: mic, sliders, speaker, plug, bars, stop, play, copy, check."""
    pixmap, p = _canvas(size)
    pen = QPen(QColor(color), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    u = size / 16
    if name == "mic":
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(6 * u, 1.5 * u, 4 * u, 8 * u), 2 * u, 2 * u)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(3.5 * u, 3 * u, 9 * u, 9 * u), 180 * 16, 180 * 16)
        p.drawLine(QPointF(8 * u, 12 * u), QPointF(8 * u, 14.5 * u))
        p.drawLine(QPointF(5.5 * u, 14.5 * u), QPointF(10.5 * u, 14.5 * u))
    elif name == "sliders":
        for y, knob in ((4, 10), (8, 5), (12, 11)):
            p.drawLine(QPointF(2 * u, y * u), QPointF(14 * u, y * u))
            p.setBrush(QColor("#161A23"))
            p.drawEllipse(QPointF(knob * u, y * u), 1.8 * u, 1.8 * u)
            p.setBrush(Qt.NoBrush)
    elif name == "tune":  # the same knobs, standing up
        for x, knob in ((4, 5), (8, 10), (12, 6.5)):
            p.drawLine(QPointF(x * u, 2 * u), QPointF(x * u, 14 * u))
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(x * u, knob * u), 1.8 * u, 1.8 * u)
            p.setBrush(Qt.NoBrush)
    elif name == "speaker":
        path = QPainterPath()
        path.moveTo(2 * u, 6 * u)
        path.lineTo(5 * u, 6 * u)
        path.lineTo(8.5 * u, 3 * u)
        path.lineTo(8.5 * u, 13 * u)
        path.lineTo(5 * u, 10 * u)
        path.lineTo(2 * u, 10 * u)
        path.closeSubpath()
        p.drawPath(path)
        p.drawArc(QRectF(8 * u, 5 * u, 4 * u, 6 * u), -60 * 16, 120 * 16)
        p.drawArc(QRectF(8 * u, 2.5 * u, 6.5 * u, 11 * u), -55 * 16, 110 * 16)
    elif name == "plug":
        p.drawLine(QPointF(2.5 * u, 13.5 * u), QPointF(5.5 * u, 10.5 * u))
        p.drawRoundedRect(QRectF(5 * u, 5 * u, 6 * u, 6 * u), 1.5 * u, 1.5 * u)
        p.drawLine(QPointF(9 * u, 5 * u), QPointF(12 * u, 2 * u))
        p.drawLine(QPointF(11 * u, 7 * u), QPointF(14 * u, 4 * u))
    elif name == "keys":
        p.drawRoundedRect(QRectF(1.5 * u, 4 * u, 13 * u, 8.5 * u), 1.5 * u, 1.5 * u)
        for x in (4, 6.7, 9.3, 12):
            p.drawPoint(QPointF(x * u, 6.7 * u))
        p.drawLine(QPointF(5 * u, 9.6 * u), QPointF(11 * u, 9.6 * u))
    elif name == "bars":
        for index, height in enumerate((4, 7, 10, 13)):
            x = (3 + index * 3.3) * u
            p.drawLine(QPointF(x, 14 * u), QPointF(x, (14 - height) * u))
    elif name == "stop":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(3.5 * u, 3.5 * u, 9 * u, 9 * u), 1.5 * u, 1.5 * u)
    elif name == "play":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        path = QPainterPath()
        path.moveTo(5 * u, 3 * u)
        path.lineTo(13 * u, 8 * u)
        path.lineTo(5 * u, 13 * u)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "copy":
        p.drawRoundedRect(QRectF(5.5 * u, 5.5 * u, 8 * u, 8 * u), 1.5 * u, 1.5 * u)
        p.drawLine(QPointF(3 * u, 10 * u), QPointF(3 * u, 3 * u))
        p.drawLine(QPointF(3 * u, 3 * u), QPointF(10 * u, 3 * u))
    elif name == "home":
        path = QPainterPath()
        path.moveTo(2.5 * u, 8 * u)
        path.lineTo(8 * u, 2.5 * u)
        path.lineTo(13.5 * u, 8 * u)
        p.drawPath(path)
        p.drawRoundedRect(QRectF(4.5 * u, 7.5 * u, 7 * u, 6 * u), 1 * u, 1 * u)
    elif name == "sign":
        p.drawRoundedRect(QRectF(1.5 * u, 4.5 * u, 13 * u, 7 * u), 3.5 * u, 3.5 * u)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(5 * u, 8 * u), 1.4 * u, 1.4 * u)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(8 * u, 8 * u), QPointF(12 * u, 8 * u))
    elif name == "voice":
        p.drawRoundedRect(QRectF(2 * u, 3 * u, 12 * u, 8 * u), 2.5 * u, 2.5 * u)
        p.drawLine(QPointF(5 * u, 11 * u), QPointF(4 * u, 14 * u))
        p.drawLine(QPointF(4 * u, 14 * u), QPointF(8 * u, 11 * u))
        for x in (5.5, 8, 10.5):
            p.drawPoint(QPointF(x * u, 7 * u))
    elif name == "check":
        p.drawLine(QPointF(3 * u, 8.5 * u), QPointF(6.5 * u, 12 * u))
        p.drawLine(QPointF(6.5 * u, 12 * u), QPointF(13 * u, 4.5 * u))
    p.end()
    return QIcon(pixmap)


def app_tile(size: int = 22) -> QPixmap:
    """The small blue rounded tile with a white microphone, for the title bar."""
    pixmap, p = _canvas(size)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0, QColor("#60A5FA"))
    gradient.setColorAt(1, QColor("#2563EB"))
    p.setPen(Qt.NoPen)
    p.setBrush(gradient)
    p.drawRoundedRect(QRectF(0, 0, size, size), 6, 6)
    p.drawPixmap(QRectF(4, 4, size - 8, size - 8).toRect(), glyph("mic", "#FFFFFF", size - 8).pixmap(QSize(size - 8, size - 8)))
    p.end()
    return pixmap


def write_chevron(path: Path) -> None:
    """Saves the small down arrow used by the dropdowns (style sheets can only load it from a file)."""
    if path.is_file():
        return
    pixmap, p = _canvas(12)
    p.setPen(QPen(QColor("#9CA7BC"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(2.5, 4.5), QPointF(6, 8))
    p.drawLine(QPointF(6, 8), QPointF(9.5, 4.5))
    p.end()
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(path), "PNG")


# ---- controls ----


class Switch(QAbstractButton):
    """An on/off pill, 40 x 22, whose thumb slides in 150 ms."""

    def __init__(self, on: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 22)
        self._place = 1.0 if on else 0.0  # 0 = thumb left (off), 1 = thumb right (on)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(150)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(self._moved)
        self.toggled.connect(self._animate)

    def _animate(self, on: bool) -> None:
        self._slide.stop()
        self._slide.setStartValue(self._place)
        self._slide.setEndValue(1.0 if on else 0.0)
        self._slide.start()

    def _moved(self, value) -> None:
        self._place = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        track = QRectF(0.5, 0.5, 39, 21)
        ring = bool(self.property("keys"))
        p.setPen(QPen(QColor("#93C5FD" if ring else "#3A4358"), 1))
        p.setBrush(QColor("#2A3142"))
        p.drawRoundedRect(track, 10.5, 10.5)
        if self._place > 0:
            gradient = QLinearGradient(0, 0, 40, 0)
            gradient.setColorAt(0, QColor("#2563EB"))
            gradient.setColorAt(1, QColor("#3B82F6"))
            p.setOpacity(p.opacity() * self._place)
            p.setPen(QPen(QColor("#F8FAFC"), 1.5) if ring else Qt.NoPen)
            p.setBrush(gradient)
            p.drawRoundedRect(track, 10.5, 10.5)
            p.setOpacity(0.45 if not self.isEnabled() else 1.0)
        thumb = QColor("#CBD5E1") if self._place < 0.5 else QColor("#F8FAFC")
        p.setPen(Qt.NoPen)
        p.setBrush(thumb)
        p.drawEllipse(QRectF(3 + 18 * self._place, 3, 16, 16))


class Card(QFrame):
    """A rounded panel. `title` adds a small uppercase heading at the top."""

    def __init__(self, title: str = "", radius: int = 14, margins: tuple[int, int, int, int] = (18, 14, 18, 14)) -> None:
        super().__init__()
        self._radius = radius
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(0)
        self._heading: QLabel | None = None
        if title:
            self._heading = label(title.upper(), "group")
            self.body.addWidget(self._heading)
            self.body.addSpacing(6)

    def set_title(self, title: str) -> None:
        if self._heading is not None:
            self._heading.setText(title.upper())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#262D3D"), 1))
        p.setBrush(QColor("#171B24"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius, self._radius)


class HeroCard(QFrame):
    """The big status card. Its colours follow the state: ready, loading, recording, processing, problem."""

    def __init__(self) -> None:
        super().__init__()
        self._state = "loading"

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event) -> None:
        top, bottom, border, *_ = HERO[self._state]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor(top))
        gradient.setColorAt(1, QColor(bottom))
        p.setPen(QPen(QColor(border), 1))
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)


class StatusDot(QWidget):
    """A coloured dot inside a soft ring. The ring breathes while `pulsing`."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(24, 24)
        self._color = QColor("#60A5FA")
        self._phase = 0.0
        self._pulse = QVariantAnimation(self)
        self._pulse.setStartValue(0.0)
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setDuration(1100)
        self._pulse.setLoopCount(-1)
        self._pulse.setEasingCurve(QEasingCurve.InOutSine)
        self._pulse.valueChanged.connect(self._beat)

    def set(self, color: str, pulsing: bool) -> None:
        self._color = QColor(color)
        if pulsing and self.isVisible():
            self._pulse.start()
        else:
            self._pulse.stop()
            self._phase = 0.0
        self._wanted = pulsing
        self.update()

    def showEvent(self, _event) -> None:
        if getattr(self, "_wanted", False):
            self._pulse.start()

    def hideEvent(self, _event) -> None:
        self._pulse.stop()  # nothing moves while the window is hidden

    def _beat(self, value) -> None:
        self._phase = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        ring = QColor(self._color)
        ring.setAlphaF(0.20 + 0.18 * self._phase)
        p.setBrush(ring)
        radius = 8 + 3 * self._phase
        p.drawEllipse(QPointF(12, 12), radius, radius)
        p.setBrush(self._color)
        p.drawEllipse(QPointF(12, 12), 5, 5)


class Waveform(QWidget):
    """Shows the loudness of the microphone as a row of bars while recording."""

    BARS = 46

    def __init__(self, read_level) -> None:
        super().__init__()
        self._read_level = read_level  # a function that returns the loudness right now, 0 to 1
        self.setFixedHeight(36)
        self._levels: deque = deque([0.0] * self.BARS, maxlen=self.BARS)
        self._smooth = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, _event) -> None:
        self._levels.extend([0.0] * self.BARS)
        self._timer.start()

    def hideEvent(self, _event) -> None:
        self._timer.stop()  # runs only while it can be seen

    def _tick(self) -> None:
        self._smooth += 0.45 * (self._read_level() - self._smooth)
        self._levels.append(self._smooth)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#3B1E24"), 1))
        p.setBrush(QColor("#140D10"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setPen(Qt.NoPen)
        room = self.width() - 24
        step = room / self.BARS
        middle = self.height() / 2
        for index, level in enumerate(self._levels):
            height = 3 + level * (self.height() - 12)
            color = "#5C262C" if level < 0.15 else "#EF4444" if level < 0.6 else "#F87171"
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(12 + index * step + (step - 3) / 2, middle - height / 2, 3, height), 1.5, 1.5)


class Sweep(QWidget):
    """A thin bar with a light that travels across it: the app is working."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(5)
        self._place = 0.0
        self._run = QVariantAnimation(self)
        self._run.setStartValue(0.0)
        self._run.setEndValue(1.0)
        self._run.setDuration(1300)
        self._run.setLoopCount(-1)
        self._run.setEasingCurve(QEasingCurve.InOutQuad)
        self._run.valueChanged.connect(self._moved)

    def showEvent(self, _event) -> None:
        self._run.start()

    def hideEvent(self, _event) -> None:
        self._run.stop()

    def _moved(self, value) -> None:
        self._place = float(value)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2E2414"))
        p.drawRoundedRect(QRectF(self.rect()), 2.5, 2.5)
        width = self.width() * 0.32
        left = (self.width() + width) * self._place - width
        p.setClipRect(self.rect())
        gradient = QLinearGradient(left, 0, left + width, 0)
        gradient.setColorAt(0, QColor("#D97706"))
        gradient.setColorAt(0.5, QColor("#FBBF24"))
        gradient.setColorAt(1, QColor("#F59E0B"))
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(left, 0, width, self.height()), 2.5, 2.5)


class Banner(QFrame):
    """A coloured note with a dot: ok (green), warning (amber), problem (red), checking (grey)."""

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)
        self._dot = QLabel()
        self._dot.setFixedSize(8, 8)
        self._text = QLabel()
        self._text.setWordWrap(True)
        row.addWidget(self._dot, 0, Qt.AlignTop)
        row.addWidget(self._text, 1)
        self.set("", "checking")

    def set(self, text: str, tone: str) -> None:
        fill, border, dot, color = TONES[tone]
        self.setStyleSheet(f"Banner {{ background: {fill}; border: 1px solid {border}; border-radius: 9px; }}")
        self._dot.setStyleSheet(f"background: {dot}; border-radius: 4px; margin-top: 0px;")
        self._text.setStyleSheet(f"color: {color}; font-size: 12.5px; background: transparent; border: none;")
        self._text.setText(text)

    def add_button(self, press: QPushButton) -> None:
        """A button on the right that does something about it."""
        row = self.layout()
        row.setContentsMargins(12, 6, 6, 6)
        row.setAlignment(self._dot, Qt.AlignVCenter)
        row.addWidget(press, 0, Qt.AlignVCenter)


class Badge(QLabel):
    """A small rounded label. `set_tone` colours it like a Banner; no tone is the neutral grey."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setObjectName("badge")

    def set_tone(self, tone: str | None) -> None:
        if tone is None:
            self.setStyleSheet("")
            return
        fill, border, _dot, color = TONES[tone] if tone in TONES else tone
        self.setStyleSheet(
            f"background: {fill}; border: 1px solid {border}; border-radius: 7px; color: {color};"
            " font-size: 11.5px; font-weight: 500; padding: 4px 10px;"
        )


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    return line


def label(text: str, name: str, wrap: bool = False) -> QLabel:
    made = QLabel(text)
    made.setObjectName(name)
    made.setWordWrap(wrap)
    return made


def button(text: str, kind: str, icon: str = "", icon_color: str = "#FFFFFF") -> QPushButton:
    made = QPushButton(text)
    made.setObjectName(kind)
    made.setCursor(Qt.PointingHandCursor)
    if icon:
        made.setIcon(glyph(icon, icon_color))
        made.setIconSize(QSize(16, 16))
    return made


class SwitchRow(QWidget):
    """One setting: a title, an optional quiet note after it, and a switch on the right."""

    toggled = Signal(bool)

    def __init__(self, title: str, note: str = "", on: bool = False, enabled: bool = True, below: bool = False) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4 if not below else 7, 0, 4 if not below else 7)
        row.setSpacing(10)
        if below:  # the note under the title, for roomy cards
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(title, "strong"))
            if note:
                text.addWidget(label(note, "quiet", wrap=True))
            row.addLayout(text, 1)
        else:
            row.addWidget(label(title, "rowTitle"))
            if note:
                row.addWidget(label(note, "rowSub"))
            row.addStretch(1)
        self.switch = Switch(on)
        self.switch.setAccessibleName(title)
        self.switch.setAccessibleDescription(note)
        self.switch.setEnabled(enabled)
        self.switch.toggled.connect(self.toggled)
        row.addWidget(self.switch, 0, Qt.AlignVCenter)


CONTROL_WIDTH = 320  # every list on a settings page, so they line up


class SliderRow(QWidget):
    """One setting on a slider: title and value above it, its ends beside it, a quiet note below.

    The slider moves in whole steps; `shown(step)` says a step in words. `moved` follows the slider,
    `picked` comes when it is let go or moved with the keyboard.
    """

    moved = Signal(int)
    picked = Signal(int)

    def __init__(self, title: str, note: str, low: int, high: int, step: int, shown, ends: tuple[str, str] = ("", "")) -> None:
        super().__init__()
        self._shown = shown
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 7, 0, 7)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(label(title, "strong"))
        head.addStretch(1)
        self.value = label(shown(step), "value")
        head.addWidget(self.value)
        column.addLayout(head)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName(title)
        self.slider.setAccessibleDescription(note)
        self.slider.setRange(low, high)
        self.slider.setPageStep(1)
        self.slider.setValue(step)
        self.slider.valueChanged.connect(self._follow)
        self.slider.sliderReleased.connect(lambda: self.picked.emit(self.slider.value()))
        line.addWidget(label(ends[0] or shown(low), "tick"))
        line.addWidget(self.slider, 1)
        line.addWidget(label(ends[1] or shown(high), "tick"))
        column.addLayout(line)
        if note:
            column.addWidget(label(note, "quiet", wrap=True))

    def _follow(self, step: int) -> None:
        self.value.setText(self._shown(step))
        self.moved.emit(step)
        if not self.slider.isSliderDown():
            self.picked.emit(step)


class Menu(QComboBox):
    """A list that says when it is about to open, so it can be filled with what there is now."""

    opening = Signal()

    def showPopup(self) -> None:
        self.opening.emit()
        super().showPopup()


class ChoiceRow(QWidget):
    """One setting picked from a list: a title on the left, the list on the right, a quiet note below."""

    picked = Signal(str)

    def __init__(self, title: str, items, current: str, note: str = "", width: int = CONTROL_WIDTH) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 4, 0, 4)
        column.setSpacing(4)
        row = QHBoxLayout()
        row.addWidget(label(title, "strong"))
        row.addStretch(1)
        self.menu = Menu()
        self.menu.setFixedWidth(width)
        self.menu.setAccessibleName(title)
        self.menu.setAccessibleDescription(note)
        self.menu.addItems(list(items))
        self.menu.setCurrentText(current)
        self.menu.textActivated.connect(self.picked)
        row.addWidget(self.menu)
        column.addLayout(row)
        if note:
            column.addWidget(label(note, "quiet", wrap=True))


class Folded(Card):
    """A closed group of settings, opened with its button or a click on its heading. Fill `inside`.

    The line under the title says how the settings inside are now (`set_value`), so nobody has to open it to look.
    """

    def __init__(self, note: str = "Rarely needed.", is_open: bool = False, title: str = "Advanced") -> None:
        super().__init__("", radius=12, margins=(16, 8, 16, 8))
        self.title = title
        self._head = QWidget()
        head = QHBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(label(title, "strong"))
        self.note = label(note, "quiet", wrap=True)
        texts.addWidget(self.note)
        head.addLayout(texts, 1)
        self.toggle = button("", "secondary")
        self.toggle.setMinimumWidth(84)
        self.toggle.clicked.connect(lambda: self.set_open(not self.is_open))
        head.addWidget(self.toggle)
        self._head.setCursor(Qt.PointingHandCursor)
        self._head.mouseReleaseEvent = lambda event: (
            self.set_open(not self.is_open) if self._head.rect().contains(event.position().toPoint()) else None)
        self.body.addWidget(self._head)
        self._holder = QWidget()
        self.inside = QVBoxLayout(self._holder)
        self.inside.setContentsMargins(0, 8, 0, 0)
        self.inside.setSpacing(0)
        self.body.addWidget(self._holder)
        self.set_open(is_open)

    def set_value(self, text: str, warning: bool = False) -> None:
        """How the settings inside are now, in a few words. A warning is amber."""
        self.note.setText(text)
        self.note.setStyleSheet(f"color: {TONES['warning'][3]}; font-size: 12px;" if warning else "")
        self.toggle.setAccessibleDescription(text)

    def set_open(self, is_open: bool) -> None:
        self.is_open = is_open
        self._holder.setVisible(is_open)
        self.toggle.setText("Hide" if is_open else "Show")
        self.toggle.setAccessibleName(f"{self.toggle.text()} the settings: {self.title}")


class Segments(QFrame):
    """The row of tabs on top of a page. `chosen` also comes when the open tab is clicked again."""

    chosen = Signal(int)

    def __init__(self, names: list[str]) -> None:
        super().__init__()
        self.setObjectName("segments")
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(2)
        self._group = QButtonGroup(self)
        for index, name in enumerate(names):
            tab = button(name, "segment")
            tab.setCheckable(True)
            self._group.addButton(tab, index)
            row.addWidget(tab, max(9, len(name)))  # a longer name gets more room
        self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self.chosen)

    def choose(self, index: int) -> None:
        self._group.button(index).setChecked(True)

    @property
    def current(self) -> int:
        return self._group.checkedId()

    def button(self, index: int) -> QPushButton:
        return self._group.button(index)


class KeyboardFocus(QObject):
    """Marks the control the keyboard is on, only when it was reached with the keyboard. A click marks nothing.

    The style sheet and `Switch` draw the mark for the property `keys`.
    """

    def __init__(self, qt: QApplication, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        qt.focusChanged.connect(self._moved)

    def _moved(self, old: QWidget | None, new: QWidget | None) -> None:
        by_mouse = QApplication.mouseButtons() != Qt.NoButton
        for control, on in ((old, False), (new, not by_mouse)):
            try:
                if control is None or bool(control.property("keys")) == on or control.window() is not self._window:
                    continue
                control.setProperty("keys", on)
                control.style().unpolish(control)
                control.style().polish(control)
                control.update()
            except RuntimeError:  # its row was just built again
                pass


class WheelGuard(QObject):
    """The mouse wheel changes a slider or a list only after you clicked it.

    Without this, scrolling down a page changes every setting the pointer passes over.
    The wheel then goes on to the page behind, which scrolls as expected.
    """

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Wheel and isinstance(watched, (QSlider, QComboBox)) and not watched.hasFocus():
            parent = watched.parentWidget()
            while parent is not None and not isinstance(parent, QAbstractScrollArea):
                parent = parent.parentWidget()
            if parent is not None:
                QApplication.sendEvent(parent.verticalScrollBar(), event)  # the page scrolls instead
            return True
        return False


def ui_font() -> QFont:
    font = QFont("Segoe UI Variable Text")
    if not font.exactMatch():
        font = QFont("Segoe UI")
    font.setPixelSize(13)
    return font
