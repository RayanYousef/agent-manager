"""Processor or graphics card: the choice for one model, in the settings of that model."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from model_memory import PLACES
from ui_widgets import CONTROL_WIDTH, Menu, label

WARNING = "color: #F0B45A; font-size: 12px;"


class PlaceRow(QWidget):
    """One line: a title on the left, where the model runs on the right, and below it what that means.

    A model that can run in one place only says so, without a list. `picked` gives the place the owner chose.
    `about` comes from ModelMemory.describe.
    """

    picked = Signal(str)

    def __init__(self, title: str, about: dict) -> None:
        super().__init__()
        self.menu: Menu | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 8, 0, 8)
        column.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label(title, "strong"))
        row.addStretch(1)
        places = [PLACES[place] for place in about["can_run_on"]]
        if len(places) > 1:
            self.menu = Menu()
            self.menu.setFixedWidth(CONTROL_WIDTH)
            self.menu.addItems(places)
            self.menu.setAccessibleName(f"Where {about['name']} runs")
            self.menu.setAccessibleDescription(about["place_note"])
            self.menu.textActivated.connect(lambda name: self.picked.emit({shown: place for place, shown in PLACES.items()}[name]))
            row.addWidget(self.menu)
        else:
            row.addWidget(label(f"{places[0]} only", "quiet"))
        column.addLayout(row)
        column.addWidget(label(about["place_note"], "quiet", wrap=True))
        self.trouble = label("", "quiet", wrap=True)
        self.trouble.setStyleSheet(WARNING)
        column.addWidget(self.trouble)
        self.paint(about)

    def paint(self, about: dict) -> None:
        if self.menu is not None:
            self.menu.setCurrentText(PLACES[about["chosen_place"]])
        self.trouble.setText(about["place_message"])
        self.trouble.setVisible(bool(about["place_message"]))
