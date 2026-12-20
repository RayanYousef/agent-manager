"""Choosing the microphone in Voice Hub, so a headset plugged in does not take over."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import mic_bridge
from app import App
from settings import DEFAULTS

DEVICES = [
    (25, {"name": "CABLE Output (VB-Audio Virtual Cable)", "max_input_channels": 2}),
    (26, {"name": "Microphone Array (Realtek(R) Audio)", "max_input_channels": 2}),
    (27, {"name": "Microphone (Realtek(R) Audio)", "max_input_channels": 2}),
]


class RealMicrophoneTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(mic_bridge, "_wasapi_devices", return_value=DEVICES))
        self.enterContext(patch.object(mic_bridge.sd, "query_devices", return_value={"name": "Microphone (Realtek(R) Audio)"}))
        self.addCleanup(setattr, mic_bridge, "preferred", "")

    def test_follows_windows_when_nothing_is_chosen(self):
        mic_bridge.preferred = ""
        self.assertEqual(mic_bridge.real_microphone(), 27)

    def test_the_chosen_microphone_wins_over_the_windows_default(self):
        mic_bridge.preferred = "Microphone Array (Realtek(R) Audio)"
        self.assertEqual(mic_bridge.real_microphone(), 26)

    def test_a_chosen_microphone_that_is_not_connected_falls_back_to_windows(self):
        mic_bridge.preferred = "USB Headset Microphone"
        self.assertEqual(mic_bridge.real_microphone(), 27)

    def test_the_cable_is_never_used_even_when_chosen(self):
        mic_bridge.preferred = "CABLE Output (VB-Audio Virtual Cable)"
        self.assertEqual(mic_bridge.real_microphone(), 27)


class SameDeviceTest(unittest.TestCase):
    def test_names_cut_short_still_match_but_similar_names_do_not(self):
        self.assertTrue(mic_bridge.same_device("Microphone Array (Realtek(R) Audio)", "Microphone Array (Realtek(R) Au"))
        self.assertFalse(mic_bridge.same_device("Microphone (Realtek(R) Audio)", "Microphone Array (Realtek(R) Audio)"))
        self.assertFalse(mic_bridge.same_device("Microphone", "Microphone Array"))
        self.assertFalse(mic_bridge.same_device("", "Microphone"))


class ChoosingInTheAppTest(unittest.TestCase):
    def make_app(self, recording=False):
        app = App.__new__(App)
        values = dict(DEFAULTS)
        app._settings = SimpleNamespace(get=values.get, set=values.__setitem__)
        app._recording = lambda: recording
        steps = []
        app._bridge = SimpleNamespace(stop=lambda: steps.append("bridge stop"), start=lambda: steps.append("bridge start"))
        app._restart_mic_watch = lambda: steps.append("watch")
        app._show_microphone = lambda: steps.append("show")
        app._mic_retry = SimpleNamespace(start=lambda ms: steps.append(f"retry {ms}"))
        self.addCleanup(setattr, mic_bridge, "preferred", "")
        return app, values, steps

    def test_a_choice_is_saved_and_used_at_once(self):
        app, values, steps = self.make_app()
        app._choose_microphone("Microphone Array (Realtek(R) Audio)")
        self.assertEqual(values["microphone"], "Microphone Array (Realtek(R) Audio)")
        self.assertEqual(mic_bridge.preferred, "Microphone Array (Realtek(R) Audio)")
        self.assertEqual(steps, ["bridge stop", "bridge start", "watch", "show"])

    def test_follow_windows_clears_the_choice(self):
        app, values, _ = self.make_app()
        app._choose_microphone("Microphone Array (Realtek(R) Audio)")
        app._choose_microphone("")
        self.assertEqual((values["microphone"], mic_bridge.preferred), ("", ""))

    def test_during_a_recording_the_switch_waits_until_it_ends(self):
        app, values, steps = self.make_app(recording=True)
        app._choose_microphone("Microphone Array (Realtek(R) Audio)")
        self.assertEqual(values["microphone"], "Microphone Array (Realtek(R) Audio)")
        self.assertEqual(steps, ["retry 1000"])


if __name__ == "__main__":
    unittest.main()
