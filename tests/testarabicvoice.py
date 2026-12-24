"""Arabic text to speech: which texts are Arabic, and the switch that gives them to an Arabic voice."""
from __future__ import annotations

import queue
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import speaker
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


class SupertonicTest(unittest.TestCase):
    def test_the_voice_number_the_speed_and_the_language_reach_the_model(self) -> None:
        asked = []

        def generate(text, wanted):
            asked.append((text, wanted.sid, round(wanted.speed, 2), wanted.extra["lang"]))
            return SimpleNamespace(samples=[0.0] * 10, sample_rate=44100)
        voice = Speaker.__new__(Speaker)
        voice.voice, voice.arabic_voice, voice._kokoro = MICHAEL, "", None
        voice._omnivoice = SimpleNamespace(close=lambda: None)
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
