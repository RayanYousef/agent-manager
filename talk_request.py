"""Whether the owner asks for the last moments of talk, and for how much of it. Plain rules, no model.

    "Phantom, check the last two minutes"  -> 120        "شوف آخر تلاتين ثانية"  -> 30
    "What did we just decide?"             -> 0, which means: as much as is kept
    "Check the last session"               -> None

What this says yes to sends other people's words to a program. So it needs a length AND that it is about talk, and
when in doubt it says no: the owner can ask again, or press the key.
"""
from __future__ import annotations

import re

MOST_SECONDS = 3600

_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "couple": 2, "three": 3, "few": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
    "واحده": 1, "اتنين": 2, "اثنين": 2, "تلات": 3, "تلاته": 3, "ثلاث": 3, "ثلاثه": 3, "كام": 3, "كم": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
    "ست": 6, "سته": 6, "سبع": 7, "تمن": 8, "تسع": 9, "عشر": 10, "عشره": 10, "خمستاشر": 15, "عشرين": 20, "تلاتين": 30, "ثلاثين": 30,
    "اربعين": 40, "خمسين": 50, "ستين": 60, "تسعين": 90,
}
_WORD = "|".join(sorted(map(re.escape, _NUMBERS), key=len, reverse=True))
_COUNT = rf"(?:(?P<count>\d+(?:\.\d+)?|{_WORD})(?:\s+of)?[\s-]+)?"
_UNIT = r"(?P<unit>minutes?|mins?|seconds?|secs?|دقيقتين|دقيقه|دقايق|دقائق|ثانيتين|ثانيه|ثواني)(?P<half>\s+(?:and a half|ونص|ونصف))?"
_LAST = r"(?:last|past|previous|latest|اخر|الاخر|لاست)"
_SMALL = r"(?:\s+(?:the|a|about|around|like|just|of|ال|حوالي|مثلا|كده|بتاع))*"
_HALF = r"(?P<halfof>half\s+(?:a|an|of a)|half|نص|نصف)\s+(?P<halfunit>minute|دقيقه)"
_LENGTH = re.compile(rf"\b{_LAST}{_SMALL}\s+(?:{_HALF}|{_COUNT}{_UNIT})\b")
# "Phantom, the 2 minutes": in Arabic the word "last" may come behind: "الدقيقتين اللي فاتوا"
_PASSED = re.compile(rf"(?:{_HALF}|(?:ال)?{_COUNT}(?:ال)?{_UNIT})\s+(?:اللي\s+فات\w*|الاخيره?|الاخيرتين|الماضيه|الماضيتين)")

# It is about talk: listen to it, look at it, or what was said.
_TALK = re.compile(
    r"\b(?:check|listen|hear|heard|send|summari[sz]e|summary|sum up|recap|review|look at|go over|go through|analy[sz]e|"
    r"note down|write down|take notes?|catch(?: me)? up|say|said|talk(?:ed|ing)?|discuss(?:ed|ing)?|deci(?:de|ded|sion|sions)|agree[d]?|miss(?:ed)?|"
    r"conversation|meeting|call|"
    r"(?:و|ف)?(?:شوف|شوفلي|شوفي|بص|راجع|راجعلي|لخص|لخصلي|لخصي|ملخص|ابعت|ابعتلي|ابعتي|اسمع|اسمعي|حلل|اكتب|اكتبلي|قولي|قوللي|هات|خد|تشيك|سامري|"
    r"قلنا\w*|قولنا\w*|اتقال|اتقالت|قالوا\w*|قال|اتكلمنا|كلمنا|بنتكلم|بنقول|قررنا\w*|قرار|القرار|اتفقنا|ناقشنا|فاتني|الاجتماع|المكالمه|الميتنج|الكلام))\b")
_OTHER_THINGS = (r"videos?|clips?|songs?|musics?|tracks?|films?|movies?|episodes?|podcasts?|recordings?|logs?|sessions?|runs?|tests?|builds?|games?|"
                 r"files?|commits?|cpu|memory|usage|chart|graph|audio|traffic|requests?|errors?|messages?|"
                 r"فيديو|الفيديو|اغنيه|الاغنيه|فيلم|الفيلم|لوج|اللوج|الحلقه|حلقه|جيم|الجيم|اللعبه|السيشن|سيشن|تسجيل|التسجيل|الملف|البودكاست|الرسايل")
_OF_SOMETHING = re.compile(rf"^\s*(?:(?:of|from|in|on|for|into|من|في|بتوع|بتاعه?|بتاعت|على)\s+)(?:(?:the|this|that|my|your|a|our|ال)\s+)?(?:\w+\s+)?(?:{_OTHER_THINGS})\b")
_NOT = re.compile(
    r"\b(?:don't|dont|do not|never|not|without|stop|no need|ما?ت(?:بعت|شوف|سمع|لخص|راجع|كتب|بص|حلل)\w*ش|مت\w+ش|ماتـ?\w+ش|بلاش|مش عايز\w*|مش محتاج\w*|من غير)\b")
# Setting the length is about the setting: "keep the last two minutes", "set the memory to two minutes".
_SETTING = re.compile(r"\b(?:keep|set|change|setting|remember only|خلي\w*|اضبط|غير|احفظ)\b")
_JUST = re.compile(
    r"\bwhat\s+(?:did|have|were|was|are)\s+(?:we|they|i|he|she|you all|everybody|everyone)\s+(?:all\s+)?(?:just|just now)\s+"
    r"(?:say|said|saying|decid\w*|agree\w*|discuss\w*|talk\w*(?:\s+about)?)\b|"
    r"\bwhat\s+(?:did|have)\s+we\s+(?:say|said|decided?|agreed?(?:\s+on)?|discuss(?:ed)?|talk(?:ed)?\s+about)\s+(?:right\s+|just\s+)?now\b|"
    r"\b(?:احنا\s+)?(?:لسه\s+)?(?:كنا\s+)?(?:قلنا|قولنا|قررنا|اتفقنا\s+على|اتفقنا|اتكلمنا\s+في|بنقول|بنتكلم\s+في)\s+(?:ايه|على\s+ايه|في\s+ايه)\s+(?:دلوقتي|دلوقت|حالا|من\s+شويه)\b|"
    r"\bايه\s+(?:اللي\s+)?(?:احنا\s+)?(?:لسه\s+)(?:قلناه|قولناه|قررناه|اتفقنا\s+عليه|اتكلمنا\s+فيه)\b")
# How the owner wants the answer says nothing about what they ask for: "check the last minute, answer without sound".
_VOICE = r"(?:sounds?|voices?|audio|(?:ال)?(?:صوت|سوت|صوط|سوط|فويس))"
_WITHOUT = rf"(?:with ?out|with no|من ?غير|بدون|بلا)\s+(?:(?:a|any|the|your)\s+)?{_VOICE}"
_HOW = re.compile(
    rf"\b(?:(?:and|then|but|please|just|بس)\s+)*(?:و|ف)?(?:answer|reply|respond|رد|ردي|ردلي|جاوب|جاوبني)(?:\s+(?:me|to me|please|just|عليا|علي|عليه|بس))*\s+(?:{_WITHOUT}|silently)(?=[\s,.?]|$)|"
    rf"(?:^|[,.?])\s*(?:(?:and|but|و|بس)\s+)?{_WITHOUT}(?:\s+(?:please|لو سمحت|من فضلك))?\s*(?=[,.?]|$)")


def _plain(text: str) -> str:
    """Lower case, one kind of each Arabic letter, digits as 0-9, no marks."""
    text = text.lower().translate(str.maketrans("٠١٢٣٤٥٦٧٨٩أإآىة’،؟", "0123456789ااايه',?"))
    text = re.sub("[\u064b-\u0652\u0640]", "", text)
    text = re.sub(r"\bthirty five\b", "35", text).replace("forty five", "forty-five")
    return re.sub(r"[ \t\n]+", " ", re.sub(r"[^\w\s'.,?-]", " ", text)).strip()


def _seconds(found: re.Match) -> int | None:
    parts = found.groupdict()
    if parts.get("halfof"):
        return 30
    unit, count = parts["unit"], parts["count"]
    if unit in ("دقيقتين", "ثانيتين"):
        number = 2.0
    elif count:
        number = float(_NUMBERS.get(count, 0) or count)
    elif unit in ("minutes", "mins", "seconds", "secs", "دقايق", "دقائق", "ثواني"):
        return 0  # "the last minutes": as much as there is
    else:
        number = 1.0
    if parts.get("half"):
        number += 0.5
    minutes = unit.startswith("min") or unit.startswith("دق")
    seconds = round(number * (60 if minutes else 1))
    return min(seconds, MOST_SECONDS) if seconds >= 5 else None  # "the last second" is no length of talk


def asked_seconds(text: str) -> int | None:
    """How many of the last seconds of talk the owner asks for; 0: as much as is kept; None: it is not such a request."""
    text = _HOW.sub(" , ", _plain(text))
    if _NOT.search(text):
        return None
    if found := _LENGTH.search(text) or _PASSED.search(text):
        around = text[:found.start()] + " | " + text[found.end():]
        if _OF_SOMETHING.match(text[found.end():]) or _SETTING.search(text) or not _TALK.search(around):
            return None
        return _seconds(found)
    return 0 if _JUST.search(text) else None
