"""The card "Talk memory" on the Talking page: on or off, how much is kept, and the key that sends it."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from listening_sign import in_short
from talk_memory import LENGTHS
from ui_widgets import Banner, Card, Segments, SwitchRow, button, divider, label


class TalkCard(Card):
    switched = Signal(bool)
    pause_switched = Signal(bool)
    length_picked = Signal(int)

    def __init__(self, on: bool, seconds: int, shortcut: QWidget) -> None:
        """`shortcut`: the row with the key and its Change button."""
        super().__init__("Talk memory")
        self.switch = SwitchRow("Keep the last moments of talk", "Your microphone and the sound of the PC, such as the others in a meeting. "
                                "Only in memory, always overwritten. Nothing is sent until you ask for it", on, below=True)
        self.switch.toggled.connect(self.switched)
        self.body.addWidget(self.switch)
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.state = Banner()
        row.addWidget(self.state, 1)
        self.pause = button("Pause", "secondary")
        self.pause.setMinimumWidth(90)
        self.pause.clicked.connect(lambda: self.pause_switched.emit(self.pause.text() == "Pause"))
        row.addWidget(self.pause)
        self._line = line
        self.body.addWidget(line)
        self.body.addWidget(divider())
        length = QHBoxLayout()
        length.setContentsMargins(0, 7, 0, 7)
        length.addWidget(label("How much is kept", "strong"))
        length.addStretch(1)
        self.length = Segments([in_short(each) for each in LENGTHS])
        self.length.setAccessibleName("How much talk is kept")
        self.length.setMinimumWidth(300)
        self.length.chosen.connect(lambda index: self.length_picked.emit(LENGTHS[index]))
        length.addWidget(self.length)
        self.body.addLayout(length)
        self.body.addWidget(label("Shorter is faster: half a minute is there after a few seconds, two minutes take longer.", "quiet", wrap=True))
        self.body.addSpacing(6)
        self.body.addWidget(divider())
        self.body.addWidget(shortcut)
        self.body.addWidget(divider())
        self.body.addWidget(label("Or say it: “Phantom, check the last two minutes”, “شوف آخر تلاتين ثانية”. Your name for it alone never sends "
                                  "anything. Locking the PC, sleep and Quit forget everything. Ask the people you talk with first.", "quiet", wrap=True))
        self.show_length(seconds)

    def show_length(self, seconds: int) -> None:
        self.length.choose(min(range(len(LENGTHS)), key=lambda index: abs(LENGTHS[index] - seconds)))

    def show_state(self, text: str, tone: str, paused: bool) -> None:
        """`text` empty: it is off."""
        self._line.setVisible(bool(text))
        self.state.set(text, tone)
        self.pause.setText("Go on" if paused else "Pause")
