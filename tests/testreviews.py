"""Requests for the review window: what is accepted, whose answer counts, and what a program gets to know."""
from __future__ import annotations

import copy
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import reviews
import speak_server
from assistant_board import clean_board, now_ms
from events import EventHub
from reviews import DAY_MS, Closed, ReviewStore, TooMany, Unknown, clean_request

LIST = {
    "from": {"name": "Claude Code", "place": "blue-kettle-shop"}, "title": "Is this right?", "why": "I found it in your notes.",
    "after": "Then I save it.",
    "items": [
        {"id": "tea", "text": "The shop sells tea.", "group": "The shop", "source": "guide, 12 Dec"},
        {"id": "days", "text": "Parcels leave on Monday.", "group": "The shop"},
        {"id": "guest", "kind": "choice", "text": "Must people make an account?", "suggested": "later",
         "options": [{"id": "no", "label": "No"}, {"id": "later", "label": "Offer it later", "note": "Guest first"}]},
        {"id": "line", "kind": "text", "text": "A sentence for the last page?"},
        {"id": "copy", "kind": "step", "text": "Copy the photos."},
    ],
}


def request(**changes) -> dict:
    return {**copy.deepcopy(LIST), **changes}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json"
        self.events: list[tuple[str, dict]] = []
        self.changes: list[str] = []
        self.store = self.opened()

    def opened(self) -> ReviewStore:
        store = ReviewStore(self.path, lambda event, **fields: self.events.append((event, fields)))
        store.on_change = lambda what, _id: self.changes.append(what)
        return store


class WhoAsksTest(Case):
    """Every request belongs to one session, or to the program that sent it."""

    def board(self, **more) -> dict:
        return clean_board({"version": 1, "name": "Phantom", "tasks": [
            {"id": "t1", "name": "Tea shop", "state": "working", "place": "shops", "session": "🍵 The shop", **more}], **{"sessions": more.get("sessions", [])}})

    def test_the_session_is_shown_and_the_program_only_brings_it(self) -> None:
        sent = {"from": {"name": "Phantom"}, "session": {"id": "s1", "title": "The shop", "place": "shops"}}
        made = self.store.add(request(**sent))["id"]
        self.assertEqual(reviews.who(self.store.get(made)), ("shops", "The shop", "Phantom"))
        self.store = self.opened()
        self.assertEqual(reviews.who(self.store.get(made)), ("shops", "The shop", "Phantom"))
        self.assertEqual(self.store.listed()["requests"][0]["session"], {"title": "The shop", "place": "shops"})
        self.assertEqual(self.store.add(request(**{**sent, "session": {"id": "s1", "title": "Another title"}}))["id"], made, "the same session under a new title")
        self.assertNotEqual(self.store.add(request(**{**sent, "session": {"id": "s2", "title": "The shop"}}))["id"], made)
        self.assertEqual(reviews.who(request(**{"from": {"name": "Claude Code", "place": "tea"}})), ("tea", "Claude Code", ""))
        with self.assertRaises(ValueError):
            self.store.add(request(session={"id": "s1"}))

    def test_a_renamed_session_is_renamed_here_too_and_nothing_else_is_saved(self) -> None:
        by_id = self.store.add(request(**{"from": {"name": "Phantom"}, "session": {"id": "s1", "title": "Old", "place": "shops"}}))["id"]
        itself = self.store.add(request(**{"from": {"name": "Old", "place": "shops", "id": "s2"}}))["id"]
        self.changes.clear()
        self.store.sessions_are(self.board(sessionId="s1", sessions=[{"id": "s2", "title": "New two", "place": "moved"}]))
        self.assertEqual([reviews.who(self.store.get(key)) for key in (by_id, itself)], [("shops", "🍵 The shop", "Phantom"), ("moved", "New two", "")])
        self.assertEqual(self.changes, ["named", "named"])
        at = self.path.stat().st_mtime_ns
        self.store.sessions_are(self.board(sessionId="s1", sessions=[{"id": "s2", "title": "New two", "place": "moved"}]))
        self.store.sessions_are(self.board())
        self.assertEqual((self.changes, self.path.stat().st_mtime_ns), (["named", "named"], at), "one that is no longer told keeps its last title")
        self.store.change(by_id, request(**{"from": {"name": "Phantom"}, "title": "New text"}))
        self.assertEqual(reviews.who(self.store.get(by_id))[1], "🍵 The shop")

    def test_a_program_that_only_names_the_task_means_its_session(self) -> None:
        """Requests from before version 0.42 of the plugin: they still open, and show who asks."""
        old = {"from": {"name": "Phantom", "place": "DeepSeek Harness"}}
        with_task, without = self.store.add(request(**old, task="tea SHOP"))["id"], self.store.add(request(**old, title="Mine"))["id"]
        other = self.store.add(request(**{"from": {"name": "Claude Code", "place": "x"}}, task="Tea shop"))["id"]
        self.store.sessions_are(self.board())
        self.assertEqual([reviews.who(self.store.get(key)) for key in (with_task, without, other)],
                         [("shops", "🍵 The shop", "Phantom"), ("", "Phantom", ""), ("x", "Claude Code", "")])
        self.assertEqual(self.store.add(request(**old, task="tea SHOP"))["id"], with_task)

    def test_a_session_that_left_its_workspace_shows_none(self) -> None:
        made = self.store.add(request(**{"from": {"name": "Phantom"}, "session": {"id": "s2", "title": "Two", "place": "old"}}))["id"]
        said = lambda **more: reviews.who(self.store.get(made)) if self.store.sessions_are(self.board(sessions=[{"id": "s2", "title": "Two", **more}])) is None else None
        self.assertEqual(said()[0], "old", "without a word about it, it is only not known")
        self.assertEqual(said(place="")[0], "")
        self.assertNotIn("place", self.store.get(made)["session"])

    def test_a_later_task_of_the_same_name_does_not_take_an_old_request(self) -> None:
        old = {"from": {"name": "Phantom"}, "task": "Tea shop"}
        closed, pinned = self.store.add(request(**old))["id"], self.store.add(request(**old, title="Another"))["id"]
        self.store.sessions_are(self.board())
        self.store.withdraw(closed)
        self.store.sessions_are(self.board(sessionId="s1"))
        self.store.sessions_are(self.board(sessionId="s9", session="Somebody else", place="there"))
        self.assertEqual([reviews.who(self.store.get(key))[:2] for key in (closed, pinned)], [("shops", "🍵 The shop")] * 2)

    def test_the_requests_of_a_workspace_and_of_a_session_stand_together(self) -> None:
        for at, (place, title, now) in enumerate((("b", "one", False), ("a", "two", False), ("b", "three", False), ("a", "four", True), ("b", "one", False))):
            made = self.store.add(request(**{"from": {"name": title, "place": place}}, title=str(at), now=now))["id"]
            self.store.get(made)["at"] = at
        self.assertEqual([each["title"] for each in reviews.by_session(self.store.waiting())], ["3", "1", "0", "4", "2"])

    def test_a_question_shows_the_session_of_its_task(self) -> None:
        ask = lambda **more: clean_board({**{key: self.board()[key] for key in ("version", "name", "tasks")}, "questions": [{"id": "q", "title": "?", **more}]})["questions"][0]["who"]
        self.assertEqual(ask(), ("", "Phantom", ""))
        self.assertEqual(ask(taskId="t1"), ("shops", "🍵 The shop", ""))
        self.assertEqual(ask(taskId="t1", session="Newer", place="here", by="Phantom"), ("here", "Newer", "Phantom"))
        self.assertEqual(ask(who="Somebody else"), ("", "Phantom", ""), "it is never read from outside")


class OneCardTest(Case):
    """One session has one card: a newer version takes the place of the older one, and one click is for everything in it."""

    def ask(self, session: str = "s1", **more) -> dict:
        return self.store.add(request(**{"from": {"name": f"Session {session}", "place": "shops", "id": session}, **more}))

    def question(self, key: str, session: str) -> dict:
        return clean_board({"version": 1, "name": "Phantom", "questions": [{"id": key, "title": f"{key}?", "session": f"Session {session}", "sessionId": session}]})["questions"][0]

    def test_a_newer_version_takes_the_place_and_keeps_what_was_marked_on_unchanged_points(self) -> None:
        first = self.ask()["id"]
        self.store.answer(first, "tea", "yes")
        self.store.answer(first, "days", "no")
        items = copy.deepcopy(LIST["items"])
        items[1]["text"] = "Parcels leave on Friday."
        told = self.ask(items=items, title="Is this right now?", follows=first)
        kept = self.store.get(first)
        self.assertEqual((told["id"], told["version"], told["updated"], len(self.store.requests)), (first, 2, True, 1))
        self.assertEqual((kept["answers"]["tea"]["answer"], "days" in kept["answers"], kept["items"][1]["was"]), ("yes", False, {"text": "Parcels leave on Monday.", "answer": "No"}))
        self.assertFalse(self.store.send(first, 1, 0), "an answer to the older version is not taken")
        self.assertTrue(self.store.send(first, 2, 0))
        self.assertEqual([(given["item"], given["answer"]) for given in self.store.told(first)["answers"]], [("tea", "yes")])

    def test_the_same_title_and_a_shared_point_is_a_newer_version_and_another_question_is_not(self) -> None:
        first = self.ask()["id"]
        self.assertEqual(self.ask(items=LIST["items"][:3])["id"], first)
        self.assertNotEqual(self.ask(items=[{"id": "colour", "text": "Blue?"}])["id"], first, "the same title, but nothing in common: no question is lost")
        self.assertNotEqual(self.ask(title="Something else")["id"], first)
        self.assertEqual(len(self.store.waiting()), 3)
        self.assertEqual(len({self.store.card(each) for each in self.store.waiting()}), 1)

    def test_a_plan_with_new_words_is_the_same_plan(self) -> None:
        plan = {"items": [], "plan": True, "title": "The rules"}
        first = self.ask(**plan, document="Four sentences.")["id"]
        told = self.ask(**plan, document="Five sentences.")
        self.assertEqual((told["id"], told["version"], self.store.get(first)["document"]), (first, 2, "Five sentences."))
        self.assertNotEqual(self.ask(items=[], title="The rules", document="A report.")["id"], first, "a report is not the plan")

    def test_nobody_replaces_the_request_of_another_session(self) -> None:
        first = self.ask()["id"]
        other = self.ask("s2", follows=first)["id"]
        self.assertNotEqual(first, other)
        self.assertEqual(self.store.get(first)["version"], 1)
        self.assertNotEqual(self.store.card(self.store.get(first)), self.store.card(self.store.get(other)))

    def test_one_click_is_for_the_whole_card_with_its_questions(self) -> None:
        mine, other = [self.ask(title=title)["id"] for title in ("One", "Two")], self.ask("s2")["id"]
        self.store.questions = lambda: [self.question("q1", "s1"), self.question("q2", "s2")]
        whole = {*mine, "q:q1"}
        waits = lambda: ({each["id"] for each in self.store.waiting()}, set(self.store.marks))
        self.assertEqual(set(self.store.together("q:q1")), whole)
        for put in (self.store.set_aside, self.store.later):
            put(mine[1])
            self.assertEqual(waits(), ({other}, {"q:q1"}))
            self.store.put_back("q:q1")
            self.assertEqual(waits(), ({*mine, other}, set()))
        self.store.later(mine[0], reviews.HOUR)
        self.store.dismiss(mine[0])
        self.assertEqual((set(self.store.dismissed()), waits()[0]), (whole, {other}))
        self.assertTrue(self.store.undismiss("q:q1"))
        self.assertEqual((self.store.dismissed(), all(self.store.get(each).get("later") for each in mine), "later" in self.store.marks["q:q1"]), ([], True, True), "as it was before")

    def test_two_cards_dismissed_in_the_same_moment_come_back_one_by_one(self) -> None:
        with patch.object(reviews, "now_ms", return_value=now_ms()):
            made = [self.ask(session)["id"] for session in ("s1", "s2")]
            for each in made:
                self.store.dismiss(each)
        self.store.undismiss(made[0])
        self.assertEqual(self.store.dismissed(), [made[1]])

    def test_one_click_is_only_for_what_stands_together(self) -> None:
        report, plan, new = self.ask(title="Report", items=[], document="Fine.")["id"], self.ask(title="Plan", items=[], plan=True, document="x")["id"], None
        self.store.read(report)
        self.store.set_aside(plan)
        self.store.put_back(plan)
        self.assertEqual((self.store.told(report)["state"], self.store.told(plan)["state"]), ("read", "waiting"), "what they have read does not come again")
        self.store.later(plan, reviews.TOMORROW)
        new = self.ask(title="New")["id"]
        self.store.dismiss(plan)
        self.assertEqual([each["id"] for each in self.store.waiting()], [new], "a newer question is not in the same place")

    def test_a_click_on_one_that_is_over_touches_nothing_else(self) -> None:
        over, gone, new = (self.ask(title=title)["id"] for title in ("One", "Two", "Three"))
        self.store.withdraw(over)
        self.store.requests[gone].update(state="dismissed", dismissed={"at": now_ms(), "was": "waiting", "card": "x"})
        for key in (over, gone):
            self.assertEqual(self.store.together(key), [key])
            self.store.set_aside(key)
            self.store.dismiss(key)
        self.assertEqual([each["id"] for each in self.store.waiting()], [new])

    def test_a_report_is_read_only_in_the_version_that_was_seen(self) -> None:
        made = self.ask(title="Report", items=[], document="Fine.")["id"]
        self.ask(title="Report", items=[], document="Not fine.")
        self.assertFalse(self.store.read(made, 1))
        self.assertTrue(self.store.read(made, 2))

    def saved(self, *requests: dict) -> ReviewStore:
        base = lambda: clean_request(request(**{"from": {"name": "Writer", "id": "s1"}}, title="The rules", items=[], document="x"))
        self.path.write_text(json.dumps({"requests": [{**base(), "version": 1, "state": "waiting", "comment": "", "answers": {}, "notes": [], "expires": now_ms() + DAY_MS, **each} for each in requests]}), encoding="utf-8")
        return self.opened()

    def test_versions_are_joined_right_in_any_order_and_with_notes_that_were_not_sent(self) -> None:
        store = self.saved({"id": "r-0", "at": 5, "document": "old"}, {"id": "r-1", "at": 5, "document": "new"})
        self.assertEqual([each["document"] for each in store.waiting()], ["new"], "both from the same moment")
        store = self.saved({"id": "r-2", "at": 200, "document": "newest", "title": "C", "follows": "r-1"}, {"id": "r-1", "at": 100, "document": "middle", "title": "B", "follows": "r-0"}, {"id": "r-0", "at": 50, "document": "old", "title": "A"})
        self.assertEqual([(each["id"], each["document"]) for each in store.waiting()], [("r-0", "newest")])
        note = {"id": "n1", "kind": "comment", "quote": "x", "text": "Why?", "start": 0, "version": 1}
        store = self.saved({"id": "r-0", "at": 1, "notes": [note]}, {"id": "r-1", "at": 2, "follows": "r-0", "aside": now_ms(), "read": True})
        self.assertEqual((store.told("r-0")["state"], len(store.get("r-0")["notes"])), ("waiting", 1), "the note can still be sent")

    def old_file(self) -> list[str]:
        """Three versions of one plan as they were saved before one session had one card, and a question of another session."""
        plans = []
        for number, words in enumerate(("Four sentences.", "Five sentences.", "Five sentences and a rule.")):
            made = clean_request(request(**{"from": {"name": "Writer", "place": "skills", "id": "s1"}}, title=f"The rules, {number}", items=[], plan=True, document=words))
            made.update(id=f"r-{number}", version=1, state="waiting", at=now_ms() + number, comment="", answers={}, notes=[], fills=0, around=0, expires=now_ms() + DAY_MS)
            if plans:
                made["follows"] = plans[-1]["id"]
            plans.append(made)
        plans[0]["notes"] = [{"id": "n1", "kind": "comment", "quote": "Four", "text": "Why four?", "start": 0, "nth": 0, "of": 1, "version": 1}]
        plans[1]["comment"] = "Nearly right"
        self.path.write_text(json.dumps({"requests": plans, "questions": {}, "removed": {}}), encoding="utf-8")
        return [plan["id"] for plan in plans]

    def test_versions_saved_as_requests_of_their_own_become_one_and_nothing_is_lost_or_answered(self) -> None:
        ids = self.old_file()
        for _start in range(2):
            self.store = self.opened()
            one, = self.store.waiting()
            self.assertEqual((one["id"], one["document"], one["comment"], [note["text"] for note in one["notes"]]), ("r-0", "Five sentences and a rule.", "Nearly right", ["Why four?"]))
        self.assertEqual(self.events, [])
        self.assertEqual([(told["state"], told["replaced_by"]) for told in map(self.store.told, ids[1:])], [("waiting", "r-0")] * 2)
        with self.assertRaises(Closed):
            self.store.change(ids[2], request())
        self.assertEqual(self.store.add(request(**{"from": {"name": "Writer", "id": "s1"}}, title="Newest", items=[], plan=True, document="Six.", follows=ids[2]))["id"], "r-0")
        self.store.send("r-0", one["version"] + 1, 0, approve=True)
        self.assertEqual([self.store.told(key)["state"] for key in ids], ["sent", "replaced", "replaced"], "an answer is only told for what was on the screen")

    def test_a_damaged_entry_costs_nothing_else(self) -> None:
        ids = self.old_file()
        whole = json.loads(self.path.read_text(encoding="utf-8"))
        whole.update(removed={"r-gone": "yesterday", "r-ok": now_ms()}, replaced={"r-x": {"at": 1}}, questions={"q:one": {"later": 5}, "q:two": {"aside": now_ms()}})
        self.path.write_text(json.dumps(whole), encoding="utf-8")
        with self.assertLogs("reviews", "ERROR"):
            self.store = self.opened()
        self.assertEqual((list(self.store.removed), self.store.replaced.keys(), list(self.store.marks), len(self.store.waiting())), (["r-ok"], set(ids[1:]), ["q:two"], 1))
        self.old_file()
        with self.assertLogs("reviews", "ERROR"), patch.object(ReviewStore, "_new_version", side_effect=KeyError("x")):
            self.store = self.opened()
        self.assertEqual([each["id"] for each in self.store.waiting()], ids)

    def test_what_waits_for_an_older_version_goes_on(self) -> None:
        self.old_file()
        self.store = self.opened()
        begun = time.monotonic()
        self.assertEqual((self.store.told("r-2", 5)["replaced_by"], time.monotonic() - begun < 1), ("r-0", True))


class PutAwayTest(Case):
    """Set aside, later, read and removed: never an answer, and nothing the owner marked is lost."""

    def setUp(self) -> None:
        super().setUp()
        self.id = self.store.add(request())["id"]
        self.store.answer(self.id, "tea", "yes")
        self.store.details(self.id, "days", "half a sent")

    def test_set_aside_keeps_the_drafts_over_a_restart_and_can_be_answered(self) -> None:
        self.assertTrue(self.store.set_aside(self.id))
        self.assertFalse(self.store.set_aside("r-none"))
        self.store = self.opened()
        kept, told = self.store.get(self.id), self.store.told(self.id)
        self.assertEqual((self.store.waiting(), len(self.store.open()), reviews.put_away(kept)), ([], 1, True))
        self.assertEqual((told["state"], "answers" in told, kept["answers"]["tea"]["answer"], kept["answers"]["days"]["details"]), ("set-aside", False, "yes", "half a sent"))
        self.assertEqual(self.events[-1][1]["state"], "set-aside")
        self.assertTrue(self.store.send(self.id, 1, 0))
        self.assertEqual((self.store.told(self.id)["answers"][0]["answer"], reviews.put_away(kept)), ("yes", False))

    def test_a_program_can_change_it_there_and_it_does_not_come_back(self) -> None:
        self.store.set_aside(self.id)
        self.store.change(self.id, request(title="Another title", now=True))
        self.assertEqual((self.store.told(self.id)["state"], self.store.waiting()), ("set-aside", []))
        self.store.withdraw(self.id)
        self.assertEqual((self.store.told(self.id)["state"], reviews.put_away(self.store.get(self.id))), ("withdrawn", True))

    def test_a_newer_version_of_one_that_was_set_aside_waits_again(self) -> None:
        self.store.set_aside(self.id)
        told = self.store.add(request(why="I looked again."))
        self.assertEqual((told["id"], told["state"], told["updated"], self.store.get(self.id)["answers"]["tea"]["answer"]), (self.id, "waiting", True, "yes"))

    def test_the_same_request_again_does_not_get_around_it(self) -> None:
        self.store.set_aside(self.id)
        self.assertEqual(self.store.add(request())["state"], "set-aside")
        self.assertEqual(len(self.store.requests), 1)

    def test_two_senders_of_one_name_and_a_report_read_before_are_not_the_same_request(self) -> None:
        first, second = ({"name": "A session", "id": key} for key in ("s1", "s2"))
        made = [self.store.add(request(**{"from": sender}))["id"] for sender in (first, second, first)]
        self.assertEqual((made[0], made[0] != made[1]), (made[2], True))
        self.assertNotIn("id", self.store.listed()["requests"][0]["from"])
        report = request(items=[], document="All is well.")
        read = self.store.add(report)["id"]
        self.store.read(read)
        again = self.store.add(report)
        self.assertEqual((again["id"], again["state"], again["version"]), (read, "waiting", 2), "it is shown again")

    def test_a_report_is_read_also_from_where_it_was_put(self) -> None:
        made = self.store.add(request(items=[], document="All is well."))["id"]
        for put in (lambda: self.store.later(made), lambda: self.store.set_aside(made)):
            put()
            self.assertTrue(self.store.read(made))
            self.assertEqual(self.store.told(made)["state"], "read")
            self.assertFalse(self.store.read(made))
            self.store.put_back(made)

    def test_what_is_put_away_does_not_count_for_the_most_that_wait(self) -> None:
        for number in range(reviews.MOST_OF_ONE):
            self.store.set_aside(self.store.add(request(title=f"Number {number}"))["id"])
        self.assertEqual(self.store.add(request(title="One more"))["state"], "waiting")

    def test_it_stays_thirty_days_from_then(self) -> None:
        self.store.get(self.id)["expires"] = now_ms() + 1000
        self.store.set_aside(self.id)
        self.assertGreater(self.store.get(self.id)["expires"], now_ms() + 29 * DAY_MS)
        self.store.get(self.id)["aside"] -= 31 * DAY_MS
        self.assertFalse(reviews.put_away(self.store.get(self.id)))
        short = self.store.add(request(title="Short", expires_minutes=5))["id"]
        self.store.set_aside(short)
        self.store.get(short)["expires"] = now_ms() - 1
        self.store.expire()
        self.assertEqual((self.events[-1][0], self.events[-1][1]["state"], self.events[-1][1]["id"]), ("review.state", "expired", short), "its program hears it")
        self.assertEqual((self.store.told(short)["state"], reviews.put_away(self.store.get(short))), ("expired", True), "its program no longer needs it, but the owner can look it up")

    def test_a_report_is_read_without_send_and_a_new_version_is_new(self) -> None:
        self.assertFalse(self.store.read(self.id), "one with questions is not only read")
        report = request(title="Status", items=[], blocks=[{"type": "text", "text": "All is well."}])
        made = self.store.add(report)["id"]
        self.assertTrue(self.store.read(made))
        self.assertEqual((self.store.told(made)["state"], [request["id"] for request in self.store.waiting()]), ("read", [self.id]))
        self.store = self.opened()
        self.assertEqual(self.store.told(made)["state"], "read")
        self.assertEqual(self.store.change(made, {**report, "why": "Something new."})["state"], "waiting")
        self.store.read(made)
        self.store.get(made)["expires"] = now_ms() - 1
        self.store.expire()
        self.assertNotIn(made, self.store.requests, "its program heard already how it ended")

    def test_later_comes_back_with_the_owner_and_not_before_an_hour(self) -> None:
        self.assertTrue(self.store.later(self.id))
        self.store = self.opened()
        self.assertEqual((self.store.waiting(), self.store.told(self.id)["state"], self.store.next_due()), ([], "waiting", None), "its program hears nothing of it")
        self.assertEqual(self.store.wake(back=True), [])
        self.store.get(self.id)["later"]["at"] -= 61 * 60_000
        self.assertEqual(self.store.wake(), [], "the clock alone does not bring it")
        self.assertEqual((self.store.wake(back=True), len(self.store.waiting()), self.store.get(self.id)["answers"]["tea"]["answer"]), ([self.id], 1, "yes"))

    def test_later_at_a_time_comes_by_the_clock(self) -> None:
        self.store.later(self.id, reviews.HOUR)
        due = self.store.next_due()
        self.assertAlmostEqual(due, now_ms() + 3_600_000, delta=5000)
        self.store.get(self.id)["later"]["at"] = now_ms() - 1
        self.assertEqual((self.store.wake(), self.store.next_due()), ([self.id], None))

    def test_the_times_to_choose(self) -> None:
        day = datetime(2026, 12, 26, 10, 30)
        self.assertEqual({key: f"{when:%d %H:%M}" for key, when in reviews.later_times(day).items()},
                         {"back": "26 11:30", "hour": "26 11:30", "evening": "26 19:00", "tomorrow": "27 09:00"})
        self.assertNotIn("evening", reviews.later_times(day.replace(hour=18, minute=1)))

    def test_later_and_aside_take_each_others_place_and_nothing_twice(self) -> None:
        self.store.later(self.id)
        self.store.set_aside(self.id)
        self.assertNotIn("later", self.store.get(self.id))
        self.store.later(self.id)
        self.assertNotIn("aside", self.store.get(self.id))
        self.assertTrue(self.store.put_back(self.id))
        self.assertFalse(self.store.put_back(self.id))
        self.assertEqual([fields["state"] for event, fields in self.events if event == "review.state"], ["set-aside", "waiting"], "later is nobody else's matter")

    def test_dismissed_is_gone_at_once_and_nobody_gets_a_word(self) -> None:
        self.assertTrue(self.store.dismiss(self.id))
        self.assertFalse(self.store.dismiss(self.id))
        kept = self.store.get(self.id)
        self.assertEqual((self.store.waiting(), self.store.open(), reviews.put_away(kept), self.store.told(self.id)["state"], self.events), ([], [], False, "waiting", []))
        with self.assertRaises(reviews.Closed):
            self.store.change(self.id, request(title="Another title"))
        self.assertTrue(0 < self.store.finish_dismissed() <= reviews.UNDO_MS)
        self.assertEqual(self.opened().dismissed(), [self.id], "also after a restart")
        kept["dismissed"]["at"] -= reviews.UNDO_MS
        self.assertEqual(self.store.finish_dismissed(), -1)
        for path in (self.path, self.path.with_suffix(".bak")):
            self.assertNotIn("tea", path.read_text(encoding="utf-8"))
        told = self.opened().told(self.id)
        self.assertEqual((told["state"], told["reason"]), ("removed", reviews.NO_ANSWER))
        self.assertEqual(self.events, [("review.dismissed", {"id": self.id, "title": "Is this right?", "from": "Claude Code"})], "only for the notes of its program")
        with self.assertRaises(reviews.Unknown):
            self.store.told("r-other")

    def test_undo_brings_it_back_as_it_was(self) -> None:
        for put in (lambda: None, lambda: self.store.set_aside(self.id), lambda: self.store.later(self.id, reviews.HOUR)):
            put()
            self.store = self.opened()
            before = copy.deepcopy(self.store.get(self.id))
            self.store.dismiss(self.id)
            self.assertTrue(self.store.undismiss(self.id))
            self.assertFalse(self.store.undismiss(self.id))
            self.assertEqual((self.store.get(self.id), self.store.finish_dismissed(all_of_them=True)), (before, -1))

    def test_one_that_is_over_is_dismissed_without_a_word(self) -> None:
        self.store.set_aside(self.id)
        self.store.withdraw(self.id)
        self.events.clear()
        self.store.dismiss(self.id)
        self.store.finish_dismissed(all_of_them=True)
        self.assertEqual((self.store.requests, self.store.removed, self.events), ({}, {}, []))

    def test_what_is_over_is_told_as_it_ended_and_nobody_waits_for_the_undo(self) -> None:
        self.store.set_aside(self.id)
        self.store.withdraw(self.id, "Not needed")
        self.store.dismiss(self.id)
        begun = time.monotonic()
        told = self.store.told(self.id, 5)
        self.assertEqual((told["state"], told["reason"], time.monotonic() - begun < 1), ("withdrawn", "Not needed", True))

    def test_a_report_they_have_read_is_dismissed_without_a_word(self) -> None:
        made = self.store.add(request(title="A report", items=None, document="Words"))["id"]
        self.assertTrue(self.store.read(made))
        self.events.clear()
        self.store.dismiss(made)
        self.store.finish_dismissed(all_of_them=True)
        self.assertEqual((self.store.removed, self.events), ({}, []), "its program has heard that it was read")

    def test_a_dismissed_question_is_told_until_it_is_off_the_board(self) -> None:
        board = clean_board({"version": 1, "name": "Phantom", "questions": [{"id": "one", "title": "One?"}]})
        self.store.later("q:one")
        self.store.dismiss("q:one")
        self.store.undismiss("q:one")
        self.assertEqual(list(self.store.marks["q:one"]), ["later"])
        self.store.dismiss("q:one")
        self.store.board_is(board)
        self.assertEqual((self.events, self.store.wake(back=True)), ([], []), "it can still be undone")
        self.assertEqual(self.store.listed()["questions"], [{"id": "one", "state": "later"}], "nor is it told")
        self.changes.clear()
        self.store.finish_dismissed(all_of_them=True)
        self.assertEqual(self.changes, ["removed"], "so that the undo leaves the screen")
        self.store.board_is(board)
        told = ("assistant.action", {"action": "dismissed", "question": "one"})
        self.assertEqual((self.events, self.store.listed()["questions"]), ([told], [{"id": "one", "state": "dismissed"}]))
        self.store.program_came()
        self.store.board_is(board)
        self.assertEqual(self.events, [told, told], "nobody listened a moment ago")
        self.events.pop()
        self.store = self.opened()
        self.store.board_is(board)
        self.assertEqual((self.events, self.store.dismissed()), ([told, told], []), "the program was away")
        self.store.board_is(clean_board({"version": 1}))
        self.assertEqual(self.store.marks, {})

    def test_a_question_of_the_board_keeps_only_its_mark(self) -> None:
        self.store.set_aside("q:one")
        self.store.later("q:two", reviews.TOMORROW)
        self.store = self.opened()
        self.assertEqual({key: sorted(mark) for key, mark in self.store.marks.items()}, {"q:one": ["aside"], "q:two": ["later"]})
        self.assertEqual(self.store.listed()["questions"], [{"id": "one", "state": "set-aside"}, {"id": "two", "state": "later"}])
        self.store.board_is(clean_board({"version": 1, "questions": [{"id": "two", "title": "Two?"}]}))
        self.store.put_back("q:two")
        self.assertEqual(self.store.marks, {})

    def test_the_list_for_a_program_is_short_and_tells_no_drafts(self) -> None:
        self.store.set_aside(self.id)
        for number in range(reviews.MOST_LISTED + 4):
            made = self.store.add(request(title=f"Number {number}", **{"from": {"name": f"Program {number}"}}))["id"]
            if number < 10:
                self.store.answer(made, "tea", "no")
                self.store.send(made, 1, 0)
        told = self.store.listed()
        states = [each["state"] for each in told["requests"]]
        self.assertEqual((len(states), told["more"], states[:24], states[24:]), (30, 5, ["waiting"] * 24, ["set-aside"] + ["sent"] * 5))
        self.assertEqual((told["requests"][0]["from"]["name"], told["requests"][0]["title"], told["requests"][0]["points"]), ("Program 33", "Number 33", 4))
        self.assertNotIn("answered", told["requests"][24], "what is only marked is never told")
        self.assertEqual(told["requests"][-1]["answered"], 1)


class OwnWordsTest(Case):
    """"Other" and "Explain": answers of their own, on every point with buttons."""

    def setUp(self) -> None:
        super().setUp()
        self.id = self.store.add(request())["id"]

    def send(self) -> dict:
        now = self.store.get(self.id)
        self.assertTrue(self.store.send(self.id, now["version"], now["fills"]))
        return self.store.told(self.id)

    def test_they_are_told_as_what_they_are(self) -> None:
        self.store.answer(self.id, "tea", reviews.OTHER)
        self.store.details(self.id, "tea", "Only green tea")
        self.store.answer(self.id, "guest", reviews.ASK)
        told = self.send()
        self.assertEqual([(each["item"], each["answer"], each["mark"], each["details"]) for each in told["answers"]],
                         [("tea", "other", "other", "Only green tea"), ("guest", "ask", "ask", "")])
        self.assertEqual((told["asked_back"], told["not_answered"]), (["guest"], ["days", "line"]))

    def test_an_old_program_does_not_take_them_for_its_own_option(self) -> None:
        options = [{"id": "ask", "label": "Ask each time"}, {"id": "other", "label": "Another shop"}]
        self.id = self.store.add(request(title="Options", items=[{"id": key, "text": key, "options": options} for key in "abc"]))["id"]
        for key, answer in (("a", reviews.ASK), ("b", reviews.OTHER), ("c", "ask")):
            self.store.answer(self.id, key, answer)
        self.store.details(self.id, "b", "Neither")
        self.assertEqual([(each["answer"], each.get("mark"), each["label"]) for each in self.send()["answers"]],
                         [("", "ask", "Does not understand it: explain"), ("", "other", "Other"), ("ask", None, "Ask each time")])

    def test_yes_to_the_rest_leaves_them_alone_also_without_words(self) -> None:
        self.store.answer(self.id, "tea", reviews.OTHER)
        self.assertEqual(self.store.rest(self.id), 1)
        self.assertEqual({key: draft["answer"] for key, draft in self.store.get(self.id)["answers"].items()}, {"tea": reviews.OTHER, "days": "yes"})
        self.assertEqual(self.send()["not_answered"], ["tea", "guest", "line"], "Other without words is no answer yet")

    def test_they_survive_a_restart_and_a_changed_text(self) -> None:
        self.store.answer(self.id, "tea", reviews.OTHER)
        self.store.details(self.id, "tea", "Only green tea")
        self.store.answer(self.id, "days", reviews.ASK)
        self.store = self.opened()
        self.assertEqual(self.store.get(self.id)["answers"]["tea"], {"answer": reviews.OTHER, "details": "Only green tea", "by": "click"})
        body = request()
        body["items"][0]["text"], body["items"][1]["text"] = "The shop sells coffee.", "Parcels leave on Friday."
        self.store.change(self.id, body)
        self.assertEqual([item["was"]["answer"] for item in self.store.get(self.id)["items"][:2]], ["Other · Only green tea", "Explain"])

    def test_a_program_fills_them_in_from_the_voice(self) -> None:
        self.store.fill(self.id, {"answers": [{"item": "tea", "mark": "other", "details": "Only green"}, {"item": "days", "answer": "ask"}, {"item": "guest", "mark": "ask", "answer": "ask"}]})
        self.assertEqual({key: draft["answer"] for key, draft in self.store.get(self.id)["answers"].items()}, {"tea": reviews.OTHER, "days": reviews.ASK, "guest": reviews.ASK})
        for wrong, words in (({"item": "tea", "mark": "other"}, "details"), ({"item": "tea", "mark": "ask", "answer": "yes"}, "another answer"),
                             ({"item": "line", "mark": "ask"}, "only for"), ({"item": "tea", "mark": "maybe"}, "mark"), ({"item": "tea", "answer": reviews.OTHER}, "use mark")):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                self.store.fill(self.id, {"answers": [wrong]})

    def test_in_a_point_to_write_in_the_same_letters_are_words(self) -> None:
        self.store.write(self.id, "line", reviews.OTHER)
        told = self.send()
        self.assertEqual((told["answers"][0]["answer"], "mark" in told["answers"][0], told["asked_back"]), (reviews.OTHER, False, []))


class AcceptedTest(Case):
    def test_a_point_without_a_kind_is_yes_or_no_and_one_with_options_a_choice(self) -> None:
        made = clean_request(request(items=[{"id": "a", "text": "A"}, {"id": "b", "text": "B", "options": [{"id": "1", "label": "x"}, {"id": "2", "label": "y"}]}]))
        self.assertEqual([item["kind"] for item in made["items"]], ["yes-no", "choice"])

    def test_wrong_requests_say_what_is_wrong(self) -> None:
        for change, words in (
            ({"title": ""}, "title"), ({"from": None}, "from"), ({"items": []}, "items"), ({"items": [{"id": "a"}]}, r"items\[0\].text"),
            ({"items": [{"id": "a", "text": "A"}, {"id": "a", "text": "B"}]}, "same id twice"),
            ({"items": [{"id": "a", "text": "A", "kind": "choice", "options": [{"id": "1", "label": "x"}]}]}, "at least two"),
            ({"items": [{"id": "a", "text": "A", "suggested": "maybe"}]}, "suggested"), ({"expires_minutes": 0}, "expires_minutes"),
            ({"expires_minutes": True}, "expires_minutes"), ({"blocks": [{"type": "picture", "text": "x"}]}, "blocks"),
            ({"blocks": [{"type": "table", "rows": ["no"]}]}, "list"), ({"blocks": [{"type": "table", "rows": [["1"] * 9]}]}, "columns"),
        ):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                clean_request(request(**change))

    def test_a_report_needs_no_points_and_a_short_sender_is_enough(self) -> None:
        made = clean_request({"from": "Antigravity", "title": "Speed", "blocks": [{"type": "table", "head": ["Page", 1], "rows": [["Front", 1.4]]}]})
        self.assertEqual(made["blocks"][0], {"type": "table", "rows": [["Front", "1.4"]], "head": ["Page", "1"]})
        self.assertEqual(made["from"], {"name": "Antigravity"})

    def test_the_same_request_twice_waits_once(self) -> None:
        self.assertEqual(self.store.add(request())["id"], self.store.add(request())["id"])
        self.assertEqual(len(self.store.waiting()), 1)

    def test_one_program_cannot_flood_the_owner(self) -> None:
        for number in range(reviews.MOST_OF_ONE):
            self.store.add(request(title=f"Number {number}"))
        with self.assertRaises(TooMany):
            self.store.add(request(title="One more"))
        self.store.add(request(title="One more", **{"from": "Another"}))


class AnswersTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.id = self.store.add(request())["id"]

    def test_drafts_are_never_told_and_what_is_open_is_not_a_yes(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.assertEqual(self.store.told(self.id), {"id": self.id, "version": 1, "state": "waiting", "on_screen": False})
        self.store.answer(self.id, "guest", "later")
        self.store.details(self.id, "guest", "Only one small line.")
        self.store.details(self.id, "copy", "Keep the old folder.")
        self.store.comment(self.id, "Thanks")
        self.assertTrue(self.store.send(self.id, 1, 0))
        told = self.store.told(self.id)
        self.assertEqual((told["state"], told["not_answered"], told["comment"]), ("sent", ["days", "line"], "Thanks"))
        self.assertEqual(told["answers"], [
            {"item": "tea", "answer": "yes", "details": "", "by": "click", "text_seen": "The shop sells tea."},
            {"item": "guest", "answer": "later", "label": "Offer it later", "details": "Only one small line.", "by": "click", "text_seen": "Must people make an account?"},
            {"item": "copy", "answer": "", "details": "Keep the old folder.", "by": "click", "text_seen": "Copy the photos."}])
        self.assertEqual(self.events, [("review.sent", {"id": self.id, "version": 1, "title": "Is this right?", "from": "Claude Code"})])

    def test_nothing_changes_after_sending(self) -> None:
        self.store.send(self.id, 1, 0)
        self.assertFalse(self.store.answer(self.id, "tea", "yes"))
        self.assertFalse(self.store.send(self.id, 1, 0))
        for work in (lambda: self.store.change(self.id, request()), lambda: self.store.withdraw(self.id),
                     lambda: self.store.fill(self.id, {"answers": [{"item": "tea", "answer": "yes"}]})):
            self.assertRaises(Closed, work)

    def test_a_changed_point_loses_its_answer_and_the_others_keep_theirs(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.store.answer(self.id, "days", "yes")
        self.store.details(self.id, "days", "Before noon")
        body = request()
        body["items"][1]["text"] = "Parcels leave on Friday."
        body["items"][0]["source"] = "another note"  # the owner reads the same point
        self.assertEqual(self.store.change(self.id, body)["version"], 2)
        now = self.store.get(self.id)
        self.assertEqual(now["answers"], {"tea": {"answer": "yes", "by": "click"}})
        self.assertEqual(now["items"][1]["was"], {"text": "Parcels leave on Monday.", "answer": "Yes · Before noon"}, "what the owner wrote is not lost")
        self.assertEqual([item["id"] for item in reviews.changed_items(now)], ["days"])
        self.assertFalse(self.store.send(self.id, 1, 0), "the owner pressed Send on the text from before")
        self.assertEqual(self.store.told(self.id)["state"], "waiting")
        self.assertTrue(self.store.send(self.id, 2, 0))

    def test_a_program_cannot_slip_in_an_answer_before_send(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.store.fill(self.id, {"answers": [{"item": "days", "answer": "yes"}]})
        self.assertFalse(self.store.send(self.id, 1, 0), "the owner has not seen what was filled in")
        self.assertTrue(self.store.send(self.id, 1, 1))

    def test_what_stands_beside_an_option_or_a_point_is_part_of_the_question(self) -> None:
        for change in (lambda items: items[2]["options"][1].update(note="It costs 500"), lambda items: items[2].update(why="Because I say so"),
                       lambda items: items[2].update(group="The real shop")):
            made = self.store.add(request(title=str(change)))["id"]
            self.store.answer(made, "guest", "later")
            body = request(title=str(change))
            change(body["items"])
            self.store.change(made, body)
            self.assertEqual(self.store.get(made)["answers"], {})
            self.store.withdraw(made)

    def test_a_comment_belongs_to_the_step_it_was_written_for(self) -> None:
        self.store.details(self.id, "copy", "Great, do that first")
        body = request()
        body["items"][4]["text"] = "Delete the photos."
        self.store.change(self.id, body)
        now = self.store.get(self.id)
        self.assertEqual((now["answers"], now["items"][4]["was"]["answer"]), ({}, "Great, do that first"))
        self.assertEqual(reviews.changed_items(now), [], "a step needs no answer, so nothing waits for one")
        self.store.send(self.id, 2, 0)
        self.assertEqual(self.store.told(self.id)["answers"], [])

    def test_words_typed_for_the_old_text_are_no_answer_to_the_new_one(self) -> None:
        seen = copy.deepcopy(self.store.get(self.id)["items"][3])
        body = request()
        body["items"][3]["text"] = "Something completely different?"
        self.store.change(self.id, body)
        self.assertFalse(self.store.write(self.id, "line", "Thank you", seen))
        now = self.store.get(self.id)
        self.assertEqual((now["answers"], now["items"][3]["was"]["answer"]), ({}, "Thank you"))
        self.assertTrue(self.store.write(self.id, "line", "New words", now["items"][3]))

    def test_a_report_that_changes_after_an_answer_is_told(self) -> None:
        body = request(blocks=[{"type": "text", "text": "It costs 500."}])
        self.store.change(self.id, body)
        self.assertEqual(self.store.get(self.id)["around"], 0, "nothing was answered yet")
        self.store.answer(self.id, "tea", "yes")
        body["blocks"][0]["text"] = "It costs 900."
        self.store.change(self.id, body)
        self.assertEqual(self.store.get(self.id)["around"], 3)
        self.assertEqual(self.opened().get(self.id)["around"], 3)

    def test_the_answers_are_replaced_and_never_changed(self) -> None:
        """The window goes through them while a program writes."""
        before = self.store.get(self.id)["answers"]
        self.store.answer(self.id, "tea", "yes")
        self.store.fill(self.id, {"answers": [{"item": "days", "answer": "yes"}]})
        self.store.undo(self.id)
        self.store.answer(self.id, "tea", "")
        self.store.rest(self.id)
        self.assertEqual(before, {})

    def test_a_click_belongs_to_the_text_it_was_made_on(self) -> None:
        seen, body = copy.deepcopy(self.store.get(self.id)["items"][0]), request()
        body["items"][0]["text"] = "Delete everything."
        body["items"].append({"id": "new", "text": "Spend 500."})
        self.store.change(self.id, body)
        self.assertFalse(self.store.answer(self.id, "tea", "yes", seen))
        self.assertEqual(self.store.rest(self.id, None, 1), 0, "yes to the rest never reaches a point nobody saw")
        self.assertEqual(self.store.get(self.id)["answers"], {})

    def test_details_for_the_new_text_arrive_without_a_yes(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        for words in ("It sells coffee.", "It sells coffee and tea."):  # changed twice: the first answer is still shown
            body = request()
            body["items"][0]["text"] = words
            self.store.change(self.id, body)
        self.assertEqual(self.store.get(self.id)["items"][0]["was"], {"text": "The shop sells tea.", "answer": "Yes"})
        self.store.details(self.id, "tea", "Which roast?")
        self.store.send(self.id, 3, 0)
        told = self.store.told(self.id)
        self.assertEqual([(each["answer"], each["details"], each["text_seen"]) for each in told["answers"]], [("", "Which roast?", "It sells coffee and tea.")])
        self.assertIn("tea", told["not_answered"])

    def test_filling_has_limits(self) -> None:
        twice = [{"item": "tea", "answer": "yes"}, {"item": "tea", "answer": "no"}]
        self.assertRaisesRegex(ValueError, "twice", self.store.fill, self.id, {"answers": twice})
        self.assertRaisesRegex(ValueError, "more than", self.store.fill, self.id, {"answers": twice * 300})

    def test_changed_options_are_another_question(self) -> None:
        self.store.answer(self.id, "guest", "later")
        body = request()
        body["items"][2]["options"][1]["label"] = "Never"
        self.store.change(self.id, body)
        self.assertEqual(reviews.answer_of(self.store.get(self.id), body["items"][2]), "")

    def test_yes_to_the_rest_takes_only_open_yes_no_points_and_can_be_undone(self) -> None:
        self.store.answer(self.id, "tea", "no")
        self.assertEqual(self.store.rest(self.id), 1)
        self.assertEqual(self.store.get(self.id)["answers"], {"tea": {"answer": "no", "by": "click"}, "days": {"answer": "yes", "by": "rest"}})
        self.assertTrue(self.store.undo(self.id))
        self.assertEqual(list(self.store.get(self.id)["answers"]), ["tea"])
        self.assertFalse(self.store.undo(self.id))

    def test_yes_to_the_rest_leaves_a_changed_point_alone(self) -> None:
        body = request()
        body["items"][1]["text"] = "Parcels leave on Friday."
        self.store.change(self.id, body)
        self.assertEqual([item["id"] for item in reviews.for_rest(self.store.get(self.id))], ["tea"])

    def test_words_fill_in_answers_and_send_nothing(self) -> None:
        self.store.fill(self.id, {"answers": [{"item": "tea", "answer": "yes"}, {"item": "days", "answer": "no", "details": "Friday"}]})
        self.assertEqual(self.store.told(self.id)["state"], "waiting")
        self.assertEqual(self.store.get(self.id)["answers"]["days"], {"answer": "no", "details": "Friday", "by": "voice"})
        self.assertTrue(self.store.undo(self.id))
        for wrong in ({"answers": []}, {"answers": [{"item": "x", "answer": "yes"}]}, {"answers": [{"item": "tea", "answer": "maybe"}]},
                      {"answers": [{"item": "tea"}]}, {"answers": [{"item": "copy", "answer": "yes"}]}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self.store.fill(self.id, wrong)
        self.assertEqual(self.store.get(self.id)["answers"], {})

    def test_one_wrong_answer_fills_in_nothing(self) -> None:
        with self.assertRaises(ValueError):
            self.store.fill(self.id, {"answers": [{"item": "tea", "answer": "yes"}, {"item": "days", "answer": "perhaps"}]})
        self.assertEqual(self.store.get(self.id)["answers"], {})

    def test_an_answer_is_taken_back(self) -> None:
        self.store.answer(self.id, "tea", "yes")
        self.store.answer(self.id, "tea", "")
        self.assertEqual(self.store.get(self.id)["answers"], {})


class KeptTest(Case):
    def test_a_draft_and_a_change_survive_a_restart(self) -> None:
        made = self.store.add(request(now=True))["id"]
        self.store.answer(made, "tea", "yes")
        self.store.details(made, "tea", "شاي كمان")
        body = request()
        body["items"][1]["text"] = "Friday."
        self.store.change(made, body)
        again = self.opened()
        self.assertEqual(again.requests, self.store.requests)

    def test_a_damaged_file_gives_the_copy_before_it_and_one_bad_request_costs_only_itself(self) -> None:
        first = self.store.add(request())["id"]
        self.store.add(request(title="Second"))
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertLogs("reviews", "ERROR"):
            self.assertIn(first, self.opened().requests)
        saved = {"requests": [{"id": "r-1", "title": 5}, *self.store.requests.values()]}
        self.path.write_text(json.dumps(saved), encoding="utf-8")
        with self.assertLogs("reviews", "ERROR"):
            self.assertEqual(len(self.opened().requests), 2)

    def test_a_late_request_expires_and_an_old_one_is_forgotten(self) -> None:
        made = self.store.add(request(expires_minutes=5))["id"]
        later = reviews.now_ms() + 6 * 60_000
        with patch.object(reviews, "now_ms", lambda: later):
            self.store.expire()
            self.assertEqual(self.store.told(made)["state"], "expired")
        with patch.object(reviews, "now_ms", lambda: later + 31 * reviews.DAY_MS):
            self.store.add(request(title="New"))
        self.assertRaises(Unknown, self.store.told, made)


class AddressTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.server = speak_server.start(MagicMock(), 0, "key", EventHub(), review_store=self.store)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method: str, path: str, body: object = None, headers: dict | None = None) -> tuple[int, dict]:
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        asked = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}", data, {"X-Voice-Key": "key", **(headers or {})}, method=method)
        try:
            with urllib.request.urlopen(asked, timeout=10) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_the_whole_way(self) -> None:
        status, made = self.ask("POST", "/reviews", request())
        self.assertEqual((status, made["state"], made["version"]), (200, "waiting", 1))
        where = f"/reviews/{made['id']}"
        self.assertEqual(self.ask("PUT", where, request(title="Is it right now?"))[1]["version"], 2)
        self.assertEqual(self.ask("POST", f"{where}/fill", {"answers": [{"item": "tea", "answer": "yes"}]})[0], 200)
        self.assertEqual(self.ask("POST", f"{where}/show?x=1")[0], 200)
        self.assertEqual(self.ask("GET", f"{where}?wait=nan")[0], 400)
        self.assertEqual(self.changes[-1], "show")
        threading.Timer(0.2, lambda: self.store.send(made["id"], 2, 1)).start()
        begun = time.monotonic()
        status, told = self.ask("GET", f"{where}?wait=8")
        self.assertLess(time.monotonic() - begun, 4)
        self.assertEqual((status, told["state"], told["answers"][0]["by"]), (200, "sent", "voice"))
        self.assertEqual(self.ask("DELETE", where)[0], 409)

    def test_a_waiting_program_hears_that_it_was_set_aside_and_later_the_answers(self) -> None:
        made = self.store.add(request())["id"]
        for work, state in ((lambda: self.store.set_aside(made), "set-aside"), (lambda: self.store.send(made, 1, 0), "sent")):
            threading.Timer(1, work).start()  # a busy PC needs a moment until the question is there
            begun = time.monotonic()
            self.assertEqual(self.ask("GET", f"/reviews/{made}?wait=20")[1]["state"], state)
            self.assertTrue(0.5 < time.monotonic() - begun < 15, "it does not come back at once for a state that is known")
        self.assertEqual(self.ask("GET", "/reviews")[1]["requests"][0]["state"], "sent")

    def test_dismissed_is_told_and_nothing_can_be_done_with_it(self) -> None:
        made = self.store.add(request())["id"]
        self.store.dismiss(made)
        threading.Timer(1, lambda: self.store.finish_dismissed(all_of_them=True)).start()
        begun = time.monotonic()
        self.assertEqual(self.ask("GET", f"/reviews/{made}?wait=8"), (200, {"id": made, "version": 0, "state": "removed", "on_screen": False, "reason": reviews.NO_ANSWER}))
        self.assertGreater(time.monotonic() - begun, 0.5, "it does not come back at once while the owner can still undo it")
        self.assertEqual([self.ask(*each)[0] for each in (("PUT", f"/reviews/{made}", request()), ("DELETE", f"/reviews/{made}"), ("POST", f"/reviews/{made}/show"))], [409] * 3)

    def test_taking_it_back_with_and_without_a_reason(self) -> None:
        one, two = self.store.add(request())["id"], self.store.add(request(title="B"))["id"]
        self.assertEqual(self.ask("DELETE", f"/reviews/{one}")[1]["state"], "withdrawn")
        self.assertEqual(self.ask("DELETE", f"/reviews/{two}", {"reason": "Found it myself."})[1]["reason"], "Found it myself.")

    def test_what_is_refused(self) -> None:
        for method, path, body, status in (("GET", "/reviews/r-none", None, 404), ("DELETE", "/reviews", None, 404), ("POST", "/reviews", {"title": "x"}, 400),
                                           ("POST", "/reviews", b"{no", 400), ("PUT", "/reviews", {}, 404), ("POST", "/reviews/a/b", {}, 404),
                                           ("GET", "/reviews/a?wait=x", None, 400), ("PUT", "/other", {}, 404), ("DELETE", "/other", None, 404)):
            with self.subTest(f"{method} {path}"):
                self.assertEqual(self.ask(method, path, body)[0], status)
        self.assertEqual(self.ask("POST", "/reviews", request(), {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.ask("POST", "/reviews", request(), {"X-Voice-Key": "wrong"})[0], 401)
        self.assertEqual(self.store.requests, {})


if __name__ == "__main__":
    unittest.main()
