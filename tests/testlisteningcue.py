"""The "Yes?" after the owner's word: what is played, that it is no part of the request, and that nothing runs while it is quiet."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import listening_cue
from listening_cue import HEARD_RATE, OFF, RATE, TONE, YES, ListeningCue, changed_rate, only_the_word, sound_for, tone
from sound_memory import SoundMemory


def syllable(rate, seconds=0.4, seed=0):
    """Noise that swells and fades, with changing colour: as good as a word for this."""
    rng, size = np.random.default_rng(seed), int(rate * seconds)
    sound = np.convolve(rng.standard_normal(size), np.ones(4) / 4, "same") * np.hanning(size)
    return (0.4 * sound / np.abs(sound).max()).astype(np.float32)


def speaker(ready=None, loudness=1.0):
    return SimpleNamespace(ready=SimpleNamespace(own=lambda phrase: ready), loudness=loudness, evenness=SimpleNamespace(times=lambda voice: 1.0))


class SoundTest(unittest.TestCase):
    def test_the_silence_around_the_word_is_cut_so_it_sounds_at_once(self):
        word = syllable(24000)
        made = only_the_word(np.concatenate([np.zeros(3000), word, np.zeros(17000)]).astype(np.float32), 24000)
        self.assertLess(abs(len(made) - len(word)), 1200)
        self.assertGreater(np.abs(made[:1200]).max(), 0.01)

    def test_something_that_is_not_one_short_word_is_not_played(self):
        for sound in (np.zeros(24000, np.float32), syllable(24000, 2.0), syllable(24000, 0.03), np.zeros(0, np.float32)):
            self.assertIsNone(only_the_word(sound, 24000))

    def test_the_owner_chooses_and_the_tone_stands_in(self):
        ready = ("Kokoro: Bella", syllable(24000), 24000)
        self.assertIsNone(sound_for(OFF, speaker(ready)))
        self.assertGreater(len(sound_for(YES, speaker(ready))), 0.3 * RATE)
        for kind, voice in ((TONE, speaker(ready)), (YES, speaker(None)), (YES, speaker(("Broken", syllable(24000, 2.0), 24000)))):
            np.testing.assert_allclose(sound_for(kind, voice), tone() * listening_cue.SOFTER)
        self.assertLessEqual(np.abs(sound_for(TONE, speaker(loudness=10))).max(), 1)
        self.assertLess(len(tone()) / RATE, 0.25)


class TakenOutTest(unittest.TestCase):
    """The owner says the word, the cue comes back from the loudspeaker 0.2 s later."""

    def scene(self, goes_on=None, echo=0.5, cue=None):
        cue = cue or ListeningCue()
        self.addCleanup(cue.close)
        cue._heard_as, cue._found = syllable(HEARD_RATE), None
        owner = np.random.default_rng(1).standard_normal(HEARD_RATE * 3).astype(np.float32) * 5e-4
        word = syllable(HEARD_RATE, seed=2) * 0.5
        owner[8000:8000 + len(word)] += word
        self.asked = 8000 + len(word) + 1600
        if goes_on is not None:
            more = syllable(HEARD_RATE, 1.2, seed=3) * 0.5
            owner[self.asked + int(goes_on * HEARD_RATE):][:len(more)] += more
        came, at = np.convolve(cue._heard_as, [1, 0, 0, 0.3, -0.2, 0.1])[:len(cue._heard_as)] * echo, self.asked + 3200
        heard = owner.copy()
        heard[at:at + len(came)] += came
        self.cue, self.owner = cue, owner
        self.place = slice(at, at + len(came))
        memory = SoundMemory(5)
        memory.write(heard, 100.0)
        cue._began = 100.0 - (len(heard) - self.asked) / HEARD_RATE
        return cue.taken_out(heard, len(heard), memory), memory, heard

    def left(self, made):
        """How much more than the owner is in it, next to the cue, in dB."""
        return 10 * np.log10(np.mean((made - self.owner)[self.place] ** 2) / np.mean((self.cue._heard_as * 0.5) ** 2) + 1e-9)

    def test_nothing_is_left_of_it_when_the_owner_waits(self):
        made, _memory, _heard = self.scene()
        self.assertFalse(self.cue.somebody_spoke)
        self.assertLess(self.left(made), -35)  # the rest is the noise of the room
        np.testing.assert_array_equal(made[:self.asked], _heard[:self.asked])  # the word itself is not touched

    def test_the_first_words_stay_when_the_owner_goes_on_at_once(self):
        for after in (0.0, 0.3):
            made, _memory, _heard = self.scene(goes_on=after)
            self.assertTrue(self.cue.somebody_spoke)
            self.assertLess(self.left(made), -6)
            said, kept = self.owner[self.asked:], made[self.asked:]
            self.assertGreater(np.corrcoef(said, kept)[0, 1], 0.9)

    def test_the_room_is_remembered(self):
        first = self.scene()[0]
        made = self.scene(goes_on=0.1, cue=self.cue)[0]
        self.assertLess(self.left(made), self.left(self.scene(goes_on=0.1)[0]) + 0.1)
        self.assertEqual(len(first), len(made))

    def test_with_headphones_the_sound_stays_as_it_is(self):
        made, _memory, heard = self.scene(goes_on=0.1, echo=0)
        np.testing.assert_array_equal(made, heard)
        self.assertTrue(self.cue.somebody_spoke)
        self.scene(echo=0)
        self.assertFalse(self.cue.somebody_spoke)

    def test_it_is_worked_out_once_and_fits_later_pieces_of_the_same_sound(self):
        made, memory, heard = self.scene()
        with patch.object(self.cue, "without", side_effect=AssertionError):
            part = self.cue.taken_out(heard[5000:].copy(), len(heard), memory)
            np.testing.assert_array_equal(part, made[5000:])
            middle = self.asked + 5000  # begins in the middle of it
            np.testing.assert_array_equal(self.cue.taken_out(heard[middle:].copy(), len(heard), memory), made[middle:])

    def test_a_cue_that_comes_back_at_any_time_breaks_nothing(self):
        cue, noise = ListeningCue(), np.random.default_rng(7).standard_normal(HEARD_RATE).astype(np.float32) * 1e-3
        self.addCleanup(cue.close)
        cue._heard_as = syllable(HEARD_RATE, 0.2)
        for size in (9000, 8800, 3300, 3100, 0):
            for late in range(-1600, 9600, 397):
                sound = noise[:4000 + size].copy()
                with patch.object(listening_cue, "how_late", lambda _heard, _played: (late, 99.0)):
                    first, made = cue.without(sound, 4000)
                self.assertLessEqual(first + len(made), len(sound))
                self.assertTrue(np.isfinite(made).all())

    def test_talking_on_every_time_does_not_make_it_deaf_for_the_owner(self):
        self.scene()
        for _ in range(12):
            self.scene(goes_on=0.0, cue=self.cue)
            self.assertTrue(self.cue.somebody_spoke)
        self.assertEqual(len(self.cue._left), 1)

    def test_a_forgotten_cue_is_not_looked_for(self):
        _made, memory, heard = self.scene()
        self.cue.forget()
        np.testing.assert_array_equal(self.cue.taken_out(heard.copy(), len(heard), memory), heard)
        self.assertFalse(self.cue.somebody_spoke)

    def test_sound_without_a_cue_in_it_stays(self):
        _made, memory, heard = self.scene()
        self.cue._found, self.cue._began = None, 20.0  # long ago, such as the last request
        np.testing.assert_array_equal(self.cue.taken_out(heard.copy(), len(heard), memory), heard)


class Output:
    """Plays at once, in a thread like the real one."""
    made = []

    def __init__(self, *, callback, finished_callback, device, **_more):
        self.more, self.finished, self.device, self.played, self.closed = callback, finished_callback, device, [], False
        self.broken = False
        self.made.append(self)

    def start(self):
        if self.broken == "hangs":
            return
        if self.broken:
            raise listening_cue.sd.PortAudioError("pulled out")

        def work():
            while True:
                out = np.zeros((480, 2), np.float32)
                try:
                    self.more(out, 480, None, None)
                except listening_cue.sd.CallbackStop:
                    self.played.append(out)
                    break
                self.played.append(out)
            self.finished()
        threading.Thread(target=work).start()

    def stop(self):
        pass

    abort = stop

    def close(self):
        self.closed = True


class PlayTest(unittest.TestCase):
    def setUp(self):
        Output.made = []
        self.enterContext(patch.object(listening_cue.sd, "OutputStream", Output))
        self.enterContext(patch.object(listening_cue, "wasapi_output", lambda name: name))
        self.enterContext(patch.object(listening_cue, "TAIL_SECONDS", 0.05))
        self.name, self.over = "Speakers", threading.Event()
        self.cue = ListeningCue(lambda: self.name)
        self.cue.on_over = self.over.set
        self.addCleanup(self.cue.close)

    def play(self, sound=None):
        self.over.clear()
        self.cue.play(tone() if sound is None else sound)
        self.assertTrue(self.cue.sounding)
        self.assertTrue(self.over.wait(2))
        self.assertFalse(self.cue.sounding)

    def test_it_is_played_whole_and_says_when_it_is_over(self):
        self.play()
        played = np.concatenate(Output.made[0].played)
        np.testing.assert_array_equal(played[:len(tone()), 0], tone())
        self.assertEqual(np.abs(played[len(tone()):]).max(initial=0), 0)

    def test_the_output_is_opened_before_and_follows_the_owner_to_the_headphones(self):
        self.cue.prepare()
        self.play()
        self.play()
        self.assertEqual([one.device for one in Output.made], ["Speakers"])
        self.name = "Headphones"
        self.play()
        self.assertEqual([(one.device, one.closed) for one in Output.made], [("Speakers", True), ("Headphones", False)])

    def test_an_output_that_was_pulled_out_is_opened_again(self):
        self.play()
        Output.made[0].broken = True
        self.play()
        self.assertEqual((len(Output.made), len(Output.made[1].played) > 0), (2, True))

    def test_a_failure_holds_nothing_up(self):
        with patch.object(listening_cue.sd, "OutputStream", side_effect=listening_cue.sd.PortAudioError("no output")), \
                self.assertLogs("listening-cue", "ERROR"):
            self.play()

    def test_an_output_that_takes_no_sound_is_given_up(self):
        self.enterContext(patch.object(listening_cue, "STUCK_SECONDS", 0.1))
        self.cue.prepare()
        self.cue._work.submit(lambda: None).result(2)
        Output.made[0].broken = "hangs"
        with self.assertLogs("listening-cue", "ERROR"):
            self.play()
        self.assertTrue(Output.made[0].closed)
        self.play()  # with a new one
        self.assertEqual(len(Output.made), 2)

    def test_nothing_is_opened_while_the_sound_library_looks_at_the_devices(self):
        self.cue.prepare()
        seen = []

        def reload():
            self.cue.prepare()
            self.cue.play(tone())
            time.sleep(0.1)
            seen.append((len(Output.made), Output.made[0].closed, len(Output.made[0].played)))
        self.cue.swap_output(reload)
        self.assertEqual(seen, [(1, True, 0)])
        self.assertTrue(self.over.wait(2))
        self.assertEqual(len(Output.made), 2)

    def test_a_failure_to_prepare_begins_no_recording(self):
        with patch.object(listening_cue.sd, "OutputStream", side_effect=listening_cue.sd.PortAudioError("no output")), \
                self.assertLogs("listening-cue", "ERROR"):
            self.cue.prepare()
            self.cue._work.submit(lambda: None).result(2)
        self.assertFalse(self.over.is_set())

    def test_nothing_plays_while_it_waits(self):
        """The owner's rule: no work while nobody speaks. The output is open, but it was not started."""
        self.cue.prepare()
        self.cue._work.submit(lambda: None).result(2)
        time.sleep(0.05)
        self.assertEqual((len(Output.made), Output.made[0].played), (1, []))


if __name__ == "__main__":
    unittest.main()
