"""The Models page: the list to choose a model from (both tabs), and the settings of one speech model.

Nothing here knows a particular model. A model that declares options in transcriber.py
(`SPEECH_MODELS`) shows up by itself, with the right control for each option.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QLineEdit, QRadioButton, QVBoxLayout, QWidget

import speech_options
from speech_options import ADVANCED, LISTENING, MAIN, MOST_LETTERS, Option
from transcriber import SPEECH_MODELS
from names import APP_NAME
from place_page import WARNING
from ui_widgets import Badge, Banner, Card, ChoiceRow, Folded, SliderRow, SwitchRow, button, divider, label

TYPING_MS = 700  # a word list is saved this long after the last key
LISTENING_NOTE = (f"{APP_NAME} finds the speech before the model hears it. These two count from the next recording, "
                  "and only while this is your chosen model.")


def changed_options(name: str, saved: dict) -> dict[str, Any]:
    """The options of a model that are not at their default."""
    about = SPEECH_MODELS[name]
    defaults = speech_options.defaults(about.options)
    values = speech_options.values(about.options, saved.get(about.key))
    return {key: value for key, value in values.items() if value != defaults[key]}


def name_and_note(name: str) -> tuple[str, str]:
    """"SenseVoice (fastest)" is shown as a name with a quiet line below it.

    Some names, which are also the saved ones, say "graphics card". Where a model runs is the owner's choice now, so
    that part is left out: the line about its state says where it really is.
    """
    title, _, about = name.partition(" (")
    parts = [part for part in about.rstrip(")").split(", ") if "graphics card" not in part]
    about = ", ".join(parts)
    return title, about[:1].upper() + about[1:]


def list_note(name: str) -> tuple[str, str]:
    """The same for the list of models, which also says what a model costs."""
    title, about = name_and_note(name)
    cost = SPEECH_MODELS[name].cost if name in SPEECH_MODELS else ""
    return title, f"{about}. {cost}" if about and cost else about or cost


def shown_name(name: str) -> str:
    """The same in one line, for a list."""
    title, about = name_and_note(name)
    return f"{title} ({about[:1].lower() + about[1:] if not about.startswith('Arabic') else about})" if about else title


class ModelList(QWidget):
    """One row per model: choose it on the left, open its settings on the right. Opening the settings never chooses it.

    `about(name)` gives the title and the line under it. `picked` gives the name of a model the owner chose. The choice shown follows `set_current`,
    so a model that could not be loaded is not shown as chosen.
    """

    picked = Signal(str)
    settings_wanted = Signal(str)

    def __init__(self, models: list[str], current: str, about: Callable[[str], tuple[str, str]] | None = None,
                 nothing: str = "No speech model is installed. See docs/models.md.") -> None:
        super().__init__()
        self._current = current
        self._about = about or list_note
        self._abouts: dict[str, str] = {}
        self.states: dict[str, Any] = {}
        self._group = QButtonGroup(self)
        self.rows: dict[str, tuple[QRadioButton, Badge, Any]] = {}
        self.settings_buttons: dict[str, Any] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        if not models:
            column.addWidget(label(nothing, "quiet", wrap=True))
        for index, name in enumerate(models):
            if index:
                column.addWidget(divider())
            column.addWidget(self._row(name))
        self.set_current(current)

    def _row(self, name: str) -> QWidget:
        title, about = self._about(name)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(10)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        choose = QRadioButton(title)
        choose.setCursor(Qt.PointingHandCursor)
        choose.setAccessibleName(name)
        choose.clicked.connect(lambda _on=False, name=name: self._clicked(name))
        self._group.addButton(choose)
        texts.addWidget(choose)
        quiet, state = label(about, "quiet", wrap=True), label("", "quiet", wrap=True)
        for line in (quiet, state):
            line.setContentsMargins(30, 0, 0, 0)  # under the name, not under the round button
            texts.addWidget(line)
        state.hide()
        row.addLayout(texts, 1)
        badge = Badge()
        badge.hide()
        row.addWidget(badge, 0, Qt.AlignVCenter)
        settings = button("Settings", "secondary")
        settings.setMinimumWidth(92)
        settings.setAccessibleName(f"Settings of {title}")
        settings.clicked.connect(lambda _on=False, name=name: self.settings_wanted.emit(name))
        row.addWidget(settings)
        holder.mouseReleaseEvent = lambda event, choose=choose: choose.click() if holder.rect().contains(event.position().toPoint()) else None
        self.rows[name] = (choose, badge, quiet)
        self.settings_buttons[name] = settings
        self.states[name] = state
        self._abouts[name] = about
        return holder

    def _clicked(self, name: str) -> None:
        wanted, now = name, self._current
        self.set_current(now)  # until the model is loaded, the old one stays chosen
        if wanted != now:
            self.picked.emit(wanted)

    def current(self) -> str:
        return self._current

    def set_current(self, name: str) -> None:
        self._current = name
        if name in self.rows:
            self.rows[name][0].setChecked(True)

    def set_choosing(self, on: bool) -> None:
        """Off while a model is being loaded. The settings stay reachable."""
        for choose, _badge, _quiet in self.rows.values():
            choose.setEnabled(on)

    def show_states(self, states: dict[str, tuple[str, bool]]) -> None:
        """A second line for each model: how it is now, and whether that is a problem."""
        for name, (text, wrong) in states.items():
            if name in self.states:
                self.states[name].setText(text)
                self.states[name].setStyleSheet(WARNING if wrong else "")
                self.states[name].setVisible(bool(text))

    def paint(self, badges: dict[str, tuple[str, str | None]], saved: dict | None = None) -> None:
        """Shows how each model is used: {name: (text, tone)}, and how many settings of a speech model were changed."""
        for name, (_choose, badge, quiet) in self.rows.items():
            text, tone = badges.get(name, ("", None))
            badge.setText(text)
            badge.set_tone(tone)
            badge.setVisible(bool(text))
            changed = len(changed_options(name, saved)) if saved is not None else 0
            extra = f"  ·  {changed} setting{'s' if changed > 1 else ''} changed" if changed else ""
            quiet.setText(self._abouts[name] + extra)


class ModelSettings(QWidget):
    """The settings of one speech model, with a way back to the list (`back`).

    `saved()` gives the saved options of all models, `on_change(options)` gets them after a change.
    `state(name)` says how that model is used right now, as (text, tone) for the coloured note.
    `adopt(control)` is called for each new slider and list, for the mouse wheel guard.
    `place(key)` makes the card about where the model runs and how long it stays ready, or None for a model without one.
    """

    back = Signal()

    def __init__(self, model: str, saved: Callable[[], dict], on_change: Callable[[dict], None],
                 state: Callable[[str], tuple[str, str]], adopt: Callable[[QWidget], None] = lambda control: None,
                 place: Callable[[str], QWidget | None] = lambda key: None) -> None:
        super().__init__()
        self.model = model
        self._saved, self._on_change, self._state, self._adopt, self._place = saved, on_change, state, adopt, place
        self.place_card: QWidget | None = None
        self._waiting: Callable[[], None] | None = None  # saves the text being typed now
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.timeout.connect(self.flush)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = Card("", radius=12, margins=(16, 12, 16, 12))
        row = QHBoxLayout()
        row.setSpacing(12)
        self.back_button = button("‹  All models", "secondary")
        self.back_button.setAccessibleName("Back to all speech models")
        self.back_button.clicked.connect(self.back)
        row.addWidget(self.back_button)
        self._title = label("", "heading")
        row.addWidget(self._title, 1)
        self.reset_button = button("Reset to defaults", "secondary")
        self.reset_button.setStyleSheet("QPushButton:disabled { color: #4B5468; background: transparent; border-color: #1E2433; }")
        self.reset_button.clicked.connect(self._reset)
        row.addWidget(self.reset_button)
        top.body.addLayout(row)
        top.body.addSpacing(10)
        self._banner = Banner()
        top.body.addWidget(self._banner)
        top.body.addSpacing(8)
        self._note = label("", "quiet", wrap=True)
        top.body.addWidget(self._note)
        column.addWidget(top)
        self._body = QWidget()
        column.addWidget(self._body)
        self._column = column
        self.controls: dict[str, QWidget] = {}
        self._groups: list[tuple[Folded, list[Option], str]] = []
        self.folded: Folded | None = None
        self.rebuild()

    def show_model(self, name: str) -> None:
        """Shows the settings of `name`."""
        if name in SPEECH_MODELS:
            self.flush()
            self.model = name
            self.rebuild()

    def refresh(self) -> None:
        """The use of the model changed: only the note and the reset button follow."""
        if self.model in SPEECH_MODELS:
            self._banner.set(*self._state(self.model))
            self.reset_button.setEnabled(bool(changed_options(self.model, self._saved())))

    def flush(self) -> None:
        """Saves what is still being typed."""
        self._typing.stop()
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            waiting()

    def hideEvent(self, _event) -> None:
        self.flush()

    # ---- building ----

    def rebuild(self) -> None:
        self.flush()
        old, self._body = self._body, QWidget()
        self._column.replaceWidget(old, self._body)
        old.hide()
        old.deleteLater()
        self.controls, self.folded, self.place_card = {}, None, None
        self._groups = []
        column = QVBoxLayout(self._body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.refresh()
        if self.model not in SPEECH_MODELS:
            return
        about = SPEECH_MODELS[self.model]
        self._title.setText(self.model.partition(" (")[0])
        self._note.setText(about.note if about.options else "This model has no settings: it always works the same way.")
        self.place_card = self._place(about.key)
        if self.place_card is not None:
            column.addWidget(self.place_card)
            for menu in self.place_card.findChildren(QComboBox):
                self._adopt(menu)
        values = speech_options.values(about.options, self._saved().get(about.key))
        options = [option for option in about.options if option.group == MAIN]
        if options:
            card = Card("What it writes", radius=12, margins=(16, 12, 16, 8))
            self._fill(card.body, options, values)
            column.addWidget(card)
        for group, title, usual in ((LISTENING, "Finding your speech", "Normal"), (ADVANCED, "Advanced", "Rarely needed. Nothing changed")):
            options = [option for option in about.options if option.group == group]
            if not options:
                continue
            made = Folded(usual, title=title)
            if group == LISTENING:
                made.inside.addWidget(label(LISTENING_NOTE, "quiet", wrap=True))
                made.inside.addSpacing(4)
            else:
                self.folded = made
            self._groups.append((made, options, usual))
            self._fill(made.inside, options, values)
            column.addWidget(made)
        self._show_changed()

    def _show_changed(self) -> None:
        """The heading of a closed group says how many of its settings are not at their default."""
        changed = changed_options(self.model, self._saved())
        for made, options, usual in self._groups:
            named = [option.title for option in options if option.key in changed]
            made.set_value(f"Changed: {', '.join(named)}" if named else usual)

    def _fill(self, column: QVBoxLayout, options: list[Option], values: dict[str, Any]) -> None:
        for index, option in enumerate(options):
            if index:
                column.addWidget(divider())
            column.addWidget(self._row(option, values[option.key]))

    def _row(self, option: Option, value: Any) -> QWidget:
        note = f"{option.note} Default: {option.shown(option.default)}."
        if option.reloads:
            note += " A change loads the model again."
        model = self.model
        change = lambda new: self._change(model, option, new)
        if option.kind == "number":
            row = SliderRow(option.title, note, 0, option.steps, option.step_of(value), lambda step: option.shown(option.number(step)))
            row.picked.connect(lambda step: change(option.number(step)))
            control = row.slider
            self._adopt(control)
        elif option.kind == "choice":
            row = ChoiceRow(option.title, [name for _, name in option.choices], option.shown(value), note)
            row.picked.connect(lambda name: change({shown: known for known, shown in option.choices}[name]))
            control = row.menu
            self._adopt(control)
        elif option.kind == "switch":
            row = SwitchRow(option.title, note, value, below=True)
            row.toggled.connect(change)
            control = row.switch
        else:
            row = QWidget()
            column = QVBoxLayout(row)
            column.setContentsMargins(0, 7, 0, 7)
            column.setSpacing(5)
            column.addWidget(label(option.title, "strong"))
            control = QLineEdit(value)
            control.setPlaceholderText(f"For example: {option.hint}" if option.hint else "")
            control.setMaxLength(MOST_LETTERS)

            def typed(_text: str) -> None:
                self._waiting = lambda: change(control.text())
                self._typing.start(TYPING_MS)

            control.textEdited.connect(typed)
            control.editingFinished.connect(self.flush)
            column.addWidget(control)
            column.addWidget(label(note, "quiet", wrap=True))
        control.setAccessibleName(option.title)
        control.setAccessibleDescription(option.note)
        self.controls[option.key] = control
        return row

    # ---- changes ----

    def _change(self, model: str, option: Option, value: Any) -> None:
        about = SPEECH_MODELS[model]
        before = self._saved()
        after = speech_options.with_value(before, about.key, option, value)
        if after != before:
            self._on_change(after)
        self.refresh()
        if model == self.model:
            self._show_changed()

    def _reset(self) -> None:
        self._typing.stop()
        self._waiting = None
        is_open = self.folded is not None and self.folded.is_open
        self._on_change(speech_options.without_model(self._saved(), SPEECH_MODELS[self.model].key))
        self.rebuild()
        if self.folded is not None:
            self.folded.set_open(is_open)
