"""Teaching the owner's word by voice, and trying it out. Both run only after a button was pressed. No window in here, see teach_page.py.

Teaching: the owner says the word and a few sentences as asked. Only these takes are recorded, into `my-voice` beside the
settings. name_sound.py learns from them. Trying: ten tries go through the real listener (always_listening.py, `trial`), and
nothing is sent. A try is kept as text and numbers, only while the page shows it.
"""
from __future__ import annotations

import json
import logging
import math
import queue
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

import name_sound
from always_listening import LISTENING, LOADING, PAUSED, PROBLEM, RATE, AlwaysListening, Voices
from name_sound import ALONE, OTHER, SENTENCE
from names import APP_NAME
from sound_memory import SoundMemory
from strictness import LEVELS

log = logging.getLogger("teaching")

TRIES = 10
WAIT_SECONDS = 9  # for a voice, before it says that it found none
END_SECONDS = 0.6  # a silence that ends a take
LONGEST_SECONDS = 9
BEFORE_SECONDS, AFTER_SECONDS = 0.5, 0.2  # kept around a take
QUIET, LOUD = 0.012, 0.985  # the loudest sample of a take: below it is hardly heard, above it the microphone is overdriven
SLOW_SECONDS = 0.6  # the owner's wish is a reaction within about half a second
PAUSE_SECONDS = 0.5  # between two prompts

HOW = (("the way you always say it", 3), ("quickly", 2), ("quietly", 2), ("louder", 2), ("from further away, about two metres", 2))
SENTENCES = ("{}, what time is it?", "يا {}، شغل التايمر", "Okay {}, open the last session", "{}، افتحلي آخر رسالة")
OTHERS = ("I will finish this later today", "حاضر يا فندم، تحت أمرك", "Can you send me the file, please?", "فاهم، تمام، خلاص نعمله بكرة", "That was fantastic, thank you")  # two sound a little like the name most used


def prompts(word: str) -> list[tuple[str, str, str]]:
    """(kind, what to say, how) for each take."""
    return ([(ALONE, word, how) for how, times in HOW for _ in range(times)] + [(SENTENCE, text.format(word), "as one sentence") for text in SENTENCES]
            + [(OTHER, text, "this one is without your word, so that it learns the difference") for text in OTHERS])


@dataclass
class View:
    """What the page shows now."""
    step: str = "idle"  # idle, take, learning, try, done
    say: str = ""  # what the owner is to say
    how: str = ""
    count: str = ""
    note: str = ""
    tone: str = "checking"
    tries: list[str] = field(default_factory=list)
    repair: str = ""  # "easily" or "teach": what the button offers


def trouble(kind: str, sound: np.ndarray) -> str:
    """Why a take cannot be used, or ""."""
    top = float(np.abs(sound).max()) if len(sound) else 0.0
    if top < QUIET:
        return "That was too quiet. Say it again, a little louder."
    if top > LOUD:
        return "That was too loud for the microphone. Say it again, a little softer."
    begin, end = name_sound.edges(sound)
    seconds = (end - begin) / RATE
    if seconds < 0.2:
        return "That was only a short noise. Say it again."
    if kind == ALONE and seconds > 1.7:
        return "That was longer than your word. Say only the word."
    return ""


def percent(sure: float) -> int:
    return round(100 / (1 + math.exp(-max(-30.0, min(30.0, sure)))))


def line(number: int, tried: dict, least: float) -> str:
    """One try, for the list. `least`: how sure it must be."""
    what, sure, text = tried["what"], tried.get("sure"), tried.get("text", "")
    how = f", {percent(sure)}% sure" if sure is not None and sure > -99 else ""
    read = f", understood “{text}”" if text else ""
    if what == "heard":
        return f"{number}.  Heard{how}{read}, {max(0.0, tried['seconds']):.1f} s after the word"
    if what == "missed":
        needed = f" (it needs {percent(least)}%)" if how else ""
        return f"{number}.  Missed: there was a voice, but not your word{how}{needed}{read}"
    return f"{number}.  Missed: " + {"deaf": f"{APP_NAME} itself was speaking, and it does not listen then",
                                     "stranger": f"it sounded like your word{how}, but not like your voice",
                                     "paused": tried.get("why") or "it was paused"}.get(what, "no voice was found. Too quiet, or nothing was said")


def times(number: int) -> str:
    return "once" if number == 1 else f"{number} times"


def conclusion(tries: list[dict], least: float, taught: bool) -> tuple[str, str, str]:
    """(what the test found, tone, the repair to offer)."""
    if not tries:
        return "Stopped before the first try.", "checking", ""
    count = {what: [each for each in tries if each["what"] == what] for what in ("heard", "missed", "stranger", "silent", "deaf", "paused")}
    heard, late = count["heard"], [each["seconds"] for each in count["heard"]]
    parts = [f"{len(heard)} of {len(tries)} heard"]
    if late:
        parts[0] += f", on average {max(0.0, sum(late) / len(late)):.1f} s after the word"
    repair = ""
    if missed := count["missed"]:
        read = list(dict.fromkeys(each["text"] for each in missed if each.get("text")))[:3]
        parts.append(f"{times(len(missed))} there was a voice but it was not taken for your word" + (f" (understood as {', '.join(f'“{each}”' for each in read)})" if read else ""))
        near = [each for each in missed if each.get("sure") is not None and each["sure"] > LEVELS[0].sure]
        repair = "easily" if taught and least > LEVELS[0].sure and len(near) * 2 >= len(missed) else "teach"
    if count["stranger"]:
        parts.append(f"{times(len(count['stranger']))} it was your word, but not like your voice. If that was you, teach it again, or switch off Only my voice")
        repair = repair or "teach"
    if count["silent"]:
        parts.append(f"{times(len(count['silent']))} no voice was found: too quiet or too far away")
    if count["deaf"]:
        parts.append(f"{times(len(count['deaf']))} {APP_NAME} was speaking itself")
    if count["paused"]:
        parts.append(f"{times(len(count['paused']))} it was paused: {count['paused'][0].get('why', '')}")
    if late and sum(late) / len(late) > SLOW_SECONDS:
        parts.append("it reacts slowly" + ("; the PC may be busy" if taught else ", because it turns your words into text first"))
        repair = repair or ("" if taught else "teach")
    tone = "ok" if len(heard) >= 0.9 * len(tries) else "warning" if len(heard) >= len(tries) / 2 else "problem"
    return ". ".join(part[0].upper() + part[1:] for part in parts) + ".", tone, repair


def learned_message(word: str, result: dict) -> tuple[str, str]:
    """What the teaching brought. The sentences and the other talk were tried before it learned from them."""
    good = result["sentences_heard"] >= result["sentences"] - 1 and not result["others_heard"]
    return (f"“{word}” is learned from your voice, and used from now on. Before it had learned from your sentences it already found the word in "
            f"{result['sentences_heard']} of {result['sentences']}, and took {result['others_heard']} of {result['others']} other sentences for it. "
            + ("Press Test my word to try it." if good else "Test it now; if it misses you, teach it once more, closer to how you really speak.")), "ok" if good else "warning"


class Takes:
    """Waits for one thing that is said, in the microphone's memory."""

    def __init__(self, memory: SoundMemory, voices: Voices, stopped: threading.Event, deaf: Callable[[], bool]) -> None:
        self._memory, self._voices, self._stopped, self._deaf = memory, voices, stopped, deaf

    def next(self, skip: threading.Event) -> np.ndarray | None:
        """The sound of it, or None: nobody spoke, or `skip` or the end was asked for."""
        self._voices.reset()
        seen = self._memory.total
        rest, begin, last, started = np.zeros(0, np.float32), None, 0, seen
        while not self._stopped.wait(0.04) and not skip.is_set():
            sound, now = self._memory.since(seen)
            seen = now
            if self._deaf():  # Voice Hub speaks: that is not the owner
                self._voices.reset()
                rest, begin, started = rest[:0], None, now
                continue
            sound = np.concatenate([rest, sound])
            whole = len(sound) - len(sound) % self._voices.size
            rest = sound[whole:]
            for at in range(0, whole, self._voices.size):
                place = now - len(sound) + at + self._voices.size
                if self._voices.speaking(sound[at:at + self._voices.size]):
                    begin, last = place if begin is None else begin, place
            if begin is None and now - started > WAIT_SECONDS * RATE:
                return None
            if begin is not None and (now - last > END_SECONDS * RATE or now - begin > LONGEST_SECONDS * RATE):
                first = max(started, begin - int((BEFORE_SECONDS + 0.25) * RATE))  # speech is noticed 0.25 s late
                taken, end = self._memory.since(first)
                return taken[:max(0, len(taken) - (end - last) + int(AFTER_SECONDS * RATE))]
        return None


class Teaching:
    """The guided steps. One thing at a time, on a thread of its own; `show` gets a `View` from there."""

    def __init__(self, folder: Path, listening: AlwaysListening, memory: SoundMemory, voices: Callable[[], Voices], speaking: Callable[[], bool],
                 show: Callable[[View], None], ended: Callable[[bool], None]) -> None:
        """`ended(learned)` is called on that thread at the end, whatever happened."""
        self.folder = folder
        self._new = folder.with_name(folder.name + "-new")
        self._listening, self._memory, self._voices, self._speaking = listening, memory, voices, speaking
        self._show, self._ended = show, ended
        self._stopped, self._again = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def has_takes(self) -> bool:
        return self.folder.is_dir() or self._new.is_dir()

    def teach(self, word: str) -> None:
        self._begin(self._teach, word)

    def test(self, taught: bool) -> None:
        self._begin(self._test, taught)

    def _begin(self, work: Callable, what: object) -> None:
        if self.busy:
            return
        self._stopped.clear()
        self._again.clear()

        def run() -> None:
            learned = False
            try:
                learned = bool(work(what))
            except Exception as error:
                log.exception("teaching or testing the word failed")
                self._show(View("done", note=f"That did not work: {error}", tone="problem"))
            finally:
                self._listening.held, self._listening.trial = False, None
                self._ended(learned)
        self._thread = threading.Thread(target=run, name="teaching", daemon=True)
        self._thread.start()

    def again(self) -> None:
        """The last take is thrown away and asked for once more."""
        self._again.set()

    def stop(self) -> None:
        self._stopped.set()

    def close(self) -> None:
        self.stop()
        if self._thread is not None:
            self._thread.join(3)

    def forget(self) -> None:
        """Deletes the owner's takes and what was learned from them."""
        for folder in (self.folder, self._new):
            if folder.is_dir():
                shutil.rmtree(folder)
        log.info("the recordings of the owner's word were deleted")

    # ---- teaching ----

    def _teach(self, word: str) -> bool:
        self._listening.held = True
        if self._new.is_dir():
            shutil.rmtree(self._new)  # of a teaching that was not finished
        self._new.mkdir(parents=True)
        asked, takes = prompts(word), []
        listen = Takes(self._memory, self._voices(), self._stopped, self._speaking)
        note, tone = "Speak when you are ready. It goes on by itself.", "checking"
        while len(takes) < len(asked) and not self._stopped.is_set():
            kind, say, how = asked[len(takes)]
            self._show(View("take", say, how, f"{len(takes) + 1} of {len(asked)}", note, tone))
            sound = listen.next(self._again)
            if self._again.is_set():
                self._again.clear()
                if takes:
                    takes.pop()
                note, tone = "Say the last one again.", "checking"
                continue
            if self._stopped.is_set():
                break
            problem = "I did not hear a voice. Say it when you are ready." if sound is None else trouble(kind, sound)
            if problem:
                note, tone = problem, "warning"
                continue
            file = f"take-{len(takes) + 1:02}.wav"
            name_sound.save_take(self._new / file, sound)
            takes.append({"file": file, "kind": kind, "say": say})
            note, tone = "Good. Now the next one.", "ok"
            log.info("teaching: take %d of %d", len(takes), len(asked))  # tools/restart.py waits while the log is written to
            self._stopped.wait(PAUSE_SECONDS)
        if self._stopped.is_set():
            shutil.rmtree(self._new)
            self._show(View("done", note="Stopped. These recordings were deleted, and nothing has changed."))
            return False
        self._listening.held = False
        (self._new / name_sound.TAKES).write_text(json.dumps({"word": word, "takes": takes}, ensure_ascii=False), encoding="utf-8")
        self._show(View("learning", note="Learning. This takes up to a minute."))
        begun = time.monotonic()
        result = name_sound.teach(self._new, lambda step: self._show(View("learning", note=f"{step}. This takes up to a minute.")), self._stopped)
        if self.folder.is_dir():
            shutil.rmtree(self.folder)
        self._new.rename(self.folder)
        log.info("the owner's word was learned in %.0f s: %s", time.monotonic() - begun, result)
        self._show(View("done", note=learned_message(word, result)[0], tone=learned_message(word, result)[1]))
        return True

    # ---- trying it ----

    def _test(self, taught: bool) -> bool:
        listening, results = self._listening, queue.Queue()
        end = time.monotonic() + 40
        while listening.state in (LOADING, "off") and time.monotonic() < end and not self._stopped.is_set():
            self._show(View("try", note="Getting ready..."))
            self._stopped.wait(0.3)
        if listening.state == PROBLEM:
            raise RuntimeError(listening.why)
        tries, lines = [], []
        listening.trial = results.put
        word = listening.call.word
        while len(tries) < TRIES and not self._stopped.is_set():
            while not results.empty():
                results.get_nowait()
            self._show(View("try", word, "Nothing is sent. Wait for each result", f"{len(tries) + 1} of {TRIES}", "Say it now.", "checking", list(lines)))
            end, tried = time.monotonic() + WAIT_SECONDS, None
            while tried is None and time.monotonic() < end and not self._stopped.is_set():
                try:
                    tried = results.get(timeout=0.1)
                except queue.Empty:
                    if listening.state == PAUSED:
                        tried = {"what": "paused", "why": listening.why}
            if self._stopped.is_set():
                break
            tried = tried or {"what": "silent"}
            tries.append(tried)
            lines.append(line(len(tries), tried, listening.strictness.sure))
            good = tried["what"] == "heard"
            self._show(View("try", word, "Nothing is sent. Wait for each result", f"{len(tries)} of {TRIES}", "Heard." if good else "Missed.",
                            "ok" if good else "warning", list(lines)))
            log.info("testing the word: try %d of %d", len(tries), TRIES)
            self._stopped.wait(1.0)
        note, tone, repair = conclusion(tries, listening.strictness.sure, taught)
        log.info("the word was tried: %d of %d heard, %s", sum(each["what"] == "heard" for each in tries), len(tries),
                 [(each["what"], round(each.get("seconds", 0), 2), each.get("sure")) for each in tries])
        self._show(View("done", note=note, tone=tone, tries=lines, repair=repair))
        return False
