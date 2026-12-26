"""Starts Voice Hub again when it ended without Quit. A small program of its own, started by Voice Hub.

    pythonw.exe -S -E watcher.py <pythonw.exe of the project> <data folder> <instance>

It sleeps in Windows until the process ends, so it takes no processor time, and it uses only what comes with Python.
Voice Hub starts it through Explorer: what an agent's shell starts is ended with the agent's session.

- `running.json` (see last_run.py) is gone: the owner chose Quit. It stays closed, and the watcher ends too.
- Windows signs out or shuts down: nothing is started.
- Anything else: start again, at most `MOST` times in `WITHIN` seconds. Then a message says so, and the watcher ends.
- tools/restart.py holds the lock `restart_lock` while it works. The watcher waits for it, and only acts when Voice Hub
  is not back afterwards. So there are never two copies.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

from names import APP_NAME

ROOT = os.path.dirname(os.path.abspath(__file__))
MOST, WITHIN = 3, 600
PAUSES = (1.5, 10, 30)  # before each new try: a program that ended it on purpose may start it itself, or a file is half saved
START_SECONDS = 90  # a start that says nothing for this long is taken as it is
SIGN_OUT_SECONDS = 60  # Windows ends this program too when it really signs out
FOREVER, EXISTS = 0xFFFFFFFF, 183
SETTING = "start_again"
RESTARTED = "VOICE_HUB_RESTARTED"  # tells the new copy what to say to the owner

_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
for _name, _result, _takes in (
    ("CreateMutexW", wintypes.HANDLE, (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)),
    ("OpenMutexW", wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)),
    ("ReleaseMutex", wintypes.BOOL, (wintypes.HANDLE,)),
    ("CreateEventW", wintypes.HANDLE, (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)),
    ("OpenEventW", wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)),
    ("SetEvent", wintypes.BOOL, (wintypes.HANDLE,)),
    ("ResetEvent", wintypes.BOOL, (wintypes.HANDLE,)),
    ("OpenProcess", wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)),
    ("GetExitCodeProcess", wintypes.BOOL, (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))),
    ("WaitForSingleObject", wintypes.DWORD, (wintypes.HANDLE, wintypes.DWORD)),
    ("WaitForMultipleObjects", wintypes.DWORD, (wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD)),
    ("CloseHandle", wintypes.BOOL, (wintypes.HANDLE,)),
    ("GetCurrentProcess", wintypes.HANDLE, ()),
    ("SetProcessWorkingSetSize", wintypes.BOOL, (wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t)),
):
    getattr(_kernel, _name).restype, getattr(_kernel, _name).argtypes = _result, _takes


def app_lock(instance: str = "") -> str:
    """The name of the lock a running copy of the app holds."""
    return "voice-hub-single-instance" + instance


def restart_lock(instance: str = "") -> str:
    return "voice-hub-restart" + instance


def watching(instance: str = "") -> bool:
    """A watcher is there."""
    return held(_watcher_lock(instance))


def _watcher_lock(instance: str) -> str:
    return "voice-hub-watcher" + instance


def _ready_event(instance: str) -> str:
    return "voice-hub-ready" + instance


def held(name: str) -> bool:
    """Some program holds the lock called `name`."""
    handle = _kernel.OpenMutexW(0x00100000, False, name)
    if handle:
        _kernel.CloseHandle(handle)
    return bool(handle)


class Lock:
    """`with Lock(name)`: only one program at a time. Windows gives it back when its holder ends, however it ends."""

    def __init__(self, name: str) -> None:
        self._handle = _kernel.CreateMutexW(None, False, name)

    def take(self, seconds: float | None = None) -> bool:
        wait = FOREVER if seconds is None else int(seconds * 1000)
        return _kernel.WaitForSingleObject(self._handle, wait) in (0, 0x80)  # free, or left by one that died

    def give(self) -> None:
        _kernel.ReleaseMutex(self._handle)

    def __enter__(self) -> "Lock":
        self.take()
        return self

    def __exit__(self, *_error) -> None:
        self.give()
        _kernel.CloseHandle(self._handle)


# ---- used by the app and by tools/restart.py ----

# The Explorer that shows the desktop. What it starts is its own child, outside every session.
_DESKTOP = ("$ErrorActionPreference='Stop'; $h=0; $w=(New-Object -ComObject Shell.Application).Windows()."
            "FindWindowSW(0,0,8,[ref]$h,1); $x=$w.Document.Application; if (-not $x) { throw 'no desktop' }; ")


def through_explorer(program: str = "", arguments: str = "") -> str:
    """Starts a program in the project folder as a child of Explorer. Without a program: only looks whether that would
    work. Returns the error, empty when it worked."""
    import subprocess
    quoted = [part.replace("'", "''") for part in (program, arguments, ROOT)]
    command = _DESKTOP + ("$x.ShellExecute('%s','%s','%s','open',0)" % tuple(quoted) if program else "")
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)[:300]
    return "" if done.returncode == 0 else done.stderr.strip()[:300] or f"code {done.returncode}"


def say_ready() -> None:
    """The app is up: a watcher that waits for it goes on watching."""
    handle = _kernel.OpenEventW(0x0002, False, _ready_event(os.environ.get("VOICE_HUB_INSTANCE", "")))
    if handle:
        _kernel.SetEvent(handle)
        _kernel.CloseHandle(handle)


RESTART = "tools/restart.py"  # the reason that script leaves in running.json before it ends the app


def ensure(data, always: bool = False) -> str:
    """Starts the watcher unless one is there. Returns the error, if any. Takes about a second: never on the window's thread.
    `always`: also with the owner's switch off, for a restart that must not end with a closed Voice Hub."""
    instance = os.environ.get("VOICE_HUB_INSTANCE", "")
    if instance and not os.environ.get("VOICE_HUB_WATCH"):  # a test copy may be ended by whoever tests
        return ""
    if not (always or wanted(str(data))) or watching(instance):
        return ""
    base = os.path.join(os.path.dirname(getattr(sys, "_base_executable", sys.executable)), "pythonw.exe")
    program = os.path.join(sys.prefix, "Scripts", "pythonw.exe")
    return through_explorer(base, f'-S -E "{os.path.join(ROOT, "watcher.py")}" "{program}" "{data}" "{instance}"')


# ---- the watcher itself ----

def _json(data: str, name: str) -> dict | None:
    """None: there is no such file."""
    for _ in range(5):
        try:
            with open(os.path.join(data, name), encoding="utf-8") as file:
                found = json.load(file)
            return found if isinstance(found, dict) else {}
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.1)  # it is being written
    return {}


def wanted(data: str) -> bool:
    """The owner's switch."""
    return (_json(data, "settings.json") or {}).get(SETTING, True) is not False


def say(data: str, level: str, text: str) -> None:
    """One line in the app's own log."""
    now = time.time()
    try:
        with open(os.path.join(data, "app.log"), "a", encoding="utf-8") as file:
            file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))},{int(now * 1000) % 1000:03} {level} watcher: {text}\n")
    except OSError:
        pass


def wait_for_end(process: int) -> int | None:
    """Sleeps until the process has ended. Returns its exit code, None when it was gone already."""
    handle = _kernel.OpenProcess(0x00100000 | 0x1000, False, process) if process else None
    if not handle:
        return None
    _kernel.WaitForSingleObject(handle, FOREVER)
    code = wintypes.DWORD()
    _kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    _kernel.CloseHandle(handle)
    return code.value


def signing_out() -> bool:
    return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))


def how_it_ended(code: int | None) -> str:
    """For the owner, so without numbers. The log has the code."""
    return "crashed" if code is not None and code >= 0x80000000 else "was closed unexpectedly"


def code_error(text: str) -> str:
    """The last error in what a failed start wrote: "SyntaxError: invalid syntax (app.py, line 12)"."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or "Traceback" not in text and "Error" not in lines[-1]:
        return ""
    places = [line for line in lines if line.startswith("File \"")]
    where = ""
    if places:
        file, _, rest = places[-1][6:].partition('"')
        where = f" ({os.path.basename(file)}, {rest.strip(' ,').partition(',')[0]})"
    return lines[-1][:200] + where


class Watcher:
    def __init__(self, program: str, data: str, instance: str) -> None:
        self.program, self.data, self.instance = program, data, instance
        self.tries: list[float] = []  # when it was started by this watcher
        self.error = ""  # why the last start failed
        self._ready = _kernel.CreateEventW(None, False, False, _ready_event(instance))

    def run(self) -> str:
        """Returns what to tell the owner when it gives up, otherwise nothing."""
        while True:
            _kernel.SetProcessWorkingSetSize(_kernel.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)
            code = wait_for_end((_json(self.data, "running.json") or {}).get("process", 0))
            _kernel.ResetEvent(self._ready)
            if not self.should_return():
                return ""
            told = self.bring_back(code)
            if told is not None:
                return told

    def should_return(self) -> bool:
        before = _json(self.data, "running.json")
        if before is None:
            say(self.data, "INFO", "Voice Hub was closed with Quit: it stays closed")
            return False
        if not wanted(self.data) and before.get("reason") != RESTART:  # a restart that was begun is always finished
            say(self.data, "INFO", "Voice Hub ended without Quit; starting it again is switched off")
            return False
        if signing_out() or str(before.get("reason", "")).startswith("Windows"):
            time.sleep(SIGN_OUT_SECONDS)  # still here after that: signing out was cancelled
        return True

    def bring_back(self, code: int | None) -> str | None:
        """None: it runs again. Otherwise the watcher ends, with a text for the owner or an empty one."""
        while True:
            now = time.monotonic()
            self.tries = [at for at in self.tries if now - at < WITHIN]
            if len(self.tries) >= MOST:
                return self.give_up()
            time.sleep(PAUSES[len(self.tries)])
            with Lock(restart_lock(self.instance)):
                if held(app_lock(self.instance)):  # somebody else started it
                    _kernel.WaitForSingleObject(self._ready, 60_000)
                    return None
                if _json(self.data, "running.json") is None:
                    return ""  # started and closed with Quit in the meantime
                self.tries.append(time.monotonic())
                shown = "unknown" if code is None else f"{code:#x}"
                say(self.data, "WARNING", f"Voice Hub ended without Quit (exit code {shown}): starting it again, try {len(self.tries)} of {MOST}")
                if self.start(code):
                    return None
                say(self.data, "ERROR", f"Voice Hub could not start: {self.error or 'no reason given, see the lines above'}")

    def start(self, code: int | None) -> bool:
        """Starts the app and waits until it is up. False when it ended before that."""
        import subprocess
        note = os.path.join(self.data, "start-error.txt")
        where = {**os.environ, "LOCALAPPDATA": os.path.dirname(self.data), RESTARTED: how_it_ended(code)}
        if self.instance:
            where.update(VOICE_HUB_INSTANCE=self.instance, VOICE_HUB_WATCH="1")
        self.error = ""
        try:
            with open(note, "wb") as errors:
                made = subprocess.Popen([self.program, "app.py", "--tray"], cwd=ROOT, env=where, stdin=subprocess.DEVNULL,
                                        stdout=errors, stderr=errors)
        except OSError as error:
            self.error = str(error)
            return False
        both = (wintypes.HANDLE * 2)(self._ready, int(made._handle))
        ended = _kernel.WaitForMultipleObjects(2, both, False, START_SECONDS * 1000) == 1
        if ended:
            with open(note, encoding="utf-8", errors="replace") as file:
                self.error = code_error(file.read())
        else:
            made.returncode = 0  # it lives on; without this Python warns that nobody waits for it
        return not ended

    def give_up(self) -> str:
        say(self.data, "ERROR", f"Voice Hub was started {MOST} times in {WITHIN // 60} minutes and ended again: no more tries")
        if self.error:
            return (f"{APP_NAME} is closed and cannot start, because there is an error in its program code. "
                    f"I tried {MOST} times.\n\n{self.error}\n\nAsk for this error to be repaired. "
                    "Then open it from the Start menu. There it still has its first name, Voice Hub.")
        return (f"{APP_NAME} is closed. It ended by itself again and again, and I started it {MOST} times in "
                f"{WITHIN // 60} minutes, so I stopped trying.\n\nYou can open it from the Start menu, as Voice Hub, its first name. If it closes again, "
                "ask for it to be looked at: the reason is in its log.")


def main() -> None:
    program, data, instance = sys.argv[1:4]
    ctypes.set_last_error(0)
    lock = _kernel.CreateMutexW(None, False, _watcher_lock(instance))
    if ctypes.get_last_error() == EXISTS:
        return
    say(data, "INFO", f"watching Voice Hub, process {os.getpid()}")
    try:
        told = Watcher(program, data, instance).run()
    except Exception as error:
        say(data, "ERROR", f"the watcher stopped with an error: {error!r}")
        raise
    _kernel.CloseHandle(lock)  # Voice Hub may be opened while the message is still there, and then needs a new watcher
    if told:
        ctypes.windll.user32.MessageBoxW(None, told, APP_NAME + instance, 0x30 | 0x40000)  # a warning, on top


if __name__ == "__main__":
    main()
