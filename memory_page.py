"""What one local model does on this PC: where it runs, how long it stays ready, and a button to load or unload it now."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout

from model_memory import CARD, CHOICES, FAILED, LOADED, LOADING, MODELS, PLACES
from names import APP_NAME
from place_page import WARNING, PlaceRow
from ui_widgets import Badge, Card, ChoiceRow, button, divider, label

STATES = {LOADED: ("Loaded", "ok"), LOADING: ("Loading...", "checking"), FAILED: ("Not loaded", "problem")}
STAY_NOTE = ("A loaded model answers at once. Automatic: it stays until another model takes its place. "
             f"The minutes count from its last use. Always loaded: also when {APP_NAME} starts.")


def state_line(about: dict) -> tuple[str, bool]:
    """How a model is now, in one line for a list, and whether something is wrong. `about` comes from ModelMemory.describe."""
    trouble = about["place_message"] or (about["message"] if about["state"] == FAILED else "")
    state = {LOADED: "Loaded", LOADING: "Loading"}.get(about["state"], "Not loaded")
    return f"{state}  ·  {PLACES[about['runs_on']].lower()}" + (f"  ·  {trouble.rstrip('.')}" if trouble else ""), bool(trouble)


class OnThisPc(Card):
    """The same card for a model that listens and one that speaks.

    `place_picked` and `time_picked` give the saved value. `about` comes from ModelMemory.describe.
    """

    place_picked = Signal(str)
    time_picked = Signal(str)
    load_wanted = Signal()
    unload_wanted = Signal()

    def __init__(self, about: dict) -> None:
        super().__init__("On this PC", radius=12, margins=(16, 12, 16, 8))
        self.key = about["model"]
        self._state = about["state"]
        self.place = PlaceRow("Runs on", about)
        self.place.picked.connect(self.place_picked)
        self.body.addWidget(self.place)
        self.body.addWidget(divider())
        stay = ChoiceRow("Stay ready", CHOICES.values(), "", STAY_NOTE)
        self.time = stay.menu
        self.time.setAccessibleName(f"How long {about['name']} stays ready")
        stay.picked.connect(lambda name: self.time_picked.emit({shown: saved for saved, shown in CHOICES.items()}[name]))
        self.body.addWidget(stay)
        self.body.addWidget(divider())
        row = QHBoxLayout()
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(10)
        self.badge = Badge()
        row.addWidget(self.badge, 0, Qt.AlignVCenter)
        self.size = label("", "quiet", wrap=True)
        row.addWidget(self.size, 1)
        self.now = button("Load now", "secondary")
        self.now.setMinimumWidth(110)
        self.now.clicked.connect(lambda: (self.unload_wanted if self._state == LOADED else self.load_wanted).emit())
        row.addWidget(self.now)
        self.body.addLayout(row)
        self.trouble = label("", "quiet", wrap=True)
        self.trouble.setStyleSheet(WARNING)
        self.body.addWidget(self.trouble)
        self.paint(about)

    def paint(self, about: dict) -> None:
        """Shows how the model is now."""
        self._state = state = about["state"]
        self.place.paint(about)
        self.time.setCurrentText(CHOICES[about["keep_loaded"]])
        text, tone = STATES.get(state, ("Not loaded", None))
        self.badge.setText(text)
        self.badge.set_tone(tone)
        self.size.setText(MODELS[self.key].size(about["runs_on"]) + ("." if about["runs_on"] != CARD else ". Games have that much less."))
        self.now.setText("Unload now" if state == LOADED else "Load now")
        self.now.setAccessibleName(f"{'Unload' if state == LOADED else 'Load'} {about['name']} now")
        self.now.setEnabled(state != LOADING)
        self.trouble.setText(about["message"])
        self.trouble.setVisible(bool(about["message"]))
