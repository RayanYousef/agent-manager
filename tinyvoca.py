"""Tiny Voca: Egyptian Arabic voices that also read English words in the sentence, run in a helper process.

The model (5.7 million parameters) runs with ONNX Runtime on the processor. Its makers' own text front end turns the text
into sounds; for that it needs their version of espeak-ng, which tools/get_tiny_voca.py builds once. All of it is in
engines/tiny-voca. It runs in a process of its own because the speech library in the app brings another version of ONNX
Runtime under the same name, and Windows loads only one of them into a process.

This file is both sides: `TinyVoca` is what the app uses, and run as a program it is the helper.

    app -> helper   {"text": "...", "voice": 1, "speed": 1.0} on one line
    helper -> app   {"ready": true} once, then for each text {"samples": 24000} and the sound as float32, or {"error": "..."}
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "engines" / "tiny-voca"
MODEL_DIR = ROOT / "models" / "text-to-speech" / "tiny-voca-egyptian"
MODEL = "tiny-voca-neural-egyptian-fp32.onnx"
# Name shown: the makers' number of the voice (config.json, "speakers").
VOICES = {"Voice 1 (female)": "1", "Voice 2 (male)": "0"}
RATE, HOP = 24000, 256  # samples a second, and samples of one frame of the model
THREADS = 2
START_SECONDS = 30  # it takes 3, and 9 on a busy PC
ANSWER_SECONDS = 20
MOST_TOKENS = 500  # what one call of the model can read
SHORTER_PAUSE = {1: 1.33}  # the female voice pauses this much longer than the recordings it learned from
CLAUSE = re.compile(r"(?<=[,;:—،؛])\s+")


def installed() -> bool:
    return (MODEL_DIR / MODEL).is_file() and (ENGINE / "espeak" / "espeak-ng.dll").is_file() and (ENGINE / "onnxruntime").is_dir()


class CannotSay(RuntimeError):
    """The helper could not make this one text. It works on for the next."""


class TinyVoca:
    """The loaded model. `stream` is called from one thread at a time.

    Loading takes a few seconds and happens in the helper. Only a sentence waits for it, so another voice can speak meanwhile.
    """

    def __init__(self) -> None:
        from transcriber import _stop_with_app, app_folder  # here, because that module is slow to import

        self._log = open(app_folder() / "tiny-voca.log", "w", encoding="utf-8", errors="replace")
        self._answers: queue.Queue = queue.Queue()
        python = Path(sys.executable).with_name("python.exe")  # the helper needs its input and output
        self._process = subprocess.Popen([str(python), "-X", "utf8", str(Path(__file__).resolve())], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=self._log, creationflags=subprocess.CREATE_NO_WINDOW)
        _stop_with_app(self._process)
        self._ready = False
        threading.Thread(target=self._read, name="tiny-voca-answers", daemon=True).start()

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def _read(self) -> None:
        try:
            with self._process.stdout as answers:
                for line in answers:
                    answer = json.loads(line)
                    answer["sound"] = answers.read(4 * answer.get("samples", 0))
                    self._answers.put(answer)
        except ValueError:
            pass  # cut off in the middle: it ended
        self._answers.put(None)

    def _answer(self, seconds: float) -> dict:
        try:
            answer = self._answers.get(timeout=seconds)
        except queue.Empty:
            self.close()  # a late answer must never be taken for the next sentence
            raise TimeoutError(f"the Tiny Voca voice did not answer within {seconds:.0f} seconds") from None
        if answer is None:
            self.close()
            raise OSError("the program of the Tiny Voca voice stopped, see tiny-voca.log")
        if "error" in answer:
            raise CannotSay(answer["error"])
        return answer

    def _wait_until_ready(self) -> None:
        if not self._ready:
            try:
                self._answer(START_SECONDS)
            except CannotSay as error:
                self.close()
                raise OSError(f"the Tiny Voca voice could not start: {error}") from None
            self._ready = True

    def stream(self, text: str, voice: str, speed: float):
        """The sound of one sentence, in one part: it is made in a small part of the time it plays."""
        import numpy as np

        self._wait_until_ready()
        try:
            self._process.stdin.write(json.dumps({"text": text, "voice": int(voice), "speed": speed}).encode() + b"\n")
            self._process.stdin.flush()
        except (OSError, ValueError):
            self.close()
            raise OSError("the program of the Tiny Voca voice stopped, see tiny-voca.log") from None
        yield np.frombuffer(self._answer(ANSWER_SECONDS)["sound"], dtype=np.float32).copy()

    def close(self) -> None:
        try:
            self._process.kill()
            self._process.wait(timeout=5)
            self._process.stdin.close()
        except Exception:
            pass
        self._log.close()


# ---- the helper process ----


class Espeak:
    """Their espeak-ng as a library. Its makers' code starts the program again for every sentence, which takes a third of
    a second; the library gives the same answers (compared for 3000 words) in less than a thousandth."""

    def __init__(self, folder: Path) -> None:
        import ctypes

        self._c = ctypes
        self._library = ctypes.CDLL(str(folder / "espeak-ng.dll"))
        self._library.espeak_TextToPhonemes.restype = ctypes.c_char_p
        self._library.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int]
        # 2: only give back sounds, never play; bit 15 of the options: an error does not end the program.
        if self._library.espeak_Initialize(2, 0, os.fsencode(folder), 0x8000) < 0 or self._library.espeak_SetVoiceByName(b"arz"):
            raise RuntimeError("espeak-ng has no Egyptian voice: run tools/get_tiny_voca.py again")

    def phonemes(self, text: str) -> str:
        c = self._c
        held = c.create_string_buffer(text.encode())
        place, found = c.c_void_p(c.addressof(held)), []
        while place.value:
            found.append((self._library.espeak_TextToPhonemes(c.byref(place), 1, 2) or b"").decode())
        return " ".join(" ".join(found).split())

    def run(self, payload: str, _program: str, _surroundings: dict) -> list[str]:
        """In place of `arz_frontend.phonemize._run_espeak`: one line for each record."""
        return [line for line in map(self.phonemes, payload.split("\n\n")) if line]


def load_front_end():
    """Their text front end, `tiny_voca.text`, with everything it needs from engines/tiny-voca."""
    root = ENGINE / "espeak"
    os.environ.update(ARZ_ESPEAK_ROOT=str(root), DIZIONE_DATA=str(ENGINE / "phonemizer"), XDG_CACHE_HOME=str(ENGINE / "cache"))
    sys.path.insert(0, str(ENGINE))
    from arz_frontend import phonemize, pipeline

    phonemize.resolve_espeak = pipeline.resolve_espeak = lambda _root=None: (str(root), "")
    phonemize._run_espeak = Espeak(root).run
    pipeline.verify_arz_voice = lambda _root=None: None  # `Espeak` did it
    from tiny_voca import text

    return text


def halves(text: str) -> list[str]:
    """A sentence that is too long for the model: cut after commas, else in the middle."""
    pieces = CLAUSE.split(text)
    if len(pieces) > 1:
        return pieces
    words = text.split()
    half = (len(words) + 1) // 2
    return [" ".join(words[:half]), " ".join(words[half:])] if len(words) > 1 else []


def shorten_pauses(sound, durations, is_pause, times: float):
    """Takes the middle out of each pause. `durations` are the frames of each token."""
    import numpy as np

    kept, at, fade = [], 0, HOP // 2
    for frames, pause in zip(durations, is_pause):
        end = at + int(frames) * HOP
        out = int(frames * HOP * (1 - 1 / times)) if pause else 0
        if out > 2 * fade and frames > 4:
            middle = (at + end) // 2
            left, right = sound[at:middle - out // 2].copy(), sound[middle - out // 2 + out:end].copy()
            slope = np.linspace(0, 1, fade, dtype=np.float32)
            left[-fade:] *= 1 - slope
            right[:fade] *= slope
            kept += [left, right]
        else:
            kept.append(sound[at:end])
        at = end
    return np.concatenate([*kept, sound[at:]])


def make_speaker():
    """A function (text, voice, speed) -> sound."""
    front = load_front_end()
    import numpy as np
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = THREADS, 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # its threads sleep between sentences
    model = onnxruntime.InferenceSession(str(MODEL_DIR / MODEL), options, providers=["CPUExecutionProvider"])
    pauses = {front.SYMBOL_TO_ID[mark] for mark in front.PUNCTUATION}

    def one(text: str, voice: int, speed: float, addressee) -> list:
        try:
            read = front.phonemize(text, addressee=addressee if front.sentence_addressee(text) is None else None)
        except front.NothingToPronounce:
            return []
        if len(read) > MOST_TOKENS:
            pieces = halves(text)
            if not pieces:
                raise ValueError("one word is too long to speak")
            return [sound for piece in pieces for sound in one(piece, voice, speed, addressee)]
        sound, durations = model.run(None, {
            "tokens": np.array([read.ids], np.int64), "stress": np.array([read.stress], np.int64),
            "voice": np.array([voice], np.int64), "speed": np.array([speed], np.float32)})
        return [shorten_pauses(sound[0], durations[0], [token in pauses for token in read.ids], SHORTER_PAUSE.get(voice, 1.0))]

    def speak(text: str, voice: int, speed: float):
        text = text.strip()
        if text[-1:].isalnum():
            text += "."  # without a mark at the end the voice breaks off
        sounds = one(text, voice, speed, front.passage_addressee(text))
        if not sounds:
            raise ValueError("there is nothing in this text that the voice can read")
        sound = np.concatenate(sounds).astype(np.float32)
        loudest = float(np.abs(sound).max(initial=0.0))
        if not np.isfinite(loudest):
            raise RuntimeError("the model made no usable sound")
        return sound * (0.99 / loudest) if loudest > 0.99 else sound

    return speak


def main() -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # whatever the libraries print goes to the log, not between the answers

    def say(body: dict, sound: bytes = b"") -> None:
        out.write(json.dumps(body).encode() + b"\n" + sound)
        out.flush()

    try:
        speak = make_speaker()
        speak("جاهز، والـ team كمان.", 1, 1.0)  # the first run is slow; do it now
        say({"ready": True})
    except Exception as error:
        say({"error": str(error) or type(error).__name__})
        raise
    while line := sys.stdin.buffer.readline():
        try:
            wanted = json.loads(line)
            sound = speak(wanted["text"], wanted["voice"], wanted["speed"])
            say({"samples": len(sound)}, sound.tobytes())
        except Exception as error:
            say({"error": str(error) or type(error).__name__})


if __name__ == "__main__":
    main()
    os._exit(0)
