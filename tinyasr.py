"""TinyASR by Telegram, run by its makers' own library in a helper process. It uses only the processor.

Arabic and English are two separate models ("packs"), and the text of a sentence comes from one of them. For "both" the makers'
small language finder listens first. When it is sure, only that pack reads the sentence; else both do, and a pack that does not
know the language mostly writes nothing. A sentence with both languages usually goes to the Arabic pack, which writes English
words in Arabic letters. The numbers are in docs/models.md.

This file is both sides: `TinyHelper` is what the transcriber uses, and run as a program it is the helper.

    app -> helper   {"samples": 16000, "arabic": "ar-EG", "words": {"ar": "...", "en": "..."}} on one line, then the sound as float32
    helper -> app   {"ready": true} once, then for each sound {"text": "..."} or {"error": "..."}

The files come from tools/get_tinyasr.py. Nothing is sent over the network.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
from pathlib import Path

from cohere import SpeechHelper

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "engines" / "tinyasr" / "tinyasr.dll"
PROGRAM = Path(__file__).resolve()  # this file, run as a program

BOTH, ARABIC, ENGLISH = "both", "arabic", "english"  # what the helper can be started for: one entry each in the list of models
ARABIC_PACK, ENGLISH_PACK, FINDER, SPEECH_FINDER = "ar.tzf", "en-ru-uk.tzf", "tinylid.bin", "silero_vad.onnx"
FILES = {BOTH: (ARABIC_PACK, ENGLISH_PACK, FINDER, SPEECH_FINDER), ARABIC: (ARABIC_PACK, SPEECH_FINDER), ENGLISH: (ENGLISH_PACK, SPEECH_FINDER)}

# How many times as likely Arabic is as English, by the language finder. In 330 recordings (December 2026) English had 4.3 at
# most, nearly always under 0.1; Arabic and mixed sentences had 0.7 at least, nearly always over 30.
SURELY_ENGLISH, SURELY_ARABIC = 0.1, 30.0  # beyond these only one pack reads the sentence
ENGLISH_UNTIL = 2.0  # both packs wrote something: up to here the English text is taken
MOST_WORDS = 32  # the library uses no more expected words than this
_ARABIC_LETTER = re.compile("[\u0600-\u06ff]")


def installed() -> bool:
    return LIBRARY.is_file()


def split_words(words: str) -> dict[str, str]:
    """The expected words for each pack: a word helps only the one that writes its letters."""
    out: dict[str, list[str]] = {"ar": [], "en": []}
    for word in re.split(r"[,;،؛]", words):
        if word := " ".join(word.split()):
            out["ar" if _ARABIC_LETTER.search(word) else "en"].append(word)
    # The library takes a running text and also expects each two words beside each other, unless a mark stands between them.
    return {pack: " - ".join(found[:MOST_WORDS]) for pack, found in out.items()}


class TinyHelper(SpeechHelper):
    title, log_name = "TinyASR", "tinyasr.log"

    def __init__(self, folder: Path, mode: str, threads: int) -> None:
        if not installed():
            raise FileNotFoundError(f"The program for TinyASR is missing: {LIBRARY}")
        self._start(PROGRAM, str(folder), mode, str(threads))

    def recognize(self, samples, values: dict) -> str:
        """`values` are the settings of the model (TINY_OPTIONS and the two others)."""
        return self._hear(samples, arabic=values.get("dialect", "ar"), words=split_words(values["words"]))


# ---- the helper process ----

_POINTER, _TEXT, _SIZE, _NUMBER = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32
CALLS = {  # name: what it returns, what it takes (tinyasr.h, tinylid.h)
    "tinyasr_load_file": (_POINTER, _TEXT, _TEXT, _TEXT, _SIZE),
    "tinyasr_set_threads": (None, _POINTER, _NUMBER),
    "tinyasr_file_new": (_POINTER, _POINTER, _TEXT, _NUMBER, _TEXT, _SIZE),
    "tinyasr_file_set_context": (None, _POINTER, _TEXT, _TEXT, _TEXT, ctypes.c_float),
    "tinyasr_file_push": (None, _POINTER, _POINTER, _SIZE),
    "tinyasr_file_finish": (None, _POINTER),
    "tinyasr_file_next": (_TEXT, _POINTER),
    "tinyasr_file_free": (None, _POINTER),
    "tinylid_load": (_POINTER, _TEXT, _SIZE),
    "tinylid_set_vad": (ctypes.c_int32, _POINTER, _TEXT, _SIZE),
    "tinylid_set_threads": (None, _POINTER, _NUMBER),
    "tinylid_num_languages": (_NUMBER, _POINTER),
    "tinylid_language": (_TEXT, _POINTER, _NUMBER),
    "tinylid_speech": (ctypes.c_int64, _POINTER, _POINTER, _SIZE, _POINTER),
    "tinylid_predict_parallel": (ctypes.c_int32, _POINTER, _POINTER, _SIZE, _NUMBER, ctypes.c_int32, _POINTER),
}
REASON = 500  # bytes for the library's own words about a failure


class Pack:
    """One of the two models. A sound is bytes: float32, 16 kHz, mono."""

    def __init__(self, library, file: Path, threads: int) -> None:
        self._library, why = library, ctypes.create_string_buffer(REASON)
        self._model = library.tinyasr_load_file(os.fsencode(file), os.fsencode(file.with_name(SPEECH_FINDER)), why, REASON)
        if not self._model:
            raise RuntimeError(f"{file.name} could not be loaded: {why.value.decode(errors='replace')}")
        library.tinyasr_set_threads(self._model, threads)

    def read(self, sound: bytes, language: str, words: str = "") -> str:
        library, why = self._library, ctypes.create_string_buffer(REASON)
        job = library.tinyasr_file_new(self._model, language.encode(), 0, why, REASON)
        if not job:
            raise RuntimeError(why.value.decode(errors="replace"))
        try:
            if words:
                library.tinyasr_file_set_context(job, words.encode(), None, None, 0)
            library.tinyasr_file_push(job, sound, len(sound) // 4)
            library.tinyasr_file_finish(job)
            found: list[str] = []
            while (piece := library.tinyasr_file_next(job)) is not None:
                found += [word["text"] for word in json.loads(piece)]
            return " ".join(found)
        finally:
            library.tinyasr_file_free(job)


class Finder:
    """Tells Arabic from English."""

    def __init__(self, library, folder: Path, threads: int) -> None:
        model, speech = (folder / FINDER).read_bytes(), (folder / SPEECH_FINDER).read_bytes()
        self._library, self._model = library, library.tinylid_load(model, len(model))
        if not self._model or library.tinylid_set_vad(self._model, speech, len(speech)):
            raise RuntimeError(f"{FINDER} could not be loaded")
        library.tinylid_set_threads(self._model, threads)
        known = [library.tinylid_language(self._model, at) for at in range(library.tinylid_num_languages(self._model))]
        self._count, self._arabic, self._english = len(known), known.index(b"ar"), known.index(b"en")

    def arabic(self, sound: bytes) -> float:
        """How many times as likely Arabic is as English. 1 when there is nothing to tell it by."""
        samples = len(sound) // 4
        speech, chances = (ctypes.c_float * samples)(), (ctypes.c_float * self._count)()
        heard = self._library.tinylid_speech(self._model, sound, samples, speech)
        if heard <= 0 or self._library.tinylid_predict_parallel(self._model, speech, heard, 16000, 0, chances):
            return 1.0
        return chances[self._arabic] / max(chances[self._english], 1e-6)


def choose(times: float, arabic, english) -> str:
    """The text of the pack that knows the language. `arabic` and `english` read the sound when they are called."""
    if times < SURELY_ENGLISH:
        return english() or arabic()
    if times > SURELY_ARABIC:
        return arabic() or english()
    one, other = arabic(), english()
    return one if one and (not other or times >= ENGLISH_UNTIL) else other


def main(folder: str, mode: str, threads: str) -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # whatever the library prints goes to the log, not between the answers

    def say(body: dict) -> None:
        out.write(json.dumps(body).encode() + b"\n")
        out.flush()

    try:
        library = ctypes.CDLL(str(LIBRARY))
        for name, (gives, *takes) in CALLS.items():
            call = getattr(library, name)
            call.restype, call.argtypes = gives, takes
        place, count = Path(folder), int(threads)
        arabic = Pack(library, place / ARABIC_PACK, count) if mode != ENGLISH else None
        english = Pack(library, place / ENGLISH_PACK, count) if mode != ARABIC else None
        finder = Finder(library, place, count) if mode == BOTH else None
        say({"ready": True})
    except Exception as error:
        say({"error": str(error) or type(error).__name__})
        return
    while line := sys.stdin.buffer.readline():
        request = json.loads(line)
        sound, words = sys.stdin.buffer.read(4 * request["samples"]), request["words"]

        def in_arabic() -> str:
            return arabic.read(sound, request["arabic"], words["ar"])

        def in_english() -> str:
            return english.read(sound, "en", words["en"])

        try:
            say({"text": choose(finder.arabic(sound), in_arabic, in_english) if finder else in_arabic() if arabic else in_english()})
        except Exception as error:
            say({"error": str(error) or type(error).__name__})


if __name__ == "__main__":
    main(*sys.argv[1:4])
    os._exit(0)  # the app has gone, or the model did not load: nothing to tidy up
