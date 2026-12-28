"""Was this said to the assistant? Decided from the words a local speech model heard, by plain rules on this PC.

The owner chooses the word. The speech model may write it in Arabic or in English letters and spell it its own way
("Phantom", "Fantom", "Fantum", "فانتوم", "فنتوم"), so words are compared by how they sound, not letter by letter.

The name anywhere is a call. It is taken off the request where one speaks *to* somebody: at the beginning, after
"يا" or "hey", or as the very last word after a comma. In "Tell Phantom I am late" it stays.

When the word was only recognised by its sound, the finished text has the last word (`Call.doubted`): half sure, and nothing like
the word written down, was ordinary talk.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

LEAST_LETTERS = 4  # a shorter word sounds like too many others
MOST_LETTERS = 30
LONG_ENOUGH = 4  # so many consonants in the same order are the word, however the vowels are written
HARDLY_ALIKE = 0.6  # enough where the word was certainly said
NEARLY = 0.8  # enough among the FIRST_WORDS, whatever stands before it: "أنا فانتو" for "يا فانتوم" (28 December 2026)
FIRST_WORDS = 3
SURE_ENOUGH = 3.0  # from here on the sound alone counts, whatever was written down, on most levels of strictness.py. Of 73 real requests 5 were written without the
# word, 4 of them with 3.4 or more. Ordinary talk without the word had 2.5 at most, but for one case (26 to 28 December 2026)
ALIKE = 0.8  # how equal the sounds must be otherwise, 0 to 1

# Words that may stand before the name, in the way `sound` writes them. They are also taken off the request.
BEFORE = ("hey", "hi", "hello", "ok", "okay", "yo", "oh", "so", "well", "please", "yes", "no", "now", "and", "listen", "good morning",
          "يا", "طيب", "طب", "اوكي", "أوكيه", "هاي", "الو", "ألو", "بص", "اسمع", "لو سمحت", "ايوه", "أيوة", "لا", "صباح الخير", "مساء الخير", "و", "اه", "ماشي", "تمام")
TO = ("يا", "hey", "ya", "هاي")  # right before the name these make it a call anywhere in a sentence

# "Phantom, stop listening" switches always listening off, here on this PC.
STOP_LISTENING = ("stop listening", "don't listen", "stop listening to me", "stop hearing", "بطل تسمع", "بطل تسمعني", "متسمعش", "ما تسمعش",
                  "متسمعنيش", "وقف السمع", "وقف الاستماع", "اقفل السمع", "اقفل الاستماع", "وقف listening", "اقفل المايك")

# The answer to "I didn't send that", when it is the whole answer.
SEND_IT = ("send it", "send that", "send this", "send", "ابعت", "ابعته", "ابعتها", "ابعتيه", "ابعتيها", "ابعتهم", "ابعت ده", "ابعت الكلام ده", "ابعتهاله", "ابعتهوله",
           "أرسل", "أرسله", "أرسلها")
BESIDE = ("please", "now", "yes", "yeah", "ok", "okay", "just", "أيوه", "اه", "نعم", "طيب", "طب", "تمام", "ماشي", "خلاص", "دلوقتي", "لو سمحت", "يلا")  # may stand around it

ARABIC = {
    "ا": "a", "أ": "a", "إ": "i", "آ": "a", "ى": "a", "ة": "a", "ع": "", "ء": "", "ئ": "", "ؤ": "u", "و": "u", "ي": "i",
    "ب": "b", "پ": "b", "ت": "t", "ط": "t", "د": "d", "ض": "d", "ث": "s", "س": "s", "ص": "s", "ذ": "z", "ز": "z", "ظ": "z",
    "ج": "g", "چ": "g", "غ": "g", "ق": "k", "ك": "k", "ح": "h", "ه": "h", "خ": "h", "ف": "f", "ڤ": "f", "ل": "l", "م": "m", "ن": "n", "ر": "r", "ش": "$",
}
LATIN = (("tion", "$n"), ("sch", "$"), ("sh", "$"), ("ch", "$"), ("ph", "f"), ("th", "t"), ("kh", "h"), ("gh", "g"), ("ck", "k"), ("qu", "ku"), ("x", "ks"),
         ("ce", "se"), ("ci", "si"), ("cy", "si"), ("c", "k"), ("q", "k"), ("j", "g"), ("p", "b"), ("v", "f"), ("w", "u"), ("oo", "u"), ("ee", "i"),
         ("ou", "u"), ("o", "u"), ("e", "i"), ("y", "i"))
_MARKS = re.compile("[\u064b-\u065f\u0670\u0640\u200c-\u200f]")  # vowel marks, the long stroke and hidden marks
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


def sound(word: str) -> str:
    """How a word sounds, in a few plain letters. The same for "Phantom", "fantom" and nearly for "فانتوم"."""
    word = _MARKS.sub("", word.lower()).replace("'", "").replace("’", "")
    for written, heard in LATIN:
        word = word.replace(written, heard)
    word = "".join(ARABIC.get(letter, letter) for letter in word)
    word = re.sub(r"[^a-z0-9$]", "", word)
    return re.sub(r"(.)\1+", r"\1", word)  # a doubled letter sounds like one


def _bones(heard: str) -> str:
    return re.sub(r"(.)\1+", r"\1", re.sub("[aiu]", "", heard))


def _last_vowel(heard: str) -> str:
    """What stands between the last two consonants."""
    found = re.search(r"[^aiu]([aiu]*)[^aiu][aiu]*$", heard)
    return found[1] if found else ""


def _same(one: str, other: str, loose: bool = False) -> bool:
    """Whether two sounds are the same word. `loose`: also without the "u" that is normally written."""
    if one == other:
        return True
    bones, others = _bones(one), _bones(other)
    if len(bones) >= LONG_ENOUGH:  # with noise around, the model writes an "m" at the end as an "n": "فانتون"
        bones, others = (re.sub("n$", "m", found) for found in (bones, others))
    if not bones or bones != others or one[0] != other[0] and one[0] not in "aiu":
        return False
    # An "o" or "u" in a name is always written, as "و" in Arabic: "فانتوم" is the name, "فأنتم" is "so you".
    ends = _last_vowel(one), _last_vowel(other)
    if not loose and "" in ends and any("u" in end for end in ends):
        return False
    # The same consonants. Arabic leaves short vowels out, so they only have to fit when there are few consonants.
    return len(bones) >= LONG_ENOUGH or SequenceMatcher(None, one, other).ratio() >= ALIKE


_BEFORE = {tuple(sound(part) for part in phrase.split()) for phrase in BEFORE}
_TO = {sound(word) for word in TO}
_SEND = {"".join(sound(part) for part in _WORD.findall(phrase)) for phrase in SEND_IT}
_BESIDE = {sound(part) for phrase in BESIDE for part in phrase.split()}
_STOP = {" ".join(sound(part) for part in _WORD.findall(phrase)) for phrase in STOP_LISTENING}


def problem(word: str) -> str:
    """Why this cannot be the word, in words for the owner, or ""."""
    parts = _WORD.findall(word)
    letters = sum(len(part) for part in parts)
    if not parts:
        return "Type a word first."
    if len(parts) > 3 or letters > MOST_LETTERS:
        return "That is too long. Use one word, or two or three short ones."
    if letters < LEAST_LETTERS or len(_bones("".join(sound(part) for part in parts))) < 2:
        return "That is too short: many other words sound like it. Use a longer word."
    if any(character.isdigit() for character in word):
        return "Use letters only. Numbers are written down in too many ways."
    if tuple(sound(part) for part in parts) in _BEFORE:
        return "You say that all the time, so it would start by mistake. Use a name."
    return ""


class Call:
    """Finds the owner's word in what was heard."""

    def __init__(self, word: str) -> None:
        self.word = " ".join(word.split())
        self._parts = [sound(part) for part in _WORD.findall(word)]

    def _find(self, words: list[re.Match]) -> list[tuple[int, int]]:
        """Every place of the word: (number of its first word, number of the word after it)."""
        sounds = [sound(match[0]) for match in words]
        size, found, joined = len(self._parts), [], "".join(self._parts)
        for at in range(len(sounds)):
            # The owner's own "Phantom" was once written down as "فانتم". At the beginning that is the name; "فأنتم" is "so you".
            loose = size == 1 and "أ" not in words[at][0] and self._only_before(sounds[:at])
            if at + size <= len(sounds) and all(_same(one, other, loose) for one, other in zip(sounds[at:at + size], self._parts)):
                found.append((at, at + size))
            elif size > 1 and _same(sounds[at], joined):  # two words written as one
                found.append((at, at + 1))
            elif size == 1 and at + 2 <= len(sounds) and sounds[at] and sounds[at + 1] and sounds[at] + sounds[at + 1] == joined:
                found.append((at, at + 2))  # one word written as two: "Fan Tom"
        return found

    def _only_before(self, sounds: list[str]) -> bool:
        """Whether these are only words such as "okay" and "يا"."""
        while sounds:
            size = next((size for size in (2, 1) if tuple(sounds[:size]) in _BEFORE), 0)
            if not size:
                return False
            sounds = sounds[size:]
        return True

    def _calls(self, text: str) -> list[tuple[int, int]]:
        """The places where the word calls somebody and is no part of the request, as (start, end), with the words that belong to it."""
        words = list(_WORD.finditer(text))
        sounds, places = [sound(match[0]) for match in words], []
        for first, after in self._find(words):
            begin, end = words[first].start(), words[after - 1].end()
            if self._only_before(sounds[:first]) or places and places[-1] == (0, words[first - 1].end()):  # said twice: still only the call
                places = [(0, end)]
            elif first and sounds[first - 1] in _TO:
                places.append((words[first - 1].start(), end))
            elif after == len(words) and re.search(r"[,،.!?؟]\s*$", text[:begin]):
                places.append((begin, end))
        return places

    def said_in(self, text: str) -> bool:
        """Whether the name is in it. Anywhere counts: the owner hardly ever talks about the assistant (26 December 2026)."""
        return bool(self._find(list(_WORD.finditer(text))))

    def written(self, text: str) -> tuple[int, int] | None:
        """Where the word stands in a text, as (start, end), also when it is only a little like it at a place where one calls
        somebody: at the beginning, or after "يا" and "hey"."""
        words = list(_WORD.finditer(text))
        if found := self._find(words):
            first, after = found[0]
            return words[first].start(), words[after - 1].end()
        if len(self._parts) != 1:
            return None
        sounds = [sound(match[0]) for match in words]
        for at, match in enumerate(words):
            called = at < 3 and self._only_before(sounds[:at]) or at and sounds[at - 1] in _TO
            if called and self._hardly_alike(sounds[at]):
                return match.start(), match.end()
        return self._nearly_first(words)

    def _nearly_first(self, words: list[re.Match]) -> tuple[int, int] | None:
        """The word among the first ones, with a sound missing or wrong: a small word in front may be written wrong too."""
        name = _bones(self._parts[0])
        for match in words[:FIRST_WORDS]:
            heard = _bones(sound(match[0]))
            # "فأنت" is "so you", as in `_find`; and "فتمام" begins with other consonants.
            if heard[:2] == name[:2] and "أ" not in match[0] and SequenceMatcher(None, heard, name).ratio() >= NEARLY:
                return match.start(), match.end()
        return None

    def _hardly_alike(self, heard: str) -> bool:
        return SequenceMatcher(None, _bones(heard), _bones(self._parts[0])).ratio() >= HARDLY_ALIKE

    def doubted(self, text: str, sure: float, enough: float = SURE_ENOUGH) -> bool:
        """Whether this was ordinary talk: the sound was not sure `enough`, and nobody wrote down anything like the word."""
        return bool(_WORD.search(text)) and sure < enough and self.written(text) is None

    def without(self, text: str, said: bool = False) -> str:
        """The request without the call: "Hey Phantom, start my timer." -> "Start my timer."

        `said`: the word was recognised by its sound, so at the beginning it may be written in any way that is a little like it.
        """
        places = self._calls(text)
        if said and not places and len(self._parts) == 1:
            words = list(_WORD.finditer(text))
            for at, match in enumerate(words[:3]):
                if not self._only_before([sound(word[0]) for word in words[:at]]):
                    break
                if self._hardly_alike(sound(match[0])):
                    places = [(0, match.end())]
            if not places and (near := self._nearly_first(words)):
                places = [near]
        for begin, end in reversed(places):
            left, right = text[:begin].rstrip(" ,،-–"), text[end:].lstrip(" ,،.!?؟:-–…")
            text = f"{left} {right}".strip() if right else left + ("." if re.search(r"\w$", left) and "." in text[end:] else "")
        text = text.strip()
        return text[:1].upper() + text[1:] if re.search(r"\w", text) else ""


def says_send(answer: str) -> bool:
    """Whether the answer, without the call, only says that it shall be sent. "Send it to Sam" is a request, "don't send it" is none."""
    return "".join(heard for match in _WORD.finditer(answer) if (heard := sound(match[0])) not in _BESIDE) in _SEND


def stops_listening(request: str) -> bool:
    """Whether the request, without the call, only asks to stop listening."""
    words = [sound(match[0]) for match in _WORD.finditer(request)]
    please = {sound("please"), sound("now"), sound("دلوقتي"), sound("خلاص")}
    return " ".join(word for word in words if word not in please) in _STOP
