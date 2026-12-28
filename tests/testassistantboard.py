"""The assistant's board: what is accepted, what is kept, and the words to expect."""
from __future__ import annotations

import copy
import json
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import speak_server
import speaker
from assistant_board import KEPT, AssistantStore, clean_about, clean_board, clean_words, expected, now_ms, pieces
from events import EventHub
from speech_options import MOST_LETTERS, MOST_PIECES
from transcriber import SPEECH_MODELS, WHISPER, Transcriber

BOARD = {
    "version": 1, "name": "Voice manager", "mood": "needs-you",
    "tasks": [{"id": "t1", "name": "Browser windows", "state": "working", "place": "deepseek-plugins", "session": "Sidebar fixes",
               "said": "fix it", "how": "spoken", "understood": "Fix the windows",
               "additions": [{"text": "make it blue", "at": 5, "delivered": False}],
               "report": {"status": "progress", "summary": "Half way", "next": "Tests", "at": 6}, "startedAt": 1, "changedAt": 6}],
    "questions": [{"id": "q1", "kind": "delete", "taskId": "t1", "title": "Delete a session", "text": "Delete it for good?",
                   "details": ["Old sidebar test"], "at": 7,
                   "choices": [{"id": "delete", "label": "Delete it", "style": "danger"}, {"id": "keep", "label": "Keep it", "style": "plain"}]}],
    "messages": [{"id": "m1", "who": "you", "text": "Fix it", "at": 1000, "how": "typed", "taskId": "t1", "task": "Browser windows"}],
}


def board(**changes) -> dict:
    return {**copy.deepcopy(BOARD), **changes}


class GrowingReplyTest(unittest.TestCase):
    """A reply that is spoken while it is written comes with its id and its whole text so far."""

    def setUp(self) -> None:
        self.store = AssistantStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json")

    def said(self) -> list[str]:
        return [message["text"] for message in self.store.board["messages"]]

    def test_it_is_one_message_that_grows(self) -> None:
        changes = []
        self.store.on_change = changes.append
        self.store.add_message("manager", "It runs.", message_id="m1")
        self.store.add_message("manager", "It runs. All is well.", message_id="m1")
        self.store.add_message("manager", "It runs.", message_id="m1")  # an old one that comes late
        self.assertEqual(self.said(), ["It runs. All is well."])
        self.assertEqual(changes, ["messages", "messages"])

    def test_a_board_from_a_moment_ago_does_not_shorten_it_and_the_whole_one_wins(self) -> None:
        self.store.add_message("manager", "It runs. All is well.", message_id="m1")
        sent = {"id": "m1", "who": "manager", "at": now_ms()}
        self.store.set_board({"version": 1, "messages": [{**sent, "text": "It runs."}]})
        self.assertEqual(self.said(), ["It runs. All is well."])
        self.store.set_board({"version": 1, "messages": [{**sent, "text": "It runs.\n\nAll is well.\n\nSee the log."}]})
        self.assertEqual(self.said(), ["It runs.\n\nAll is well.\n\nSee the log."])
        self.store.add_message("manager", "It runs. All is well.", message_id="m1")
        self.assertEqual(self.said(), ["It runs.\n\nAll is well.\n\nSee the log."])


class CheckTest(unittest.TestCase):
    def test_a_good_board_comes_through_whole_and_unknown_fields_are_dropped(self) -> None:
        sent = board(later="new")
        sent["tasks"][0]["colour"] = "red"
        made = clean_board(sent)
        self.assertEqual([question.pop("who") for question in made["questions"]], [("deepseek-plugins", "Sidebar fixes", "")] * len(BOARD["questions"]), "made from its task")
        self.assertEqual(made, {**BOARD, "sessions": []})

    def test_the_finished_parts_and_the_name_from_before_come_through(self) -> None:
        extra = {"steps": [{"text": "Part one", "at": 3, "more": 1}], "was": "Old name", "renamedAt": 4}
        made = clean_board({"version": 1, "tasks": [{"id": "t", "name": "N", "state": "working", **extra}]})["tasks"][0]
        self.assertEqual((made["steps"], made["was"], made["renamedAt"]), ([{"text": "Part one", "at": 3}], "Old name", 4))

    def test_a_small_board_is_enough(self) -> None:
        made = clean_board({"version": 1})
        self.assertEqual((made["mood"], made["tasks"], made["questions"], made["messages"]), ("calm", [], [], []))

    def test_what_is_wrong_is_named(self) -> None:
        def changed(path, value):
            sent = board()
            *way, last = path
            part = sent
            for step in way:
                part = part[step]
            part[last] = value
            return sent
        for sent, told in (
                (None, "board must be an object"), ([], "board must be an object"), (board(version=2), "version must be 1"),
                (board(mood="angry"), "board.mood must be one of"), (board(tasks={}), "board.tasks must be a list"),
                (changed(("tasks", 0, "state"), "busy"), r"board.tasks\[0\].state must be one of"),
                (changed(("tasks", 0, "name"), None), r"board.tasks\[0\].name is missing"),
                (changed(("tasks", 0, "name"), "  "), "name is empty"),
                (changed(("tasks", 0, "startedAt"), "now"), "must be a time"), (changed(("tasks", 0, "startedAt"), float("nan")), "must be a time"),
                (changed(("tasks", 0, "additions", 0, "delivered"), "no"), "delivered must be true or false"),
                (changed(("tasks", 0, "report"), "done"), "report must be an object"),
                (changed(("questions", 0, "choices", 1, "id"), "delete"), "the same id twice"),
                (changed(("questions", 0, "choices", 0, "style"), "red"), "style must be one of"),
                (changed(("messages", 0, "who"), "robot"), "who must be one of"), (changed(("messages", 0, "at"), None), "at is missing")):
            with self.assertRaisesRegex(ValueError, told):
                clean_board(sent)

    def test_only_the_newest_messages_and_no_endless_texts(self) -> None:
        many = [{"id": f"m{n}", "who": "you", "text": "x" * 30_000, "at": n} for n in range(KEPT + 20)]
        made = clean_board(board(messages=many))["messages"]
        self.assertEqual((len(made), made[-1]["id"], len(made[0]["text"])), (KEPT, f"m{KEPT + 19}", 20_000))

    def test_words_and_what_a_reply_is_about(self) -> None:
        self.assertEqual(clean_words({"words": [{"word": " Acme  Labs ", "from": "you"}, {"word": "acme labs"}, {"word": "Opus"}]}),
                         [{"word": "Acme Labs", "from": "you"}, {"word": "Opus", "from": "manager"}])
        for wrong in (None, {}, {"words": "x"}, {"words": ["x"]}, {"words": [{"word": 5}]}, {"words": [{"word": "a", "from": "web"}]}):
            with self.assertRaises(ValueError):
                clean_words(wrong)
        self.assertEqual(clean_about({"text": "Hi", "task": "Timer", "mood": "happy", "message_id": "m2", "speed": 1}),
                         {"task": "Timer", "mood": "happy", "message_id": "m2"})
        with self.assertRaises(ValueError):
            clean_about({"mood": "listening"})  # listening is Voice Hub's own


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json"
        self.told: list[tuple] = []
        self.store = self.open()

    def open(self) -> AssistantStore:
        return AssistantStore(self.path, lambda event, **fields: self.told.append((event, fields)))

    def texts(self, store=None) -> list[str]:
        return [message["text"] for message in (store or self.store).board["messages"]]

    def test_everything_is_there_after_a_restart(self) -> None:
        self.store.set_board(board())
        self.store.add_message("you", "And one more", "typed", unheard=True)
        self.store.set_words({"words": [{"word": "Opus", "from": "manager"}]})
        again = self.open()
        self.assertEqual(again.board, self.store.board)
        self.assertEqual(again.words, [{"word": "Opus", "from": "manager"}])
        self.assertTrue(again.board["messages"][-1]["unheard"])

    def test_a_reply_the_owner_did_not_hear_keeps_its_mark_until_the_board_takes_it_away(self) -> None:
        said = {"id": "m5", "who": "manager", "text": "It is ready.", "at": now_ms()}
        self.store.add_message("manager", "It is ready.", message_id="m5")
        self.store.set_board(board(messages=[{**said, "unheard": True}]))
        self.assertTrue(self.store.board["messages"][0]["unheard"])
        self.assertTrue(self.open().board["messages"][0]["unheard"])  # also after a restart
        self.store.set_board(board(messages=[said]))
        self.assertNotIn("unheard", self.store.board["messages"][0])
        self.store.set_board(board(messages=[{**said, "unheard": "waiting"}]))  # only true counts, and it is no error
        self.assertNotIn("unheard", self.store.board["messages"][0])
        self.store.set_board(board(messages=[{**said, "unheard": True, "at": 1}]))
        self.store.set_board(board())
        self.assertEqual(self.texts(), ["Fix it"])  # one the program dropped does not stay for its mark

    def test_a_damaged_file_falls_back_to_the_copy_before_it_and_then_to_nothing(self) -> None:
        self.store.set_board(board())
        self.store.add_message("you", "newer")
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertLogs("assistant", "ERROR"):
            self.assertEqual(self.texts(self.open()), ["Fix it"])
            self.path.with_suffix(".bak").write_text("[]", encoding="utf-8")
            self.assertEqual(self.open().board["tasks"], [])

    def test_a_wrong_board_changes_nothing(self) -> None:
        self.store.set_board(board())
        with self.assertRaises(ValueError):
            self.store.set_board(board(mood="?"))
        self.assertEqual(self.store.board["name"], "Voice manager")

    def test_a_message_said_here_is_shown_once_when_the_board_brings_it(self) -> None:
        self.store.add_message("you", "Start  my timer.", "spoken")
        self.assertEqual(self.store.add_message("manager", "It runs.", message_id="m9"), "m9")
        now = now_ms()
        self.store.set_board(board(messages=[{"id": "m8", "who": "you", "text": "start my timer.", "at": now},
                                             {"id": "m9", "who": "manager", "text": "It runs.", "at": now}]))
        self.assertEqual([message["id"] for message in self.store.board["messages"]], ["m8", "m9"])
        self.store.add_message("manager", "It runs.", message_id="m9")  # spoken after the board came
        self.store.add_message("manager", "It runs.")  # by a program that sends no id
        self.assertEqual(len(self.store.board["messages"]), 2)

    def test_the_board_replaces_messages_but_not_one_said_just_now_or_never_heard(self) -> None:
        self.store.add_message("you", "just now")
        self.store.add_message("you", "nobody heard", unheard=True)
        self.store.add_message("you", "old")
        messages = self.store.board["messages"]
        messages[1]["at"] -= 3_600_000
        messages[2]["at"] -= 3_600_000
        self.store.set_board(board())
        self.assertEqual(self.texts(), ["Fix it", "nobody heard", "just now"])

    def test_words_the_owner_changed_stay_until_the_program_has_them(self) -> None:
        self.store.set_words({"words": [{"word": "Opus", "from": "manager"}, {"word": "Sonet", "from": "manager"}]})
        self.assertTrue(self.store.change_word("AcmeLabs", "add_word"))
        self.assertTrue(self.store.change_word("sonet", "remove_word"))
        self.assertFalse(self.store.change_word("opus", "add_word"))  # it is there
        self.assertFalse(self.store.change_word("  ", "add_word"))
        self.assertEqual([word["word"] for word in self.store.words], ["AcmeLabs", "Opus"])
        self.assertEqual(self.told, [("assistant.action", {"action": "add_word", "word": "AcmeLabs"}),
                                     ("assistant.action", {"action": "remove_word", "word": "sonet"})])
        store = self.open()  # the program was closed then, and Voice Hub was restarted since
        self.told.clear()
        store.set_words({"words": [{"word": "Opus", "from": "manager"}, {"word": "Sonet", "from": "manager"}]})
        self.assertEqual([word["word"] for word in store.words], ["AcmeLabs", "Opus"])
        self.assertEqual(len(self.told), 2)  # told again
        store.set_words({"words": [{"word": "Opus", "from": "manager"}, {"word": "Sonet", "from": "manager"}]})
        self.assertEqual(len(self.told), 2)  # but not over and over
        store.set_words({"words": [{"word": "AcmeLabs", "from": "you"}, {"word": "Opus", "from": "manager"}]})
        self.assertEqual(store.pending, {})


class ExpectedWordsTest(unittest.TestCase):
    def test_what_the_owner_typed_is_first_and_nothing_is_twice(self) -> None:
        self.assertEqual(expected("Hermes, opus", [{"word": "AcmeLabs"}, {"word": "Opus"}, {"word": "a, b"}], 300, 200),
                         "Hermes, opus, AcmeLabs, a b")
        self.assertEqual(expected("", [], 300, 200), "")

    def test_it_is_cut_to_what_a_model_takes(self) -> None:
        for words in ([{"word": f"Company{n}"} for n in range(300)], [{"word": f"شركة{n}"} for n in range(300)]):
            made = expected("AcmeLabs", words, MOST_LETTERS, MOST_PIECES)
            self.assertTrue(made.startswith("AcmeLabs, "))
            self.assertLessEqual(len(made), MOST_LETTERS)
            self.assertLessEqual(pieces(made), MOST_PIECES)
            self.assertGreater(made.count(","), 15)

    def test_they_reach_every_model_that_takes_words(self) -> None:
        words = [{"word": "AcmeLabs", "from": "you"}, {"word": "عربي", "from": "you"}]
        for name, about in SPEECH_MODELS.items():
            model = Transcriber.__new__(Transcriber)
            model._about, model.options, model.expected_words = about, {about.key: {"words": "Hermes"}}, words
            got = model.values().get("words")
            self.assertEqual(got, None if about.engine in ("sense-voice", "cohere") else "Hermes, AcmeLabs" if about.engine == "parakeet"
                             else "Hermes, AcmeLabs, عربي", name)

    def test_a_new_word_does_not_load_whisper_again(self) -> None:
        model = Transcriber.__new__(Transcriber)
        model._about, model.options, model._loaded = SPEECH_MODELS[WHISPER], {}, {}
        self.assertFalse(model.needs_reload({}, [{"word": "AcmeLabs"}]))
        self.assertEqual(model.values()["words"], "AcmeLabs")


class ApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = EventHub()
        self.store = AssistantStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json", self.hub.publish)
        self.enterContext(patch.object(speak_server, "voice_names", return_value=["One"]))
        self.voice = MagicMock(available=True, voice="One")
        self.voice.say.return_value = 1
        self.spoken: list = []
        self.server = speak_server.start(self.voice, 0, "key", self.hub, on_spoken=lambda text, about: self.spoken.append((text, about)),
                                         assistant=self.store)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, path: str, body, key: str = "key", **headers) -> tuple[int, dict]:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}", data=data, headers={"X-Voice-Key": key, **headers})
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                return answer.status, json.load(answer)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_board_and_words_are_taken(self) -> None:
        self.assertEqual(self.post("/assistant/board", BOARD), (200, {"ok": True}))
        self.assertEqual(self.store.board["name"], "Voice manager")
        self.assertEqual(self.post("/assistant/words", {"words": [{"word": "Opus", "from": "you"}]}), (200, {"ok": True}))
        self.assertEqual(self.store.words[0]["word"], "Opus")

    def test_a_board_larger_than_a_reply_may_be(self) -> None:
        big = board(messages=[{"id": f"m{n}", "who": "manager", "text": "word " * 800, "at": n} for n in range(100)])
        self.assertGreater(len(json.dumps(big)), speak_server.MAX_BODY)
        self.assertEqual(self.post("/assistant/board", big)[0], 200)

    def test_wrong_requests_are_refused_and_change_nothing(self) -> None:
        for path, body in (("/assistant/board", board(mood="?")), ("/assistant/board", b"{broken"), ("/assistant/board", b"\xff\xfe"),
                           ("/assistant/board", b"[]"), ("/assistant/board", b""), ("/assistant/words", {"words": 5})):
            status, answer = self.post(path, body)
            self.assertEqual(status, 400, body)
            self.assertIn("docs/api.md", answer["error"])
        self.assertEqual(self.post("/assistant/board", BOARD, key="wrong")[0], 401)
        self.assertEqual(self.post("/assistant/board", BOARD, Origin="http://page")[0], 403)
        self.assertEqual(self.post("/assistant/other", BOARD)[0], 404)
        self.assertEqual(self.store.board["tasks"], [])

    def test_a_reply_says_what_it_is_about(self) -> None:
        self.assertEqual(self.post("/speak", {"text": "Done.", "task": "Timer", "mood": "happy", "message_id": "m4"})[0], 200)
        about = {"task": "Timer", "mood": "happy", "message_id": "m4"}
        self.assertEqual(self.voice.say.call_args.kwargs["about"], about)
        self.assertEqual(self.spoken, [("Done.", about)])
        self.assertEqual(self.post("/speak", {"text": "Done."})[0], 200)  # as before
        self.assertEqual(self.post("/speak", {"text": "Done.", "mood": "listening"})[0], 400)
        self.assertEqual(self.voice.say.call_count, 2)

    def test_the_app_hears_when_a_program_comes_and_goes(self) -> None:
        counts: list[int] = []
        self.hub.on_listeners = counts.append
        listener = self.hub.subscribe()
        self.store.change_word("Opus", "add_word")
        self.assertEqual({key: value for key, value in listener.get(timeout=1).items() if key != "time"},
                         {"event": "assistant.action", "action": "add_word", "word": "Opus"})
        self.hub.unsubscribe(listener)
        self.assertEqual(counts, [1, 0])


class VoiceLevelTest(unittest.TestCase):
    def test_the_level_follows_the_voice_also_when_it_plays_silently(self) -> None:
        import numpy as np
        levels, told = [], []
        output = MagicMock(latency=0)
        with patch.object(speaker.sd, "OutputStream", return_value=output), patch.object(speaker, "installed", return_value=True), \
                patch.object(speaker.Speaker, "_make_one", autospec=True,
                             side_effect=lambda s, text, voice, speed: (np.concatenate([np.full(4800, 0.3), np.full(4800, 0.02)]).astype("f4"), 24000)):
            voice = speaker.Speaker()
            voice.muted = True
            voice.chain = []
            output.write.side_effect = lambda samples: levels.append(voice.level)
            voice.on_talking = lambda talking: told.append((talking, voice.about))
            voice.say("Hello.", voice="One", about={"task": "Timer"})
            for _ in range(100):
                if len(told) == 2:
                    break
                time.sleep(0.02)
            voice.close()
        self.assertGreater(min(levels[:2]), 0.9)
        self.assertLess(max(levels[2:]), 0.2)
        self.assertEqual((told[0], voice.level), ((True, {"task": "Timer"}), 0.0))


if __name__ == "__main__":
    unittest.main()
