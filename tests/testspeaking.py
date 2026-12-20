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

    def start(self):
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
        self.voice = speaker.Speaker(self.hub)
        self.voice.voice = DEFAULT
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
        self.server = speak_server.start(self.voice, 0, "test-key", self.hub, on_spoken=spoken.append)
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
        self.assertTrue(self.output.draining.wait(2))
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

    def test_started_and_completed_wrap_the_whole_request_and_audio_drain(self):
        self.output.allow_drain.clear()
        status, response = self.post("/speak", {"text": "First. Second."})
        self.assertEqual(status, 200)
        self.assertEqual(response["sentences"], 2)
        self.assertTrue(self.output.draining.wait(2), "playback never drained at the end of the request")
        started = self.events.get(timeout=2)
        self.assertEqual(started["event"], "speaking.started")
        self.assertEqual(started["speech_id"], response["speech_id"])
        self.assertTrue(self.events.empty())
        self.output.allow_drain.set()
        ended = self.events.get(timeout=2)
        self.assertEqual((ended["event"], ended["speech_id"], ended["status"]),
                         ("speaking.finished", response["speech_id"], "completed"))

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


if __name__ == "__main__":
    unittest.main()
