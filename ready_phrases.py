"""Short phrases whose sound is kept ready, so that one can be heard at once.

A program names the phrases it says often, such as "On it.", with POST /phrases. Their sound is made ahead,
one at a time and only while nothing else happens: nobody speaks, nothing is recorded, and the model of the
voice is in memory already. It is kept for the voice and the speed of now, and made again when those change.
It looks only when it is told to (`look`), and while something waits for a quiet moment: with all ready it sleeps.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Callable

import groq

if TYPE_CHECKING:
    import numpy as np

    from speaker import Speaker

log = logging.getLogger("ready-phrases")

LOOK_SECONDS = 2.0  # how often it looks for a quiet moment, while there is something to make
QUIET_SECONDS = 3.0  # nothing was spoken, made or recorded for this long
PAUSE_SECONDS = 1.0  # between two phrases, so the processor is never kept busy
MOST_PHRASES, MOST_LETTERS = 100, 200


def clean_phrases(body: object) -> list[str]:
    """The phrases of POST /phrases. Raises ValueError with what to fix."""
    phrases = body.get("phrases") if isinstance(body, dict) else None
    if not isinstance(phrases, list) or not all(isinstance(phrase, str) for phrase in phrases):
        raise ValueError('send {"phrases": ["On it.", "One moment."]}')
    if len(phrases) > MOST_PHRASES:
        raise ValueError(f"at most {MOST_PHRASES} phrases can be kept ready")
    if any(len(phrase) > MOST_LETTERS for phrase in phrases):
        raise ValueError(f"a phrase has at most {MOST_LETTERS} letters")
    return list(dict.fromkeys(" ".join(phrase.split()) for phrase in phrases if phrase.strip()))


class ReadyPhrases:
    def __init__(self, speaker: Speaker) -> None:
        self._speaker = speaker
        self.recording: Callable[[], bool] = lambda: False  # whether the owner is speaking, or their words are being read
        self._phrases: list[str] = []
        self._own: list[str] = []  # Voice Hub's own, whatever the programs want
        self._voice: str | None = None  # None: the chosen voice
        self._sounds: dict[tuple[str, float, str], tuple[np.ndarray, int] | None] = {}  # None: it could not be made
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy_at = 0.0

    def want(self, phrases: list[str], voice: str | None = None) -> int:
        """Keep these ready from now on, instead of the ones before. Returns how many are ready already."""
        with self._lock:
            self._phrases, self._voice = list(phrases), voice
        self._begin()
        missing = {phrase for _voice, _speed, phrase in self._missing()}
        return sum(phrase not in missing for phrase in phrases)

    def want_own(self, phrases: list[str]) -> None:
        """Voice Hub says these itself, in the voice of the program's phrases. They come first."""
        with self._lock:
            self._own = list(phrases)
        self._begin()

    def _begin(self) -> None:
        with self._lock:
            if self._thread is None and (self._phrases or self._own):
                self._thread = threading.Thread(target=self._work, name="ready-phrases", daemon=True)
                self._thread.start()
        self._wake.set()

    def look(self) -> None:
        """The voice or the speed changed, or a voice model was used and may be in memory now."""
        self._wake.set()

    def own(self, phrase: str) -> tuple[str, np.ndarray, int] | None:
        """The voice, the sound and its rate of one of Voice Hub's own phrases, when it is ready."""
        voice, speed, _phrase = self._key(phrase)
        made = self.find(phrase, voice, speed)
        return None if made is None else (voice, *made)

    def find(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int] | None:
        """The sound of `text` in exactly this voice and speed, when it is ready."""
        with self._lock:
            return self._sounds.get((voice, speed, text))

    def _key(self, phrase: str) -> tuple[str, float, str]:
        speaker = self._speaker
        return speaker.reads(phrase, speaker.voice if self._voice is None else self._voice), speaker.speed, phrase

    def _missing(self) -> list[tuple[str, float, str]]:
        """What still has to be made for the voice of now. Sounds of another voice are forgotten."""
        with self._lock:
            keys = [self._key(phrase) for phrase in dict.fromkeys(self._own + self._phrases)]
            self._sounds = {key: self._sounds[key] for key in keys if key in self._sounds}
            return [key for key in keys if key not in self._sounds and not groq_voice(key[0])]

    def _good_moment(self) -> bool:
        if self._speaker.busy or self._speaker.making or self.recording():
            self._busy_at = time.monotonic()
            return False
        return time.monotonic() - self._busy_at >= QUIET_SECONDS

    def _work(self) -> None:
        waits = False
        while True:
            self._wake.wait(LOOK_SECONDS if waits else None)
            self._wake.clear()
            try:
                waits = self.make_some()
            except Exception:
                waits = False
                log.exception("could not keep the phrases ready")

    def make_some(self) -> bool:
        """Makes what is missing, as long as nothing else happens. Returns whether something waits for a quiet moment."""
        made, waits, not_loaded = 0, False, set()
        while missing := [key for key in self._missing() if key[0] not in not_loaded]:
            waits = not self._good_moment()
            if waits:
                break
            if self._make(missing[0]):
                made += 1
                time.sleep(PAUSE_SECONDS)
            else:
                not_loaded.add(missing[0][0])
        if made:
            log.info("%d phrases were made ready", made)
        return waits

    def _make(self, key: tuple[str, float, str]) -> bool:
        """False when the model is not in memory: it is not loaded for this."""
        voice, speed, phrase = key
        try:
            sound = self._speaker.make_ahead(phrase, voice, speed)
        except Exception:
            log.exception("the phrase could not be made ready")
            sound = None
        else:
            if sound is None:
                return False
        with self._lock:
            self._sounds[key] = sound  # also a failure, so it is not tried over and over
        return True


def groq_voice(voice: str) -> bool:
    return voice.partition(": ")[0] in groq.VOICE_MODELS
