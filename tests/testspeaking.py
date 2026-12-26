"""Exercise the HTTP speaking API with controlled synthesis and audio output."""
from __future__ import annotations

import json
import queue
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import numpy as np

import ready_phrases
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

    def test_one_reply_the_owner_wants_to_hear_is_heard_while_the_voice_is_off(self):
        written = []
        self.output.write = lambda samples: (written.append(float(np.abs(samples).max())), AudioOutput.write(self.output, samples))
        self.voice.muted = True
        self.assertEqual(self.post("/speak", {"text": "Hello.", "aloud": True, "show_only": True})[0], 400)
        self.assertEqual(self.post("/speak", {"text": "Hello.", "aloud": "yes"})[0], 400)
        self.assertEqual(self.post("/speak", {"text": "Hello.", "aloud": True})[0], 200)
        self.assertTrue(self.output.draining.wait(speaker.LINGER_SECONDS + 2))
        self.assertGreater(max(written), 0.0)
        self.assertTrue(self.voice.muted)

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


    # ---- a reply that comes in pieces, because it is spoken while it is written ----

    def test_the_pieces_of_a_reply_are_spoken_in_order_and_shown_as_one_text(self):
        shown, kept = [], []
        self.voice.output = "both"
        self.voice.on_text = lambda text, about, silent: shown.append((text, about))
        self.server.shutdown()
        self.server.server_close()
        self.server = speak_server.start(self.voice, 0, "test-key", self.hub, on_spoken=lambda text, about: kept.append((text, about)))
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        about = {"message_id": "m1", "task": "Timer"}
        self.assertEqual(self.post("/speak", {"text": "It runs.", "speech": "m1", **about})[1]["sentences"], 1)
        self.assertEqual(self.post("/speak", {"text": "It began at nine. All is well.", "speech": "m1", **about})[1]["sentences"], 2)
        whole = "It runs. It began at nine. All is well."
        self.assertEqual(shown, [("It runs.", about), (whole, about)])
        self.assertEqual(kept, shown)
        self.assertEqual([self.synthesized.get(timeout=2)[0] for _ in range(3)], ["It runs.", "It began at nine.", "All is well."])

    def test_a_stopped_reply_stays_silent_and_the_next_one_speaks(self):
        self.output.allow_write.clear()
        self.post("/speak", {"text": "One.", "speech": "m1"})
        self.assertTrue(self.output.writing.wait(2))
        self.post("/stop", {})
        self.output.allow_write.set()
        shown = []
        self.voice.output, self.voice.on_text = "both", lambda text, about, silent: shown.append(text)
        status, answer = self.post("/speak", {"text": "Two.", "speech": "m1"})
        self.assertEqual((status, answer), (200, {"ok": True, "sentences": 0, "dropped": True}))
        self.assertEqual(self.post("/speak", {"text": "Three.", "speech": "m2"})[1]["sentences"], 1)
        self.assertEqual([self.synthesized.get(timeout=2)[0] for _ in range(2)], ["One.", "Three."])
        self.assertEqual(shown, ["Three."])
        self.assertFalse(self.voice.so_far("m1"))

    def test_an_open_reply_does_not_hold_up_another_text(self):
        self.post("/speak", {"text": "The first half.", "speech": "m1"})
        self.post("/speak", {"text": "News in between."})
        self.post("/speak", {"text": "The second half.", "speech": "m1"})
        self.assertEqual([self.synthesized.get(timeout=2)[0] for _ in range(3)], ["The first half.", "News in between.", "The second half."])

    def test_a_reply_keeps_the_voice_of_its_first_piece(self):
        self.voice.last_voice = OTHER  # as if a fallback made the first piece
        self.voice.say("One.", reply="m1")
        self.assertEqual(self.synthesized.get(timeout=2)[1], DEFAULT)
        for _ in range(100):
            if self.voice._replies["m1"].voice:
                break
            speaker.time.sleep(0.01)
        self.voice.say("Two.", reply="m1")
        self.assertEqual(self.synthesized.get(timeout=2)[1], OTHER)

    def test_old_replies_are_forgotten(self):
        for number in range(speaker.MOST_REPLIES + 20):
            self.voice._add_piece(f"m{number}", "Hello.")
        self.assertLessEqual(len(self.voice._replies), speaker.MOST_REPLIES + 1)
        with patch.object(speaker, "REPLY_KEPT_SECONDS", -1):
            self.voice._add_piece("last", "Hello.")
        self.assertEqual(list(self.voice._replies), ["last"])

    def test_the_voice_tells_where_it_is_in_the_whole_reply(self):
        places = queue.Queue()
        self.voice.on_place = lambda about, start, end, _sentence: places.put((about["message_id"], start, end))
        whole = "It runs. It began at nine. All is well."
        self.voice.say("It runs.", reply="m1", about={"message_id": "m1"})
        self.voice.say("It began at nine.  All is well.", reply="m1", about={"message_id": "m1"})
        told = [places.get(timeout=2) for _ in range(3)]
        self.assertEqual([whole[start:end] for _name, start, end in told], ["It runs.", "It began at nine.", "All is well."])

    def told(self, text, **more):
        self.voice.on_place = lambda *_place: None
        self.voice.say(text, about={"message_id": "m1"}, **more)
        told = []
        while not told or told[-1]["event"] != "speaking.finished":
            told.append(self.events.get(timeout=3))
        return told

    def test_programs_hear_which_sentence_begins_to_sound(self):
        told = self.told("It runs. All is well.")
        self.assertEqual([event["event"] for event in told], ["speaking.started", "speaking.sentence", "speaking.sentence", "speaking.finished"])
        self.assertEqual([(event["text"], event["start"], event["end"], event["message_id"]) for event in told[1:3]],
                         [("It runs.", 0, 8, "m1"), ("All is well.", 9, 21, "m1")])

    def test_sentences_made_together_are_told_one_after_the_other(self):
        told = self.told("It runs. All is well. Good.", voice="Groq (English): Autumn (female)")
        self.assertEqual(self.synthesized.qsize(), 1)
        self.assertEqual([event["text"] for event in told[1:-1]], ["It runs.", "All is well.", "Good."])
        self.assertEqual(speaker._Place(["ab cd", "ef"], 10).parts(800), [(0, 10, "ab cd"), (600, 16, "ef")])

    def test_a_sentence_is_told_when_it_sounds_and_not_after_a_stop(self):
        told = []
        self.voice.on_place = lambda _about, _start, _end, sentence: told.append(sentence)
        self.output.allow_write.clear()
        self.voice.say("One. Two. Three.")
        self.assertTrue(self.output.writing.wait(2))
        for _ in range(3):
            self.synthesized.get(timeout=2)  # all are made while the first still sounds
        self.assertEqual(told, ["One."])
        self.voice.stop()
        self.output.allow_write.set()
        speaker.time.sleep(0.1)
        self.assertEqual(told, ["One."])

    def test_no_sentence_is_told_when_nobody_hears_it(self):
        self.voice.muted = True
        self.assertEqual([event["event"] for event in self.told("It runs.")], ["speaking.started", "speaking.finished"])
        self.voice.output = "show"
        self.assertEqual([event["event"] for event in self.told("It runs.")], ["speaking.started", "speaking.finished"])

    # ---- phrases whose sound is ready ----

    def keep_ready(self, *phrases, voice=None):
        self.enterContext(patch.object(ready_phrases, "QUIET_SECONDS", 0))
        self.enterContext(patch.object(ready_phrases, "PAUSE_SECONDS", 0))
        self.enterContext(patch.object(ready_phrases.ReadyPhrases, "_work", lambda _self: None))
        self.ahead = []

        def make(_speaker, text, voice, speed):
            self.ahead.append((text, voice, speed))
            return np.full(300, 0.5, dtype=np.float32), 24000
        self.enterContext(patch.object(speaker.Speaker, "_make_if_loaded", autospec=True, side_effect=make))
        self.voice.ready.want(list(phrases), voice)
        self.voice.ready.make_some()

    def test_a_ready_phrase_is_not_made_again_and_the_voice_is_loaded_for_what_follows(self):
        self.keep_ready("On it.", "One moment.")
        self.assertEqual(self.ahead, [("On it.", DEFAULT, 0.85), ("One moment.", DEFAULT, 0.85)])
        self.assertEqual(self.post("/speak", {"text": "On it."})[0], 200)
        self.assertEqual(self.events.get(timeout=2)["event"], "speaking.started")
        self.assertEqual(self.synthesized.get(timeout=2), ("", DEFAULT, 0.85))  # only loads
        self.assertEqual(self.events.get(timeout=2)["status"], "completed")
        self.assertEqual(self.voice.last_voice, DEFAULT)

    def test_another_voice_or_speed_makes_them_again_once(self):
        self.keep_ready("On it.")
        self.voice.voice = OTHER
        self.assertIsNone(self.voice.ready.find("On it.", OTHER, 0.85))
        self.voice.ready.make_some()
        self.voice.speed = 1.1
        self.voice.ready.make_some()
        self.voice.ready.make_some()
        self.assertEqual(self.ahead, [("On it.", DEFAULT, 0.85), ("On it.", OTHER, 0.85), ("On it.", OTHER, 1.1)])
        self.assertEqual(len(self.voice.ready._sounds), 1)  # only those of now are kept

    def test_a_program_may_name_the_voice_it_speaks_with(self):
        self.keep_ready("On it.", voice=OTHER)
        self.assertEqual(self.ahead, [("On it.", OTHER, 0.85)])
        self.assertIsNone(self.voice.ready.find("On it.", DEFAULT, 0.85))

    def test_the_phrases_of_voice_hub_itself_come_first_and_are_counted_for_no_program(self):
        self.keep_ready("On it.")
        self.voice.ready.want_own(["Yes?"])
        self.assertIsNone(self.voice.ready.own("Yes?"))
        self.assertEqual(self.voice.ready.want(["One moment."]), 0)
        self.voice.ready.make_some()
        self.assertEqual([text for text, _voice, _speed in self.ahead], ["On it.", "Yes?", "One moment."])
        self.assertEqual(self.voice.ready.want(["One moment."]), 1)
        voice, sound, rate = self.voice.ready.own("Yes?")
        self.assertEqual((voice, len(sound), rate), (DEFAULT, 300, 24000))

    def test_it_sleeps_until_it_is_told_to_look(self):
        """The owner's rule: no constant checking."""
        looks = []
        self.enterContext(patch.object(ready_phrases, "LOOK_SECONDS", 0.01))
        self.enterContext(patch.object(ready_phrases.ReadyPhrases, "make_some", lambda _self: bool(looks.append(time.monotonic()))))
        self.voice.ready.want_own(["Yes?"])
        time.sleep(0.2)
        before = len(looks)
        time.sleep(0.2)
        self.assertEqual((before > 0, len(looks)), (True, before))
        self.voice.voice = OTHER
        until = time.monotonic() + 3  # the PC may be busy
        while len(looks) == before and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(len(looks), before + 1)

    def test_nothing_is_made_while_somebody_speaks(self):
        self.enterContext(patch.object(speaker.Speaker, "busy", True))
        self.keep_ready("On it.")
        self.assertEqual(self.ahead, [])

    def test_nothing_is_made_while_the_owner_speaks(self):
        self.voice.ready.recording = lambda: True
        self.keep_ready("On it.")
        self.assertEqual(self.ahead, [])

    def test_a_groq_voice_is_not_asked_for_phrases(self):
        self.voice.voice = "Groq (English): Autumn (female)"
        self.keep_ready("On it.")
        self.assertEqual(self.ahead, [])

    def test_a_phrase_that_cannot_be_made_is_tried_once(self):
        self.enterContext(patch.object(speaker.Speaker, "make_ahead", autospec=True, side_effect=RuntimeError("broken")))
        self.keep_ready("On it.")
        self.voice.ready.make_some()
        self.assertEqual(speaker.Speaker.make_ahead.call_count, 1)
        self.assertIsNone(self.voice.ready.find("On it.", DEFAULT, 0.85))

    def test_a_voice_whose_model_is_not_loaded_does_not_hold_up_the_others(self):
        self.enterContext(patch.object(speaker.Speaker, "reads", lambda _self, text, voice: OTHER if text == "Yes?" else voice))
        self.keep_ready("On it.")
        self.voice.ready.want_own(["Yes?"])
        self.ahead.clear()
        with patch.object(speaker.Speaker, "make_ahead", autospec=True,
                          side_effect=lambda _self, text, voice, speed: self.ahead.append(text) if voice == OTHER else (np.ones(9), 24000)):
            self.voice.ready.want(["One moment."])
            self.assertFalse(self.voice.ready.make_some())
        self.assertEqual(self.ahead, ["Yes?"])  # asked once
        self.assertIsNotNone(self.voice.ready.own("One moment."))

    def test_no_model_is_loaded_for_a_phrase(self):
        self.voice.voice = speaker.KOKORO + "Bella (American, female)"
        self.assertIsNone(self.voice.make_ahead("On it.", self.voice.voice, 1.0))
        self.assertIsNone(self.voice._kokoro)

    def test_phrases_over_the_api(self):
        self.enterContext(patch.object(ready_phrases.ReadyPhrases, "_work", lambda _self: None))
        self.assertEqual(self.post("/phrases", {"phrases": ["On it.", " On  it. ", ""]}), (200, {"ok": True, "phrases": 1, "ready": 0}))
        for wrong in ({}, {"phrases": "On it."}, {"phrases": [1]}, {"phrases": ["x" * 300]}, {"phrases": ["a"], "voice": "Missing"}):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.post("/phrases", wrong)[0], 400)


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
