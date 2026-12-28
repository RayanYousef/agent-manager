"""The closed group "What started a request" on the Talking page: the owner's list of the word, see wake_log.py.

One row for each time, with one click for "this was not for the assistant". Rows are only built while they can be seen.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import wake_log
from calling import SURE_ENOUGH
from ui_widgets import Badge, Menu, Segments, SwitchRow, button, divider, label
from wake_log import BUTTON, CANCELLED, EMPTY, IGNORED, NOTHING, RIGHT, SENT, STOPPED, SWITCHED_OFF, WORD, WRONG, WakeLog

FIRST_ROWS, MORE_ROWS = 10, 20
DELETE, REALLY = "Delete the list", "Click again to delete"
SMALL = "QPushButton { min-height: 26px; padding: 0 10px; font-size: 12px; }"  # many of them stand below each other
MOST_SHOWN = 220  # letters of a request; all of it is under the mouse
BADGES = {  # what became of it: words, tone
    SENT: ("Sent", "ok"),
    STOPPED: ("Not sent", "warning"),
    CANCELLED: ("Cancelled", None),
    NOTHING: ("Only the word", None),
    EMPTY: ("No words", None),
    SWITCHED_OFF: ("Stopped listening", None),
    IGNORED: ("Ignored", None),
}
FILTERS: dict[str, Callable[[dict], bool]] = {
    "My word": lambda record: record["how"] == WORD and record.get("became") != IGNORED,
    "Sent": lambda record: record.get("became") == SENT,
    "Not sent": lambda record: record.get("became") not in (SENT, IGNORED),
    "Ignored": lambda record: record.get("became") == IGNORED,
    "All": lambda record: True,
}


def in_short(records: list[dict]) -> str:
    """The line under the title of the group."""
    by_word = [record for record in records if FILTERS["My word"](record)]
    ignored = sum(map(FILTERS["Ignored"], records))
    if not by_word and not ignored:
        return "Nothing sounded like your word today"
    sent = sum(map(FILTERS["Sent"], by_word))
    wrong = sum(record.get("mark") == WRONG for record in records)
    return "  ·  ".join([f"Today {len(by_word)} by your word", f"{sent} sent", f"{len(by_word) - sent} not sent", f"{ignored} ignored",
                         *([f"{wrong} marked as wrong"] if wrong else [])])


def program(name: str) -> str:
    """"chrome.exe" -> "Chrome"."""
    name = name.removesuffix(".exe")
    return name[:1].upper() + name[1:]


def details(record: dict, word: str) -> str:
    """Why it started or not, and what was going on, in one line."""
    if record["how"] == BUTTON:
        parts = ["With the button"]
    elif (sure := record.get("sure")) is None:
        parts = ["The word was read"]
    else:
        parts = [f"{'Very' if sure >= SURE_ENOUGH else 'Half'} sure ({sure:.1f})"]
    if (alike := record.get("alike")) is not None:
        parts.append(f"{'not your voice' if record.get('became') == IGNORED else 'your voice'} ({alike:.2f})")
    if record.get("written") is False:
        parts.append(f"“{word}” was not written down")
    if record.get("over"):
        parts.append("while a reply was spoken")
    if record.get("mic"):
        parts.append(f"{' and '.join(program(name) for name in record['mic'])} used the microphone")
    if record.get("front"):
        parts.append(f"{program(record['front'])} in front")
    return "  ·  ".join(parts)


def day_in_words(day: str, today: str) -> str:
    if day == today:
        return "Today"
    then = date.fromisoformat(day)
    return "Yesterday" if then == date.fromisoformat(today) - timedelta(days=1) else f"{then:%A} {then.day} {then:%B}"


class WakePanel(QWidget):
    marked = Signal(str, object)  # the record, and RIGHT, WRONG or None
    send_wanted = Signal(str)  # one that was not sent
    hear_wanted = Signal(str)
    check_switched = Signal(bool)
    clips_switched = Signal(bool)
    forget_wanted = Signal()

    def __init__(self, wakes: WakeLog, word: Callable[[], str], can_send: Callable[[str], bool], check: bool, clips: bool) -> None:
        """`can_send`: whether the text of a request that was not sent is still known."""
        super().__init__()
        self._wakes, self._word, self._can_send = wakes, word, can_send
        self._day, self._most, self._stale = "", FIRST_ROWS, True
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 4)
        column.setSpacing(8)
        column.addWidget(label("Each time something sounded like your word. If a request was not meant for the assistant, say so: "
                               "that is how the cause is found.", "quiet", wrap=True))
        line = QHBoxLayout()
        line.setSpacing(8)
        self.filters = Segments(list(FILTERS))
        self.filters.chosen.connect(lambda _index: self._look_again())
        line.addWidget(self.filters, 1)
        self.days = Menu()
        self.days.setFixedWidth(150)
        self.days.setAccessibleName("The day that is shown")
        self.days.opening.connect(self._fill_days)
        self.days.activated.connect(lambda index: self._pick_day(self.days.itemData(index)))
        line.addWidget(self.days)
        column.addLayout(line)
        self._place = QVBoxLayout()
        column.addLayout(self._place)
        self._rows = QWidget()
        self._place.addWidget(self._rows)
        column.addWidget(divider())
        self.check = SwitchRow("Do not send what has no word in it", "The sound was only half sure, and your word is not in the written text: then it was "
                               "ordinary talk. It stays in this list, and “Send it” still sends it", check, below=True)
        self.check.toggled.connect(self.check_switched)
        column.addWidget(self.check)
        column.addWidget(divider())
        self.clips = SwitchRow("Keep the sound of the word", f"Two seconds, only in your voice, to find the cause. Only on this PC, deleted after "
                               f"{wake_log.KEEP_DAYS} days. Off deletes them now", clips, below=True)
        self.clips.toggled.connect(self.clips_switched)
        column.addWidget(self.clips)
        end = QHBoxLayout()
        end.addWidget(label(f"The list stays on this PC. Each day is deleted after {wake_log.KEEP_DAYS} days.", "quiet"))
        end.addStretch(1)
        self.forget = button(DELETE, "secondary")
        self.forget.clicked.connect(self._forget)
        end.addWidget(self.forget)
        column.addLayout(end)
        self._fill_days()

    # ---- what is shown ----

    def refresh(self) -> None:
        """Something changed. Built only when it can be seen."""
        self._stale = True
        if self.isVisible():
            self._build()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._stale:
            self._build()

    def _look_again(self) -> None:
        self._most = FIRST_ROWS
        self.refresh()

    def _pick_day(self, day: str) -> None:
        self._day = "" if day == self._wakes.today else day
        self._look_again()

    def _fill_days(self) -> None:
        today = self._wakes.today
        self.days.clear()
        for day in self._wakes.days():
            self.days.addItem(day_in_words(day, today), day)
        self.days.setCurrentIndex(max(0, self.days.findData(self._day or today)))

    def _forget(self) -> None:
        """The first click asks, the second one deletes. Whoever goes away did not mean it."""
        if self.forget.text() == DELETE:
            self.forget.setText(REALLY)
        else:
            self.forget.setText(DELETE)
            self.forget_wanted.emit()

    def hideEvent(self, event) -> None:
        self.forget.setText(DELETE)
        super().hideEvent(event)

    def _more(self) -> None:
        self._most += MORE_ROWS
        self.refresh()

    def _build(self) -> None:
        self._stale = False
        chosen = list(FILTERS.values())[self.filters.current]
        records = [record for record in self._wakes.day(self._day) if chosen(record)]
        old, self._rows = self._rows, QWidget()
        column = QVBoxLayout(self._rows)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for number, record in enumerate(records[:self._most]):
            if number:
                column.addWidget(divider())
            column.addWidget(self._row(record))
        if not records:
            column.addWidget(label("Nothing here on this day.", "quiet"))
        elif len(records) > self._most:
            more = button(f"Show more ({len(records) - self._most})", "link")
            more.clicked.connect(self._more)
            column.addWidget(more, 0, Qt.AlignLeft)
        self._place.replaceWidget(old, self._rows)
        old.hide()
        old.deleteLater()

    def _row(self, record: dict) -> QWidget:
        """When and what became of it, with the buttons beside that; then what was said, and why."""
        row = QWidget()
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 8, 0, 8)
        column.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        time = f"{datetime.fromtimestamp(record['at'] / 1000):%H:%M}"
        head.addWidget(label(time, "strong"))
        words, tone = BADGES.get(record.get("became"), ("No request came of it", None))
        badge = Badge(words)
        badge.set_tone(tone)
        head.addWidget(badge)
        head.addStretch(1)
        for press in self._buttons(record, time):
            head.addWidget(press, 0, Qt.AlignVCenter)
        column.addLayout(head)
        if said := record.get("text") or record.get("around"):
            shown = label(said if len(said) <= MOST_SHOWN else said[:MOST_SHOWN].rsplit(" ", 1)[0] + " …", "rowTitle", wrap=True)
            shown.setTextFormat(Qt.PlainText)
            shown.setToolTip(said if len(said) > MOST_SHOWN else "")
            column.addWidget(shown)
        column.addWidget(label(details(record, self._word()), "quiet", wrap=True))
        return row

    def _buttons(self, record: dict, time: str) -> list[QWidget]:
        made, which, mark, became = [], record["id"], record.get("mark"), record.get("became")

        def add(text: str, name: str, work: Callable[[], None], kind: str = "secondary") -> None:
            press = button(text, kind)
            press.setStyleSheet(SMALL)
            press.setAccessibleName(f"{name}, {time}")
            press.clicked.connect(work)
            made.append(press)
        if self._wakes.clip(which) is not None:
            add("Hear it", "Hear the word", lambda: self.hear_wanted.emit(which))
        if became == STOPPED and self._can_send(which):
            add("Send it", "Send this request after all", lambda: self.send_wanted.emit(which))
        if mark:
            made.append(label(f"You said: {'it was' if mark == RIGHT else 'not'} for {self._word()}", "quiet"))
            add("Undo", "Take the mark back", lambda: self.marked.emit(which, None), "link")
        elif record["how"] == WORD and became == SENT:
            add(f"Not for {self._word()}", "This request was not meant for the assistant", lambda: self.marked.emit(which, WRONG))
        elif record["how"] == WORD and became in (STOPPED, IGNORED):
            add(f"It was for {self._word()}", "This was meant for the assistant", lambda: self.marked.emit(which, RIGHT))
        elif record["how"] == WORD:
            add(f"Not for {self._word()}", "I did not call the assistant", lambda: self.marked.emit(which, WRONG))
        return made
