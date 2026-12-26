"""The talk memory without a microphone, without the PC's sound and without a model: what is kept, forgotten and written down."""
import logging
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import cohere
import talk_memory
from pc_sound import outputs_to_hear
from sound_memory import RATE, SoundMemory
from talk_memory import HELD, KEEPING, ME, OFF, OTHERS, PAUSED, Cancelled, Snapshot, TalkMemory, as_lines, joined, without_echo


class Microphone:
    """Like MicMemory: one memory, as long as the longest wish."""

    def __init__(self):
        self.memory, self.wanted, self.available = SoundMemory(2), {"a recording": 2.0}, True

    def keep(self, who, seconds):
        self.wanted[who] = seconds
        self.memory.resize(max(self.wanted.values()))


class Pc:
    """Like PcSound."""

    def __init__(self):
        self.memory, self.on, self.problem, self.outputs = SoundMemory(1), False, "", []

    def start(self, seconds):
        self.on = True
        self.memory.resize(seconds)

    def stop(self):
        self.on = False
        self.clear()

    def clear(self):
        self.memory.clear()

    def between(self, begin, end):
        return self.memory.between(begin, end)


class Finder:
    """Every stretch that is not silent is speech."""

    def find(self, sound, dropped):
        return talk_memory._not_silent(sound)


class TalkTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.enterContext(patch.object(talk_memory, "time", SimpleNamespace(monotonic=lambda: self.now)))
        self.microphone, self.pc, self.read, self.changes = Microphone(), Pc(), [], []
        self.talk = TalkMemory(self.microphone, self.pc, None, self.hear, lambda: self.changes.append(self.talk.state))
        self.talk._finders = {ME: Finder(), OTHERS: Finder()}
        self.texts = []

    def hear(self, sound):
        self.read.append(len(sound) / RATE)
        return self.texts.pop(0) if self.texts else "words"

    def pass_time(self, seconds, me=0.0, others=0.0):
        """So many seconds in which the microphone and the PC hear a steady sound of that strength."""
        self.now += seconds
        self.microphone.memory.write(np.full(int(seconds * RATE), me, dtype=np.float32), self.now)
        if self.pc.on:
            self.pc.memory.write(np.full(int(seconds * RATE), others, dtype=np.float32), self.now, exact=True)

    def left(self):
        return max(float(np.abs(self.microphone.memory._sound).max()), float(np.abs(self.pc.memory._sound).max()))

    # ---- what is kept ----

    def test_off_nothing_is_kept_and_the_pc_is_not_heard(self):
        self.pass_time(5, 0.5, 0.5)
        self.assertEqual((self.talk.state, self.pc.on, self.microphone.memory.seconds), (OFF, False, 2))
        self.assertIsNone(self.talk.snapshot())

    def test_on_it_has_the_last_seconds_of_both(self):
        self.talk.apply(True, False, 30)
        self.assertEqual((self.talk.state, self.pc.on), (KEEPING, True))
        self.pass_time(40, 0.1, 0.2)
        self.pass_time(10, 0.3, 0.4)
        taken = self.talk.snapshot()
        self.assertEqual(taken.seconds, 30)
        self.assertEqual([len(sound) for sound in taken.tracks.values()], [30 * RATE] * 2)
        self.assertAlmostEqual(taken.tracks[ME][0], 0.1, 3)
        self.assertAlmostEqual(taken.tracks[OTHERS][-1], 0.4, 3)

    def test_it_never_reads_what_was_heard_before_it_was_switched_on(self):
        self.microphone.keep("the word", 14)  # always listening keeps the same microphone
        self.pass_time(10, 0.5)
        self.talk.apply(True, False, 30)
        self.pass_time(3, 0.1)
        taken = self.talk.snapshot()
        self.assertEqual(taken.seconds, 3)
        self.assertLess(np.abs(taken.tracks[ME]).max(), 0.2)

    def test_a_request_takes_the_talk_before_it_began(self):
        self.talk.apply(True, False, 30)
        self.pass_time(20, 0.1)
        self.pass_time(3, 0.5)  # "Phantom, check ..."
        taken = self.talk.snapshot(until=self.now - 3)
        self.assertLess(np.abs(taken.tracks[ME]).max(), 0.2)

    def test_a_shorter_piece_is_the_end_and_the_rest_is_gone(self):
        self.talk.apply(True, False, 60)
        self.pass_time(30, 0.1)
        self.pass_time(30, 0.3)
        taken = self.talk.snapshot()
        whole = taken.tracks[ME]
        self.assertAlmostEqual(taken.last(30).tracks[ME].min(), 0.3, 3)
        self.assertEqual(whole[:30 * RATE].max(), 0)
        self.assertEqual(taken.last(500).seconds, 30)

    # ---- what is forgotten ----

    def test_pause_forgets_everything_at_once(self):
        self.talk.apply(True, False, 30)
        self.pass_time(20, 0.5, 0.5)
        taken = self.talk.snapshot()
        self.talk.apply(True, True, 30)
        self.assertEqual((self.talk.state, self.left(), self.pc.on, self.microphone.memory.seconds), (PAUSED, 0, False, 2))
        self.assertTrue(taken.dropped.is_set())
        self.assertEqual(np.abs(taken.tracks[ME]).max(), 0)
        self.assertIsNone(self.talk.snapshot())
        self.talk.apply(True, False, 30)
        self.assertEqual(self.talk.snapshot().seconds, 0)

    def test_lock_and_sleep_forget_and_it_goes_on_by_itself(self):
        self.talk.apply(True, False, 30)
        self.pass_time(20, 0.5, 0.5)
        self.talk.hold("asleep", True)
        self.talk.hold("locked", True)
        self.assertEqual((self.talk.state, self.left(), self.pc.on), (HELD, 0, False))
        self.talk.hold("asleep", False)
        self.assertEqual(self.talk.state, HELD)  # still locked
        self.pass_time(10, 0.5)
        self.talk.hold("locked", False)
        self.assertEqual((self.talk.state, self.talk.snapshot().seconds), (KEEPING, 0))
        self.assertEqual(self.changes, [KEEPING, HELD, KEEPING])

    def test_paused_stays_paused_after_a_lock(self):
        self.talk.apply(True, True, 30)
        self.talk.hold("locked", True)
        self.talk.hold("locked", False)
        self.assertEqual((self.talk.state, self.pc.on), (PAUSED, False))

    def test_quit_forgets(self):
        self.talk.apply(True, False, 30)
        self.pass_time(20, 0.5, 0.5)
        self.talk.close()
        self.assertEqual((self.left(), self.pc.on), (0, False))

    def test_the_own_voice_and_requests_are_left_out(self):
        self.talk.apply(True, False, 30)
        self.pass_time(10, 0.1, 0.1)
        self.talk.leave_out(True)
        self.pass_time(5, 0.5, 0.5)  # Voice Hub speaks, and the microphone hears it too
        self.talk.leave_out(False)
        self.pass_time(5, 0.1, 0.1)
        self.talk.leave_out(True, only_microphone=True)
        self.pass_time(4, 0.6, 0.2)  # the owner dictates while the others go on
        self.talk.leave_out(False, only_microphone=True)
        self.pass_time(2, 0.1, 0.1)
        taken = self.talk.snapshot()
        self.assertLess(taken.tracks[ME].max(), 0.2)
        self.assertAlmostEqual(taken.tracks[OTHERS].max(), 0.2, 3)

    # ---- the text ----

    def test_both_sides_come_in_the_order_they_spoke(self):
        self.talk.apply(True, False, 30)
        self.pass_time(4, 0, 0.3)
        self.pass_time(3)
        self.pass_time(3, 0.3)
        self.pass_time(5)
        self.pass_time(2, 0, 0.3)
        self.pass_time(3)
        self.texts = ["Shall we ship on Thursday?", "أيوه، الخميس", "Good."]
        self.assertEqual(self.talk.write_down(self.talk.snapshot()),
                         "[0:00] Others: Shall we ship on Thursday?\n[0:06] Me: أيوه، الخميس\n[0:14] Others: Good.")
        self.assertFalse(self.talk.writing)

    def test_silence_is_no_text_and_asks_no_model(self):
        self.talk.apply(True, False, 30)
        self.pass_time(30)
        self.assertEqual((self.talk.write_down(self.talk.snapshot()), self.read), ("", []))

    def test_a_piece_without_words_is_passed_over(self):
        self.talk.apply(True, False, 30)
        self.pass_time(10, 0.3)
        with patch.object(self.talk, "_read", side_effect=cohere.Refused("no")):
            self.assertEqual(self.talk.write_down(self.talk.snapshot()), "")

    def test_it_can_be_stopped_and_a_pause_stops_it_too(self):
        for stop in (self.talk.cancel, lambda: self.talk.apply(True, True, 30)):
            self.talk.apply(True, False, 30)
            self.pass_time(10, 0.3)
            with patch.object(self.talk, "_read", side_effect=lambda _sound: stop() and "" or "secret"), self.assertRaises(Cancelled):
                self.talk.write_down(self.talk.snapshot())
            self.assertFalse(self.talk.writing)

    def test_the_log_never_has_what_was_said(self):
        self.talk.apply(True, False, 30)
        self.pass_time(10, 0.3)
        self.texts = ["the secret plan"]
        with self.assertLogs(level=logging.DEBUG) as said:
            self.talk.write_down(self.talk.snapshot())
        self.assertNotIn("secret", "".join(said.output))

    def test_the_sound_is_gone_after_the_text_was_made(self):
        self.talk.apply(True, False, 30)
        self.pass_time(10, 0.3)
        taken = self.talk.snapshot()
        self.talk.write_down(taken)
        self.assertEqual(taken.tracks[ME].max(), 0)

    def test_what_is_missing_is_said(self):
        self.talk.apply(True, False, 30)
        self.assertEqual(self.talk.problem, "")
        self.pc.problem = "there is no speaker or headphone"
        self.assertIn("no speaker", self.talk.problem)
        self.pc.problem, self.microphone.available = "", False
        self.assertIn("No microphone", self.talk.problem)


class PiecesTest(unittest.TestCase):
    def test_short_pauses_do_not_cut_and_no_piece_is_too_long(self):
        second = RATE
        pieces = joined([(1 * second, 3 * second), (int(3.5 * second), 5 * second), (9 * second, 12 * second)], 13 * second)
        self.assertEqual(len(pieces), 2)
        self.assertLess(pieces[0][0], second)
        long = joined([(at * second, at * second + second * 9 // 10) for at in range(60)], 60 * second)
        self.assertTrue(all(end - begin < 26 * second for begin, end in long))

    def test_what_the_loudspeaker_said_is_not_said_twice(self):
        said = [(0, 5 * RATE, OTHERS, "We move the release to Thursday then."), (RATE // 2, 5 * RATE, ME, "we move the release to thursday"),
                (6 * RATE, 8 * RATE, ME, "Fine, Thursday it is."), (20 * RATE, 24 * RATE, ME, "We move the release to Thursday then.")]
        self.assertEqual([(who, begin // RATE) for begin, _end, who, _text in without_echo(said)], [(OTHERS, 0), (ME, 6), (ME, 20)])

    def test_a_loudspeaker_is_noticed_and_headphones_are_not(self):
        rng = np.random.default_rng(3)

        def talk(seed):  # noise whose loudness goes up and down like syllables
            loud = np.repeat(np.random.default_rng(seed).random(20 * 5), RATE // 5)
            return (loud * rng.normal(0, 0.1, len(loud))).astype(np.float32)
        others, owner, quiet = talk(1), talk(2), rng.normal(0, 0.002, 20 * RATE).astype(np.float32)
        theirs = [(0, 12 * RATE)]
        echo = np.roll(others, RATE // 10) * 0.2
        self.assertTrue(talk_memory.hears_loudspeaker(echo + quiet, others, theirs))
        self.assertFalse(talk_memory.hears_loudspeaker(owner, others, theirs))  # both talk at once
        self.assertFalse(talk_memory.hears_loudspeaker(quiet, others, theirs))
        self.assertFalse(talk_memory.hears_loudspeaker(owner, others, []))

    def test_the_owner_is_cut_free_from_the_echo(self):
        alone, together = talk_memory.cut_at([(0, 20 * RATE)], [(2 * RATE, 5 * RATE), (12 * RATE, 14 * RATE)])
        self.assertEqual([len(alone), len(together)], [3, 2])
        self.assertEqual(alone[0][0], 0)
        self.assertGreater(alone[1][0], 5 * RATE)
        self.assertEqual(alone[-1][1], 20 * RATE)
        self.assertEqual(talk_memory.cut_at([(6 * RATE, 9 * RATE)], [(1 * RATE, 3 * RATE)]), [[(6 * RATE, 9 * RATE)], []])

    def test_the_time_is_in_minutes(self):
        self.assertEqual(as_lines([(75 * RATE, 80 * RATE, ME, "Yes")]), "[1:15] Me: Yes")

    def test_a_dropped_copy_is_empty(self):
        taken = Snapshot({ME: np.ones(10), OTHERS: np.ones(10)}, 1)
        taken.drop()
        self.assertEqual(sum(sound.sum() for sound in taken.tracks.values()), 0)


class OutputsTest(unittest.TestCase):
    names = {"fx": "Speakers (FxSound Audio Enhancer)", "head": "Headphones (Realtek(R) Audio)", "speak": "Speakers (Realtek(R) Audio)"}

    def test_which_outputs_have_everything_once(self):
        self.assertEqual(outputs_to_hear(self.names, "speak", "speak", []), ["speak"])
        self.assertEqual(outputs_to_hear(self.names, "speak", "head", []), ["speak", "head"])
        self.assertEqual(outputs_to_hear(self.names, "fx", "head", ["head"]), ["head"])  # it plays on to the headphones
        self.assertEqual(outputs_to_hear(self.names, "fx", "fx", ["head"]), ["head"])
        self.assertEqual(outputs_to_hear(self.names, "fx", "head", []), ["fx", "head"])  # it plays nothing now
        self.assertEqual(outputs_to_hear(self.names, "", "", []), [])


if __name__ == "__main__":
    unittest.main()
