"""Voice Hub's own voice is taken out of the microphone's sound, and only that. With made-up sound, no microphone and no loudspeaker."""
import unittest

import numpy as np

from own_voice import BLOCK, OwnVoice, how_late
from sound_memory import RATE, SoundMemory


def talk(seconds, seed, loud=0.1):
    """Noise with syllables and pauses, as many tones as a voice."""
    chance = np.random.default_rng(seed)
    sound = np.convolve(chance.standard_normal(int(seconds * RATE)), np.hanning(7), "same")
    turns = np.arange(0, len(sound) + 2400, 2400)
    syllables = np.interp(np.arange(len(sound)), turns, chance.uniform(0, 1, len(turns)))
    return (sound / sound.std() * syllables * loud).astype(np.float32)


def through_the_room(sound, late, seed=1):
    chance = np.random.default_rng(seed)
    room = chance.standard_normal(3000) * np.exp(-np.arange(3000) / 500) * 0.06
    room[0] = 0.5
    whole = len(sound) + 4096
    return np.concatenate([np.zeros(late), np.fft.irfft(np.fft.rfft(sound, whole) * np.fft.rfft(room, whole), whole)])[:len(sound)].astype(np.float32)


class OwnVoiceTest(unittest.TestCase):
    def setUp(self):
        self.microphone, self.pc = SoundMemory(14), SoundMemory(3)
        self.pc.write(np.zeros(12345, np.float32), 99.9, exact=True)  # the two count from different beginnings
        self.own = OwnVoice([self.pc, SoundMemory(3)])
        self.noise = np.random.default_rng(9)

    def speak(self, played, heard):
        """Both sounds come in small pieces, the PC's a little late and with times that are not exact."""
        heard = heard + self.noise.standard_normal(len(heard)).astype(np.float32) * 5e-4
        first = seen = self.microphone.total
        start, given, made = 100 + first / RATE, 0, []
        for end in range(800, len(heard) + 1, 800):
            self.microphone.write(heard[end - 800:end], start + end / RATE + self.noise.uniform(0, 0.01))
            ready = max(given, end - int(self.noise.integers(0, 700)))
            if ready > given:
                self.pc.write(played[given:ready], start + ready / RATE + self.noise.uniform(-0.02, 0.02), exact=True)
                given = ready
            sound, _ = self.microphone.since(seen)
            made.append(self.own.clean(sound, seen, self.microphone))
            seen += len(made[-1])
        return np.concatenate(made)

    @staticmethod
    def quieter(left, heard):
        return 10 * np.log10(np.mean(left ** 2) / np.mean(heard[:len(left)] ** 2))

    def test_the_voice_goes_and_the_owner_stays(self):
        played = talk(6, 1)
        echo = through_the_room(played, 1500)
        left = self.speak(played, echo)
        self.assertLess(self.quieter(left[4 * RATE:], echo[4 * RATE:]), -15)
        self.assertFalse(self.own.somebody_spoke)

        self.own.begin()  # the next reply: the room is known already
        played, owner = talk(4, 2), np.zeros(4 * RATE, np.float32)
        owner[2 * RATE:2 * RATE + 11000] = talk(1, 3, 0.05)[:11000]
        echo = through_the_room(played, 1700)
        left = self.speak(played[:2 * RATE + 11200], (echo + owner)[:2 * RATE + 11200])
        self.assertLess(self.quieter(left[RATE:2 * RATE], echo[RATE:2 * RATE]), -15)
        self.assertTrue(self.own.somebody_spoke)
        word = slice(2 * RATE, len(left))
        self.assertGreater(np.corrcoef(left[word], owner[word])[0, 1], 0.9)

    def test_with_headphones_the_sound_stays_as_it_is(self):
        owner = talk(3, 4)
        left = self.speak(talk(3, 5), owner)
        self.assertLess(np.abs(left - owner[:len(left)]).max(), 0.01)
        self.assertTrue(self.own.somebody_spoke)
        self.assertIn("nothing of it came back", self.own.told)
        self.own.begin()
        self.assertTrue(self.own.somebody_spoke)  # known from now on, also at the beginning of a reply

    def test_the_very_beginning_of_a_reply_is_cleaned_too(self):
        for seed in (1, 2):
            played = talk(4, seed)
            echo = through_the_room(played, 1500)
            left = self.speak(played, echo)
            self.own.begin()
        self.assertLess(self.quieter(left[2000:RATE // 2], echo[2000:RATE // 2]), -12)

    def test_a_voice_that_is_weaker_than_the_room_does_not_make_it_deaf(self):
        played = talk(12, 10)
        room = np.random.default_rng(11).standard_normal(len(played)).astype(np.float32) * 0.15
        self.speak(played, through_the_room(played, 1200) + room)  # not to be taken out: there is more noise than voice
        self.assertGreater(self.own.usual, -8)
        self.assertTrue(self.own.somebody_spoke)

    def test_before_it_knows_the_room_it_trusts_nothing(self):
        played = talk(1, 6)
        self.speak(played, through_the_room(played, 900))
        self.assertFalse(self.own.somebody_spoke)

    def test_only_whole_blocks_and_only_what_the_pc_has_told(self):
        self.microphone.write(np.zeros(800, np.float32), 100)
        self.assertEqual(len(self.own.clean(np.zeros(800, np.float32), 0, self.microphone)) % BLOCK, 0)
        self.assertEqual(len(self.own.clean(np.zeros(8000, np.float32), 0, self.microphone)) // BLOCK, (8000 - RATE // 4) // BLOCK + 1)

    def test_how_late_an_echo_is(self):
        played = talk(1.7, 7)
        late, clear = how_late(played[9600 - 321:][:6000], played)
        self.assertEqual((late, clear > 14), (321, True))


if __name__ == "__main__":
    unittest.main()
