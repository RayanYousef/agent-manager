"""Records the microphone and types the words at the text cursor while you speak.

Words appear as a live guess and are corrected in place (with Backspace) when the
finished sentence turns out different.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import wave
import winsound
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd
from pynput import keyboard

from clipboard import copy_text
from mic_bridge import real_microphone
from transcriber import SAMPLE_RATE, Transcriber

log = logging.getLogger("dictation")

STOP = object()
CANCEL = object()  # like STOP, but everything said is thrown away

PREVIEW_INTERVAL = 0.25  # seconds between live guesses
SLOW_GUESS_SECONDS = 1.5  # a guess that took longer (a game uses the graphics card) is the last one of this recording: the end would wait for the next
PREVIEW_SHARE = 2  # after a guess the model rests this many times as long as the guess took, so it stays free for the real work
TRAILING_PUNCTUATION = ".,!?;:"
# A recording stopped sooner than this is a double click by mistake: nothing is processed.
# This is only the starting value; the app sets `too_short_seconds` from the settings.
# Counted from the moment the microphone is open, so the start beep is not included.
TOO_SHORT_SECONDS = 0.7


class Dictation:
    """`on_state(recording)` and `on_sentence(text)` are called from background threads."""

    def __init__(
        self,
        transcriber: Transcriber,
        on_state: Callable[[bool], None],
        on_sentence: Callable[[str], None],
        on_error: Callable[[str], None],
        on_listen_start: Callable[[], None] = lambda: None,
        on_listen_stop: Callable[[], None] = lambda: None,
        on_finished: Callable[[str, bool], None] = lambda text, typed: None,
        on_cancelled: Callable[[bool], None] = lambda typed: None,
        on_processing: Callable[[bool], None] = lambda busy: None,
        on_words: Callable[[str], None] = lambda text: None,
        schedule_stop: Callable[[int, Callable[[], None]], None] | None = None,
    ) -> None:
        # `on_processing(True)` runs when recording stops and the last words are still being
        # worked out, `on_processing(False)` when that is done.
        self._on_processing = on_processing
        # `on_words(text)` gets everything heard so far in this recording, as it grows.
        self._on_words = on_words
        self.show_words = False  # True: keep guessing while speaking even when nothing is typed live
        # `on_cancelled(typed)` runs instead of `on_finished` when the recording was cancelled.
        self._on_cancelled = on_cancelled
        # `on_finished(whole text, typed)` runs after the last sentence of a recording.
        self._on_finished = on_finished
        self.typing = True  # False: the recording is only collected, not typed at the cursor
        self.live = True  # False: nothing is typed while speaking; the whole text is typed once at the end
        # `on_listen_start` runs once the microphone is open, `on_listen_stop` when it closes.
        self._on_listen_start = on_listen_start
        self._on_listen_stop = on_listen_stop
        self._transcriber = transcriber
        self.earlier_sound: Callable[[], np.ndarray] = lambda: np.zeros(0, dtype=np.float32)
        self.start_sound = True  # a short high tone when the microphone is open
        self._on_state = on_state
        self._on_sentence = on_sentence
        self._on_error = on_error
        self._typer = keyboard.Controller()
        self._audio: queue.Queue = queue.Queue()
        self._stream: sd.InputStream | None = None
        self._schedule_stop = schedule_stop  # run on the same thread as start, stop and cancel
        self._stop_pending = False
        self._worker: threading.Thread | None = None
        self._started = 0.0  # when the microphone opened for the current recording
        self.level = 0.0  # loudness of the microphone right now (0 to about 0.3 for speech)
        self.too_short_seconds = TOO_SHORT_SECONDS  # 0 turns the rule off
        self.stop_delay_ms = 0
        self._first_sentence = True
        self._spoken: list[str] = []
        self._typed = ""  # what is on screen for the sentence being spoken
        self._last_guess: list[str] = []  # words of the previous live guess
        # When set, the sound of the last recording is saved here, to examine a bad result.
        self.keep_sound_at: Path | None = None

    @property
    def recording(self) -> bool:
        return self._stream is not None

    @property
    def model(self) -> str:
        return self._transcriber.model

    def set_groq(self, fallback: bool, at_end: bool, chain: list[str] | None = None,
                 on_model: Callable[[str], None] | None = None, on_rest: Callable[[], None] | None = None) -> None:
        """Go down `chain` when the model fails; with a Groq model, send everything once at the end.

        `on_model` hears which model is in use whenever that changes, `on_rest` when `resting` changes.
        """
        self._transcriber.fallback = fallback
        self._transcriber.send_at_end = at_end
        if chain is not None:
            self._transcriber.chain = list(chain)
        if on_model is not None:
            self._transcriber.on_model = on_model
        if on_rest is not None:
            self._transcriber.on_rest = on_rest

    @property
    def resting(self) -> str:
        """Why the chosen model could not be loaded, or "". Until it can be, the fallbacks do its work."""
        return self._transcriber.resting

    def load_again(self) -> None:
        """Tries the chosen model again now, in the background."""
        self._transcriber.try_now()
        threading.Thread(target=self._transcriber.load_early, daemon=True).start()

    def hold_groq(self, seconds: float) -> None:
        """Groq's limit is used up: skip Groq models for `seconds`."""
        self._transcriber.hold_groq(seconds)

    def groq_works(self) -> None:
        self._transcriber.groq_works()

    def set_options(self, options: dict, on_trouble: Callable[[str], None] | None = None, words: list | None = None) -> bool:
        """The settings of the speech models changed. Returns whether the model in use must be loaded again for it.

        Everything else counts from the next sentence; how speech is found, from the next recording.
        `words` is the assistant's list of words to expect, used behind the owner's own.
        `on_trouble` hears the name of a model that could not work with its settings and uses its defaults.
        """
        if on_trouble is not None:
            self._transcriber.on_trouble = on_trouble
        return self._transcriber.needs_reload(options, words)

    @property
    def settings_refused(self) -> bool:
        return self._transcriber.settings_refused

    def use(self, transcriber: Transcriber) -> bool:
        """Switch to another speech model. Refused (False) while a recording is running.

        Models the owner keeps loaded stay, held by the new one.
        """
        if self.recording:
            return False
        if self._worker is not None:
            self._worker.join()  # the last recording is still being typed
        old, self._transcriber = self._transcriber, transcriber
        transcriber.adopt(old)
        return True

    # ---- the models in memory ----

    @property
    def busy(self) -> bool:
        """A recording is running, or being turned into text."""
        return self.recording or (self._worker is not None and self._worker.is_alive())

    def in_memory(self, name: str) -> bool:
        found = self._transcriber.find(name)
        return found is not None and found.in_memory

    def load(self, name: str) -> None:
        """Loads a speech model into memory. Takes seconds; not for the window's thread."""
        if name == self._transcriber.model:
            self._transcriber.ready()
        else:
            self._transcriber.hold(name).ready()

    def unload(self, name: str) -> bool:
        """Frees the memory of a speech model. False while it may be needed: it is asked again later."""
        found = self._transcriber.find(name)
        return found is None or not found.in_memory or (not self.busy and found.unload())

    def read_with(self, name: str, sound: np.ndarray) -> str:
        """The words of a sound with exactly this local model, whatever is chosen: no fallback, and no trace of it here.

        Raises when the model cannot be used. Takes seconds; not for the window's thread.
        """
        chosen = self._transcriber
        return (chosen if chosen.model == name else chosen.hold(name))._recognize_own(sound)

    def take(self, name: str, options: dict, words: list) -> Transcriber | None:
        """A model that is already loaded beside the one in use, to switch to it at once."""
        return self._transcriber.take(name, options, words)

    def close(self) -> None:
        """Stops the speech model's helper program, if it has one. Call when the app ends."""
        self._transcriber.close()

    def toggle(self, typing: bool = True) -> None:
        if self.recording:
            self.stop()
        else:
            self.start(typing)

    def start(self, typing: bool = True) -> None:
        if self.recording:
            return
        if self._worker is not None:
            self._worker.join()  # the last recording is still being typed
        self.typing = typing
        self._transcriber.reset()
        self._audio = queue.Queue()
        self._first_sentence = True
        self._spoken = []
        self._typed = ""
        self._last_guess = []
        self._worker = threading.Thread(target=self._work, args=(self._audio,), daemon=True)
        self._worker.start()
        if not self._transcriber.in_memory:
            # It was unloaded: load it while the user speaks, so the text comes nearly as fast as always.
            threading.Thread(target=self._transcriber.load_early, daemon=True).start()
        try:
            microphone = real_microphone()  # never the virtual cable, even if it is the default
            if microphone is None:
                # Without this the default device would be used, and that can be the silent cable.
                raise OSError("no microphone is connected")
            self._stream = sd.InputStream(
                device=microphone,
                # Lets Windows convert the microphone's own rate to the 16 kHz the model needs.
                extra_settings=sd.WasapiSettings(auto_convert=True),
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=self._transcriber.window_size,
                callback=self._on_audio,
            )
            # Sound from just before the click goes first, so a word started early is not cut.
            earlier = self.earlier_sound()
            if len(earlier):
                self._audio.put(earlier)
            self._stream.start()
        except Exception as error:
            log.exception("could not open the microphone")
            self._stream = None
            self._audio.put(STOP)
            winsound.Beep(300, 400)
            self._on_error(f"Could not open the microphone: {error}")
            return
        if self.start_sound:
            winsound.Beep(880, 120)
        self._call(self._on_listen_start)
        self._started = time.monotonic()
        self._on_state(True)

    def stop(self) -> None:
        stream = self._stream
        if stream is None or self._stop_pending:
            return
        if time.monotonic() - self._started < self.too_short_seconds:
            log.info("recording shorter than %.1f s: treated as a mistake and cancelled", self.too_short_seconds)
            self.cancel()
            return
        if self.stop_delay_ms <= 0 or self._schedule_stop is None:
            self._end(STOP, 520)
            return

        def finish() -> None:
            if self._stream is stream:  # Escape may have cancelled this recording already.
                self._end(STOP, 520)

        self._stop_pending = True
        self._schedule_stop(self.stop_delay_ms, finish)

    def cancel(self) -> None:
        """Stop and throw away what was said: nothing more is typed, copied or sent."""
        self._end(CANCEL, 260)

    def _end(self, mark: object, tone: int) -> None:
        stream, self._stream = self._stream, None
        self._stop_pending = False
        if stream is None:
            return
        stream.stop()
        stream.close()
        if mark is STOP:
            # Before the worker hears about the stop: it can finish within the beep below,
            # and "done" must never arrive before "busy".
            self._on_processing(True)
        self._audio.put(mark)
        self._call(self._on_listen_stop)
        winsound.Beep(tone, 120)
        self._on_state(False)

    def _call(self, hook: Callable[[], None]) -> None:
        try:
            hook()
        except Exception:
            log.exception("a listen hook failed")

    def _on_audio(self, indata, frames, time_info, status) -> None:
        sound = indata[:, 0].copy()
        self.level = float(np.sqrt(np.mean(sound * sound)))  # for the sound meter on screen
        self._audio.put(sound)

    def _work(self, audio: queue.Queue) -> None:
        next_preview = 0.0
        heard: list = []  # the raw sound of this recording
        try:
            while True:
                # Take everything that is waiting, so a slow moment never builds a backlog.
                chunks = [audio.get()]
                while True:
                    try:
                        chunks.append(audio.get_nowait())
                    except queue.Empty:
                        break
                sentences: list[str] = []
                if any(chunk is CANCEL for chunk in chunks):
                    self._transcriber.reset()
                    log.info("recording cancelled")
                    self._on_cancelled(self.typing)
                    return
                for chunk in chunks:
                    if chunk is STOP:
                        stopped = time.monotonic()
                        self._finish_sentences(sentences + self._transcriber.finish())
                        self._deliver(" ".join(self._spoken))
                        self._report(heard, time.monotonic() - stopped)
                        self._on_processing(False)
                        self._on_finished(" ".join(self._spoken), self.typing)
                        return
                    heard.append(chunk)
                    sentences += self._transcriber.feed(chunk)
                if sentences:
                    self._finish_sentences(sentences)
                elif not ((self.typing and self.live) or self.show_words):
                    pass  # nothing is shown while speaking, so do not spend time guessing
                elif (begun := time.monotonic()) >= next_preview:
                    self._preview(self._transcriber.partial())
                    now = time.monotonic()
                    slow = now - begun > SLOW_GUESS_SECONDS
                    next_preview = float("inf") if slow else now + max(PREVIEW_INTERVAL, PREVIEW_SHARE * (now - begun))
        except Exception as error:
            log.exception("transcription failed")
            self._on_processing(False)
            self._on_error(f"Transcription failed: {error}")

    def _report(self, heard: list, wait: float) -> None:
        """Writes one log line about the recording that just ended, and keeps its sound."""
        try:
            sound = np.concatenate(heard) if heard else np.zeros(0, dtype=np.float32)
            seconds = len(sound) / SAMPLE_RATE
            loud = float(np.abs(sound).max()) if len(sound) else 0.0
            # Share of the time the sound was above a whisper: tells a silent microphone from a bad model.
            active = float((np.abs(sound) > 0.02).mean()) if len(sound) else 0.0
            log.info(
                "recording ended: %.0f s of sound, loudest %.2f, %.0f%% above quiet, %d sentences, %d words, model %s, "
                "%.1f s to finish after stop, mode %s",
                seconds, loud, active * 100, len(self._spoken), len(" ".join(self._spoken).split()),
                self._transcriber.model, wait, "live" if self.live else "at the end" if self.typing else "send only",
            )
            if self.keep_sound_at is not None and len(sound):
                with wave.open(str(self.keep_sound_at), "wb") as file:
                    file.setnchannels(1)
                    file.setsampwidth(2)
                    file.setframerate(SAMPLE_RATE)
                    file.writeframes((np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes())
        except Exception:
            log.exception("could not write the report of the recording")

    def _lead(self) -> str:
        return "" if self._first_sentence else " "

    def _preview(self, guess: str | None) -> None:
        if not guess:
            self._last_guess = []
            return
        # Only type the words that came out the same in two guesses in a row. A word
        # that is still changing stays off the screen, so there is little to correct.
        guessed = guess.rstrip(TRAILING_PUNCTUATION).split()
        words = []
        for before, now in zip(self._last_guess, guessed):
            if before != now:
                break
            words.append(now)
        self._last_guess = guessed
        if not words:
            return
        target = self._lead() + " ".join(words)
        if self._typed.startswith(target):
            return  # never delete words only because the guess got shorter
        self._put(target)

    def _finish_sentences(self, sentences: list[str]) -> None:
        for sentence in sentences:
            self._put(self._lead() + sentence)
            self._typed = ""
            self._last_guess = []
            self._first_sentence = False
            self._spoken.append(sentence)
            self._on_sentence(sentence)

    def _deliver(self, text: str) -> None:
        """The recording is over: put the whole text on the clipboard, once.

        The clipboard is left alone while the user is still speaking. With live typing
        off, the text is then pasted in one go, so it appears at once and not key by key.
        A voice request (nothing typed) never touches the clipboard: the owner may have
        something there to show the program, such as a screenshot.
        """
        if not text or not self.typing:
            return
        copied = True
        try:
            copy_text(text)
        except OSError:
            copied = False
            log.exception("could not copy the text to the clipboard")
        if self.live:
            return
        if not copied:
            self._typer.type(text)  # slower, but the text still arrives
            return
        time.sleep(0.05)  # give Windows a moment to publish the new clipboard
        with self._typer.pressed(keyboard.Key.ctrl):
            # The letter "v" becomes Unicode text on layouts without a Latin V.
            self._typer.tap(keyboard.KeyCode.from_vk(0x56))  # Windows V key

    def _put(self, target: str) -> None:
        """Change the text on screen for the current sentence into `target`."""
        same = 0
        for old, new in zip(self._typed, target):
            if old != new:
                break
            same += 1
        if self.typing and self.live:
            for _ in range(len(self._typed) - same):
                self._typer.tap(keyboard.Key.backspace)
            self._typer.type(target[same:])
        self._typed = target
        self._on_words(" ".join(self._spoken + [target.strip()]))
