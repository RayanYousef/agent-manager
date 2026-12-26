import unittest
from types import SimpleNamespace
from unittest.mock import patch

import shortcuts
from app import App, WM_KEYDOWN, WM_MBUTTONDOWN, WM_MBUTTONUP, WM_XBUTTONDOWN, WM_XBUTTONUP
from settings import DEFAULTS

WM_KEYUP = 0x0101


class Suppressed(Exception):
    pass


def suppress():
    raise Suppressed


class Hooks:
    """An App with only what the input hooks need."""

    def __init__(self, **settings):
        self.app = App.__new__(App)
        self.app._settings = SimpleNamespace(values=dict(DEFAULTS, **settings))
        self.app._settings.get = self.app._settings.values.get
        self.app._capture = None
        self.app._waiting = SimpleNamespace(away=False, input_came="the owner is back")
        self.app._swallow_keys = set()
        self.app._swallow_mouse = set()
        self.app._escape_held = False
        self.app._caption_open = False
        self.app._speaker = SimpleNamespace(busy=False)
        self.app._recording = lambda: False
        self.app._keys = SimpleNamespace(suppress_event=suppress)
        self.app._mouse = SimpleNamespace(suppress_event=suppress)
        self.posted = []
        self.app._post = self.posted.append

    def key(self, message, vk, mods=()):
        with patch("shortcuts.held_modifiers", return_value=list(mods)):
            try:
                self.app._on_key_message(message, SimpleNamespace(vkCode=vk, flags=0))
                return False
            except Suppressed:
                return True

    def mouse(self, message, xbutton=0):
        try:
            self.app._on_mouse_message(message, SimpleNamespace(mouseData=xbutton << 16))
            return False
        except Suppressed:
            return True


class ShortcutWordsTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(shortcuts.describe({"mouse": 4}), "Mouse 4")
        self.assertEqual(shortcuts.describe({"key": 0x20, "mods": ["Alt", "Ctrl"]}), "Ctrl+Alt+Space")
        self.assertEqual(shortcuts.describe({"key": 0x75, "mods": []}), "F6")

    def test_rules(self):
        self.assertFalse(shortcuts.valid({"mouse": 1}))  # left button
        self.assertFalse(shortcuts.valid({"key": 0x1B, "mods": []}))  # Escape
        self.assertFalse(shortcuts.valid({"key": 0x11, "mods": []}))  # Ctrl alone
        self.assertTrue(shortcuts.valid({"key": 0x20, "mods": ["Win"]}))
        self.assertTrue(shortcuts.same({"key": 1, "mods": ["Alt", "Ctrl"]}, {"key": 1, "mods": ["Ctrl", "Alt"]}))


class HookTest(unittest.TestCase):
    def test_the_first_input_after_being_away_is_told_once_and_never_swallowed(self) -> None:
        hooks = Hooks()
        hooks.app._waiting.away = True
        self.assertTrue(hooks.app._on_mouse_message(0x0200, SimpleNamespace(mouseData=0, flags=1)))
        self.assertEqual(hooks.posted, [], "a program that moves the mouse is no owner")
        for _ in range(2):
            self.assertTrue(hooks.app._on_mouse_message(0x0200, SimpleNamespace(mouseData=0, flags=0)))
        self.assertEqual(hooks.posted, ["the owner is back"])

    def test_default_mouse_buttons_keep_their_jobs(self):
        hooks = Hooks()
        self.assertTrue(hooks.mouse(WM_XBUTTONDOWN, 2))  # Mouse 5
        self.assertTrue(hooks.mouse(WM_XBUTTONUP, 2))
        self.assertTrue(hooks.mouse(WM_XBUTTONDOWN, 1))  # Mouse 4
        self.assertTrue(hooks.mouse(WM_XBUTTONUP, 1))
        self.assertFalse(hooks.mouse(WM_MBUTTONDOWN))  # middle is free
        toggles = [work for work in hooks.posted]
        self.assertEqual(len(toggles), 2)
        seen = []
        hooks.app._toggle = seen.append
        for work in toggles:
            work()
        self.assertEqual(seen, [True, False])  # dictation types; the request is the "assistant" one

    def test_request_off_lets_its_button_through(self):
        hooks = Hooks(assistant_shortcut=False)
        self.assertFalse(hooks.mouse(WM_XBUTTONDOWN, 1))

    def test_key_combination_toggles_once_and_hides_repeats_and_release(self):
        hooks = Hooks(dictate_button={"key": 0x20, "mods": ["Ctrl", "Alt"]})
        self.assertFalse(hooks.key(WM_KEYDOWN, 0x20))  # Space alone still types
        self.assertTrue(hooks.key(WM_KEYDOWN, 0x20, ["Ctrl", "Alt"]))
        self.assertTrue(hooks.key(WM_KEYDOWN, 0x20, ["Ctrl", "Alt"]))  # held: repeat hidden
        self.assertTrue(hooks.key(WM_KEYUP, 0x20, ["Ctrl", "Alt"]))
        self.assertFalse(hooks.key(WM_KEYUP, 0x20))
        self.assertEqual(len(hooks.posted), 2)  # one mask-key tap (Alt held) and one toggle

    def test_recording_takes_the_next_press_and_escape_cancels(self):
        hooks = Hooks()
        got = []
        hooks.app._captured = lambda key, picked: got.append((key, picked))
        hooks.app._capture = "request_button"
        self.assertFalse(hooks.key(WM_KEYDOWN, 0x11, ["Ctrl"]))  # a modifier alone waits
        self.assertTrue(hooks.key(WM_KEYDOWN, 0x4B, ["Ctrl"]))
        hooks.app._capture = "dictate_button"
        self.assertTrue(hooks.mouse(WM_MBUTTONDOWN))
        self.assertTrue(hooks.mouse(WM_MBUTTONUP))
        hooks.app._capture = "dictate_button"
        self.assertTrue(hooks.key(WM_KEYDOWN, 0x1B))
        for work in hooks.posted:
            work()
        self.assertEqual(got, [("request_button", {"key": 0x4B, "mods": ["Ctrl"]}),
                               ("dictate_button", {"mouse": 3}), ("dictate_button", None)])


if __name__ == "__main__":
    unittest.main()
