"""One thread for everything that talks to the Windows sound system.

Windows sound objects must be created, used and thrown away on the same thread.
Using them from two threads crashes the whole app, so every such call goes
through `call` and runs here, one at a time.
"""
from __future__ import annotations

import gc
import queue
import threading
from typing import Any, Callable

_jobs: queue.Queue = queue.Queue()
_started = threading.Lock()
_thread: threading.Thread | None = None


def call(job: Callable[[], Any], timeout: float = 5.0) -> Any:
    """Runs `job` on the sound thread and returns its result. Raises what the job raised."""
    _ensure_thread()
    box: dict = {}
    done = threading.Event()
    _jobs.put((job, box, done))
    if not done.wait(timeout):
        raise TimeoutError("the sound system did not answer in time")
    if "error" in box:
        raise box["error"]
    return box.get("result")


def later(job: Callable[[], Any]) -> None:
    """Runs `job` on the sound thread without waiting for it: for the window's thread, which must never stand still.

    Jobs run in the order they were given, also with those of `call`. The job must catch its own errors.
    """
    _ensure_thread()
    _jobs.put((job, {}, threading.Event()))


def _ensure_thread() -> None:
    global _thread
    with _started:
        if _thread is None:
            _thread = threading.Thread(target=_run, name="sound", daemon=True)
            _thread.start()


def _run() -> None:
    import comtypes

    comtypes.CoInitialize()
    while True:
        job, box, done = _jobs.get()
        try:
            box["result"] = job()
        except Exception as error:
            box["error"] = error
        finally:
            del job
            # Throw away used sound objects here, never on another thread.
            gc.collect()
            done.set()


_names: dict[str, str] = {}


def device_name(device) -> str:
    """Friendly name of a sound device. Reading it is slow, so it is remembered per device.

    Call only from inside a job on the sound thread.
    """
    from pycaw.pycaw import AudioUtilities

    device_id = device.GetId()
    if device_id not in _names:
        _names[device_id] = AudioUtilities.CreateDevice(device).FriendlyName or ""
    return _names[device_id]
