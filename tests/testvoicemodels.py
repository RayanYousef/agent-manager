"""Phonon and Pocket TTS: their voices, playing a sentence while it is made, and what stays loaded. No real model runs."""
from __future__ import annotations

import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import speaker
import voice_models
from model_memory import MODELS, ModelMemory
from speaker import KOKORO, Evenness, Part, Speaker, _Sink, _Speech, strength
from voice_models import AROUND, POCKET_VOICES, RATE, STEP, VOICE_MODELS, Pieces, VoiceModel, phonon_length, phonon_voices

PHONON, POCKET = VOICE_MODELS[0], VOICE_MODELS[1]
FREYA = "Phonon: Freya (British, female)"
PAUL = "Pocket TTS: Paul (British, male)"
FABLE = KOKORO + "Fable (British, male)"


def sound(seconds: float, strong: float = 0.5, seed: int = 1) -> np.ndarray:
    wave = np.random.default_rng(seed).uniform(-strong, strong, int(seconds * RATE)).astype(np.float32)
    return wave * np.linspace(0.3, 1.0, len(wave), dtype=np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * RATE), dtype=np.float32)


def cut(whole: np.ndarray, size: int = 1920) -> list[np.ndarray]:
    return [whole[start:start + size] for start in range(0, len(whole), size)]


class Engine:
    """Stands in for a loaded model."""

    def __init__(self, parts: list[np.ndarray], fail_after: int | None = None) -> None:
        self.parts, self.fail_after = parts, fail_after
        self.running = True
        self.asked: list[tuple[str, str, float]] = []
        self.given = 0

    def stream(self, text, voice, speed):
        self.asked.append((text, voice, speed))
        for number, part in enumerate(self.parts):
            if number == self.fail_after:
                raise RuntimeError("broken")
            self.given += 1
            yield part

    def close(self) -> None:
        self.running = False


class VoicesTest(unittest.TestCase):
    def test_phonon_voices_come_from_the_makers_list_with_their_accent(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            rows = [("Old Mortlake", "characters", "male"), ("Freya", "en-gb", "female"), ("Easton", "en-us", "male")]
            (Path(folder) / "voices.jsonl").write_text(
                "".join(json.dumps({"name": name, "locale": locale, "gender": gender}) + "\n" for name, locale, gender in rows), "utf-8")
            self.assertEqual(phonon_voices(Path(folder)), {
                "Easton (American, male)": "Easton", "Freya (British, female)": "Freya", "Old Mortlake (character)": "Old Mortlake"})

    def test_a_model_that_is_not_installed_offers_nothing(self) -> None:
        missing = VoiceModel("phonon", "Phonon", "", Path("nowhere"))
        with patch.object(voice_models, "VOICE_MODELS", (missing,)):
            self.assertEqual(voice_models.installed_models(), [])
            self.assertIsNone(voice_models.model_of(FREYA))
            self.assertFalse(speaker.installed(FREYA))

    def test_every_model_has_a_size_and_programs_find_it_by_the_name_of_its_voice(self) -> None:
        # The voice-assistant plugin takes the first key that a voice name starts with.
        for model in VOICE_MODELS:
            voice = f"{model.prefix}Anna".lower()
            self.assertEqual(next(key for key in MODELS if voice.startswith(key)), model.key)
            self.assertEqual(MODELS[model.key].title, model.source)
            self.assertEqual(MODELS[model.key].card_mb, 0)

    def test_every_pocket_voice_has_a_file_of_its_own(self) -> None:
        self.assertEqual(len(set(POCKET_VOICES.values())), 21)

    def test_the_speed_setting_becomes_a_length_phonon_understands(self) -> None:
        self.assertEqual(phonon_length(1.0), 0.0)
        self.assertLess(phonon_length(1.2), 0)
        self.assertGreater(phonon_length(0.88), 0)
        self.assertEqual((phonon_length(0.5), phonon_length(2.0)), (0.4, -0.6))  # no further than was measured


class PiecesTest(unittest.TestCase):
    def play(self, parts: list[np.ndarray], letters: int = 20, pace: float = 3.0) -> tuple[Pieces, list[tuple[int, int]]]:
        pieces, given = Pieces(letters, pace), []
        for ready in [*map(pieces.add, parts), pieces.end()]:
            if ready is not None:
                given.append(ready[1:])
        return pieces, given

    def test_the_pieces_together_are_the_whole_sentence_without_the_silence_around_it(self) -> None:
        voice = np.concatenate((sound(1.0), silence(0.4), sound(0.7, seed=2)))
        pieces, given = self.play(cut(np.concatenate((silence(0.15), voice, silence(0.6)))))
        self.assertGreater(len(given), 5)
        self.assertEqual([start for start, _ in given], [0, *(end for _, end in given[:-1])])
        self.assertEqual(given[-1][1], len(pieces.sound))
        self.assertAlmostEqual(len(pieces.sound) / RATE, 2.1 + 0.05 + 0.2, delta=0.02)  # the pause inside stays

    def test_pieces_are_as_loud_as_the_sentence_made_at_once(self) -> None:
        pieces, given = self.play(cut(sound(1.5)))
        whole = strength(pieces.sound, RATE)
        for start, end in given:
            self.assertTrue(start % STEP == 0)
            speech = _Speech(["x"], FREYA, 1.0)
            _Sink(speech).put(pieces.sound[:end if end == len(pieces.sound) else end + AROUND], start, end)
            np.testing.assert_allclose(speech.audio.get_nowait().level, whole[start:end], atol=1e-6)

    def test_a_slow_computer_waits_longer_before_the_first_piece(self) -> None:
        parts = cut(sound(3.0))
        first = lambda pace: self.first_with(parts, pace)
        self.assertLess(first(3.0), 0.5)
        self.assertGreater(first(0.5), 1.4)

    def first_with(self, parts: list[np.ndarray], pace: float) -> float:
        """Seconds of sound that were made before something could play."""
        pieces = Pieces(42, pace)  # about 3 seconds of text
        with patch.object(Pieces, "pace", property(lambda _self: pace)):
            for number, part in enumerate(parts, 1):
                if pieces.add(part) is not None:
                    return number * 1920 / RATE
        return 3.0

    def test_only_silence_gives_nothing(self) -> None:
        self.assertEqual(self.play(cut(silence(1.0)))[1], [])


class SpeakerTest(unittest.TestCase):
    def setUp(self) -> None:
        with patch("speaker.threading.Thread"):
            self.speaker = Speaker(MagicMock())
        self.enterContext(patch.object(VoiceModel, "available", lambda _self: True))
        self.enterContext(patch.object(voice_models, "phonon_voices", return_value={"Freya (British, female)": "Freya"}))
        self.enterContext(patch.object(speaker, "kokoro_available", return_value=True))
        self.speaker.voice = FABLE
        self.speaker.chain = [FABLE]
        self.kokoro = self.speaker._kokoro = MagicMock()
        self.kokoro.generate.return_value = MagicMock(samples=[0.1] * 100, sample_rate=24000)
        self.engines: dict[str, Engine] = {}
        self.enterContext(patch.object(VoiceModel, "start", lambda model: self.engines.setdefault(model.key, Engine(cut(sound(1.0))))))

    def speak(self, voice: str, *sentences: str) -> list:
        speech = _Speech(list(sentences) or ["Hello there."], voice, 1.0)
        self.speaker._make_speech(speech)
        made = []
        while True:
            try:
                each = speech.audio.get_nowait()
                if not isinstance(each, float):  # how strong the voice plays, see Evenness
                    made.append(each)
            except queue.Empty:
                self.failed = speech.synthesis_failed
                return made

    def test_a_sentence_plays_in_parts_and_only_once(self) -> None:
        made = self.speak(FREYA)
        self.assertGreater(len(made), 3)
        self.assertTrue(all(isinstance(part, Part) for part in made))
        self.assertAlmostEqual(sum(len(part.samples) for part in made) / RATE, 1.0, delta=0.01)
        self.assertEqual(self.engines["phonon"].asked, [("Hello there.", "Freya", 1.0)])
        self.assertEqual(self.speaker.last_voice, FREYA)

    def heard(self, voice: str) -> float:
        """How strong the middle of one sentence leaves for the speaker."""
        speech, out = _Speech(["Hello there."], voice, 1.0), []
        self.speaker._make_speech(speech)
        speech.audio.put(None)
        with patch.object(self.speaker, "_write", side_effect=lambda samples, rate: out.append(samples)), patch.object(self.speaker, "_settle"):
            self.speaker._play_speech(speech)
        whole = np.concatenate(out)
        return float(np.sqrt(np.mean(whole[len(whole) // 4: len(whole) // 2] ** 2)))

    def test_quiet_and_loud_voices_are_heard_equally_loud_and_the_loudness_setting_comes_on_top(self) -> None:
        tone = np.sin(np.arange(2 * RATE) * 0.05).astype(np.float32)
        self.engines["phonon"] = Engine(cut(0.08 * tone))
        self.kokoro.generate.return_value = MagicMock(samples=list(0.25 * tone), sample_rate=24000)
        self.heard(FREYA)  # it plays while it is made, so its strength counts from the next sentence
        quiet, loud = self.heard(FREYA), self.heard(FABLE)
        self.assertAlmostEqual(quiet, loud, delta=0.05 * loud)
        self.assertAlmostEqual(loud, speaker.EVEN, delta=0.05 * speaker.EVEN)
        self.speaker.loudness = 3.0
        self.assertAlmostEqual(self.heard(FREYA), 3 * quiet, delta=0.05 * 3 * quiet)

    def test_a_short_word_or_silence_teaches_nothing_and_no_voice_is_changed_too_much(self) -> None:
        even = Evenness()
        even.learn(FABLE, sound(0.3), RATE)
        even.learn(FABLE, silence(5.0), RATE)
        even.learn(FABLE, np.zeros(0, dtype=np.float32), RATE)
        self.assertEqual(even.times(FABLE), 1.0)
        even.learn(FABLE, 0.02 * np.ones(3 * RATE, dtype=np.float32), RATE)
        self.assertEqual(even.times(FABLE), speaker.EVEN_MOST)

    def test_a_sound_file_gets_the_whole_sentence(self) -> None:
        with patch.object(speaker, "voice_names", return_value=[PAUL]):
            samples, rate = self.speaker.render("Hello there.", PAUL)
        self.assertEqual(rate, RATE)
        self.assertAlmostEqual(len(samples) / RATE, 1.0, delta=0.01)

    def test_stopping_the_voice_stops_the_making(self) -> None:
        engine = self.engines["phonon"] = Engine(cut(sound(5.0)))
        speech = _Speech(["Hello there."], FREYA, 1.0)
        put = speech.audio.put
        speech.audio.put = lambda part: (put(part), speech.cancelled.set() if isinstance(part, Part) else None)
        self.speaker._make_speech(speech)
        self.assertLess(engine.given, 10)

    def test_when_it_breaks_the_next_voice_says_the_sentence_and_it_starts_afresh(self) -> None:
        for fail_after in (0, 8):
            broken = self.engines["phonon"] = Engine(cut(sound(1.0)), fail_after)
            made = self.speak(FREYA)
            self.assertNotIsInstance(made[-1], Part)
            self.assertFalse(self.failed)
            self.assertFalse(broken.running)
            self.assertEqual(self.speaker._small, {})

    def test_a_program_that_ended_is_started_again(self) -> None:
        self.speak(PAUL)
        ended = self.engines.pop("pocket")
        ended.running = False
        self.assertTrue(self.speak(PAUL))
        self.assertIsNot(self.engines["pocket"], ended)

    def test_kokoro_stays_loaded_and_the_new_ones_make_room_for_each_other(self) -> None:
        self.speak(FREYA)
        self.speak(PAUL)
        self.assertIs(self.speaker._kokoro, self.kokoro)
        self.assertEqual(list(self.speaker._small), ["pocket"])
        self.speak(FABLE)
        self.assertEqual(self.speaker._small, {})

    def test_one_the_owner_keeps_or_chose_stays(self) -> None:
        self.speaker.memory = ModelMemory({"pocket": "always"})
        self.speak(PAUL)
        self.speaker.voice = FREYA
        self.speak(FREYA)
        self.speak(FABLE)
        self.assertEqual(set(self.speaker._small), {"pocket", "phonon"})

    def test_it_can_be_loaded_and_unloaded_from_the_list_of_models(self) -> None:
        memory = ModelMemory({})
        self.speaker.keep_in(memory)
        self.assertTrue({model.key for model in VOICE_MODELS} <= set(memory.keys))
        memory._holders["pocket-7m"].load()
        self.assertEqual(memory.state("pocket-7m")[0], "loaded")
        self.assertEqual(memory.state("pocket")[0], "not_loaded")
        self.assertTrue(memory.unload("pocket-7m"))
        self.assertFalse(self.engines["pocket-7m"].running)


if __name__ == "__main__":
    unittest.main()
