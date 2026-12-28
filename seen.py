"""Whether the owner is there, and what they have not seen.

`Presence`: the owner is there when they touched the mouse, the keyboard or a game pad, or spoke or answered here, within the
last minute (`away_minutes`). A locked or sleeping PC is away. Whoever only reads for longer counts as away too, so coming back
must stay quiet.

`News`: the messages of the program and its finished or failed tasks the owner did not get. A message counts as seen when the
owner was there while it was spoken or shown. In doubt it counts as not seen: then it is only a number in the round sign.
Questions and requests need no guessing, they wait until they are answered.

No window code here. The list is kept in `seen.json`, so it is still known after a restart; it holds ids, no texts.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from assistant_board import SAME_MS, now_ms, plain

log = logging.getLogger("seen")

MOST_KNOWN = 1500
SHELL = ("Progman", "WorkerW", "Shell_TrayWnd", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame")  # the desktop, the taskbar, Alt+Tab
PAD_DLLS = ("xinput1_4", "xinput9_1_0")


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _PadState(ctypes.Structure):
    _fields_ = [("packet", wintypes.DWORD), ("buttons", ctypes.c_byte * 12)]


_user32, _kernel32, _shell32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("shell32")
_kernel32.GetTickCount.restype = wintypes.DWORD
_user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInput)]
_user32.GetLastInputInfo.restype = wintypes.BOOL
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.MonitorFromWindow.argtypes, _user32.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
_user32.IsZoomed.argtypes = [wintypes.HWND]
_shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
_shell32.SHQueryUserNotificationState.restype = ctypes.c_long


def idle_seconds() -> float:
    """Since the last touch of the mouse or the keyboard, in any program."""
    last = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not _user32.GetLastInputInfo(ctypes.byref(last)):
        return 0.0
    return ((_kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF) / 1000


class _Screen(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("whole", wintypes.RECT), ("free", wintypes.RECT), ("flags", wintypes.DWORD)]


def takes_whole_screen(window: tuple[int, int, int, int], screen: tuple[int, int, int, int], maximized: bool, kind: str) -> bool:
    """Whether the window in front is a game, a film or a browser in full screen. `window`, `screen`: left, top, right, bottom.

    A maximized window is a normal one, also when it is as large as the screen: it is with a taskbar that hides itself."""
    covers = window[0] <= screen[0] and window[1] <= screen[1] and window[2] >= screen[2] and window[3] >= screen[3]
    return covers and not maximized and kind not in SHELL


def _front() -> bool:
    window = _user32.GetForegroundWindow()
    if not window:
        return False
    owner, place, screen = wintypes.DWORD(), wintypes.RECT(), _Screen(ctypes.sizeof(_Screen))
    _user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
    if owner.value == os.getpid():
        return False
    kind = ctypes.create_unicode_buffer(80)
    _user32.GetClassNameW(window, kind, 80)
    if not _user32.GetWindowRect(window, ctypes.byref(place)) or not _user32.GetMonitorInfoW(_user32.MonitorFromWindow(window, 2), ctypes.byref(screen)):
        return False
    four = lambda rect: (rect.left, rect.top, rect.right, rect.bottom)
    return takes_whole_screen(four(place), four(screen.whole), bool(_user32.IsZoomed(window)), kind.value)


def full_screen() -> bool:
    """A game, a film or a presentation has the whole screen. Windows says "busy" for more than that, such as for some maximized
    windows, and a moment too long: so then the window in front is looked at too."""
    state = ctypes.c_int()
    if _shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return False
    return state.value in (3, 4) or (state.value == 2 and _front())  # a game with the whole screen, a presentation; busy


class GamePad:
    """Tells when something moved on a game pad: Windows does not count that as input."""

    def __init__(self) -> None:
        self._read = None
        for name in PAD_DLLS:
            try:
                self._read = ctypes.WinDLL(name).XInputGetState
                self._read.argtypes, self._read.restype = [wintypes.DWORD, ctypes.POINTER(_PadState)], wintypes.DWORD
                break
            except (OSError, AttributeError):
                continue
        self._packets: dict[int, int] = {}
        self._first = True

    def touched(self) -> bool:
        """Since the last time this was asked."""
        if self._read is None:
            return False
        moved = False
        for number in range(4):
            state = _PadState()
            if self._read(number, ctypes.byref(state)) == 0:
                # One that is new since the last time was switched on by somebody.
                moved = moved or self._packets.get(number, state.packet if self._first else None) != state.packet
                self._packets[number] = state.packet
            else:
                self._packets.pop(number, None)
        self._first = False
        return moved


class Presence:
    """Is the owner there? While they are, ask `look` again after `wait` seconds; while they are away, when some input comes."""

    def __init__(self, seconds: float = 60, idle: Callable[[], float] = idle_seconds, pad: Callable[[], bool] | None = None) -> None:
        self.seconds = seconds  # without any input for so long: away
        self._idle = idle
        self._pad = pad if pad is not None else GamePad().touched
        self._held: set[str] = set()  # the PC is locked or asleep
        self._last = time.monotonic()  # the last sign of the owner that is no mouse and no keyboard
        self.here = True
        self.left_at = 0  # when the owner was last there before they were away, in milliseconds
        self.back_at = 0

    def hold(self, reason: str, begins: bool) -> None:
        """The PC is locked or goes to sleep, or that is over (session_watch.py)."""
        if begins:
            self._held.add(reason)
            self._go(now_ms())
        else:
            self._held.discard(reason)

    def touched(self) -> None:
        """The owner spoke, typed or answered here."""
        self._last = time.monotonic()

    def _go(self, since: int) -> None:
        if self.here:
            self.here, self.left_at = False, since

    def wait(self) -> float:
        """The seconds until the owner could count as away, when nothing more comes from them."""
        return max(self.seconds - min(self._idle(), time.monotonic() - self._last), 0.0)

    def look(self) -> bool:
        """Looks again. True when the owner has just come back."""
        if self._pad():
            self.touched()
        silent = min(self._idle(), time.monotonic() - self._last)
        there = not self._held and silent < self.seconds
        if there and not self.here:
            self.here, self.back_at = True, now_ms()
            return True
        if not there:
            self._go(now_ms() - round(silent * 1000))
        return False


def task_key(task: dict) -> str:
    """A task's news: that it is done or failed, with the time of it, so the next end of the same task is news again."""
    if task["state"] not in ("done", "problem"):
        return ""
    return f"t:{task['id']}:{task.get('finishedAt') or task.get('report', {}).get('at') or 0}"


class News:
    """What the owner has not seen of a program's board. Keys: "m:" and the id of a message, "t:" and a task with the time of its end."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.known: dict[str, bool] = {}  # key: whether it is not seen
        self.told: list[str] = []  # decisions the voice has named already
        self.closed: set[str] = set()  # questions of the board the owner closed at the side: they do not come there again by themselves
        self._fresh = True  # nothing is known yet: what is there now is no news
        self._loud: set[str] = set()  # messages the program itself says nobody heard
        self._texts: dict[str, tuple[str, int]] = {}  # of messages said here, until the board brings them under their own id
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.known = {str(key): bool(value) for key, value in saved["known"].items()}
            self.told = [str(key) for key in saved.get("told", [])]
            self.closed = {str(key) for key in saved.get("closed", [])}
            self._fresh = False
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("what the owner has seen could not be read; it begins anew")

    def save(self) -> None:
        self.known = dict(list(self.known.items())[-MOST_KNOWN:])
        self._texts = {key: about for key, about in self._texts.items() if key in self.known and now_ms() - about[1] < SAME_MS}
        new = self._path.with_suffix(".new")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(json.dumps({"known": self.known, "told": self.told[-200:], "closed": sorted(self.closed)}), encoding="utf-8")
            os.replace(new, self._path)
        except OSError:
            log.exception("what the owner has seen could not be saved")

    def take(self, board: dict, there: bool) -> bool:
        """The board as it is now. `there`: the owner is there and nothing covers the screen. True when something changed."""
        before = dict(self.known)
        for message in board["messages"]:
            if message["who"] != "manager":
                continue
            key, unheard = f"m:{message['id']}", message.get("unheard") is True
            if key not in self.known:
                # A message said here is known until the program sends it under its own id.
                twin = next((known for known, (words, at) in self._texts.items() if known != key and known in self.known
                             and words == plain(message["text"]) and abs(at - message["at"]) < SAME_MS), None)
                if twin is not None:
                    self.known[key] = self.known.pop(twin)
                    del self._texts[twin]
                else:
                    # One that is being said now is decided when the voice ends (`heard`).
                    self.known[key] = not self._fresh and (unheard or bool(message.get("local")) or not there)
                if message.get("local"):
                    self._texts[key] = (plain(message["text"]), message["at"])
            if unheard and not self._fresh:
                self._loud.add(key)
                self.known[key] = True
            elif key in self._loud:  # it was said again since
                self._loud.discard(key)
                self.known[key] = not there
        for task in board["tasks"]:
            key = task_key(task)
            if key and key not in self.known:
                self.known[key] = not self._fresh and not there
        self._fresh = False
        if self.known == before:
            return False
        self.save()
        return True

    def mark(self, keys: list[str], seen: bool = True) -> bool:
        changed = [key for key in keys if self.known.get(key, seen) == seen]
        for key in changed:
            self.known[key] = not seen
        if changed:
            self.save()
        return bool(changed)

    def open(self, board: dict) -> tuple[list[dict], list[dict]]:
        """The tasks and the messages the owner has not seen, the newest first. What was said about the end of a task belongs to
        the task: heard, it is no news; missed, the task is."""
        said = [message for message in board["messages"] if message["who"] == "manager"]
        tasks, inside = [], set()
        for task in board["tasks"]:
            if not (key := task_key(task)):
                continue
            ended = task.get("finishedAt") or task.get("report", {}).get("at") or 0
            about = [message for message in said if message.get("taskId") == task["id"] and message["at"] >= ended - 60_000]
            missed = [message["id"] for message in about if self.known.get(f"m:{message['id']}")]
            if missed or (self.known.get(key) and not about):
                tasks.append(task)
                inside.update(missed)
        when = lambda task: task.get("finishedAt") or task.get("changedAt") or 0
        return (sorted(tasks, key=when, reverse=True),
                sorted((message for message in said if self.known.get(f"m:{message['id']}") and message["id"] not in inside),
                       key=lambda message: message["at"], reverse=True))

    def were_closed(self, questions: set[str]) -> None:
        if questions != self.closed:
            self.closed = set(questions)
            self.save()

    def all_seen(self) -> bool:
        """The owner looked at the list."""
        return self.mark([key for key, new in self.known.items() if new])

    def name(self, keys: list[str]) -> list[str]:
        """Of these decisions the ones the voice has not named yet. They count as named now."""
        fresh = [key for key in keys if key not in self.told]
        if fresh:
            self.told += fresh
            self.save()
        return fresh
