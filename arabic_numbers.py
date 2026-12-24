"""Writes the numbers in an Arabic text as words, the way they are said in Egypt.

The Arabic voice cannot read digits: "3:30" or "2500" comes out as noise. Words it reads well.
"""
from __future__ import annotations

import re

ONES = ("صفر", "واحد", "اتنين", "تلاتة", "أربعة", "خمسة", "ستة", "سبعة", "تمانية", "تسعة", "عشرة",
        "حداشر", "اتناشر", "تلتاشر", "أربعتاشر", "خمستاشر", "ستاشر", "سبعتاشر", "تمنتاشر", "تسعتاشر")
TENS = ("", "", "عشرين", "تلاتين", "أربعين", "خمسين", "ستين", "سبعين", "تمانين", "تسعين")
HUNDREDS = ("", "مية", "ميتين", "تلتمية", "ربعمية", "خمسمية", "ستمية", "سبعمية", "تمنمية", "تسعمية")
SHORT = ("", "", "", "تلات", "أربع", "خمس", "ست", "سبع", "تمن", "تسع", "عشر")  # before "thousands" and "millions"
ENGLISH = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
TIME = re.compile(r"(?<![\d:.])(\d{1,2}):([0-5]\d)(?![\d:])")
NUMBER = re.compile(r"(?P<word>[A-Za-z]+[ -]?)?(?<![\d.,])(?P<number>\d{1,3}(?:,\d{3})+|\d+)(?P<part>\.\d+)?(?P<percent> ?[%٪])?(?![\d])")


def _group(number: int, one: str, two: str, many: str) -> str:
    """Thousands and millions: "ألف", "ألفين", "تلات آلاف", "حداشر ألف"."""
    if number == 1:
        return one
    if number == 2:
        return two
    return f"{SHORT[number]} {many}" if number <= 10 else f"{words(number)} {one}"


def words(number: int) -> str:
    """A whole number below a thousand million, in words."""
    parts = []
    millions, rest = divmod(number, 1_000_000)
    thousands, rest = divmod(rest, 1000)
    if millions:
        parts.append(_group(millions, "مليون", "اتنين مليون", "مليون"))
    if thousands:
        parts.append(_group(thousands, "ألف", "ألفين", "آلاف"))
    hundreds, rest = divmod(rest, 100)
    if hundreds:
        parts.append(HUNDREDS[hundreds])
    if rest >= 20:
        tens, ones = divmod(rest, 10)
        if ones:
            parts.append(ONES[ones])
        parts.append(TENS[tens])
    elif rest or not parts:
        parts.append(ONES[rest])
    return " و".join(parts)


def _time(found: re.Match) -> str:
    hour, minute = int(found[1]), int(found[2])
    if hour > 24:
        return found[0]
    hour = hour % 12 or 12
    if minute == 45:
        return f"{ONES[hour % 12 + 1]} إلا ربع"
    end = {0: "", 15: " وربع", 20: " وتلت", 30: " ونص"}.get(minute, f" و{words(minute)} دقيقة")
    return ONES[hour] + end


def _number(found: re.Match) -> str:
    word, plain = found["word"] or "", found["number"].replace(",", "")
    percent = " في المية" if found["percent"] else ""
    if word and int(plain) < len(ENGLISH) and not found["part"] and not percent:
        return word + (" " if word[-1].isalpha() else "") + ENGLISH[int(plain)]  # "iPhone 5" is said in English
    if (plain[0] == "0" and len(plain) > 1) or len(plain) > 9:
        said = " ".join(ONES[int(digit)] for digit in plain)  # a phone number or a code
    else:
        said = words(int(plain))
    if found["part"]:
        said += " فاصلة " + " ".join(ONES[int(digit)] for digit in found["part"][1:])
    return word + (" " if word and word[-1].isalpha() else "") + said + percent


def spell_numbers(text: str) -> str:
    """`text` with its times and numbers in words."""
    return NUMBER.sub(_number, TIME.sub(_time, text.translate(DIGITS)))
