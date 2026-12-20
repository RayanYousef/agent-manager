"""A floating box that shows what the voice would say, for when sound is not wanted (a meeting).

It stays on top of every window but never takes the keyboard focus. New replies that arrive
while it is open are added under the earlier ones; only the last few are kept. It hides by
itself after enough time to read it, waits while the mouse is over it, and has a close button.
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
WIDTH = 620
EDGE = 16  # room between the box and the edge of the screen
KEPT = 4  # replies shown at once
PLACES = ("Bottom centre", "Top centre", "Bottom right", "Top right")
UNTIL_CLOSED = 0  # `seconds` value: stay until closed


def reading_seconds(text: str) -> float:
    """Time to read a text at an easy pace, with a few seconds to notice it first."""
    return 4 + len(text.split()) / 3.0


class Caption(QWidget):
    def __init__(self) -> None:
        super().__init__(None, FLAGS)
        self.place = PLACES[0]
        self.seconds = -1  # -1: reading time of the text; 0: until closed; more: that many seconds
        self.on_closed = lambda: None
        self.on_open_chat = lambda: None  # the Chat button: open the chat with the voice manager
        self.on_voice = lambda on: None  # the Voice button was clicked: True is on, False is off
        self._replies: list[str] = []
        self.setWindowTitle("Voice Hub reply")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(WIDTH)

        self._panel = panel = QFrame(self)
        panel.setObjectName("captionPanel")
        panel.setStyleSheet(
            "QFrame#captionPanel { background: rgba(17, 21, 30, 240); border: 1px solid #3B82F6; border-radius: 14px; }"
            "QLabel { background: transparent; border: none; }"
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }"
            "QPushButton#captionClose { color: #8F9BB0; background: transparent; border: none; font-size: 14px; padding: 0 4px; }"
            "QPushButton#captionClose:hover { color: #FFFFFF; }"
            "QPushButton#captionChat { color: #60A5FA; background: transparent; border: 1px solid #3B82F6;"
            " border-radius: 9px; font-size: 12px; padding: 1px 9px; }"
            "QPushButton#captionChat:hover { color: #FFFFFF; background: #1D4ED8; }"
            "QPushButton#captionVoice { color: #60A5FA; background: transparent; border: 1px solid #3B82F6;"
            " border-radius: 9px; font-size: 12px; padding: 1px 9px; }"
            "QPushButton#captionVoice:!checked { color: #FCA5A5; border-color: #EF4444; background: rgba(239, 68, 68, 40); }"
            "QPushButton#captionVoice:hover { color: #FFFFFF; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        column = QVBoxLayout(panel)
        column.setContentsMargins(16, 10, 10, 14)
        column.setSpacing(6)
        head = QHBoxLayout()
        self.title = title = QLabel("Voice reply  ·  sound is off")
        title.setStyleSheet("color: #60A5FA; font-size: 12px; font-weight: 600;")
        head.addWidget(title)
        head.addStretch(1)
        self.voice_button = voice = QPushButton()
        voice.setObjectName("captionVoice")
        voice.setCheckable(True)
        voice.setChecked(True)
        voice.setCursor(Qt.PointingHandCursor)
        voice.setFocusPolicy(Qt.NoFocus)
        voice.clicked.connect(self._voice_clicked)
        self._show_voice()
        head.addWidget(voice)
        self.chat_button = chat = QPushButton("Chat")
        chat.setObjectName("captionChat")
        chat.setCursor(Qt.PointingHandCursor)
        chat.setFocusPolicy(Qt.NoFocus)
        chat.setToolTip("Open the chat with the voice manager")
        chat.clicked.connect(self._open_chat)
        head.addWidget(chat)
        close = QPushButton("✕")
        close.setObjectName("captionClose")
        close.setCursor(Qt.PointingHandCursor)
        close.setFocusPolicy(Qt.NoFocus)
        close.setToolTip("Close (Escape)")
        close.clicked.connect(self.close_now)
        head.addWidget(close)
        column.addLayout(head)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setTextFormat(Qt.RichText)
        self._text.setStyleSheet("color: #E8ECF4; font-size: 15px;")
        self._text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._text)
        column.addWidget(self._scroll)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_now)
        self._wait_ms = 0

    @property
    def open(self) -> bool:
        return self.isVisible()

    def show_text(self, text: str) -> None:
        text = " ".join(text.split())
        if not text:
            return
        if not self.isVisible():
            self._replies = []
        self._replies = (self._replies + [text])[-KEPT:]
        older = "".join(f'<p style="color:#8F9BB0; margin:0 0 8px 0;">{html.escape(reply)}</p>' for reply in self._replies[:-1])
        self._text.setText(older + f'<p style="margin:0;">{html.escape(self._replies[-1])}</p>')
        self._fit()
        self.show()
        self.raise_()
        self._scroll.verticalScrollBar().setValue(self._scroll.verticalScrollBar().maximum())
        if self.seconds == UNTIL_CLOSED:
            self._timer.stop()
            self._wait_ms = 0
        else:
            self._wait_ms = int(1000 * (reading_seconds(text) if self.seconds < 0 else self.seconds))
            self._timer.start(self._wait_ms)

    def _show_voice(self) -> None:
        on = self.voice_button.isChecked()
        self.voice_button.setText("🔊 Voice on" if on else "🔇 Voice off")
        self.voice_button.setToolTip("The reply is spoken. Click to silence it now." if on
                                     else "The reply plays silently. Click to hear it now.")

    def _voice_clicked(self, on: bool) -> None:
        self._show_voice()
        self.on_voice(bool(on))

    def set_voice(self, on: bool) -> None:
        """Show the voice as on or off after a change elsewhere, without reporting it back."""
        self.voice_button.blockSignals(True)
        self.voice_button.setChecked(on)
        self.voice_button.blockSignals(False)
        self._show_voice()

    def _open_chat(self) -> None:
        self.close_now()
        self.on_open_chat()

    def close_now(self) -> None:
        self._timer.stop()
        was_open = self.isVisible()
        self.hide()
        if was_open:
            self.on_closed()

    def _fit(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        most = int(screen.height() * 0.4)
        needed = self._text.heightForWidth(WIDTH - 40) + 4
        self._scroll.setFixedHeight(max(24, min(needed, most - 60)))
        # Qt updates the layout only later, so adjustSize() alone would size the box for the
        # previous reply: it could grow but never shrink. Update the layouts first, the panel's
        # inside the window's, then take their size.
        self._panel.layout().activate()
        self.layout().activate()
        self.resize(WIDTH, self.sizeHint().height())
        x = screen.center().x() - WIDTH // 2 if "centre" in self.place else screen.right() - WIDTH - EDGE
        y = screen.top() + EDGE if self.place.startswith("Top") else screen.bottom() - self.height() - EDGE
        self.move(x, y)

    # The mouse over the box means it is being read: wait, then give a few more seconds.
    def enterEvent(self, event) -> None:
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._wait_ms and self.isVisible():
            self._timer.start(max(3000, self._wait_ms // 3))
        super().leaveEvent(event)
