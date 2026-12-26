"""Tells when the PC is locked or goes to sleep, and when that is over. For the talk memory, which forgets everything then.

Windows sends both as messages to a window, so there is a hidden one. A timer looks beside that whether the clock
jumped: then the PC slept without a word about it.
"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

log = logging.getLogger("session-watch")

LOCKED, ASLEEP = "locked", "asleep"
WM_WTSSESSION_CHANGE, WM_POWERBROADCAST = 0x02B1, 0x0218
CHANGES = {  # (message, what): (reason, whether it begins)
    (WM_WTSSESSION_CHANGE, 7): (LOCKED, True), (WM_WTSSESSION_CHANGE, 8): (LOCKED, False),
    (WM_WTSSESSION_CHANGE, 2): (LOCKED, True), (WM_WTSSESSION_CHANGE, 1): (LOCKED, False),  # another person's session, and back
    (WM_POWERBROADCAST, 4): (ASLEEP, True), (WM_POWERBROADCAST, 7): (ASLEEP, False), (WM_POWERBROADCAST, 18): (ASLEEP, False),
}
LOOK_MS = 5000
JUMP_SECONDS = 60  # the timer came so much too late: the PC slept


class SessionWatch(QWidget):
    """`on_change(reason, begins)` runs on the window's thread."""

    def __init__(self, on_change: Callable[[str, bool], None]) -> None:
        super().__init__()
        self._on_change = on_change
        window = wintypes.HWND(int(self.winId()))  # it has a window from here on, and is never shown
        self._window = window
        self._wts, self._user32 = ctypes.WinDLL("wtsapi32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
        self._user32.RegisterSuspendResumeNotification.restype = ctypes.c_void_p
        if not self._wts.WTSRegisterSessionNotification(window, 0):
            log.warning("Windows does not tell when the PC is locked (error %d)", ctypes.get_last_error())
        self._power = self._user32.RegisterSuspendResumeNotification(window, 0)
        if not self._power:
            log.warning("Windows does not tell when the PC goes to sleep (error %d)", ctypes.get_last_error())
        self._last = time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._look)
        self._timer.start(LOOK_MS)

    def _look(self) -> None:
        now = time.monotonic()
        if now - self._last > JUMP_SECONDS:
            self._on_change(ASLEEP, True)
            self._on_change(ASLEEP, False)
        self._last = now

    def nativeEvent(self, kind, message):
        if bytes(kind) == b"windows_generic_MSG":
            about = wintypes.MSG.from_address(int(message))
            change = CHANGES.get((about.message, about.wParam))
            if change is not None:
                try:
                    self._on_change(*change)
                except Exception:
                    log.exception("the listener for lock and sleep failed")
        return False, 0

    def stop(self) -> None:
        self._timer.stop()
        self._wts.WTSUnRegisterSessionNotification(self._window)
        if self._power:
            self._user32.UnregisterSuspendResumeNotification(ctypes.c_void_p(self._power))
