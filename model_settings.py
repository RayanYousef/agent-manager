"""The Model settings page: the settings of one speech model at a time, drawn from what the model declares.

Nothing here knows a particular model. A model that declares options in transcriber.py
(`SPEECH_MODELS`) shows up by itself, with the right control for each option.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QSlider, QVBoxLayout, QWidget

import speech_options
from speech_options import ADVANCED, LISTENING, MAIN, MOST_LETTERS, Option
from transcriber import SPEECH_MODELS
from ui_widgets import Banner, Card, Switch, button, divider, label

TYPING_MS = 700  # a word list is saved this long after the last key
CARDS = ((MAIN, "What it writes"), (LISTENING, "Finding your speech"))
LISTENING_NOTE = ("Voice Hub finds the speech in the sound before the model hears it. These two count from the next "
                  "recording, and only while this is your chosen model, not when it steps in as a fallback.")


class ModelSettings(QWidget):
    """`saved()` gives the saved options of all models, `on_change(options)` gets them after a change.

    `state(name)` says how that model is used right now, as (text, tone) for the coloured note.
    `adopt(control)` is called for each new slider and list, for the mouse wheel guard.
    """

    def __init__(self, models: list[str], chosen: str, saved: Callable[[], dict], on_change: Callable[[dict], None],
                 state: Callable[[str], tuple[str, str]], adopt: Callable[[QWidget], None] = lambda control: None) -> None:
        super().__init__()
        self._saved, self._on_change, self._state, self._adopt = saved, on_change, state, adopt
        self._advanced_open = False
        self._waiting: Callable[[], None] | None = None  # saves the text being typed now
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.timeout.connect(self.flush)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = Card("", radius=12, margins=(16, 12, 16, 12))
        row = QHBoxLayout()
        row.addWidget(label("Settings of", "rowTitle"))
        row.addStretch(1)
        self.menu = QComboBox()
        self.menu.setMinimumWidth(360)
        self.menu.setAccessibleName("Speech model whose settings are shown")
        self.menu.addItems(models)
        if chosen in models:
            self.menu.setCurrentText(chosen)
        self.menu.currentTextChanged.connect(lambda _name: self.rebuild())
        row.addWidget(self.menu)
        top.body.addLayout(row)
        top.body.addSpacing(10)
        self._banner = Banner()
        top.body.addWidget(self._banner)
        top.body.addSpacing(10)
        last = QHBoxLayout()
        last.setSpacing(12)
        self._note = label("", "rowSub", wrap=True)
        last.addWidget(self._note, 1)
        self.reset_button = button("Reset to defaults", "secondary")
        self.reset_button.setStyleSheet("QPushButton:disabled { color: #4B5468; background: transparent; border-color: #1E2433; }")
        self.reset_button.clicked.connect(self._reset)
        last.addWidget(self.reset_button)
        top.body.addLayout(last)
        column.addWidget(top)
        self._body = QWidget()
        column.addWidget(self._body)
        self._column = column
        self.controls: dict[str, QWidget] = {}
        self.rebuild()

    @property
    def model(self) -> str:
        return self.menu.currentText()

    def show_model(self, name: str) -> None:
        """Shows the settings of `name`, or draws them again when they are shown already."""
        if name != self.model and self.menu.findText(name) >= 0:
            self.menu.setCurrentText(name)
        else:
            self.refresh()

    def refresh(self) -> None:
        """The use of the model changed: only the note and the reset button follow."""
        if not self.model:
            self._banner.set("No speech model is installed. See docs/models.md.", "warning")
            self.reset_button.setEnabled(False)
            return
        self._banner.set(*self._state(self.model))
        self.reset_button.setEnabled(bool(self._own()))

    def flush(self) -> None:
        """Saves what is still being typed."""
        self._typing.stop()
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            waiting()

    def hideEvent(self, _event) -> None:
        self.flush()

    # ---- building ----

    def _own(self) -> dict[str, Any]:
        """The changed values of the model shown."""
        about = SPEECH_MODELS[self.model]
        values = speech_options.values(about.options, self._saved().get(about.key))
        return {key: value for key, value in values.items() if value != speech_options.defaults(about.options)[key]}

    def rebuild(self) -> None:
        self.flush()
        old, self._body = self._body, QWidget()
        self._column.replaceWidget(old, self._body)
        old.hide()
        old.deleteLater()
        self.controls = {}
        column = QVBoxLayout(self._body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.refresh()
        if not self.model:
            return
        about = SPEECH_MODELS[self.model]
        self._note.setText(about.note if about.options else "This model has no settings: it always works the same way.")
        values = speech_options.values(about.options, self._saved().get(about.key))
        for group, title in CARDS:
            options = [option for option in about.options if option.group == group]
            if options:
                card = Card(title, radius=12, margins=(16, 12, 16, 10))
                if group == LISTENING:
                    card.body.addWidget(label(LISTENING_NOTE, "rowSub", wrap=True))
                    card.body.addSpacing(8)
                self._fill(card, options, values)
                column.addWidget(card)
        advanced = [option for option in about.options if option.group == ADVANCED]
        if advanced:
            card = Card("Advanced", radius=12, margins=(16, 12, 16, 10))
            head = QHBoxLayout()
            changed = sum(values[option.key] != option.default for option in advanced)
            head.addWidget(label("Rarely needed." + (f" {changed} changed." if changed else ""), "rowSub"), 1)
            toggle = button("", "secondary")
            head.addWidget(toggle)
            card.body.addLayout(head)
            inside = Card("", margins=(0, 8, 0, 0))
            inside.paintEvent = lambda _event: None  # only a holder: the card around it is the panel
            self._fill(inside, advanced, values)
            card.body.addWidget(inside)

            def show(is_open: bool) -> None:
                self._advanced_open = is_open
                inside.setVisible(is_open)
                toggle.setText("Hide" if is_open else "Show")
                toggle.setAccessibleName("Hide the advanced settings" if is_open else "Show the advanced settings")

            toggle.clicked.connect(lambda: show(not self._advanced_open))
            show(self._advanced_open)
            self.advanced_button = toggle
            column.addWidget(card)

    def _fill(self, card: Card, options: list[Option], values: dict[str, Any]) -> None:
        for index, option in enumerate(options):
            if index:
                card.body.addSpacing(8)
                card.body.addWidget(divider())
                card.body.addSpacing(8)
            card.body.addWidget(self._row(option, values[option.key]))

    def _row(self, option: Option, value: Any) -> QWidget:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(12)
        title = label(option.title, "strong")
        head.addWidget(title)
        column.addLayout(head)
        model = self.model

        if option.kind == "number":
            shown = label(option.shown(value), "value")
            head.addStretch(1)
            head.addWidget(shown)
            line = QHBoxLayout()
            line.setSpacing(10)
            control = QSlider(Qt.Horizontal)
            control.setRange(0, option.steps)
            control.setPageStep(1)
            control.setValue(option.step_of(value))

            def moved(step: int) -> None:
                shown.setText(option.shown(option.number(step)))
                if not control.isSliderDown():  # while it is dragged, only the number follows
                    self._change(model, option, option.number(step))

            control.valueChanged.connect(moved)
            control.sliderReleased.connect(lambda: self._change(model, option, option.number(control.value())))
            line.addWidget(label(option.shown(option.number(0)), "tick"))
            line.addWidget(control, 1)
            line.addWidget(label(option.shown(option.number(option.steps)), "tick"))
            column.addLayout(line)
            self._adopt(control)
        elif option.kind == "choice":
            control = QComboBox()
            control.setFixedWidth(220)
            for known, name in option.choices:
                control.addItem(name, known)
            control.setCurrentIndex(control.findData(value))
            control.activated.connect(lambda _index: self._change(model, option, control.currentData()))
            head.addStretch(1)
            head.addWidget(control)
            self._adopt(control)
        elif option.kind == "switch":
            control = Switch(value)
            control.toggled.connect(lambda on: self._change(model, option, on))
            head.addStretch(1)
            head.addWidget(control)
        else:
            control = QLineEdit(value)
            control.setPlaceholderText(f"For example: {option.hint}" if option.hint else "")
            control.setMaxLength(MOST_LETTERS)

            def typed(_text: str) -> None:
                self._waiting = lambda: self._change(model, option, control.text())
                self._typing.start(TYPING_MS)

            control.textEdited.connect(typed)
            control.editingFinished.connect(self.flush)
            column.addWidget(control)
        control.setAccessibleName(option.title)
        control.setAccessibleDescription(option.note)
        self.controls[option.key] = control
        column.addWidget(label(option.note, "rowSub", wrap=True))
        extra = f"Default: {option.shown(option.default)}."
        if option.reloads:
            extra += " A change loads the model again, which takes a few seconds."
        column.addWidget(label(extra, "tick", wrap=True))
        return holder

    # ---- changes ----

    def _change(self, model: str, option: Option, value: Any) -> None:
        about = SPEECH_MODELS[model]
        before = self._saved()
        after = speech_options.with_value(before, about.key, option, value)
        if after != before:
            self._on_change(after)
        self.refresh()

    def _reset(self) -> None:
        self._typing.stop()
        self._waiting = None
        self._on_change(speech_options.without_model(self._saved(), SPEECH_MODELS[self.model].key))
        self.rebuild()
