"""The characters of the assistant window: folders in assets/characters/, each with pictures and a character.json.

A folder that is missing, damaged or incomplete gives no picture and a line in the log, never an error.
The format is described in assets/characters/README.md.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image
from PySide6.QtGui import QImage

log = logging.getLogger("characters")

FOLDER = Path(__file__).resolve().parent / "assets" / "characters"
DESCRIPTION = "character.json"
FIRST, NOBODY = "", "none"  # values of the setting beside a folder's name: the first one found, and no character
MOST_BYTES = 20_000_000
MOST_SIDE = 4096
ASPECT = (0.98, 1.02)  # the body picture is square


@dataclass
class Face:
    picture: QImage
    eyes: QImage | None = None
    forehead: QImage | None = None


@dataclass
class Character:
    name: str
    body: QImage
    faces: dict[str, Face] = field(default_factory=dict)
    moods: dict[str, list[str]] = field(default_factory=dict)  # mood: a face, or the closed and the open mouth
    head: tuple[float, float, float, float] = (0, 0, 1, 1)  # where the head picture sits on the body, in parts of it
    pivot: tuple[float, float] = (0.5, 0.88)  # the point of the head picture it turns around
    lights: dict[str, QImage] = field(default_factory=dict)  # "chest", "chest_hot", "lines"
    chest_at: tuple[float, float] | None = None
    eyes_at: list[tuple[float, float]] = field(default_factory=list)

    def face(self, mood: str, open_mouth: bool = False) -> Face | None:
        names = self.moods.get(mood) or self.moods.get("calm") or list(self.faces)[:1]
        return self.faces.get(names[-1 if open_mouth else 0]) if names else None


def _number(value, low: float = -1.0, high: float = 2.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{value!r} is not a number between {low} and {high}")
    return float(value)


def _point(value) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{value!r} is not a point like [0.5, 0.8]")
    return _number(value[0]), _number(value[1])


def _picture(folder: Path, name, brightness: float = 1.0, contrast: float = 1.0) -> QImage:
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError(f"{name!r} is not the name of a file in the character's folder")
    path = folder / name
    if path.stat().st_size > MOST_BYTES:
        raise ValueError(f"{name} is too large")
    with Image.open(path) as opened:
        if max(opened.size) > MOST_SIDE:
            raise ValueError(f"{name} is larger than {MOST_SIDE} points")
        picture = opened.convert("RGBA")
    if brightness != 1.0 or contrast != 1.0:
        alpha = picture.getchannel("A")
        colours = picture.convert("RGB")
        # Around the middle grey, as a browser does it, and not around the picture's own average.
        colours = colours.point([max(0, min(255, round(((level / 255 - 0.5) * contrast + 0.5) * brightness * 255))) for level in range(256)] * 3)
        picture = colours.convert("RGBA")
        picture.putalpha(alpha)
    data = picture.tobytes("raw", "RGBA")
    return QImage(data, picture.width, picture.height, picture.width * 4, QImage.Format_RGBA8888).convertToFormat(QImage.Format_ARGB32_Premultiplied)


def names(folder: Path | None = None) -> dict[str, str]:
    """The characters found now, as {folder name: name shown}, in order of the name shown."""
    found: dict[str, str] = {}
    try:
        places = [place for place in (folder or FOLDER).iterdir() if (place / DESCRIPTION).is_file()]
    except OSError:
        return {}
    for place in places:
        shown = place.name
        try:
            told = json.loads((place / DESCRIPTION).read_text(encoding="utf-8")).get("name")
            if isinstance(told, str) and told.strip():
                shown = " ".join(told.split())[:40]
        except Exception:
            shown = f"{place.name} (damaged)"
        while shown in found.values():
            shown += f" ({place.name})"
        found[place.name] = shown
    return dict(sorted(found.items(), key=lambda entry: entry[1].casefold()))


def chosen(setting: str, folder: Path | None = None) -> str:
    """The folder the setting means now, or an empty text for no character."""
    if setting == NOBODY:
        return ""
    found = names(folder)
    return next(iter(found), "") if setting == FIRST else setting if setting in found else ""


def load(name: str, folder: Path | None = None) -> Character | None:
    """The character in the folder `name`, or None when its files are missing or damaged."""
    if not name or Path(name).name != name:
        return None
    place = (folder or FOLDER) / name
    try:
        told = json.loads((place / DESCRIPTION).read_text(encoding="utf-8"))
        looks = _number(told.get("brightness", 1.0), 0.1, 4), _number(told.get("contrast", 1.0), 0.1, 4)
        made = Character(str(told.get("name") or name), _picture(place, told["body"], *looks))
        if not ASPECT[0] <= made.body.width() / made.body.height() <= ASPECT[1]:
            raise ValueError("the body picture must be square")
        for key, face in (told.get("faces") or {}).items():
            made.faces[key] = Face(_picture(place, face["picture"], *looks),
                                   *(_picture(place, face[part]) if face.get(part) else None for part in ("eyes", "forehead")))
        for mood, wanted in (told.get("moods") or {}).items():
            wanted = [wanted] if isinstance(wanted, str) else list(wanted)
            if not wanted or any(face not in made.faces for face in wanted):
                raise ValueError(f"the mood {mood} names a face that is not there")
            made.moods[mood] = wanted
        head = told.get("head") or {}
        made.head = tuple(_number(head.get(key, default)) for key, default in (("left", 0), ("top", 0), ("width", 1), ("height", 1)))
        if made.head[2] <= 0 or made.head[3] <= 0:
            raise ValueError("the head has no size")
        made.pivot = _point(head.get("turns_around", [0.5, 0.88]))
        made.lights = {key: _picture(place, picture) for key, picture in (told.get("lights") or {}).items()}
        made.chest_at = _point(told["chest_at"]) if told.get("chest_at") else None
        made.eyes_at = [_point(eye) for eye in told.get("eyes_at") or []]
        return made
    except Exception as error:  # whatever is wrong with the files, the window works without a picture
        log.warning("the character %s cannot be shown: %s", name, error)
        return None
