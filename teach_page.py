"""The part of the card "Always listening" where the owner teaches the word by voice, and tries it. The steps are in teaching.py."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from name_sound import SENSES
from teaching import View
from ui_widgets import Banner, Segments, button, label

REPAIRS = {"easily": "Make it hear me more easily", "strictly": "Make it stricter", "teach": "Teach it my voice"}


class VoiceCoach(QWidget):
    teach_wanted, test_wanted, stop_wanted, again_wanted, forget_wanted = Signal(), Signal(), Signal(), Signal(), Signal()
    sense_picked = Signal(str)

    def __init__(self, sense: str) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 7, 0, 7)
        column.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label("Know my word by its sound", "strong"))
        self.about = label("", "quiet", wrap=True)
        words.addWidget(self.about)
        top.addLayout(words, 1)
        self.teach = button("Teach it my voice", "primary")
        self.test = button("Test my word", "secondary")
        self.teach.clicked.connect(self.teach_wanted)
        self.test.clicked.connect(self.test_wanted)
        top.addWidget(self.test, 0, Qt.AlignTop)
        top.addWidget(self.teach, 0, Qt.AlignTop)
        column.addLayout(top)

        self.panel = QWidget()
        inside = QVBoxLayout(self.panel)
        inside.setContentsMargins(0, 6, 0, 0)
        inside.setSpacing(6)
        self.count = label("", "quiet")
        self.say = QLabel()
        self.say.setTextFormat(Qt.PlainText)
        self.say.setWordWrap(True)
        self.say.setAlignment(Qt.AlignCenter)
        self.say.setStyleSheet("font-size: 24px; font-weight: 600; color: #E8ECF4; padding: 10px 0 2px 0;")
        self.how = label("", "quiet", wrap=True)
        for part in (self.count, self.how):
            part.setAlignment(Qt.AlignCenter)
        for part in (self.count, self.say, self.how):
            inside.addWidget(part)
        self.note = Banner()
        inside.addWidget(self.note)
        self.tries = QLabel()
        self.tries.setTextFormat(Qt.PlainText)
        self.tries.setWordWrap(True)
        self.tries.setStyleSheet("color: #C6CEDC; font-size: 13px;")
        inside.addWidget(self.tries)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.repair = button("", "primary")
        self.repair.clicked.connect(self._repair)
        self.again = button("Say the last one again", "secondary")
        self.again.clicked.connect(self.again_wanted)
        self.stop = button("Stop", "secondary")
        self.stop.clicked.connect(self._stop_or_close)
        row.addWidget(self.repair)
        row.addStretch(1)
        row.addWidget(self.again)
        row.addWidget(self.stop)
        inside.addLayout(row)
        self.panel.hide()
        column.addWidget(self.panel)

        self.taught = QWidget()
        line = QHBoxLayout(self.taught)
        line.setContentsMargins(0, 4, 0, 0)
        line.setSpacing(8)
        line.addWidget(label("It hears me", "strong"))
        self.sense = Segments([name.capitalize() for name in SENSES])
        self.sense.setAccessibleName("How sure it must be that it was my word")
        self.sense.setMinimumWidth(260)
        self.sense.chosen.connect(lambda index: self.sense_picked.emit(list(SENSES)[index]))
        line.addWidget(self.sense)
        line.addStretch(1)
        self.forget = button("Delete my recordings", "secondary")
        self.forget.clicked.connect(self.forget_wanted)
        line.addWidget(self.forget)
        column.addWidget(self.taught)
        self._view = View()
        self.show_state("", "", sense, False)

    def show_state(self, word: str, learned: str, sense: str, takes: bool) -> None:
        """`learned`: the word that was taught, or "". `takes`: there are recordings of the owner on the disk."""
        if learned and learned == word:
            text = f"“{word}” is recognised by its sound, in your voice. Nothing is turned into text before that."
        elif learned:
            text = f"You taught it “{learned}”. Teach it “{word}” too: until then your words are turned into text to find it, which is slower."
        else:
            text = ("Say your word 11 times and 9 short sentences, about two minutes. Then it reacts faster and is not confused by spelling. "
                    "Your recordings stay on this PC.")
        self.about.setText(text)
        self.teach.setText("Teach it again" if learned else "Teach it my voice")
        self.sense.choose(list(SENSES).index(sense if sense in SENSES else "normal"))
        self.taught.setVisible(takes)

    def show_view(self, view: View) -> None:
        self._view = view
        running = view.step in ("take", "learning", "try")
        self.panel.setVisible(view.step != "idle")
        for part, text in ((self.count, view.count), (self.say, f"“{view.say}”" if view.say else ""), (self.how, view.how), (self.tries, "\n".join(view.tries))):
            part.setText(text)
            part.setVisible(bool(text))
        self.note.set(view.note, view.tone)
        self.note.setVisible(bool(view.note))
        self.again.setVisible(view.step == "take" and not view.count.startswith("1 of"))
        self.repair.setVisible(bool(view.repair))
        self.repair.setText(REPAIRS.get(view.repair, ""))
        self.stop.setText("Stop" if running else "Close")
        for press in (self.teach, self.test, self.forget):
            press.setEnabled(not running)

    def _stop_or_close(self) -> None:
        if self._view.step in ("take", "learning", "try"):
            self.stop_wanted.emit()
        else:
            self.show_view(View())

    def _repair(self) -> None:
        repair = self._view.repair
        self.show_view(View())
        if repair == "teach":
            self.teach_wanted.emit()
        else:
            self.sense_picked.emit(repair)
