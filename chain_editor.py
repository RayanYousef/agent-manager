"""An ordered list the owner edits: which voice or speech model comes next when one cannot be used."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

NOT_HERE = "  (not on this PC)"


class ChainEditor(QWidget):
    """Rows of "1. [choice] up down remove", and "Add a backup" below.

    `options` are what can be used on this PC. An entry that is not among them (taken away since)
    stays in the list, marked, so nothing changes behind the owner's back; it is skipped when used.
    `on_change` gets the whole new list after every change.
    """

    def __init__(self, options: list[str], chain: list[str], on_change: Callable[[list[str]], None], most: int = 5) -> None:
        super().__init__()
        self._options = list(options)
        self._chain = list(chain)
        self._on_change = on_change
        self._most = most
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(6)
        self._build()

    @property
    def chain(self) -> list[str]:
        return list(self._chain)

    def show_chain(self, chain: list[str]) -> None:
        """Follows a change made elsewhere, without reporting it back."""
        if list(chain) != self._chain:
            self._chain = list(chain)
            self._build()

    def _changed(self) -> None:
        self._build()
        self._on_change(list(self._chain))

    def _build(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
            elif item.layout() is not None:
                _clear(item.layout())
        for index, entry in enumerate(self._chain):
            self._rows.addLayout(self._row(index, entry))
        add = QPushButton("+  Add a backup")
        add.setObjectName("secondary")
        add.setCursor(Qt.PointingHandCursor)
        unused = [option for option in self._options if option not in self._chain]
        add.setEnabled(bool(unused) and len(self._chain) < self._most)
        add.setToolTip("Adds the next one to try when everything above cannot be used." if unused
                       else "Everything this PC can use is in the list already.")
        add.clicked.connect(lambda: self._add(unused))
        line = QHBoxLayout()
        line.addWidget(add)
        line.addStretch(1)
        self._rows.addLayout(line)

    def _row(self, index: int, entry: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        number = QLabel(f"{index + 1}.")
        number.setObjectName("rowTitle")
        number.setFixedWidth(18)
        row.addWidget(number)
        menu = QComboBox()
        menu.setMinimumWidth(220)
        menu.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)  # it takes the room there is
        # Each choice once: what other rows hold is left out of this row's menu.
        choices = [option for option in self._options if option == entry or option not in self._chain]
        menu.addItems(choices)
        if entry in choices:
            menu.setCurrentText(entry)
        else:
            menu.insertItem(0, entry + NOT_HERE)
            menu.setCurrentIndex(0)
        menu.setAccessibleName(f"Backup {index + 1}")
        menu.textActivated.connect(lambda text, index=index: self._pick(index, text))
        row.addWidget(menu, 1)
        for text, tip, step, enabled in (("Up", "Try this one earlier", -1, index > 0),
                                         ("Down", "Try this one later", 1, index < len(self._chain) - 1)):
            move = _small(text, tip)
            move.setEnabled(enabled)
            move.clicked.connect(lambda _checked=False, index=index, step=step: self._move(index, step))
            row.addWidget(move)
        remove = _small("Remove", "Take this one out of the list")
        remove.setEnabled(len(self._chain) > 1)
        remove.clicked.connect(lambda _checked=False, index=index: self._remove(index))
        row.addWidget(remove)
        return row

    def _pick(self, index: int, text: str) -> None:
        if text.endswith(NOT_HERE) or text == self._chain[index]:
            return
        self._chain[index] = text
        self._changed()

    def _move(self, index: int, step: int) -> None:
        other = index + step
        self._chain[index], self._chain[other] = self._chain[other], self._chain[index]
        self._changed()

    def _remove(self, index: int) -> None:
        del self._chain[index]
        self._changed()

    def _add(self, unused: list[str]) -> None:
        if unused and len(self._chain) < self._most:
            self._chain.append(unused[0])
            self._changed()


def _small(text: str, tip: str) -> QPushButton:
    made = QPushButton(text)
    made.setObjectName("secondary")
    made.setCursor(Qt.PointingHandCursor)
    made.setMinimumWidth(56)
    made.setStyleSheet("QPushButton:disabled { color: #4B5468; background: transparent; border-color: #1E2433; }")
    made.setToolTip(tip)
    made.setAccessibleName(tip)
    return made


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())
