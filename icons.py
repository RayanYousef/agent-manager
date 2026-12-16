"""Draws the app icon. Run this file to write `assets/icon.ico`."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ICON_PATH = Path(__file__).resolve().parent / "assets" / "icon.ico"

IDLE_COLOR = (59, 130, 246)  # blue
RECORDING_COLOR = (239, 68, 68)  # red


def draw_icon(recording: bool = False, size: int = 256) -> Image.Image:
    """A round badge with a white microphone. Red while recording, blue otherwise."""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    unit = size / 64
    white = (255, 255, 255, 255)

    def box(left: float, top: float, right: float, bottom: float) -> list[float]:
        return [left * unit, top * unit, right * unit, bottom * unit]

    draw.ellipse(box(2, 2, 62, 62), fill=RECORDING_COLOR if recording else IDLE_COLOR)
    draw.rounded_rectangle(box(25, 12, 39, 36), radius=7 * unit, fill=white)  # microphone head
    draw.arc(box(19, 20, 45, 44), start=0, end=180, fill=white, width=round(3 * unit))  # holder
    draw.line(box(32, 44, 32, 51), fill=white, width=round(3 * unit))  # stand
    draw.line(box(24, 51, 40, 51), fill=white, width=round(3 * unit))  # base
    return image


if __name__ == "__main__":
    ICON_PATH.parent.mkdir(exist_ok=True)
    draw_icon().save(ICON_PATH, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
    print(f"wrote {ICON_PATH}")
