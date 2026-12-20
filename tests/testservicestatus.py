"""The online services' status: up, held back by a limit, or down, and how it is told."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np

import groq
import service_status
import speaker
from service_status import VOICE, SPEECH, ServiceStatus


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class ServiceStatusTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.status = ServiceStatus(now=self.clock)
        self.changes: list[str] = []
        self.status.subscribe(self.changes.append)

    def test_nothing_is_known_at_first(self) -> None:
        self.assertEqual(self.status.get(VOICE).state, "unknown")
        self.assertIn("not checked", self.status.tooltip(VOICE))

    def test_a_used_up_limit_is_amber_and_says_when_it_comes_back(self) -> None:
        self.status.report(VOICE, groq.GroqLimit("Groq answered 429: tokens per day used up", 28 * 60))
        found = self.status.get(VOICE)
        self.assertEqual(found.state, "limited")
        self.assertEqual(found.until, self.clock.now + 28 * 60)
        tip = self.status.tooltip(VOICE)
        self.assertIn("limit", tip.lower())
        self.assertIn("in 28 min", tip)
        self.assertEqual(self.changes, [VOICE])

    def test_a_limit_past_its_time_asks_for_a_check(self) -> None:
        self.status.report(VOICE, groq.GroqLimit("Groq answered 429", 60))
        self.clock.now += 120
        self.assertIn("should be back", self.status.tooltip(VOICE).lower())

    def test_any_other_failure_is_red_with_the_reason(self) -> None:
        self.status.report(SPEECH, groq.GroqError("could not reach Groq: timed out"))
        self.assertEqual(self.status.get(SPEECH).state, "down")
        self.assertIn("could not reach Groq", self.status.tooltip(SPEECH))

    def test_a_success_turns_it_green_again(self) -> None:
        self.status.report(VOICE, groq.GroqLimit("Groq answered 429", 60))
        self.status.report(VOICE, None)
        self.assertEqual(self.status.get(VOICE).state, "up")
        self.assertEqual(self.changes, [VOICE, VOICE])

    def test_the_same_news_twice_is_told_once(self) -> None:
        self.status.report(VOICE, None)
        self.status.report(VOICE, None)
        self.assertEqual(self.changes, [VOICE])

    def test_what_is_in_use_is_told_when_it_changes(self) -> None:
        self.status.set_in_use("voice", "Kokoro: Michael (American, male)")
        self.status.set_in_use("voice", "Kokoro: Michael (American, male)")
        self.assertEqual(self.status.in_use("voice"), "Kokoro: Michael (American, male)")
        self.assertEqual(self.changes, [service_status.IN_USE])

    def test_checking_is_shown_while_a_check_runs(self) -> None:
        self.status.checking(SPEECH)
        self.assertEqual(self.status.get(SPEECH).state, "checking")


class GroqReportsTest(unittest.TestCase):
    """Every real request to Groq tells the status, whoever made it."""

    def setUp(self) -> None:
        self.told: list[tuple[str, object]] = []
        self.enterContext(patch.object(groq, "report", lambda service, error: self.told.append((service, error))))

    def test_a_refused_voice_request_is_told_and_still_raised(self) -> None:
        limit = groq.GroqLimit("Groq answered 429", 60)
        with patch.object(groq, "_send", side_effect=limit), self.assertRaises(groq.GroqLimit):
            groq.speak("Hello.", "Groq (English)", "Austin (male)")
        self.assertEqual(self.told, [(VOICE, limit)])

    def test_a_transcription_that_works_is_told(self) -> None:
        with patch.object(groq, "_send", return_value=b'{"text": "hello"}'):
            self.assertEqual(groq.transcribe(np.zeros(1600, np.float32), 16000, "whisper-large-v3-turbo"), "hello")
        self.assertEqual(self.told, [(SPEECH, None)])


class CheckTest(unittest.TestCase):
    def test_no_key_is_down_without_asking_groq(self) -> None:
        status = ServiceStatus()
        with patch.object(groq, "has_key", return_value=False), patch.object(groq, "_send") as sent:
            service_status.check(status, VOICE)
        sent.assert_not_called()
        self.assertEqual(status.get(VOICE).state, "down")
        self.assertIn("key", status.tooltip(VOICE))

    def test_a_voice_check_makes_one_tiny_request(self) -> None:
        status = ServiceStatus()
        with patch.object(groq, "has_key", return_value=True), \
                patch.object(groq, "speak", return_value=(np.zeros(10, np.float32), 24000)) as spoke:
            service_status.check(status, VOICE)
        self.assertEqual(spoke.call_count, 1)
        self.assertLessEqual(len(spoke.call_args.args[0]), 5)

    def test_a_working_voice_ends_the_speakers_hold_on_groq(self) -> None:
        voice = speaker.Speaker()
        self.addCleanup(voice.close)
        voice._groq_until = speaker.time.monotonic() + 600
        voice.groq_works()
        self.assertEqual(voice._voice_for("Groq (English): Austin (male)"), "Groq (English): Austin (male)")


if __name__ == "__main__":
    unittest.main()
