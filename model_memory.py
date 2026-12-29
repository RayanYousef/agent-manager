"""Which local models are held in memory, for how long, and whether they run on the processor or the graphics card.

The owner chooses for each model how long it stays loaded after it was used (settings: keep_loaded).
`ModelMemory` does the waiting, loading and unloading on its own thread. It knows nothing about how a
model works: the speaker and the speech-to-text part register a `Holder` for each of theirs.

Two models on the graphics card can be too much for it. Windows then moves parts of them to normal
memory and back all the time, and both become many times slower. So a model is loaded there only when
it fits (`make_room`).

The owner also chooses per model where it runs (settings: runs_on). A model that is to run on the graphics
card but does not fit, or fails there, runs in its other place when it has one (`load_on`), and the window says so.
"""
from __future__ import annotations

import contextlib
import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("model-memory")

AUTO, AFTER_USE, ALWAYS = "auto", "after-use", "always"
# What the owner can choose: the saved value and the name shown.
CHOICES = {AUTO: "Automatic", AFTER_USE: "Unload after use", "5-minutes": "5 minutes", "15-minutes": "15 minutes",
           "60-minutes": "1 hour", ALWAYS: "Always loaded"}
SECONDS = {AFTER_USE: 0, "5-minutes": 5 * 60, "15-minutes": 15 * 60, "60-minutes": 60 * 60}

PROCESSOR, CARD = "processor", "graphics card"
BUILT_IN = "built-in graphics"  # the small graphics chip inside the processor. It uses normal memory, so nothing of the card
PLACES = {PROCESSOR: "Processor", BUILT_IN: "Built-in graphics", CARD: "Graphics card"}  # the saved value and the name shown

LOADED, LOADING, NOT_LOADED, FAILED = "loaded", "loading", "not_loaded", "failed"
VOICE, SPEECH = "voice", "speech"

BUSY_SECONDS = 2  # a model that is being used is asked again this soon
ROOM_SECONDS = 60  # how often a model that did not fit on the graphics card is tried again
FAILURE_SECONDS = 5 * 60  # the same after any other failure
STAND_IN_SECONDS = 5 * 60  # how often a model that waits on the processor for the graphics card is tried there again
SPARE_MB = 100  # kept free on the graphics card beside what the model needs
OTHERS_MB = 1000  # what Windows, a browser and a game usually take of the graphics card


@dataclass(frozen=True)
class LocalModel:
    """One model that takes memory on this PC. Sizes were measured while working (GTX 1650, 25 December 2026)."""

    key: str  # its name in the settings and the API; for speech models the key in transcriber.SPEECH_MODELS
    title: str
    job: str  # VOICE or SPEECH
    memory_mb: int  # normal memory
    card_mb: int = 0  # memory of the graphics card; 0: it runs in its other place
    elsewhere: tuple[int, int] | None = None  # the same two in the other place, for a model that can run in both
    place_note: str = ""  # what the choice between the two means for this model, or why there is none
    other: str = PROCESSOR  # the place beside the graphics card

    @property
    def place(self) -> str:
        """Where it runs until the owner chooses."""
        return CARD if self.card_mb else self.other

    @property
    def places(self) -> tuple[str, ...]:
        return (self.other, CARD) if self.elsewhere else (self.place,)

    def needs(self, place: str) -> tuple[int, int]:
        """Normal memory and memory of the graphics card (MB) in that place."""
        return self.elsewhere if self.elsewhere and place != self.place else (self.memory_mb, self.card_mb)

    def size(self, place: str = "") -> str:
        """Where it runs and what it takes, in words."""
        memory, card = self.needs(place or self.place)
        if card:
            return f"Graphics card, about {card / 1024:.1f} GB, and {memory} MB of normal memory"
        return f"{PLACES[self.other]}, about {memory} MB of {'normal ' if self.other == BUILT_IN else ''}memory"


ONLY_PROCESSOR = "Its makers' program runs on the processor only. It is light, so it is quick there."
WHISPER_PLACES = "On the graphics card a sentence takes about 2 seconds. On the processor it takes 6 to 10."
MODELS = {model.key: model for model in (
    LocalModel("kokoro", "Kokoro", VOICE, 550, elsewhere=(1000, 1150),
               place_note="On the graphics card a short reply starts about four times sooner, but it takes 1.1 GB from games."),
    LocalModel("phonon", "Phonon", VOICE, 150, place_note=ONLY_PROCESSOR),
    # The sizes before "pocket": programs find the model of a voice by the first key its name starts with.
    LocalModel("pocket-2m", "Pocket-2M", VOICE, 70, place_note=ONLY_PROCESSOR),
    LocalModel("pocket-7m", "Pocket-7M", VOICE, 85, place_note=ONLY_PROCESSOR),
    LocalModel("pocket-18m", "Pocket-18M", VOICE, 110, place_note=ONLY_PROCESSOR),
    LocalModel("pocket", "Pocket TTS", VOICE, 270, place_note=ONLY_PROCESSOR),
    LocalModel("supertonic", "Supertonic (Arabic)", VOICE, 260, elsewhere=(830, 600),
               place_note="On the graphics card a sentence is ready in about half the time."),
    LocalModel("tiny-voca", "Tiny-Voca (Egyptian)", VOICE, 300, place_note="It is so light that a graphics card would not help."),
    LocalModel("omnivoice", "OmniVoice", VOICE, 2300, 1400, place_note="It is far too slow on a processor, so it runs on the graphics card only."),
    LocalModel("sensevoice", "SenseVoice", SPEECH, 320, elsewhere=(820, 150),
               place_note="It is not faster on the graphics card, so the processor is the better choice."),
    LocalModel("parakeet-tdt-v2", "Parakeet", SPEECH, 760, elsewhere=(1180, 600),
               place_note="It is not faster on the graphics card, so the processor is the better choice."),
    LocalModel("cohere-nano", "Cohere Transcribe Nano", SPEECH, 500, 450, elsewhere=(1000, 0), other=BUILT_IN,
               place_note="10 seconds of speech take 0.2 seconds on the graphics card, and half a second on the built-in graphics."),
    LocalModel("cohere-large", "Cohere Transcribe large", SPEECH, 500, 1750, elsewhere=(2300, 0), other=BUILT_IN,
               place_note="10 seconds of speech take 0.6 seconds on the graphics card, and 1.4 seconds on the built-in graphics."),
    LocalModel("tinyasr-arabic", "TinyASR Arabic", SPEECH, 90, place_note=ONLY_PROCESSOR),
    LocalModel("tinyasr-english", "TinyASR English", SPEECH, 75, place_note=ONLY_PROCESSOR),
    LocalModel("tinyasr", "TinyASR", SPEECH, 165, place_note=ONLY_PROCESSOR),
    LocalModel("whisper-large-v3-turbo", "Whisper large v3 turbo", SPEECH, 420, 1850, elsewhere=(1500, 0), place_note=WHISPER_PLACES),
    LocalModel("whisper-turbo-egyptian", "Whisper Egyptian", SPEECH, 420, 1850, elsewhere=(1500, 0), place_note=WHISPER_PLACES),
)}


NO_CARD = "The graphics card did not work"


class NoRoom(RuntimeError):
    """The model does not fit on the graphics card next to what is there now."""


def graphics_card() -> tuple[str, int, int] | None:
    """Name, total memory and free memory (MB) of the NVIDIA graphics card, or None without one."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            # Without a console the app has no input to hand on, and the tool then hangs.
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.strip().splitlines()[0]
        name, total, free = (part.strip() for part in out.split(","))
        return name.replace("NVIDIA GeForce ", ""), int(total), int(free)
    except Exception:
        return None


def clean(saved: object) -> dict[str, str]:
    """The saved choices without anything unknown, and without "auto", which is what a missing one means."""
    if not isinstance(saved, dict):
        return {}
    return {key: choice for key, choice in saved.items()
            if key in MODELS and isinstance(choice, str) and choice in CHOICES and choice != AUTO}


def clean_places(saved: object) -> dict[str, str]:
    """The saved places without anything unknown or impossible, and without each model's own default."""
    if not isinstance(saved, dict):
        return {}
    return {key: place for key, place in saved.items()
            if key in MODELS and isinstance(place, str) and place in MODELS[key].places and place != MODELS[key].place}


@dataclass
class Holder:
    """How one model is loaded and unloaded. Every part may be called from any thread.

    `load` returns False for "not possible yet, ask again soon". `unload` returns False while the model is used.
    """

    load: Callable[[], bool]
    unload: Callable[[], bool]
    loaded: Callable[[], bool]
    loading: Callable[[], bool] = lambda: False


class ModelMemory:
    def __init__(self, choices: object = None, card: Callable[[], tuple[str, int, int] | None] = graphics_card,
                 now: Callable[[], float] = time.monotonic, places: object = None) -> None:
        self._choices = clean(choices)
        self._places = clean_places(places)
        self._on: dict[str, str] = {}  # where each loaded model really is
        self._stand_in: dict[str, tuple[str, float]] = {}  # in the other place instead of the card: why, and until when
        self._moving: set[str] = set()  # loaded, but to be loaded again in the place the owner chose now
        # The models that can use the graphics card on this PC; None: every one that could.
        self.can_use_card: Callable[[str], bool] = lambda key: True
        self._card, self._now = card, now
        self._holders: dict[str, Holder] = {}
        self._used: dict[str, float] = {}  # when each model was last used, or loaded
        self._by_hand: set[str] = set()  # loaded with the button and not used yet: "after use" waits for a use
        self._asked: set[str] = set()  # to be loaded now, whatever the choice
        self._released: set[str] = set()  # unloaded with the button: "always" waits until it is used or chosen again
        self._loading: set[str] = set()
        self._failed: dict[str, str] = {}
        self._retry: dict[str, float] = {}
        self._wake = threading.Event()
        self._stopped = False
        self._thread: threading.Thread | None = None
        self.on_change: Callable[[], None] = lambda: None
        # The models the owner works with now: the chosen voice's and the chosen speech model.
        self.chosen: Callable[[], set[str]] = set

    # ---- what the speaker and the speech-to-text part tell ----

    def register(self, key: str, holder: Holder) -> None:
        self._holders[key] = holder

    def keep(self, key: str) -> str:
        return self._choices.get(key, AUTO)

    @property
    def choices(self) -> dict[str, str]:
        """What is saved: only the models that are not on "auto"."""
        return dict(self._choices)

    @property
    def keys(self) -> list[str]:
        return [key for key in MODELS if key in self._holders]

    # ---- where a model runs ----

    @property
    def places(self) -> dict[str, str]:
        """What is saved: only the models that are not in their default place."""
        return dict(self._places)

    def places_of(self, key: str) -> tuple[str, ...]:
        """Where a model can run on this PC."""
        places = MODELS[key].places
        return places if self.can_use_card(key) or CARD not in places else tuple(place for place in places if place != CARD) or places

    def place(self, key: str) -> str:
        """Where the owner wants a model."""
        place = self._places.get(key, MODELS[key].place)
        places = self.places_of(key)
        return place if place in places else places[0]

    def runs_on(self, key: str) -> str:
        """Where a model is now, or would be."""
        if key in self._on and key in self._holders and self._holders[key].loaded():
            return self._on[key]
        return MODELS[key].other if self._waits(key) else self.place(key)

    def _waits(self, key: str) -> bool:
        return key in self._stand_in and self._now() < self._stand_in[key][1]

    def place_message(self, key: str) -> str:
        """Why a model is not where the owner wants it, or ""."""
        return self._stand_in[key][0] if key in self._stand_in and self.place(key) == CARD else ""

    def load_on(self, key: str, load: Callable[[str], object], must: bool = False) -> object:
        """Loads a model with `load(place)`: where the owner wants it, else in its other place when it has one.

        With `must`, for the chosen speech model, more is unloaded to make room for it.
        """
        place, other = self.place(key), MODELS[key].other
        stands_in = other in self.places_of(key)
        if place == CARD and stands_in and self._waits(key):
            place = other
        if place == CARD:
            try:
                self.make_room(key, must=must, strict=stands_in)
                made = load(CARD)
                self._stand_in.pop(key, None)
                self._on[key] = CARD
                return made
            except Exception as error:
                if not stands_in:
                    raise
                log.warning("%s cannot run on the graphics card now (%s): it runs on the %s", key, error, other)
                self._stay_off(key, self._why(key, "There is no room on the graphics card" if isinstance(error, NoRoom) else NO_CARD))
        try:
            made = load(other)
        except Exception:
            self._stand_in.pop(key, None)  # it runs nowhere: the failure is what the window has to say
            raise
        self._on[key] = other
        return made

    def card_failed(self, key: str) -> bool:
        """A model failed while it worked. True: it was on the card and can be loaded again, in its other place."""
        if self._on.get(key) != CARD or MODELS[key].other not in self.places_of(key):
            return False
        self._stay_off(key, self._why(key, NO_CARD))
        return True

    @staticmethod
    def _why(key: str, trouble: str) -> str:
        return f"{trouble}, so it runs on the {MODELS[key].other} for now."

    def _stay_off(self, key: str, why: str) -> None:
        self._stand_in[key] = (why, self._now() + STAND_IN_SECONDS)
        self._wake.set()
        self.changed()

    def set_places(self, places: object) -> None:
        """The owner's choices changed: a loaded model moves at once, or as soon as it is not used."""
        before = {key: self.place(key) for key in self.keys}
        self._places = clean_places(places)
        for key in self.keys:
            if self.place(key) == before[key]:
                continue
            log.info("%s runs on: %s", key, PLACES[self.place(key)])
            self._stand_in.pop(key, None)
            self._retry.pop(key, None)
            self._failed.pop(key, None)
            if self._holders[key].loaded() and self._on.get(key) != self.place(key):
                self._moving.add(key)
            else:
                self._moving.discard(key)
        self._wake.set()
        self.changed()

    def _move(self, key: str) -> float:
        """Loads a model again in its place. Returns the seconds until it should be tried again, 0 for done."""
        holder = self._holders[key]
        if holder.loaded() and not holder.unload():
            return BUSY_SECONDS
        self._moving.discard(key)
        self._on.pop(key, None)
        self._asked.add(key)
        return 0

    def _try_card_again(self, key: str) -> float:
        """A model that waits in its other place goes to the card when there is room. Returns the seconds until the next look."""
        left = self._stand_in[key][1] - self._now()
        left = max(left, self._used.get(key, 0) + ROOM_SECONDS - self._now())  # not in the middle of a talk
        if left > 0:
            return left
        card = self._card()
        if card is not None and card[2] >= MODELS[key].needs(CARD)[1] + SPARE_MB:
            del self._stand_in[key]
            self._moving.add(key)
            return self._move(key)
        self._stand_in[key] = (self._stand_in[key][0], self._now() + STAND_IN_SECONDS)
        return STAND_IN_SECONDS

    def used(self, key: str) -> None:
        """The model just did something: its time starts again."""
        self._used[key] = self._now()
        self._by_hand.discard(key)
        self._released.discard(key)
        if self._failed.pop(key, None) is not None:
            self.changed()
        if self.keep(key) in SECONDS:
            self._wake.set()

    @contextlib.contextmanager
    def loading(self, key: str):
        """Around the loading of a model, so it shows as loading, and as failed when it raises."""
        self._loading.add(key)
        self._failed.pop(key, None)
        self.changed()
        try:
            yield
            self._used[key] = self._now()
        except Exception as error:
            self._failed[key] = str(error) or type(error).__name__
            raise
        finally:
            self._loading.discard(key)
            self.changed()

    def failed(self, key: str, message: str) -> None:
        self._failed[key] = message
        self.changed()

    def changed(self) -> None:
        try:
            self.on_change()
        except Exception:
            log.exception("the listener for the loaded models failed")

    def make_room(self, key: str, must: bool = False, strict: bool = False) -> None:
        """Call before `key` is loaded on the graphics card. Raises `NoRoom` when it does not fit.

        Models that are not needed now are unloaded for it. The chosen speech model never is, and one the
        owner keeps always loaded only for the chosen speech model. With `must` it raises only when `strict`.
        """
        need = MODELS[key].needs(CARD)[1] + SPARE_MB
        card = self._card()
        if card is None or card[2] >= need:
            return
        chosen = self.chosen()
        others = [other for other in self.keys if other != key and self.runs_on(other) == CARD and other not in chosen
                  and (self.keep(other) != ALWAYS or (must and key in chosen)) and self._holders[other].loaded()]
        for other in sorted(others, key=lambda other: (self.keep(other) == ALWAYS, self._used.get(other, 0))):
            if not self._holders[other].unload():
                continue
            log.info("%s was unloaded to make room for %s on the graphics card", other, key)
            self._retry[other] = self._now() + ROOM_SECONDS
            self.changed()
            for _ in range(10):  # Windows gives the memory back a moment later
                card = self._card()
                if card is None or card[2] >= need:
                    return
                time.sleep(0.2)
        if must and not strict:
            log.warning("%s does not fit on the graphics card (%d MB free): it will be slow", key, card[2])
            return
        raise NoRoom(f"Not enough free memory on the graphics card: {MODELS[key].title} needs {MODELS[key].needs(CARD)[1] / 1024:.1f} GB "
                     f"and {max(card[2], 0) / 1024:.1f} GB is free")

    # ---- what the owner and programs ask for ----

    def set_choices(self, choices: object) -> None:
        """The choices changed: they count at once."""
        before, self._choices = self._choices, clean(choices)
        now = self._now()
        for key in self.keys:
            if self.keep(key) == before.get(key, AUTO):
                continue
            log.info("%s stays loaded: %s", key, CHOICES[self.keep(key)])
            self._released.discard(key)
            self._retry.pop(key, None)
            self._failed.pop(key, None)
            self._used[key] = now
            if self.keep(key) == AUTO and key not in self.chosen() and self._holders[key].loaded():
                # Nothing else would ever unload it.
                threading.Thread(target=self.unload, args=(key,), name="model-unload", daemon=True).start()
        self._wake.set()
        self.changed()

    def load(self, key: str) -> None:
        """Loads a model now, in the background."""
        self._released.discard(key)
        self._retry.pop(key, None)
        self._failed.pop(key, None)
        if self._waits(key):  # asked for by hand: look at the card again
            del self._stand_in[key]
        if not self._holders[key].loaded():
            self._asked.add(key)
            self._by_hand.add(key)
        self._wake.set()
        self.changed()

    def unload(self, key: str) -> bool:
        """Unloads a model now. False while it is used."""
        self._asked.discard(key)
        if not self._holders[key].unload():
            return False
        self._released.add(key)
        self._failed.pop(key, None)
        self.changed()
        return True

    def state(self, key: str) -> tuple[str, str]:
        """(state, message) of a model. The message says why it failed."""
        holder = self._holders[key]
        if holder.loaded():
            return LOADED, ""
        if key in self._loading or key in self._asked or holder.loading():
            return LOADING, ""
        if key in self._failed:
            return FAILED, self._failed[key]
        return NOT_LOADED, ""

    def describe(self, key: str) -> dict:
        model, (state, message), place = MODELS[key], self.state(key), self.runs_on(key)
        memory_mb, card_mb = model.needs(place)
        note = model.place_note
        if len(self.places_of(key)) < len(model.places):
            note = "The files it needs to run on the graphics card are not installed. See docs/models.md."
        return {"model": key, "name": model.title, "job": model.job, "runs_on": place, "chosen_place": self.place(key),
                "can_run_on": list(self.places_of(key)), "place_message": self.place_message(key), "place_note": note,
                "memory_mb": memory_mb, "graphics_mb": card_mb, "keep_loaded": self.keep(key), "state": state,
                "message": message, "selected": key in self.chosen()}

    def describe_all(self) -> list[dict]:
        return [self.describe(key) for key in self.keys]

    def too_much(self, total_mb: int) -> str:
        """A warning when the models that are to stay loaded will hardly fit on the graphics card together."""
        kept = [MODELS[key] for key in self.keys if self.keep(key) == ALWAYS and self.place(key) == CARD]
        need = sum(model.needs(CARD)[1] for model in kept)
        if len(kept) < 2 or need + OTHERS_MB <= total_mb:
            return ""
        return (f"{' and '.join(model.title for model in kept)} need {need / 1024:.1f} GB together and your graphics card has "
                f"{total_mb / 1024:.1f} GB, which Windows and other programs use too. The ones that do not fit run elsewhere, or wait until there is room.")

    # ---- the thread ----

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="model-memory", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stopped = True
        self._wake.set()

    def _run(self) -> None:
        while not self._stopped:
            wait = None
            try:
                wait = self.tick()
            except Exception:
                log.exception("looking after the loaded models failed")
                wait = ROOM_SECONDS
            self._wake.wait(wait)
            self._wake.clear()

    def tick(self) -> float | None:
        """Does what is due now. Returns the seconds until something is due again, or None for nothing."""
        later: list[float] = []
        for key in self.keys:
            if self._stopped:
                return None
            holder, choice = self._holders[key], self.keep(key)
            again = 0.0
            if key in self._moving:
                again = self._move(key)
            elif key in self._stand_in and holder.loaded():
                again = self._try_card_again(key)
            if again:
                later.append(again)
            if holder.loaded():
                self._asked.discard(key)
                if choice in SECONDS and key not in (self._by_hand if choice == AFTER_USE else ()):
                    left = self._used.setdefault(key, self._now()) + SECONDS[choice] - self._now()
                    if left > 0:
                        later.append(left)
                    elif holder.unload():
                        log.info("%s was unloaded: its time was over", key)
                        self.changed()
                    else:
                        later.append(BUSY_SECONDS)
                continue
            wanted = key in self._asked or (choice == ALWAYS and key not in self._released)
            if not wanted or holder.loading():
                continue
            left = self._retry.get(key, 0) - self._now()
            if left <= 0:
                left = self._load_now(key, holder)
            if left:
                later.append(left)
        return min(later, default=None)

    def _load_now(self, key: str, holder: Holder) -> float:
        """Loads a model ahead of its use. Returns the seconds until it should be tried again, 0 for loaded."""
        try:
            if self.places_of(key) == (CARD,):
                self.make_room(key)
            if not holder.load():
                return BUSY_SECONDS
            self._asked.discard(key)
            self._used[key] = self._now()
            self.changed()
            return 0
        except Exception as error:
            wait = ROOM_SECONDS if isinstance(error, NoRoom) else FAILURE_SECONDS
            log.warning("%s could not be loaded ahead: %s", key, error)
            self._asked.discard(key)
            self._retry[key] = self._now() + wait
            self.failed(key, str(error) or type(error).__name__)
            return wait if self.keep(key) == ALWAYS else 0
