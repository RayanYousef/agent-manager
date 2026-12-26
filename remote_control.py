"""What programs may read and change through the local API: some settings, and which models are loaded.

`Control` checks a request and hands it to the window (`apply`), which changes the setting the same way
as its own controls do. So the program, the window and the settings file never disagree.
The Groq key and every other setting stay out of reach: only what `SETTINGS` names can be read or changed.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

import model_memory
from model_memory import CHOICES, MODELS, PLACES, ModelMemory
from names import APP_NAME
from speaker import current_name, voice_names
from transcriber import speech_models

SETTINGS = ("voice", "voice_speed", "speech_model", "keep_loaded", "runs_on")
PER_MODEL = ("keep_loaded", "runs_on")
SPEEDS = {"min": 70, "max": 150, "step": 5}  # percent, as on the Models page
APPLY_SECONDS = 10


class Refused(ValueError):
    """The request is not possible. `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Control:
    """`read` returns a setting. `apply` gets the checked changes on the window's thread and raises `Refused` when it cannot.

    `post` runs work on the window's thread. `loading_model` names the speech model being loaded now, or "".
    """

    def __init__(self, memory: ModelMemory, read: Callable[[str], Any], apply: Callable[[dict], None],
                 post: Callable[[Callable[[], None]], None], loading_model: Callable[[], str] = lambda: "") -> None:
        self._memory, self._read, self._apply, self._post, self._loading_model = memory, read, apply, post, loading_model

    # ---- reading ----

    def settings(self) -> dict:
        now = {key: self._read(key) for key in SETTINGS if key not in PER_MODEL}
        return {
            "settings": {**now, "keep_loaded": {key: self._memory.keep(key) for key in self._memory.keys},
                         "runs_on": {key: self._memory.place(key) for key in self._memory.keys}},
            "loading_speech_model": self._loading_model(),
            "choices": {"voice": voice_names(), "voice_speed": SPEEDS, "speech_model": speech_models(),
                        "keep_loaded": [{"value": value, "name": name} for value, name in CHOICES.items()],
                        "runs_on": [{"value": value, "name": name} for value, name in PLACES.items()]},
        }

    def models(self) -> dict:
        card = model_memory.graphics_card()
        return {
            "models": self._memory.describe_all(),
            "graphics_card": None if card is None else {"name": card[0], "total_mb": card[1], "free_mb": card[2]},
            "warning": self._memory.too_much(card[1]) if card is not None else "",
        }

    # ---- changing ----

    def change(self, body: dict) -> dict:
        """Changes the settings named in `body`: all of them, or none when one is wrong."""
        changes = self._checked(body)
        done = threading.Event()
        trouble: list[Exception] = []

        def work() -> None:
            try:
                self._apply(changes)
            except Exception as error:
                trouble.append(error)
            finally:
                done.set()

        self._post(work)
        if not done.wait(APPLY_SECONDS):
            raise Refused(f"The {APP_NAME} window is busy and did not take the change in time. Read the settings before trying again.", 503)
        if trouble:
            raise trouble[0]
        return {"ok": True, **self.settings()}

    def _checked(self, body: dict) -> dict:
        unknown = [key for key in body if key not in SETTINGS]
        if unknown:
            raise Refused(f"Unknown setting: {', '.join(map(repr, unknown))}. These can be changed: {', '.join(SETTINGS)}.")
        if not body:
            raise Refused(f"Name at least one setting: {', '.join(SETTINGS)}.")
        changes = dict(body)
        if "voice" in body:
            changes["voice"] = current_name(body["voice"]) if isinstance(body["voice"], str) else body["voice"]
            if changes["voice"] not in voice_names():
                raise Refused(f"Unknown voice: {body['voice']!r}. Choose a name from GET /voices.")
        if "voice_speed" in body:
            speed = body["voice_speed"]
            if isinstance(speed, bool) or not isinstance(speed, int) or speed % SPEEDS["step"] or not SPEEDS["min"] <= speed <= SPEEDS["max"]:
                raise Refused(f"voice_speed is a percentage from {SPEEDS['min']} to {SPEEDS['max']} in steps of {SPEEDS['step']}, not {speed!r}.")
        if "speech_model" in body and body["speech_model"] not in speech_models():
            raise Refused(f"Unknown speech model: {body['speech_model']!r}. Choose a name from GET /settings, choices.speech_model.")
        if "keep_loaded" in body:
            changes["keep_loaded"] = self._checked_times(body["keep_loaded"])
        if "runs_on" in body:
            changes["runs_on"] = self._checked_places(body["runs_on"])
        return changes

    def _checked_times(self, times: object) -> dict[str, str]:
        """A program names only the models it means; the others keep their time."""
        if not isinstance(times, dict) or not times:
            raise Refused('keep_loaded is an object such as {"kokoro": "always"}.')
        for key, choice in times.items():
            self._known(key)
            if not isinstance(choice, str) or choice not in CHOICES:
                raise Refused(f"{choice!r} is not a time for {key}. Choose one of {', '.join(CHOICES)}.")
        return dict(times)

    def _checked_places(self, places: object) -> dict[str, str]:
        """A program names only the models it means; the others stay where they are."""
        if not isinstance(places, dict) or not places:
            raise Refused('runs_on is an object such as {"kokoro": "graphics card"}.')
        for key, place in places.items():
            self._known(key)
            if not isinstance(place, str) or place not in PLACES:
                raise Refused(f"{place!r} is not a place for {key}. Choose one of {', '.join(PLACES)}.")
            if place not in self._memory.places_of(key):
                raise Refused(f"{MODELS[key].title} cannot run on the {place}. {self._memory.describe(key)['place_note']}")
        return dict(places)

    def _known(self, key: object) -> str:
        if not isinstance(key, str) or key not in self._memory.keys:
            raise Refused(f"Unknown model: {key!r}. Choose one of {', '.join(self._memory.keys)}.")
        return key

    def load(self, body: dict) -> dict:
        """Loads a model now. Answers at once; the state says when it is loaded, or why it failed."""
        key = self._known(body.get("model"))
        self._memory.load(key)
        return {"ok": True, "model": self._memory.describe(key)}

    def unload(self, body: dict) -> dict:
        key = self._known(body.get("model"))
        if not self._memory.unload(key):
            raise Refused(f"{MODELS[key].title} is in use right now. Try again in a moment.", 409)
        return {"ok": True, "model": self._memory.describe(key)}
