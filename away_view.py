"""While you were away: what waits for the owner's decision, what finished or failed, and messages they did not get.

It opens with a click on the round sign (away_sign.py). When it closes, its news count as seen; decisions stay. A question of the
board is here from the moment it is asked until it is answered, wherever the owner answers it. What they set aside or left for
later is folded at the bottom. What they dismissed is gone, with a line to undo it for a few seconds.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import reviews
from assistant_window import Flow
from directions import apart
from assistant_board import Who
from review_parts import (ASIDE_SAYS, DISMISS_SAYS, GHOST, LATER_SAYS, LINE, PLAIN, RED, SEND, SHADE, Box, Frame, Pill, WhoLine, clock, empty, ended_words, later_menu,
                          line, named, several, text, tip)

SIZE = QSize(540, 620)
LONG = 260  # letters of a message shown at first
FAILED = {"failed": "Failed", "blocked": "Blocked"}
MOST_AWAY = 20  # so many are listed here; the review window has all requests


class Decision(QFrame):
    """A question of the board, or a request for the review window."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("card")
        self.done = self.now = False
        self.choices: list[Pill] = []
        self.details: Callable[[], None] | None = None

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#4ADE80" if self.done else "#FFAA32"))
        p.drawRoundedRect(1, 12, 3, self.height() - 24, 1.5, 1.5)
        if self.now:
            p.setPen(QPen(QColor(LINE), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 11, 11)


class AwayView(Frame):
    answered = Signal(str, str, str)  # the question, the choice, the details
    review = Signal(str)  # open this request
    task = Signal(str)  # open the session of this task
    not_now = Signal()
    put = Signal(str, str)  # a question ("q:" and its id) or a request, and what to do: "aside", "wait-again", "dismiss", "undo", or when it comes up again
    closed = Signal(list)  # the keys of the news that was in it

    def __init__(self) -> None:
        super().__init__("while you were away", QSize(520, 300))  # as wide as the buttons of a request in one row
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)  # it comes only with a click
        self.setFocusPolicy(Qt.StrongFocus)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.setContentsMargins(0, 5, 0, 5)
        titles.addWidget(text("While you were away", "windowTitle", wrap=False))
        self.span = text("", "clock", wrap=False)
        titles.addWidget(self.span)
        self.head.addLayout(titles)
        self.head.addStretch(1)
        not_now = Pill("Not now", PLAIN, high=30, keyboard=True)
        not_now.setToolTip("Closes this. Everything in it stays new")
        not_now.clicked.connect(lambda _on=False: self.not_now.emit())
        self.head.addWidget(not_now)
        self.head.addWidget(self.close_button)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFocusPolicy(Qt.NoFocus)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.viewport().setAutoFillBackground(False)
        holder = QWidget()
        area.setWidget(holder)
        holder.setAutoFillBackground(False)
        self._area = area
        self._column = QVBoxLayout(holder)
        self._column.setContentsMargins(16, 12, 14, 16)
        self._column.setSpacing(9)
        self.outer.addWidget(area, 1)
        self.outer.addWidget(line())
        foot = QHBoxLayout()
        foot.setContentsMargins(16, 8, 30, 8)
        self.waiting = text("", "small", wrap=False)
        foot.addWidget(self.waiting)
        foot.addStretch(1)
        foot.addWidget(text("↑ ↓ move     1–9 pick     Esc close", "small", wrap=False))
        self.outer.addLayout(foot)
        self.keys: list[str] = []  # of the news in it
        self.cards: list[Decision] = []
        self._at = 0  # the decision the keys work on
        self._notes: dict[str, str] = {}  # details typed for a question that is not answered yet
        self._boxes: dict[str, Box] = {}
        self._answers: dict[str, tuple[dict, str]] = {}  # questions answered here: they stay in view until it closes
        self._wide: set[str] = set()  # long messages the owner opened
        self._shown: tuple = ()
        self.last: list[dict] = []  # finished requests, shown when nothing waits
        self.away: list[dict] = []  # what the owner put away: "key", "title", "who", "more", "at", "words" and "look" of its label
        self.dismissed: list[dict] = []  # what they dismissed a moment ago: "key" and "title"
        self._unfolded = False

    # ---- what is in it ----

    def fill(self, span: str, questions: list[dict], sent: dict[str, str], problems: dict[str, str], notes: bool,
             requests: list[dict], tasks: list[dict], messages: list[dict], keys: list[str]) -> None:
        """`sent`: the choice that is on its way per question. `problems`: why an answer was not sent. `notes`: the program takes details."""
        for question in questions:
            if question["id"] in sent:
                label = next((choice["label"] for choice in question.get("choices", []) if choice["id"] == sent[question["id"]]), "")
                self._answers[question["id"]] = (question, label)
            elif question["id"] in self._answers:
                del self._answers[question["id"]]  # nothing came of it: it can be answered again
        open_ids = {question["id"] for question in questions}
        done = [entry[0] for key, entry in self._answers.items() if key not in open_ids]
        self.keys = list(dict.fromkeys(self.keys + keys)) if self.isVisible() else keys
        cards: dict[str, tuple[list[dict], list[dict]]] = {}  # of each session everything together, the requests in their order
        for at, each in [(0, request) for request in requests] + [(1, question) for question in done + questions]:
            cards.setdefault(self.card(each), ([], []))[at].append(each)
        shown = (span, notes, repr(done + questions), repr(self._answers), repr(problems),
                 repr([(request["id"], request["version"], reviews.progress(request), reviews.who(request)) for request in requests]), repr(tasks), repr(messages), repr(self._wide),
                 [(request["id"], request["state"], reviews.who(request)) for request in self.last], repr(self.away), repr(self.dismissed), self._unfolded)
        if shown == self._shown:
            return
        self._shown = shown
        writing = next((key for key, box in self._boxes.items() if box.hasFocus()), "")
        self.span.setText(span)
        self.span.setVisible(bool(span))
        empty(self._column)
        self.cards, self._boxes = [], {}
        count = sum(1 for wanted, asked in cards.values() if wanted or any(question["id"] not in self._answers for question in asked))
        self.waiting.setText(f"{several(count, 'decision')} waiting" if count else "Nothing waits for a decision")
        for each in self.dismissed:
            self._add_dismissed(each)
        if done or questions or requests:
            self._heading("NEEDS YOU" if count else "ANSWERED", f"{count} waiting" if count else "", count > 0)
        for wanted, asked in cards.values():
            self._add_card(wanted, asked, notes, problems)
        if tasks:
            self._heading("FINISHED AND FAILED", str(len(tasks)))
            self._list([self._task(task) for task in tasks])
        if messages:
            self._heading("MESSAGES", str(len(messages)))
            self._list([self._message(message) for message in messages])
        if not (done or questions or requests or tasks or messages):
            self._column.addWidget(text("Nothing new. You have seen everything.", "soft"))
        if self.last and not (questions or requests):
            self._heading("LAST REQUESTS", "")
            self._list([self._finished(request) for request in self.last])
        if self.away:
            self._add_away()
        self._column.addStretch(1)
        self._mark(min(self._at, max(0, len(self.cards) - 1)))
        if writing in self._boxes:
            self._boxes[writing].setFocus(Qt.OtherFocusReason)
            self._boxes[writing].moveCursor(self._boxes[writing].textCursor().MoveOperation.End)

    def _heading(self, words: str, right: str, needs: bool = False) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(2, 4, 2, 0)
        row.addWidget(text(words, "captionNeeds" if needs else "caption", wrap=False))
        row.addStretch(1)
        row.addWidget(text(right, "clock", wrap=False))
        self._column.addLayout(row)

    @staticmethod
    def _facts(who: Who, about: str, at: int, now: bool = False) -> QVBoxLayout:
        """Who asks, in a line of its own, and below it through whom and about which task."""
        column, row = QVBoxLayout(), QHBoxLayout()
        column.setSpacing(1)
        row.setSpacing(7)
        row.addWidget(WhoLine(who), 1)
        if now:
            row.addWidget(text("Now", "chipWarn", wrap=False))
        if at:
            row.addWidget(text(clock(at), "clock", wrap=False))
        column.addLayout(row)
        if about := apart([part for part in (f"Through {who.by}" if who.by else "", about) if part], "  ·  "):
            column.addWidget(text(about, "small"))
        return column

    def _add_dismissed(self, about: dict) -> None:
        box = QFrame()
        box.setObjectName("noteBox")
        row = QHBoxLayout(box)
        row.setContentsMargins(13, 6, 8, 6)
        title = " ".join(about["title"].split())
        row.addWidget(text(f"“{title if len(title) <= 60 else title[:59].rstrip() + '…'}” is dismissed.", "soft"), 1)
        undo = Pill("Undo", PLAIN, high=28, size=12, keyboard=True)
        undo.clicked.connect(lambda _on=False, key=about["key"]: self.put.emit(key, "undo"))
        row.addWidget(undo)
        self._column.addWidget(box)

    def _card(self) -> tuple[Decision, QVBoxLayout]:
        card = Decision()
        column = QVBoxLayout(card)
        column.setContentsMargins(16, 11, 13, 12)
        column.setSpacing(8)
        self.cards.append(card)
        self._column.addWidget(card)
        return card, column

    card: Callable[[dict], str] = staticmethod(lambda about: about["id"])  # the session something belongs to

    def _add_card(self, requests: list[dict], questions: list[dict], notes: bool, problems: dict[str, str]) -> None:
        """All that one session wants: its questions with their buttons, then its requests for the review window."""
        card, column = self._card()
        first = (questions or requests)[0]
        parts, tasks = [*questions, *requests], list(dict.fromkeys(task for each in [*questions, *requests] if (task := each.get("task"))))
        column.addLayout(self._facts(first["who"] if questions else reviews.who(first), apart(tasks, "  ·  "),
                                     max(each.get("updated") or each.get("at", 0) for each in parts), any(each.get("now") for each in requests)))
        open_now = [question for question in questions if question["id"] not in self._answers]
        card.done = not open_now and not requests
        foot = QHBoxLayout()
        for at, each in enumerate(parts):
            if at:
                column.addWidget(line())
            if at < len(questions):
                self._add_question(card, column, foot if len(open_now) == 1 else None, each, notes, problems.get(each["id"], ""))
            else:
                self._add_request(card, column, each)
        if not card.done:
            self._add_leaving(foot, f"q:{open_now[0]['id']}" if open_now else requests[0]["id"])
            column.addLayout(foot)

    def _add_request(self, card: Decision, column: QVBoxLayout, request: dict) -> None:
        done, total = reviews.progress(request)
        column.addWidget(text(request["title"], "point"))
        if request.get("updated"):
            column.addWidget(text(f"New version from {clock(request['updated'])}", "small"))
        words = f"Go on, {total - done} left" if 0 < done < total else "Check and send" if total and done == total else f"Open the {several(total, 'question')}" if total else "Open the plan" if request.get("plan") else "Open the report"
        button = Pill(words, SEND, "open", high=36, size=14, keyboard=True)
        button.clicked.connect(lambda _on=False, key=request["id"]: self.review.emit(key))
        card.choices.append(button)
        column.addWidget(button, 0, Qt.AlignLeft)

    def _add_leaving(self, row: QHBoxLayout, key: str) -> None:
        """"Later", "Set aside" and "Dismiss", at the right of a decision."""
        row.setSpacing(6)
        row.addStretch(1)
        later, aside, dismiss = (Pill(words, GHOST, high=28, size=12, keyboard=True, opens=words == "Later") for words in ("Later", "Set aside", "Dismiss"))
        later.clicked.connect(lambda _on=False: later_menu(self, lambda wanted: self.put.emit(key, wanted)).popup(later.mapToGlobal(QPoint(0, later.height()))))
        aside.clicked.connect(lambda _on=False: self.put.emit(key, "aside"))
        dismiss.clicked.connect(lambda _on=False: self.put.emit(key, "dismiss"))
        for made, says in ((later, LATER_SAYS), (aside, ASIDE_SAYS), (dismiss, DISMISS_SAYS)):
            made.setToolTip(tip(says))
            row.addWidget(made)

    def _add_away(self) -> None:
        fold = Pill(f"Later and set aside  {len(self.away)}", GHOST, "down" if self._unfolded else "next", high=30, size=12, keyboard=True)
        fold.clicked.connect(lambda _on=False: self._fold())
        self._column.addWidget(fold, 0, Qt.AlignLeft)
        if not self._unfolded:
            return
        self._list([self._put_away(each) for each in self.away[:MOST_AWAY]])
        if len(self.away) > MOST_AWAY:
            self._column.addWidget(text(f"and {len(self.away) - MOST_AWAY} more in the review window", "small"))

    def _fold(self) -> None:
        self._unfolded = not self._unfolded
        self.refill()

    def _put_away(self, about: dict) -> QWidget:
        made, key = QWidget(), about["key"]
        column = QVBoxLayout(made)
        column.setContentsMargins(13, 9, 13, 9)
        column.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(text(about["words"], about["look"], wrap=False), 0, Qt.AlignTop)
        head.addWidget(text(about["title"], "name"), 1)
        head.addWidget(text(clock(about["at"]), "clock", wrap=False), 0, Qt.AlignTop)
        column.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(WhoLine(about["who"], 12), 1)
        if about["open"]:
            back = Pill("Put back", GHOST, high=28, size=12, keyboard=True)
            back.setToolTip("It waits for you again")
            back.clicked.connect(lambda _on=False: self.put.emit(key, "wait-again"))
            row.addWidget(back)
        if not key.startswith("q:"):
            button = Pill("Open", GHOST, "open", high=28, size=12, keyboard=True)
            button.clicked.connect(lambda _on=False: self.review.emit(key))
            row.addWidget(button)
        dismiss = Pill("Dismiss", GHOST, high=28, size=12, keyboard=True)
        dismiss.setToolTip(tip(DISMISS_SAYS))
        dismiss.clicked.connect(lambda _on=False: self.put.emit(key, "dismiss"))
        row.addWidget(dismiss)
        column.addLayout(row)
        if about["more"]:
            column.addWidget(text(about["more"], "small"))
        return made

    def _add_question(self, card: Decision, column: QVBoxLayout, foot: QHBoxLayout | None, question: dict, notes: bool, problem: str) -> None:
        """`foot`: the last row of the card. Without it the question is one of several, and has a row of its own."""
        key = question["id"]
        column.addWidget(text(question.get("text") or question["title"], "point"))
        listed = [detail for detail in question.get("details", []) if detail and detail not in question.get("text", "")]
        if listed:
            column.addWidget(text("\n".join(f"•  {detail}" for detail in listed), "soft"))
        if key in self._answers:
            column.addWidget(text(named("Answered", self._answers[key][1]), "okHead"))
            return
        flow = Flow()
        before = len(card.choices)
        for number, choice in enumerate(question.get("choices", []), before + 1):
            look = {"primary": SEND, "danger": RED}.get(choice["style"], PLAIN)
            button = Pill(choice["label"], look, key=str(number), high=36, size=14, keyboard=True)
            button.clicked.connect(lambda _on=False, choice=choice["id"]: self.answered.emit(key, choice, self._notes.get(key, "").strip()))
            card.choices.append(button)
            flow.add(button)
        if len(card.choices) > before:
            column.addWidget(flow)
        if notes and question.get("kind") == "question":
            row = foot or QHBoxLayout()
            self._add_details(column, row, card, key)
            if foot is None:
                row.addStretch(1)
                column.addLayout(row)
        if problem:
            column.addWidget(text(problem, "warn"))

    def _add_details(self, column: QVBoxLayout, foot: QHBoxLayout, card: Decision, key: str) -> None:
        def show(focus: bool = True) -> None:
            if key not in self._boxes:
                box = self._boxes[key] = Box(self._notes.get(key, ""), "Your details go along with the answer you choose", "Details")
                box.written.connect(lambda words: self._notes.__setitem__(key, words))
                box.done.connect(lambda: self.setFocus(Qt.OtherFocusReason))
                button.hide()
                column.insertWidget(column.indexOf(foot), box) if column.indexOf(foot) >= 0 else column.addWidget(box)
            if focus:
                self._boxes[key].setFocus(Qt.OtherFocusReason)

        button = Pill("Add details", GHOST, "words", key="D", high=30, keyboard=True)
        button.clicked.connect(lambda _on=False: show())
        foot.addWidget(button)
        card.details = show
        if self._notes.get(key, "").strip():
            show(focus=False)

    def _list(self, rows: list[QWidget]) -> None:
        card = QFrame()
        card.setObjectName("card")
        column = QVBoxLayout(card)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        for at, row in enumerate(rows):
            if at:
                column.addWidget(line())
            column.addWidget(row)
        self._column.addWidget(card)

    def _task(self, task: dict) -> QWidget:
        made, report = QWidget(), task.get("report", {})
        column = QVBoxLayout(made)
        column.setContentsMargins(13, 10, 13, 10)
        column.setSpacing(5)
        head = QHBoxLayout()
        head.setSpacing(8)
        good = task["state"] == "done"
        head.addWidget(text("Finished" if good else FAILED.get(report.get("status", ""), "Problem"), "chipOk" if good else "chipBad", wrap=False), 0, Qt.AlignTop)
        head.addWidget(text(task["name"], "name"), 1)
        when = task.get("finishedAt") or report.get("at") or task.get("changedAt")
        if when:
            head.addWidget(text(clock(when), "clock", wrap=False), 0, Qt.AlignTop)
        column.addLayout(head)
        for words, name in ((report.get("summary", ""), "body"), (named("Next", report["next"]) if report.get("next") else "", "soft")):
            if words:
                column.addWidget(text(words, name, select=True))
        if task.get("session"):
            button = Pill("Open its session", GHOST, "open", high=28, size=12, keyboard=True)
            button.clicked.connect(lambda _on=False: self.task.emit(task["id"]))
            column.addWidget(button, 0, Qt.AlignLeft)
        return made

    def _finished(self, request: dict) -> QWidget:
        """A request that is over. It can still be read."""
        made = QWidget()
        column = QVBoxLayout(made)
        column.setContentsMargins(13, 9, 13, 9)
        column.setSpacing(5)
        words, look = ended_words(request)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(text(words, look, wrap=False), 0, Qt.AlignTop)
        head.addWidget(text(request["title"], "name"), 1)
        head.addWidget(text(clock(request.get("closed_at", request["at"])), "clock", wrap=False), 0, Qt.AlignTop)
        column.addLayout(head)
        row = QHBoxLayout()
        row.addWidget(WhoLine(reviews.who(request), 12), 1)
        button = Pill("Read it again", GHOST, "open", high=28, size=12, keyboard=True)
        button.clicked.connect(lambda _on=False, key=request["id"]: self.review.emit(key))
        row.addWidget(button)
        column.addLayout(row)
        return made

    def _message(self, message: dict) -> QWidget:
        made = QWidget()
        column = QVBoxLayout(made)
        column.setContentsMargins(13, 9, 13, 9)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(text(message.get("task", ""), "small"), 1)
        head.addWidget(text(clock(message["at"]), "clock", wrap=False))
        column.addLayout(head)
        words, key = message["text"], message["id"]
        cut = len(words) > LONG and key not in self._wide
        column.addWidget(text(words[:LONG].rstrip() + " …" if cut else words, "body", select=not cut))
        if cut:
            button = Pill("Show all of it", GHOST, high=28, size=12, keyboard=True)
            button.clicked.connect(lambda _on=False: self._widen(key))
            column.addWidget(button, 0, Qt.AlignLeft)
        return made

    refill: Callable[[], None] = staticmethod(lambda: None)

    def _widen(self, key: str) -> None:
        self._wide.add(key)
        self.refill()

    # ---- the window ----

    def open_beside(self, sign: QRect | None) -> None:
        """Beside the round sign and never over it, wholly on its screen."""
        screen = (QGuiApplication.screenAt(sign.center()) if sign is not None else None) or QGuiApplication.primaryScreen()
        room = screen.availableGeometry()
        size = (SIZE + QSize(2 * SHADE, 2 * SHADE)).boundedTo(room.size())
        corner = room.bottomRight()
        if sign is not None:
            above = sign.top() - size.height() >= room.top()
            corner = QPoint(sign.right(), sign.top()) if above else QPoint(sign.left(), sign.bottom())
            if not above and sign.left() - size.width() < room.left():
                corner = QPoint(sign.right() + 1 + size.width(), sign.bottom())  # to its right
        x = min(max(room.left(), corner.x() - size.width()), room.right() - size.width())
        y = min(max(room.top(), corner.y() - size.height()), room.bottom() - size.height())
        self.setGeometry(QRect(QPoint(x, y), size))
        self._area.verticalScrollBar().setValue(0)
        self.appear(keyboard=True)
        self.setFocus(Qt.OtherFocusReason)

    def leave(self) -> None:
        """It makes room for something else. The owner has not put the news away, so it stays news."""
        self.keys = []
        self.hide()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._answers.clear()
        self._wide.clear()
        self._unfolded = False
        self._shown = ()
        self.closed.emit(self.keys)

    def _mark(self, at: int) -> None:
        self._at = at
        for index, card in enumerate(self.cards):
            if card.now != (index == at):
                card.now = index == at
                card.update()

    def keyPressEvent(self, event) -> None:
        key, native = event.key(), event.nativeVirtualKey()
        card = self.cards[self._at] if self._at < len(self.cards) else None
        if key == Qt.Key_Escape:
            self.hide()
        elif key in (Qt.Key_Down, Qt.Key_Up) and self.cards:
            self._mark(min(max(0, self._at + (1 if key == Qt.Key_Down else -1)), len(self.cards) - 1))
            self._area.ensureWidgetVisible(self.cards[self._at], 0, 40)
        elif card is None or event.isAutoRepeat() or event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            super().keyPressEvent(event)
        elif native == 0x44 and card.details is not None:
            card.details()
        elif (0x31 <= native <= 0x39 or 0x61 <= native <= 0x69) and (native & 0x0F) <= len(card.choices) and card.choices[0].key:
            card.choices[(native & 0x0F) - 1].click()
        elif key in (Qt.Key_Return, Qt.Key_Enter) and card.choices and not card.choices[0].key:
            card.choices[0].click()
        else:
            super().keyPressEvent(event)
