"""The PC's own sound for the talk memory: what comes out of the speakers, such as the others in an online meeting.

Windows can hand out the sound of an output ("loopback"). That runs in a small helper process, because Windows sound
objects must never mix with those of the app (see audio_thread.py). This file is both sides: `PcSound` is what the app
uses, and run as a program it is the helper.

    helper -> app   a head (what, when its last sample was played, how many bytes) and then the bytes:
                    16 kHz mono 16-bit sound of output 0 or 1, or a line of JSON (what = 255)

Nothing is written to the disk or the network on either side, and the helper runs only while somebody needs it: the talk
memory, or the listener for the owner's word, which takes Voice Hub's own voice out of the microphone's sound (own_voice.py).
"""
from __future__ import annotations

import json
import logging
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np

if TYPE_CHECKING:
    from sound_memory import SoundMemory

log = logging.getLogger("pc-sound")

RATE = 16000
MOST_OUTPUTS = 2  # programs play to the default output, calls sometimes to the one for communication
HEAD = struct.Struct("<BdI")
NOTE = 255
LOOK_SECONDS = 0.05  # between two looks for new sound
OUTPUTS_SECONDS = 3  # between two looks which outputs are in use
AGAIN_SECONDS = 5  # after the helper stopped by itself
ENHANCER = "FxSound"  # it takes the sound of all programs and plays it on: the real output has everything


class PcSound:
    """What the PC played in the last seconds, in memory only. It is heard from `start` to `stop`."""

    def __init__(self, on_change: Callable[[], None] = lambda: None, only: str = "") -> None:
        """`on_change`: `outputs` or `problem` is new; called from a thread. `only`: listen to the output of this name alone, for tests."""
        from sound_memory import SoundMemory  # not needed in the helper

        self._memories = [SoundMemory(1, private=True) for _ in range(MOST_OUTPUTS)]
        self._on_change, self._only = on_change, only
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None  # None while it is off
        self._process: subprocess.Popen | None = None
        self._wanted: dict[str, float] = {}  # who needs how many seconds of it
        self.outputs: list[str] = []  # the names of the outputs it hears
        self.problem = ""

    @property
    def on(self) -> bool:
        return self._stop is not None

    @property
    def memories(self) -> list[SoundMemory]:
        """The sound of each output on its own."""
        return self._memories

    def start(self, seconds: float, who: str = "the talk") -> None:
        """`who` needs so much of it. The one who needs most decides how much is kept."""
        self._wanted[who] = seconds
        for memory in self._memories:
            memory.resize(max(self._wanted.values()))
        if self._stop is None:
            self._stop = threading.Event()
            threading.Thread(target=self._work, args=(self._stop,), name="pc-sound", daemon=True).start()

    def stop(self, who: str = "the talk") -> None:
        """Nothing is left of it, and nothing is heard from here on, unless somebody else still needs a little."""
        self._wanted.pop(who, None)
        if self._wanted:
            self.clear()
            for memory in self._memories:
                memory.resize(max(self._wanted.values()))
            return
        with self._lock:
            stop, self._stop = self._stop, None
            process, self._process = self._process, None
            if stop is not None:
                stop.set()
            self.clear()
            self.outputs, self.problem = [], ""
        if process is not None:
            process.kill()

    def clear(self) -> None:
        for memory in self._memories:
            memory.clear()

    def between(self, begin: float, end: float) -> np.ndarray:
        """Everything that was played between two moments of time.monotonic()."""
        return np.sum([memory.between(begin, end) for memory in self._memories], axis=0, dtype=np.float32)

    # ---- the thread ----

    def _work(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self._hear(stop)
                problem = "the program that hears the PC's sound stopped"
            except Exception as error:
                log.exception("the PC's sound could not be heard")
                problem = str(error) or type(error).__name__
            if not stop.is_set():
                log.warning("%s: trying again", problem)
                self._now(stop, [], problem)
            stop.wait(AGAIN_SECONDS)

    def _now(self, stop: threading.Event, outputs: list[str], problem: str) -> None:
        with self._lock:
            if stop.is_set() or (outputs, problem) == (self.outputs, self.problem):
                return
            self.outputs, self.problem = outputs, problem
        self._on_change()

    def _hear(self, stop: threading.Event) -> None:
        from transcriber import _stop_with_app

        # python.exe beside the app's own pythonw.exe: the helper needs its output.
        process = subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), "-X", "utf8", str(Path(__file__).resolve()), self._only],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        _stop_with_app(process)
        with self._lock:
            if stop.is_set():
                process.kill()
                return
            self._process = process
        with process.stdout as came:
            while head := came.read(HEAD.size):
                if len(head) < HEAD.size:
                    break
                what, at, size = HEAD.unpack(head)
                body = came.read(size)
                if len(body) < size:
                    break
                if what == NOTE:
                    note = json.loads(body)
                    self._now(stop, note.get("outputs", []), note.get("problem", ""))
                    continue
                with self._lock:
                    if stop.is_set():
                        break
                    self._memories[what].write(np.frombuffer(body, dtype=np.int16).astype(np.float32) / 32767, at, exact=True)
        process.wait(timeout=5)


# ---- the helper process ----


def outputs_to_hear(names: dict[str, str], default: str, communication: str, enhancer_plays_to: list[str]) -> list[str]:
    """The ids of the outputs that together have all sound, each sound once. `names`: id -> name."""
    wanted: list[str] = []
    for one in (default, communication):
        # What goes into the enhancer comes out of the real output, together with what programs play there directly.
        wanted += enhancer_plays_to if ENHANCER in names.get(one, "") and enhancer_plays_to else [one]
    return [one for one in dict.fromkeys(wanted) if one][:MOST_OUTPUTS]


def main(only: str = "") -> None:
    import ctypes
    from ctypes import HRESULT, POINTER, c_ubyte, c_uint32, c_uint64
    from ctypes.wintypes import DWORD

    import comtypes
    import psutil
    from comtypes import CLSCTX_ALL, COMMETHOD, GUID, IUnknown
    from pycaw.api.audioclient import IAudioClient
    from pycaw.api.audioclient.depend import WAVEFORMATEX
    from pycaw.pycaw import AudioUtilities, IAudioSessionControl2, IAudioSessionManager2

    class IAudioCaptureClient(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
        _methods_ = (
            COMMETHOD([], HRESULT, "GetBuffer", (["out"], POINTER(POINTER(c_ubyte)), "ppData"), (["out"], POINTER(c_uint32), "pNumFramesToRead"),
                      (["out"], POINTER(DWORD), "pdwFlags"), (["out"], POINTER(c_uint64), "pu64DevicePosition"),
                      (["out"], POINTER(c_uint64), "pu64QPCPosition")),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
            COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
        )

    RENDER, ACTIVE, PLAYING, SILENT, WRONG_TIME = 0, 1, 1, 2, 4
    LOOPBACK, CONVERT, GOOD_CONVERT = 0x20000, 0x80000000, 0x08000000
    out = sys.stdout.buffer
    comtypes.CoInitialize()
    devices = AudioUtilities.GetDeviceEnumerator()
    names: dict[str, str] = {}

    def send(what: int, at: float, body: bytes) -> None:
        out.write(HEAD.pack(what, at, len(body)) + body)
        out.flush()

    def note(**fields) -> None:
        send(NOTE, 0.0, json.dumps(fields).encode())

    def playing_enhancer(device) -> bool:
        sessions = device.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
        for index in range(sessions.GetCount()):
            control = sessions.GetSession(index).QueryInterface(IAudioSessionControl2)
            try:
                if control.GetState() == PLAYING and ENHANCER.lower() in psutil.Process(control.GetProcessId()).name().lower():
                    return True
            except (psutil.Error, OSError):
                continue
        return False

    def look() -> dict:
        """The outputs to hear now: id -> device."""
        found, all_outputs = {}, devices.EnumAudioEndpoints(RENDER, ACTIVE)
        for index in range(all_outputs.GetCount()):
            device = all_outputs.Item(index)
            found[device.GetId()] = device
        for one, device in found.items():
            if one not in names:
                names[one] = AudioUtilities.CreateDevice(device).FriendlyName or "?"
        if only:
            return {one: device for one, device in found.items() if names[one] == only}

        def default(role: int) -> str:
            try:
                return devices.GetDefaultAudioEndpoint(RENDER, role).GetId()
            except Exception:
                return ""  # there is no output at all

        first, calls = default(0), default(2)
        plays_to = [one for one, device in found.items() if ENHANCER not in names[one] and playing_enhancer(device)] \
            if ENHANCER in names.get(first, "") + names.get(calls, "") else []
        return {one: found[one] for one in outputs_to_hear(names, first, calls, plays_to) if one in found}

    class Listening:
        def __init__(self, device) -> None:
            self._client = device.Activate(IAudioClient._iid_, CLSCTX_ALL, None).QueryInterface(IAudioClient)
            shape = WAVEFORMATEX(1, 1, RATE, RATE * 2, 2, 16, 0)
            self._client.Initialize(0, LOOPBACK | CONVERT | GOOD_CONVERT, 10_000_000, 0, ctypes.byref(shape), None)
            self._sound = self._client.GetService(IAudioCaptureClient._iid_).QueryInterface(IAudioCaptureClient)
            self._client.Start()

        def pass_on(self, number: int) -> None:
            while self._sound.GetNextPacketSize():
                data, frames, flags, _place, played = self._sound.GetBuffer()
                body = bytes(2 * frames) if flags & SILENT else ctypes.string_at(data, 2 * frames)
                self._sound.ReleaseBuffer(frames)
                # `played` is the first sample on the clock of time.perf_counter(), in 100 ns; the app counts in time.monotonic().
                # It may lie a little ahead: Windows hands the sound out before the speaker plays it.
                late = 0.0 if flags & WRONG_TIME else time.perf_counter() - played / 1e7 - frames / RATE
                send(number, time.monotonic() - (late if -1 < late < 5 else 0.0), body)

        def stop(self) -> None:
            try:
                self._client.Stop()
            except Exception:
                pass  # the output is gone

    heard: list[tuple[str, Listening] | None] = [None] * MOST_OUTPUTS
    next_look, told = 0.0, None
    while True:
        if time.monotonic() >= next_look:
            next_look = time.monotonic() + OUTPUTS_SECONDS
            problem = ""
            wanted = look()
            for number, one in enumerate(heard):
                if one is not None and one[0] not in wanted:
                    one[1].stop()
                    heard[number] = None
            for one, device in wanted.items():
                if any(other is not None and other[0] == one for other in heard):
                    continue
                try:
                    heard[heard.index(None)] = (one, Listening(device))
                except Exception as error:
                    problem = f"{names[one]} cannot be heard ({error})"
            now = {"outputs": [names[one[0]] for one in heard if one is not None],
                   "problem": problem or ("" if any(heard) else "there is no speaker or headphone")}
            if now != told:
                told = now
                note(**now)
        for number, one in enumerate(heard):
            if one is None:
                continue
            try:
                one[1].pass_on(number)
            except comtypes.COMError:  # pulled out, or another program took it for itself
                heard[number], next_look = None, 0.0
        time.sleep(LOOK_SECONDS)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:2])
    except (BrokenPipeError, OSError):
        pass  # the app has gone, or stopped it
    os._exit(0)
