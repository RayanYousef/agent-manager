"""What Windows tells by itself, so nothing here has to look again and again.

- `on_screen`: another window is in front, or a program took or gave back the whole screen.
- `on_microphone`: some program began or ended to use the microphone (a call).
- `on_clock`: the clock of the PC was set.
- `on_pad`: something moved on a game pad, which Windows does not count as input of the owner.

Each one is only registered while somebody needs it, see waiting.py. Then it costs nothing until it happens.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import winreg
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

log = logging.getLogger("pc-watch")

WM_TIMECHANGE = 0x001E
WM_INPUT, WM_BAR = 0x00FF, 0x8000 + 77  # the second one is our own number for what the taskbar tells
BAR_NEW, BAR_REMOVE, BAR_FULL_SCREEN = 0, 1, 2
FOREGROUND, NOT_IN_CONTEXT, NOT_OURS = 3, 0, 2
PAD_USAGES = (4, 5)  # joystick and game pad
PAD_ON, PAD_OFF = 0x100, 0x1
SETTLE_MS = 400  # a program that takes the whole screen needs a moment, and several signs come together
PAD_FIRST_MS, PAD_TRIES = 60, 7  # each try waits twice as long as the one before
MICROPHONE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"  # Windows notes each use here


class _BarData(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("window", wintypes.HWND), ("message", wintypes.UINT), ("edge", wintypes.UINT),
                ("place", wintypes.RECT), ("more", wintypes.LPARAM)]


class _RawDevice(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD), ("window", wintypes.HWND)]


_Hook = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
_user32, _shell32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shell32")
_user32.SetWinEventHook.restype = wintypes.HANDLE
_user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, _Hook, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
_user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
_shell32.SHAppBarMessage.restype = ctypes.c_size_t
_shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(_BarData)]
_kernel32, _advapi32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32")
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetEvent.argtypes = _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD]
_kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
_user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_RawDevice), wintypes.UINT, wintypes.UINT]
_advapi32.RegNotifyChangeKeyValue.argtypes = [wintypes.HKEY, wintypes.BOOL, wintypes.DWORD, wintypes.HANDLE, wintypes.BOOL]


class _MicrophoneWatch:
    """A thread that sleeps until Windows notes that a program began or ended to use the microphone."""

    def __init__(self, tell: Callable[[], None]) -> None:
        self._tell = tell
        self._lock = threading.Lock()  # the thread closes the handle, perhaps long before `stop`
        self._end: int | None = _kernel32.CreateEventW(None, True, False, None)
        if self._end:
            threading.Thread(target=self._run, args=(self._end,), name="microphone-watch", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            if self._end:
                _kernel32.SetEvent(self._end)

    def _run(self, end: int) -> None:
        changed = _kernel32.CreateEventW(None, False, False, None)
        try:
            if not changed:
                raise OSError("no event")
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MICROPHONE, 0, winreg.KEY_NOTIFY) as key:
                both = (wintypes.HANDLE * 2)(end, changed)
                while _advapi32.RegNotifyChangeKeyValue(int(key), True, 0x1 | 0x4, changed, True) == 0:  # a new program, a new value
                    if _kernel32.WaitForMultipleObjects(2, both, False, 0xFFFFFFFF) != 1:
                        return
                    self._tell()
                log.warning("Windows does not tell when the microphone is used")
        except OSError:
            log.warning("Windows does not tell when the microphone is used", exc_info=True)
        finally:
            if changed:
                _kernel32.CloseHandle(changed)
            with self._lock:
                self._end = None
                _kernel32.CloseHandle(end)


class PcWatch(QWidget):
    """A window that is never shown; Windows sends it these messages. `post` brings work to the window's thread."""

    def __init__(self, post: Callable[[Callable[[], None]], None]) -> None:
        super().__init__()
        self.on_screen: Callable[[], None] = lambda: None
        self.on_microphone: Callable[[], None] = lambda: None
        self.on_clock: Callable[[], None] = lambda: None
        self.on_pad: Callable[[], bool] = lambda: True  # False: nothing had moved, so go on listening
        self._post = post
        self._real = QGuiApplication.platformName() == "windows"
        self._bar_made = _user32.RegisterWindowMessageW("TaskbarCreated") if self._real else 0  # sent when the taskbar starts again
        self._bar = False
        self._hook = None
        self._screen = False
        self._called = _Hook(lambda *_about: self._soon.start())  # kept: Windows calls it
        self._microphone: _MicrophoneWatch | None = None
        self._pads = False
        self._soon = self._once(SETTLE_MS, lambda: self.on_screen())
        self._heard = self._once(SETTLE_MS, lambda: self.on_microphone())
        self._clock = self._once(SETTLE_MS, lambda: self.on_clock())
        self._pad_tries = 0
        self._pad_soon = self._once(PAD_FIRST_MS, self._pad_moved)
        self._window = int(self.winId()) if self._real else 0  # last: Windows sends messages to it from here on

    def _once(self, wait_ms: int, work: Callable[[], None]) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(wait_ms)
        timer.timeout.connect(work)
        return timer

    # ---- the whole screen ----

    def screen(self, on: bool) -> None:
        if not self._real or on == self._screen:
            return
        self._screen = on
        if on:
            self._hook = _user32.SetWinEventHook(FOREGROUND, FOREGROUND, None, self._called, 0, 0, NOT_IN_CONTEXT | NOT_OURS)
            # Also when the front window itself becomes as large as the screen, such as a film in the browser.
            self._bar = bool(self._tell_bar(BAR_NEW))
            if not (self._hook and self._bar):
                log.warning("Windows does not tell everything about the whole screen (window %s, taskbar %s)", bool(self._hook), self._bar)
            return
        if self._hook:
            _user32.UnhookWinEvent(self._hook)
        self._hook = None
        self._soon.stop()
        if self._bar:
            self._bar = False
            self._tell_bar(BAR_REMOVE)

    def _tell_bar(self, what: int) -> int:
        about = _BarData(ctypes.sizeof(_BarData), self._window, WM_BAR)
        return _shell32.SHAppBarMessage(what, ctypes.byref(about))

    # ---- the microphone ----

    def microphone(self, on: bool) -> None:
        if not self._real or on == (self._microphone is not None):
            return
        if on:
            self._microphone = _MicrophoneWatch(lambda: self._post(self._microphone_changed))
        else:
            self._microphone.stop()
            self._microphone = None
            self._heard.stop()

    def _microphone_changed(self) -> None:
        if self._microphone is not None:  # not when it was stopped meanwhile
            self._heard.start()

    # ---- the game pad ----

    def pad(self, on: bool) -> None:
        self._pad_tries = 0
        self._pad_soon.stop()
        self._listen_to_pads(on)

    def _listen_to_pads(self, on: bool) -> None:
        if not self._real or on == self._pads:
            return
        kinds = (_RawDevice * len(PAD_USAGES))(*(_RawDevice(1, usage, PAD_ON if on else PAD_OFF, self._window if on else None) for usage in PAD_USAGES))
        if _user32.RegisterRawInputDevices(kinds, len(PAD_USAGES), ctypes.sizeof(_RawDevice)):
            self._pads = on
        else:
            log.warning("Windows does not tell about game pads (error %d)", ctypes.get_last_error())

    def _pad_moved(self) -> None:
        self._pad_tries += 1
        if not self.on_pad() and self._pad_tries < PAD_TRIES:
            # Some pads send all the time, also when nobody touches them. After a few tries this one counts as such,
            # and only the mouse, the keyboard and a word bring the owner back.
            self._listen_to_pads(True)

    def nativeEvent(self, kind, message):
        if bytes(kind) == b"windows_generic_MSG":
            about = wintypes.MSG.from_address(int(message))
            if about.message == WM_INPUT and self._pads:
                self._listen_to_pads(False)  # one is enough; a pad in use sends hundreds in a second
                self._pad_soon.start(PAD_FIRST_MS << self._pad_tries)
            elif about.message == WM_BAR and about.wParam == BAR_FULL_SCREEN and self._screen:
                self._soon.start()
            elif about.message == WM_TIMECHANGE:
                self._clock.start()
            elif self._bar_made and about.message == self._bar_made and self._screen:
                self._bar = bool(self._tell_bar(BAR_NEW))  # the new taskbar knows nobody
                self._soon.start()
        return False, 0

    def stop(self) -> None:
        self.screen(False)
        self.microphone(False)
        self.pad(False)
        self._clock.stop()
