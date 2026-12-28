"""Always listening, without a microphone and without a model: when a request starts and ends, and what is forgotten."""
import logging
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import always_listening
from always_listening import KEEP_SECONDS, LISTENING, OFF, PAUSED, PROBLEM, RATE, AlwaysListening, even, resampled
from calling import Call
import strictness


class Voices:
    """Speech is whatever is not silence. It ends after PAUSE_SECONDS of silence, like the real one."""
    size = 512

    def __init__(self):
        self.reset()

    def reset(self):
        self.quiet = 99

    def speaking(self, window):
        self.quiet = 0 if np.abs(window).max() > 0.001 else self.quiet + 1
        return self.quiet * self.size / RATE < always_listening.PAUSE_SECONDS


class Ear:
    """Says the next of `texts` each time it is asked."""

    def __init__(self, *texts):
        self.texts, self.read_sounds, self.closed = list(texts), [], 0

    def ready(self):
        pass

    def read(self, sound):
        self.read_sounds.append(len(sound) / RATE)
        return self.texts.pop(0) if self.texts else ""

    def close(self):
        self.closed += 1


class ListenerTest(unittest.TestCase):
    def make(self, *texts):
        self.ear, self.done, self.states = Ear(*texts), [], []
        self.recording = self.speaking = False
        self.others = []

        def call():
            self.done.append("call")
            self.start = self.listener.said_so_far()
            self.recording = True

        def end(how):
            self.done.append(how)
            self.recording = False
        self.listener = AlwaysListening(Voices, self.ear, on_call=call, on_done=lambda: end("send"), on_nothing=lambda: end("drop"),
                                        on_state=lambda *state: self.states.append(state), recording=lambda: self.recording,
                                        speaking=lambda: self.speaking, others=lambda: self.others)
        self.listener._thread = threading.current_thread()  # on, but this test looks by itself
        self.voices = Voices()

    def hear(self, *parts):
        """(seconds, loudness) of sound, 0.1 s at a time."""
        for seconds, loud in parts:
            for _ in range(round(seconds * 10)):
                self.listener.memory.write(np.full(1600, loud, dtype=np.float32))
                self.listener.look(self.voices)

    def test_the_word_starts_a_request_and_a_silence_sends_it(self):
        self.make("Phantom, what", "Phantom, what time is it?")
        self.hear((2, 0), (3, 0.1), (1.2, 0))
        self.assertEqual(self.done, ["call"])  # it began while the owner still spoke, and the pause is not over
        self.assertGreater(len(self.start) / RATE, 1.6)  # from the beginning of the sentence
        self.hear((0.6, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_short_answer_is_only_heard_after_a_question(self):
        self.make()
        self.listener.name = SimpleNamespace(hear=lambda sound: [], forget=lambda: None)
        answers = []
        self.listener.on_answer = lambda sound: answers.append(len(sound) / RATE)
        self.hear((1, 0), (0.8, 0.1), (1, 0))
        self.assertEqual(answers, [])
        self.listener.wait_for_answer(10)
        self.speaking = True  # the question itself is no answer
        self.hear((2, 0.1))
        self.speaking = False
        self.hear((1.5, 0), (0.8, 0.1), (1, 0))
        self.assertEqual(len(answers), 1)
        self.assertTrue(0.8 < answers[0] < 2.6, answers)
        self.hear((5, 0.1), (1, 0))  # talk, and then it is too late
        self.hear((0.8, 0.1), (1, 0))
        self.assertEqual((len(answers), self.done), (1, []))

    def test_other_talk_starts_nothing_and_is_forgotten(self):
        self.make("I will call you tomorrow", "I will call you tomorrow then")
        self.hear((1, 0), (3, 0.1), (2, 0))
        self.assertEqual((self.done, len(self.ear.read_sounds)), ([], 4))  # three times while it was said, and at the pause
        self.assertIsNone(self.listener._begin)
        self.assertEqual(len(self.listener.said_so_far()), 0)
        self.assertNotIn("tomorrow", repr(vars(self.listener)))

    def test_no_word_that_was_heard_is_logged(self):
        self.make("The secret number is twelve", "Phantom, the secret number", "Phantom, the secret number is twelve")
        with self.assertLogs("always-listening", logging.DEBUG) as found:
            self.hear((1, 0), (2.4, 0.1), (1, 0), (2.4, 0.1), (3, 0))
        self.assertIn("call", self.done)
        self.assertNotIn("secret", " ".join(found.output))

    def test_silence_asks_the_model_nothing(self):
        self.make()
        self.hear((20, 0))
        self.assertEqual(self.ear.read_sounds, [])

    def test_only_the_name_waits_for_the_request(self):
        self.make("Phantom.", "Phantom.", "Phantom, what time is it?")
        self.hear((1, 0), (0.8, 0.1), (4, 0))
        self.assertEqual(self.done, ["call"])
        self.hear((2, 0.1), (2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_only_the_name_and_nothing_after_it_is_dropped(self):
        self.make("Phantom.")
        self.hear((1, 0), (0.8, 0.1), (7, 0))
        self.assertEqual(self.done, ["call", "drop"])

    def test_a_noise_after_the_name_is_not_the_request(self):
        self.make("Phantom.", "Phantom.")  # such as the start tone: it was sent after 1.5 s with only the name in it
        self.hear((1, 0), (0.8, 0.1), (0.5, 0), (0.3, 0.1), (3, 0))
        self.assertEqual(self.done, ["call"])
        self.assertIn((always_listening.REQUEST, always_listening.ONLY_NAME), self.states)
        self.hear((4, 0))
        self.assertEqual(self.done, ["call", "drop"])

    def test_the_name_alone_is_known_after_a_short_pause(self):
        self.make("Phantom.")
        self.hear((1, 0), (0.7, 0.1), (0.3, 0))
        self.assertEqual(self.done, ["call"])

    def test_the_own_voice_and_its_echo_are_not_heard(self):
        self.make("Phantom, hello", "Phantom, hello")
        self.speaking = True
        self.hear((3, 0.1))
        self.speaking = False
        self.hear((0.5, 0.1), (2, 0))
        self.assertEqual((self.done, self.ear.read_sounds), ([], []))

    def test_a_recording_with_the_talk_button_is_left_alone(self):
        self.make("Phantom, hello", "Phantom, hello")
        self.recording = True
        self.hear((5, 0.1), (3, 0))
        self.assertEqual((self.done, self.ear.read_sounds), ([], []))

    def test_it_pauses_while_another_program_uses_the_microphone(self):
        self.make("Phantom, hello", "Phantom, hello")
        self.others = ["Zoom"]
        self.hear((1, 0), (3, 0.1), (1, 0))
        self.assertEqual((self.done, self.ear.read_sounds, self.listener.state), ([], [], PAUSED))
        self.assertIn("Zoom", self.listener.why)
        self.others = []
        self.hear((5, 0))
        self.assertEqual(self.listener.state, LISTENING)
        self.hear((3, 0.1), (3, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_during_calls_too_when_the_owner_wants_that(self):
        self.make("Phantom, hello", "Phantom, hello")
        self.others, self.listener.in_calls = ["Zoom"], True
        self.hear((1, 0), (3, 0.1), (3, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_somebody_nearer_is_a_new_beginning_in_the_middle_of_a_video(self):
        self.make("and then he said", "Phantom, what time", "Phantom, what time is it?")
        self.hear((1, 0), (6, 0.02), (2.5, 0.2))
        self.assertEqual(self.done, ["call"])
        self.assertLess(len(self.start) / RATE, 3.5)  # the owner's sentence, not the video before it
        self.hear((3, 0.02))  # the video goes on: that does not keep the request open
        self.assertEqual(self.done, ["call", "send"])

    def test_the_owner_ends_the_request_and_it_listens_again(self):
        self.make("Phantom, hello", "", "Phantom, again")
        self.hear((1, 0), (2, 0.1))
        self.recording = False  # Escape, or the talk button
        self.hear((3, 0), (2.4, 0.1), (1, 0))
        self.assertEqual(self.done, ["call", "call"])

    def test_a_request_that_did_not_start_is_given_up(self):
        self.make("Phantom, hello")
        self.listener._on_call = lambda: self.done.append("asked")
        self.hear((1, 0), (2, 0.1))
        self.assertTrue(self.listener.wanted)
        self.hear((5, 0))
        self.assertEqual((self.done, self.listener.wanted), (["asked"], False))

    def test_never_more_than_a_few_seconds_in_memory(self):
        self.make()
        self.hear((40, 0.1))
        self.listener.memory.resize(120)  # something else needs more of the microphone: the listener still does not
        self.hear((40, 0.1))
        self.assertLessEqual(len(self.listener._since(0)[0]), KEEP_SECONDS * RATE)

    def test_off_forgets_everything_at_once_and_hears_nothing(self):
        self.make("I am not talking to you")
        self.hear((1, 0), (1, 0.1))
        self.listener.stop()
        self.assertEqual((self.listener.state, len(self.listener._since(0)[0])), (OFF, 0))


class Name:
    """A taught word: sound at 0.3 is the word, everything else is not."""

    def __init__(self):
        self.rest, self.forgot, self.sure = np.zeros(0), 0, 5.0

    def hear(self, sound):
        self.rest = np.concatenate([self.rest, sound])
        sure = []
        while len(self.rest) >= 1280:
            sure.append(self.sure if self.rest[:1280].max() > 0.29 else -8.0)
            self.rest = self.rest[1280:]
        return sure

    def forget(self):
        self.rest, self.forgot = np.zeros(0), self.forgot + 1


class SoundOfTheWordTest(ListenerTest):
    """The word was taught: nothing is read, before the word or after it."""

    def taught(self):
        self.make()
        self.listener.name = Name()

    def test_the_word_starts_a_request_at_once_and_nothing_is_read(self):
        self.taught()
        self.hear((1, 0), (0.5, 0.1), (0.2, 0.3))
        self.assertEqual(self.done, ["call"])
        self.hear((2, 0.1), (1.2, 0))
        self.assertEqual(self.done, ["call"])
        self.hear((0.6, 0))
        self.assertEqual((self.done, self.ear.read_sounds), (["call", "send"], []))

    def test_other_talk_starts_nothing(self):
        self.taught()
        self.hear((1, 0), (6, 0.1), (2, 0), (3, 0.1), (1, 0))
        self.assertEqual((self.done, self.ear.read_sounds), ([], []))

    def test_only_the_word_and_a_start_tone_wait_for_the_request(self):
        self.taught()
        self.hear((1, 0), (0.4, 0.1), (0.2, 0.3), (0.3, 0), (0.12, 0.1), (3, 0))
        self.assertEqual(self.done, ["call"])
        self.assertIn((always_listening.REQUEST, always_listening.ONLY_NAME), self.states)
        self.hear((4, 0))
        self.assertEqual(self.done, ["call", "drop"])

    def test_a_request_with_the_word_at_its_end_is_sent(self):
        self.taught()
        self.hear((1, 0), (2.2, 0.1), (0.2, 0.3), (2, 0))
        self.assertEqual(self.done, ["call", "send"])
        self.assertGreater(len(self.start) / RATE, 2.2)

    def test_the_own_voice_and_a_teaching_are_not_heard(self):
        self.taught()
        self.speaking = True
        self.hear((1, 0.3))
        self.speaking, self.listener.held = False, True
        self.hear((2, 0.3), (1, 0))
        self.assertEqual(self.done, [])

    def noted(self, alike):
        """What the owner's list is told. The word begins 0.5 s after the talk."""
        self.taught()
        notes = []
        self.listener.on_heard = notes.append
        self.listener.voice = None if alike is None else SimpleNamespace(ready=lambda: None, like=lambda _sound: alike)
        self.hear((3, 0), (0.5, 0.1), (0.2, 0.3), (1, 0))
        return notes

    def test_each_start_is_noted_with_the_word_itself(self):
        note, = self.noted(0.5)
        self.assertEqual((note["starts"], note["sure"], note["alike"], note["over"]), (True, 5.0, 0.5, False))
        self.assertLessEqual(len(note["sound"]) / RATE, always_listening.CLIP_SECONDS)
        self.assertGreater(note["sound"].max(), 0.29)  # the word is in it
        self.assertEqual(self.done, ["call"])

    def test_of_other_people_no_sound_is_noted(self):
        note, = self.noted(0.1)
        self.assertEqual((note["starts"], note["alike"], len(note["sound"]), self.done), (False, 0.1, 0, []))
        note, = self.noted(None)  # it is not known whose voice it is
        self.assertEqual((note["starts"], note["alike"], len(note["sound"])), (True, None, 0))

    def test_a_stricter_level_starts_less_and_the_owner_can_see_what_it_missed(self):
        for sure, alike, number, done, why in ((2.2, 0.5, 4, ["call"], [""]), (2.2, 0.5, 11, [], ["sound"]), (5.0, 0.3, 4, ["call"], [""]),
                                               (5.0, 0.3, 9, [], ["voice"]), (1.2, 0.5, 4, [], [])):
            self.taught()
            notes = []
            self.listener.name.sure, self.listener.on_heard, self.listener.strictness = sure, notes.append, strictness.level(number)
            self.listener.voice = SimpleNamespace(ready=lambda: None, like=lambda _sound, alike=alike: alike)
            self.hear((3, 0), (0.5, 0.1), (0.3, 0.3), (0.6, 0.1), (1, 0))
            self.assertEqual((self.done, [note["why"] for note in notes]), (done, why), (sure, alike, number))
            self.assertTrue(all(len(note["sound"]) and note["sound"].max() > 0.29 for note in notes))  # it may well be the owner

    def test_the_highest_moment_is_noted_and_costs_the_request_nothing(self):
        self.taught()
        peaks, rising, hear = [], iter((2.0, 2.4, 6.5, 6.8)), self.listener.name.hear
        self.listener.on_peak = peaks.append
        self.listener.name.hear = lambda sound: [next(rising, 1.0) if each > 0 else each for each in hear(sound)]
        self.listener.strictness = strictness.level(4)
        self.hear((3, 0), (0.5, 0.1), (0.4, 0.3), (1, 0.1))
        self.assertEqual((self.done, peaks), (["call"], [6.8]))
        self.assertGreater(self.listener.name.forgot, 0)  # the word is not heard twice
        self.hear((2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_request_that_is_cancelled_at_once_is_not_started_again_by_the_same_word(self):
        self.taught()
        self.hear((3, 0), (0.5, 0.1), (0.1, 0.3))
        self.hear((0.1, 0.3))
        if not self.done:
            self.hear((0.1, 0.3))
        self.recording, before = False, self.listener.name.forgot
        self.hear((0.1, 0))
        self.assertEqual((self.done, self.listener.name.forgot), (["call"], before + 1))

    def test_a_helper_that_fails_after_the_word_costs_no_request(self):
        self.taught()
        self.hear((3, 0), (0.5, 0.1), (0.2, 0.3))
        self.listener.name.hear = lambda _sound: 1 / 0
        with self.assertLogs("always-listening", "ERROR"):
            self.hear((1, 0.1), (2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_list_that_fails_costs_no_request(self):
        self.taught()
        self.listener.on_heard = lambda _heard: 1 / 0
        with self.assertLogs("always-listening", "ERROR"):
            self.hear((1, 0), (0.5, 0.1), (0.2, 0.3), (1, 0))
        self.assertEqual(self.done, ["call"])

    def answered(self, somebody):
        """"Yes?" sounds after the word, and comes back to the microphone. `somebody`: the owner spoke at the same time."""
        self.taught()
        cue = self.listener.cue = SimpleNamespace(sounding=False, somebody_spoke=False, asked=0)

        def taken_out(sound, _end, _memory):
            cue.asked += 1
            cue.somebody_spoke = somebody
            return np.minimum(sound, 0.31)
        cue.taken_out = taken_out

        def call():
            self.done.append("call")
            cue.sounding = True
        self.listener._on_call = call
        self.hear((1, 0), (0.4, 0.1), (0.2, 0.3), (0.2, 0), (0.5, 0.9))
        self.assertEqual((self.done, cue.asked), (["call"], 0))  # nothing is worked out while it sounds
        self.recording, cue.sounding = True, False  # the recording begins when the cue is over
        self.assertLess(self.listener.said_so_far().max(), 0.32)

    def test_the_cue_is_not_taken_for_the_request(self):
        self.answered(False)
        self.hear((4, 0))
        self.assertEqual(self.done, ["call"])  # a silence of 1.5 s would have sent "Yes?"
        self.hear((1, 0.1), (2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_word_that_was_read_in_the_middle_of_a_sentence_is_read_again_at_its_end(self):
        self.make("Phantom, open", "Phantom, open the calendar.")  # untaught
        self.listener.cue = SimpleNamespace(sounding=False, somebody_spoke=False, taken_out=lambda sound, _end, _memory: sound)

        def call():
            self.done.append("call")
            self.listener.cue.sounding = True
        self.listener._on_call = call
        self.hear((1, 0), (1.4, 0.1))
        self.recording, self.listener.cue.sounding = True, False
        self.hear((1, 0.1), (2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_nothing_after_the_cue_is_dropped(self):
        self.answered(False)
        self.hear((7, 0))
        self.assertEqual(self.done, ["call", "drop"])

    def test_a_short_request_over_the_cue_is_sent(self):
        self.answered(True)  # "Phantom, stop."
        self.hear((2, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_soft_owner_is_heard_after_a_loud_cue(self):
        self.answered(False)
        self.hear((1, 0), (3, 0.05), (1, 0))
        self.assertEqual(self.done, ["call"])
        self.hear((1, 0))
        self.assertEqual(self.done, ["call", "send"])

    def over_the_voice(self, somebody):
        """Voice Hub speaks. In the microphone it is louder than the owner, and `Own` takes it out."""
        class Own:
            somebody_spoke, told = somebody, ""

            def __init__(self, _played):
                pass

            def clean(self, heard, _first, _microphone):
                whole = heard[:len(heard) // 256 * 256]
                return np.where(whole > 0.45, whole - 0.5, whole).astype(np.float32)
        self.taught()
        self.listener.pc = SimpleNamespace(on=True, memories=[])
        self.enterContext(patch.object(always_listening, "OwnVoice", Own))
        self.speaking = True

    def test_the_word_is_heard_while_voice_hub_speaks(self):
        self.over_the_voice(True)
        self.hear((1, 0), (3, 0.5), (0.4, 0.6), (0.1, 0.8), (0.1, 0.8))
        self.assertEqual(self.done, ["call"])
        self.assertLess(len(self.start) / RATE, 1.2)  # from the word on, not what Voice Hub said before it
        self.assertLess(float(self.start[:-256].max()), 0.31)  # and without its voice, up to the last whole block
        self.speaking = False  # the app stopped the voice at once
        self.hear((0.5, 0), (2, 0.1), (1, 0))
        self.assertEqual(self.done, ["call"])
        self.hear((1, 0))
        self.assertEqual(self.done, ["call", "send"])

    def test_a_word_of_the_own_voice_starts_nothing(self):
        self.over_the_voice(False)
        self.hear((1, 0), (3, 0.5), (0.3, 0.8), (1, 0.5))
        self.speaking = False
        self.hear((0.5, 0.5), (3, 0))
        self.assertEqual(self.done, [])

    def test_after_the_reply_it_listens_as_always(self):
        self.over_the_voice(True)
        self.hear((1, 0), (3, 0.6))  # what is left of the voice sounds like talk
        self.speaking = False
        self.hear((1, 0), (0.4, 0.1), (0.2, 0.3), (0.3, 0))
        self.assertEqual(self.done, ["call"])
        self.assertLess(len(self.start) / RATE, 1.9)
        self.assertEqual(self.listener._words, False)  # only the name: nothing of the reply counts as words before it

    def test_a_trial_tells_about_each_try_and_starts_nothing(self):
        self.taught()
        told = []
        self.listener.trial = told.append
        self.hear((1, 0), (0.4, 0.1), (0.2, 0.3), (2, 0), (0.8, 0.1), (2, 0))
        self.assertEqual(([each["what"] for each in told], self.done), (["heard", "missed"], []))
        self.assertLess(told[0]["seconds"], 0.2)
        self.assertEqual((told[0]["sure"], told[1]["sure"]), (5.0, -8.0))

    def known_voice(self, *alike):
        """The next answers of the voice print. The last one stays."""
        answers, self.compared = list(alike), []

        def like(sound):
            self.compared.append(sound)
            return answers.pop(0) if len(answers) > 1 else answers[0]
        self.taught()
        self.listener.voice = SimpleNamespace(like=like, ready=lambda: None)

    def test_the_word_in_another_voice_is_ignored_and_nobody_notices(self):
        self.known_voice(0.1)
        states = len(self.states)
        with self.assertLogs("always-listening", logging.INFO) as told:
            self.hear((1, 0), (0.4, 0.1), (0.4, 0.3), (3, 0.1), (2, 0))
        self.assertEqual(self.done, [])
        self.assertLessEqual({state for state, _why in self.states[states:]}, {LISTENING})
        self.assertEqual(sum("ignored" in line for line in told.output), 1)  # once for each word

    def test_the_owner_is_known_by_the_sound_up_to_the_end_of_the_word(self):
        self.known_voice(0.5)
        self.hear((1, 0), (0.6, 0.1), (0.2, 0.3), (0.1, 0.05))
        self.assertEqual(self.done, ["call"])
        self.assertAlmostEqual(len(self.compared[0]) / RATE, 1.0, places=1)
        self.assertGreater(float(self.compared[0][-100:].min()), 0.29)

    def test_a_word_that_is_only_clear_a_moment_later_still_counts(self):
        self.known_voice(0.2, 0.4)
        self.hear((1, 0), (0.6, 0.1), (0.3, 0.3))
        self.assertEqual(self.done, ["call"])

    def test_everybody_counts_when_the_owner_wants_that_or_the_voice_cannot_be_compared(self):
        self.known_voice(0.1)
        self.listener.only_owner = False
        self.hear((1, 0), (0.6, 0.1), (0.2, 0.3))
        self.assertEqual((self.done, self.compared), (["call"], []))
        self.known_voice(0.1)
        self.listener.voice.like = lambda _sound: 1 / 0
        with self.assertLogs("always-listening", logging.ERROR):
            self.hear((1, 0), (0.6, 0.1), (0.2, 0.3))
        self.assertEqual(self.done, ["call"])

    def test_a_trial_says_that_it_was_another_voice(self):
        self.known_voice(0.1)
        told = []
        self.listener.trial = told.append
        self.hear((1, 0), (0.4, 0.1), (0.2, 0.3), (2, 0), (0.8, 0.1), (2, 0))
        self.assertEqual([each["what"] for each in told], ["stranger", "missed"])

    def test_a_trial_of_the_untaught_way_shows_what_was_understood(self):
        self.make("Bantam.", "Phantom.")
        told = []
        self.listener.trial = told.append
        self.hear((1, 0), (0.6, 0.1), (2, 0), (0.6, 0.1), (2, 0))
        self.assertEqual([(each["what"], each["text"]) for each in told], [("missed", "Bantam."), ("heard", "Phantom.")])
        self.assertEqual(self.done, [])


for inherited in [name for name in dir(ListenerTest) if name.startswith("test_")]:
    if inherited not in vars(SoundOfTheWordTest):
        setattr(SoundOfTheWordTest, inherited, None)  # they are about the untaught way


class ThreadTest(unittest.TestCase):
    def test_on_and_off_and_a_model_that_is_missing(self):
        states, told = [], threading.Event()

        def tell(state, why):
            states.append((state, why))
            if state in (PROBLEM, PAUSED):
                told.set()
        ear = always_listening.Ear(always_listening.Path("nowhere.gguf"))
        listener = AlwaysListening(Voices, ear, on_call=self.fail, on_done=self.fail, on_nothing=self.fail, on_state=tell,
                                   recording=lambda: False, speaking=lambda: False, others=list)
        with self.assertLogs("always-listening", logging.ERROR):
            listener.start()
            self.assertTrue(told.wait(5))
        thread = listener._last
        listener.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIn("not installed", states[1][1])
        self.assertEqual(states[-1], (OFF, ""))


class SoundTest(unittest.TestCase):
    def test_a_quiet_voice_becomes_an_ordinary_one(self):
        self.assertAlmostEqual(float(np.abs(even(np.full(100, 0.02, dtype=np.float32))).max()), 0.5, places=3)
        self.assertEqual(float(np.abs(even(np.zeros(100, dtype=np.float32))).max()), 0)
        self.assertLess(float(np.abs(even(np.full(100, 0.0001, dtype=np.float32))).max()), 0.01)  # noise stays noise

    def test_the_sound_of_a_voice_model_keeps_its_length_and_pitch(self):
        tone = np.sin(2 * np.pi * 440 * np.arange(24000) / 24000)
        made = resampled(tone, 24000)
        self.assertEqual((len(made), int(np.argmax(np.abs(np.fft.rfft(made))))), (16000, 440))


if __name__ == "__main__":
    unittest.main()
