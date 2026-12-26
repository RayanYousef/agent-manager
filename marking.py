"""Where a spoken sentence stands in a text on the screen, which may be written a little differently.

What is spoken has no formatting marks, link addresses or new lines. So only letters and digits are compared.
"""
from __future__ import annotations

ENDS = 14  # letters at both ends of a sentence that are enough to find it when something in the middle differs


def letters(text: str) -> str:
    return "".join(letter for letter in text.lower() if letter.isalnum())


def find_sentence(shown: str, sentence: str, before: int = 0) -> tuple[int, int] | None:
    """The start and end of `sentence` in `shown`, or None. `before`: letters spoken before it, to tell two equal ones apart."""
    places = [index for index, letter in enumerate(shown) if letter.isalnum()]
    plain, wanted = "".join(shown[index].lower()[:1] for index in places), "".join(letter.lower()[:1] for letter in sentence if letter.isalnum())
    if not wanted:
        return None
    start, length = _nearest(plain, wanted, before), len(wanted)
    if start < 0 and length > 2 * ENDS:
        start = _nearest(plain, wanted[:ENDS], before)
        end = plain.find(wanted[-ENDS:], start + ENDS) if start >= 0 else -1
        if end < 0 or end + ENDS - start > 2 * length + 200:
            return None
        length = end + ENDS - start
    if start < 0:
        return None
    end = places[start + length - 1] + 1
    while end < len(shown) and not shown[end].isalnum() and not shown[end].isspace():
        end += 1  # its full stop, and a closing quote
    return places[start], end


def _nearest(text: str, wanted: str, near: int) -> int:
    found, best = text.find(wanted), -1
    while found >= 0:
        if best < 0 or abs(found - near) < abs(best - near):
            best = found
        found = text.find(wanted, found + 1)
    return best
