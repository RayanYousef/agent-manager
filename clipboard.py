"""Puts text on the Windows clipboard."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = wintypes.LPVOID
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]


def copy_text(text: str) -> None:
    """Replace the clipboard content with `text`. Raises OSError when Windows refuses."""
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)

    # Another app can hold the clipboard for a moment, so try a few times.
    for attempt in range(10):
        if _user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        raise ctypes.WinError(ctypes.get_last_error())

    try:
        _user32.EmptyClipboard()
        handle = _kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        pointer = _kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, size)
        _kernel32.GlobalUnlock(handle)
        if not _user32.SetClipboardData(CF_UNICODETEXT, handle):
            error = ctypes.WinError(ctypes.get_last_error())
            _kernel32.GlobalFree(handle)  # Windows only owns the memory after a successful call
            raise error
    finally:
        _user32.CloseClipboard()
