"""Settings and models through the local API: they reach the running app, its window and the settings file alike."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import testwindow
from testwindow import SENSE, qt, voice_hub

import remote_control
import speak_server
from events import EventHub
from model_memory import MODELS
from settings import Settings
from transcriber import WHISPER

MICHAEL, ADAM = "Kokoro: Michael (American, male)", "Kokoro: Adam (American, male)"
ARABIC = "Supertonic (Arabic): Voice 1 (male)"
KEY = "test-key"


class RemoteControlTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        voices = {"Kokoro": ["Michael (American, male)", "Adam (American, male)"], "Supertonic (Arabic)": ["Voice 1 (male)"]}
        names = [f"{source}: {name}" for source, own in voices.items() for name in own]
        for name, value in (("voice_sources", list(voices)), ("speech_models", [SENSE, WHISPER]), ("chain_speech_models", [SENSE, WHISPER]),
                            ("default_speech_chain", [SENSE]), ("chain_voices", names)):
            self.enterContext(patch.object(voice_hub, name, return_value=value))
        self.enterContext(patch.object(voice_hub, "voices_of", side_effect=voices.get))
        self.enterContext(patch.object(voice_hub.App, "_show_source_cost"))
        self.enterContext(patch.object(voice_hub.App, "_load_character"))
        self.enterContext(patch.object(voice_hub.characters, "names", return_value={}))
        for name, value in (("voice_names", names), ("speech_models", [SENSE, WHISPER])):
            self.enterContext(patch.object(remote_control, name, return_value=value))
        self.enterContext(patch.object(remote_control.model_memory, "graphics_card", return_value=("Test card", 4096, 3000)))
        self.app = testwindow.window(folder)
        self.app._settings.set("speech_model", SENSE)
        self.app._settings.set("speak_key", KEY)
        self.app._dictation = SimpleNamespace(model=SENSE, recording=False, resting="")
        control = remote_control.Control(self.app._memory, self.app._settings.get, self.app._apply_remote, self.app._post,
                                         lambda: self.app._loading_model)
        self.server = speak_server.start(MagicMock(), 0, KEY, EventHub(), control=control)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, path: str, body: object = None, **headers) -> tuple[int, dict]:
        """A request from another program, while the window's own loop runs."""
        answer: list = []

        def send() -> None:
            request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                                             data=None if body is None else json.dumps(body).encode(), headers={"X-Voice-Key": KEY, **headers})
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    answer.append((response.status, json.load(response)))
            except urllib.error.HTTPError as error:
                with error:
                    answer.append((error.code, json.load(error)))
        thread = threading.Thread(target=send)
        thread.start()
        until = time.monotonic() + 6
        while thread.is_alive() and time.monotonic() < until:
            qt.processEvents()
            time.sleep(0.002)
        qt.processEvents()
        return answer[0]

    def test_a_change_reaches_the_app_the_window_and_the_file(self) -> None:
        status, answer = self.ask("/settings", {"voice": ARABIC, "voice_speed": 120, "keep_loaded": {"kokoro": "always"}})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["settings"], {"voice": ARABIC, "voice_speed": 120, "speech_model": SENSE, "keep_loaded": {
            "kokoro": "always", "omnivoice": "auto", "sensevoice": "auto"}, "runs_on": {
            "kokoro": "processor", "omnivoice": "graphics card", "sensevoice": "processor"}})
        self.assertEqual((self.app._speaker.voice, self.app._speaker.speed), (ARABIC, 1.2))
        self.assertEqual(self.app._memory.keep("kokoro"), "always")
        self.assertEqual((self.app._source_list.current(), self.app._voice_menu.currentText()), ("Supertonic (Arabic)", "Voice 1 (male)"))
        self.assertEqual(self.app._speed_row.value.text(), "120%")
        self.assertEqual(self.app._quick.voice.currentData(), ARABIC)
        self.app._open_voice_settings("Kokoro")
        self.assertEqual(self.app._voice_settings.place_card.time.currentText(), "Always loaded")
        saved = Settings(self.app._settings._path)
        self.assertEqual([saved.get(key) for key in ("voice", "voice_speed", "keep_loaded")], [ARABIC, 120, {"kokoro": "always"}])

    def test_a_change_in_the_window_is_what_a_program_reads(self) -> None:
        self.app._on_this_pc("omnivoice").time.textActivated.emit("15 minutes")
        self.app._voice_menu.setCurrentText("Adam (American, male)")
        self.app._voice_menu.textActivated.emit("Adam (American, male)")
        settings = self.ask("/settings")[1]["settings"]
        self.assertEqual((settings["voice"], settings["keep_loaded"]["omnivoice"]), (ADAM, "15-minutes"))

    def test_a_program_names_only_the_models_it_means(self) -> None:
        self.ask("/settings", {"keep_loaded": {"kokoro": "always"}})
        self.ask("/settings", {"keep_loaded": {"omnivoice": "5-minutes"}})
        self.assertEqual(self.app._settings.get("keep_loaded"), {"kokoro": "always", "omnivoice": "5-minutes"})
        self.ask("/settings", {"keep_loaded": {"kokoro": "auto"}})
        self.assertEqual(self.app._settings.get("keep_loaded"), {"omnivoice": "5-minutes"})

    def test_a_model_moves_to_the_graphics_card(self) -> None:
        with patch.object(voice_hub.speech_library, "on_graphics_card", True):
            self.app._open_voice_settings("Kokoro")
            status, answer = self.ask("/settings", {"runs_on": {"kokoro": "graphics card"}})
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer["settings"]["runs_on"], {"kokoro": "graphics card", "omnivoice": "graphics card", "sensevoice": "processor"})
            self.assertEqual([choice["value"] for choice in answer["choices"]["runs_on"]], ["processor", "built-in graphics", "graphics card"])
            self.assertEqual(self.app._settings.get("runs_on"), {"kokoro": "graphics card"})
            self.assertEqual(self.app._voice_settings.place_card.place.menu.currentText(), "Graphics card")
            for wrong, said in (({"omnivoice": "processor"}, "cannot run on the processor"), ({"kokoro": "moon"}, "not a place"),
                                ({"nobody": "processor"}, "Unknown model"), ("card", "is an object")):
                status, answer = self.ask("/settings", {"runs_on": wrong})
                self.assertEqual(status, 400)
                self.assertIn(said, answer["error"])
            self.assertEqual(self.app._settings.get("runs_on"), {"kokoro": "graphics card"})

    def test_without_the_library_for_the_card_it_is_refused_with_the_reason(self) -> None:
        self.app._memory.can_use_card = lambda key: key == "omnivoice"
        status, answer = self.ask("/settings", {"runs_on": {"kokoro": "graphics card"}})
        self.assertEqual(status, 400)
        self.assertIn("not installed", answer["error"])

    def test_a_bad_value_changes_nothing_and_says_what_is_possible(self) -> None:
        before = dict(self.app._settings._values)
        for body, words in (({"voice": "Nobody"}, "GET /voices"), ({"voice": 5}, "Unknown voice"), ({"voice": ["x"]}, "Unknown voice"),
                            ({"voice_speed": 300}, "70 to 150"), ({"voice_speed": True}, "70 to 150"), ({"voice_speed": 101}, "steps of 5"),
                            ({"speech_model": "Nothing"}, "choices.speech_model"), ({"speech_model": {}}, "Unknown speech model"),
                            ({"keep_loaded": "always"}, "object"), ({"keep_loaded": {}}, "object"), ({"keep_loaded": {"kokoro": "forever"}}, "after-use"),
                            ({"keep_loaded": {"kokoro": 5}}, "after-use"), ({"keep_loaded": {"nothing": "always"}}, "kokoro"),
                            ({"speak_key": "mine"}, "Unknown setting"), ({"groq_key": "mine"}, "Unknown setting"), ({}, "at least one"),
                            ({"voice_speed": 120, "voice": "Nobody"}, "GET /voices"), ([], "JSON object")):
            status, answer = self.ask("/settings", body)
            self.assertEqual(status, 400, body)
            self.assertIn(words, answer["error"], body)
        self.assertEqual(self.app._settings._values, before)

    def test_no_secret_is_ever_told(self) -> None:
        self.app._settings.set("speak_key", "the-secret")
        text = json.dumps([self.ask(path) for path in ("/settings", "/models")])
        self.assertNotIn("the-secret", text)
        self.assertNotIn("key\"", text)

    def test_the_same_protection_as_the_rest(self) -> None:
        for path, body in (("/settings", None), ("/models", None), ("/settings", {"voice": ADAM}), ("/models/load", {"model": "kokoro"}),
                           ("/models/unload", {"model": "kokoro"})):
            self.assertEqual(self.ask(path, body, **{"X-Voice-Key": "wrong"})[0], 401)
            self.assertEqual(self.ask(path, body, Origin="http://example.com")[0], 403)
        self.app._speaker.warm_up.assert_not_called()

    def test_the_speech_model_changes_in_the_background_and_not_during_a_recording(self) -> None:
        with patch.object(self.app, "_load_speech_model") as load:
            self.app._dictation.recording = True
            status, answer = self.ask("/settings", {"speech_model": WHISPER, "voice": ADAM})
            self.assertEqual(status, 409)
            self.assertIn("dictating", answer["error"])
            self.assertNotEqual(self.app._settings.get("voice"), ADAM)  # all or nothing
            load.assert_not_called()
            self.app._dictation.recording = False
            self.assertEqual(self.ask("/settings", {"speech_model": WHISPER})[0], 200)
            load.assert_called_once_with(WHISPER)
            self.app._loading_model = WHISPER
            self.assertEqual(self.ask("/settings")[1]["loading_speech_model"], WHISPER)
            self.assertEqual(self.ask("/settings", {"speech_model": SENSE})[0], 409)

    def test_loading_and_unloading_now(self) -> None:
        status, answer = self.ask("/models/load", {"model": "kokoro"})
        self.assertEqual((status, answer["model"]["state"]), (200, "loading"))
        self.assertEqual(self.ask("/models/unload", {"model": "omnivoice"})[0], 200)
        self.app._memory._holders["omnivoice"].unload = lambda: False
        status, answer = self.ask("/models/unload", {"model": "omnivoice"})
        self.assertEqual(status, 409)
        self.assertIn("in use", answer["error"])
        for body in ({"model": "nothing"}, {"model": []}, {}):
            self.assertEqual(self.ask("/models/load", body)[0], 400)

    def test_the_models_and_the_card(self) -> None:
        self.app._memory.failed("omnivoice", "Not enough free memory")
        answer = self.ask("/models")[1]
        self.assertEqual(answer["graphics_card"], {"name": "Test card", "total_mb": 4096, "free_mb": 3000})
        omnivoice = next(model for model in answer["models"] if model["model"] == "omnivoice")
        self.assertEqual(omnivoice, {"model": "omnivoice", "name": "OmniVoice", "job": "voice", "runs_on": "graphics card",
                                     "chosen_place": "graphics card", "can_run_on": ["graphics card"], "place_message": "",
                                     "place_note": MODELS["omnivoice"].place_note, "memory_mb": 2300, "graphics_mb": 1400,
                                     "keep_loaded": "auto", "state": "failed", "message": "Not enough free memory", "selected": False})


if __name__ == "__main__":
    unittest.main()
