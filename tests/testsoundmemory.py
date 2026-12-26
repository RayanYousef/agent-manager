"""The one memory of a sound source: always overwritten, the right moment, and really empty after a clear."""
import unittest

import numpy as np

from sound_memory import RATE, SoundMemory


def tone(value, seconds):
    return np.full(int(seconds * RATE), value, dtype=np.float32)


class SoundMemoryTest(unittest.TestCase):
    def test_only_the_newest_seconds_are_there(self):
        memory = SoundMemory(2)
        for value in range(50):  # 5 s
            memory.write(tone(value / 100, 0.1))
        sound, total = memory.since(0)
        self.assertEqual((len(sound), total), (2 * RATE, 5 * RATE))
        self.assertAlmostEqual(float(sound[0]), 0.30, places=3)
        self.assertAlmostEqual(float(sound[-1]), 0.49, places=3)
        self.assertEqual(len(memory.since(total)[0]), 0)

    def test_a_clear_leaves_nothing_behind(self):
        memory = SoundMemory(1, private=True)
        memory.write(tone(0.5, 1), at=10)
        memory.clear()
        self.assertFalse(memory._sound.any())
        self.assertEqual(len(memory.since(0)[0]), 0)
        self.assertFalse(memory.between(9, 10).any())

    def test_a_smaller_size_forgets_the_older_sound_and_a_larger_one_keeps_it(self):
        memory = SoundMemory(4, private=True)
        memory.write(np.concatenate((tone(0.1, 2), tone(0.2, 2))), at=4)
        before = memory._sound
        memory.resize(1)
        self.assertFalse(before.any())
        memory.resize(10)
        sound, _total = memory.since(0)
        self.assertEqual(len(sound), RATE)
        self.assertAlmostEqual(float(sound.min()), 0.2, places=3)
        self.assertAlmostEqual(float(memory.between(3, 4).min()), 0.2, places=3)

    def test_a_moment_is_found_by_its_time_and_the_rest_is_silence(self):
        memory = SoundMemory(10)
        memory.write(tone(0.3, 1), at=101)
        memory.write(tone(0.4, 1), at=102)
        found = memory.between(100.5, 102.5)
        self.assertEqual(len(found), 2 * RATE)
        self.assertAlmostEqual(float(found[RATE // 4]), 0.3, places=3)
        self.assertAlmostEqual(float(found[RATE]), 0.4, places=3)
        self.assertEqual(float(found[-10]), 0)  # not heard yet
        self.assertFalse(memory.between(50, 60).any())
        self.assertFalse(memory.between(200, 201).any())

    def test_with_exact_times_a_hole_is_silence(self):
        memory = SoundMemory(10)
        memory.write(tone(0.3, 0.5), at=1.0, exact=True)
        memory.write(tone(0.3, 0.5), at=3.0, exact=True)
        self.assertEqual(memory.total, int(2.5 * RATE))
        self.assertFalse(memory.between(1.1, 2.4).any())
        self.assertAlmostEqual(float(memory.between(2.6, 2.9).min()), 0.3, places=3)
        memory.write(tone(0.3, 0.5), at=5000.0, exact=True)  # the PC slept: only silence is left before it
        self.assertFalse(memory.between(4990.5, 4999.4).any())

    def test_a_late_piece_of_the_microphone_is_no_hole(self):
        memory = SoundMemory(10)
        for at in (1.0, 1.35, 1.36, 1.37):  # the PC was busy
            memory.write(tone(0.3, 0.1), at=at)
        self.assertEqual(memory.total, int(0.4 * RATE))
        self.assertAlmostEqual(memory._at, 1.3, delta=0.08)

    def test_more_than_it_can_hold_at_once(self):
        memory = SoundMemory(1)
        memory.write(np.concatenate((tone(0.1, 2), tone(0.2, 1))))
        sound, total = memory.since(0)
        self.assertEqual((len(sound), total), (RATE, 3 * RATE))
        self.assertAlmostEqual(float(sound.min()), 0.2, places=3)


if __name__ == "__main__":
    unittest.main()
