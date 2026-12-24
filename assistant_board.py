"""What the assistant window knows: the board a program sent, the messages, and the words to expect.

A connected program (the voice manager) owns the board and the words. Voice Hub checks what it gets,
keeps the last copy in `assistant.json` so the messages are still there after a restart, and shows it.
Without such a program only the messages said here are kept: a plain chat.

The format is in docs/api.md. Nothing here touches the window, so it can be used from any thread.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

log = logging.getLogger("assistant")

STATES = ("working", "needs-you", "problem", "done", "stopped")
MOODS = ("calm", "thinking", "happy", "needs-you", "problem", "tired")
KINDS = ("question", "delete", "permission")
STYLES = ("primary", "plain", "danger")
WHO = ("you", "manager")
HOW = ("spoken", "typed")
FROM = ("you", "manager", "workspace")

MOST_TEXT = 20_000  # letters of one text; the rest is cut off
MOST_NAME = 200
MOST_TASKS, MOST_QUESTIONS, MOST_CHOICES, MOST_WORDS = 500, 50, 8, 2000
KEPT = 100  # messages kept here; the program keeps more
SAME_MS = 5 * 60_000  # a message said here and the same one on the board are at most this far apart
JUST_SAID_MS = 60_000  # a message said here this recently may not be on the board yet
TELL_AGAIN_SECONDS = 60  # a word the program did not take over is told again, but not over and over
EMPTY = {"version": 1, "name": "", "mood": "calm", "tasks": [], "questions": [], "messages": []}


def now_ms() -> int:
    return int(time.time() * 1000)


# ---- checking what a program sends ----

class _Reader:
    """Reads the fields of one JSON object and says exactly which one is wrong."""

    def __init__(self, value: Any, where: str) -> None:
        if not isinstance(value, dict):
            raise ValueError(f"{where} must be an object")
        self._value, self._where = value, where
        self.out: dict[str, Any] = {}

    def _get(self, key: str, needed: bool) -> Any:
        value = self._value.get(key)
        if value is None and needed:
            raise ValueError(f"{self._where}.{key} is missing")
        return value

    def text(self, key: str, needed: bool = False, most: int = MOST_TEXT) -> "_Reader":
        value = self._get(key, needed)
        if value is None:
            return self
        if not isinstance(value, str):
            raise ValueError(f"{self._where}.{key} must be a text")
        value = value.replace("\x00", "").strip()[:most]
        if needed and not value:
            raise ValueError(f"{self._where}.{key} is empty")
        if value:
            self.out[key] = value
        return self

    def one_of(self, key: str, allowed: tuple[str, ...], needed: bool = False) -> "_Reader":
        value = self._get(key, needed)
        if value is not None:
            if value not in allowed:
                raise ValueError(f"{self._where}.{key} must be one of: {', '.join(allowed)}")
            self.out[key] = value
        return self

    def when(self, key: str, needed: bool = False) -> "_Reader":
        value = self._get(key, needed)
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{self._where}.{key} must be a time in milliseconds")
            self.out[key] = int(value)
        return self

    def items(self, key: str, most: int, read: Callable[[Any, str], Any], newest: bool = False) -> "_Reader":
        value = self._value.get(key)
        value = [] if value is None else value
        if not isinstance(value, list):
            raise ValueError(f"{self._where}.{key} must be a list")
        if len(value) > most and not newest:
            raise ValueError(f"{self._where}.{key} has more than {most} entries")
        value = value[-most:]
        made = [read(item, f"{self._where}.{key}[{index}]") for index, item in enumerate(value)]
        ids = [item["id"] for item in made if isinstance(item, dict) and "id" in item]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self._where}.{key} has the same id twice")
        self.out[key] = made
        return self


def _text_item(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{where} must be a text")
    return value.strip()[:MOST_TEXT]


def _addition(value: Any, where: str) -> dict:
    read = _Reader(value, where).text("text", True).when("at")
    delivered = value.get("delivered", False)
    if not isinstance(delivered, bool):
        raise ValueError(f"{where}.delivered must be true or false")
    return {**read.out, "delivered": delivered}


def _report(value: Any, where: str) -> dict:
    return _Reader(value, where).text("status", most=MOST_NAME).text("summary").text("question").text("next").when("at").out


def _task(value: Any, where: str) -> dict:
    read = (_Reader(value, where).text("id", True, MOST_NAME).text("name", True, MOST_NAME).one_of("state", STATES, True)
            .text("place", most=MOST_NAME).text("session", most=MOST_NAME).text("said").one_of("how", HOW).text("understood")
            .items("additions", 500, _addition).when("startedAt").when("changedAt").when("finishedAt"))
    if value.get("report") is not None:
        read.out["report"] = _report(value["report"], f"{where}.report")
    return read.out


def _choice(value: Any, where: str) -> dict:
    return {"style": "plain", **_Reader(value, where).text("id", True, MOST_NAME).text("label", True, 80).one_of("style", STYLES).out}


def _question(value: Any, where: str) -> dict:
    return {"kind": "question", **(_Reader(value, where).text("id", True, MOST_NAME).one_of("kind", KINDS).text("taskId", most=MOST_NAME)
            .text("task", most=MOST_NAME).text("title", True, MOST_NAME).text("text").text("heard").text("understood")
            .items("details", 100, _text_item).items("choices", MOST_CHOICES, _choice).when("at").out)}


def _message(value: Any, where: str) -> dict:
    return (_Reader(value, where).text("id", True, MOST_NAME).one_of("who", WHO, True).text("text", True).when("at", True)
            .one_of("how", HOW).text("taskId", most=MOST_NAME).text("task", most=MOST_NAME).out)


def clean_board(body: Any) -> dict:
    """The board with only what is known and allowed. Raises ValueError with what to fix."""
    read = _Reader(body, "board")
    if body.get("version") != 1:
        raise ValueError("board.version must be 1")
    read.text("name", most=60).one_of("mood", MOODS)
    read.items("tasks", MOST_TASKS, _task).items("questions", MOST_QUESTIONS, _question)
    read.items("messages", KEPT, _message, newest=True)
    return {**EMPTY, "version": 1, **read.out}


def clean_words(body: Any) -> list[dict]:
    def word(value: Any, where: str) -> dict:
        made = _Reader(value, where).text("word", True, 80).one_of("from", FROM).out
        return {"word": " ".join(made["word"].split()), "from": made.get("from", "manager")}

    if not isinstance(body, dict) or not isinstance(body.get("words"), list):
        raise ValueError('send {"words": [{"word": "AcmeLabs", "from": "you"}]}')
    return _once(_Reader(body, "body").items("words", MOST_WORDS, word).out["words"])


def clean_about(body: dict) -> dict:
    """The optional fields of POST /speak that say which task a reply is about."""
    return (_Reader(body, "body").text("task", most=MOST_NAME).one_of("mood", MOODS).text("message_id", most=MOST_NAME)).out


def _once(words: list[dict]) -> list[dict]:
    """Each word once, whatever its capitals. The first one stays."""
    seen: set[str] = set()
    return [word for word in words if word["word"] and not (word["word"].casefold() in seen or seen.add(word["word"].casefold()))]


def plain(text: str) -> str:
    return " ".join(text.split()).casefold()


# ---- keeping it ----

class AssistantStore:
    """The board, the messages and the words, saved in one file.

    `on_change(what)` is called after a change, with "board", "messages" or "words", on the thread that made it.
    `publish(event, **fields)` sends an event to the listening programs.
    """

    def __init__(self, path: Path, publish: Callable[..., Any] = lambda event, **fields: None) -> None:
        self._path = path
        self._publish = publish
        self._lock = threading.RLock()
        self.on_change: Callable[[str], None] = lambda what: None
        self.board: dict = dict(EMPTY)
        self.words: list[dict] = []
        # What the owner did to the words while nobody confirmed it yet: {word: "add_word" or "remove_word"}.
        self.pending: dict[str, str] = {}
        self._told: dict[str, float] = {}  # when each of them was last told
        self._load()

    # The file is only a copy for after a restart. When it is damaged, the copy before it is used.
    def _load(self) -> None:
        for path in (self._path, self._path.with_suffix(".bak")):
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                board = clean_board(saved["board"])
                for message, raw in zip(board["messages"], saved["board"]["messages"][-KEPT:]):
                    message.update({key: True for key in ("local", "unheard") if raw.get(key) is True})
                self.board, self.words = board, clean_words({"words": saved.get("words", [])})
                pending = saved.get("pending", {})
                self.pending = {str(word): action for word, action in pending.items() if action in ("add_word", "remove_word")}
                return
            except FileNotFoundError:
                continue
            except Exception:
                log.exception("the saved assistant window could not be read: %s", path.name)

    def _save(self) -> None:
        text = json.dumps({"board": self.board, "words": self.words, "pending": self.pending}, ensure_ascii=False)
        new = self._path.with_suffix(".new")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(text, encoding="utf-8")
            if self._path.exists():
                os.replace(self._path, self._path.with_suffix(".bak"))
            os.replace(new, self._path)
        except OSError:
            log.exception("the assistant window could not be saved")

    def _changed(self, what: str) -> None:
        try:
            self.on_change(what)
        except Exception:
            log.exception("the listener for the assistant window failed")

    # ---- the board ----

    def set_board(self, body: Any) -> None:
        """A program sent the whole board. It replaces what was here. Raises ValueError when it is wrong."""
        board = clean_board(body)
        with self._lock:
            known = {message["id"] for message in board["messages"]}
            # A message said here is on the board under the program's own id. One that was said a moment
            # ago, or that nobody heard, is not there: it stays, so nothing the owner said disappears.
            same = [(message["who"], plain(message["text"]), message["at"]) for message in board["messages"]]
            for message in self.board["messages"]:
                if not message.get("local") or message["id"] in known:
                    continue
                twin = next((entry for entry in same if entry[0] == message["who"] and entry[1] == plain(message["text"])
                             and abs(entry[2] - message["at"]) < SAME_MS), None)
                if twin is not None:
                    same.remove(twin)  # said twice is shown twice
                elif message.get("unheard") or now_ms() - message["at"] < JUST_SAID_MS:
                    board["messages"].append(message)
            board["messages"] = sorted(board["messages"], key=lambda message: message["at"])[-KEPT:]
            self.board = board
            self._save()
        self._changed("board")

    def add_message(self, who: str, text: str, how: str = "", task: str = "", message_id: str = "", unheard: bool = False) -> str:
        """A message said or typed here, or a reply that is spoken now. Returns its id, empty for no text."""
        text = text.replace("\x00", "").strip()[:MOST_TEXT]
        if not text:
            return ""
        with self._lock:
            if message_id and any(message["id"] == message_id for message in self.board["messages"]):
                return message_id  # the board brought it already
            if any(message["who"] == who and not message.get("local") and plain(message["text"]) == plain(text)
                   and now_ms() - message["at"] < JUST_SAID_MS for message in self.board["messages"][-6:]):
                return self.board["messages"][-1]["id"]  # the same, without its id
            message = {"id": message_id or f"here-{uuid4().hex}", "who": who, "text": text, "at": now_ms(), "local": True}
            if how:
                message["how"] = how
            if task:
                message["task"] = task
            if unheard:
                message["unheard"] = True
            self.board = {**self.board, "messages": (self.board["messages"] + [message])[-KEPT:]}
            self._save()
        self._changed("messages")
        return message["id"]

    def question(self, question_id: str) -> dict | None:
        return next((question for question in self.board["questions"] if question["id"] == question_id), None)

    # ---- the words to expect ----

    def set_words(self, body: Any) -> None:
        """A program sent its whole list. What the owner changed here and it does not know yet is told again."""
        words = clean_words(body)
        with self._lock:
            have = {word["word"].casefold() for word in words}
            self.pending = {word: action for word, action in self.pending.items()
                            if (word.casefold() in have) == (action == "remove_word")}
            self.words = self._with_pending(words)
            now = time.monotonic()
            again = {word: action for word, action in self.pending.items() if now - self._told.get(word, -TELL_AGAIN_SECONDS) >= TELL_AGAIN_SECONDS}
            self._told = {word: now if word in again else self._told[word] for word in self.pending}
            self._save()
        for word, action in again.items():
            self._publish("assistant.action", action=action, word=word)
        self._changed("words")

    def _with_pending(self, words: list[dict]) -> list[dict]:
        gone = {word.casefold() for word, action in self.pending.items() if action == "remove_word"}
        added = [{"word": word, "from": "you"} for word, action in self.pending.items() if action == "add_word"]
        return _once(added + [word for word in words if word["word"].casefold() not in gone])

    def change_word(self, word: str, action: str) -> bool:
        """The owner adds or removes a word here: `action` is "add_word" or "remove_word"."""
        word = " ".join(word.replace("\x00", "").split())[:80]
        if not word:
            return False
        with self._lock:
            have = any(known["word"].casefold() == word.casefold() for known in self.words)
            if have == (action == "add_word"):
                return False
            self.pending = {known: done for known, done in self.pending.items() if known.casefold() != word.casefold()}
            self.pending[word] = action
            self._told[word] = time.monotonic()
            self.words = self._with_pending(self.words)
            self._save()
        self._publish("assistant.action", action=action, word=word)
        self._changed("words")
        return True


def pieces(text: str) -> float:
    """About how many word pieces a speech model makes of a text, on the safe side."""
    return sum(0.45 if letter.isascii() else 1.0 for letter in text)


def expected(typed: str, words: list[dict], most_letters: int, most_pieces: float) -> str:
    """The words for the speech model: what the owner typed in its settings, then the list from the top.

    What does not fit is left out; a shorter word further down may still fit.
    """
    typed = typed.strip().strip(",،")
    out, have = [typed] if typed else [], {part.strip().casefold() for part in typed.replace("،", ",").split(",")}
    size, cost = len(typed), pieces(typed)
    for entry in words:
        word = " ".join(entry["word"].replace(",", " ").split())
        if not word or word.casefold() in have:
            continue
        if size + len(word) + 2 <= most_letters and cost + pieces(word) + 1 <= most_pieces:
            out.append(word)
            have.add(word.casefold())
            size, cost = size + len(word) + 2, cost + pieces(word) + 1
    return ", ".join(out)
