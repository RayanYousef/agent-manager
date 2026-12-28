"""The owner's list of everything that started a request, or sounded like the word (wake_page.py shows it).

One record each: when, by the word or by a button, how sure it was, how much the voice was like the owner's, which programs used
the microphone, the program in front, what became of it, and the owner's own mark "this was not for you" (or a `guess`, judged from its text by an agent). With these, a rule
against false starts can be tried on real cases (`Call.doubted` in calling.py was found that way).

    wakes/2026-12-28.jsonl    one file a day. A line is a record, or what became of one: {"id": ..., "became": "sent"}
    wakes/clips/<id>.wav      the word itself, two seconds at most, only in the owner's voice
    wakes/marked.jsonl        of marked records only the numbers, after their day was deleted
    wakes/held.json           the texts of requests that were not sent, until they are, for KEEP_HELD_DAYS at most

Other people may be near, so it keeps little: nothing from before the word, no sound of a voice that is not the owner's, the title
of no window. Text is only kept of requests that were sent, and for a short time of those that were held back, so that a restart
loses none of the owner's words; of others a few words around the word. After KEEP_DAYS the day is deleted, with its texts and clips. Nothing leaves this PC, and nothing here looks at a clock: it works when something was heard.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import uuid
import wave
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("wake-log")

KEEP_DAYS = 14
KEEP_HELD_DAYS, MOST_HELD = 3, 20  # it may be talk between people, so not for long
CLIP_RATE, MOST_CLIP_SECONDS = 16000, 3
MOST_TEXT = 2000
WORD, BUTTON = "word", "button"  # what started it
SENT, CANCELLED, NOTHING, STOPPED, IGNORED, EMPTY, SWITCHED_OFF = "sent", "cancelled", "nothing", "stopped", "ignored", "empty", "switched-off"
RIGHT, WRONG = "for-me", "not-for-me"  # the owner's mark, seen from the assistant
NUMBERS = ("at", "how", "sure", "peak", "alike", "over", "since", "mic", "became", "why", "level", "written", "guess", "mark")  # what stays of a marked record


def day_of(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000).strftime("%Y-%m-%d")


def few_words(text: str, place: tuple[int, int] | None, before: int = 3, after: int = 4) -> str:
    """The word as it was written, with a few words around it, or only the first words when it is not there."""
    words = text.split()
    if place is None:
        first, last = 0, before + after
    else:
        at, end = len(text[:place[0] + 1].split()) - 1, len(text[:place[1]].split())
        first, last = max(0, at - before), end + after
    return ("… " if first else "") + " ".join(words[first:last]) + (" …" if last < len(words) else "")


class WakeLog:
    """Called from any thread. Files are written on a thread of its own, which exists only once there is something to write."""

    def __init__(self, folder: Path, *, on_change: Callable[[], None] = lambda: None, about_now: Callable[[], dict] = dict,
                 now: Callable[[], float] = time.time) -> None:
        """`about_now`: the programs on the microphone and the one in front, {"mic": [...], "front": "..."}. Asked on that thread."""
        self._folder, self._on_change, self._about_now, self._now = folder, on_change, about_now, now
        self.keep_clips = True
        self._lock = threading.RLock()
        self._days: dict[str, dict[str, dict]] = {}  # today, and the day that was looked at last
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._cases: dict[str, list[dict]] = {}  # by file, see `cases`
        self._held_back: dict[str, dict] | None = None  # held.json, once it was needed
        self._tidied = ""  # the day old files were last looked for

    # ---- what happened ----

    def add(self, how: str, sound: np.ndarray | None = None, **facts) -> str:
        """A new record. Returns its id."""
        at = int(self._now() * 1000)
        record = {"id": uuid.uuid4().hex[:12], "at": at, "how": how, **{key: value for key, value in facts.items() if value is not None}}
        with self._lock:
            self._day(day_of(at))[record["id"]] = record
            self._cases.pop(day_of(at), None)
        clip = sound[-MOST_CLIP_SECONDS * CLIP_RATE:] if self.keep_clips and sound is not None and len(sound) else None
        self._do(lambda: self._write_new(record, clip))
        return record["id"]

    def set(self, record_id: str, **facts) -> None:
        """What became of it, or the owner's mark."""
        with self._lock:
            found = self.get(record_id)
            if found is None:
                return
            found.update(facts)
            day = day_of(found["at"])
            self._cases.pop(day, None)
        self._do(lambda: self._append(day, {"id": record_id, **facts}))
        self._on_change()

    # ---- the texts of requests that were not sent ----

    def hold(self, record_id: str, text: str) -> None:
        with self._lock:
            held = self._held()
            held[record_id] = {"at": int(self._now() * 1000), "text": text}
            while len(held) > MOST_HELD:
                held.pop(next(iter(held)))
        self._do(self._write_held)

    def held(self, record_id: str) -> str:
        """The whole text, or "" when it was sent, or is too old."""
        with self._lock:
            return self._held().get(record_id, {}).get("text", "")

    def release(self, record_id: str) -> str:
        """The same, and it is held no longer."""
        with self._lock:
            found = self._held().pop(record_id, None)
        if found is None:
            return ""
        self._do(self._write_held)
        return found["text"]

    def _held(self) -> dict[str, dict]:
        """With the lock."""
        if self._held_back is None:
            try:
                self._held_back = dict(json.loads((self._folder / "held.json").read_text("utf-8")))
            except FileNotFoundError:
                self._held_back = {}
            except (OSError, ValueError):
                log.exception("the requests that were not sent could not be read")
                self._held_back = {}
        oldest = (self._now() - KEEP_HELD_DAYS * 86400) * 1000
        for record_id in [record_id for record_id, each in self._held_back.items() if each["at"] < oldest]:
            del self._held_back[record_id]
        return self._held_back

    def _write_held(self) -> None:
        with self._lock:
            held = json.dumps(self._held(), ensure_ascii=False) if self._held() else ""
        file = self._folder / "held.json"
        if not held:
            file.unlink(missing_ok=True)
            return
        self._folder.mkdir(parents=True, exist_ok=True)
        new = file.with_suffix(".new")
        new.write_text(held, "utf-8")
        os.replace(new, file)  # whole or not at all, also when the PC goes off

    # ---- to look at ----

    def get(self, record_id: str) -> dict | None:
        with self._lock:
            return next((records[record_id] for records in self._days.values() if record_id in records), None)

    def day(self, day: str = "") -> list[dict]:
        """The records of this day, the newest first. Without a day: today."""
        with self._lock:
            return sorted((dict(record) for record in self._day(day or self.today).values()), key=lambda record: -record["at"])

    @property
    def today(self) -> str:
        return day_of(int(self._now() * 1000))

    def cases(self, known: Callable[[dict], bool | None]) -> list[dict]:
        """The numbers of all kept records of the word of which it is `known` whether the owner called. For strictness.py.

        A day is read once, and again only after something in it changed.
        """
        with self._lock:
            for file in [*self._files(), self._folder / "marked.jsonl"]:
                if file.stem not in self._cases:
                    records = self._read_marked(file) if file.stem == "marked" else self._days.get(file.stem) or self._read(file)
                    self._cases[file.stem] = [{key: record[key] for key in NUMBERS if key in record} for record in records.values()
                                              if record["how"] == WORD and record.get("sure") is not None and known(record) is not None]
            return [case for cases in self._cases.values() for case in cases]

    def days(self) -> list[str]:
        """Today, and every earlier day that is still kept, the newest first."""
        return sorted({self.today, *(file.stem for file in self._files())}, reverse=True)

    def clip(self, record_id: str) -> Path | None:
        file = self._folder / "clips" / f"{record_id}.wav"
        return file if file.is_file() else None

    # ---- deleting ----

    def forget_clips(self) -> None:
        """The owner wants no clips any more."""
        self._do(lambda: [file.unlink(missing_ok=True) for file in self._folder.glob("clips/*.wav")])
        self._do(self._on_change)

    def forget_all(self) -> None:
        def work() -> None:
            with self._lock:
                self._days.clear()
                self._cases.clear()
                self._held_back = {}
            self._write_held()
            for file in [*self._files(), *self._folder.glob("clips/*.wav"), self._folder / "marked.jsonl"]:
                file.unlink(missing_ok=True)
            self._on_change()
        self._do(work)

    def tidy(self) -> None:
        """Deletes what is older than KEEP_DAYS. Comes with the start and with the first record of a day."""
        self._do(self._tidy)

    def _tidy(self) -> None:
        self._tidied = self.today
        if (self._folder / "held.json").exists():
            self._write_held()
        oldest = (date.fromisoformat(self.today) - timedelta(days=KEEP_DAYS)).isoformat()
        for file in self._files():
            if file.stem < oldest:
                marked = [{key: record[key] for key in NUMBERS if key in record} for record in self._read(file).values() if record.get("mark")]
                if marked:
                    with open(self._folder / "marked.jsonl", "a", encoding="utf-8") as kept:
                        kept.writelines(json.dumps(record) + "\n" for record in marked)
                file.unlink(missing_ok=True)
                with self._lock:
                    self._cases.pop(file.stem, None)
                    self._cases.pop("marked", None)
        limit = self._now() - KEEP_DAYS * 86400
        for file in self._folder.glob("clips/*.wav"):
            if file.stat().st_mtime < limit:
                file.unlink(missing_ok=True)

    # ---- files ----

    def _files(self) -> list[Path]:
        return list(self._folder.glob("????-??-??.jsonl"))

    def _day(self, day: str) -> dict[str, dict]:
        """With the lock. Only today and one other day stay in memory."""
        if day not in self._days:
            today = self.today
            self._days = {known: records for known, records in self._days.items() if known == today}
            self._days[day] = self._read(self._folder / f"{day}.jsonl")
        return self._days[day]

    @staticmethod
    def _read(file: Path) -> dict[str, dict]:
        records: dict[str, dict] = {}
        try:
            lines = file.read_text("utf-8").splitlines()
        except FileNotFoundError:
            return records
        except (OSError, UnicodeDecodeError):
            log.exception("a day of the list could not be read")
            return records
        for line in lines:
            try:
                part = json.loads(line)
                if "at" in part:
                    records[part["id"]] = part
                elif part["id"] in records:
                    records[part["id"]].update(part)
            except (ValueError, KeyError, TypeError):
                pass  # half a line: the PC went off while it was written
        return records

    @staticmethod
    def _read_marked(file: Path) -> dict[str, dict]:
        try:
            return dict(enumerate(json.loads(line) for line in file.read_text("utf-8").splitlines()))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            log.exception("the numbers of marked records could not be read")
            return {}

    def _append(self, day: str, part: dict) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        with open(self._folder / f"{day}.jsonl", "a", encoding="utf-8") as file:
            file.write(json.dumps(part, ensure_ascii=False) + "\n")

    def _write_new(self, record: dict, clip: np.ndarray | None) -> None:
        about = self._about_now()
        with self._lock:
            record.update(about)
            line = dict(record)
        self._append(day_of(record["at"]), line)
        if clip is not None:
            file = self._folder / "clips" / f"{record['id']}.wav"
            file.parent.mkdir(exist_ok=True)
            with wave.open(str(file), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(CLIP_RATE)
                out.writeframes((np.clip(clip, -1, 1) * 32767).astype("<i2").tobytes())
        if self._tidied != self.today:
            self._tidy()
        self._on_change()

    def _do(self, job: Callable[[], object]) -> None:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="wake-log", daemon=True)
                self._thread.start()
        self._jobs.put(job)

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:
                log.exception("the list of the word could not be written")
            finally:
                self._jobs.task_done()

    def written(self) -> None:
        """Waits until everything is on the disk."""
        self._jobs.join()
