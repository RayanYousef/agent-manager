"""The list of words the speech model should expect, on the Talking page: see all, add, remove."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ui_widgets import button, label

FROM = {"you": "added by you", "manager": "from the assistant", "workspace": "from your projects"}


class WordsList(QWidget):
    """`words()` gives the list, `on_change(word, action)` gets "add_word" or "remove_word"."""

    added = Signal(str)
    removed = Signal(str)

    def __init__(self, words: Callable[[], list[dict]]) -> None:
        super().__init__()
        self._words = words
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 6)
        column.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.box = QLineEdit()
        self.box.setPlaceholderText("A name or a term, for example AcmeLabs")
        self.box.setMaxLength(80)
        self.box.setAccessibleName("Word to add")
        self.box.returnPressed.connect(self._add)
        line.addWidget(self.box, 1)
        self.add_button = button("Add", "primary")
        self.add_button.setMinimumWidth(92)
        self.add_button.clicked.connect(self._add)
        line.addWidget(self.add_button)
        column.addLayout(line)
        self.list = QListWidget()
        self.list.setMinimumHeight(220)
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setAccessibleName("Words to expect")
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.setMaximumHeight(320)
        column.addWidget(self.list, 1)
        line = QHBoxLayout()
        self.note = label("", "quiet", wrap=True)
        line.addWidget(self.note, 1)
        self.remove_button = button("Remove", "secondary")
        self.remove_button.setMinimumWidth(92)
        self.remove_button.setStyleSheet("QPushButton:disabled { color: #4B5468; background: transparent; border-color: #1E2433; }")
        self.remove_button.clicked.connect(self._remove)
        line.addWidget(self.remove_button)
        column.addLayout(line)
        self.fill("")

    def fill(self, note: str) -> None:
        """Shows the list as it is now, with a line about how much of it is used."""
        chosen = {item.data(Qt.UserRole) for item in self.list.selectedItems()}
        place = self.list.verticalScrollBar().value()
        self.list.clear()
        for entry in self._words():
            item = QListWidgetItem(f"{entry['word']}    ·  {FROM.get(entry['from'], '')}")
            item.setData(Qt.UserRole, entry["word"])
            self.list.addItem(item)
            item.setSelected(entry["word"] in chosen)
        self.list.verticalScrollBar().setValue(place)
        self.note.setText(note)
        self._selected()

    def _selected(self) -> None:
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def _add(self) -> None:
        word = " ".join(self.box.text().split())
        if word:
            self.box.clear()
            self.added.emit(word)

    def _remove(self) -> None:
        for word in [item.data(Qt.UserRole) for item in self.list.selectedItems()]:
            self.removed.emit(word)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Delete and self.list.hasFocus():
            self._remove()
        else:
            super().keyPressEvent(event)
