import unittest

import numpy as np

from transcriber import SAMPLE_RATE, Transcriber


class LeadTest(unittest.TestCase):
    def test_sentences_start_earlier_but_never_take_from_the_last_one(self):
        tr = Transcriber.__new__(Transcriber)
        tr._vad = type("Vad", (), {"reset": lambda self: None})()
        tr.reset()
        sound = np.arange(10 * SAMPLE_RATE, dtype=np.float32)
        tr._heard = sound.copy()
        first = tr._with_lead(2 * SAMPLE_RATE, sound[2 * SAMPLE_RATE : 3 * SAMPLE_RATE])
        self.assertEqual(first[0], 0.5 * SAMPLE_RATE)  # 1.5 s earlier
        self.assertEqual(len(first), 2.5 * SAMPLE_RATE)
        second = tr._with_lead(int(3.2 * SAMPLE_RATE), sound[int(3.2 * SAMPLE_RATE) : 4 * SAMPLE_RATE])
        self.assertEqual(second[0], 3 * SAMPLE_RATE)  # stops where the first sentence ended
        third = tr._with_lead(6 * SAMPLE_RATE, sound[6 * SAMPLE_RATE : 7 * SAMPLE_RATE])
        self.assertEqual(third[0], 5.4 * SAMPLE_RATE)  # 0.6 s earlier
        self.assertTrue(np.array_equal(third, sound[int(5.4 * SAMPLE_RATE) : 7 * SAMPLE_RATE]))


if __name__ == "__main__":
    unittest.main()
