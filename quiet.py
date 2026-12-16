"""Makes the computer quiet while you dictate, and brings the sound back afterwards.

Two separate things can be done:
- pause media players that are playing (music, videos) and resume them afterwards;
- mute the sound outputs (speakers, headphones), which silences everything else.

Bringing the sound back is the part that must never fail, so before anything is
muted the list of what will be muted is written to a small file. If the app is
killed in the middle, the next start reads that file and restores the sound.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Callable

from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
import audio_thread
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)

log = logging.getLogger("quiet")

RENDER = 0  # sound outputs
ACTIVE = 1  # devices that are plugged in and enabled


class Quiet:
    def __init__(self, state_path: Path) -> None:
        self._state_path = state_path

    def recover(self) -> None:
        """Call once at start: restores sound that an earlier crashed run left muted."""
        self._do(self._restore)
        self._do(lambda: list(_outputs()))  # the first look at the devices is slow; do it now

    def begin(self, pause_media: bool, mute_sound: bool) -> None:
        self._do(lambda: self._silence(pause_media, mute_sound))

    def end(self) -> None:
        self._do(self._restore)

    def _do(self, job: Callable[[], None]) -> None:
        try:
            audio_thread.call(job)
        except Exception:
            log.exception("sound control failed")

    # ---- everything below runs on the sound thread ----

    def _silence(self, pause_media: bool, mute_sound: bool) -> None:
        self._restore()  # never stack two rounds of muting
        state = {"muted": [], "paused": []}
        if pause_media:
            try:
                state["paused"] = asyncio.run(_pause_playing())
            except Exception:
                log.exception("could not pause the media players")
            self._save(state)
        if mute_sound:
            outputs = [(device_id, volume) for device_id, volume in _outputs() if not volume.GetMute()]
            # Write the list first, then mute: a crash in between is still repaired.
            state["muted"] = [device_id for device_id, _ in outputs]
            self._save(state)
            for device_id, volume in outputs:
                try:
                    volume.SetMute(1, None)
                except Exception:
                    log.exception("could not mute %s", device_id)

    def _restore(self) -> None:
        if not self._state_path.is_file():
            return
        try:
            state = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("the sound state file could not be read")
            state = {}
        # Unmute with fresh device objects, and try a few times: a device can be busy
        # for a moment. A device that is no longer there needs no unmuting.
        waiting = set(state.get("muted", []))
        for attempt in range(3):
            if not waiting:
                break
            if attempt:
                time.sleep(0.2)
            try:
                present = dict(_outputs())
            except Exception:
                log.exception("could not list the sound outputs")
                continue
            for device_id in list(waiting):
                if device_id not in present:
                    waiting.discard(device_id)
                    continue
                try:
                    present[device_id].SetMute(0, None)
                    waiting.discard(device_id)
                except Exception:
                    log.exception("could not unmute %s (try %d)", device_id, attempt + 1)
        if waiting:
            # Keep the file with what is still muted, so the next stop or start tries again.
            self._save({"muted": sorted(waiting), "paused": state.get("paused", [])})
            return
        self._state_path.unlink(missing_ok=True)
        paused = state.get("paused", [])
        if paused:
            try:
                asyncio.run(_resume(paused))
            except Exception:
                log.exception("could not resume the media players")

    def _save(self, state: dict) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(state), encoding="utf-8")


def _outputs():
    """Every active sound output as (id, volume control)."""
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(RENDER, ACTIVE)
    for index in range(devices.GetCount()):
        device = devices.Item(index)
        if "CABLE" in audio_thread.device_name(device):
            continue  # the virtual microphone cable is not something you listen to
        # QueryInterface, never ctypes.cast (a cast lets go of the object twice and crashes the app).
        volume = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        yield device.GetId(), volume


async def _pause_playing() -> list[str]:
    """Pauses the players that are playing now. Returns their app names."""
    manager = await MediaManager.request_async()
    paused: list[str] = []
    for session in manager.get_sessions():
        if session.get_playback_info().playback_status == PlaybackStatus.PLAYING:
            if await session.try_pause_async():
                paused.append(session.source_app_user_model_id)
    return paused


async def _resume(apps: list[str]) -> None:
    """Resumes only the players we paused, and only if they are still paused."""
    manager = await MediaManager.request_async()
    for session in manager.get_sessions():
        if session.source_app_user_model_id in apps:
            if session.get_playback_info().playback_status == PlaybackStatus.PAUSED:
                await session.try_play_async()
