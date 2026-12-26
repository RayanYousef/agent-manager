"""Keeps the last moments of the microphone, so a recording does not cut the first word.

It is the only place where the microphone is open all the time, and the only memory of it: `memory`. How much it keeps
is what its longest reader needs (`keep`): 2 seconds always, more only while the owner has something on that needs it.

Only Voice Hub listens: nothing is passed on to another device. (It used to copy the
microphone into the VB-CABLE virtual microphone for call apps; that is gone, and call apps
use the real microphone. A virtual cable that is still installed is never recorded from.)
"""
from __future__ import annotations

import logging
import time

import numpy as np
import sounddevice as sd

import sound_memory
from sound_memory import SoundMemory

log = logging.getLogger("mic-bridge")

RATE = 48000
BLOCK = 480  # 10 ms
RECENT_SECONDS = 2  # the most sound kept from just before a recording starts
CABLE = "CABLE"  # a virtual cable that may still be installed: never a microphone to record from

# The microphone chosen in Voice Hub's settings, by name. Empty: the Windows default one.
# A chosen microphone that is not connected is passed over, and the Windows default is used.
preferred = ""


def same_device(one: str, other: str) -> bool:
    """Whether two device names are the same device. Some sound systems cut long names short."""
    if not one or not other:
        return False
    if one == other:
        return True
    shorter = min(len(one), len(other))
    return shorter >= 25 and one[:shorter] == other[:shorter]


def _wasapi_devices() -> list[tuple[int, dict]]:
    found = []
    for index, device in enumerate(sd.query_devices()):
        if sd.query_hostapis(device["hostapi"])["name"] == "Windows WASAPI":
            found.append((index, device))
    return found


def real_microphone() -> int | None:
    """The real microphone: the one chosen in Voice Hub, else the Windows default one, else the first one that is not the cable."""
    devices = _wasapi_devices()
    try:
        default_name = sd.query_devices(sd.default.device[0])["name"]
    except Exception:
        default_name = ""
    inputs = [(index, device) for index, device in devices if device["max_input_channels"] > 0 and CABLE not in device["name"]]
    for index, device in inputs:
        if same_device(device["name"], preferred):
            return index
    for index, device in inputs:
        # Other sound systems cut long names short, so compare the start only.
        if default_name and device["name"].startswith(default_name[:25]):
            return index
    for index, device in inputs:
        if "Microphone" in device["name"]:
            return index
    return inputs[0][0] if inputs else None


def reload_devices() -> None:
    """Makes the sound library look at the devices again. It reads the list only once by itself.

    Every open stream dies with the old list, so close them first.
    """
    sd._terminate()
    sd._initialize()


class MicMemory:
    """The last moments of the microphone, kept in memory only, so a recording can
    include the words said a moment before it really started."""

    def __init__(self) -> None:
        self.available = False
        self._stream = None
        self._wanted = {"a recording": float(RECENT_SECONDS)}  # who needs how many seconds
        self.memory = SoundMemory(RECENT_SECONDS, private=True)

    def keep(self, who: str, seconds: float) -> None:
        """`who` needs so many of the last seconds from now on; 0: nothing any more. What nobody needs is gone at once."""
        self._wanted[who] = seconds
        self.memory.resize(max(self._wanted.values()))

    def start(self) -> None:
        microphone = real_microphone()
        if microphone is None:
            log.info("no microphone to listen to")
            return
        try:
            stream = sd.InputStream(
                device=microphone, samplerate=RATE, channels=1, dtype="float32",
                blocksize=BLOCK, latency="low", extra_settings=sd.WasapiSettings(auto_convert=True),
                callback=self._on_input,
            )
            stream.start()
        except Exception:
            log.exception("could not open the microphone")
            return
        self._stream = stream
        self.available = True
        log.info("listening to %s", sd.query_devices(microphone)["name"])

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                log.exception("could not close the microphone")
        self._stream = None
        self.available = False
        self.memory.clear()

    def recent(self, seconds: float, rate: int) -> np.ndarray:
        """The last `seconds` of the microphone at 16 kHz, at most 2. Empty when not running."""
        if rate != sound_memory.RATE:
            raise ValueError("the microphone is kept at 16 kHz")
        if seconds <= 0 or not self.available:
            return np.zeros(0, dtype=np.float32)
        return self.memory.since(self.memory.total - int(min(seconds, RECENT_SECONDS) * rate))[0]

    def _on_input(self, indata, frames, time_info, status) -> None:
        # Averaging three samples also removes high hiss.
        self.memory.write(indata[:, 0].reshape(-1, RATE // sound_memory.RATE).mean(axis=1), time.monotonic())
