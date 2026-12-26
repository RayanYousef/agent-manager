"""The settings of one voice model on the Models page, in the same shape as those of a speech model."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from ui_widgets import Banner, Card, button, label


class VoiceModelSettings(QWidget):
    """What a voice model is, what it costs, where it runs and how long it stays ready. Opening it chooses nothing.

    `note(source)` says what it is. `place(source)` makes the card for its settings, or None for a model without one.
    `adopt(control)` is called for each new list, for the mouse wheel guard. The window fills `cost`.
    """

    back = Signal()

    def __init__(self, note: Callable[[str], str], place: Callable[[str], QWidget | None],
                 adopt: Callable[[QWidget], None] = lambda control: None) -> None:
        super().__init__()
        self.source = ""
        self.place_card: QWidget | None = None
        self._note, self._place, self._adopt = note, place, adopt
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(8)
        top = Card("", radius=12, margins=(16, 12, 16, 12))
        row = QHBoxLayout()
        row.setSpacing(12)
        self.back_button = button("‹  All models", "secondary")
        self.back_button.setAccessibleName("Back to all voice models")
        self.back_button.clicked.connect(self.back)
        row.addWidget(self.back_button)
        self._title = label("", "heading")
        row.addWidget(self._title, 1)
        top.body.addLayout(row)
        top.body.addSpacing(10)
        self.about = label("", "quiet", wrap=True)
        top.body.addWidget(self.about)
        top.body.addSpacing(8)
        self.cost = Banner()
        top.body.addWidget(self.cost)
        self._column.addWidget(top)

    def show_model(self, source: str) -> None:
        self.source = source
        self._title.setText(source)
        self.about.setText(self._note(source))
        old, self.place_card = self.place_card, self._place(source)
        if old is not None:
            self._column.removeWidget(old)
            old.hide()
            old.deleteLater()
        if self.place_card is not None:
            self._column.addWidget(self.place_card)
            for menu in self.place_card.findChildren(QComboBox):
                self._adopt(menu)
