"""Exercise the HTTP speaking API with controlled synthesis and audio output."""
from __future__ import annotations

import json
import queue
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import numpy as np

import speak_server
import speaker
from events import EventHub


DEFAULT = "Kokoro: Default"
OTHER = "Windows: Other"


class AudioOutput:
    def __init__(self):
        self.writing = threading.Event()
        self.allow_write = threading.Event()
        self.allow_write.set()
        self.draining = threading.Event()
        self.allow_drain = threading.Event()
        self.allow_drain.set()
        self.aborted = False
        self.opened = 0
        self.latency = 0.0

    def start(self):
        self.opened += 1
        pass

    def write(self, _samples):
        self.writing.set()
        if not self.allow_write.wait(3):
            raise TimeoutError("test did not release audio output")

    def stop(self):
        self.draining.set()
        if not self.allow_drain.wait(3):
            raise TimeoutError("test did not release audio drain")

    def abort(self):
        self.aborted = True

    def close(self):
        pass


class SpeakingTest(unittest.TestCase):
    def setUp(self):
        self.hub = EventHub()
        self.events = self.hub.subscribe()
        self.synthesized = queue.Queue()
        self.enterContext(patch.object(speaker, "voice_names", return_value=[DEFAULT, OTHER]))
        self.enterContext(patch.object(speak_server, "voice_names", return_value=[DEFAULT, OTHER]))
        self.output = AudioOutput()
        self.enterContext(patch.object(speaker.sd, "OutputStream", return_value=self.output))
        self.enterContext(patch.object(speaker.Speaker, "_make_one", autospec=True, side_effect=self.make_sound))
        self.enterContext(patch.object(speaker, "installed", return_value=True))
        self.voice = speaker.Speaker(self.hub)
        self.voice.voice = DEFAULT
        self.voice.chain = []  # these tests are about one voice; the fallback chain has its own
        self.voice.speed = 0.85
        self.server = speak_server.start(self.voice, 0, "test-key", self.hub)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.voice.close)
        self.addCleanup(self.output.allow_write.set)
        self.addCleanup(self.output.allow_drain.set)

    def make_sound(self, _speaker, sentence, voice, speed):
        self.synthesized.put((sentence, voice, speed))
        return np.ones(3000, dtype=np.float32), 24000

    def post(self, path, body):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"X-Voice-Key": "test-key", "Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_voice_and_speed_overrides_apply_only_to_that_request(self):
        self.assertEqual(self.post("/speak", {"text": "First.", "voice": OTHER, "speed": 1.2})[0], 200)
        self.assertEqual(self.post("/speak", {"text": "Second."})[0], 200)
        self.assertEqual(self.synthesized.get(timeout=2), ("First.", OTHER, 1.2))
        self.assertEqual(self.synthesized.get(timeout=2), ("Second.", DEFAULT, 0.85))

    def test_spoken_text_goes_to_the_chat_window_but_a_refused_request_does_not(self):
        spoken = []
        self.server.shutdown()
        self.server.server_close()
        self.server = speak_server.start(self.voice, 0, "test-key", self.hub, on_spoken=lambda text, about: spoken.append(text))
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.assertEqual(self.post("/speak", {"text": "Your timer is running."})[0], 200)
        self.assertEqual(self.post("/speak", {"text": "Hello.", "voice": "Missing"})[0], 400)
        self.assertEqual(spoken, ["Your timer is running."])

    def test_voice_off_plays_silence_and_voice_on_is_heard_at_once(self):
        written = []
        self.output.write = lambda samples: (written.append(float(np.abs(samples).max())), AudioOutput.write(self.output, samples))
        self.voice.muted = True
        self.output.allow_write.clear()
        self.assertEqual(self.post("/speak", {"text": "Hello."})[0], 200)
        self.assertTrue(self.output.writing.wait(2))  # the first piece is playing, at volume 0
        self.voice.muted = False  # switched back on in the middle of the sentence
        self.output.allow_write.set()
        self.assertTrue(self.output.draining.wait(speaker.LINGER_SECONDS + 2))
        self.assertEqual(written[0], 0.0)
        self.assertGreater(written[-1], 0.0)
        events = [self.events.get(timeout=2)["event"] for _ in range(2)]
        self.assertEqual(events, ["speaking.started", "speaking.finished"])  # playback still ran as usual

    def test_voice_off_keeps_the_chosen_loudness_for_later(self):
        self.voice.loudness = 2.0
        self.voice.muted = True
        self.voice.muted = False
        self.assertEqual(self.voice.loudness, 2.0)

    def test_unknown_voice_is_rejected(self):
        status, response = self.post("/speak", {"text": "Hello.", "voice": "Missing"})
        self.assertEqual(status, 400)
        self.assertIn("Unknown voice", response["error"])
        self.assertIn("GET /voices", response["error"])

    def test_unusable_speed_is_rejected(self):
        for speed in (0, -1, "NaN", "Infinity", True):
            with self.subTest(speed=speed):
                status, response = self.post("/speak", {"text": "Hello.", "speed": speed})
                self.assertEqual(status, 400)
                self.assertIn("speed", response["error"])

    def test_started_and_completed_wrap_the_whole_request_and_the_sound_still_held(self):
        self.output.latency = 0.4  # the speaker still holds this much sound after the last write
        status, response = self.post("/speak", {"text": "First. Second."})
        self.assertEqual(status, 200)
        self.assertEqual(response["sentences"], 2)
        started = self.events.get(timeout=2)
        self.assertEqual(started["event"], "speaking.started")
        self.assertEqual(started["speech_id"], response["speech_id"])
        self.assertEqual(self.synthesized.get(timeout=2)[0], "First.")
        self.assertEqual(self.synthesized.get(timeout=2)[0], "Second.")
        ended = self.events.get(timeout=2)
        self.assertEqual((ended["event"], ended["speech_id"], ended["status"]),
                         ("speaking.finished", response["speech_id"], "completed"))
        self.assertTrue(self.output.draining.wait(speaker.LINGER_SECONDS + 2), "the speaker was never closed")

    def test_replies_close_together_play_on_one_open_speaker(self):
        self.output.allow_write.clear()
        self.voice.say("One.")
        self.assertTrue(self.output.writing.wait(2))
        self.voice.say("Two.")
        self.output.allow_write.set()
        events = [self.events.get(timeout=2) for _ in range(4)]
        self.assertEqual([event["event"] for event in events],
                         ["speaking.started", "speaking.finished", "speaking.started", "speaking.finished"])
        self.assertEqual(self.output.opened, 1)
        self.assertFalse(self.output.draining.is_set(), "the speaker was closed between the replies")
        self.assertTrue(self.output.draining.wait(speaker.LINGER_SECONDS + 2))

    def test_a_reply_after_the_speaker_closed_opens_it_again(self):
        with patch.object(speaker, "LINGER_SECONDS", 0.1):
            self.voice.say("One.")
            self.assertTrue(self.output.draining.wait(2))
            self.output.draining.clear()
            self.voice.say("Two.")
            self.assertTrue(self.output.draining.wait(2))
        self.assertEqual(self.output.opened, 2)

    def test_a_groq_voice_is_asked_for_joined_sentences(self):
        text = "On it. " + " ".join(f"This is sentence number {n} of the reply." for n in range(1, 9))
        self.voice.say(text, voice="Groq (English): Autumn (female)")
        made = [self.synthesized.get(timeout=2)[0] for _ in range(3)]
        self.assertEqual(" ".join(made), " ".join(speaker.split_sentences(text)))
        self.assertTrue(self.synthesized.empty())
        self.assertTrue(all(len(piece) <= speaker.groq.MOST_LETTERS for piece in made))

    def test_other_voices_are_still_made_a_sentence_at_a_time(self):
        self.voice.say("One. Two. Three.")
        self.assertEqual([self.synthesized.get(timeout=2)[0] for _ in range(3)], ["One.", "Two.", "Three."])

    def test_stop_reports_interruption_and_drops_waiting_speech(self):
        self.output.allow_write.clear()
        _, current = self.post("/speak", {"text": "Playing."})
        self.assertTrue(self.output.writing.wait(2))
        self.assertFalse(self.events.empty(), "no event when audio output started")
        started = self.events.get(timeout=2)
        self.assertEqual(started["event"], "speaking.started")
        _, waiting = self.post("/speak", {"text": "Waiting."})
        self.assertEqual(self.post("/stop", {})[0], 200)
        self.output.allow_write.set()
        ended = self.events.get(timeout=2)
        self.assertEqual((ended["event"], ended["speech_id"], ended["status"]),
                         ("speaking.finished", current["speech_id"], "interrupted"))
        self.assertNotEqual(ended["speech_id"], waiting["speech_id"])
        self.assertTrue(self.output.aborted)
        _, later = self.post("/speak", {"text": "Later."})
        self.assertEqual(self.events.get(timeout=2)["speech_id"], later["speech_id"])
        self.assertEqual(self.events.get(timeout=2)["status"], "completed")

    def test_a_device_change_closes_the_old_speaker_before_the_reload(self):
        first, second = AudioOutput(), AudioOutput()
        first.allow_write.clear()
        closed = []
        first.close = lambda: closed.append("first")
        with patch.object(speaker.sd, "OutputStream", side_effect=[first, second]):
            self.voice.say("One.")
            self.assertTrue(first.writing.wait(2))
            mover = threading.Thread(target=lambda: self.voice.swap_output(lambda: closed.append("reload")))
            mover.start()
            first.allow_write.set()  # the write in progress ends, then the swap gets its turn
            mover.join(3)
            self.assertEqual(closed, ["first", "reload"])
            self.voice.say("Two.", interrupt=True)
            self.assertTrue(second.writing.wait(2))  # speech after the change uses the new speaker

    def test_a_speaker_that_fails_is_replaced_and_speech_goes_on(self):
        broken, working = AudioOutput(), AudioOutput()
        broken.write = lambda _samples: (_ for _ in ()).throw(OSError("device gone"))
        with patch.object(speaker.sd, "OutputStream", side_effect=[broken, working]), patch.object(speaker.time, "sleep"):
            self.voice.say("One.")
            self.assertTrue(working.draining.wait(2))
        self.assertTrue(broken.aborted)


AUSTIN = "Groq (English): Austin (male)"


MICHAEL = speaker.KOKORO + "Michael (American, male)"
THIRD = "Windows: David (en-US)"


class FallbackChainTest(unittest.TestCase):
    def setUp(self):
        self.voice = speaker.Speaker()
        self.addCleanup(self.voice.close)
        self.enterContext(patch.object(speaker.sd, "OutputStream", return_value=AudioOutput()))
        self.enterContext(patch.object(speaker, "installed", return_value=True))
        self.tried = []
        self.broken = set()

        def make_with(_speaker, sentence, voice, speed):
            self.tried.append(voice)
            if voice in self.broken:
                raise (speaker.groq.GroqLimit("Groq answered 429", 300) if voice == AUSTIN else RuntimeError("broken"))
            return np.full(100, 0.1, dtype=np.float32), 24000
        self.enterContext(patch.object(speaker.Speaker, "_make_with", autospec=True, side_effect=make_with))
        self.in_use = []
        self.voice.on_voice = self.in_use.append

    def test_the_default_chain_is_groq_austin_then_kokoro_michael(self):
        self.assertEqual(speaker.DEFAULT_VOICE_CHAIN, [AUSTIN, MICHAEL])
        self.assertEqual(self.voice.chain, [AUSTIN, MICHAEL])

    def test_each_voice_that_fails_hands_over_to_the_next_in_order(self):
        self.voice.chain = [AUSTIN, MICHAEL, THIRD]
        self.broken = {AUSTIN, MICHAEL}
        self.voice._make_one("Hello.", AUSTIN, 1.0)
        self.assertEqual(self.tried, [AUSTIN, MICHAEL, THIRD])
        self.assertEqual(self.voice.last_voice, THIRD)
        self.assertEqual(self.in_use, [THIRD])

    def test_a_used_up_limit_holds_groq_back_for_later_replies(self):
        self.broken = {AUSTIN}
        self.voice._make_one("The answer.", AUSTIN, 1.0)
        self.assertGreaterEqual(self.voice._groq_until - speaker.time.monotonic(), speaker.GROQ_LIMIT_HOLD_SECONDS - 5)
        self.tried.clear()
        self.voice.say("On it.", voice=AUSTIN)
        self.voice.say("Here is the longer answer. It has two sentences.", voice=AUSTIN)
        for _ in range(100):
            if len(self.tried) >= 3:
                break
            speaker.time.sleep(0.02)
        self.assertEqual(self.tried, [MICHAEL] * 3)  # Groq is not asked while it is on hold
        self.assertEqual(self.voice._voice_for(AUSTIN), MICHAEL)

    def test_a_voice_that_is_not_on_this_pc_is_skipped(self):
        self.voice.chain = [AUSTIN, MICHAEL, THIRD]
        with patch.object(speaker, "installed", side_effect=lambda voice: voice != MICHAEL):
            self.broken = {AUSTIN}
            self.voice._make_one("Hello.", AUSTIN, 1.0)
        self.assertEqual(self.tried, [AUSTIN, THIRD])

    def test_a_voice_outside_the_chain_is_tried_first_then_the_chain(self):
        self.broken = {THIRD}
        self.voice._make_one("Hello.", THIRD, 1.0)
        self.assertEqual(self.tried, [THIRD, AUSTIN])

    def test_with_fallbacks_off_only_the_asked_voice_is_tried(self):
        self.voice.fallback = False
        self.broken = {AUSTIN}
        with self.assertRaises(speaker.groq.GroqLimit):
            self.voice._make_one("Hello.", AUSTIN, 1.0)
        self.assertEqual(self.tried, [AUSTIN])

    def test_groq_is_asked_again_when_the_hold_is_over(self):
        self.voice._groq_until = speaker.time.monotonic() - 1
        self.assertEqual(self.voice._voice_for(AUSTIN), AUSTIN)

    def test_groq_tells_how_long_to_wait(self):
        self.assertEqual(speaker.groq.retry_seconds("Please try again in 24m24s. Need more?"), 1464)
        self.assertEqual(speaker.groq.retry_seconds("no time given", "12"), 12)
        self.assertIsNone(speaker.groq.retry_seconds("no time given"))

    def test_only_voices_this_pc_can_use_are_offered(self):
        with patch.object(speaker, "installed", side_effect=lambda voice: not voice.startswith(speaker.WINDOWS)):
            offered = speaker.chain_voices()
        self.assertFalse(any(voice.startswith(speaker.WINDOWS) for voice in offered))


class JoinSentencesTest(unittest.TestCase):
    def test_the_first_piece_is_short_and_the_rest_fill_up_to_the_limit(self):
        sentences = ["Okay."] + [f"Sentence {n} has a few more words in it." for n in range(12)]
        pieces = speaker.join_sentences(sentences, first=50, most=120)
        self.assertEqual(" ".join(pieces), " ".join(sentences))
        self.assertLessEqual(len(pieces[0]), 50)
        self.assertTrue(all(len(piece) <= 120 for piece in pieces))
        self.assertGreater(len(pieces[1]), 80)  # pieces after the first are filled, not one sentence each

    def test_a_sentence_over_the_limit_stays_whole(self):
        long = "word " * 60
        self.assertEqual(speaker.join_sentences(["Hi.", long.strip(), "Bye."], first=50, most=120),
                         ["Hi.", long.strip(), "Bye."])


class TrimTest(unittest.TestCase):
    def test_groq_silence_around_the_words_is_cut_to_a_short_pause(self):
        rate = 1000
        words = np.full(500, 0.3, dtype=np.float32)
        clip = np.concatenate([np.zeros(730, dtype=np.float32), words, np.zeros(440, dtype=np.float32)])
        trimmed = speaker.groq.trim(clip, rate)
        kept_before = int(rate * speaker.groq.KEEP_BEFORE)
        kept_after = int(rate * speaker.groq.KEEP_AFTER)
        self.assertEqual(len(trimmed), kept_before + len(words) + kept_after)
        self.assertAlmostEqual(float(np.abs(trimmed[kept_before:kept_before + len(words)]).min()), 0.3, places=5)  # no word is cut

    def test_silence_only_is_left_alone(self):
        quiet = np.zeros(100, dtype=np.float32)
        self.assertEqual(len(speaker.groq.trim(quiet, 1000)), 100)


if __name__ == "__main__":
    unittest.main()
