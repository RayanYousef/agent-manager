"""A small chat window with the voice manager, opened from the reply box or the tray.

It shows what the owner said or typed and what the manager answered, newest at the bottom.
Typed messages go out like a spoken Mouse 4 request, so the program that listens (the voice
manager) cannot tell them apart. It stays on top, can be dragged by its header, resized from
its corner, and maximized and restored with the header button. "Text only" turns the voice
off, for meetings: replies then only appear here and in the reply box.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSizeGrip, QVBoxLayout, QWidget,
)

FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
KEPT = 60  # messages kept and shown
START_W, START_H = 420, 520
EDGE = 16

STYLE = (
    "QFrame#chatPanel { background: rgba(17, 21, 30, 245); border: 1px solid #3B82F6; border-radius: 14px; }"
    "QLabel { background: transparent; border: none; }"
    "QLabel#chatTitle { color: #60A5FA; font-size: 13px; font-weight: 600; }"
    "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }"
    "QLabel#you { color: #FFFFFF; background: #1D4ED8; border-radius: 10px; padding: 7px 10px; font-size: 14px; }"
    "QLabel#manager { color: #E8ECF4; background: #252B38; border-radius: 10px; padding: 7px 10px; font-size: 14px; }"
    "QLabel#empty { color: #8F9BB0; font-size: 13px; }"
    "QPushButton.head { color: #8F9BB0; background: transparent; border: none; font-size: 14px; padding: 0 5px; }"
    "QPushButton.head:hover { color: #FFFFFF; }"
    "QCheckBox { color: #8F9BB0; font-size: 12px; }"
    "QPlainTextEdit { color: #E8ECF4; background: #11151E; border: 1px solid #3A4252; border-radius: 8px;"
    " padding: 4px; font-size: 14px; }"
    "QPlainTextEdit:focus { border-color: #3B82F6; }"
    "QPushButton#send { color: #FFFFFF; background: #2563EB; border: none; border-radius: 8px; padding: 6px 14px;"
    " font-size: 13px; font-weight: 600; }"
    "QPushButton#send:hover { background: #3B82F6; }"
    "QPushButton#send:disabled { background: #2A3140; color: #6B7280; }"
)


class ChatLog:
    """The last messages: ("you" or "manager", text)."""

    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    def add(self, who: str, text: str) -> bool:
        text = " ".join(text.split())
        if not text:
            return False
        self.items = (self.items + [(who, text)])[-KEPT:]
        return True


class MiniChat(QWidget):
    def __init__(self) -> None:
        super().__init__(None, FLAGS)
        self.on_send: Callable[[str], None] = lambda text: None
        self.on_quiet: Callable[[bool], None] = lambda on: None
        self.log = ChatLog()
        self.maximized = False
        self._normal: QRect | None = None  # where it was before maximizing
        self._grab: QPoint | None = None  # where on the header the mouse holds it during a drag
        self.setWindowTitle("Voice manager chat")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(340, 280)
        self.resize(START_W, START_H)

        panel = QFrame(self)
        panel.setObjectName("chatPanel")
        panel.setStyleSheet(STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        column = QVBoxLayout(panel)
        column.setContentsMargins(14, 8, 8, 6)
        column.setSpacing(8)

        self.header = header = QWidget()
        header.setCursor(Qt.SizeAllCursor)
        header.installEventFilter(self)
        head = QHBoxLayout(header)
        head.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Voice manager")
        title.setObjectName("chatTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.quiet_box = QCheckBox("Text only")
        self.quiet_box.setToolTip("No voice: replies only appear as text")
        self.quiet_box.setCursor(Qt.PointingHandCursor)
        self.quiet_box.clicked.connect(lambda on: self.on_quiet(bool(on)))
        head.addWidget(self.quiet_box)
        self.max_button = self._head_button("□", "Maximize", self.toggle_maximize)
        head.addWidget(self.max_button)
        head.addWidget(self._head_button("✕", "Close (Escape)", self.hide))
        column.addWidget(header)

        self._list = QWidget()
        self._rows = QVBoxLayout(self._list)
        self._rows.setContentsMargins(0, 0, 6, 0)
        self._rows.setSpacing(8)
        self._empty = QLabel("Nothing said yet. Speak with your request button or type below.")
        self._empty.setObjectName("empty")
        self._empty.setWordWrap(True)
        self._rows.addWidget(self._empty)
        self._rows.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._list)
        self._scroll.verticalScrollBar().rangeChanged.connect(
            lambda _low, high: self._scroll.verticalScrollBar().setValue(high))  # keep the newest in view
        column.addWidget(self._scroll, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Message the voice manager")
        self.input.setToolTip("Enter sends. Shift+Enter starts a new line. Escape closes.")
        self.input.setFixedHeight(64)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(self._update_send)
        row.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("send")
        self.send_button.setCursor(Qt.PointingHandCursor)
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button, 0, Qt.AlignBottom)
        column.addLayout(row)

        self.grip = QSizeGrip(panel)
        self.grip.setStyleSheet("background: transparent;")
        column.addWidget(self.grip, 0, Qt.AlignRight | Qt.AlignBottom)
        self._update_send()

    def _head_button(self, text: str, tip: str, action) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("class", "head")
        button.setCursor(Qt.PointingHandCursor)
        button.setFocusPolicy(Qt.NoFocus)
        button.setToolTip(tip)
        button.clicked.connect(action)
        return button

    # ---- messages ----

    def add(self, who: str, text: str) -> None:
        """Show a message: "you" for the owner, "manager" for a reply."""
        if not self.log.add(who, text):
            return
        self._empty.hide()
        bubble = QLabel(self.log.items[-1][1])
        bubble.setObjectName("you" if who == "you" else "manager")
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        line = QHBoxLayout()
        if who == "you":
            line.addStretch(1)
        line.addWidget(bubble, 4)
        if who != "you":
            line.addStretch(1)
        self._rows.insertLayout(self._rows.count() - 1, line)  # above the closing stretch
        while self._rows.count() - 2 > KEPT:  # the hint label and the stretch are not messages
            self._drop(self._rows.takeAt(1))

    @staticmethod
    def _drop(item) -> None:
        layout = item.layout()
        while layout is not None and layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

    def shown_texts(self) -> list[tuple[str, str]]:
        shown = []
        for index in range(1, self._rows.count() - 1):
            layout = self._rows.itemAt(index).layout()
            for inner in range(layout.count()):
                widget = layout.itemAt(inner).widget()
                if isinstance(widget, QLabel):
                    shown.append((widget.objectName(), widget.text()))
        return shown

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text:
            return
        self.input.clear()
        self.add("you", text)
        self.on_send(text)

    def _update_send(self) -> None:
        self.send_button.setEnabled(bool(self.input.toPlainText().strip()))

    def set_quiet(self, on: bool) -> None:
        """Follow the voice setting when it changes elsewhere, without reporting it back."""
        self.quiet_box.blockSignals(True)
        self.quiet_box.setChecked(on)
        self.quiet_box.blockSignals(False)

    # ---- the window ----

    def open_chat(self) -> None:
        if not self.isVisible() and not self.maximized:
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.move(screen.right() - self.width() - EDGE, screen.bottom() - self.height() - EDGE)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def toggle_maximize(self) -> None:
        if self.maximized:
            self.maximized = False
            if self._normal is not None:
                self.setGeometry(self._normal)
            self.max_button.setText("□")
            self.max_button.setToolTip("Maximize")
            self.grip.show()
        else:
            self._normal = self.geometry()
            self.maximized = True
            screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
            self.setGeometry(screen)
            self.max_button.setText("❐")
            self.max_button.setToolTip("Restore")
            self.grip.hide()

    def eventFilter(self, watched, event) -> bool:
        if not hasattr(self, "send_button"):  # events that come while the window is still being built
            return super().eventFilter(watched, event)
        if watched is self.input and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
                self.send()
                return True
            if event.key() == Qt.Key_Escape:
                self.hide()
                return True
        elif watched is self.header:
            kind = event.type()
            if kind == QEvent.MouseButtonDblClick:
                self.toggle_maximize()
                return True
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and not self.maximized:
                self._grab = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if kind == QEvent.MouseMove and self._grab is not None:
                self.move(event.globalPosition().toPoint() - self._grab)
                return True
            if kind == QEvent.MouseButtonRelease:
                self._grab = None
        return super().eventFilter(watched, event)
