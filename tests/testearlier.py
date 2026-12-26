import unittest

import numpy as np

from unittest.mock import patch

import mic_bridge
from mic_bridge import BLOCK, RATE, MicMemory
from settings import DEFAULTS


class EarlierSoundTest(unittest.TestCase):
    def test_the_last_moment_is_kept_at_16_khz(self):
        bridge = MicMemory()
        bridge.available = True
        for value in range(300):  # 3 seconds of blocks, each a different level
            bridge._on_input(np.full((BLOCK, 1), value / 1000, dtype=np.float32), BLOCK, None, None)
        sound = bridge.recent(0.75, 16000)
        self.assertEqual(len(sound), 12000)
        self.assertAlmostEqual(float(sound[-1]), 0.299, places=4)  # ends with the newest block
        self.assertAlmostEqual(float(sound[0]), 0.225, places=4)  # starts 0.75 s back
        self.assertEqual(len(bridge.recent(5, 16000)), 2 * RATE // 3)  # never more than 2 seconds
        bridge.keep("the word", 14)
        self.assertEqual(len(bridge.recent(5, 16000)), 2 * RATE // 3)  # also when somebody else needs more

    def test_nothing_when_the_bridge_is_off_or_the_setting_is_zero(self):
        bridge = MicMemory()
        bridge._on_input(np.ones((BLOCK, 1), dtype=np.float32), BLOCK, None, None)
        self.assertEqual(len(bridge.recent(1, 16000)), 0)  # not running
        bridge.available = True
        self.assertEqual(len(bridge.recent(0, 16000)), 0)
        bridge.stop()
        bridge.available = True
        self.assertEqual(len(bridge.recent(1, 16000)), 0)  # stopping forgets it


class NoCableTest(unittest.TestCase):
    """Voice Hub no longer passes the microphone on to a virtual cable: only it listens."""

    def test_only_the_microphone_is_opened_and_nothing_is_sent_anywhere(self):
        opened = []

        class Stream:
            def __init__(self, **options):
                opened.append(options["device"])

            def start(self):
                pass

            def stop(self):
                pass

            def close(self):
                pass

        with patch.object(mic_bridge, "real_microphone", return_value=27), \
                patch.object(mic_bridge.sd, "InputStream", Stream), \
                patch.object(mic_bridge.sd, "OutputStream", side_effect=AssertionError("nothing may be played into a cable")), \
                patch.object(mic_bridge.sd, "query_devices", return_value={"name": "Microphone Array"}):
            memory = MicMemory()
            memory.start()
        self.assertEqual(opened, [27])
        self.assertTrue(memory.available)
        self.assertFalse(hasattr(memory, "hidden"))
        self.assertFalse(hasattr(mic_bridge, "cable_input"))
        memory.stop()

    def test_the_cable_settings_are_gone(self):
        self.assertNotIn("hide_voice", DEFAULTS)
        self.assertNotIn("warn_direct_mic", DEFAULTS)


if __name__ == "__main__":
    unittest.main()
