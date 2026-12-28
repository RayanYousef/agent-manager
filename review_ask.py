"""Questions to the helper, answered where they are asked: under a point, or in the note on a marked part.

The owner asks, a program with a helper answers a moment later (reviews.py, `ask`), and the words come in while it writes. Nothing
here is an answer to the point or an approval. When the helper does not know or failed, the question can go to the session, or to the
program of the board.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import reviews
from review_parts import GHOST, PLAIN, VIOLET, Box, Pill, named, text

FIRST_HINT = "What do you want to know? Type it or say it, then press Enter"
NEXT_HINT = "Ask more about this, then press Enter"
READS = "The helper is reading…"


class Asker:
    """What a point or a note needs to ask about its request. `refresh` draws the window after a click."""

    def __init__(self, store: reviews.ReviewStore, request_id: str, refresh: Callable[[], None]) -> None:
        self._store, self._id, self._refresh = store, request_id, refresh

    def can(self) -> bool:
        return self._store.requests.get(self._id, {}).get("state") == reviews.WAITING and self._store.helper()

    def ask(self, kind: str, key: str, words: str) -> bool:
        asked = bool(self._store.ask(self._id, kind, key, words))
        if asked:
            self._refresh()
        return asked

    def pass_on(self, question: str, to: str) -> None:
        self._store.pass_on(self._id, question, to)
        self._refresh()

    def others(self) -> list[tuple[str, str]]:
        """Who else can be asked, with the words for the button."""
        names = {reviews.SESSION: "the session", reviews.MANAGER: self._store.program}
        return [(to, names[to]) for to in self._store.can_pass(self._store.requests[self._id])] if self._id in self._store.requests else []

    def typed(self, kind: str, key: str) -> str:
        return self._store.typing.get((self._id, kind, key), "")

    def type(self, kind: str, key: str, words: str) -> None:
        if words.strip():
            self._store.typing[self._id, kind, key] = words
        else:
            self._store.typing.pop((self._id, kind, key), None)


class _Said(QWidget):
    """One question and its answer. Only what changed is written again."""

    def __init__(self, question: dict) -> None:
        super().__init__()
        self._question: dict = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        if question["question"] != reviews.EXPLAIN:
            column.addWidget(text(named("You asked", question["question"]), "soft", select=True))
        self._answer = text("", "body", select=True)
        self._state = text("", "small")
        self._problem = text("", "warn")
        for made in (self._answer, self._state, self._problem):
            made.hide()
            column.addWidget(made)

    def show_state(self, question: dict, name: Callable[[str], str]) -> None:
        if question is self._question:
            return
        self._question = question
        self._answer.setText(question["answer"])
        self._answer.setVisible(bool(question["answer"]))
        waits, failed = reviews.pending(question), question["state"] == reviews.FAILED
        passed = question.get("passed", "")
        state = f"This question went to {name(passed)}. The answer comes from there." if passed else (READS if not question["answer"] else "The helper is writing…") if waits else ""
        problem = f"No answer: {question.get('why', '')}" if failed else "The helper is not sure about this." if question.get("unsure") else ""
        for made, words in ((self._state, state), (self._problem, problem)):
            made.setText(words)
            made.setVisible(bool(words))


class Asking(QWidget):
    """All questions about one thing below each other, and a box for the next one."""

    grew = Signal()

    def __init__(self, asker: Asker, kind: str, key: str, about: str, scale: float = 1, most: int = 0) -> None:
        """`about`: the words it is about, for a screen reader. `most`: from this height on the answers scroll."""
        super().__init__()
        self._asker, self._kind, self._key, self._most = asker, kind, key, most
        self._questions: list[dict] = []
        self._rows: dict[str, _Said] = {}
        self._next = False  # the owner pressed Enter while the helper still wrote
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self._thread = QWidget()
        self._said = QVBoxLayout(self._thread)
        self._said.setContentsMargins(0, 0, 4 if most else 0, 0)
        self._said.setSpacing(12)
        self._area: QScrollArea | None = None
        if most:
            self._area = QScrollArea()
            self._area.setWidgetResizable(True)
            self._area.setFrameShape(QFrame.NoFrame)
            self._area.setFocusPolicy(Qt.NoFocus)
            self._area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self._area.viewport().setAutoFillBackground(False)
            self._area.setWidget(self._thread)
            self._thread.setAutoFillBackground(False)
        column.addWidget(self._area or self._thread)
        pill = lambda words, look: Pill(words, look, high=round(27 * scale), size=12 * scale, keyboard=True)
        others = QHBoxLayout()
        others.setSpacing(6)
        self._again = pill("Try again", PLAIN)
        self._again.clicked.connect(lambda _on=False: self._asker.ask(self._kind, self._key, self._questions[-1]["question"]))
        others.addWidget(self._again)
        self._others: dict[str, Pill] = {}
        for to, name in asker.others():
            made = self._others[to] = pill(f"Ask {name}", GHOST)
            made.setToolTip(f"Gives this question to {name} now. It approves nothing")
            made.clicked.connect(lambda _on=False, to=to: self._asker.pass_on(self._questions[-1]["id"], to))
            others.addWidget(made)
        others.addStretch(1)
        self._bar = QWidget()
        others.setContentsMargins(0, 0, 0, 0)
        self._bar.setLayout(others)
        column.addWidget(self._bar)
        self._writing = QWidget()
        row = QHBoxLayout(self._writing)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.box = Box(asker.typed(kind, key), NEXT_HINT, f"A question about: {about}", 120)
        self.box.written.connect(lambda words: self._asker.type(self._kind, self._key, words))
        self.box.done.connect(self.ask)
        row.addWidget(self.box, 1)
        self.button = Pill("Ask", VIOLET, high=round(34 * scale), size=13 * scale, keyboard=True)
        self.button.clicked.connect(lambda _on=False: self.ask())
        row.addWidget(self.button, 0, Qt.AlignTop)
        column.addWidget(self._writing)
        for made in (self, self._bar, self._writing):
            made.setMinimumWidth(1)  # else a narrow window measures the answers for the width of the buttons, and cuts them off

    def ask(self) -> None:
        """What stands in the box. While the helper still writes, it is asked right after that."""
        words = self.box.toPlainText().strip()
        self._next = bool(words) and bool(self._questions) and reviews.pending(self._questions[-1])
        if words and not self._next:
            self.box.start("")
            if not self._asker.ask(self._kind, self._key, words):
                self.box.start(words)
                self._asker.type(self._kind, self._key, words)

    def show_state(self, questions: list[dict]) -> None:
        names = dict(self._asker.others())
        for key in [key for key in self._rows if key not in {each["id"] for each in questions}]:
            row = self._rows.pop(key)
            row.hide()
            self._said.removeWidget(row)
            row.deleteLater()
        for each in questions:
            if each["id"] not in self._rows:
                row = self._rows[each["id"]] = _Said(each)
                self._said.addWidget(row)
                row.show()
            self._rows[each["id"]].show_state(each, lambda to: names.get(to, "somebody else"))
        self._questions, can = questions, self._asker.can()
        last = questions[-1] if questions else None
        free = can and last is not None and not reviews.pending(last) and not last.get("passed")
        self._again.setVisible(free and last["state"] == reviews.FAILED)
        for made in self._others.values():
            made.setVisible(free)
        self._bar.setVisible(free)
        self._writing.setVisible(can)
        self._fit()
        for layout in (*(row.layout() for row in self._rows.values()), self._said, self.layout()):
            layout.activate()  # each tells the one around it now. Qt would do it one after the other, and draw half an answer meanwhile
        self.grew.emit()
        if self._next and can and last is not None and not reviews.pending(last):
            self._next = False
            self.ask()

    def _fit(self) -> None:
        if self._area is None:
            return
        self._thread.layout().activate()
        wide = max(120, self.width())
        high = self._thread.layout().totalHeightForWidth(wide - 8) if self._thread.layout().hasHeightForWidth() else self._thread.sizeHint().height()
        self._area.setFixedHeight(min(self._most, high + 2))
        if high > self._most and self._questions and reviews.pending(self._questions[-1]):
            self._thread.resize(self._thread.width(), high)
            self._area.verticalScrollBar().setValue(self._area.verticalScrollBar().maximum())  # the newest words

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != self.width():
            self._fit()
