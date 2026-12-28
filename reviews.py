"""What programs want the owner to answer in the review window: lists, questions, reports and plans.

A program sends a request with points. The owner answers yes, no, one of the options, or in words, and can add details to
every point. Each click is kept at once as a draft in `reviews.json`, so closing the window or a restart loses nothing.
Programs get the answers only after the owner pressed Send.

The owner can also put a request away without an answer. Set aside: it no longer waits and stays to look up, or to answer after
all. Later: it still waits, and counts again when its time has come. Dismissed: it is gone from everywhere at once, and deleted
when the few seconds to undo that are over. That only hides it: its program notes it and tells nobody. A report without points is
read and needs no Send. A small question of a program's board can be put away in the same ways: the question itself stays on the
board, and only a mark is kept here. When it is dismissed, its program takes it off the board.

Every request belongs to one session, or to the program that sent it (`who`). The title and the workspace of a session come from
the board of the program that knows it (`sessions_are`), so a session that is renamed is renamed here too.

One session has one card (`card`): everything it wants, its requests and its small questions, is in there together, counts once,
and is put away together. Each part keeps its own id, so an answer goes to who asked for exactly that. A newer version of a request
takes its place (`add`): the same id, a higher version, and the answers to points that stayed the same.

While a program with a helper listens, the owner can ask about a point or a marked part and gets the answer right there (`ask`). These
questions and answers are kept with the request and told to its program, but they answer nothing.

A plan or a report can come as one long text (`document`, in Markdown). The owner selects any part of it and leaves notes; they all go
back together with Send. A plan also has its own button to approve it.

Seven rules that must stay true:
- A point without an answer is told as "not answered", never as yes.
- "Other" and "Explain" are answers of their own, on every point with buttons: never a yes, a no or one of the options. An
  option of a program can have the id "other" or "ask" too, so they have names here that no option can have.
- An answer belongs to the text the owner saw. When a program changes a point, the old answer no longer counts. What a program
  puts in or changes is drawn before it can be sent (`version` and `fills`, which the window hands back with Send).
- A note never approves a plan, whatever its kind. Only `approved` does, and only the owner's button sets it.
- A question to the helper, and what it says, is never a yes, a no or an approval: the point stays open.
- What is set aside, read or dismissed is told as that, never as an answer.
- An answer does nothing here. No text a program sends is run, opened or loaded: it is only shown.

The format is in docs/api.md. Nothing here touches the window, so it can be used from any thread: programs write from the threads of the API while the window
reads. So a dict of answers is never changed, only replaced.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from assistant_board import MOST_NAME, Who, _Reader, now_ms, plain

log = logging.getLogger("reviews")

YES_NO, CHOICE, TEXT, STEP = KINDS = ("yes-no", "choice", "text", "step")
BLOCKS = ("text", "heading", "list", "table", "warning")
WAITING, SENT, EXPIRED, WITHDRAWN, DISMISSED = STATES = ("waiting", "sent", "expired", "withdrawn", "dismissed")
SET_ASIDE, READ, REMOVED = "set-aside", "read", "removed"  # what a program hears of one the owner put away; in the file it still waits
UNDO_MS = 6000  # so long a dismissed one can be brought back; its program can clear it away after that
TELL_AGAIN_SECONDS = 60  # a program that leaves a dismissed question on its board gets the event again, but not over and over
NO_ANSWER = "The owner dismissed it. That is neither a yes nor a no."
BACK, HOUR, EVENING, TOMORROW = "back", "hour", "evening", "tomorrow"  # when "Later" is over
EVENING_AT, TOMORROW_AT = 19, 9  # o'clock
OTHER, ASK = "#other", "#ask"  # answers every point with buttons has: in the owner's own words, and "I do not understand, explain"
MARKS = {OTHER: ("other", "Other"), ASK: ("ask", "Does not understand it: explain")}  # what a program gets for them
NOTES = COMMENT, REPLACE, DELETE, QUESTION, APPROVE, REJECT = ("comment", "replace", "delete", "question", "approve", "reject")  # what a note on the text wants
WRITTEN = (COMMENT, REPLACE, QUESTION)  # the others say everything by their kind
WHOLE = "whole"  # the id of the note on the whole document, for an answer to it: it is the `comment` of a request, and belongs to no part of the text
ASKED, WORKING, DONE, FAILED = QUESTION_STATES = ("asked", "working", "done", "failed")  # how a question to the helper stands
SESSION, MANAGER = PASS_TO = ("session", "manager")  # who else the owner can give it to
EXPLAIN = "Explain this in simple words."  # what is asked when the owner writes nothing
CLICK, VOICE, REST = "click", "voice", "rest"  # who gave an answer: the owner here, their words, "yes to the rest"

MOST_ITEMS, MOST_OPTIONS, MOST_BLOCKS, MOST_ROWS, MOST_COLUMNS = 500, 9, 200, 200, 8
MOST_WORDS = 4000  # letters of one text
MOST_DOCUMENT = 300_000  # about 100 pages
MOST_NOTES, MOST_QUOTE = 300, 20_000  # on one request; letters of the text a note is about
MOST_ASKED = 200  # questions to the helper on one request
MOST_CELLS = 2000  # of all tables of one request: they are drawn at once
MOST_WAITING, MOST_OF_ONE = 50, 20  # requests that wait at once, in all and from one program
KEEP_DAYS = 30  # how long a finished request stays in the file, and how long one can wait at most
DAY_MS = 86_400_000
HOUR_MS = 3_600_000
LONGEST_WAIT = 50  # seconds one GET may wait
MOST_LISTED = 30  # requests in one list for a program
REPLACED = "replaced"  # what a program hears of a request that lives on in a newer one, once that one is over


class Unknown(LookupError):
    """There is no such request."""


class Closed(RuntimeError):
    """The request was sent, expired or taken back, so nothing can change in it."""


class TooMany(RuntimeError):
    """Too many requests wait already."""


# ---- checking what a program sends ----

def _words(value: Any, where: str) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError(f"{where} must be a text")
    return str(value).replace("\x00", "").strip()[:MOST_WORDS]


def _option(value: Any, where: str) -> dict:
    option = _Reader(value, where).text("id", True, MOST_NAME).text("label", True, 300).text("note", most=500).out
    if option["id"] in MARKS:
        raise ValueError(f"{where}.id must not be {option['id']}")
    return option


def _item(value: Any, where: str) -> dict:
    read = (_Reader(value, where).text("id", True, MOST_NAME).one_of("kind", KINDS).text("text", True, MOST_WORDS).text("group", most=MOST_NAME)
            .text("source", most=MOST_NAME).text("why", most=1000).text("hint", most=300).text("suggested", most=MOST_NAME))
    item = read.out
    item.setdefault("kind", CHOICE if value.get("options") else YES_NO)
    if item["kind"] == CHOICE:
        read.items("options", MOST_OPTIONS, _option)
        if len(item["options"]) < 2:
            raise ValueError(f"{where}.options needs at least two entries")
    allowed = [option["id"] for option in item["options"]] if item["kind"] == CHOICE else ["yes", "no"] if item["kind"] == YES_NO else []
    if "suggested" in item and item["suggested"] not in allowed:
        raise ValueError(f"{where}.suggested must be " + (f"one of: {', '.join(allowed)}" if allowed else "left out for this kind"))
    return item


def _block(value: Any, where: str) -> dict:
    read = _Reader(value, where).one_of("type", BLOCKS, True)
    block = read.out
    if block["type"] == "list":
        read.items("items", MOST_ROWS, _words)
    elif block["type"] == "table":
        row = lambda each, at: [_words(cell, f"{at}[{index}]") for index, cell in enumerate(each)] if isinstance(each, list) else _no_list(at)
        read.items("rows", MOST_ROWS, row)
        if value.get("head") is not None:
            block["head"] = row(value["head"], f"{where}.head")
        if any(len(each) > MOST_COLUMNS for each in [*block["rows"], block.get("head", [])]):
            raise ValueError(f"{where} has more than {MOST_COLUMNS} columns")
    else:
        read.text("text", True, MOST_WORDS * 5)
    return block


def _no_list(where: str) -> None:
    raise ValueError(f"{where} must be a list")


def _document(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("request.document must be a text")
    if len(value) > MOST_DOCUMENT:  # half a plan must not look like a whole one
        raise ValueError(f"request.document has more than {MOST_DOCUMENT} letters: send it in parts")
    return value.replace("\x00", "").replace("\r\n", "\n").strip("\n")


def _reply(value: Any, where: str) -> dict:
    return _Reader(value, where).text("note", True, MOST_NAME).text("text", True, MOST_WORDS).out


def clean_request(body: Any) -> dict:
    """The request with only what is known and allowed. Raises ValueError with what to fix."""
    read = _Reader(body, "request").text("title", True, 300).text("why", most=1000).text("after", most=500).text("task", most=MOST_NAME)
    read.mark("now").mark("asked")
    sender = body.get("from")
    read.out["from"] = _Reader({"name": sender} if isinstance(sender, str) else sender, "request.from").text("name", True, 60).text("place", most=MOST_NAME).text("id", most=MOST_NAME).out
    if body.get("session") is not None:
        read.out["session"] = _Reader(body["session"], "request.session").text("title", True, MOST_NAME).text("place", most=MOST_NAME).text("id", most=MOST_NAME).out
    read.items("blocks", MOST_BLOCKS, _block).items("items", MOST_ITEMS, _item)
    if body.get("document") is not None and (document := _document(body["document"])).strip():
        read.out["document"] = document
    if read.out.get("document") and read.out["blocks"]:
        raise ValueError("request has a document and blocks: send only one of them")
    if not read.out["items"] and not has_text(read.out):
        raise ValueError("request.items is empty: send at least one point, or a document or blocks for a report")
    read.mark("plan").text("follows", most=MOST_NAME).items("replies", MOST_NOTES, _reply)
    if read.out.get("plan") and not has_text(read.out):
        raise ValueError("request.plan needs a document or blocks: the text the owner approves")
    if sum(len(row) for block in read.out["blocks"] if block["type"] == "table" for row in block["rows"]) > MOST_CELLS:
        raise ValueError(f"request.blocks has tables with more than {MOST_CELLS} cells in all")
    minutes = body.get("expires_minutes")
    if minutes is not None:
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 1 <= minutes <= KEEP_DAYS * 1440:
            raise ValueError(f"request.expires_minutes must be a number from 1 to {KEEP_DAYS * 1440}")
        read.out["expires_minutes"] = int(minutes)
    return read.out


# ---- one request ----

def waits(request: dict) -> bool:
    """It waits for the owner now: neither answered, nor set aside, nor left for later."""
    return request["state"] == WAITING and not request.get("aside") and not request.get("later")


def put_away(request: dict) -> bool:
    """It is in the section "Set aside": the owner put it there, and it was not sent since. After 30 days it is gone from there."""
    return bool(request.get("aside")) and request["state"] not in (SENT, DISMISSED) and now_ms() - request["aside"] < KEEP_DAYS * DAY_MS


def who(request: dict) -> Who:
    """The session a request belongs to, else the program that sent it."""
    sender, session = request["from"], request.get("session")
    if session is None:
        return Who(sender.get("place", ""), sender["name"])
    itself = sender["name"] == session["title"] or bool(sender.get("id")) and sender["id"] == session.get("id")
    return Who(session.get("place", ""), session["title"], "" if itself else sender["name"])


def by_session(requests: list[dict]) -> list[dict]:
    """What waits, the urgent ones and the oldest first. The requests of one workspace stand together, and in it those of one session."""
    rank = lambda request: (request["state"] != WAITING, not waits(request), not request.get("now"), request["at"])
    ordered = sorted(requests, key=rank)
    place, session = {}, {}
    for request in ordered:
        asks = who(request)
        place.setdefault(asks.place, len(place))
        session.setdefault(asks[:2], len(session))
    return sorted(ordered, key=lambda request: (*rank(request)[:2], place[who(request).place], session[who(request)[:2]]))


def _sender(request: dict) -> str:
    """Who sent it. Two programs, or two sessions, never touch each other's requests."""
    return request["from"].get("id") or f"\n{request['from']['name']}"


def newer_of(old: dict, new: dict) -> bool:
    """A request that does not say what it follows is a newer version of `old` when it has the same title and is about the same: both
    are a text, or they share a point. Anything else is a request of its own, so no question is lost."""
    if plain(old["title"]) != plain(new["title"]) or bool(old.get("plan")) != bool(new.get("plan")):
        return False
    before = {item["id"]: item for item in old["items"]}
    shared = any(item["id"] in before and same_point(before[item["id"]], item) for item in new["items"])
    return shared or (has_text(old) and has_text(new) and not (before and new["items"]))


def has_text(request: dict) -> bool:
    """It has a report or a plan to read, on which the owner can leave notes."""
    return bool(request.get("document") or request["blocks"])


def is_report(request: dict) -> bool:
    """Only to read: there is nothing to answer or to approve, and the owner left no note."""
    return not request["items"] and not request.get("plan") and not notes_in(request)


def asked_about(request: dict, kind: str, key: str) -> list[dict]:
    """The questions to the helper about a point ("item") or a marked part ("note"), the oldest first."""
    return [each for each in request.get("questions") or [] if each["about"].get(kind) == key]


def pending(question: dict) -> bool:
    return question["state"] in (ASKED, WORKING)


def open_notes(request: dict) -> list[dict]:
    """The notes on parts of the text that wait for the session. A question the helper has answered, or that went to somebody else
    already, does not. One without an answer stays a note, so it is never lost."""
    settled = {each["about"]["note"]: each["state"] == DONE or bool(each.get("passed")) for each in request.get("questions") or [] if "note" in each["about"]}  # the last one counts
    return [note for note in request.get("notes") or [] if not (note["kind"] == QUESTION and settled.get(note["id"]))]


def notes_in(request: dict) -> int:
    """How many notes the owner left: those on parts of the text, and the one on the whole."""
    return len(open_notes(request)) + bool(request.get("comment"))


def whole_of(request: dict) -> str:
    return "the whole document" if has_text(request) else "the whole request"


def told_state(request: dict) -> str:
    """The state as a program hears it. While a click on "Dismiss" can be undone, it is the one from before."""
    if request["state"] == DISMISSED:
        request = {**request, "state": request["dismissed"]["was"]}
    return READ if request.get("read") else SET_ASIDE if request["state"] == WAITING and request.get("aside") else request["state"]


def later_times(now: datetime) -> dict[str, datetime]:
    """What the owner can pick for "Later", and when that is. This evening only while there is some time until then."""
    evening = now.replace(hour=EVENING_AT, minute=0, second=0, microsecond=0)
    found = {BACK: now + timedelta(hours=1), HOUR: now + timedelta(hours=1)}
    if evening - now >= timedelta(hours=1):
        found[EVENING] = evening
    return {**found, TOMORROW: (now + timedelta(days=1)).replace(hour=TOMORROW_AT, minute=0, second=0, microsecond=0)}


def _mark(value: dict) -> dict:
    """The saved mark of a question. Raises when it is damaged."""
    if value.get("dismissed"):
        return {"dismissed": int(value["dismissed"]), **({"undo": _mark(value["undo"]) if value["undo"] else {}, "card": str(value.get("card", ""))} if "undo" in value else {})}
    return {"aside": int(value["aside"])} if value.get("aside") else {"later": _later(value["later"])}


def _later(value: Any) -> dict:
    """A saved "later". Raises when it is damaged."""
    return {"at": int(value["at"]), "back": value["back"] is True}


def counts(item: dict) -> bool:
    """Whether a point needs an answer. A comment on the step of a plan is welcome, never needed."""
    return item["kind"] != STEP


def has_buttons(item: dict) -> bool:
    """Its answer is picked, so it also has "Other" and "Explain". Where the owner writes, the words are the answer."""
    return item["kind"] in (YES_NO, CHOICE)


def mark_in(item: dict, answer: str) -> str:
    """OTHER or ASK when the answer is one of these. In a point to write in, the same letters are only words."""
    return answer if answer in MARKS and has_buttons(item) else ""


def answer_of(request: dict, item: dict) -> str:
    """The answer, or nothing while there is none that counts: "Other" is one with the owner's words."""
    draft = request["answers"].get(item["id"], {})
    answer = draft.get("answer", "")
    return "" if mark_in(item, answer) == OTHER and not draft.get("details", "").strip() else answer


def answer_words(item: dict, answer: str) -> str:
    """An answer as the owner reads it."""
    if mark := mark_in(item, answer):
        return {OTHER: "Other", ASK: "Explain"}[mark]
    if item["kind"] == CHOICE:
        return next((option["label"] for option in item["options"] if option["id"] == answer), answer)
    return {"yes": "Yes", "no": "No"}.get(answer, answer) if item["kind"] == YES_NO else answer


def progress(request: dict, group: str | None = None) -> tuple[int, int]:
    """How many points have an answer, and how many need one."""
    needed = [item for item in request["items"] if counts(item) and (group is None or item.get("group", "") == group)]
    return sum(1 for item in needed if answer_of(request, item)), len(needed)


def changed_items(request: dict) -> list[dict]:
    """Points the program changed, that wait for a new answer."""
    return [item for item in request["items"] if item.get("was") and counts(item) and not answer_of(request, item)]


def for_rest(request: dict, group: str | None = None) -> list[dict]:
    """What "yes to the rest" answers: only open yes-no points. Never one with options, one to write, one that was changed, or one
    where the owner pressed "Other" and has not written yet."""
    return [item for item in request["items"] if item["kind"] == YES_NO and not item.get("was") and not request["answers"].get(item["id"], {}).get("answer")
            and (group is None or item.get("group", "") == group)]


def groups(request: dict) -> list[str]:
    """The names of its groups in their order; "" stands for the points without one."""
    return list(dict.fromkeys(item.get("group", "") for item in request["items"] if counts(item)))


def same_point(one: dict, other: dict) -> bool:
    """The owner would read the same question: an answer to one is an answer to the other."""
    asked = lambda item: (item["kind"], " ".join(item["text"].split()), *(item.get(key, "") for key in ("group", "why")),
                          [(option["id"], option["label"], option.get("note", "")) for option in item.get("options", [])])
    return asked(one) == asked(other)


def _was_said(item: dict, draft: dict) -> str:
    """An answer that no longer counts, in the owner's words: it stands beside the new text."""
    return " · ".join(words for words in (answer_words(item, draft.get("answer", "")), draft.get("details", "")) if words)


def _same_request(one: dict, other: dict) -> bool:
    kept = lambda request: {key: request.get(key) for key in ("title", "why", "after", "task", "blocks", "items", "document", "plan", "follows", "replies")}
    named = lambda about: about.get("id") or tuple(about.get(key) for key in ("name", "title", "place"))  # a session can get another title
    return kept(one) == kept(other) and all(named(one.get(key, {})) == named(other.get(key, {})) for key in ("from", "session"))


class ReviewStore:
    """All requests, saved in one file.

    `on_change(what, id)` is called after a change on the thread that made it, with "new", "changed", "answers", "filled",
    "sent", "expired", "withdrawn", "show" or "named" (its session has another title), or with what the owner did with it: "aside",
    "read", "later", "back" (it waits again), "dismissed", "undone" or "removed" (deleted for good). The id of a question of the
    board begins with "q:". "asked" and "answering" are for the helper: a question of the owner, and the words of its answer.
    `publish(event, **fields)` sends an event to the listening programs.
    """

    def __init__(self, path: Path, publish: Callable[..., Any] = lambda event, **fields: None) -> None:
        self._path, self._publish = path, publish
        # Set by the app: reads the text of a request aloud, or stops that. `reading` is what is read now, with its id and state.
        self.on_read: Callable[[dict, dict], dict] | None = None
        self.on_read_stop: Callable[[], Any] = lambda: None
        self.reading: dict | None = None
        self.helper: Callable[[], bool] = lambda: False  # a program listens that answers questions right away. Set by the app
        self.typing: dict[tuple[str, str, str], str] = {}  # what the owner is writing to the helper: by request, "item" or "note", and its id
        self._helped: set[str] = set()  # requests for which a helper may still run
        self._lock = threading.Condition(threading.RLock())
        self.on_change: Callable[[str, str], None] = lambda what, request_id: None
        self.requests: dict[str, dict] = {}  # by id, the oldest first
        self.marks: dict[str, dict] = {}  # questions of the board the owner put away, by "q:" and id: "aside", "later" or "dismissed"
        self.removed: dict[str, int] = {}  # requests the owner dismissed: only the id and the time
        self.replaced: dict[str, dict] = {}  # requests that live on in another one: "by" its id, and "at" the time
        self.questions: Callable[[], list[dict]] = list  # the open questions of the board, to find the ones of a card
        self._known: tuple[str, dict, dict] = ("", {}, {})  # from the board: its program, the sessions by id, and by the name of a task
        self._told: dict[str, float] = {}  # when the program was last asked to take a dismissed question off its board
        self.on_screen = ""  # the id of the request the owner sees now
        self._undo: tuple[str, dict] | None = None  # what the answers of a request were before the last big step
        self._load()

    # ---- the file ----

    def _load(self) -> None:
        # ".new" is there without the file itself only when the app was killed between the two renames of `_save`.
        for path in (self._path, self._path.with_suffix(".new"), self._path.with_suffix(".bak")):
            try:
                whole = json.loads(path.read_text(encoding="utf-8"))
                saved = whole["requests"]
                if not isinstance(saved, list):
                    raise ValueError("requests is no list")
            except FileNotFoundError:
                continue
            except Exception:
                log.exception("the saved requests could not be read: %s", path.name)
                continue
            for raw in saved:
                try:
                    request = self._read(raw)
                    self.requests[request["id"]] = request
                except Exception:  # one damaged request must not cost the others
                    log.exception("one saved request could not be read")
            self.removed = self._entries(whole, "removed", int)
            self.replaced = self._entries(whole, "replaced", lambda about: {"by": str(about["by"]), "at": int(about["at"])})
            self.marks = self._entries(whole, "questions", _mark)
            before = self.requests
            try:
                self._join_versions()
            except Exception:  # then they stay apart, but none is lost
                log.exception("the versions of a request could not be joined")
                self.requests, self.replaced = before, self._entries(whole, "replaced", lambda about: {"by": str(about["by"]), "at": int(about["at"])})
            return

    @staticmethod
    def _entries(whole: dict, name: str, read: Callable[[Any], Any]) -> dict:
        """One of the small lists of the file, without the entries that are damaged."""
        found = {}
        for key, value in (whole.get(name) if isinstance(whole.get(name), dict) else {}).items():
            try:
                found[str(key)] = read(value)
            except Exception:
                log.exception("a saved entry of %r could not be read", name)
        return found

    def _join_versions(self) -> None:
        """Before 26 December 2026 every version of a request was a request of its own. They become one, the newest, with everything
        the owner marked in any of them."""
        joined = False
        keys = [request["id"] for request in sorted(self.open(), key=lambda request: request["at"])]  # of two from the same moment, the later one in the file is the newer
        for place, key in enumerate(keys):
            newest = self.requests[key]
            old = self._before(newest, [self.requests[each] for each in keys[:place] if each in self.requests])
            if old is None:
                continue
            seen = newest.get("shown") == newest["version"]
            away = {key: newest[key] for key in ("aside", "read", "later") if key in newest}
            made = self._new_version(old, {**{key: value for key, value in newest.items() if key not in away}, "items": [dict(item) for item in newest["items"]]})
            made["answers"] = {**made["answers"], **newest["answers"]}
            made["comment"] = "\n".join(dict.fromkeys(words for words in (old["comment"], newest["comment"]) if words))
            first = max((int(note["id"][1:]) for note in old["notes"] if note["id"][1:].isdigit()), default=0)
            made["notes"] = [*old["notes"], *({**note, "id": f"n{first + at}", "version": made["version"]} for at, note in enumerate(newest["notes"], 1))]
            moved = {note["id"]: f"n{first + at}" for at, note in enumerate(newest["notes"], 1)}
            made["questions"] = [{**each, "id": f"q{at}"} for at, each in enumerate([*old["questions"], *(
                {**each, "about": {"note": moved.get(each["about"]["note"], "")} if "note" in each["about"] else each["about"]} for each in newest["questions"])], 1)]
            if not (away.get("read") and (made["notes"] or made["comment"] or made["answers"])):  # they read it, but did not send what they had marked
                made.update(away)
            if seen:  # they had the newest text on the screen
                made.update(shown=made["version"], around=0)
            self.requests = {key: made if key == old["id"] else request for key, request in self.requests.items() if key != newest["id"]}
            self.replaced[newest["id"]] = {"by": old["id"], "at": now_ms()}
            joined = True
        if joined:
            log.info("requests that were versions of each other are one now: %d are left open", len(self.open()))
            self._save()

    @staticmethod
    def _read(raw: dict) -> dict:
        request = clean_request(raw)
        request.update({key: raw[key] for key in ("sent_at", "closed_at", "reason", "declined", "approved") if key in raw})
        request["notes"] = [ReviewStore._note(note) for note in raw.get("notes", [])]
        request["questions"] = [ReviewStore._question(each) for each in raw.get("questions", [])]
        if isinstance(earlier := raw.get("earlier"), dict):
            request["earlier"] = {"document": str(earlier.get("document", "")), "blocks": earlier.get("blocks", []), "version": int(earlier["version"]), "comment": str(earlier.get("comment", ""))}
        request.update(id=str(raw["id"]), version=int(raw["version"]), state=raw["state"], at=int(raw["at"]), expires=int(raw["expires"]),
                       comment=str(raw.get("comment", "")),
                       **({"updated": int(raw["updated"])} if raw.get("updated") else {}), fills=int(raw.get("fills", 0)), around=int(raw.get("around", 0)), shown=int(raw.get("shown", 0)))
        if request["state"] not in STATES:
            raise ValueError("unknown state")
        if request["state"] == DISMISSED:
            request["dismissed"] = {"at": int(raw["dismissed"]["at"]), "was": str(raw["dismissed"]["was"]), "card": str(raw["dismissed"].get("card", ""))}
        if raw.get("aside"):
            request.update(aside=int(raw["aside"]), **({"read": True} if raw.get("read") is True else {}))
        elif raw.get("later"):
            request["later"] = _later(raw["later"])
        was = {item["id"]: item["was"] for item in raw["items"] if isinstance(item.get("was"), dict)}
        for item in request["items"]:
            if item["id"] in was:
                item["was"] = {"text": str(was[item["id"]].get("text", "")), "answer": str(was[item["id"]].get("answer", ""))}
        known = {item["id"] for item in request["items"]}
        request["answers"] = {str(key): {part: str(value[part]) for part in ("answer", "details", "by") if value.get(part)}
                              for key, value in raw.get("answers", {}).items() if key in known and isinstance(value, dict)}
        return request

    @staticmethod
    def _note(raw: Any) -> dict:
        """A note on the text. `start` is where the selected part begins, for drawing it again; the other places are for the program."""
        note = {"id": str(raw["id"]), "kind": raw["kind"], "quote": str(raw["quote"])[:MOST_QUOTE], "text": str(raw.get("text", ""))[:MOST_WORDS],
                "start": int(raw["start"]), "nth": int(raw.get("nth", 0)), "of": int(raw.get("of", 1)), "version": int(raw["version"]),
                **{key: str(raw[key])[:500] for key in ("heading", "around") if raw.get(key)}}
        if note["kind"] not in NOTES or not note["quote"].strip():
            raise ValueError("not a note")
        return note

    @staticmethod
    def _question(raw: dict) -> dict:
        """A saved question to the helper. One that had no answer yet gets none any more."""
        kind = "item" if "item" in raw["about"] else "note"
        made = {"id": str(raw["id"]), "about": {kind: str(raw["about"][kind])}, "part": str(raw.get("part", ""))[:MOST_QUOTE], "question": str(raw["question"])[:MOST_WORDS],
                "answer": str(raw.get("answer", ""))[:MOST_WORDS], "state": raw["state"], "at": int(raw["at"]),
                **{key: str(raw[key])[:500] for key in ("heading", "why", "passed") if raw.get(key)}, **({"unsure": True} if raw.get("unsure") is True else {})}
        if made["state"] not in QUESTION_STATES:
            raise ValueError("unknown state of a question")
        return {**made, "state": FAILED, "why": "It was closed before the answer came."} if pending(made) else made

    def _save(self) -> None:
        now = now_ms()
        self.requests = {key: request for key, request in self.requests.items()
                         if request["state"] == WAITING or now - request.get("closed_at", now) < KEEP_DAYS * DAY_MS}
        self.removed = {key: at for key, at in self.removed.items() if now - at < KEEP_DAYS * DAY_MS}
        self.replaced = {key: about for key, about in self.replaced.items() if now - about["at"] < KEEP_DAYS * DAY_MS}
        new = self._path.with_suffix(".new")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(json.dumps({"requests": list(self.requests.values()), "questions": self.marks, "removed": self.removed, "replaced": self.replaced}, ensure_ascii=False), encoding="utf-8")
            if self._path.exists():
                os.replace(self._path, self._path.with_suffix(".bak"))
            os.replace(new, self._path)
        except OSError:
            log.exception("the requests could not be saved")

    def _changed(self, what: str, request_id: str) -> None:
        try:
            self.on_change(what, request_id)
        except Exception:
            log.exception("the listener for the requests failed")

    # ---- what a program does ----

    def get(self, request_id: str) -> dict:
        request = self.requests.get(request_id)
        if request is None and request_id in self.replaced:
            raise Closed(f"a newer version took the place of this request: {self._latest(request_id)}")
        if request is None and request_id in self.removed:
            raise Closed("the owner dismissed this request")
        if request is None:
            raise Unknown(f"there is no request {request_id!r}")
        return request

    def _open(self, request_id: str) -> dict:
        """A request that still waits. Call with the lock held."""
        request = self.get(request_id)
        if request["state"] != WAITING:
            raise Closed(f"this request is {request['state']} already")
        return request

    def waiting(self) -> list[dict]:
        """The requests that wait for the owner now, the oldest first."""
        return [request for request in list(self.requests.values()) if waits(request)]

    def open(self) -> list[dict]:
        """All that can still be answered, also what is set aside or left for later."""
        return [request for request in list(self.requests.values()) if request["state"] == WAITING]

    # ---- one card for each session ----

    def card(self, about: dict) -> str:
        """The session a request, or a question of the board, belongs to: they stand in one card. A program that names no session has
        a card for each request, and the program of the board one for what it asks for itself."""
        if "choices" in about or "who" in about:  # a question of the board
            return about.get("sessionId") or f"{about['who'].place}\n{about['who'].name}"
        session = about.get("session") or {}
        if known := session.get("id") or about["from"].get("id"):
            return known
        if session or about["from"]["name"] == self._known[0]:
            return "\n".join(who(about)[:2])
        return about["id"]

    def together(self, key: str) -> list[str]:
        """The keys of everything in the card of this request or question that stands in the same place: what waits, what was left for
        later, what was set aside, or what was read. One click is for all of it."""
        questions = {f"q:{question['id']}": question for question in self.questions()}
        with self._lock:
            about = questions.get(key) or self.requests.get(key)
            over = "dismissed" in self.marks.get(key, {}) if key.startswith("q:") else about is not None and about["state"] != WAITING and not put_away(about)
            if about is None or over:  # nothing else goes with one that is over
                return [key]
            here = self.card(about)
            mark = lambda each: self.marks.get(each, {}) if each.startswith("q:") else self.requests[each]
            away = lambda each: next((part for part in ("read", "aside", "later") if mark(each).get(part)), "")
            open_now = [request["id"] for request in self.requests.values() if self.card(request) == here
                        and (request["state"] == WAITING or (away(key) in ("aside", "read") and put_away(request)))]
            open_now += [each for each, question in questions.items() if self.card(question) == here and "dismissed" not in self.marks.get(each, {})]
            return [key, *(each for each in open_now if each != key and away(each) == away(key))]

    def _latest(self, request_id: str) -> str:
        """The request that took the place of this one, or the same id."""
        for _ in range(len(self.replaced)):
            if request_id not in self.replaced:
                break
            request_id = self.replaced[request_id]["by"]
        return request_id

    def _before(self, made: dict, among: list[dict]) -> dict | None:
        """The open request `made` is a newer version of. Only one of the same sender, for the same session."""
        self_made = made.get("id", "")
        mine = [request for request in reversed(among) if request["id"] != self_made and _sender(request) == _sender(made)
                and (request.get("session") is None and made.get("session") is None or self.card(request) == self.card({"id": "", **made}))]
        follows = self._latest(made.get("follows", ""))
        return next((request for request in mine if request["id"] == follows), None) or next((request for request in mine if newer_of(request, made)), None)

    def add(self, body: Any) -> dict:
        """A new request. The same one again, for example after a lost answer, is the one that waits already. A newer version of one
        that is open takes its place under the same id, and is told with `updated`. `from.id` keeps two senders of one name apart; a
        report the owner has read is shown again."""
        made = clean_request(body)
        with self._lock:
            self._name(made)
            waiting = [request for request in self.open() if not request.get("aside")]  # what is put away must not keep a program from asking
            same = next((request for request in self.open() if not request.get("read") and _same_request(request, made)), None)
            if same is not None:
                return self.told(same["id"])
            if (old := self._before(made, self.open())) is not None:
                made = self._new_version(old, made)  # also of one that was put away: it waits again, as a new one would
                self._forget_undo(old["id"])
            else:
                if len(waiting) >= MOST_WAITING or sum(1 for request in waiting if request["from"]["name"] == made["from"]["name"]) >= MOST_OF_ONE:
                    raise TooMany("too many requests wait for the owner already: change or take back one of yours")
                now = now_ms()
                made.update(id=f"r-{uuid4().hex[:8]}", version=1, state=WAITING, at=now, comment="", answers={}, notes=[], questions=[], fills=0, around=0,
                            expires=now + made.get("expires_minutes", KEEP_DAYS * 1440) * 60_000)
            self.requests = {**self.requests, made["id"]: made}  # a new one, so that the window can go through the old one meanwhile
            self._save()
            self._lock.notify_all()
        self._changed("new" if old is None else "changed", made["id"])
        if old is not None and made.get("asked"):
            self._changed("show", made["id"])
        return {**self.told(made["id"]), **({} if old is None else {"updated": True})}

    def change(self, request_id: str, body: Any) -> dict:
        """The whole request again. Answers to points that stayed the same are kept."""
        made = clean_request(body)
        with self._lock:
            old = self._open(request_id)
            if "session" in old:
                made.setdefault("session", old["session"])
            self._name(made)
            away = {key: old[key] for key in ("aside", "later") if key in old and not old.get("read")}
            made = self._new_version(old, made)
            # What the owner put away stays there. A report they have read is a new one to read.
            made.update(away)
            self.requests[request_id] = made
            self._forget_undo(request_id)
            self._save()
            self._lock.notify_all()  # one that was read waits again
        self._changed("changed", request_id)
        return self.told(request_id)

    @staticmethod
    def _new_version(old: dict, made: dict) -> dict:
        """`made` in the place of `old`: with its id, and with what the owner marked as far as it still counts. Call with the lock held."""
        before, answers = {item["id"]: item for item in old["items"]}, {}
        for item in made["items"]:
            known = before.get(item["id"])
            if known is None:
                continue
            given = old["answers"].get(item["id"], {})
            if same_point(known, item):
                if given:
                    answers[item["id"]] = given
                if known.get("was"):
                    item["was"] = known["was"]
                continue
            # Changed twice before a new answer: what the owner said to the first text is still the last they said.
            item["was"] = known["was"] if known.get("was") and not given else {"text": known["text"], "answer": _was_said(known, given)}
        now, words = now_ms(), lambda request: [request.get(key) for key in ("title", "why", "after", "blocks", "document", "plan")]
        # What stands around the points, such as the report, changed after the owner answered: they are told, their answers stay.
        # A plan they have had on the screen counts too: what they read is not what they would approve now.
        touched = old["answers"] or old["comment"] or old["notes"] or (made.get("plan") and old.get("shown"))
        around = old["version"] + 1 if words(old) != words(made) and touched else old["around"]
        made.update(id=old["id"], version=old["version"] + 1, state=WAITING, at=old["at"], updated=now, comment=old["comment"], answers=answers, notes=old["notes"], questions=old["questions"], fills=old["fills"], around=around, shown=old.get("shown", 0),
                    expires=now + made["expires_minutes"] * 60_000 if "expires_minutes" in made else old["expires"])
        if notes_in(made) and has_text(old) and [old.get("document"), old["blocks"]] != [made.get("document"), made["blocks"]]:
            # The text the notes were made on, so the owner can see what became of each part.
            made["earlier"] = {"document": old.get("document", ""), "blocks": old["blocks"], "version": old["version"], "comment": old["comment"]}
        elif notes_in(made) and "earlier" in old:
            made["earlier"] = old["earlier"]
        return made

    def withdraw(self, request_id: str, reason: str = "") -> dict:
        with self._lock:
            request = self._open(request_id)
            self._close(request, WITHDRAWN, reason=_words(reason, "reason")[:500])
        self._changed("withdrawn", request_id)
        return self.told(request_id)

    def show(self, request_id: str) -> dict:
        """The owner asked to see it: the window opens."""
        with self._lock:
            self._open(request_id)
        self._changed("show", request_id)
        return self.told(request_id)

    # ---- reading aloud ----

    def read_aloud(self, request_id: str, body: Any) -> dict:
        """Reads the text of a request to the owner, in the window: from the start, from a heading, or on from where it stopped."""
        given = _Reader(body or {}, "the body").text("heading", most=MOST_WORDS).out
        for name in ("section_only", "go_on"):
            if not isinstance((body or {}).get(name, False), bool):
                raise ValueError(f"{name} must be true or false")
            given[name] = (body or {}).get(name, False)
        if given["section_only"] and not given.get("heading"):
            raise ValueError("section_only needs a heading")
        with self._lock:
            request = self.get(request_id)
        if not has_text(request):
            raise ValueError("this request has no plan and no report to read")
        if self.on_read is None:
            raise Closed("reading aloud does not work here")
        return {**self.told(request_id), "reading": self.on_read(request, given)}

    def stop_reading(self, request_id: str) -> dict:
        if (self.reading or {}).get("id") == request_id:
            self.on_read_stop()
        return self.told(request_id)

    def reading_is(self, state: dict | None) -> None:
        """What is read now, or None. Programs hear of a new state, not of every sentence."""
        before, self.reading = self.reading or {}, state
        now = state or {"id": before.get("id", ""), "state": "off"}
        if now["id"] and (now["id"], now["state"]) != (before.get("id"), before.get("state")):
            self._publish("review.reading", **{key: value for key, value in now.items() if key != "sentence"})

    def _read_now(self, request_id: str) -> dict:
        now = self.reading
        return {} if now is None or now["id"] != request_id else {"reading": {key: value for key, value in now.items() if key != "id"}}

    # ---- the helper: a question of the owner is answered at once, where it was asked ----

    def ask(self, request_id: str, kind: str, key: str, words: str, start: bool = True) -> str:
        """The owner asks about a point ("item") or a marked part ("note"). It answers nothing and approves nothing. Returns the id of
        the question, or nothing. `start` False: it was written but never asked, and is only kept for the session."""
        words = words.replace("\x00", "").strip()[:MOST_WORDS] or EXPLAIN
        with self._lock:
            request = self.requests.get(request_id)
            if request is None or request["state"] != WAITING or len(request["questions"]) >= MOST_ASKED:
                return ""
            before = asked_about(request, kind, key)
            about = next((each for each in request["items" if kind == "item" else "notes"] if each["id"] == key), None)
            if about is None or (before and pending(before[-1])):
                return ""
            again = before and before[-1]["state"] == FAILED and before[-1]["question"] == words and not before[-1].get("passed")
            others = [each for each in request["questions"] if not (again and each is before[-1])]
            made = {"id": f"q{max((int(each['id'][1:]) for each in request['questions'] if each['id'][1:].isdigit()), default=0) + 1}", "about": {kind: key},
                    "part": about["text"] if kind == "item" else about["quote"], "question": words, "answer": "", "state": ASKED if start else FAILED, "at": now_ms(),
                    **({"heading": about["heading"]} if kind == "note" and about.get("heading") else {}), **({} if start else {"why": "It was not asked before the answers were sent."})}
            request["questions"] = [*others, made]
            if kind == "note":  # without an answer it goes along as the note it is
                request["notes"] = [{**note, "text": words} if note["id"] == key else note for note in request["notes"]]
            if start:
                self._helped.add(request_id)
            self._save()
        self.typing.pop((request_id, kind, key), None)
        if start:
            self._publish("review.asked", id=request_id, question=made["id"])
        self._changed("asked", request_id)
        return made["id"]

    def _asked(self, request_id: str, question_id: str) -> tuple[dict, dict]:
        """A request and one of its questions. Call with the lock held."""
        request = self.get(request_id)
        question = next((each for each in request["questions"] if each["id"] == question_id), None)
        if question is None:
            raise Unknown(f"there is no question {question_id!r}")
        return request, question

    def _set_question(self, request: dict, question_id: str, **parts: Any) -> None:
        request["questions"] = [{**each, **parts} if each["id"] == question_id else each for each in request["questions"]]

    def asked(self, request_id: str, question_id: str) -> dict:
        """Everything the helper needs to answer."""
        with self._lock:
            request, question = self._asked(request_id, question_id)
            (kind, key), = question["about"].items()
            earlier = [{"question": each["question"], "answer": each["answer"]} for each in asked_about(request, kind, key) if each["state"] == DONE and each["at"] <= question["at"] and each["id"] != question_id]
            item = next((each for each in request["items"] if kind == "item" and each["id"] == key), None)
            return {"id": question_id, "request": request["id"], "version": request["version"], "state": question["state"], "question": question["question"], "answer": question["answer"], "part": question["part"],
                    **({"heading": question["heading"]} if question.get("heading") else {}), **({"point": item} if item is not None else {}), "earlier": earlier,
                    **{name: request[name] for name in ("title", "why", "document", "blocks", "session", "from") if request.get(name)}, "plan": bool(request.get("plan"))}

    def answered(self, request_id: str, question_id: str, body: Any) -> dict:
        """The words of the helper: the whole answer so far, again and again, then with "done". It never answers a point."""
        given = _Reader(body, "the body").text("text", most=MOST_WORDS).one_of("state", (WORKING, DONE, FAILED), True).text("error", most=500).mark("unsure").out
        with self._lock:
            request, question = self._asked(request_id, question_id)
            if not pending(question):
                raise Closed("this question waits for no answer any more")
            if given["state"] == DONE and not given.get("text"):
                given.update(state=FAILED, error="The answer was empty.")
            self._set_question(request, question_id, state=given["state"], answer=given.get("text", question["answer"]),
                               **({"why": given.get("error") or "The helper had a problem."} if given["state"] == FAILED else {}), **({"unsure": True} if given.get("unsure") else {}))
            if given["state"] != WORKING:
                self._save()
        self._changed("answering", request_id)
        return {"id": question_id, "state": given["state"]}

    def give_up(self, request_id: str, question_id: str, why: str) -> bool:
        """No answer comes."""
        with self._lock:
            request = self.requests.get(request_id)
            if request is None or not any(each["id"] == question_id and pending(each) for each in request["questions"]):
                return False
            self._set_question(request, question_id, state=FAILED, why=why)
            self._save()
        self._changed("answering", request_id)
        return True

    @property
    def program(self) -> str:
        """The name of the program of the board, for a button."""
        return self._known[0] or "the assistant"

    @staticmethod
    def _stop_asking(request: dict) -> bool:
        """What waits for an answer gets none any more. Call with the lock held."""
        waits_now = any(pending(each) for each in request["questions"])
        if waits_now:
            request["questions"] = [{**each, "state": FAILED, "why": "It was closed before the answer came."} if pending(each) else each for each in request["questions"]]
        return waits_now

    def leave(self, request_id: str = "") -> None:
        """The window or the request was closed: the helper ends. Without an id those of all requests."""
        for key in [key for key in list(self._helped) if request_id in ("", key)]:
            with self._lock:
                self._helped.discard(key)
                if (request := self.requests.get(key)) is not None and self._stop_asking(request):
                    self._save()
            self._publish("review.left", id=key)

    def can_pass(self, request: dict) -> list[str]:
        """Who can get a question instead of the helper."""
        return [*([SESSION] if (request.get("session") or {}).get("id") or request["from"].get("id") else []), MANAGER]

    def pass_on(self, request_id: str, question_id: str, to: str) -> bool:
        """The owner gives a question to the session, or to the program of the board."""
        with self._lock:
            request = self.requests.get(request_id)
            question = next((each for each in request["questions"] if each["id"] == question_id), None) if request is not None and request["state"] == WAITING else None
            if question is None or pending(question) or question.get("passed") or to not in self.can_pass(request):
                return False
            self._set_question(request, question_id, passed=to)
            self._save()
        self._publish("review.passed", id=request_id, question=question_id, choice=to)
        self._changed("asked", request_id)
        return True

    @staticmethod
    def _questions_told(request: dict) -> dict:
        """The questions to the helper with what it said. They are told at any time: they answer nothing."""
        return {"questions": [{key: value for key, value in each.items() if key != "why"} for each in request["questions"]]} if request["questions"] else {}

    def fill(self, request_id: str, body: Any) -> dict:
        """Puts in what the owner said, marked "from your voice". It is a draft like a click, and never sends."""
        if not isinstance(body, dict) or not isinstance(body.get("answers"), list) or not body["answers"]:
            raise ValueError('send {"answers": [{"item": "p1", "answer": "yes", "details": ""}]}')
        if len(body["answers"]) > MOST_ITEMS:
            raise ValueError(f"answers has more than {MOST_ITEMS} entries")
        with self._lock:
            request = self._open(request_id)
            items, wanted = {item["id"]: item for item in request["items"]}, []
            for index, value in enumerate(body["answers"]):
                where = f"answers[{index}]"
                given = _Reader(value, where).text("item", True, MOST_NAME).text("answer", most=MOST_WORDS).text("details", most=MOST_WORDS).one_of("mark", ("other", "ask")).out
                item = items.get(given["item"])
                if item is None:
                    raise ValueError(f"{where}.item is not one of this request")
                if any(given["item"] == other["item"] for other in wanted):
                    raise ValueError(f"{where}.item is in the list twice")
                self._fill_mark(item, given, where)
                if "answer" in given:
                    self._check_answer(item, given["answer"], where)
                elif "details" not in given:
                    raise ValueError(f"{where} has no answer and no details")
                wanted.append(given)
            self._undo = (request_id, request["answers"])
            new = {given["item"]: {**request["answers"].get(given["item"], {}), **{key: given[key] for key in ("answer", "details") if key in given}, "by": VOICE}
                   for given in wanted}
            request["answers"] = {**request["answers"], **new}
            request["fills"] += 1
            self._save()
        self._changed("filled", request_id)
        return self.told(request_id)

    @staticmethod
    def _fill_mark(item: dict, given: dict, where: str) -> None:
        """"other" or "ask" as a program writes them, in `mark` or as the answer. An option with that id is the option."""
        mark, answer = given.pop("mark", ""), given.get("answer", "")
        if has_buttons(item) and answer in MARKS:
            raise ValueError(f"{where}.answer is not allowed: use mark")
        if not mark and has_buttons(item) and answer in ("other", "ask") and answer not in [option["id"] for option in item.get("options", [])]:
            mark = answer
        if not mark:
            return
        if not has_buttons(item):
            raise ValueError(f"{where}.mark is only for yes-no and choice: write the words as the answer")
        if answer not in ("", mark):
            raise ValueError(f"{where} has a mark and another answer")
        if mark == "other" and not given.get("details"):
            raise ValueError(f"{where}.details must have the owner's words for \"other\"")
        given["answer"] = next(key for key, (name, _label) in MARKS.items() if name == mark)

    @staticmethod
    def _check_answer(item: dict, answer: str, where: str) -> None:
        if mark_in(item, answer):
            return
        allowed = {YES_NO: ["yes", "no"], CHOICE: [option["id"] for option in item.get("options", [])], STEP: []}.get(item["kind"])
        if allowed is not None and answer not in allowed:
            raise ValueError(f"{where}.answer must be " + (f"one of: {', '.join(allowed)}" if allowed else "left out for a step: use details"))

    def told(self, request_id: str, wait: float = 0) -> dict:
        """What a program may know. Drafts are never told. `wait`: seconds to wait until the request is closed, or the owner sets
        it aside or takes it back from there."""
        end = time.monotonic() + min(max(wait, 0), LONGEST_WAIT)
        with self._lock:
            before = None
            if request_id in self.replaced:
                # It is no answer and no end: whoever asked has the newer one, and hears of that.
                latest = self._latest(request_id)
                open_now = self.requests.get(latest, {}).get("state") in (WAITING, DISMISSED)
                return {"id": request_id, "version": 0, "state": WAITING if open_now else REPLACED, "on_screen": False, "replaced_by": latest}
            while request_id not in self.removed:
                request = self.get(request_id)
                state = told_state(request)
                before = before or state
                if state not in (WAITING, SET_ASIDE, READ) or state != before or (left := end - time.monotonic()) <= 0:
                    break
                self._lock.wait(left)
            else:
                return {"id": request_id, "version": 0, "state": REMOVED, "on_screen": False, "reason": NO_ANSWER}
            told = {"id": request["id"], "version": request["version"], "state": state, "on_screen": self.on_screen == request_id, **self._read_now(request_id), **self._questions_told(request)}
            if state == WITHDRAWN and request.get("reason"):
                told["reason"] = request["reason"]
            if request["state"] != SENT:
                return told
            given = []
            for item in request["items"]:
                draft = request["answers"].get(item["id"], {})
                if draft.get("answer") or draft.get("details"):
                    answer, more = draft.get("answer", ""), {}
                    if mark := mark_in(item, answer):
                        name, label = MARKS[mark]
                        # A program that does not know marks must not take it for its own option with the same id.
                        answer, more = "" if name in [option["id"] for option in item.get("options", [])] else name, {"mark": name, "label": label}
                    elif item["kind"] == CHOICE and answer:
                        more = {"label": answer_words(item, answer)}
                    given.append({"item": item["id"], "answer": answer, **more,
                                  "details": draft.get("details", ""), "by": draft.get("by", CLICK), "text_seen": item["text"]})
            if request.get("plan"):
                told["approved"] = request.get("approved") is True
            if has_text(request) or request["notes"]:
                told["notes"] = [{**{key: note[key] for key in ("id", "kind", "quote", "text", "version")},
                                  "where": {key: note[key] for key in ("heading", "around", "nth", "of") if key in note}} for note in open_notes(request)]
            if request["comment"]:
                told["general_note"] = {"id": WHOLE, "about": whole_of(request), "text": request["comment"]}
            return {**told, "sent_at": request["sent_at"], "comment": request["comment"], "answers": given,
                    "not_answered": [item["id"] for item in request["items"] if counts(item) and not answer_of(request, item)],
                    "asked_back": [item["id"] for item in request["items"] if mark_in(item, answer_of(request, item)) == ASK],
                    **({"declined": True} if request.get("declined") else {})}

    def listed(self) -> dict:
        """Every request in short, for a program that wants to know how things stand: the open ones, then the last closed ones."""
        def short(request: dict) -> dict:
            made = {"id": request["id"], "from": {key: value for key, value in request["from"].items() if key != "id"}, "title": request["title"][:200], "state": told_state(request), "at": request["at"],
                    "points": progress(request)[1], **self._read_now(request["id"])}
            if request.get("task"):
                made["task"] = request["task"]
            if request.get("session"):
                made["session"] = {key: value for key, value in request["session"].items() if key != "id"}
            if request.get("later"):
                made["later"] = True
            if request.get("updated"):
                made["updated"] = request["updated"]
            if "closed_at" in request:
                made["closed_at"] = request["closed_at"]
            if request["state"] == SENT:
                made["answered"] = progress(request)[0]
                if request.get("plan"):
                    made["approved"] = request.get("approved") is True
                if notes_in(request):
                    made["notes"] = notes_in(request)
            return made

        with self._lock:
            order = lambda request: (request["state"] != WAITING, not waits(request), -request.get("closed_at", request["at"]))
            found = sorted(self.requests.values(), key=order)
            return {"requests": [short(request) for request in found[:MOST_LISTED]], "more": max(0, len(found) - MOST_LISTED),
                    "questions": [{"id": key[2:], "state": SET_ASIDE if mark.get("aside") else next(iter(mark))}
                                  for key, mark in ((key, mark.get("undo", mark)) for key, mark in self.marks.items()) if mark]}

    # ---- the owner puts it away ----

    def _put(self, key: str, what: str, fits: Callable[[dict], bool] = lambda request: True, **mark: Any) -> bool:
        """Sets the mark of a request or a question, and takes away the ones it had. False when there is no such open request, or
        when it is not one that `fits`."""
        with self._lock:
            if key.startswith("q:"):
                before, now = self.marks.get(key, {}), mark
                self.marks = {**{other: value for other, value in self.marks.items() if other != key}, **({key: mark} if mark else {})}
            else:
                request = self.requests.get(key)
                if request is None or request["state"] != WAITING or not fits(request):
                    return False
                before, told = {part: request[part] for part in ("aside", "read", "later") if part in request}, told_state(request)
                now = mark
                for part in before:
                    del request[part]
                request.update(mark)
                if mark.get("aside") and (mark.get("read") or "expires_minutes" not in request):
                    request["expires"] = mark["aside"] + KEEP_DAYS * DAY_MS
            if before == now:
                return False
            self._save()
            self._lock.notify_all()
        if not key.startswith("q:") and told != told_state(request):
            self._tell_state(request)
        self._changed(what, key)
        return True

    def _put_all(self, key: str, what: str, **mark: Any) -> bool:
        """The same for everything in the card of `key`."""
        return any([self._put(each, what, **mark) for each in self.together(key)])

    def _tell_state(self, request: dict, state: str = "", **more: str) -> None:
        self._publish("review.state", id=request["id"], state=state or told_state(request), title=request["title"], **more, **{"from": request["from"]["name"]})

    def saw(self, request_id: str, version: int) -> None:
        """The owner has this version on the screen."""
        with self._lock:
            request = self.requests.get(request_id)
            if request is not None and request["state"] == WAITING and request["version"] == version != request.get("shown"):
                request["shown"] = version
                self._save()

    def set_aside(self, key: str) -> bool:
        """Away from what waits, with everything the owner marked. Neither a yes nor a no, and it can still be answered."""
        return self._put_all(key, "aside", aside=now_ms())

    def read(self, request_id: str, version: int | None = None) -> bool:
        """The owner has read a report. It needs no Send. `version`: the one they saw; a newer one is not read."""
        fresh = lambda request: is_report(request) and not request.get("read") and version in (None, request["version"])
        return self._put(request_id, "read", fresh, aside=now_ms(), read=True)

    def later(self, key: str, when: str = BACK) -> bool:
        """It goes on waiting, and counts again at that time; with BACK when the owner comes back after it."""
        times = later_times(datetime.now())
        return self._put_all(key, "later", later={"at": round(times.get(when, times[BACK]).timestamp() * 1000), "back": when not in times or when == BACK})

    def put_back(self, key: str) -> bool:
        """It waits again, from "Set aside" or from "Later"."""
        return self._put_all(key, "back")

    def _left(self) -> dict[str, dict]:
        """What is left for later, by its key."""
        with self._lock:
            return {key: about["later"] for key, about in [*self.requests.items(), *self.marks.items()] if about.get("later") and about.get("state", WAITING) == WAITING}

    def wake(self, back: bool = False) -> list[str]:
        """What was left for later and is due waits again. `back`: the owner has just come back."""
        due = [key for key, later in self._left().items() if later["at"] <= now_ms() and (back or not later["back"])]
        return [key for key in due if self._put(key, "back")]

    def next_due(self) -> int | None:
        """When `wake` has something to do by the clock alone."""
        return min((later["at"] for later in self._left().values() if not later["back"]), default=None)

    # ---- dismissed: gone at once, and deleted a few seconds later ----

    def dismiss(self, key: str) -> bool:
        """The card is away from everywhere, without an answer. It is only hidden: nobody is told anything."""
        gone, now = [], now_ms()
        with self._lock:
            whole = self.together(key)
            card = f"{whole[0]} {now}"  # what goes with one click comes back with one click, also when the board is not there then
            for each in whole:
                request = self.requests.get(each)
                if each.startswith("q:"):
                    if "dismissed" in (before := self.marks.get(each, {})):
                        continue
                    self.marks = {**self.marks, each: {"dismissed": now, "undo": before, "card": card}}
                elif request is None or request["state"] == DISMISSED:
                    continue
                else:
                    request.update(dismissed={"at": now, "was": request["state"], "card": card}, state=DISMISSED)
                gone.append(each)
            if gone:
                self._save()
        for each in gone:
            self._changed("dismissed", each)
        return bool(gone)

    def dismissed(self) -> list[str]:
        """The keys of what can still be brought back, the newest last."""
        return [key for _at, key in self._gone()]

    def _gone(self) -> list[tuple[int, str]]:
        with self._lock:
            found = [(request["dismissed"]["at"], key) for key, request in self.requests.items() if request["state"] == DISMISSED]
            return sorted(found + [(mark["dismissed"], key) for key, mark in self.marks.items() if "undo" in mark])

    def dismissed_with(self, key: str) -> list[str]:
        """What went with the same click, this one too."""
        with self._lock:
            gone = [each for _at, each in self._gone()]
            card = lambda each: (self.marks[each] if each.startswith("q:") else self.requests[each]["dismissed"]).get("card")
            return [each for each in gone if each == key or (key in gone and card(key) and card(each) == card(key))]

    def undismiss(self, key: str) -> bool:
        """As it was before that click, with everything that went with it."""
        with self._lock:
            if not (back := self.dismissed_with(key)):
                return False
            for each in back:
                if each.startswith("q:"):
                    before = self.marks[each]["undo"]
                    self.marks = {**{other: mark for other, mark in self.marks.items() if other != each}, **({each: before} if before else {})}
                else:
                    self.requests[each].update(state=self.requests[each].pop("dismissed")["was"])
            self._save()
        for each in back:
            self._changed("undone", each)
        return True

    def finish_dismissed(self, all_of_them: bool = False) -> int:
        """Deletes for good what can no longer be undone, so that its program can take it off its own list too. Returns the
        milliseconds until the next one is due, or -1."""
        with self._lock:
            now, wait, gone, asked = now_ms(), -1, [], []
            for key in self.dismissed():
                at = self.marks[key]["dismissed"] if key.startswith("q:") else self.requests[key]["dismissed"]["at"]
                if not all_of_them and 0 <= now - at < UNDO_MS:
                    wait = UNDO_MS - (now - at)
                    break
                (asked if key.startswith("q:") else gone).append(key)
            # Of one that is over, or that they have read, its program has heard how it ended.
            closed = [self.requests[key] for key in gone]
            unheard = [request["id"] for request in closed if request["dismissed"]["was"] == WAITING and not request.get("read")]
            self.requests = {key: request for key, request in self.requests.items() if key not in gone}
            self.removed = {**self.removed, **{key: now for key in unheard}}
            self.marks = {key: {"dismissed": mark["dismissed"]} if key in asked else mark for key, mark in self.marks.items()}
            if gone or asked:
                self._save()
                self._lock.notify_all()
            if gone:
                self._save()  # the copy from before had them too
        for request in closed:
            self._forget_undo(request["id"])
            if request["id"] in unheard:
                self._publish("review.dismissed", id=request["id"], title=request["title"], **{"from": request["from"]["name"]})
            self._changed("removed", request["id"])
        for key in asked:
            self._ask_to_close(key)
            self._changed("removed", key)
        return wait

    def _ask_to_close(self, key: str) -> None:
        if (now := time.monotonic()) - self._told.get(key, -TELL_AGAIN_SECONDS) >= TELL_AGAIN_SECONDS:
            self._told[key] = now
            self._publish("assistant.action", action="dismissed", question=key[2:])

    def program_came(self) -> None:
        """Another program listens now. What was said before may have reached nobody, so its next board is answered at once."""
        self._told = {}

    # ---- what the board says ----

    def board_is(self, board: dict) -> None:
        """The board of a program that is connected. Marks of questions that are no longer on it are gone, and a dismissed one that is
        still there was not heard: the program was away."""
        known = {f"q:{question['id']}" for question in board["questions"]}
        with self._lock:
            if self.marks.keys() - known:
                self.marks = {key: mark for key, mark in self.marks.items() if key in known}
                self._told = {key: at for key, at in self._told.items() if key in known}
                self._save()
            again = [key for key, mark in self.marks.items() if "dismissed" in mark and "undo" not in mark]  # so it hears once more
        for key in again:
            self._ask_to_close(key)

    def sessions_are(self, board: dict) -> None:
        """The titles and workspaces of the sessions, as the program of the board knows them now."""
        said = lambda title, place, key=None: {"title": title, **({} if place is None else {"place": place}), **({"id": key} if key else {})}
        by_id = {task["sessionId"]: said(task["session"], task.get("place")) for task in board["tasks"] if task.get("sessionId") and task.get("session")}
        by_id |= {session["id"]: said(session["title"], session.get("place")) for session in board.get("sessions", [])}
        by_task = {task["name"].casefold(): said(task["session"], task.get("place"), task.get("sessionId")) for task in board["tasks"] if task.get("session")}
        if self._known == (known := (board["name"], by_id, by_task)):
            return
        with self._lock:
            self._known = known
            named = [key for key, request in self.requests.items() if self._name(request)]
            if named:
                self._save()
        for key in named:
            self._changed("named", key)

    def _name(self, request: dict) -> bool:
        """Gives a request the newest title and workspace of its session. A program that names only the task means the session of that
        task. True when that changed something."""
        program, by_id, by_task = self._known
        sender, old = request["from"], request.get("session")
        key = (old or sender).get("id") or sender.get("id")
        if key:
            new = {**(old or {}), "id": key, **by_id[key]} if key in by_id else old
        elif sender["name"] != program:
            return False
        elif old is not None and request["state"] != WAITING:
            return False  # it is over: another task can have the same name now
        elif (new := by_task.get(request.get("task", "").casefold(), old)) is None and "place" in sender:
            request["from"] = {"name": sender["name"]}  # it asks for itself, so it is in no workspace
            return True
        if new is not None and not new.get("place"):
            new = {part: value for part, value in new.items() if part != "place"}
        if new == old:
            return False
        request["session"] = new
        return True

    # ---- what the owner does ----

    def _forget_undo(self, request_id: str) -> None:
        if self._undo is not None and self._undo[0] == request_id:
            self._undo = None

    def _draft(self, request_id: str, item_id: str, seen: dict | None = None, **parts: str) -> bool:
        """`seen`: the point as it was drawn while the owner typed. When a program changed it since, the words belong to the old text."""
        with self._lock:
            request = self.requests.get(request_id)
            item = next((item for item in request["items"] if item["id"] == item_id), None) if request is not None else None
            if item is None or request["state"] != WAITING:
                return False
            if seen is not None and not same_point(seen, item):
                if item.get("was"):
                    late = {key: value for key, value in parts.items() if key != "by"}
                    said = _was_said(seen, {"answer": "", "details": "", **late})
                    if said and said not in item["was"]["answer"]:
                        item["was"] = {**item["was"], "answer": " · ".join(words for words in (item["was"]["answer"], said) if words)}
                        self._save()
                return False
            draft = {**request["answers"].get(item_id, {}), **parts}
            draft = {key: value for key, value in draft.items() if value}
            if not (draft.get("answer") or draft.get("details")):
                draft = {}
            if draft == request["answers"].get(item_id, {}):
                return False
            others = {key: value for key, value in request["answers"].items() if key != item_id}
            request["answers"] = {**request["answers"], item_id: draft} if draft else others
            self._forget_undo(request_id)
            self._save()
        self._changed("answers", request_id)
        return True

    def answer(self, request_id: str, item_id: str, answer: str, seen: dict | None = None) -> bool:
        """The owner answers a point; an empty answer takes theirs back."""
        return self._draft(request_id, item_id, seen, answer=answer, by=CLICK)

    def details(self, request_id: str, item_id: str, details: str, seen: dict | None = None) -> bool:
        return self._draft(request_id, item_id, seen, details=details.replace("\x00", "")[:MOST_WORDS] if details.strip() else "")

    def write(self, request_id: str, item_id: str, words: str, seen: dict | None = None) -> bool:
        """The answer to a point the owner writes."""
        return self._draft(request_id, item_id, seen, answer=words.replace("\x00", "")[:MOST_WORDS] if words.strip() else "", by=CLICK)

    def comment(self, request_id: str, words: str) -> bool:
        """The owner's note on the whole document or request. A report they had read waits again with it, else it could not be sent."""
        with self._lock:
            request = self.requests.get(request_id)
            words = words.replace("\x00", "")[:MOST_WORDS]
            words = words if words.strip() else ""
            if request is None or request["state"] != WAITING or request["comment"] == words:
                return False
            request["comment"] = words
            self._save()
        self._changed("answers", request_id)
        if words and request.get("read"):
            self._put(request_id, "back")
        return True

    # Notes on the text. Like the answers, the list is never changed, only replaced.

    def _notes(self, request_id: str, change: Callable[[dict], list[dict] | None]) -> bool:
        with self._lock:
            request = self.requests.get(request_id)
            notes = change(request) if request is not None and request["state"] == WAITING else None
            if notes is None or notes == request["notes"]:
                return False
            request["notes"] = notes
            self._save()
        self._changed("answers", request_id)
        return True

    def add_note(self, request_id: str, version: int, kind: str, quote: str, start: int, **place: Any) -> str:
        """The owner leaves a note on a part of the text. Returns its id; nothing when the text is no longer the one they saw.
        A report they had read waits again with it, else the note could not be sent."""
        made = ""

        def add(request: dict) -> list[dict] | None:
            nonlocal made
            if request["version"] != version or len(request["notes"]) >= MOST_NOTES or not has_text(request):
                return None
            used = [note["id"] for note in request["notes"]] + [each["about"]["note"] for each in request["questions"] if "note" in each["about"]]  # also of notes that are gone
            made = f"n{max((int(key[1:]) for key in used if key[1:].isdigit()), default=0) + 1}"
            return [*request["notes"], self._note({"id": made, "kind": kind, "quote": quote, "start": start, "version": version, **place})]

        if not self._notes(request_id, add):
            return ""
        if self.requests[request_id].get("read"):
            self._put(request_id, "back")
        return made

    def write_note(self, request_id: str, note_id: str, words: str) -> bool:
        words = words.replace("\x00", "")[:MOST_WORDS]
        return self._notes(request_id, lambda request: [{**note, "text": words} if note["id"] == note_id else note for note in request["notes"]])

    def remove_note(self, request_id: str, note_id: str) -> bool:
        return self._notes(request_id, lambda request: [note for note in request["notes"] if note["id"] != note_id])

    def former(self, request: dict) -> tuple[dict, list[dict], str] | None:
        """The text, the notes on it and the note on the whole that a new text follows: of the request it names, or of its own version before."""
        with self._lock:
            before = self.requests.get(request.get("follows", ""))
            if before is not None and notes_in(before) and has_text(before) and before["id"] != request["id"]:
                return before, open_notes(before), before["comment"]
            if earlier := request.get("earlier"):
                return earlier, [note for note in open_notes(request) if note["version"] <= earlier["version"]], earlier.get("comment", "") if request["comment"] else ""
        return None

    def rest(self, request_id: str, group: str | None = None, version: int | None = None) -> int:
        """Yes to every open yes-no point, or to those of one group. Returns how many. Can be undone.

        `version`: what the owner saw. When a program changed the request since, there may be points in it they never saw."""
        with self._lock:
            request = self.requests.get(request_id)
            if request is not None and version not in (None, request["version"]):
                return 0
            items = for_rest(request, group) if request is not None and request["state"] == WAITING else []
            if not items:
                return 0
            self._undo = (request_id, request["answers"])
            request["answers"] = {**request["answers"], **{item["id"]: {**request["answers"].get(item["id"], {}), "answer": "yes", "by": REST} for item in items}}
            self._save()
        self._changed("answers", request_id)
        return len(items)

    def can_undo(self, request_id: str) -> bool:
        return self._undo is not None and self._undo[0] == request_id

    def undo(self, request_id: str) -> bool:
        with self._lock:
            request = self.requests.get(request_id)
            if request is None or request["state"] != WAITING or not self.can_undo(request_id):
                return False
            request["answers"], self._undo = self._undo[1], None
            self._save()
        self._changed("answers", request_id)
        return True

    def send(self, request_id: str, version: int, fills: int, approve: bool = False) -> bool:
        """The owner sends the answers and the notes to the text they saw. False when a program changed it, filled something in or
        closed it meanwhile: nothing is sent. `approve`: they pressed the button that approves the plan."""
        with self._lock:
            request = self.requests.get(request_id)
            if request is None or request["state"] != WAITING or (request["version"], request["fills"]) != (version, fills):
                return False
            self._stop_asking(request)  # what has no answer yet goes along as a question
            for (on, kind, key), words in list(self.typing.items()):  # so does what they wrote and did not ask
                if on == request_id:
                    self.ask(on, kind, key, words, start=False)
            request["sent_at"] = now_ms()
            if request.get("plan"):
                request["approved"] = approve
            for key in ("aside", "read", "later"):
                request.pop(key, None)
            self._close(request, SENT)
        self._publish("review.sent", id=request_id, version=version, title=request["title"], **{"from": request["from"]["name"]})
        self._changed("sent", request_id)
        return True

    def _close(self, request: dict, state: str, **more: str) -> None:
        """Call with the lock held. Programs that wait for the answers go on."""
        request.update(state=state, closed_at=now_ms(), **{key: value for key, value in more.items() if value})
        self._forget_undo(request["id"])
        self._save()
        self._lock.notify_all()

    def expire(self) -> None:
        """Closes what waited too long. Called now and then."""
        with self._lock:
            late = [request for request in self.open() if request["expires"] <= now_ms()]
            read = {request["id"] for request in late if request.get("read")}  # it was heard already how these ended
            if read:
                self.requests = {key: request for key, request in self.requests.items() if key not in read}
                self._save()
            for request in late:
                if request["id"] not in read:
                    self._close(request, EXPIRED)
        for request in late:
            if request["id"] not in read:
                self._tell_state(request)
            self._changed("expired", request["id"])


# ---- the addresses, for speak_server.py ----

ADDRESS = re.compile(r"/reviews(?:/(?P<id>[A-Za-z0-9_-]{1,64})(?P<more>/fill|/show|/read-aloud|/questions/(?P<question>[A-Za-z0-9_-]{1,64}))?)?(?:\?(?P<query>.*))?$")


def _seconds(query: str | None) -> float:
    found = re.search(r"(?:^|&)wait=([^&]*)", query or "")
    try:
        seconds = float(found[1]) if found else 0
        if not math.isfinite(seconds):
            raise ValueError
        return seconds
    except ValueError:
        raise ValueError("wait must be a number of seconds") from None


def handle(store: ReviewStore, method: str, path: str, body: Any) -> tuple[int, dict] | None:
    """Does what a program asked for. Gives the status and the body of the answer; None for an address that is not one of these."""
    at = ADDRESS.match(path)
    if at is None:
        return None
    request_id, more = at["id"], at["more"] or ""
    try:
        if body is not None and not isinstance(body, dict):
            raise ValueError("send a JSON object")
        if method == "POST" and request_id is None:
            return 200, store.add(body)
        if request_id is None:
            return (200, store.listed()) if method == "GET" else None
        if method == "GET" and not more:
            return 200, store.told(request_id, _seconds(at["query"]))
        if method == "PUT" and not more:
            return 200, store.change(request_id, body)
        if method == "DELETE" and not more:
            return 200, store.withdraw(request_id, (body or {}).get("reason") or "")
        if at["question"]:
            return (200, store.asked(request_id, at["question"])) if method == "GET" else (200, store.answered(request_id, at["question"], body)) if method == "POST" else None
        if more == "/read-aloud":
            return (200, store.read_aloud(request_id, body)) if method == "POST" else (200, store.stop_reading(request_id)) if method == "DELETE" else None
        if method == "POST" and more:
            return 200, store.fill(request_id, body) if more == "/fill" else store.show(request_id)
        return None
    except ValueError as error:
        return 400, {"error": f"{error}. The format is in docs/api.md."}
    except Unknown as error:
        return 404, {"error": str(error.args[0])}
    except Closed as error:
        return 409, {"error": str(error)}
    except TooMany as error:
        return 429, {"error": str(error)}
