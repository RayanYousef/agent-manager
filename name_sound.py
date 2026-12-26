"""The owner's word, recognised by its sound. Nothing is turned into text.

The owner says the word a few times (teach_page.py). From these takes a small network learns how THIS word sounds in
this voice, against three hours of other people's talk. It takes under a minute, works for any word in any
language, and everything stays on this PC.

    sound, 16 kHz -> 32 tones every 10 ms -> 96 numbers every 80 ms (Google's speech embedding) -> the small network -> how sure

The first two steps are two small ready-made models (1 MB each) in engines/name-sound, see tools/get_name_sound.py. They run
in a helper process, because they need another version of ONNX Runtime than the speech library in the app, and Windows loads
only one of them into a process. This file is both sides: `NameEar` and `teach` are what the app uses; as a program it is the helper.

    app -> helper   {"samples": 800} on one line, then the sound as int16; or {"forget": true}
    helper -> app   {"ready": true} once, then for each sound {"sure": [one number for each 80 ms]}
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import wave
from pathlib import Path
from typing import Callable

if __name__ == "__main__":
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")  # it learns beside a game or a call

import numpy as np

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "engines" / "name-sound"
ONNX = ROOT / "engines" / "tiny-voca"  # has ONNX Runtime 1.32
TONES, NUMBERS, TALK = "melspectrogram.onnx", "embedding_model.onnx", "talk.npz"
LEARNED, TAKES = "learned.npz", "takes.json"  # in the folder with the owner's takes
RATE = 16000
STEP = 1280  # samples: 80 ms
BACK = 480  # samples the tones need from before
TONES_SEEN = 76  # of 10 ms: what one step of the embedding hears
SIZE = 96
STEPS_SEEN = 8  # so many of them are looked at together: 1.3 s
NETWORKS = 5  # their mean is much steadier than one: fewer false starts, and more tries heard
SENSES = {"easily": 0.0, "normal": 0.5, "strictly": 1.5}  # how sure it must be, two times in a row (`steady`)
START_SECONDS, ANSWER_SECONDS, TEACH_SECONDS = 30, 5, 400
ALONE, SENTENCE, OTHER = "alone", "sentence", "other"  # a take: the word, the word in a sentence, talk without it


def installed() -> bool:
    return all((ENGINE / name).is_file() for name in (TONES, NUMBERS, TALK)) and (ONNX / "onnxruntime").is_dir()


def learned_word(folder: Path) -> str:
    """The word this folder was taught, or ""."""
    try:
        return str(json.loads((folder / TAKES).read_text("utf-8"))["word"]) if (folder / LEARNED).is_file() else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _start(*arguments: str, low: bool = False) -> subprocess.Popen:
    from transcriber import _stop_with_app, app_folder  # here, because that module is slow to import

    python = Path(sys.executable).with_name("python.exe")  # the helper needs its input and output
    with open(app_folder() / "name-sound.log", "a", encoding="utf-8", errors="replace") as log:
        if log.tell() > 1_000_000:
            log.truncate(0)
        process = subprocess.Popen(
            [str(python), "-X", "utf8", str(Path(__file__).resolve()), *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW | (subprocess.BELOW_NORMAL_PRIORITY_CLASS if low else 0))
    _stop_with_app(process)
    return process


class NameEar:
    """Listens for the word that was taught. `hear` is called from one thread at a time."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._process: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()

    def ready(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        if not installed():
            raise FileNotFoundError("The program that recognises your word by its sound is missing. Run tools/get_name_sound.py.")
        self._answers = answers = queue.Queue()
        self._process = process = _start("hear", str(self._folder / LEARNED))

        def read() -> None:
            with process.stdout as lines:
                for line in lines:
                    answers.put(json.loads(line))
            answers.put(None)
        threading.Thread(target=read, name="name-sound", daemon=True).start()
        self._answer(START_SECONDS)

    def _answer(self, seconds: float) -> dict:
        try:
            answer = self._answers.get(timeout=seconds)
        except queue.Empty:
            answer = None
        if answer is None:
            self.close()
            raise OSError("the program that recognises your word by its sound stopped, see name-sound.log")
        return answer

    def _ask(self, body: dict, sound: bytes = b"") -> dict:
        self.ready()
        try:
            self._process.stdin.write(json.dumps(body).encode() + b"\n" + sound)
            self._process.stdin.flush()
        except OSError:
            self.close()
            raise OSError("the program that recognises your word by its sound stopped, see name-sound.log") from None
        return self._answer(ANSWER_SECONDS)

    def hear(self, sound: np.ndarray) -> list[float]:
        """How sure it is that the word has just been said, for each 80 ms that are complete now."""
        return self._ask({"samples": len(sound)}, (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())["sure"]

    def forget(self) -> None:
        self._ask({"forget": True})

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.kill()
            process.wait(timeout=5)


def teach(folder: Path, on_step: Callable[[str], None], stopped: threading.Event) -> dict:
    """Learns the word from the takes in `folder`. Takes up to a minute. Returns what the helper found out, see `learn`."""
    process = _start("teach", str(folder), low=True)
    timer = threading.Timer(TEACH_SECONDS, process.kill)
    timer.start()
    result: dict = {}

    def watch() -> None:
        while process.poll() is None:
            if stopped.wait(0.2):
                process.kill()
    threading.Thread(target=watch, name="teach-watch", daemon=True).start()
    try:
        with process.stdout as lines:
            for line in lines:
                body = json.loads(line)
                if "step" in body:
                    on_step(body["step"])
                else:
                    result = body
    finally:
        timer.cancel()
        process.kill()
        process.wait(timeout=5)
    if "error" in result or not result:
        raise RuntimeError(result.get("error", "it stopped before it was finished, see name-sound.log"))
    return result


def save_take(path: Path, sound: np.ndarray) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())


# ---- the helper process: from sound to numbers ----


class Numbers:
    """The two ready-made models."""

    def __init__(self, threads: int = 1) -> None:
        sys.path.insert(0, str(ONNX))
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._tones, self._numbers = (onnxruntime.InferenceSession(str(ENGINE / name), options, providers=["CPUExecutionProvider"])
                                      for name in (TONES, NUMBERS))

    def tones(self, sound: np.ndarray) -> np.ndarray:
        """int16 sound as float32 -> (10 ms steps, 32)."""
        return self._tones.run(None, {"input": sound[None].astype(np.float32)})[0].reshape(-1, 32) / 10 + 2

    def numbers(self, tones: np.ndarray) -> np.ndarray:
        """(steps, 76, 32) -> (steps, 96)."""
        parts = [self._numbers.run(None, {"input_1": tones[at:at + 32, :, :, None].astype(np.float32)})[0].reshape(-1, SIZE)
                 for at in range(0, len(tones), 32)]
        return np.concatenate(parts) if parts else np.zeros((0, SIZE), np.float32)

    def of(self, sound: np.ndarray) -> np.ndarray:
        """The numbers of a whole sound (float32, -1 to 1). Number i has heard the sound up to sample `heard_until(i)`."""
        tones = self.tones(sound * 32767)
        if len(tones) < TONES_SEEN:
            return np.zeros((0, SIZE), np.float32)
        return self.numbers(np.lib.stride_tricks.sliding_window_view(tones, TONES_SEEN, axis=0)[::8].transpose(0, 2, 1))


def heard_until(number: float) -> float:
    return (8 * number + TONES_SEEN) * 160 + 240


def steady(sure: np.ndarray) -> np.ndarray:
    """Sure only as long as it was already sure 80 ms ago. A word lasts, most mistakes do not."""
    return np.minimum(sure, np.concatenate([[-99.0], sure[:-1]])) if len(sure) else sure


def together(numbers: np.ndarray) -> np.ndarray:
    """(steps, 96) -> each STEPS_SEEN steps in one row."""
    if len(numbers) < STEPS_SEEN:
        return np.zeros((0, STEPS_SEEN * SIZE), np.float32)
    return np.lib.stride_tricks.sliding_window_view(numbers, STEPS_SEEN, axis=0).transpose(0, 2, 1).reshape(-1, STEPS_SEEN * SIZE).astype(np.float32)


class Stream:
    """The same numbers, made as the sound comes in."""

    def __init__(self, models: Numbers, learned: Learned) -> None:
        self._models, self._learned = models, learned
        self.forget()

    def forget(self) -> None:
        self._rest = np.zeros(0, np.float32)
        room = np.random.default_rng(0).standard_normal(BACK + STEP * 24).astype(np.float32) * 3  # a silent room before it
        self._before = room[-BACK:]
        self._tones = self._models.tones(room)[-TONES_SEEN:]
        self._last = -99.0
        self._seen = np.repeat(self._models.numbers(self._tones[None]), STEPS_SEEN, axis=0)

    def hear(self, sound: np.ndarray) -> list[float]:
        """`sound`: int16 values as float32."""
        sure = []
        self._rest = np.concatenate([self._rest, sound])
        while len(self._rest) >= STEP:
            piece, self._rest = np.concatenate([self._before, self._rest[:STEP]]), self._rest[STEP:]
            self._before = piece[-BACK:]
            self._tones = np.concatenate([self._tones, self._models.tones(piece)])[-TONES_SEEN:]
            self._seen = np.concatenate([self._seen[1:], self._models.numbers(self._tones[None])])
            now = float(self._learned.sure(self._seen.reshape(1, -1))[0])
            sure.append(round(min(now, self._last), 2))
            self._last = now
        return sure


# ---- learning ----


class Learned:
    """Small networks with one hidden layer each. Their mean counts."""

    def __init__(self, networks: list[list[np.ndarray]], middle: np.ndarray, spread: np.ndarray) -> None:
        self.networks, self.middle, self.spread = networks, middle, spread

    @classmethod
    def load(cls, path: Path) -> Learned:
        with np.load(path) as file:
            return cls([[file[f"part{number}-{at}"] for at in range(4)] for number in range(int(file["networks"]))], file["middle"], file["spread"])

    def save(self, path: Path) -> None:
        new = path.with_name("new-" + path.name)
        parts = {f"part{number}-{at}": part for number, network in enumerate(self.networks) for at, part in enumerate(network)}
        np.savez(new, networks=len(self.networks), middle=self.middle, spread=self.spread, **parts)
        os.replace(new, path)

    def sure(self, rows: np.ndarray) -> np.ndarray:
        found = []
        for at in range(0, len(rows), 20000):
            seen = (rows[at:at + 20000] - self.middle) / self.spread
            found.append(sum((np.maximum(seen @ one + two, 0) @ three + four)[:, 0] for one, two, three, four in self.networks) / len(self.networks))
        return np.concatenate(found) if found else np.zeros(0, np.float32)


def train_all(right: np.ndarray, wrong: np.ndarray, own_wrong: np.ndarray, chance: np.random.Generator) -> Learned:
    made = [train(right, wrong, own_wrong, chance) for _ in range(NETWORKS)]
    return Learned([each.networks[0] for each in made], made[0].middle, made[0].spread)


def train(right: np.ndarray, wrong: np.ndarray, own_wrong: np.ndarray, chance: np.random.Generator, rounds: int = 700, hidden: int = 32) -> Learned:
    """`right`: the word. `wrong`: other people's talk. `own_wrong`: the owner's talk without the word."""
    middle, spread = wrong.mean(0), wrong.std(0) + 1e-3
    width = right.shape[1]
    parts = [chance.standard_normal((width, hidden)) / np.sqrt(width), np.zeros(hidden), chance.standard_normal((hidden, 1)) / np.sqrt(hidden), np.zeros(1)]
    parts = [part.astype(np.float32) for part in parts]
    learned = Learned([parts], middle, spread)
    first, second = [np.zeros_like(part) for part in parts], [np.zeros_like(part) for part in parts]
    right, own = (right - middle) / spread, (own_wrong - middle) / spread
    answer = np.concatenate([np.ones(128), np.zeros(384)]).astype(np.float32)
    weight = np.concatenate([np.full(128, 1 / 128), np.full(384, 1 / 384)]).astype(np.float32)
    hardest = None
    for turn in range(rounds):
        if turn in (rounds // 3, 2 * rounds // 3):  # from here on mostly the talk that sounds most like the word
            hardest = np.argsort(-learned.sure(wrong))[:3000]
        others = chance.integers(len(wrong), size=384 if hardest is None else 176)
        if hardest is not None:
            others = np.concatenate([others, chance.choice(hardest, 208)])
        rows = (wrong[others] - middle) / spread
        if len(own):
            rows[:32] = own[chance.integers(len(own), size=32)]
        rows = np.concatenate([right[chance.integers(len(right), size=128)], rows])
        rows = rows * (chance.random(rows.shape) > 0.2) / 0.8
        inner = rows @ parts[0] + parts[1]
        shown = np.maximum(inner, 0)
        wrongness = ((1 / (1 + np.exp(-(shown @ parts[2] + parts[3])[:, 0])) - answer) * weight)[:, None]
        back = (wrongness @ parts[2].T) * (inner > 0)
        slopes = [rows.T @ back + 2e-4 * parts[0], back.sum(0), shown.T @ wrongness + 2e-4 * parts[2], wrongness.sum(0)]
        speed = 3e-3 * (1 - turn / rounds) + 1e-4
        for at, slope in enumerate(slopes):
            first[at] = 0.9 * first[at] + 0.1 * slope
            second[at] = 0.999 * second[at] + 0.001 * slope ** 2
            parts[at] = (parts[at] - speed * (first[at] / (1 - 0.9 ** (turn + 1))) / (np.sqrt(second[at] / (1 - 0.999 ** (turn + 1))) + 1e-8)).astype(np.float32)
    return learned


def edges(sound: np.ndarray) -> tuple[int, int]:
    """The first and the last sample of what is said in a take."""
    loud = np.convolve(np.abs(sound), np.ones(320) / 320, "same")
    floor = float(np.percentile(loud, 10))
    found = np.nonzero(loud > max(0.07 * loud.max(), min(2.5 * floor, 0.4 * loud.max())))[0]
    return (int(found[0]), int(found[-1])) if len(found) else (0, len(sound))


class Rooms:
    """Puts a word into other surroundings: louder, further away, with noise, in the middle of talk, a little quicker."""

    BEFORE, AFTER = int(1.5 * RATE), int(0.35 * RATE)

    def __init__(self, chance: np.random.Generator, talk: np.ndarray) -> None:
        """`talk`: some sound of other people."""
        self._chance, self._talk = chance, talk

    def _talking(self, size: int) -> np.ndarray:
        at = self._chance.integers(max(1, len(self._talk) - size))
        return np.resize(self._talk[at:at + size], size)

    def _noise(self, size: int) -> np.ndarray:
        noise = self._chance.standard_normal(size)
        if colour := self._chance.integers(3):
            waves = np.fft.rfft(noise)
            noise = np.fft.irfft(waves / np.maximum(1, np.arange(len(waves))) ** (0.5 * colour), size)
        return noise / np.sqrt(np.mean(noise * noise))

    def _echo(self, sound: np.ndarray) -> np.ndarray:
        size = int(RATE * self._chance.uniform(0.1, 0.35))
        room = self._chance.standard_normal(size) * np.exp(-np.arange(size) / (size / 5))
        room *= self._chance.uniform(0.1, 0.6) / np.sqrt((room ** 2).sum())
        room[0] = 1
        whole = len(sound) + size
        return np.fft.irfft(np.fft.rfft(sound, whole) * np.fft.rfft(room, whole), whole)[:len(sound)]

    def worse(self, take: np.ndarray) -> np.ndarray:
        """A whole take as from further away: an echo, and some noise."""
        begin, end = edges(take)
        loud = np.sqrt(np.mean(take[begin:end + 1] ** 2))
        return (self._echo(self._echo(take)) + self._noise(len(take)) * loud * 0.3).astype(np.float32)

    def put(self, word: np.ndarray) -> np.ndarray:
        """The word ends AFTER samples before the end of what comes back."""
        chance, before = self._chance, self.BEFORE
        pace = chance.uniform(0.88, 1.14)
        word = np.interp(np.arange(int(len(word) / pace)) * pace, np.arange(len(word)), word)[-before:]
        sound = np.zeros(before + self.AFTER)
        sound[before - len(word):before] = word * 0.3 / max(1e-4, np.abs(word).max())
        around = chance.integers(4)
        if around == 1:
            gap = int(chance.uniform(0, 0.15) * RATE)
            sound[before + gap:] += self._talking(self.AFTER - gap) * 0.6
        elif around == 2 and before - len(word) > 3200:
            end = before - len(word) - int(chance.uniform(0.02, 0.2) * RATE)
            sound[:end] += self._talking(end) * 0.6
        if chance.random() < 0.5:
            sound = self._echo(sound)
        sound = sound + self._noise(len(sound)) * 0.054 * 10 ** (-chance.uniform(5, 32) / 20)
        if chance.random() < 0.3:
            sound = sound + self._talking(len(sound)) * 0.35 * 10 ** (-chance.uniform(8, 20) / 20)
        return (sound * 10 ** chance.uniform(-1.6, -0.2) / np.abs(sound).max()).astype(np.float32)


def rows_of(words: list[np.ndarray], models: Numbers, rooms: Rooms, count: int) -> np.ndarray:
    """The words in `count` surroundings each time a little differently, seen at the moments right after their end."""
    end = rooms.BEFORE
    first = (((end - 240) / 160) - TONES_SEEN) / 8 - (STEPS_SEEN - 1)  # the row that has just heard the end of the word
    rows = []
    for at in range(count):
        seen = together(models.of(rooms.put(words[at % len(words)])))
        rows += [seen[row] for row in range(int(np.ceil(first - 0.3)), int(np.floor(first + 2.2)) + 1) if 0 <= row < len(seen)]
    return np.array(rows, np.float32)


def _padded(sound: np.ndarray, chance: np.random.Generator) -> np.ndarray:
    """A take with a silent room around it."""
    quiet = lambda seconds: chance.standard_normal(int(seconds * RATE)).astype(np.float32) * 1e-4
    return np.concatenate([quiet(1.5), sound, quiet(0.4)])


def learn(takes: list[tuple[str, np.ndarray]], models: Numbers, talk_rows: np.ndarray, talk_sound: np.ndarray, say: Callable[[str], None],
          each: int = 22, seed: int = 0) -> tuple[Learned, dict]:
    """Learns from the owner's takes, (kind, sound).

    First only from the word said alone. That is tried on the sentences, which it does not know: these are the honest numbers.
    Then it learns the word from the sentences too, at the place where it found it.
    """
    chance = np.random.default_rng(seed)
    rooms = Rooms(chance, talk_sound)
    alone = [sound[slice(*edges(sound))] for kind, sound in takes if kind == ALONE]
    sentences = [_padded(sound, chance) for kind, sound in takes if kind == SENTENCE]
    others = [_padded(sound, chance) for kind, sound in takes if kind == OTHER]
    if len(alone) < 3:
        raise ValueError("it needs the word at least three times")
    say("Listening to your voice")
    right = rows_of(alone, models, rooms, max(160, each * len(alone)))
    own = [together(models.of(sound)) for sound in others]
    say("Learning how your word sounds")
    # A part of the takes is kept back, to see whether it also knows what it has not learned.
    nothing = np.zeros((0, right.shape[1]), np.float32)
    draft = train_all(right, talk_rows, nothing, chance)
    limit = SENSES["normal"]
    found, heard = [], 0
    for sound in sentences:
        numbers = models.of(sound)
        sure = steady(draft.sure(together(numbers)))
        best = int(np.argmax(sure)) if len(sure) else 0
        heard += bool(len(sure) and sure[best] > limit)
        if len(sure) and sure[best] > 0:
            end = int(heard_until(best + STEPS_SEEN - 1)) - STEP - 640
            length = int(np.median([len(word) for word in alone]))
            found.append(sound[max(0, end - length):end])
    mistakes = sum(bool(len(rows) and steady(draft.sure(rows)).max() > limit) for rows in own)
    say("Learning from your sentences")
    if found:
        right = np.concatenate([right, rows_of(found, models, rooms, each * len(found))])
    final = train_all(right, talk_rows, np.concatenate(own) if own else nothing, chance)
    return final, {"sentences": len(sentences), "sentences_heard": heard, "others": len(others), "others_heard": mistakes, "words": len(alone)}


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as file:
        return np.frombuffer(file.readframes(file.getnframes()), "<i2").astype(np.float32) / 32767


def main(what: str, where: str) -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    def say(body: dict) -> None:
        out.write(json.dumps(body).encode() + b"\n")
        out.flush()

    if what == "teach":
        try:
            folder = Path(where)
            takes = [(take["kind"], _read(folder / take["file"])) for take in json.loads((folder / TAKES).read_text("utf-8"))["takes"]]
            with np.load(ENGINE / TALK) as talk:
                rows = np.concatenate([together(part) for part in np.split(talk["numbers"], talk["ends"][:-1])])
                sound = talk["sound"].astype(np.float32) / 32767
            learned, result = learn(takes, Numbers(2), rows, sound, lambda step: say({"step": step}))
            learned.save(folder / LEARNED)
            say(result)
        except Exception as error:
            import traceback
            traceback.print_exc()
            say({"error": str(error) or type(error).__name__})
        return
    stream = Stream(Numbers(), Learned.load(Path(where)))
    say({"ready": True})
    while line := sys.stdin.buffer.readline():
        body = json.loads(line)
        if body.get("forget"):
            stream.forget()
            say({"sure": []})
        else:
            say({"sure": stream.hear(np.frombuffer(sys.stdin.buffer.read(2 * body["samples"]), "<i2").astype(np.float32))})


if __name__ == "__main__":
    main(*sys.argv[1:3])
    os._exit(0)
