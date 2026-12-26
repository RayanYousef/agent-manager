"""When the owner counts as away, and which messages and tasks count as not seen."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import seen
from assistant_board import now_ms
from seen import News, Presence, task_key


class PresenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.idle, self.pad, self.clock = 0.0, False, 1000.0
        self.enterContext(patch.object(seen.time, "monotonic", lambda: self.clock))
        self.who = Presence(60, lambda: self.idle, lambda: self.pad)

    def later(self, seconds: float, idle: float | None = None) -> bool:
        self.clock += seconds
        self.idle = self.idle + seconds if idle is None else idle
        return self.who.look()

    def test_a_minute_without_anything_is_away_and_the_first_touch_is_back(self) -> None:
        self.assertFalse(self.later(59))
        self.assertTrue(self.who.here)
        self.assertFalse(self.later(2))
        self.assertFalse(self.who.here)
        self.assertAlmostEqual(self.who.left_at, now_ms() - 61_000, delta=1500)
        self.assertTrue(self.later(2, idle=0.5), "it says once that the owner is back")
        self.assertFalse(self.later(2, idle=0.5))
        self.assertGreater(self.who.back_at, self.who.left_at)

    def test_a_word_or_a_game_pad_counts_like_the_mouse(self) -> None:
        self.later(50)
        self.who.touched()
        self.later(50)
        self.assertTrue(self.who.here)
        self.pad = True
        self.later(50)
        self.pad = False
        self.later(50)
        self.assertTrue(self.who.here)
        self.later(11)
        self.assertFalse(self.who.here)

    def test_a_locked_pc_is_away_at_once_also_when_the_mouse_moves(self) -> None:
        self.who.hold("locked", True)
        self.assertFalse(self.who.here)
        self.assertFalse(self.later(5, idle=0))
        self.who.hold("locked", False)
        self.assertTrue(self.later(1, idle=0))

    def test_the_time_can_be_changed(self) -> None:
        self.who.seconds = 300
        self.later(200)
        self.assertTrue(self.who.here)

    def test_windows_answers(self) -> None:
        self.assertGreaterEqual(seen.idle_seconds(), 0)
        self.assertIn(seen.full_screen(), (True, False))
        self.assertIn(seen.GamePad().touched(), (True, False))


def message(name: str, text: str = "", **more) -> dict:
    return {"id": name, "who": "manager", "text": text or f"Message {name}", "at": now_ms(), **more}


def board(*messages: dict, tasks: tuple = ()) -> dict:
    return {"messages": list(messages), "tasks": list(tasks), "questions": []}


def done(name: str, at: int | None = None, state: str = "done") -> dict:
    return {"id": name, "name": name, "state": state, "finishedAt": at or now_ms()}


class NewsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "seen.json"
        self.news = News(self.path)
        self.news.take(board(), True)

    def names(self, now: dict) -> tuple[list[str], list[str]]:
        tasks, messages = self.news.open(now)
        return [task["id"] for task in tasks], [message["id"] for message in messages]

    def test_what_is_there_at_the_first_start_is_no_news(self) -> None:
        first = News(self.path.with_name("other.json"))
        now = board(message("a", unheard=True), tasks=(done("t"),))
        first.take(now, False)
        self.assertEqual(first.open(now), ([], []))

    def test_what_came_while_nobody_was_there_is_news_until_it_is_seen(self) -> None:
        now = board(message("a"), {**message("b"), "who": "you"}, tasks=(done("t"), {"id": "w", "name": "w", "state": "working"}))
        self.news.take(now, False)
        self.assertEqual(self.names(now), (["t"], ["a"]))
        again = News(self.path)
        self.assertEqual(again.known, self.news.known, "it is still news after a restart")
        self.news.mark(["m:a", task_key(now["tasks"][0])])
        self.assertEqual(self.names(now), ([], []))

    def test_what_came_while_the_owner_was_there_is_no_news(self) -> None:
        now = board(message("a"), tasks=(done("t"),))
        self.news.take(now, True)
        self.assertEqual(self.names(now), ([], []))

    def test_a_spoken_reply_is_decided_when_the_voice_ends(self) -> None:
        now = board(message("a", local=True))
        self.news.take(now, True)
        self.assertEqual(self.names(now)[1], ["a"])
        self.news.mark(["m:a"], seen=True)
        self.assertEqual(self.names(now)[1], [])
        self.news.mark(["m:a"], seen=False)  # another piece of it, after the owner had left
        self.assertEqual(self.names(now)[1], ["a"])

    def test_a_reply_that_was_heard_stays_seen_when_the_board_brings_its_own_id(self) -> None:
        self.news.take(board(message("here-1", "The timer runs.", local=True)), True)
        self.news.mark(["m:here-1"])
        now = board(message("m7", "The timer  runs."))
        self.news.take(now, False)
        self.assertEqual(self.names(now)[1], [])

    def test_what_nobody_heard_is_news_until_it_is_said_again(self) -> None:
        now = board(message("a", unheard=True))
        self.news.take(now, True)
        self.assertEqual(self.names(now)[1], ["a"])
        now = board(message("a"))
        self.news.take(now, True)
        self.assertEqual(self.names(now)[1], [])

    def test_a_task_and_the_message_about_its_end_are_one_piece_of_news(self) -> None:
        now = board(message("a", taskId="t"), tasks=(done("t"),))
        self.news.take(now, False)
        self.assertEqual(self.names(now), (["t"], []))
        self.news.mark(["m:a"])
        self.assertEqual(self.names(now), ([], []), "the owner heard the message, so they know that it is done")

    def test_a_missed_message_brings_a_task_that_ended_while_the_owner_was_there(self) -> None:
        now = board(tasks=(done("t"),))
        self.news.take(now, True)
        now = board(message("a", taskId="t", local=True), tasks=now["tasks"])
        self.news.take(now, True)
        self.news.mark(["m:a"], seen=False)
        self.assertEqual(self.names(now), (["t"], []))

    def test_the_same_task_can_end_twice(self) -> None:
        self.news.take(board(tasks=(done("t", 1000),)), True)
        now = board(tasks=(done("t", 2000, "problem"),))
        self.news.take(now, False)
        self.assertEqual(self.names(now)[0], ["t"])

    def test_a_decision_is_named_once_also_after_a_restart(self) -> None:
        self.assertEqual(self.news.name(["q:1", "r:2"]), ["q:1", "r:2"])
        self.assertEqual(News(self.path).name(["q:1", "r:3"]), ["r:3"])

    def test_a_damaged_file_begins_anew(self) -> None:
        self.path.write_text("[", encoding="utf-8")
        with self.assertLogs("seen", "ERROR"):
            self.assertEqual(News(self.path).known, {})


class WholeScreenTest(unittest.TestCase):
    """With a taskbar that hides itself every maximized window is as large as the screen: that is no game."""

    SCREEN = (0, 0, 1920, 1080)

    def test_only_a_window_that_is_not_maximized_and_covers_everything_counts(self) -> None:
        for name, place, maximized, kind, expected in (
            ("maximized browser", (-9, -9, 1929, 1089), True, "Chrome_WidgetWin_1", False), ("maximized without a frame", self.SCREEN, True, "Chrome_WidgetWin_1", False),
            ("a normal window", (100, 100, 900, 700), False, "CabinetWClass", False), ("the desktop", self.SCREEN, False, "WorkerW", False),
            ("a film in the browser", self.SCREEN, False, "Chrome_WidgetWin_1", True), ("a game without a frame", self.SCREEN, False, "UnityWndClass", True),
        ):
            with self.subTest(name):
                self.assertEqual(seen.takes_whole_screen(place, self.SCREEN, maximized, kind), expected)

    def test_busy_alone_is_not_enough(self) -> None:
        def say(state):
            def ask(to):
                to._obj.value = state
                return 0
            return ask
        for state, front, expected in ((5, True, False), (2, False, False), (2, True, True), (3, False, True), (4, False, True)):
            with self.subTest((state, front)), patch.object(seen, "_shell32") as shell, patch.object(seen, "_front", lambda: front):
                shell.SHQueryUserNotificationState = say(state)
                self.assertEqual(seen.full_screen(), expected)


if __name__ == "__main__":
    unittest.main()
