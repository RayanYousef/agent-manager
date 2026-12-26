"""The two talk shortcuts: what they can be, how they are named, and how a key press is matched.

A shortcut is saved in settings.json as a small dict:
- {"mouse": 3}  the middle button; 4 and 5 are the two side buttons ("Back" and "Forward")
- {"key": 32, "mods": ["Ctrl", "Alt"]}  a Windows virtual key code, with the keys held with it

Left and right mouse buttons are never allowed: the PC could not be used any more.
"""
from __future__ import annotations

import ctypes

MODIFIERS = ("Ctrl", "Alt", "Shift", "Win")
VK_ESCAPE = 0x1B
# Keys that are only ever held with another key, never a shortcut by themselves.
MODIFIER_KEYS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
MASK_KEY = 0xE8  # an unused key, tapped so a swallowed Alt or Win press does not open a menu

NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x13: "Pause", 0x14: "Caps Lock", 0x20: "Space",
    0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up",
    0x27: "Right", 0x28: "Down", 0x2C: "Print Screen", 0x2D: "Insert", 0x2E: "Delete", 0x5D: "Menu",
    0x60: "Num 0", 0x61: "Num 1", 0x62: "Num 2", 0x63: "Num 3", 0x64: "Num 4", 0x65: "Num 5",
    0x66: "Num 6", 0x67: "Num 7", 0x68: "Num 8", 0x69: "Num 9", 0x6A: "Num *", 0x6B: "Num +",
    0x6D: "Num -", 0x6E: "Num .", 0x6F: "Num /", 0x90: "Num Lock", 0x91: "Scroll Lock",
    0xAD: "Mute", 0xAE: "Volume Down", 0xAF: "Volume Up", 0xB0: "Next Track", 0xB1: "Previous Track",
    0xB2: "Stop Media", 0xB3: "Play/Pause", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".",
    0xBF: "/", 0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
}
MOUSE_NAMES = {3: "Middle mouse button", 4: "Mouse 4", 5: "Mouse 5"}

DEFAULT_DICTATE = {"mouse": 5}
DEFAULT_REQUEST = {"mouse": 4}
DEFAULT_TALK = {"key": 0x54, "mods": ["Ctrl", "Alt"]}  # T

_user32 = ctypes.WinDLL("user32")
_user32.GetAsyncKeyState.restype = ctypes.c_short


def key_name(vk: int) -> str:
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk)  # letters and digits by their English names, whatever the keyboard layout
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    return NAMES.get(vk, f"Key {vk:#04x}")


def describe(shortcut: dict | None) -> str:
    """The shortcut in words, such as "Mouse 4" or "Ctrl+Alt+Space"."""
    if not shortcut:
        return "Not set"
    if "mouse" in shortcut:
        return MOUSE_NAMES.get(shortcut["mouse"], f"Mouse {shortcut['mouse']}")
    return "+".join([*[mod for mod in MODIFIERS if mod in shortcut.get("mods", [])], key_name(shortcut["key"])])


def valid(shortcut: object) -> bool:
    if not isinstance(shortcut, dict):
        return False
    if "mouse" in shortcut:
        return shortcut["mouse"] in MOUSE_NAMES
    key = shortcut.get("key")
    mods = shortcut.get("mods", [])
    return (isinstance(key, int) and key not in MODIFIER_KEYS and key != VK_ESCAPE
            and isinstance(mods, list) and all(mod in MODIFIERS for mod in mods))


def same(a: dict | None, b: dict | None) -> bool:
    if not a or not b:
        return False
    if "mouse" in a or "mouse" in b:
        return a.get("mouse") == b.get("mouse")
    return a.get("key") == b.get("key") and set(a.get("mods", [])) == set(b.get("mods", []))


def held_modifiers() -> list[str]:
    """The modifier keys held down right now."""
    down = lambda vk: bool(_user32.GetAsyncKeyState(vk) & 0x8000)
    held = {"Ctrl": down(0x11), "Alt": down(0x12), "Shift": down(0x10), "Win": down(0x5B) or down(0x5C)}
    return [mod for mod in MODIFIERS if held[mod]]


def matches_key(shortcut: dict | None, vk: int, mods: list[str]) -> bool:
    return bool(shortcut) and "key" in shortcut and shortcut["key"] == vk and set(shortcut.get("mods", [])) == set(mods)


def matches_mouse(shortcut: dict | None, number: int) -> bool:
    return bool(shortcut) and shortcut.get("mouse") == number


def tap_mask_key() -> None:
    """After a swallowed key with Alt or Win held: stops Windows from opening a menu on release."""
    _user32.keybd_event(MASK_KEY, 0, 0, 0)
    _user32.keybd_event(MASK_KEY, 0, 2, 0)  # 2: key up
