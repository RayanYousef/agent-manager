"""What waits for the owner: puts the round sign, "While you were away" and the review window together.

When the review window opens by itself, decided by the owner on 26 December 2026:
- the owner asks for it (a program says so with `asked`, or `POST /reviews/{id}/show`),
- the owner clicks the round sign or the tray,
- a program needs an answer now (`now`); in a game or a call that waits until it is over.
Everything else is only a number in the sign, also every small question of the board: from the moment it is asked until it is
answered anywhere. What the owner set aside, dismissed or left for later is not counted (reviews.py). No window that comes by itself takes the keyboard. When the owner comes back,
nothing opens and nothing sounds, except one spoken line when a decision waits, once for the same decision.

Nothing here looks again and again. Windows tells what happens (pc_watch.py), and only while something waits. While the owner is
there, one timer runs out a minute after their last input. While they are away, the first input wakes it (`input_came`). The
windows are made when they are first needed and let go a minute after they were closed.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QTimer

import seen
from assistant_board import now_ms, plain
from assistant_window import Assistant
from away_sign import AwaySign
from away_view import AwayView
from pc_watch import PcWatch
from review_parts import again_words, ended_words
from review_window import ReviewWindow
from reviews import DISMISSED, WAITING, ReviewStore, by_session, put_away, who

log = logging.getLogger("waiting")

AWAY_MORE_MS = 500  # looked at this long after the last input is a minute old, not just before
KEEP_WINDOW_MS = 60_000  # a closed window is let go after this; opening it again makes it anew
LONGEST_MS = 86_400_000
SAY_MS = 1200  # after coming back: the screen is unlocked and the owner sits


AGAIN_MS = 2000
LAST = 5  # so many finished requests are shown when nothing waits


def line_for(count: int) -> str:
    return "One decision waits for you." if count == 1 else f"{count} decisions wait for you."


class Waiting(QObject):
    """Everything here runs on the window's thread, except `in_call`, which may be slow."""

    def __init__(self, folder: Path, assistant: Assistant, publish: Callable[..., Any], get: Callable[[str], Any], keep: Callable[[str, Any], None],
                 post: Callable[[Callable[[], None]], None]) -> None:
        super().__init__()
        self.assistant, self._get, self._keep, self._post = assistant, get, keep, post
        self.in_call: Callable[[], bool] = lambda: False
        self.covered: Callable[[], bool] = seen.full_screen
        self.say: Callable[[str], None] = lambda words: None
        self.can_say: Callable[[], bool] = lambda: False  # the voice is on, and nothing is recorded or spoken now
        self.speaking: Callable[[], bool] = lambda: False  # a reply is made or spoken: whether it is heard is not known yet
        self.reviews = ReviewStore(folder / "reviews.json", publish)
        self.reviews.on_change = lambda what, key: post(lambda: self._review_changed(what, key))
        self.news = seen.News(folder / "seen.json")
        assistant.had_window(self.news.asked)
        assistant.on_asked = self.news.had_window
        assistant.put_away = lambda question: f"q:{question}" in self.reviews.marks
        assistant.is_dismissed = lambda question: "dismissed" in self.reviews.marks.get(f"q:{question}", {})
        assistant.on_dismiss = lambda question: self.reviews.dismiss(f"q:{question}")
        self.presence = seen.Presence(60 * get("away_minutes"))
        self._window: ReviewWindow | None = None
        self._view: AwayView | None = None
        self.sign = AwaySign()
        self.sign.spot = (get("away_sign_x"), get("away_sign_y"))
        self.sign.moved.connect(self._sign_moved)
        self.sign.clicked.connect(self.open_from_sign)
        self.sign.hidden.connect(lambda: keep("away_sign", False))
        self._calling = False  # another program uses the microphone
        self._asking = False  # it is being looked at now
        self._urgent: set[str] = set()  # requests that need an answer now and could not open yet
        self.away = False  # read by the mouse and keyboard hooks: only then the next input matters
        self._watching = False  # something waits, so Windows tells about the microphone
        self._watching_screen = False
        self.pc = PcWatch(post)
        self.pc.on_screen = self._screen_changed
        self.pc.on_clock = self._clock_moved
        self.pc.on_microphone = lambda: self._ask_for_call(self._after_call_look)
        self.pc.on_pad = self._pad_moved
        self._away_timer = self._once(self.look)
        self._expire_timer = self._once(self._expire)
        self._wake_timer = self._once(self._wake)  # what the owner left for later is due
        self._undo_timer = self._once(self._finish_dismissed)  # what the owner dismissed can no longer be brought back
        self._again_timer = self._once(self.paint)  # one more look after a program took the screen, in case that was only a moment
        self._drop_timer = self._once(self._drop_windows)
        # Several of these come together, and the reply is in its place only after them.
        self._visible_soon = self._once(self._assistant_visible, Qt.PreciseTimer)
        assistant.on_visible = lambda: self._visible_soon.start(0)

    def _once(self, work: Callable[[], None], kind: Qt.TimerType = Qt.VeryCoarseTimer) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setTimerType(kind)  # a very coarse one runs out together with others, to the second
        timer.timeout.connect(work)
        return timer

    def start(self) -> None:
        self.board_changed()
        self.reviews.finish_dismissed(all_of_them=True)
        self._expire()
        self.reviews.wake(back=True)
        self._wake()
        self.look()

    def close(self) -> None:
        for timer in (self._visible_soon, self._away_timer, self._expire_timer, self._wake_timer, self._drop_timer, self._again_timer, self._undo_timer):
            timer.stop()
        self.pc.stop()
        if self._view is not None:
            self._view.leave()
        if self._window is not None:
            self._window.quits = True
        for window in (self._window, self.sign):
            if window is not None:
                window.hide()
        self._drop_timer.stop()

    # ---- the windows exist only while they are used ----

    @property
    def window(self) -> ReviewWindow:
        if self._window is None:
            made = self._window = ReviewWindow(self.reviews, self._get("review_look"), self._get("review_places"), self._get("review_full"))
            made.on_place = lambda places: self._keep("review_places", places)
            made.on_look = lambda look: self._keep("review_look", look)
            made.on_full = lambda on: self._keep("review_full", on)
            made.on_seen = self._own_visible
        return self._window

    @property
    def view(self) -> AwayView:
        if self._view is None:
            made = self._view = AwayView()
            made.refill = self._fill_view
            made.answered.connect(self._answered)
            made.review.connect(self._open_from_view)
            made.task.connect(self.assistant.open_task)
            made.not_now.connect(self.not_now)
            made.put.connect(self._put)
            made.closed.connect(self._view_closed)
        return self._view

    def _own_visible(self) -> None:
        """One of the two windows opened or closed."""
        self._drop_timer.start(KEEP_WINDOW_MS)
        self.paint()

    def _drop_windows(self) -> None:
        for name in ("_window", "_view"):
            window = getattr(self, name)
            if window is not None and not window.isVisible():
                setattr(self, name, None)
                window.deleteLater()

    @staticmethod
    def _seen(window) -> bool:
        return window is not None and window.isVisible()

    def _assistant_visible(self) -> None:
        """The assistant's window opened, closed, or shows another page."""
        if self._there():
            self._saw_what_is_shown()
        self.paint()

    # ---- what waits ----

    def decisions(self) -> list[str]:
        """The keys of what waits for the owner's decision: questions of the board, and requests."""
        return [f"q:{question['id']}" for question in self.assistant.open_questions() if not self.assistant.answer_sent(question["id"]) and not self.assistant.put_away(question["id"])] + [
            f"r:{request['id']}" for request in self.reviews.waiting()]

    def _news_now(self) -> tuple[list[dict], list[dict]]:
        return self.news.open(self.assistant.store.board)

    def _free(self) -> bool:
        """No game, no film, no presentation and no call: a sign or a window may come."""
        return not self._calling and not self.covered()

    def paint(self) -> None:
        """The sign as it should be now. It is always there, beside every other window too, until the owner hides it. Only a game,
        a film or a presentation with the whole screen has the screen for itself."""
        decisions, wanted = self.decisions(), self._get("away_sign")
        tasks, messages = self._news_now()
        self._watch(bool(decisions or tasks or messages), wanted)
        covered = wanted and self.covered()
        if not covered:
            self._again_timer.stop()
        elif self.sign.isVisible():
            self._again_timer.start(AGAIN_MS)
        if not wanted or covered:
            self.sign.hide()
            return
        news = 0 if self.speaking() else len(tasks) + len(messages)
        self.sign.show_count(len(decisions), news)

    # ---- what happens ----

    def look(self) -> None:
        """Something happened that can change who is there or what covers the screen, or the owner's minute is over."""
        back = self.presence.look()
        self._mind_presence()
        if self._there():
            self._saw_what_is_shown()
        if back:
            self._came_back()
        if self._urgent and self._free():
            self._ask_for_call(self._after_call_look)
        self.paint()

    def _screen_changed(self) -> None:
        """Another window is in front, or a program took or gave back the whole screen."""
        self.look()
        if self.sign.isVisible():
            # Another program's window that is always on top can have come over it. The owner's own windows stay as they are.
            if not any(self._seen(window) and window.frameGeometry().intersects(self.sign.frameGeometry())
                       for window in (self._window, self._view, self.assistant.small, self.assistant.full)):
                self.sign.stay_on_top()
        elif self._get("away_sign"):
            self._again_timer.start(AGAIN_MS)  # Windows can say "busy" a moment longer, and then tells nothing more

    def _clock_moved(self) -> None:
        """The PC slept, or its clock was set: the timers for a time of the day are no longer right."""
        self._expire()
        self._wake()

    def _mind_presence(self) -> None:
        """There: one look when a minute without input could be over. Away: nothing runs until some input comes."""
        away = not self.presence.here
        if away:
            self._away_timer.stop()
        else:
            self._away_timer.start(round(self.presence.wait() * 1000) + AWAY_MORE_MS)
        if away != self.away:
            self.pc.pad(away)
            self.away = away

    def input_came(self) -> None:
        """The first touch of the mouse or the keyboard while the owner was away. Called once, from the hooks through `post`."""
        self.presence.touched()  # Windows counts it only after the hooks
        self.look()

    def _pad_moved(self) -> bool:
        self.look()
        return self.presence.here

    def hold(self, reason: str, begins: bool) -> None:
        """The PC is locked or goes to sleep, or that is over (session_watch.py)."""
        self.presence.hold(reason, begins)
        if not begins:
            self._clock_moved()
        self.look()

    def _watch(self, on: bool, sign: bool) -> None:
        """Windows tells about the microphone only while something waits, and about the screen also while there is a sign."""
        if (on or sign) != self._watching_screen:
            self._watching_screen = on or sign
            self.pc.screen(on or sign)
        if on == self._watching:
            return
        self._watching = on
        self.pc.microphone(on)
        if on:
            self._ask_for_call(self._after_call_look)
        else:
            self._calling = False

    def _expire(self) -> None:
        """Closes what waited too long, and comes back when the next one is due."""
        self.reviews.expire()
        due = [request["expires"] for request in self.reviews.open()]
        self._expire_timer.stop()
        if due:
            self._expire_timer.start(min(max(min(due) - now_ms(), 0) + 1000, LONGEST_MS))

    def _wake(self) -> None:
        """What was left for later and is due waits again, as a number in the sign. Then one timer for the next one."""
        self.reviews.wake()
        self._wake_timer.stop()
        if (due := self.reviews.next_due()) is not None:
            self._wake_timer.start(min(max(due - now_ms(), 0) + 500, LONGEST_MS))

    def _finish_dismissed(self) -> None:
        """What was dismissed some seconds ago is deleted for good. Then one timer for the next one."""
        wait = self.reviews.finish_dismissed()
        self._undo_timer.stop()
        if wait >= 0:
            self._undo_timer.start(wait + 100)

    def _ask_for_call(self, then: Callable[[], None]) -> None:
        """Whether a call runs takes a moment to find out, so not on this thread."""
        if self._asking:
            QTimer.singleShot(300, self, lambda: self._ask_for_call(then))
            return
        self._asking = True

        def ask() -> None:
            try:
                calling = bool(self.in_call())
            except Exception:
                log.exception("could not look whether a call runs")
                calling = False
            self._post(lambda: answer(calling))

        def answer(calling: bool) -> None:
            self._asking, self._calling = False, calling
            then()

        threading.Thread(target=ask, name="call-look", daemon=True).start()

    def _after_call_look(self) -> None:
        self._open_urgent()
        self.paint()

    def _came_back(self) -> None:
        """Quiet: the sign, also for what was left for later, and one spoken line when a decision waits that the voice has not named
        yet."""
        self.reviews.wake(back=True)
        if self._get("away_say") and any(key not in self.news.told for key in self.decisions()):
            QTimer.singleShot(SAY_MS, self, lambda: self._ask_for_call(self._say_it))

    def _say_it(self) -> None:
        waiting = self.decisions()
        if self.presence.here and self._free() and self.can_say() and any(key not in self.news.told for key in waiting):
            self.news.name(waiting)
            self.say(line_for(len(waiting)))

    def _there(self) -> bool:
        return self.presence.here and not self.covered()

    def board_changed(self) -> None:
        """A program sent its board, or something was said or typed here."""
        self.news.take(self.assistant.store.board, self._there())
        self.reviews.sessions_are(self.assistant.store.board)
        if self.assistant.connected and self.reviews.marks:
            self.reviews.board_is(self.assistant.store.board)
        if self._there():
            self._saw_what_is_shown()
        self._refresh_view()
        self.paint()

    def spoke(self) -> None:
        """The owner said, typed or answered something here."""
        self.presence.touched()
        if self.away:
            self.look()

    def voice_ended(self, about: dict, heard: bool) -> None:
        """The voice has finished, or the owner stopped it: who was there has got the message."""
        key = about.get("message_id", "")
        shown = any(reply.id == key for reply in self.assistant.shown_replies())
        if key:
            self.news.mark([f"m:{key}"], seen=self._there() and (heard or shown))
        elif self._there() and heard:  # a program that gives its messages no id
            newest = [message for message in self.assistant.store.board["messages"][-3:] if message.get("local") and message["who"] == "manager"]
            self.news.mark([f"m:{message['id']}" for message in newest])
        self.paint()

    def _saw_what_is_shown(self) -> None:
        """What stands in the assistant's windows while the owner is there is seen."""
        shown = self.assistant.shown_replies()
        self.news.mark([f"m:{reply.id}" for reply in shown if reply.id])
        nameless = {plain(reply.text) for reply in shown if not reply.id}  # of a program that gives its messages no id
        if nameless:
            self.news.mark([f"m:{message['id']}" for message in self.assistant.store.board["messages"][-6:]
                            if message["who"] == "manager" and plain(message["text"]) in nameless])
        if self.assistant.reads_messages():
            self.news.mark([f"m:{message['id']}" for message in self.assistant.store.board["messages"] if message["who"] == "manager"])

    def _review_changed(self, what: str, key: str) -> None:
        if self._window is not None:
            self._window.refresh_from_store(key)
        request = self.reviews.requests.get(key, {})
        if what == "show" or (what == "new" and request.get("asked")):
            self.open_window(key, keyboard=False)
        elif what in ("new", "changed") and request.get("now"):
            self._urgent.add(key)
            self._ask_for_call(self._after_call_look)
        if what == "sent":
            self.spoke()
        if what in ("new", "changed", "sent", "withdrawn", "aside", "read", "undone"):
            self._expire()
        if what in ("aside", "later", "back", "dismissed", "undone", "sent", "withdrawn"):
            self._wake()
        if what in ("dismissed", "undone"):
            self._finish_dismissed()
        if key.startswith("q:"):
            self.assistant.refresh()
        self._refresh_view()
        self.paint()

    def _open_urgent(self) -> None:
        """What needs an answer now comes to the front, but not in the place of a request the owner is answering."""
        self._urgent &= {request["id"] for request in self.reviews.waiting() if request.get("now")}
        if not self._get("review_urgent"):
            self._urgent.clear()  # only the sign, also when the owner switches it on again later
        if self._urgent and self._free():
            first = next(request["id"] for request in self.reviews.waiting() if request["id"] in self._urgent)
            self._urgent.clear()
            self.open_window("" if self.window.answering else first, keyboard=False, small=True)

    # ---- the windows ----

    def open_window(self, request_id: str = "", keyboard: bool = True, small: bool = False) -> bool:
        """`small`: nobody asked for it now, so it does not cover the screen, also when the owner left it in full size."""
        opened = self.window.open(request_id, keyboard, small)
        if opened and self._seen(self._view):
            self._view.leave()
        return opened

    def open_view(self) -> None:
        beside = self.sign.frameGeometry() if self.sign.isVisible() else None
        self._fill_view()
        self.view.open_beside(beside)
        self._own_visible()

    def open_from_sign(self) -> None:
        """What waits. Questions of the assistant, news, and the last requests are in "While you were away"."""
        if any(key.startswith("q:") for key in self.decisions()) or self._question_gone() or not self.open_window():
            self.open_view()

    def _question_gone(self) -> bool:
        """A question was dismissed a moment ago. It can be brought back only in "While you were away"."""
        return any(key.startswith("q:") for key in self.reviews.dismissed())

    def open_waiting(self) -> None:
        """From the tray: the requests, or else everything that is new."""
        if self._question_gone() or not self.open_window():
            self.open_view()

    def _refresh_view(self) -> None:
        if self._seen(self._view):
            self._fill_view()

    def _fill_view(self) -> None:
        tasks, messages = self._news_now()
        assistant, presence = self.assistant, self.presence
        hour = lambda at: f"{datetime.fromtimestamp(at / 1000):%H:%M}"
        span = "" if not presence.left_at else f"{hour(presence.left_at)} – {hour(presence.back_at)}" if presence.back_at >= presence.left_at else f"Since {hour(presence.left_at)}"
        asked = assistant.open_questions()
        questions = [question for question in asked if not assistant.put_away(question["id"])]
        self.view.away = self._put_away(asked)
        self.view.dismissed = self._dismissed()
        last = sorted((request for request in list(self.reviews.requests.values()) if request["state"] not in (WAITING, DISMISSED) and not put_away(request)), key=lambda request: -request.get("closed_at", 0))[:LAST]
        self.view.last = last
        self.view.fill(span, questions, {question["id"]: assistant.answer_sent(question["id"]) for question in questions if assistant.answer_sent(question["id"])},
                       assistant.answer_notes(), bool(assistant.store.board.get("notes")), by_session(self.reviews.waiting()), tasks, messages,
                       [f"m:{message['id']}" for message in messages] + [seen.task_key(task) for task in tasks]
                       + [f"m:{message['id']}" for message in assistant.store.board["messages"] if message.get("taskId") in {task["id"] for task in tasks}])

    def _dismissed(self) -> list[dict]:
        """What the owner dismissed a moment ago, to bring it back."""
        titles = {f"q:{question['id']}": question.get("text") or question["title"] for question in self.assistant.store.board["questions"]}
        titles |= {key: request["title"] for key, request in list(self.reviews.requests.items())}
        return [{"key": key, "title": titles[key]} for key in self.reviews.dismissed() if key in titles]

    def _put_away(self, questions: list[dict]) -> list[dict]:
        """What is left for later, then what is set aside, the newest first, for "While you were away"."""
        found = [(each, {"key": each["id"], "title": each["title"], "who": who(each), "more": "", "open": each["state"] == WAITING})
                 for each in list(self.reviews.requests.values()) if put_away(each) or (each.get("later") and each["state"] == WAITING)]
        found += [({"state": WAITING, **self.reviews.marks[key]}, {"key": key, "title": each.get("text") or each["title"], "who": each["who"], "more": "", "open": True})
                  for each in questions if (key := f"q:{each['id']}") in self.reviews.marks]
        made = []
        for mark, about in found:
            words, look = ended_words(mark)
            if not mark.get("aside"):
                about["more"] = f"Comes up again {again_words(mark['later'])}"
            made.append({**about, "words": words, "look": look, "at": mark.get("aside") or mark["later"]["at"]})
        return sorted(made, key=lambda about: (about["words"] != "Later", -about["at"]))

    def _put(self, key: str, what: str) -> None:
        if self._window is not None:
            self._window.flush()  # words typed there a moment ago belong to it, also after an undo
        work = {"aside": self.reviews.set_aside, "wait-again": self.reviews.put_back, "dismiss": self.reviews.dismiss, "undo": self.reviews.undismiss}
        work[what](key) if what in work else self.reviews.later(key, what)
        self._refresh_view()

    def _answered(self, question: str, choice: str, details: str) -> None:
        self.spoke()
        self.assistant.answer(question, choice, details)
        self._refresh_view()

    def _open_from_view(self, request_id: str) -> None:
        self.open_window(request_id)

    def _view_closed(self, keys: list[str]) -> None:
        self.news.mark(keys)
        self._own_visible()

    def not_now(self) -> None:
        """Not now: everything in it stays in the number of the sign."""
        self.view.leave()
        self.paint()

    def _sign_moved(self, x: int, y: int) -> None:
        self._keep("away_sign_x", x)
        self._keep("away_sign_y", y)

    # ---- the settings ----

    def apply(self) -> None:
        """A setting changed."""
        self.presence.seconds = 60 * self._get("away_minutes")
        if self._window is not None:
            self._window.set_look(self._get("review_look"))
        self.look()
