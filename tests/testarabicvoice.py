"""Arabic text to speech: which texts are Arabic, and the switch that gives them to an Arabic voice."""
from __future__ import annotations

import queue
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import speaker
import tinyvoca
import voice_models
from arabic_numbers import spell_numbers, words
from settings import DEFAULTS
from speaker import SUPERTONIC, SUPERTONIC_VOICES, Speaker, is_arabic, reads_arabic, split_sentences, split_voice

ARABIC = SUPERTONIC + "Voice 1 (male)"
MICHAEL = "Kokoro: Michael (American, male)"


class WhichTextTest(unittest.TestCase):
    def test_arabic_with_english_words_is_arabic(self) -> None:
        for text in ("صباح الخير", "الـ meeting بتاع الـ team بكرة على Zoom", "عايز أعمل deploy للـ server النهارده"):
            self.assertTrue(is_arabic(text), text)

    def test_english_with_an_arabic_name_is_not(self) -> None:
        for text in ("", "123 ...", "Hello there", "The word أهلا means hello and it is used every day in Cairo"):
            self.assertFalse(is_arabic(text), text)

    def test_voices_that_read_arabic(self) -> None:
        for voice in (ARABIC, "Groq (Arabic): Fahad (male)", "Windows: Hoda (ar-EG)"):
            self.assertTrue(reads_arabic(voice), voice)
        for voice in (MICHAEL, "Groq (English): Austin (male)", "Windows: David (en-US)"):
            self.assertFalse(reads_arabic(voice), voice)

    def test_the_arabic_question_mark_ends_a_sentence(self) -> None:
        self.assertEqual(split_sentences("إزيك؟ أنا تمام."), ["إزيك؟", "أنا تمام."])


class NumbersTest(unittest.TestCase):
    def test_numbers_in_words(self) -> None:
        for number, said in ((0, "صفر"), (7, "سبعة"), (21, "واحد وعشرين"), (100, "مية"), (115, "مية وخمستاشر"),
                             (2500, "ألفين وخمسمية"), (3000, "تلات آلاف"), (11000, "حداشر ألف"),
                             (2026, "ألفين وستة وعشرين"), (1_000_000, "مليون"), (5_300_000, "خمس مليون وتلتمية ألف")):
            self.assertEqual(words(number), said)

    def test_numbers_in_a_text(self) -> None:
        for text, said in (("الساعة 3:30", "الساعة تلاتة ونص"), ("الساعة 12:45", "الساعة واحد إلا ربع"),
                           ("الساعة 10:05", "الساعة عشرة وخمسة دقيقة"), ("٢٥٠٠ جنيه", "ألفين وخمسمية جنيه"),
                           ("1,250 جنيه.", "ألف وميتين وخمسين جنيه."), ("زيادة 20%", "زيادة عشرين في المية"),
                           ("رقم 0100", "رقم صفر واحد صفر صفر"), ("2.5 كيلو", "اتنين فاصلة خمسة كيلو"),
                           ("عندي iPhone 5", "عندي iPhone five"), ("يوم 21 مارس.", "يوم واحد وعشرين مارس."),
                           ("مفيش أرقام", "مفيش أرقام")):
            self.assertEqual(spell_numbers(text), said)


class SwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.made: queue.Queue = queue.Queue()

        def make(_speaker, sentence, voice, speed):
            self.made.put(voice)
            _speaker.last_voice = voice
            return np.zeros(100, dtype=np.float32), 24000
        self.enterContext(patch.object(speaker, "installed", return_value=True))
        self.enterContext(patch.object(speaker, "voice_names", return_value=[MICHAEL, ARABIC]))
        self.enterContext(patch.object(Speaker, "_make_one", autospec=True, side_effect=make))
        self.enterContext(patch.object(Speaker, "_play", autospec=True))  # nothing is played
        self.voice = Speaker()
        self.voice.voice = MICHAEL
        self.addCleanup(self.voice.close)

    def reads(self, text: str, **how) -> str:
        self.voice.say(text, **how)
        return self.made.get(timeout=3)

    def test_it_is_off_by_default(self) -> None:
        self.assertFalse(DEFAULTS["arabic_auto"])
        self.assertEqual(self.reads("صباح الخير"), MICHAEL)

    def test_on_gives_arabic_text_to_the_arabic_voice_and_leaves_the_rest(self) -> None:
        self.voice.arabic_voice = ARABIC
        self.assertEqual(self.reads("صباح الخير"), ARABIC)
        self.assertEqual(self.reads("Good morning"), MICHAEL)
        self.assertEqual(self.voice.voice, MICHAEL)

    def test_an_arabic_voice_that_was_asked_for_stays(self) -> None:
        self.voice.arabic_voice = ARABIC
        self.assertEqual(self.reads("صباح الخير", voice="Groq (Arabic): Fahad (male)"), "Groq (Arabic): Fahad (male)")

    def test_a_voice_that_is_not_here_changes_nothing(self) -> None:
        self.voice.arabic_voice = ARABIC
        with patch.object(speaker, "installed", side_effect=lambda voice: voice != ARABIC):
            self.assertEqual(self.reads("صباح الخير"), MICHAEL)

    def test_sound_files_follow_the_switch_too(self) -> None:
        self.voice.arabic_voice = ARABIC
        self.voice.render("صباح الخير", MICHAEL)
        self.assertEqual(self.made.get(timeout=3), ARABIC)


class TinyVocaTest(unittest.TestCase):
    """The Egyptian voice reads the Arabic text, the chosen voice the rest, and Supertonic whatever the Egyptian one cannot."""

    def setUp(self) -> None:
        self.model = next(model for model in voice_models.VOICE_MODELS if model.arabic)
        self.voice = self.model.prefix + "Voice 1 (female)"
        self.helpers: list = []
        self.says = lambda text: [np.full(24000, 0.1, dtype=np.float32)]
        self.enterContext(patch.object(voice_models.VoiceModel, "available", lambda _self: True))
        self.enterContext(patch.object(voice_models.VoiceModel, "start", lambda _self: self.start()))
        self.enterContext(patch.object(speaker, "supertonic_available", return_value=True))
        self.enterContext(patch.object(speaker, "kokoro_available", return_value=True))
        with patch("speaker.threading.Thread"):
            self.speaker = Speaker(MagicMock())
        self.speaker.voice, self.speaker.arabic_voice, self.speaker.fallback = MICHAEL, self.voice, False
        self.speaker._kokoro = MagicMock()
        sound = SimpleNamespace(samples=[0.1] * 24000, sample_rate=24000)
        self.speaker._kokoro.generate.return_value = sound
        self.supertonic = self.speaker._supertonic = MagicMock()
        self.supertonic.generate.return_value = sound
        # The real loading would find the model of this PC.
        self.enterContext(patch.object(Speaker, "_load_supertonic", lambda _self: self.supertonic))

    def start(self):
        helper = SimpleNamespace(running=True, texts=[])

        def stream(text, _voice, _speed):
            helper.texts.append(text)
            yield from self.says(text)
        helper.stream, helper.close = stream, lambda: setattr(helper, "running", False)
        self.helpers.append(helper)
        return helper

    def read(self, text: str, reply=None) -> str:
        speech = speaker._Speech(split_sentences(text), MICHAEL, 1.0)
        speech.reply = reply
        self.speaker._make_speech(speech)
        self.assertFalse(speech.synthesis_failed)
        return self.speaker.last_voice

    def fail(self, error: Exception):
        def says(_text):
            raise error
            yield
        self.says = says

    def test_arabic_goes_to_it_and_everything_else_to_the_chosen_voice(self) -> None:
        self.assertEqual(self.read("بكرة عندي meeting مع الـ team."), self.voice)
        self.assertEqual(self.read("Good morning."), MICHAEL)
        self.assertEqual(self.read("صباح الخير."), self.voice)
        self.assertEqual(len(self.helpers), 1)  # it stayed loaded in between

    def test_a_reply_in_pieces_changes_voice_with_the_language(self) -> None:
        reply = SimpleNamespace(voice="")
        read = [self.read(text, reply) for text in ("Here it is.", "صباح الخير.", "That was all.", "شكرا.")]
        self.assertEqual(read, [MICHAEL, self.voice, MICHAEL, self.voice])

    def test_when_its_program_stops_or_hangs_supertonic_reads_and_the_log_says_so(self) -> None:
        for error in (OSError("the program stopped"), TimeoutError("no answer")):
            self.speaker._resting.clear()
            self.helpers.clear()
            self.fail(error)
            with self.assertLogs("speaker", "WARNING") as logged:
                self.assertEqual(self.read("صباح الخير."), SUPERTONIC + "Voice 6 (female)")
            self.assertIn(str(error), logged.output[0])
            # It is not asked for every sentence: each would wait for it again.
            self.assertEqual(self.read("مساء الخير."), SUPERTONIC + "Voice 6 (female)")
            self.assertEqual(len(self.helpers), 1)
            self.assertFalse(self.helpers[0].running)

    def test_it_is_asked_again_after_a_while(self) -> None:
        self.fail(OSError("the program stopped"))
        with self.assertLogs("speaker", "WARNING"):
            self.read("صباح الخير.")
        self.says = lambda text: [np.full(24000, 0.1, dtype=np.float32)]
        later = time.monotonic() + speaker.ARABIC_HOLD_SECONDS + 1
        with patch.object(speaker.time, "monotonic", return_value=later):
            self.assertEqual(self.read("صباح الخير."), self.voice)

    def test_one_text_it_cannot_read_goes_to_supertonic_and_the_next_to_it_again(self) -> None:
        self.fail(tinyvoca.CannotSay("one word is too long to speak"))
        with self.assertLogs("speaker", "WARNING"):
            self.assertEqual(self.read("صباح الخير."), SUPERTONIC + "Voice 6 (female)")
        self.says = lambda text: [np.full(24000, 0.1, dtype=np.float32)]
        self.assertEqual(self.read("مساء الخير."), self.voice)
        self.assertEqual(len(self.helpers), 1)

    def test_without_its_files_supertonic_reads(self) -> None:
        with patch.object(voice_models.VoiceModel, "available", lambda _self: False):
            self.assertEqual(self.read("صباح الخير."), SUPERTONIC + "Voice 6 (female)")
        self.assertEqual(self.helpers, [])

    def test_without_supertonic_it_is_tried_every_time(self) -> None:
        self.speaker._resting[self.model.key] = time.monotonic() + 100
        with patch.object(speaker, "supertonic_available", return_value=False):
            self.assertEqual(self.read("صباح الخير."), self.voice)

    def test_it_is_loaded_ahead_only_when_it_is_the_voice_for_arabic_text(self) -> None:
        def at_once(target, args=(), **_how):
            return SimpleNamespace(start=lambda: target(*args))
        with patch("speaker.threading.Thread", side_effect=at_once):
            for voice, loaded in (("", 0), (ARABIC, 0), (self.voice, 1)):
                self.speaker.arabic_voice = voice
                self.speaker.warm_up()
                self.assertEqual(len(self.helpers), loaded, voice)


class SupertonicTest(unittest.TestCase):
    def test_the_voice_number_the_speed_and_the_language_reach_the_model(self) -> None:
        asked = []

        def generate(text, wanted):
            asked.append((text, wanted.sid, round(wanted.speed, 2), wanted.extra["lang"]))
            return SimpleNamespace(samples=[0.0] * 10, sample_rate=44100)
        voice = Speaker.__new__(Speaker)
        voice.voice, voice.arabic_voice, voice._kokoro = MICHAEL, "", None
        voice._omnivoice = SimpleNamespace(close=lambda: None, running=False)
        voice._supertonic = SimpleNamespace(generate=generate)
        with patch.object(speaker, "supertonic_available", return_value=True):
            for name in list(SUPERTONIC_VOICES)[:2]:
                voice._make_with("صباح الخير", SUPERTONIC + name, 1.2)
            voice._make_with("Good morning.", ARABIC, 1.0)
        self.assertEqual(asked, [("صباح الخير", 5, 1.2, "ar"), ("صباح الخير", 6, 1.2, "ar"), ("Good morning.", 5, 1.0, "en")])

    def test_names(self) -> None:
        self.assertEqual(sorted(SUPERTONIC_VOICES.values()), list(range(10)))
        self.assertEqual(split_voice(ARABIC), ("Supertonic (Arabic)", "Voice 1 (male)"))


if __name__ == "__main__":
    unittest.main()
