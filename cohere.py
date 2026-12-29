"""Cohere Transcribe 2, run by transcribe.cpp in a helper process.

The library is C++ code that works on the graphics card. In a process of its own it cannot take the app down with it,
and unloading a model gives back all of its graphics memory. This file is both sides: `CohereHelper` is what the
transcriber uses, and run as a program it is the helper.

    app -> helper   {"samples": 16000, "language": "ar"} on one line, then the sound as float32
    helper -> app   {"ready": true, ...} once, then for each sound {"text": "..."}, {"refused": "..."} or {"error": "..."}

The files come from tools/get_cohere.py. Nothing is sent over the network.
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
LIBRARY = ROOT / "engines" / "transcribe-cpp"
NATIVE = LIBRARY / "native"
# NVIDIA's own files (CUDA 12) are large. The Whisper program and OmniVoice each bring them.
NVIDIA_FILES = (ROOT / "engines" / "whisper-cpp" / "Release", ROOT / "engines" / "omnivoice" / ".venv" / "Lib" / "site-packages" / "torch" / "lib")
PROGRAM = Path(__file__).resolve()  # this file, run as a program
CUDA, BUILT_IN = "cuda", "built-in"  # the devices the helper can be started for

LOAD_SECONDS = 60  # 2 to 3 are normal; a cold disk needs more for the large model
SPARE_SECONDS = 10  # a sentence gets this long plus its own length, then the model counts as stuck


class Refused(RuntimeError):
    """The model works, but it could not make text of this sound."""


def without_fillers(text: str, language: str) -> str:
    """The text without "uh" and "um". These models write down every one of them.

    Their own setting for that ("clean") was tried and is not used: it also leaves out words that were meant.
    "um" is a real word in German and Portuguese, so with Automatic it goes only when a comma marks it as a pause.
    """
    if language not in ("en", "ar", "auto"):
        return text
    um = "um+" if language != "auto" else "um+(?=,)|umm+"
    found = re.compile(rf"(?:(?:,\s*|\s+|^)(?:uh+|uhm+|erm+|{um})(?![\w'-])(?:,|\.\.\.|…)?)+", re.IGNORECASE)

    def gone(match: re.Match) -> str:
        before = text[:match.start()].rstrip()
        return " " if before and before[-1] not in ".?!…" else " \0"  # a mark: the next word begins the sentence now

    left = re.sub(r"\0\s*(\w?)", lambda match: match[1].upper(), found.sub(gone, text))
    left = " ".join(re.sub(r"\s+([.,?!])", r"\1", left).split())
    return left if re.search(r"\w", left) else ""


def installed() -> bool:
    return (NATIVE / "transcribe.dll").is_file()


class SpeechHelper:
    """Holds one speech model in a helper process. It is asked from one thread at a time. TinyASR (tinyasr.py) uses it too."""

    title, log_name = "", ""

    def _start(self, program: Path, *arguments: str) -> None:
        from transcriber import _stop_with_app, app_folder  # here, because that module imports this one

        self._log = open(app_folder() / self.log_name, "a", encoding="utf-8", errors="replace")
        if self._log.tell() > 1_000_000:
            self._log.truncate(0)
        self._answers: queue.Queue = queue.Queue()
        # python.exe beside the app's own pythonw.exe: the helper needs its input and output.
        python = Path(sys.executable).with_name("python.exe")
        self._process = subprocess.Popen(
            [str(python), "-X", "utf8", str(program), *arguments],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log, creationflags=subprocess.CREATE_NO_WINDOW)
        _stop_with_app(self._process)
        threading.Thread(target=self._read, name="speech-answers", daemon=True).start()
        try:
            self.about = self._answer(LOAD_SECONDS)
        except Exception:
            self.close()
            raise

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def _read(self) -> None:
        with self._process.stdout as lines:
            for line in lines:
                self._answers.put(json.loads(line))
        self._answers.put(None)  # the helper ended

    def _answer(self, seconds: float) -> dict:
        try:
            answer = self._answers.get(timeout=seconds)
        except queue.Empty:
            self.close()  # a late answer must never be taken for the next sentence
            raise TimeoutError(f"{self.title} did not answer within {seconds:.0f} seconds") from None
        if answer is None:
            self.close()
            raise OSError(f"the program of {self.title} stopped, see {self.log_name}")
        if "refused" in answer:
            raise Refused(answer["refused"])
        if "error" in answer:
            self.close()  # out of memory, or the card is gone: a new start is needed
            raise RuntimeError(answer["error"])
        return answer

    def _hear(self, samples, **request) -> str:
        """`samples` is float32, 16 kHz, mono."""
        try:
            self._process.stdin.write(json.dumps({"samples": len(samples), **request}).encode() + b"\n" + samples.tobytes())
            self._process.stdin.flush()
        except (OSError, ValueError):  # gone, or closed after trouble
            self.close()
            raise OSError(f"the program of {self.title} stopped, see {self.log_name}") from None
        return " ".join(self._answer(SPARE_SECONDS + len(samples) / 16000)["text"].split())

    def close(self) -> None:
        try:
            self._process.kill()
            self._process.wait(timeout=5)
            self._process.stdin.close()
        except Exception:
            pass
        self._log.close()


class CohereHelper(SpeechHelper):
    title, log_name = "the Cohere model", "cohere.log"

    def __init__(self, model: Path, device: str) -> None:
        if not installed():
            raise FileNotFoundError(f"The program for the Cohere models is missing: {NATIVE}")
        self._start(PROGRAM, str(model), device)

    def recognize(self, samples, values: dict) -> str:
        """`values` are the settings of the model (COHERE_OPTIONS)."""
        text = self._hear(samples, language=values["language"])
        return without_fillers(text, values["language"]) if values["no_fillers"] else text


# ---- the helper process ----


def _device(library, wanted: str):
    """The NVIDIA card, or the graphics inside the processor. Never a silent change to another one."""
    for device in library.backends():
        if (device.kind == "cuda") if wanted == CUDA else (device.kind == "vulkan" and device.device_type == "igpu"):
            return device
    raise RuntimeError("no NVIDIA graphics card can be used" if wanted == CUDA else "there is no built-in graphics that can be used")


def main(model: str, wanted: str) -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # whatever the library prints goes to the log, not between the answers

    def say(body: dict) -> None:
        out.write(json.dumps(body).encode() + b"\n")
        out.flush()

    try:
        if wanted == CUDA:  # without these the library leaves the card alone
            for folder in NVIDIA_FILES:
                if (folder / "cublasLt64_12.dll").is_file():
                    os.add_dll_directory(str(folder))
                    os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"
                    break
        os.environ["TRANSCRIBE_LIBRARY"] = str(NATIVE / "transcribe.dll")
        sys.path.insert(0, str(LIBRARY))
        import transcribe_cpp

        transcribe_cpp.set_log_callback(lambda level, text: level in (2, 3) and print(text.strip(), file=sys.stderr, flush=True))
        device = _device(transcribe_cpp, wanted)
        session = transcribe_cpp.Model(model, device=device).session()

        def hear(sound: bytes, language: str) -> str:
            # `memoryview` as float32: the library then takes it without a copy per number.
            return session.run(memoryview(sound).cast("f"), language=None if language == "auto" else language, timestamps="none").text

        hear(bytes(4 * 16000 * 5), "en")  # the first run is slow; do it now
        say({"ready": True, "device": device.description})
    except Exception as error:
        say({"error": str(error) or type(error).__name__})
        return
    while line := sys.stdin.buffer.readline():
        request = json.loads(line)
        sound = sys.stdin.buffer.read(4 * request["samples"])
        try:
            say({"text": hear(sound, request["language"])})
        except (transcribe_cpp.OutputTruncated, transcribe_cpp.InvalidArgument) as error:  # such as the same words over and over
            say({"refused": str(error) or type(error).__name__})
        except Exception as error:
            say({"error": str(error) or type(error).__name__})


if __name__ == "__main__":
    main(*sys.argv[1:3])
    os._exit(0)  # the app has gone, or the model did not load: nothing to tidy up
