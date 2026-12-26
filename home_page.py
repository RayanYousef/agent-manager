"""The parts of the Home page: the settings changed every day, and warnings with a button that fixes them.

Nothing here keeps a setting. The window (app.py) says what to show and does what the owner picks, with
the same functions as the settings pages, so both always show the same.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui_widgets import CONTROL_WIDTH, Banner, Card, Menu, Segments, Switch, button, label
from window_looks import LOOKS, NOW

ALL_VOICES = "All voices..."
# The three ways a reply can reach the owner: the saved value and the name shown everywhere.
OUTPUT_NAMES = {"Speak out loud": "Speak", "Speak and show": "Speak and show", "Show on screen, no sound": "Text only"}


class OutputChoice(Segments):
    """Speak, speak and show, or text only. `picked` gives the saved value."""

    picked = Signal(str)

    def __init__(self, current: str) -> None:
        super().__init__(list(OUTPUT_NAMES.values()))
        self.setAccessibleName("How a reply reaches you")
        self.chosen.connect(lambda index: self.picked.emit(list(OUTPUT_NAMES)[index]))
        self.show_output(current)

    def show_output(self, saved: str) -> None:
        self.choose(list(OUTPUT_NAMES).index(saved) if saved in OUTPUT_NAMES else 0)


class QuickSettings(Card):
    """Voice, replies, the reply window, avatar, speech model and talk buttons, each changed right here."""

    voice_picked = Signal(str)
    all_voices = Signal()
    test_wanted = Signal()
    speech_picked = Signal(str)
    buttons_wanted = Signal()
    look_picked = Signal(str)

    def __init__(self, output: str, avatar: bool, look: str = NOW) -> None:
        super().__init__("Quick settings", radius=12, margins=(16, 12, 16, 8))
        self.voice = Menu()
        self.voice.setMinimumWidth(CONTROL_WIDTH)
        self.voice.activated.connect(self._voice_activated)
        self.test = button("", "secondary", "play", "#E8ECF4")
        self.test.setFixedWidth(44)
        self.test.setToolTip("Hear this voice")
        self.test.setAccessibleName("Test the voice")
        self.test.clicked.connect(self.test_wanted)
        self._voice_now = ""
        self._row("Voice", self.voice, self.test)
        self.output = OutputChoice(output)
        self.output.setMinimumWidth(CONTROL_WIDTH + 52)
        self._row("Replies", self.output)
        self.look = Menu()
        self.look.setMinimumWidth(CONTROL_WIDTH + 52)
        for key, each in LOOKS.items():
            self.look.addItem(each.name, key)
        self.show_look(look)
        self.look.activated.connect(lambda index: self.look_picked.emit(self.look.itemData(index)))
        self._row("Reply window", self.look)
        self.avatar = Switch(avatar)
        self._row("Show the avatar", self.avatar)
        self.speech = Menu()
        self.speech.setMinimumWidth(CONTROL_WIDTH + 52)
        self.speech.activated.connect(self._speech_activated)
        self._speech_now = ""
        self._row("Speech model", self.speech)
        self.buttons = label("", "value")
        self.change = button("Change", "secondary")
        self.change.setAccessibleName("Change the talk buttons")
        self.change.clicked.connect(self.buttons_wanted)
        self._row("Talk buttons", self.buttons, self.change)
        self.listening = Switch(False)
        self.listening_state = label("", "quiet")
        self._row("Always listening", self.listening_state, self.listening)
        self.talk = Switch(False)
        self.talk_state = label("", "quiet")
        self._row("Talk memory", self.talk_state, self.talk)

    def _row(self, title: str, *controls: QWidget) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 3, 0, 3)
        row.setSpacing(8)
        name = label(title, "strong")
        row.addWidget(name)
        row.addStretch(1)
        for control in controls:
            if not control.accessibleName() and not isinstance(control, QLabel):
                control.setAccessibleName(title)
            row.addWidget(control, 0, Qt.AlignVCenter)
        self.body.addLayout(row)

    def show_look(self, look: str) -> None:
        self.look.setCurrentIndex(max(0, self.look.findData(look)))

    # ---- the voice ----

    def show_voices(self, voices: list[tuple[str, str]], current: str) -> None:
        """`voices`: (full name, name shown). The last entry of the list always leads to all voices."""
        self._voice_now = current
        self.voice.clear()
        for full, shown in voices:
            self.voice.addItem(shown, full)
        self.voice.insertSeparator(self.voice.count())
        self.voice.addItem(ALL_VOICES, "")
        self.voice.setCurrentIndex(max(0, self.voice.findData(current)))

    def _voice_activated(self, index: int) -> None:
        full = self.voice.itemData(index)
        if full:
            if full != self._voice_now:
                self.voice_picked.emit(full)
        else:
            self.voice.setCurrentIndex(max(0, self.voice.findData(self._voice_now)))
            self.all_voices.emit()

    # ---- the speech model ----

    def show_speech(self, models: list[tuple[str, str]], current: str, loading: str = "") -> None:
        """`models`: (name, name shown). While a model loads the list says so and cannot be used; the old model stays chosen until the new one is there."""
        self._speech_now = current
        self.speech.clear()
        if loading:
            self.speech.addItem(f"Loading {loading.partition(' (')[0]}...", current)
        else:
            for name, shown in models:
                self.speech.addItem(shown, name)
            self.speech.setCurrentIndex(max(0, self.speech.findData(current)))
        self.speech.setEnabled(not loading and bool(models))

    def _speech_activated(self, index: int) -> None:
        name = self.speech.itemData(index)
        self.speech.setCurrentIndex(max(0, self.speech.findData(self._speech_now)))
        if name and name != self._speech_now:
            self.speech_picked.emit(name)


class Warnings(QWidget):
    """What needs the owner's attention, only while it is true. Each line has a button that fixes it."""

    def __init__(self) -> None:
        super().__init__()
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(6)
        self._shown: list[tuple[str, str]] = []
        self.buttons: list = []
        self.hide()

    @property
    def texts(self) -> list[str]:
        return [text for text, _fix in self._shown]

    def show_all(self, warnings: list[tuple[str, str, Callable[[], None]]]) -> None:
        """`warnings`: (what is wrong, the words on the button, what the button does)."""
        wanted = [(text, fix) for text, fix, _act in warnings]
        if wanted == self._shown:
            return
        self._shown = wanted
        while self._column.count():
            old = self._column.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.buttons = []
        for text, fix, act in warnings:
            banner = Banner()
            banner.set(text, "warning")
            press = button(fix, "secondary")
            press.setAccessibleName(f"{fix}: {text}")
            press.clicked.connect(lambda _on=False, act=act: act())
            banner.add_button(press)
            self.buttons.append(press)
            self._column.addWidget(banner)
        self.setVisible(bool(warnings))
