"""Which models stay loaded, for how long, and what happens when they do not fit on the graphics card."""
from __future__ import annotations

import json
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import model_memory
import speaker
import transcriber
from model_memory import CARD, MODELS, PROCESSOR, Holder, ModelMemory, NoRoom, clean, clean_places
from settings import DEFAULTS, Settings
from speaker import KOKORO, OMNIVOICE, OmniVoiceWorker, Speaker, StillLoading
from transcriber import SPEECH_MODELS, WHISPER, Transcriber

BRITISH = OMNIVOICE + "Male, British, low"
FABLE = KOKORO + "Fable (British, male)"
DAVID = "Windows: David (en-US)"
SENSE = "SenseVoice (fastest)"
PARAKEET = "Parakeet (more accurate, English)"
GROQ = "Groq Whisper large v3 turbo (online, faster)"
SOUND = np.zeros(1600, dtype=np.float32)


class Desk:
    """Pretend models on a pretend card of 4000 MB, with a clock the test moves."""

    def __init__(self, choices: dict | None = None, other_programs: int = 700, places: dict | None = None) -> None:
        self.time = 1000.0
        self.loaded: set[str] = set()
        self.busy: set[str] = set()
        self.done: list[str] = []
        self.other_programs = other_programs
        self.trouble: Exception | None = None
        self.places: dict[str, str] = {}  # where each one was loaded
        self.card_trouble: Exception | None = None
        self.memory = ModelMemory(choices, card=lambda: ("Card", 4000, self.free()), now=lambda: self.time, places=places)
        for key in MODELS:
            self.memory.register(key, Holder(lambda key=key: self.load(key), lambda key=key: self.unload(key),
                                             lambda key=key: key in self.loaded))

    def free(self) -> int:
        return 4000 - self.other_programs - sum(MODELS[key].needs(self.places[key])[1] for key in self.loaded)

    def load(self, key: str) -> bool:
        if self.trouble is not None:
            raise self.trouble

        def make(place: str) -> None:
            if place == CARD and self.card_trouble is not None:
                raise self.card_trouble
            self.places[key] = place

        self.memory.load_on(key, make, must=key in self.memory.chosen())
        self.loaded.add(key)
        self.done.append("+" + key)
        return True

    def unload(self, key: str) -> bool:
        if key in self.busy:
            return False
        if key in self.loaded:
            self.loaded.discard(key)
            self.done.append("-" + key)
        return True

    def use(self, key: str) -> None:
        self.places.setdefault(key, self.memory.place(key))
        self.loaded.add(key)
        self.memory.used(key)

    def after(self, seconds: float) -> float | None:
        self.time += seconds
        return self.memory.tick()


class TimesTest(unittest.TestCase):
    def test_the_default_is_as_before_nothing_is_loaded_or_unloaded_by_time(self) -> None:
        desk = Desk()
        self.assertEqual(DEFAULTS["keep_loaded"], {})
        self.assertIsNone(desk.memory.tick())
        desk.use("kokoro")
        self.assertIsNone(desk.after(100_000))  # and nothing to wait for: no work while idle
        self.assertEqual((desk.loaded, desk.done), ({"kokoro"}, []))

    def test_minutes_count_from_the_last_use(self) -> None:
        desk = Desk({"kokoro": "5-minutes"})
        desk.use("kokoro")
        self.assertEqual(desk.after(200), 100)
        desk.use("kokoro")
        self.assertEqual(desk.after(299), 1)
        desk.after(1)
        self.assertEqual(desk.done, ["-kokoro"])

    def test_after_use_unloads_at_once_but_never_while_it_is_used(self) -> None:
        desk = Desk({"kokoro": "after-use"})
        desk.busy = {"kokoro"}
        desk.use("kokoro")
        self.assertEqual(desk.after(0), model_memory.BUSY_SECONDS)
        self.assertEqual(desk.done, [])
        desk.busy = set()
        self.assertIsNone(desk.after(2))
        self.assertEqual(desk.done, ["-kokoro"])

    def test_loaded_with_the_button_it_waits_for_its_first_use(self) -> None:
        desk = Desk({"kokoro": "after-use"})
        desk.memory.load("kokoro")
        self.assertEqual(desk.memory.state("kokoro")[0], "loading")
        desk.memory.tick()
        desk.after(1000)
        self.assertEqual(desk.loaded, {"kokoro"})
        desk.use("kokoro")
        desk.after(0)
        self.assertEqual(desk.loaded, set())

    def test_always_loads_at_the_start_and_comes_back_only_when_wanted(self) -> None:
        desk = Desk({"kokoro": "always", "parakeet-tdt-v2": "always"})
        desk.memory.tick()
        self.assertEqual(desk.loaded, {"kokoro", "parakeet-tdt-v2"})
        self.assertIsNone(desk.after(100_000))
        self.assertTrue(desk.memory.unload("kokoro"))
        desk.after(1000)
        self.assertNotIn("kokoro", desk.loaded)  # unloaded by hand: it stays away
        desk.memory.set_choices({"kokoro": "60-minutes"})
        desk.memory.set_choices({"kokoro": "always"})
        desk.memory.tick()
        self.assertIn("kokoro", desk.loaded)

    def test_back_to_automatic_unloads_what_nothing_uses(self) -> None:
        desk = Desk({"kokoro": "always", "supertonic": "always"})
        desk.memory.tick()
        desk.memory.chosen = lambda: {"kokoro"}
        desk.memory.set_choices({})
        for _ in range(100):
            if "supertonic" not in desk.loaded:
                break
            time.sleep(0.01)
        self.assertEqual(desk.loaded, {"kokoro"})

    def test_bad_saved_values_cost_nothing(self) -> None:
        for saved in (None, 5, "x", [], {"kokoro": "forever"}, {"kokoro": ["always"]}, {"nothing": "always"}, {"kokoro": "auto"}):
            self.assertEqual(clean(saved), {}, saved)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            Settings(path).set("keep_loaded", {"kokoro": "always"})
            self.assertEqual(Settings(path).get("keep_loaded"), {"kokoro": "always"})

    def test_a_failure_is_told_and_tried_again_later(self) -> None:
        desk = Desk({"kokoro": "always"})
        desk.trouble = RuntimeError("file missing")
        with self.assertLogs("model-memory", "WARNING"):
            self.assertEqual(desk.memory.tick(), model_memory.FAILURE_SECONDS)
        self.assertEqual(desk.memory.state("kokoro"), ("failed", "file missing"))
        desk.trouble = None
        desk.after(10)
        self.assertEqual(desk.loaded, set())
        desk.after(model_memory.FAILURE_SECONDS)
        self.assertEqual(desk.memory.state("kokoro"), ("loaded", ""))

    def test_the_thread_does_it_by_itself(self) -> None:
        desk = Desk({"kokoro": "always"})
        self.addCleanup(desk.memory.close)
        desk.memory.start()
        for _ in range(200):
            if desk.loaded:
                break
            time.sleep(0.01)
        self.assertEqual(desk.loaded, {"kokoro"})


def ModelsKept(*keys: str) -> ModelMemory:
    return Desk(dict.fromkeys(keys, "always")).memory


class GraphicsCardTest(unittest.TestCase):
    def test_kept_models_that_do_not_fit_together_take_what_fits_and_say_why(self) -> None:
        desk = Desk({"omnivoice": "always", "whisper-large-v3-turbo": "always", "whisper-turbo-egyptian": "always"})
        with self.assertLogs("model-memory", "WARNING"):
            desk.memory.tick()
        # OmniVoice takes 1400 of the 3300 that are free; 1850 more would leave no spare. Whisper can do without the card.
        self.assertEqual(desk.places, {"omnivoice": CARD, "whisper-large-v3-turbo": PROCESSOR, "whisper-turbo-egyptian": PROCESSOR})
        self.assertIn("no room", desk.memory.place_message("whisper-large-v3-turbo"))
        self.assertIn("5.0 GB together", desk.memory.too_much(4000))
        self.assertIn("3.2 GB together", ModelsKept("omnivoice", "whisper-large-v3-turbo").too_much(4096))  # seen for real: it does not fit
        self.assertEqual(ModelsKept("omnivoice").too_much(4096), "")
        desk.after(model_memory.STAND_IN_SECONDS)
        self.assertEqual(desk.places["whisper-large-v3-turbo"], PROCESSOR)
        desk.other_programs = 200  # a game was closed
        desk.after(model_memory.STAND_IN_SECONDS)
        self.assertEqual((desk.places["whisper-large-v3-turbo"], desk.places["whisper-turbo-egyptian"]), (CARD, PROCESSOR))
        self.assertEqual(desk.memory.place_message("whisper-large-v3-turbo"), "")

    def test_a_model_that_runs_only_on_the_card_waits_for_room(self) -> None:
        desk = Desk({"omnivoice": "always"}, other_programs=3000)
        with self.assertLogs("model-memory", "WARNING"):
            self.assertEqual(desk.memory.tick(), model_memory.ROOM_SECONDS)
        self.assertEqual(desk.memory.state("omnivoice")[0], "failed")
        self.assertIn("1.0 GB is free", desk.memory.state("omnivoice")[1])
        desk.other_programs = 200
        desk.after(model_memory.ROOM_SECONDS)
        self.assertEqual(desk.loaded, {"omnivoice"})

    def test_a_model_that_is_not_needed_makes_room(self) -> None:
        desk = Desk()
        desk.use("whisper-large-v3-turbo")
        desk.memory.make_room("omnivoice")
        self.assertEqual(desk.done, ["-whisper-large-v3-turbo"])

    def test_the_chosen_speech_model_and_a_kept_one_stay_for_a_voice(self) -> None:
        for choices, chosen in (({}, {"whisper-large-v3-turbo"}), ({"whisper-large-v3-turbo": "always"}, set())):
            desk = Desk(choices)
            desk.memory.chosen = lambda chosen=chosen: chosen
            desk.use("whisper-large-v3-turbo")
            with self.assertRaises(NoRoom):
                desk.memory.make_room("omnivoice")
            self.assertEqual(desk.done, [])

    def test_dictation_with_the_chosen_model_goes_first_and_is_never_refused(self) -> None:
        desk = Desk({"omnivoice": "always"})
        desk.memory.chosen = lambda: {"whisper-large-v3-turbo"}
        desk.memory.tick()
        desk.memory.make_room("whisper-large-v3-turbo", must=True)
        self.assertEqual(desk.done, ["+omnivoice", "-omnivoice"])
        desk.other_programs = 3500
        with self.assertLogs("model-memory", "WARNING"):
            desk.memory.make_room("whisper-large-v3-turbo", must=True)

    def test_without_a_card_to_ask_nothing_is_refused(self) -> None:
        memory = ModelMemory(card=lambda: None)
        memory.make_room("omnivoice")


class PlacesTest(unittest.TestCase):
    """Processor or graphics card, per model."""

    def test_everything_stays_where_it_was_until_the_owner_chooses(self) -> None:
        self.assertEqual(DEFAULTS["runs_on"], {})
        desk = Desk()
        self.assertEqual({key for key in MODELS if desk.memory.place(key) == CARD},
                         {"omnivoice", "cohere-nano", "cohere-large", "whisper-large-v3-turbo", "whisper-turbo-egyptian"})

    def test_only_possible_places_are_kept(self) -> None:
        saved = {"kokoro": CARD, "phonon": CARD, "omnivoice": PROCESSOR, "sensevoice": PROCESSOR, "unknown": CARD, "supertonic": 5}
        self.assertEqual(clean_places(saved), {"kokoro": CARD})
        self.assertEqual(clean_places("card"), {})

    def test_a_loaded_model_moves_at_once_and_a_used_one_right_after(self) -> None:
        desk = Desk()
        desk.memory.load("kokoro")
        desk.memory.tick()
        self.assertEqual(desk.places["kokoro"], PROCESSOR)
        desk.busy = {"kokoro"}
        desk.memory.set_places({"kokoro": CARD})
        self.assertEqual(desk.memory.tick(), model_memory.BUSY_SECONDS)
        self.assertEqual(desk.memory.describe("kokoro")["runs_on"], PROCESSOR)
        desk.busy = set()
        desk.after(model_memory.BUSY_SECONDS)
        about = desk.memory.describe("kokoro")
        self.assertEqual((about["runs_on"], about["chosen_place"], about["graphics_mb"], about["state"]), (CARD, CARD, 1150, "loaded"))
        desk.memory.set_places({})
        desk.memory.tick()
        self.assertEqual(desk.places["kokoro"], PROCESSOR)

    def test_one_that_is_not_loaded_is_not_loaded_for_it(self) -> None:
        desk = Desk()
        desk.memory.set_places({"kokoro": CARD})
        self.assertIsNone(desk.memory.tick())
        self.assertEqual(desk.loaded, set())
        self.assertEqual(desk.memory.describe("kokoro")["runs_on"], CARD)

    def test_without_room_the_processor_does_it_and_the_card_is_tried_again_when_nobody_talks(self) -> None:
        desk = Desk({"kokoro": "always"}, other_programs=3500, places={"kokoro": CARD})
        with self.assertLogs("model-memory", "WARNING"):
            desk.memory.tick()
        about = desk.memory.describe("kokoro")
        self.assertEqual((about["runs_on"], about["chosen_place"], about["state"]), (PROCESSOR, CARD, "loaded"))
        self.assertIn("no room", about["place_message"])
        desk.other_programs = 200
        self.assertGreater(desk.after(10), 0)
        self.assertEqual(desk.places["kokoro"], PROCESSOR)
        desk.time += model_memory.STAND_IN_SECONDS
        desk.use("kokoro")
        desk.memory.tick()
        self.assertEqual(desk.places["kokoro"], PROCESSOR)  # the owner is talking with it
        desk.after(model_memory.ROOM_SECONDS)
        self.assertEqual(desk.places["kokoro"], CARD)
        self.assertEqual(desk.memory.place_message("kokoro"), "")

    def test_a_card_that_fails_is_left_alone_for_a_while(self) -> None:
        desk = Desk(places={"kokoro": CARD})
        desk.card_trouble = RuntimeError("CUDA error")
        with self.assertLogs("model-memory", "WARNING"):
            desk.load("kokoro")
        self.assertIn("did not work", desk.memory.place_message("kokoro"))
        self.assertFalse(desk.memory.card_failed("kokoro"))  # it is on the processor: another place would not help
        desk.unload("kokoro")
        desk.card_trouble = None
        desk.load("kokoro")
        self.assertEqual(desk.places["kokoro"], PROCESSOR)
        desk.memory.load("kokoro")  # nothing changes for one that is loaded
        desk.unload("kokoro")
        desk.memory.load("kokoro")  # the button: look at the card now
        desk.memory.tick()
        self.assertEqual(desk.places["kokoro"], CARD)
        self.assertTrue(desk.memory.card_failed("kokoro"))

    def test_the_processor_not_working_is_an_error(self) -> None:
        def load(_place: str) -> None:
            raise RuntimeError("broken")
        with self.assertRaises(RuntimeError), self.assertLogs("model-memory", "WARNING"):
            ModelMemory(card=lambda: None, places={"kokoro": CARD}).load_on("kokoro", load)

    def test_a_pc_without_the_files_for_the_card_offers_only_the_processor(self) -> None:
        desk = Desk(places={"kokoro": CARD})
        desk.memory.can_use_card = lambda key: key != "kokoro"
        about = desk.memory.describe("kokoro")
        self.assertEqual((about["can_run_on"], about["chosen_place"], about["runs_on"]), ([PROCESSOR], PROCESSOR, PROCESSOR))

    def test_models_that_can_run_in_one_place_say_so(self) -> None:
        for key, model in MODELS.items():
            self.assertTrue(model.place_note, key)
            self.assertEqual(ModelMemory().places_of(key), model.places)


class Helper:
    """A pretend OmniVoice helper process: `ready` after a signal, and answers only when told to."""

    def __init__(self, folder: str, answers: bool = True) -> None:
        self.lines: list[str] = []
        self.wake = threading.Condition()
        self.ended, self.gone = False, threading.Event()
        self.answers, self.folder = answers, folder
        self.stdin = SimpleNamespace(write=self.write, flush=lambda: None)
        self.stdout = iter(self.read, None)

    def say(self, body: dict) -> None:
        with self.wake:
            self.lines.append("@@" + json.dumps(body))
            self.wake.notify_all()

    def read(self) -> str | None:
        with self.wake:
            self.wake.wait_for(lambda: self.lines or self.ended)
            return self.lines.pop(0) if self.lines else None

    def write(self, line: str) -> None:
        request = json.loads(line)
        if self.answers:
            np.save(request["out"], np.ones(10, dtype=np.float32))
            self.say({"id": request["id"], "rate": 24000})

    def poll(self) -> int | None:
        return 0 if self.ended else None

    def wait(self) -> int:
        return 0

    def kill(self) -> None:
        with self.wake:
            self.ended = True
            self.wake.notify_all()
        self.gone.set()


class StuckVoiceTest(unittest.TestCase):
    """OmniVoice that is slow or stuck costs seconds, not minutes, and is not loaded again for nothing."""

    def setUp(self) -> None:
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", LOCALAPPDATA=self.folder))
        (Path(self.folder) / "voice-hub").mkdir()
        self.started: list[Helper] = []
        self.answers = True

        def start(*_args, **_options) -> Helper:
            self.started.append(Helper(self.folder, self.answers))
            return self.started[-1]
        self.enterContext(patch.object(speaker.subprocess, "Popen", side_effect=start))
        self.enterContext(patch.object(speaker, "installed", return_value=True))
        self.enterContext(patch.object(speaker, "omnivoice_available", return_value=True))
        self.enterContext(patch.object(speaker, "windows_voices", return_value={"David (en-US)": "David"}))
        self.enterContext(patch.object(speaker, "windows_speech", side_effect=lambda *_: (np.ones(5, dtype=np.float32), 16000)))
        self.enterContext(patch.object(speaker, "OMNIVOICE_WAIT_SECONDS", 0.3))
        self.enterContext(patch.object(speaker, "OMNIVOICE_SENTENCE_SECONDS", 0.2))
        self.enterContext(patch.object(speaker, "OMNIVOICE_LETTER_SECONDS", 0))
        self.voice = Speaker.__new__(Speaker)
        self.voice.voice, self.voice.arabic_voice, self.voice.fallback, self.voice.chain = DAVID, "", True, [DAVID]
        self.voice.last_voice = self.voice._told_voice = ""
        self.voice.on_voice = lambda name: None
        self.voice._groq_until, self.voice._kokoro, self.voice._supertonic = 0.0, None, None
        self.voice._omnivoice, self.voice._omnivoice_rest = OmniVoiceWorker(), None
        self.voice._texts, self.voice._lock, self.voice._engine = queue.Queue(), threading.Lock(), threading.Lock()
        self.addCleanup(lambda: self.voice._omnivoice_rest and self.voice._omnivoice_rest.cancel())
        self.addCleanup(lambda: [helper.kill() for helper in self.started])

    def say(self, voice: str = BRITISH) -> str:
        self.voice._asked = voice
        self.voice._make_one("Hello.", self.voice._voice_for(voice), 1.0)
        return self.voice.last_voice

    def test_while_it_loads_the_next_voice_speaks_and_it_goes_on_loading(self) -> None:
        with self.assertLogs("speaker", "WARNING"):
            self.assertEqual(self.say(), DAVID)
        begin = time.monotonic()
        with self.assertLogs("speaker", "WARNING"):
            self.assertEqual(self.say(), DAVID)
        self.assertLess(time.monotonic() - begin, 0.2)  # the time to wait was used up by the first reply
        self.started[0].say({"ready": True})
        self.assertTrue(self.voice._omnivoice._ready.wait(2))
        self.assertEqual(self.say(), BRITISH)
        self.assertEqual(len(self.started), 1)

    def test_a_stuck_sentence_is_given_up_and_the_voice_is_left_alone_for_a_while(self) -> None:
        self.answers = False
        with patch.object(speaker, "OMNIVOICE_WAIT_SECONDS", 2):
            threading.Timer(0.05, lambda: self.started[0].say({"ready": True})).start()
            with self.assertLogs("speaker", "WARNING"):
                self.assertEqual(self.say(), DAVID)
        self.assertTrue(self.started[0].ended)
        self.assertEqual(self.say(), DAVID)
        self.assertEqual(len(self.started), 1)  # not started again only to be stuck again
        self.voice.try_omnivoice()  # the owner chose it again
        with self.assertLogs("speaker", "WARNING"):
            self.say()
        self.assertEqual(len(self.started), 2)

    def loaded(self) -> None:
        self.voice._omnivoice.begin()
        self.started[-1].say({"ready": True})
        self.assertTrue(self.voice._omnivoice._ready.wait(2))

    def test_replies_between_two_sentences_of_a_narration_do_not_unload_it(self) -> None:
        """26 December 2026: another session made a film with it, sentence by sentence, and it was loaded again 16 times."""
        self.loaded()
        for _sentence in range(4):
            self.assertEqual(self.say(), BRITISH)
            self.assertEqual(self.say(DAVID), DAVID)
        self.assertEqual((len(self.started), self.voice._omnivoice.loaded), (1, True))

    def test_it_goes_when_nobody_asked_for_it_for_a_while(self) -> None:
        self.enterContext(patch.object(speaker, "OMNIVOICE_KEEP_SECONDS", 0.2))
        self.loaded()
        self.say()
        self.assertTrue(self.voice._omnivoice.running)
        self.assertTrue(self.started[0].gone.wait(3))
        self.assertFalse(self.voice._omnivoice.running)
        self.assertIsNone(self.voice._omnivoice_rest, "nothing goes on running")

    def test_a_timer_that_ends_just_after_a_new_sentence_does_nothing(self) -> None:
        self.loaded()
        self.say()
        newer = self.voice._omnivoice_rest
        self.voice._omnivoice_unused()  # the older timer, that was already on its way
        self.assertTrue(self.voice._omnivoice.running and self.voice._omnivoice_rest is newer)
        self.voice._closed = True
        self.voice._rest_omnivoice()
        self.assertIs(self.voice._omnivoice_rest, newer, "no new one after the app closed")

    def test_the_owners_own_choice_keeps_it(self) -> None:
        self.loaded()
        self.voice.memory = ModelMemory({"omnivoice": "15-minutes"})
        self.voice._omnivoice_unused()
        self.assertTrue(self.voice._omnivoice.loaded, "they chose a time for it")
        self.voice.memory = ModelMemory()
        self.voice.voice = BRITISH
        self.voice._omnivoice_unused()
        self.assertTrue(self.voice._omnivoice.loaded, "it is their voice")
        self.voice.voice = DAVID
        self.voice._omnivoice_unused()
        self.assertFalse(self.voice._omnivoice.running)

    def test_no_room_on_the_card_is_known_before_loading(self) -> None:
        memory = ModelMemory(card=lambda: ("Card", 4096, 300))
        self.voice.memory = memory
        self.voice._omnivoice.make_room = lambda: memory.make_room("omnivoice")
        memory.register("omnivoice", Holder(lambda: True, lambda: True, lambda: False))
        with self.assertLogs("speaker", "WARNING"):
            self.assertEqual(self.say(), DAVID)
        self.assertEqual(self.started, [])
        self.assertIn("0.3 GB is free", memory.state("omnivoice")[1])

    def test_a_helper_that_ends_while_loading_is_noticed_at_once(self) -> None:
        with patch.object(speaker, "OMNIVOICE_WAIT_SECONDS", 5):
            threading.Timer(0.05, lambda: self.started[0].kill()).start()
            begin = time.monotonic()
            with self.assertLogs("speaker", "WARNING"):
                self.assertEqual(self.say(), DAVID)
        self.assertLess(time.monotonic() - begin, 2)

    def test_still_loading_is_not_a_failure(self) -> None:
        self.assertNotIsInstance(StillLoading(), TimeoutError)


class SpeechModelsInMemoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(transcriber.Path, "is_file", return_value=True))
        self.enterContext(patch.object(Transcriber, "_ready_vad", autospec=True))
        self.loads: list[str] = []
        self.enterContext(patch.object(Transcriber, "_load", autospec=True,
                                       side_effect=lambda model, values: (self.loads.append(model.model), setattr(model, "_loaded", {
                                           **transcriber.load_arguments(model._about.engine, values)}))))
        self.enterContext(patch.object(Transcriber, "_run", autospec=True, return_value="heard"))
        self.memory = ModelMemory(card=lambda: None)

    def make(self, name: str = SENSE, **options) -> Transcriber:
        return Transcriber(name, memory=self.memory, **options)

    def test_an_unloaded_model_loads_when_it_is_needed(self) -> None:
        model = self.make(load=False)
        self.assertEqual((self.loads, model.in_memory), ([], False))
        self.assertEqual(model._recognize_own(SOUND), "heard")
        model._recognize_own(SOUND)
        self.assertEqual(self.loads, [SENSE])
        self.assertTrue(model.unload())
        self.assertFalse(model.in_memory)
        self.assertEqual(model._recognize_own(SOUND), "heard")
        self.assertEqual(self.loads, [SENSE, SENSE])

    def test_a_model_is_never_unloaded_while_it_works(self) -> None:
        model, tried = self.make(), []

        def run(*_):
            other = threading.Thread(target=lambda: tried.append(model.unload()))
            other.start()
            other.join()
            return "heard"
        with patch.object(Transcriber, "_run", side_effect=run):
            model._recognize_own(SOUND)
        self.assertEqual((tried, model.in_memory), ([False], True))

    def test_changed_settings_of_an_unloaded_model_need_no_loading_now(self) -> None:
        model = self.make(load=False)
        self.assertFalse(model.needs_reload({"sensevoice": {"language": "auto"}}))
        model.ready()
        self.assertEqual(model._loaded["language"], "auto")

    def test_changing_the_model_keeps_what_the_owner_keeps_and_closes_the_rest(self) -> None:
        self.memory.set_choices({"sensevoice": "always"})
        first = self.make(SENSE)
        first.hold(WHISPER)
        second = self.make(PARAKEET)
        second.adopt(first)
        self.assertIs(second.find(SENSE), first)
        self.assertTrue(first.in_memory)
        self.assertIsNone(second.find(WHISPER))
        self.loads.clear()
        back = second.take(SENSE)  # chosen again: it is there at once
        back.adopt(second)
        self.assertEqual((back, self.loads, second.in_memory), (first, [], False))

    def test_groq_gives_way_without_leaving_anything(self) -> None:
        self.memory.set_choices({"sensevoice": "always"})
        online = self.make(GROQ)
        online.hold(SENSE)
        after = self.make(PARAKEET)
        after.adopt(online)
        self.assertEqual(list(after._backups), [SENSE])

    def test_every_local_speech_model_is_known_here(self) -> None:
        local = {model.key for model in SPEECH_MODELS.values() if model.engine != "groq"}
        self.assertEqual(local, {key for key, model in MODELS.items() if model.job == model_memory.SPEECH})
        self.assertEqual(set(speaker.ENGINES), {key for key, model in MODELS.items() if model.job == model_memory.VOICE})


if __name__ == "__main__":
    unittest.main()
