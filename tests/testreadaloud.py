"""Reading a plan or a report aloud: what is said of a text, the mark that follows, and who can start and stop it."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import read_aloud  # noqa: E402
import reviews  # noqa: E402
import speaker  # noqa: E402
import waiting  # noqa: E402
from assistant_board import AssistantStore  # noqa: E402
from assistant_window import Assistant  # noqa: E402
from plan_text import Reading  # noqa: E402
from read_aloud import AHEAD, ENDED, FAILED, OFF, PAUSED, READING, ReadAloud, Script, clean, for_the_ear, section_named  # noqa: E402
from review_window import LIST, LOOKS, ONE, REPORT, ReviewWindow  # noqa: E402
from reviews import ReviewStore  # noqa: E402
from settings import Settings  # noqa: E402

qt = QApplication.instance() or QApplication([])
P = 0x50


class ForTheEarTest(unittest.TestCase):
    """What another program sends to be spoken at once."""

    def test_a_plain_text_is_not_touched(self) -> None:
        text = "The timer is running, 2 - 1 = 1.\nSee H:\\apps at 23:32: 53% * 2 | done."
        with patch.object(read_aloud, "Reading", side_effect=AssertionError):
            self.assertIs(for_the_ear(text), text)

    def test_markdown_is_said_without_its_signs(self) -> None:
        self.assertEqual(for_the_ear("Faster.\n\n| Effort | **Red** | Blue |\n|---|---|---|\n| **Low** | 2.6 min | 4.4 min |"),
                         "Faster. Low, Red 2.6 min, Blue 4.4 min.")
        self.assertEqual(for_the_ear("1. **First thing:** done\n2. See [the plan](https://example.com/a) in `tools/restart.py`."),
                         "1, First thing: done. 2, See the plan in.")
FILL = "\n\n".join(f"Photo {number} is copied. Then it gets three sizes." for number in range(1, 25))
DOCUMENT = f"""# The photos

The page loads **eleven** photos. See [the guide](https://example.com/a?b=1).

{FILL}

## 1. Costs

It costs five euros. Not more.

### Inside

Paid once a year.

## Steps

{FILL}

## التكلفة

السعر خمسة جنيه. ده أقل من دلوقتي.
"""


def sentences(document: str) -> list[str]:
    script, made = Script(Reading({"document": document})), []
    at = script.first()
    while at is not None:
        made.append(script.piece(at).words)
        at = script.after(at)
    return made


class WordsTest(unittest.TestCase):
    def test_links_ids_paths_and_code_are_not_said(self) -> None:
        self.assertEqual(clean("See https://example.com/a?b=1 for r-907b8f78 (c:\\apps\\x.txt)."), "See for.")
        said = sentences("Read [the guide](https://example.com/x) and `review_window.py`, then press `Approve`, not `x = f(1)`.\n\n```python\nprint(1)\nx = 2\n```\n\nDone")
        self.assertEqual(said, ["Read the guide and review window, then press Approve, not.", "Here is some code.", "Done."])

    def test_a_table_and_a_list_are_short_sentences(self) -> None:
        said = sentences("| Size | Price | Good |\n|---|---|---|\n| Small | 2 € | ✓ |\n| Large | | ✗ |\n\n1. Copy it\n2. Send it. Then stop\n\n- [ ] Read\n")
        self.assertEqual(said, ["Small, Price 2 €, Good yes.", "Large, Good no.", "1, Copy it.", "2, Send it.", "Then stop.", "Read."])

    def test_arabic_gets_arabic_words_for_the_signs(self) -> None:
        self.assertEqual(sentences("| الصفحة | الوقت |\n|---|---|\n| الرئيسية | ✅ |\n\nالسعر → أقل. تمام؟"), ["الرئيسية، الوقت أيوه.", "السعر، أقل.", "تمام؟"])

    def test_every_sentence_knows_its_place(self) -> None:
        reading = Reading({"document": "One. Two things.\n\n- three"})
        script = Script(reading)
        at, found = script.first(), []
        while at is not None:
            found.append([reading.text[start:end] for start, end in script.piece(at).spans])
            at = script.after(at)
        self.assertEqual(found, [["One."], ["Two things."], ["three"]])

    def test_a_heading_is_found_when_it_is_said_a_little_differently(self) -> None:
        sections = Script(Reading({"document": DOCUMENT})).sections
        self.assertEqual([section_named(sections, name) for name in ("costs", "1. Costs", "step", "التكلفة", "the weather", "")], [1, 1, 3, 4, None, None])

    def test_a_long_text_begins_at_once(self) -> None:
        reading = Reading({"document": "\n\n".join([DOCUMENT] * 20)})
        script = Script(reading)
        script.piece(script.first(len(reading.text) // 2))
        self.assertLessEqual(len(script._made), 2)  # only the part where the voice is


class Voice:
    """Plays what it gets, one sentence for each `play`."""

    def __init__(self, reader: ReadAloud) -> None:
        self.reader, self.queue, self.stops, self.replying = reader, [], 0, False
        reader.say, reader.hush, reader.others = lambda words, about: self.queue.append((words, about)), self._stop, lambda: self.replying

    def _stop(self) -> None:
        self.queue.clear()
        self.stops += 1

    def begin(self) -> str:
        self.reader.placed(self.queue[0][1])
        return self.queue[0][0]

    def end(self, status: str = "completed") -> None:
        self.reader.done(self.queue.pop(0)[1], status)

    def play(self, most: int = 1000) -> list[str]:
        made = []
        while self.queue and len(made) < most:
            made.append(self.begin())
            self.end()
        return made


class ReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.reader = ReadAloud()
        self.voice = Voice(self.reader)
        self.states: list = []
        self.reader.on_state = lambda state: self.states.append(state and state["state"])
        self.reader.load({"id": "r", "version": 1, "document": DOCUMENT})

    def test_it_reads_to_the_end_a_few_sentences_ahead(self) -> None:
        self.reader.start()
        self.assertEqual(len(self.voice.queue), AHEAD)
        most = 0
        while self.voice.queue:
            most = max(most, len(self.voice.queue))
            self.voice.begin(), self.voice.end()
        self.assertEqual((most, self.reader.state, self.reader.can_go_on), (AHEAD, ENDED, False))

    def test_from_a_heading_and_only_one_section(self) -> None:
        self.reader.start(1, only=True)
        self.assertEqual(self.voice.play(), ["1, Costs.", "It costs five euros.", "Not more.", "Inside.", "Paid once a year."])
        self.assertEqual((self.reader.state, self.reader.heading, self.reader.can_go_on), (ENDED, "1. Costs", True))
        self.reader.again()
        self.assertEqual(len(self.voice.play()), 5)
        self.reader.go_on()
        self.assertEqual(self.voice.play()[:2], ["Steps.", "Photo 1 is copied."])
        self.assertFalse(self.reader.can_go_on)

    def test_a_pause_goes_on_with_the_same_sentence(self) -> None:
        self.reader.start(1)
        self.voice.play(1)
        said = self.voice.begin()
        self.reader.pause()
        self.assertEqual((self.reader.state, self.voice.queue), (PAUSED, []))
        self.reader.go_on()
        self.assertEqual(self.voice.begin(), said)

    def test_the_owner_who_speaks_pauses_it_and_old_sentences_do_not_count(self) -> None:
        self.reader.start(1)
        old = self.voice.queue[0][1]
        self.voice.queue.clear()
        self.reader.stopped()
        self.reader.done(old, "interrupted")
        self.assertEqual((self.reader.state, self.voice.queue), (PAUSED, []))
        self.reader.go_on()
        self.reader.done(old, "completed")
        self.assertEqual((self.reader.state, len(self.voice.queue)), (READING, AHEAD))

    def test_a_reply_comes_in_between_and_is_not_cut_off(self) -> None:
        self.voice.replying = True
        stops = self.voice.stops
        self.reader.start(1, wait=True)
        self.assertEqual((self.voice.stops, self.voice.queue), (stops, []))
        self.voice.replying = False
        with patch.object(self.reader._soon, "start", self.reader._feed):
            self.reader.done({"message_id": "m"}, "completed")
        self.assertEqual(self.voice.begin(), "1, Costs.")

    def test_a_voice_that_does_not_work_says_so(self) -> None:
        self.reader.start()
        for _ in range(read_aloud.MOST_FAILED):
            self.voice.end("failed")
        self.assertEqual(self.reader.state, FAILED)
        self.reader.go_on()
        self.assertEqual(self.reader.state, READING)

    def test_programs_hear_of_every_state(self) -> None:
        self.reader.start(1, only=True)
        self.voice.play()
        self.reader.close()
        self.assertEqual((self.states[0], self.states[-2:]), (READING, [ENDED, None]))


class WindowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.events: list = []
        self.store = ReviewStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.json", lambda event, **fields: self.events.append((event, fields)))
        self.window = ReviewWindow(self.store, LIST)
        self.store.on_change = lambda _what, key: self.window.refresh_from_store(key)
        self.reader = self.window.reader
        self.voice = Voice(self.reader)
        self.id = self.store.add({"from": {"name": "Claude Code"}, "title": "Photos", "document": DOCUMENT, "plan": True, "items": [{"id": "a", "text": "Is it right?"}]})["id"]
        self.other = self.store.add({"from": {"name": "Codex"}, "title": "Other", "items": [{"id": "a", "text": "One?"}]})["id"]
        self.window.open(self.id, keyboard=True)
        self.addCleanup(self.window.hide)
        qt.processEvents()

    def press(self, native: int = P) -> None:
        to = self.window.focusWidget() or self.window
        QApplication.sendEvent(to, QKeyEvent(QEvent.KeyPress, Qt.Key_P, Qt.NoModifier, 0, native, 0, "p"))
        qt.processEvents()

    @property
    def bar(self):
        return self.window.plan.area().verticalScrollBar()

    def test_the_key_reads_pauses_and_goes_on_in_each_look(self) -> None:
        for look in LOOKS:
            self.window.set_look(look)
            qt.processEvents()
            self.assertTrue(self.window.reading.isHidden())
            self.press()
            self.assertEqual((self.reader.state, self.window.reading.words.words, self.window.listen.text()), (READING, "Reading: The photos", "Pause"), look)
            self.press()
            self.assertEqual((self.reader.state, self.window.reading.words.words), (PAUSED, "Paused: The photos"))
            self.press()
            self.assertEqual(self.reader.state, READING)
            self.window.reading.stop.click()
            self.assertEqual((self.reader.state, self.window.plan.spoken, self.window.reading.isHidden()), (OFF, (), True))

    def test_the_text_follows_until_the_owner_scrolls_away(self) -> None:
        for look in LOOKS:
            self.window.set_look(look)
            qt.processEvents()
            self.window.read_aloud()
            for _ in range(20):
                self.voice.begin(), self.voice.end()
                self.voice.begin()
                self.assertTrue(self.window._mark_seen(), look)
            self.assertGreater(self.bar.value(), 0)
            self.assertTrue(self.window.reading.show_place.isHidden())
            self.bar.setValue(self.bar.maximum())
            for _ in range(4):
                self.voice.end(), self.voice.begin()
            self.assertEqual((self.bar.value(), self.window.reading.show_place.isHidden()), (self.bar.maximum(), False), look)
            self.window.reading.show_place.click()
            self.assertTrue(self.window._mark_seen())
            self.assertTrue(self.window.reading.show_place.isHidden())
            self.voice.end(), self.voice.begin()
            self.assertTrue(self.window._mark_seen())
            self.reader.close()

    def test_a_button_at_a_heading_reads_only_that_section(self) -> None:
        plan = self.window.plan
        plan.go_to(plan.heads[1])
        qt.processEvents()
        at = plan._button_at(plan.heads[1]).center()
        for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            QApplication.sendEvent(plan, QMouseEvent(kind, QPointF(at), plan.mapToGlobal(QPointF(at)), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(len(self.voice.play()), 5)
        bar = self.window.reading
        self.assertEqual((bar.words.words, bar.main.text(), bar.main.isHidden()), ("End of “1. Costs”", "Go on", False))
        bar.again.click()
        self.assertEqual(self.voice.begin(), "1, Costs.")
        self.voice.play()
        bar.main.click()
        self.assertEqual(self.voice.begin(), "Steps.")

    def test_notes_and_answers_stay_usable_and_the_text_stands_still_while_they_write(self) -> None:
        self.window.read_aloud()
        self.voice.begin()
        start = self.window.plan.reading.text.index("eleven")
        self.window.plan.added.emit(reviews.COMMENT, start, start + 6)
        qt.processEvents()
        self.assertIsNotNone(self.window.plan.card)
        at = self.bar.value()
        self.voice.play(20)
        self.assertEqual((self.bar.value(), self.reader.state), (at, READING))
        self.window._answered(self.store.get(self.id)["items"][0], "yes", False)
        self.assertEqual((self.reader.state, self.store.get(self.id)["answers"]["a"]["answer"]), (READING, "yes"))
        self.window._program_at = 0
        self.window.send()
        self.assertEqual((self.store.get(self.id)["state"], self.reader.state), (reviews.SENT, READING))

    def test_the_mark_stays_with_another_look_and_size(self) -> None:
        self.window.read_aloud()
        self.voice.play(5)
        spans = self.reader.piece.spans
        for look in LOOKS:
            for full in (True, False):
                self.window.set_look(look)
                self.window.set_full(full)
                self.assertEqual((self.window.plan.spoken, self.window.reading.isHidden()), (spans, False), look)

    def test_another_page_of_one_at_a_time_offers_the_way_back(self) -> None:
        self.window.set_look(ONE)
        self.window.read_aloud()
        self.window.go_to("a")
        self.voice.play(3)
        self.assertEqual((self.window.now_item, self.window.reading.show_place.isHidden()), ("a", False))
        self.window.reading.show_place.click()
        self.assertEqual((self.window.now_item, self.window._mark_seen()), (REPORT, True))

    def test_it_ends_with_another_request_a_new_version_and_a_closed_window(self) -> None:
        def another() -> None:
            self.window.open_request(self.other)

        def version() -> None:
            self.store.change(self.id, {"from": {"name": "Claude Code"}, "title": "Photos", "document": DOCUMENT + "\nMore.", "plan": True, "items": [{"id": "a", "text": "Is it right?"}]})

        for ends in (another, version, self.window.hide):
            self.window.open(self.id)
            self.window.read_aloud()
            self.assertEqual(self.reader.state, READING)
            ends()
            self.assertEqual((self.reader.state, self.voice.queue), (OFF, []), ends)
        self.window.open(self.other)
        self.assertTrue(self.window.listen.isHidden())  # nothing to read
        self.press()
        self.assertEqual(self.reader.state, OFF)


class ProgramTest(unittest.TestCase):
    """POST and DELETE /reviews/{id}/read-aloud."""

    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings, self.events = Settings(folder / "settings.json"), []
        assistant = Assistant(AssistantStore(folder / "assistant.json"))
        self.enterContext(patch.object(waiting.seen, "idle_seconds", lambda: 0.0))
        self.waiting = waiting.Waiting(folder, assistant, lambda event, **fields: self.events.append((event, fields)), settings.get, settings.set, lambda work: work())
        self.voice = Voice(self.waiting.reader)
        self.addCleanup(assistant.close)
        self.addCleanup(self.waiting.close)
        self.id = self.call("POST", "/reviews", {"from": {"name": "Claude Code"}, "title": "Photos", "document": DOCUMENT, "plan": True})[1]["id"]

    def call(self, method: str, path: str, body=None) -> tuple[int, dict]:
        return reviews.handle(self.waiting.reviews, method, path, body)

    def test_a_program_starts_it_at_a_heading_and_stops_it(self) -> None:
        status, told = self.call("POST", f"/reviews/{self.id}/read-aloud", {"heading": "costs"})
        self.assertEqual((status, told["reading"]["state"], told["reading"]["heading"]), (200, READING, "1. Costs"))
        self.assertTrue(self.waiting.window.isVisible())
        self.assertEqual(self.voice.begin(), "1, Costs.")
        self.voice.end()
        self.voice.begin()
        self.assertEqual(self.call("GET", f"/reviews/{self.id}")[1]["reading"], {"state": READING, "heading": "1. Costs", "sentence": "It costs five euros."})
        self.assertEqual(self.call("GET", "/reviews")[1]["requests"][0]["reading"]["state"], READING)
        status, told = self.call("DELETE", f"/reviews/{self.id}/read-aloud")
        self.assertEqual((status, "reading" in told, self.waiting.reviews.reading), (200, False, None))
        self.assertEqual([(fields["state"], fields.get("heading")) for event, fields in self.events if event == "review.reading"], [(READING, "1. Costs"), ("off", None)])

    def test_it_goes_on_after_the_owner_spoke(self) -> None:
        self.call("POST", f"/reviews/{self.id}/read-aloud", {"heading": "Costs"})
        self.voice.play(1)
        said = self.voice.begin()
        self.waiting.reader.stopped()
        self.assertEqual(self.call("GET", f"/reviews/{self.id}")[1]["reading"]["state"], PAUSED)
        self.assertEqual(self.call("POST", f"/reviews/{self.id}/read-aloud", {"go_on": True})[1]["reading"]["state"], READING)
        self.assertEqual(self.voice.begin(), said)

    def test_what_cannot_be_read_is_said(self) -> None:
        status, body = self.call("POST", f"/reviews/{self.id}/read-aloud", {"heading": "The weather"})
        self.assertEqual(status, 400)
        self.assertIn("1. Costs; Inside; Steps", body["error"])
        points = self.call("POST", "/reviews", {"from": {"name": "Codex"}, "title": "Points", "items": [{"id": "a", "text": "One?"}]})[1]["id"]
        for path, sent, wanted in ((points, {}, 400), (self.id, {"section_only": True}, 400), (self.id, {"go_on": "yes"}, 400), ("r-none", {}, 404)):
            self.assertEqual(self.call("POST", f"/reviews/{path}/read-aloud", sent)[0], wanted)
        self.assertIsNone(self.call("GET", f"/reviews/{self.id}/read-aloud"))
        self.assertEqual(self.waiting.reader.state, OFF)

    def test_an_open_window_keeps_its_place_and_what_is_typed(self) -> None:
        self.waiting.open_window(self.id)
        window = self.waiting.window
        plan = window.plan
        window.strip.box.setFocus()
        window.strip.box.insertPlainText("Shorter")
        self.call("POST", f"/reviews/{self.id}/read-aloud", {})
        self.assertIs(window.plan, plan)
        self.assertEqual(window.strip.box.toPlainText(), "Shorter")


class SpeakerTest(unittest.TestCase):
    """The speaker tells when a text is through, and that it was stopped."""

    def setUp(self) -> None:
        with patch.object(speaker.threading, "Thread"):
            self.speaker = speaker.Speaker(Mock())
        self.speaker.voice = "Kokoro: Bella (American, female)"

    def test_a_stop_is_told_and_a_quiet_one_is_not(self) -> None:
        told = self.speaker.on_stopped = Mock()
        self.speaker.stop(tell=False)
        told.assert_not_called()
        self.speaker.say("At once.", interrupt=True)
        told.assert_called_once()

    def test_a_reading_is_no_reply(self) -> None:
        self.speaker.say("A sentence.", about={"voice_only": True, "reading": 1}, aloud=True)
        self.assertEqual((self.speaker.busy, self.speaker.replying, self.speaker.coming), (True, False, False))
        self.speaker.say("A reply.")
        self.assertEqual((self.speaker.replying, self.speaker.coming), (True, True))

    def test_a_text_that_is_through_is_told(self) -> None:
        done = self.speaker.on_done = Mock()
        self.speaker.say("One.", about={"reading": 3})
        speech = self.speaker._sounds.get_nowait()
        speech.audio.put(None)
        self.speaker._play_speech(speech)
        done.assert_called_once_with({"reading": 3}, "completed")


if __name__ == "__main__":
    unittest.main()
