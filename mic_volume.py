"""Reads and sets the Windows volume of the real microphone, and lists the apps using it.

`listen` asks Windows to tell us the moment the volume changes, so nothing has to
check it again and again.
"""
from __future__ import annotations

import os
from typing import Callable

import psutil

import audio_thread
from comtypes import CLSCTX_ALL
from pycaw.callbacks import AudioEndpointVolumeCallback, MMNotificationClient
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, IAudioSessionControl2, IAudioSessionManager2

CAPTURE = 1
ACTIVE = 1
DISABLED = 2
SESSION_ACTIVE = 1


def _microphone():
    """The real microphone device: the Windows default one unless that is the virtual cable."""
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(CAPTURE, ACTIVE)
    real = []
    for index in range(devices.GetCount()):
        device = devices.Item(index)
        if "CABLE" not in audio_thread.device_name(device):
            real.append(device)
    if not real:
        raise OSError("no microphone found")
    try:
        default_id = AudioUtilities.GetMicrophone().GetId()
    except Exception:
        default_id = None
    for device in real:
        if device.GetId() == default_id:
            return device
    return real[0]


def devices_mark() -> str:
    """Changes whenever a microphone or speaker is plugged in, pulled out, or made the default."""
    enumerator = AudioUtilities.GetDeviceEnumerator()
    parts = []
    for flow in (0, CAPTURE):
        devices = enumerator.EnumAudioEndpoints(flow, ACTIVE)
        parts += sorted(devices.Item(index).GetId() for index in range(devices.GetCount()))
        try:
            parts.append("default " + enumerator.GetDefaultAudioEndpoint(flow, 0).GetId())
        except Exception:
            parts.append("no default")
    return "|".join(parts)


def switched_off_microphones() -> list[str]:
    """Names of the microphones that exist but are turned off in Windows sound settings."""
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(CAPTURE, DISABLED)
    names = [audio_thread.device_name(devices.Item(index)) for index in range(devices.GetCount())]
    return sorted(name for name in names if "Microphone" in name)


def has_microphone() -> bool:
    try:
        _microphone()
        return True
    except OSError:
        return False


def _volume():
    # QueryInterface, never ctypes.cast: a cast makes a second owner of the same object,
    # both let go of it, and the second time crashes the whole app.
    return _microphone().Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)


def get_level() -> int:
    """Microphone volume, 0 to 100."""
    return round(_volume().GetMasterVolumeLevelScalar() * 100)


def set_level(percent: int) -> None:
    _volume().SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100, None)


def _capture_sessions(device):
    manager = device.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2)
    sessions = manager.GetSessionEnumerator()
    for index in range(sessions.GetCount()):
        yield sessions.GetSession(index).QueryInterface(IAudioSessionControl2)


def direct_mic_users() -> list[str]:
    """Other apps capturing outside the protected cable, including the communications mic."""
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(CAPTURE, ACTIVE)
    names = set()
    for index in range(devices.GetCount()):
        device = devices.Item(index)
        if audio_thread.device_name(device).startswith("CABLE Output (VB-Audio Virtual Cable)"):
            continue
        for control in _capture_sessions(device):
            pid = control.GetProcessId()
            if not pid or pid == os.getpid() or control.GetState() != SESSION_ACTIVE:
                continue
            try:
                names.add(psutil.Process(pid).name())
            except (psutil.Error, OSError):
                names.add("another app")
    return sorted(names)


def apps_using_microphone() -> tuple[list[str], list[str]]:
    """Programs that have the microphone open: (recording right now, open but idle)."""
    active: set[str] = set()
    idle: set[str] = set()
    for control in _capture_sessions(_microphone()):
        try:
            name = psutil.Process(control.GetProcessId()).name()
        except (psutil.Error, OSError):
            continue
        if name == "System Idle Process":
            continue
        (active if control.GetState() == SESSION_ACTIVE else idle).add(name)
    return sorted(active), sorted(idle - active)


class _Listener(AudioEndpointVolumeCallback):
    def __init__(self, on_change: Callable[[int, str], None]) -> None:
        super().__init__()
        self._on_change = on_change

    def on_notify(self, new_volume, new_mute, event_context, channels, channel_volumes) -> None:
        # Windows calls this on one of its own threads, so only pass the number on.
        # Every program signs its change with its own mark, or with zeros. The mark does
        # not name the program, but the same mark each time means the same program.
        try:
            mark = str(event_context.contents)
        except Exception:
            mark = "unknown"
        self._on_change(round(new_volume * 100), mark)


_listening: tuple | None = None  # keeps the volume control and the listener alive


def listen(on_change: Callable[[int, str], None]) -> None:
    """Calls `on_change(percent, mark)` every time the microphone volume changes, whoever changed it.

    `on_change` runs on a Windows thread: it must be quick and must not touch the window.
    """
    global _listening
    stop_listening()
    volume, listener = _volume(), _Listener(on_change)
    volume.RegisterControlChangeNotify(listener)
    _listening = (volume, listener)


def stop_listening() -> None:
    global _listening
    if _listening is not None:
        volume, listener = _listening
        _listening = None
        volume.UnregisterControlChangeNotify(listener)


class _DeviceListener(MMNotificationClient):
    def __init__(self, on_change: Callable[[], None]) -> None:
        super().__init__()
        self._on_change = on_change

    # Windows calls these on one of its own threads, so only pass the news on.
    def on_default_device_changed(self, flow, flow_id, role, role_id, default_device_id) -> None:
        self._on_change()

    def on_device_added(self, added_device_id) -> None:
        self._on_change()

    def on_device_removed(self, removed_device_id) -> None:
        self._on_change()

    def on_device_state_changed(self, device_id, new_state, new_state_id) -> None:
        self._on_change()


_device_listening: tuple | None = None  # keeps the device list and the listener alive


def listen_devices(on_change: Callable[[], None]) -> None:
    """Calls `on_change()` when a microphone or speaker is plugged in, pulled out, turned on or off,
    or made the default. One plug gives several calls in a row.

    `on_change` runs on a Windows thread: it must be quick and must not touch the window.
    """
    global _device_listening
    stop_listening_devices()
    enumerator, listener = AudioUtilities.GetDeviceEnumerator(), _DeviceListener(on_change)
    enumerator.RegisterEndpointNotificationCallback(listener)
    _device_listening = (enumerator, listener)


def stop_listening_devices() -> None:
    global _device_listening
    if _device_listening is not None:
        enumerator, listener = _device_listening
        _device_listening = None
        enumerator.UnregisterEndpointNotificationCallback(listener)
