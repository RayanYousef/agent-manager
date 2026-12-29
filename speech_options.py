"""The settings each speech-to-text model has, declared as data.

A model lists its options once (`SPEECH_MODELS` in transcriber.py). The Models page draws
them, settings.json keeps what the owner changed (`speech_options`), and the transcriber reads
them when the model runs. Nothing else has to know about a new option or a new model.

Only values that differ from the default are saved, as {model key: {option key: value}}.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, replace
from typing import Any

MAIN, LISTENING, ADVANCED = "main", "listening", "advanced"
MOST_LETTERS = 300  # of a text option
MOST_PIECES = 200  # Whisper reads at most 224 word pieces of the expected words, and Groq refuses more


@dataclass(frozen=True)
class Option:
    key: str
    title: str
    note: str  # one short line: what it does, and what it costs
    default: Any
    choices: tuple[tuple[str, str], ...] = ()  # (value, name shown): a list to pick from
    low: float | None = None  # a number between `low` and `high`, in steps
    high: float | None = None
    step: float = 1
    unit: str = ""
    zero: str = ""  # shown instead of the lowest value, such as "Off"
    hint: str = ""  # grey example text in an empty text box
    group: str = MAIN
    reloads: bool = False  # the model has to be loaded again for a new value

    @property
    def kind(self) -> str:
        if self.choices:
            return "choice"
        if self.low is not None:
            return "number"
        return "switch" if isinstance(self.default, bool) else "text"

    def clean(self, value: Any) -> Any:
        """`value` when it is allowed, the nearest allowed number, or the default. Never raises."""
        if self.kind == "choice":
            return value if value in [known for known, _ in self.choices] else self.default
        if self.kind == "switch":
            return value if isinstance(value, bool) else self.default
        if self.kind == "text":
            if not isinstance(value, str):
                return self.default
            # One line without control characters: it travels in a web request and in a word list.
            plain = "".join(" " if unicodedata.category(letter)[0] in "CZ" and letter != "\u200c" else letter for letter in value)
            return " ".join(plain.split())[:MOST_LETTERS].strip()
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return self.default
        return self.number(round((min(self.high, max(self.low, value)) - self.low) / self.step))

    # A slider works in whole steps from 0.
    @property
    def steps(self) -> int:
        return round((self.high - self.low) / self.step)

    def number(self, step: int) -> float | int:
        value = round(self.low + step * self.step, 4)
        return int(value) if isinstance(self.default, int) else float(value)

    def step_of(self, value: float) -> int:
        return round((value - self.low) / self.step)

    def shown(self, value: Any) -> str:
        """A value in words, for the window."""
        if self.kind == "choice":
            return dict(self.choices).get(value, str(value))
        if self.kind == "switch":
            return "On" if value else "Off"
        if self.kind == "text":
            return value or "empty"
        if self.zero and value == self.low:
            return self.zero
        return f"{value:g}{self.unit}"


def values(options: tuple[Option, ...], saved: Any) -> dict[str, Any]:
    """Every option with a safe value: the saved one, or the default when it is missing or bad."""
    saved = saved if isinstance(saved, dict) else {}
    return {option.key: option.clean(saved[option.key]) if option.key in saved else option.default for option in options}


def defaults(options: tuple[Option, ...]) -> dict[str, Any]:
    return {option.key: option.default for option in options}


def with_value(saved: Any, model_key: str, option: Option, value: Any) -> dict[str, dict]:
    """A copy of the saved options of all models with one value changed. A default is not kept."""
    out = {key: dict(own) for key, own in saved.items() if isinstance(own, dict)} if isinstance(saved, dict) else {}
    own = out.setdefault(model_key, {})
    value = option.clean(value)
    if value == option.default:
        own.pop(option.key, None)
    else:
        own[option.key] = value
    if not own:
        del out[model_key]
    return out


def without_model(saved: Any, model_key: str) -> dict[str, dict]:
    """A copy with one model back at its defaults."""
    return {key: dict(own) for key, own in saved.items() if key != model_key and isinstance(own, dict)} if isinstance(saved, dict) else {}


# ---- the options themselves ----

AUTO = "auto"
WHISPER_LANGUAGES = (
    ("en", "English"), ("ar", "Arabic"), (AUTO, "Automatic"), ("zh", "Chinese"), ("nl", "Dutch"), ("fr", "French"),
    ("de", "German"), ("hi", "Hindi"), ("id", "Indonesian"), ("it", "Italian"), ("ja", "Japanese"), ("ko", "Korean"),
    ("fa", "Persian"), ("pl", "Polish"), ("pt", "Portuguese"), ("ru", "Russian"), ("es", "Spanish"), ("sv", "Swedish"),
    ("tr", "Turkish"), ("uk", "Ukrainian"), ("ur", "Urdu"),
)
SENSE_LANGUAGES = (("en", "English"), (AUTO, "Automatic"), ("zh", "Chinese (Mandarin)"), ("yue", "Cantonese"),
                   ("ja", "Japanese"), ("ko", "Korean"))
COHERE_LANGUAGES = tuple(pair for pair in WHISPER_LANGUAGES if pair[0] in
                         ("en", "ar", AUTO, "zh", "nl", "fr", "de", "it", "ja", "ko", "pl", "pt", "es"))
WORDS_HINT = "AcmeLabs, Kubernetes, Hubstaff"

# Finding the speech in the sound is done by Voice Hub itself (Silero), the same way for every model.
LISTENING_OPTIONS = (
    Option("speech_threshold", "How sure it must be that you are speaking",
           "Higher ignores more background noise. Lower catches a quiet voice. No cost.",
           0.5, low=0.2, high=0.9, step=0.05, group=LISTENING),
    Option("pause_seconds", "Pause that ends a sentence",
           "Longer keeps more words together, which helps the model, but text comes later. No cost.",
           1.0, low=0.2, high=2.0, step=0.05, unit=" s", group=LISTENING),
)


def threads_option(default: int = 4) -> Option:
    return Option("threads", "Processor threads", "More can be faster, but leaves less of the processor for other programs.",
                  default, low=1, high=8, group=ADVANCED, reloads=True)


WHISPER_OPTIONS = (
    Option("language", "Language you speak",
           "Pick Arabic for Arabic with some English words. Automatic listens first, which adds about 2 seconds a sentence.",
           "en", choices=WHISPER_LANGUAGES),
    Option("words", "Extra words for this model",
           "Names and terms it should spell your way. A short list is best: a long one can put in words you did not say.",
           "", hint=WORDS_HINT),
    Option("beam_size", "Search width",
           "How many versions of a sentence it compares. 5 can fix hard sentences and is a little slower. Keep 1 for Arabic.",
           1, low=1, high=8),
    *LISTENING_OPTIONS,
    Option("short_window", "Quick mode for short sentences",
           "On studies only the length you spoke. Off always studies 30 seconds: about 3 times slower, sometimes more exact.",
           True, group=ADVANCED),
    Option("retry", "Try again when unsure",
           "Repeats an unclear sentence with looser guesses. Off is faster on bad sound, but may leave repeated words.",
           True, group=ADVANCED),
    Option("temperature", "Guessing freedom",
           "0 always takes the likeliest word. Higher varies more and makes more mistakes; Search width then has no effect.",
           0.0, low=0.0, high=1.0, step=0.1, group=ADVANCED),
    Option("symbols", "Allow symbols",
           "Lets it write marks such as quotes, slashes and #. It may also write marks you did not say. No cost.",
           False, group=ADVANCED),
)
# The same program and options, but this model is there for Arabic.
EGYPTIAN_OPTIONS = (replace(WHISPER_OPTIONS[0], default="ar", note="Arabic also covers the English words in between. "
                            "Automatic listens first, which adds about 2 seconds a sentence."),
                    WHISPER_OPTIONS[1],
                    replace(WHISPER_OPTIONS[2], note="How many versions of a sentence it compares. In tests 5 was slightly better "
                            "for Egyptian; a little slower."),
                    *WHISPER_OPTIONS[3:])
SENSE_OPTIONS = (
    Option("language", "Language you speak", "This model does not know Arabic. Automatic costs no extra time.",
           "en", choices=SENSE_LANGUAGES, reloads=True),
    Option("use_itn", "Punctuation and digits", "On writes “March 21, $2,500.” Off writes plain small letters without marks. No cost.",
           True, reloads=True),
    *LISTENING_OPTIONS,
    threads_option(),
)
PARAKEET_OPTIONS = (
    Option("words", "Extra words for this model",
           "Names and terms it should spell your way, in English letters. Uses a wider search, so it is slightly slower.",
           "", hint=WORDS_HINT, reloads=True),
    Option("beam_size", "Search width",
           "How many versions of a sentence it compares. Higher is slightly slower and uses a little more memory.",
           1, low=1, high=8, reloads=True),
    *LISTENING_OPTIONS,
    Option("words_strength", "Pull of the expected words",
           "How strongly it prefers your words. Too high puts them where you did not say them. Needs words above.",
           2.0, low=0.5, high=5.0, step=0.5, group=ADVANCED, reloads=True),
    Option("blank_penalty", "Catch faint words",
           "Raise it when words go missing. Too high adds words that were not said. No cost.",
           0.0, low=0.0, high=4.0, step=0.5, zero="Off", group=ADVANCED, reloads=True),
    threads_option(),
)
COHERE_OPTIONS = (
    Option("language", "Language you speak",
           "English is the best choice for English with an accent. Automatic also takes Arabic, and both in one sentence.",
           "en", choices=COHERE_LANGUAGES),
    Option("no_fillers", "Leave out “uh” and “um”", "Off writes every one you say. No cost.", True),
    *LISTENING_OPTIONS,
)
# The same options, but this model is there for Arabic and for both languages in one sentence.
COHERE_LARGE_OPTIONS = (replace(COHERE_OPTIONS[0], default=AUTO, note="Automatic takes Arabic, English, and both in one sentence."),
                        *COHERE_OPTIONS[1:])
TINY_DIALECTS = (
    ("ar-EG", "Egyptian"), ("ar", "Modern Standard"), ("ar-Gulf", "Gulf"), ("ar-Levantine", "Levantine"), ("ar-IQ", "Iraqi"),
    ("ar-MA", "Moroccan"), ("ar-DZ", "Algerian"), ("ar-TN", "Tunisian"), ("ar-LY", "Libyan"), ("ar-SD", "Sudanese"),
    ("ar-YE", "Yemeni"), ("ar-MR", "Mauritanian"),
)
_tiny_words = Option("words", "Extra words for this model",
                     "Names it should spell your way. For Arabic sentences write them in Arabic letters, for English ones in English letters.",
                     "", hint=WORDS_HINT)
_tiny_dialect = Option("dialect", "Arabic you speak", "The dialect it expects. No cost.", "ar-EG", choices=TINY_DIALECTS)
TINY_OPTIONS = TINY_ARABIC_OPTIONS = (_tiny_dialect, _tiny_words, *LISTENING_OPTIONS, threads_option(2))
TINY_ENGLISH_OPTIONS = (replace(_tiny_words, note="Names and terms it should spell your way, in English letters. No cost."),
                        *LISTENING_OPTIONS, threads_option(2))
GROQ_OPTIONS = (
    Option("language", "Language you speak",
           "Pick Arabic for Arabic with some English words. Automatic lets Groq find out by itself.",
           "en", choices=WHISPER_LANGUAGES),
    Option("words", "Extra words for this model",
           "Names and terms it should spell your way. They are sent to Groq with each recording.",
           "", hint=WORDS_HINT),
    *LISTENING_OPTIONS,
    Option("temperature", "Guessing freedom",
           "0 is the most exact, and Groq raises it by itself when unsure. Higher varies more and makes more mistakes.",
           0.0, low=0.0, high=1.0, step=0.1, group=ADVANCED),
)
