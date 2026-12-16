"""Passes your microphone on to a virtual microphone that other apps can use.

Chat apps (Discord, Meet, Zoom) are set to use "CABLE Output" as their microphone.
This bridge copies the real microphone into that cable all the time, and sends
silence instead while `hidden` is True. That is how dictation stays private.

Needs the free VB-CABLE driver. Without it, `available` is False and nothing runs.
"""
from __future__ import annotations

import collections
import logging
import threading

import numpy as np
import sounddevice as sd

log = logging.getLogger("mic-bridge")

RATE = 48000
BLOCK = 480  # 10 ms
RECENT_SECONDS = 2  # the most sound kept from just before a recording starts
MAX_WAITING_BLOCKS = 6  # more than this means the two devices drifted apart; drop the oldest
CABLE = "CABLE"


def _wasapi_devices() -> list[tuple[int, dict]]:
    found = []
    for index, device in enumerate(sd.query_devices()):
        if sd.query_hostapis(device["hostapi"])["name"] == "Windows WASAPI":
            found.append((index, device))
    return found


def real_microphone() -> int | None:
    """The real microphone: the Windows default one, or the first one that is not the cable."""
    devices = _wasapi_devices()
    try:
        default_name = sd.query_devices(sd.default.device[0])["name"]
    except Exception:
        default_name = ""
    inputs = [(index, device) for index, device in devices if device["max_input_channels"] > 0 and CABLE not in device["name"]]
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


def cable_input() -> int | None:
    for index, device in _wasapi_devices():
        if device["max_output_channels"] > 0 and device["name"].startswith("CABLE Input"):
            return index
    return None


class MicBridge:
    def __init__(self) -> None:
        self._hidden = False  # True: other apps get silence
        self.available = False
        self._blocks: collections.deque = collections.deque()
        self._lock = threading.Lock()
        self._streams: list = []
        # The last moments of the microphone, kept in memory only, so a recording can
        # include the words said a moment before it really started.
        self._recent: collections.deque = collections.deque(maxlen=RECENT_SECONDS * RATE // BLOCK)

    def start(self) -> None:
        microphone, cable = real_microphone(), cable_input()
        if microphone is None or cable is None:
            log.info("no bridge: microphone=%s cable=%s", microphone, cable)
            return
        convert = sd.WasapiSettings(auto_convert=True)  # lets Windows match the sample rates
        try:
            incoming = sd.InputStream(
                device=microphone, samplerate=RATE, channels=1, dtype="float32",
                blocksize=BLOCK, latency="low", extra_settings=convert, callback=self._on_input,
            )
            outgoing = sd.OutputStream(
                device=cable, samplerate=RATE, channels=1, dtype="float32",
                blocksize=BLOCK, latency="low", extra_settings=convert, callback=self._on_output,
            )
            incoming.start()
            outgoing.start()
        except Exception:
            log.exception("could not start the microphone bridge")
            return
        self._streams = [incoming, outgoing]
        self.available = True
        log.info("bridge running: %s -> %s", sd.query_devices(microphone)["name"], sd.query_devices(cable)["name"])

    def stop(self) -> None:
        for stream in self._streams:
            try:
                stream.stop()
                stream.close()
            except Exception:
                log.exception("could not close a bridge stream")
        self._streams = []
        self.available = False
        self._recent.clear()
        with self._lock:
            self._blocks.clear()

    @property
    def hidden(self) -> bool:
        return self._hidden

    @hidden.setter
    def hidden(self, value: bool) -> None:
        with self._lock:
            self._hidden = value
            self._blocks.clear()  # never replay audio across a privacy boundary

    def recent(self, seconds: float, rate: int) -> np.ndarray:
        """The last `seconds` of the microphone at `rate` (a divisor of 48000). Empty when not running."""
        blocks = list(self._recent)
        if not blocks or seconds <= 0 or not self.available:
            return np.zeros(0, dtype=np.float32)
        sound = np.concatenate(blocks)[-int(seconds * RATE):]
        step = RATE // rate
        sound = sound[: len(sound) - len(sound) % step]
        return sound.reshape(-1, step).mean(axis=1).astype(np.float32)  # averaging also removes high hiss

    def _on_input(self, indata, frames, time_info, status) -> None:
        self._recent.append(indata[:, 0].copy())
        if self._hidden:
            return
        with self._lock:
            if self._hidden:
                return
            self._blocks.append(indata[:, 0].copy())
            while len(self._blocks) > MAX_WAITING_BLOCKS:
                self._blocks.popleft()

    def _on_output(self, outdata, frames, time_info, status) -> None:
        with self._lock:
            block = self._blocks.popleft() if self._blocks else None
            if self._hidden or block is None or len(block) != frames:
                outdata.fill(0)
            else:
                outdata[:, 0] = block
