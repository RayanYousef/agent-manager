"""The card "Always listening" on the Talking page: on or off, the owner's word, and how a request ends."""
from __future__ import annotations

from typing import Callable

import numpy as np
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget

from calling import Call
from listening_cue import CHOICES
from teach_page import VoiceCoach
from ui_widgets import Banner, Card, ChoiceRow, SliderRow, SwitchRow, button, divider, label

ENGLISH_CALLS = ("Hey {}, what time is it?", "{}, open the last session.")
ARABIC_CALLS = ("يا {}، شغل التايمر.", "{}، الساعة كام دلوقتي؟")


def try_word(word: str, say: Callable[[str, str], np.ndarray], read: Callable[[np.ndarray], str], voices: list[tuple[str, bool]]) -> tuple[int, int, str]:
    """Says calls with made-up voices, without playing them, and looks whether the word is understood.

    `voices`: (name, whether it reads Arabic). Returns how many of how many were heard, and what was written for the first one missed.
    """
    heard = asked = 0
    missed, call = "", Call(word)
    for voice, arabic in voices:
        for sentence in ARABIC_CALLS if arabic else ENGLISH_CALLS:
            text = read(say(sentence.format(word), voice))
            asked += 1
            if call.said_in(text):
                heard += 1
            else:
                missed = missed or text
    return heard, asked, missed


def verdict(word: str, heard: int, asked: int, missed: str) -> tuple[str, str]:
    """The result of `try_word` for the owner: what to say, and the tone."""
    if not asked:
        return f"“{word}” is saved. It could not be tried here: no voice on this PC can say it.", "checking"
    if heard == asked:
        return f"“{word}” works: understood in all {asked} tries with made-up voices. Your own voice is the real test.", "ok"
    written = f" It was once written down as “{missed}”." if missed else ""
    if heard:
        return f"“{word}” is not reliable: understood in {heard} of {asked} tries with made-up voices.{written} Another word may work better.", "warning"
    return f"“{word}” does not work: understood in none of {asked} tries with made-up voices.{written} Choose another word.", "problem"


class ListeningCard(Card):
    switched = Signal(bool)
    word_wanted = Signal(str)
    calls_switched = Signal(bool)
    only_me_switched = Signal(bool)
    pause_moved = Signal(float)
    cue_picked = Signal(str)  # one of CHOICES

    def __init__(self, on: bool, word: str, in_calls: bool, pause: float, sense: str = "normal", only_me: bool = True,
                 cue: str = "yes") -> None:
        super().__init__("Always listening")
        self.switch = SwitchRow("Listen for my word", "Say your word instead of pressing the assistant button. A silence sends it. "
                                "Until you say it, everything stays on this PC and is forgotten at once", on, below=True)
        self.switch.toggled.connect(self.switched)
        self.body.addWidget(self.switch)
        self.state = Banner()
        self.state.hide()
        self.body.addWidget(self.state)
        self.body.addWidget(divider())
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(8)
        row.addWidget(label("My word", "strong"))
        row.addStretch(1)
        self.box = QLineEdit(word)
        self.box.setMaxLength(40)
        self.box.setFixedWidth(220)
        self.box.setAccessibleName("My word")
        self.box.returnPressed.connect(self._save)
        row.addWidget(self.box)
        self.save = button("Save", "primary")
        self.save.setMinimumWidth(76)
        self.save.setAccessibleName("Save my word")
        self.save.clicked.connect(self._save)
        row.addWidget(self.save)
        self.body.addWidget(line)
        self.body.addWidget(label("A name of two or three syllables is best, in English or Arabic letters. A word you use every day "
                                  "would start by mistake.", "quiet", wrap=True))
        self.body.addSpacing(6)
        self.result = Banner()
        self.result.hide()
        self.body.addWidget(self.result)
        self.body.addWidget(divider())
        self.cue = ChoiceRow("When it hears my word", CHOICES.values(), CHOICES.get(cue, ""),
                             "It answers at once, and the sign “Listening” is on the screen as long as it records. "
                             "While replies are text only or muted, there is only the sign.")
        self.cue.picked.connect(lambda name: self.cue_picked.emit(next(key for key, shown in CHOICES.items() if shown == name)))
        self.body.addWidget(self.cue)
        self.body.addWidget(divider())
        self.coach = VoiceCoach(sense)
        self.body.addWidget(self.coach)
        self.body.addWidget(divider())
        self.only_me = SwitchRow("Only my voice", "Other people, videos and noises that sound like your word are ignored. "
                                 "It knows your voice from your recordings, so it works once you taught it your word", only_me, below=True)
        self.only_me.toggled.connect(self.only_me_switched)
        self.body.addWidget(self.only_me)
        self.body.addWidget(divider())
        self.calls = SwitchRow("Listen during calls too", "Off: it pauses while another program uses the microphone, such as Zoom, Slack or a browser",
                               in_calls, below=True)
        self.calls.toggled.connect(self.calls_switched)
        self.body.addWidget(self.calls)
        self.body.addWidget(divider())
        self.pause = SliderRow("Silence that ends a request", "Longer gives you more time to think. The talk button and Escape also end it.",
                               8, 40, round(pause * 10), lambda step: f"{step / 10:g} seconds", ends=("0.8 s", "4 s"))
        self.pause.moved.connect(lambda step: self.pause_moved.emit(step / 10))
        self.body.addWidget(self.pause)

    def _save(self) -> None:
        self.word_wanted.emit(" ".join(self.box.text().split()))

    def say(self, text: str, tone: str) -> None:
        """What came of the word."""
        self.result.set(text, tone)
        self.result.setVisible(bool(text))

    def show_state(self, text: str, tone: str) -> None:
        self.state.set(text, tone)
        self.state.setVisible(bool(text))
