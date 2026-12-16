import unittest

import numpy as np

from mic_bridge import BLOCK, RATE, MicBridge


class EarlierSoundTest(unittest.TestCase):
    def test_the_last_moment_is_kept_at_16_khz_even_while_hidden(self):
        bridge = MicBridge()
        bridge.available = True
        bridge.hidden = True  # silencing the cable must not stop the memory of the last moment
        for value in range(300):  # 3 seconds of blocks, each a different level
            bridge._on_input(np.full((BLOCK, 1), value / 1000, dtype=np.float32), BLOCK, None, None)
        sound = bridge.recent(0.75, 16000)
        self.assertEqual(len(sound), 12000)
        self.assertAlmostEqual(float(sound[-1]), 0.299, places=5)  # ends with the newest block
        self.assertAlmostEqual(float(sound[0]), 0.225, places=5)  # starts 0.75 s back
        self.assertEqual(len(bridge.recent(5, 16000)), 2 * RATE // 3)  # never more than 2 seconds

    def test_nothing_when_the_bridge_is_off_or_the_setting_is_zero(self):
        bridge = MicBridge()
        bridge._on_input(np.ones((BLOCK, 1), dtype=np.float32), BLOCK, None, None)
        self.assertEqual(len(bridge.recent(1, 16000)), 0)  # not running
        bridge.available = True
        self.assertEqual(len(bridge.recent(0, 16000)), 0)
        bridge.stop()
        bridge.available = True
        self.assertEqual(len(bridge.recent(1, 16000)), 0)  # stopping forgets it


if __name__ == "__main__":
    unittest.main()
