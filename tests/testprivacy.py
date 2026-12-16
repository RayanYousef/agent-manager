import os
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app import App
from mic_bridge import MicBridge
import mic_volume
from settings import DEFAULTS


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.app = App.__new__(App)
        self.bridge = self.app._bridge = MicBridge()
        self.app._settings = dict(DEFAULTS, warn_direct_mic=False, raise_mic_while_dictating=False)
        self.app._no_microphone = False
        self.app._quiet = Mock()
        self.rec = self.app._dictation = Mock(recording=False)
        self.states = []
        self.app._follow_devices = lambda: self.states.append(self.bridge.hidden)

    def test_private_before_refresh_and_stream_start_through_delayed_stop(self):
        def toggle(typing):
            self.states.append(self.bridge.hidden)
            self.rec.recording = True

        self.rec.toggle.side_effect = toggle
        for typing in (True, False):
            self.states.clear()
            self.app._toggle(typing)
            self.app._toggle(typing)
            self.assertEqual(self.states, [True, True, True])
            self.assertTrue(self.bridge.hidden)
            self.rec.recording = False
            self.app._listen_stop()
            self.assertFalse(self.bridge.hidden)

    def test_failed_start_releases_cable_and_setting_can_disable_privacy(self):
        self.app._toggle()
        self.assertFalse(self.bridge.hidden)
        self.app._settings["hide_voice"] = False
        self.app._toggle()
        self.assertEqual(self.states, [True, False])

    def test_cable_discards_buffers_across_privacy_and_restart(self):
        sound = np.ones((480, 1), dtype="float32")
        out = sound.copy()

        def read():
            self.bridge._on_output(out, len(out), None, None)
            return out.max()

        def send():
            self.bridge._on_input(sound, len(sound), None, None)

        send()
        self.assertEqual(read(), 1)
        send()
        self.bridge.hidden = True
        send()
        self.bridge.hidden = False
        self.assertEqual(read(), 0)
        self.bridge.hidden = True
        send()
        self.assertEqual(read(), 0)
        self.bridge.hidden = False
        send()
        self.assertEqual(read(), 1)
        send()
        self.bridge.stop()
        self.assertEqual(read(), 0)

    @patch("app.audio_thread.call")
    def test_warning_for_direct_capture_only(self, call):
        self.app._post = lambda work: work()
        self.app._tray = Mock()
        call.return_value = []
        self.app._check_call_privacy()
        self.app._tray.showMessage.assert_not_called()
        call.return_value = ["Discord.exe"]
        with self.assertLogs(level="WARNING"):
            self.app._check_call_privacy()
        message = self.app._tray.showMessage.call_args.args[1]
        self.assertIn("Discord.exe", message)
        self.assertIn("CABLE Output", message)

    @patch("mic_volume.AudioUtilities")
    @patch("mic_volume.audio_thread.device_name", side_effect=lambda d: d.name_value)
    @patch("mic_volume.psutil.Process")
    def test_direct_capture_on_second_mic_excludes_self_idle_and_cable(self, process, name, audio):
        devices = audio.GetDeviceEnumerator.return_value.EnumAudioEndpoints.return_value
        endpoints = []
        for label, pid, state in [("Mic", os.getpid(), 1), ("Array", 42, 1),
                                  ("CABLE Output (VB-Audio Virtual Cable)", 43, 1), ("Mic", 44, 0)]:
            device = Mock(name_value=label)
            endpoints.append(device)
            manager = device.Activate.return_value.QueryInterface.return_value
            sessions = manager.GetSessionEnumerator.return_value
            sessions.GetCount.return_value = 1
            control = sessions.GetSession.return_value.QueryInterface.return_value
            control.GetProcessId.return_value = pid
            control.GetState.return_value = state
        process.side_effect = lambda pid: Mock(**{"name.return_value": str(pid)})
        devices.Item.side_effect = endpoints.__getitem__
        devices.GetCount.return_value = len(endpoints)
        self.assertEqual(mic_volume.direct_mic_users(), ["42"])
