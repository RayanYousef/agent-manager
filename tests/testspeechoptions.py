"""The settings of each speech model: defaults as before, safe values, and that a change reaches the model."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import groq
import speech_options
import transcriber
from settings import Settings
from speech_options import GROQ_OPTIONS, PARAKEET_OPTIONS, SENSE_OPTIONS, WHISPER_OPTIONS, Option
from transcriber import SPEECH_MODELS, WHISPER, Transcriber, expected_words, groq_arguments, load_arguments, whisper_fields

TURBO = "Groq Whisper large v3 turbo (online, faster)"
SENSE = "SenseVoice (fastest)"
PARAKEET = "Parakeet (more accurate, English)"
SOUND = np.zeros(16000, dtype=np.float32)


class DefaultsTest(unittest.TestCase):
    """Without changed settings every model gets exactly what it got before there were settings."""

    def test_whisper_request(self) -> None:
        self.assertEqual(whisper_fields(speech_options.defaults(WHISPER_OPTIONS), 3.0), {
            "response_format": "json", "temperature": "0.0", "no_timestamps": "true", "suppress_nst": "true", "audio_ctx": "512"})
        self.assertEqual(whisper_fields(speech_options.defaults(WHISPER_OPTIONS), 20.0)["audio_ctx"], "1100")

    def test_local_models(self) -> None:
        self.assertEqual(load_arguments("sense-voice", speech_options.defaults(SENSE_OPTIONS)),
                         {"num_threads": 4, "language": "en", "use_itn": True})
        self.assertEqual(load_arguments("parakeet", speech_options.defaults(PARAKEET_OPTIONS)), {"num_threads": 4})

    def test_groq_request(self) -> None:
        with patch.object(groq, "_send", return_value=b'{"text": "hi"}') as send:
            groq.transcribe(SOUND, 16000, TURBO, **groq_arguments(speech_options.defaults(GROQ_OPTIONS)))
        body = send.call_args.args[1]
        self.assertIn(b'name="temperature"\r\n\r\n0\r\n', body)
        self.assertIn(b'name="language"\r\n\r\nen\r\n', body)
        self.assertNotIn(b'name="prompt"', body)

    def test_finding_speech(self) -> None:
        for model in SPEECH_MODELS.values():
            values = speech_options.defaults(model.options)
            self.assertEqual((values["speech_threshold"], values["pause_seconds"]), (0.5, 0.45), model.key)


class SafeValuesTest(unittest.TestCase):
    def test_every_default_is_a_value_the_option_accepts(self) -> None:
        for model in SPEECH_MODELS.values():
            keys = [option.key for option in model.options]
            self.assertEqual(len(keys), len(set(keys)))
            for option in model.options:
                self.assertEqual(option.clean(option.default), option.default, option.key)
                self.assertTrue(option.title and option.note)

    def test_model_keys_differ(self) -> None:
        self.assertEqual(len({model.key for model in SPEECH_MODELS.values()}), len(SPEECH_MODELS))

    def test_no_saved_value_can_be_bad(self) -> None:
        junk = [None, "x", -5, 10**9, float("nan"), float("inf"), True, [], {}, "a\r\nb\x00c" * 200]
        for model in SPEECH_MODELS.values():
            for option in model.options:
                for value in junk:
                    clean = option.clean(value)
                    self.assertEqual(clean, option.clean(clean), option.key)
                    if option.kind == "number":
                        self.assertTrue(option.low <= clean <= option.high)
                        self.assertIs(type(clean), type(option.default))
                    if option.kind == "choice":
                        self.assertIn(clean, dict(option.choices))
                    if option.kind == "text":
                        self.assertLessEqual(len(clean), 300)
                        self.assertFalse(set("\r\n\0") & set(clean))

    def test_saved_options_of_a_wrong_shape(self) -> None:
        for saved in (None, 5, "x", [], {"beam_size": "many", "unknown": 1}):
            self.assertEqual(speech_options.values(WHISPER_OPTIONS, saved), speech_options.defaults(WHISPER_OPTIONS))

    def test_only_changes_are_kept_and_each_model_has_its_own(self) -> None:
        beam = next(option for option in WHISPER_OPTIONS if option.key == "beam_size")
        saved = speech_options.with_value({"sensevoice": {"threads": 2}}, "whisper-large-v3-turbo", beam, 5)
        self.assertEqual(saved, {"sensevoice": {"threads": 2}, "whisper-large-v3-turbo": {"beam_size": 5}})
        self.assertEqual(speech_options.with_value(saved, "whisper-large-v3-turbo", beam, 1), {"sensevoice": {"threads": 2}})
        self.assertEqual(speech_options.without_model(saved, "sensevoice"), {"whisper-large-v3-turbo": {"beam_size": 5}})

    def test_expected_words_hold_nothing_the_model_library_reads_as_a_command(self) -> None:
        self.assertEqual(expected_words("AcmeLabs, :3 #x, Omni/Route; don't, @a_b,, "), "AcmeLabs/3 x/Omni Route/don't/a b")
        self.assertEqual(expected_words(" ,:#/ "), "")


class SettingsFileTest(unittest.TestCase):
    def test_options_survive_a_restart_and_a_bad_value_costs_only_itself(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            Settings(path).set("speech_options", {"sensevoice": {"threads": 2}})
            self.assertEqual(Settings(path).get("speech_options"), {"sensevoice": {"threads": 2}})
            path.write_text(json.dumps({"speech_options": 5, "voice_speed": 120}), encoding="utf-8")
            with self.assertLogs("settings", "WARNING"):
                again = Settings(path)
            self.assertEqual(again.get("speech_options"), {})
            self.assertEqual(again.get("voice_speed"), 120)


class ReachesTheModelTest(unittest.TestCase):
    def test_whisper_fields(self) -> None:
        values = speech_options.values(WHISPER_OPTIONS, {
            "language": "ar", "words": "AcmeLabs", "beam_size": 5, "short_window": False, "retry": False,
            "temperature": 0.4, "symbols": True})
        self.assertEqual(whisper_fields(values, 3.0), {
            "response_format": "json", "temperature": "0.4", "no_timestamps": "true", "suppress_nst": "false", "audio_ctx": "0",
            "language": "ar", "prompt": "AcmeLabs", "beam_size": "5", "temperature_inc": "0"})

    def test_groq_fields(self) -> None:
        values = speech_options.values(GROQ_OPTIONS, {"language": "auto", "words": "مواعيد", "temperature": 0.3})
        with patch.object(groq, "_send", return_value=b'{"text": "hi"}') as send:
            groq.transcribe(SOUND, 16000, TURBO, **groq_arguments(values))
        body = send.call_args.args[1]
        self.assertNotIn(b'name="language"', body)
        self.assertIn('name="prompt"\r\n\r\nمواعيد\r\n'.encode(), body)
        self.assertIn(b'name="temperature"\r\n\r\n0.3\r\n', body)

    def test_parakeet_words_need_the_wider_search(self) -> None:
        values = speech_options.values(PARAKEET_OPTIONS, {"words": "AcmeLabs", "words_strength": 3.0, "blank_penalty": 1.5, "threads": 2})
        self.assertEqual(load_arguments("parakeet", values), {
            "num_threads": 2, "blank_penalty": 1.5, "decoding_method": "modified_beam_search", "max_active_paths": 4,
            "hotwords_score": 3.0, "modeling_unit": "bpe"})

    def test_changing_only_the_words_does_not_load_parakeet_again(self) -> None:
        first = load_arguments("parakeet", speech_options.values(PARAKEET_OPTIONS, {"words": "AcmeLabs"}))
        second = load_arguments("parakeet", speech_options.values(PARAKEET_OPTIONS, {"words": "Hubstaff, Hermes"}))
        self.assertEqual(first, second)


def _pretend_load(self, values) -> None:
    self._loaded = load_arguments(self._about.engine, values)


class TroubleTest(unittest.TestCase):
    """A value the model cannot work with never costs the owner a sentence."""

    def setUp(self) -> None:
        self.enterContext(patch.object(transcriber.Path, "is_file", return_value=True))
        self.enterContext(patch.object(Transcriber, "_ready_vad", autospec=True))
        self.enterContext(patch.object(Transcriber, "_load", autospec=True, side_effect=_pretend_load))
        self.ran: list[dict] = []

        def run(_self, samples, values):
            self.ran.append(values)
            if values.get("beam_size") == 8 or values.get("temperature") == 1.0:
                raise self.error
            return "heard"
        self.error: Exception = RuntimeError("no memory")
        self.enterContext(patch.object(Transcriber, "_run", autospec=True, side_effect=run))

    def test_the_defaults_take_over_until_the_setting_changes(self) -> None:
        model = Transcriber(WHISPER, {"whisper-large-v3-turbo": {"beam_size": 8}})
        told: list[str] = []
        model.on_trouble = told.append
        with self.assertLogs("transcriber", "WARNING"):
            self.assertEqual(model._recognize_own(SOUND), "heard")
        self.assertTrue(model.settings_refused)
        self.assertEqual(told, [WHISPER])
        self.ran.clear()
        model._recognize_own(SOUND)
        self.assertEqual([values["beam_size"] for values in self.ran], [1])  # the bad value is not tried again
        model.needs_reload({"whisper-large-v3-turbo": {"beam_size": 5}})
        self.assertFalse(model.settings_refused)
        model._recognize_own(SOUND)
        self.assertEqual(self.ran[-1]["beam_size"], 5)

    def test_groq_is_asked_again_only_when_it_refused_the_request(self) -> None:
        options = {"groq-whisper-large-v3-turbo": {"temperature": 1.0}}
        self.error = groq.GroqLimit("Groq answered 429", 60)
        with self.assertRaises(groq.GroqLimit):
            Transcriber(TURBO, options)._recognize_own(SOUND)
        self.assertEqual(len(self.ran), 1)
        self.error = groq.GroqError("Groq answered 400")
        self.error.code = 400
        with self.assertLogs("transcriber", "WARNING"):
            self.assertEqual(Transcriber(TURBO, options)._recognize_own(SOUND), "heard")

    def test_a_model_that_does_not_load_with_its_settings_loads_with_its_defaults(self) -> None:
        def load(self, values) -> None:
            if values["threads"] == 7:
                raise RuntimeError("cannot load")
            _pretend_load(self, values)
        Transcriber._load.side_effect = load
        with self.assertLogs("transcriber", "ERROR"):
            model = Transcriber(SENSE, {"sensevoice": {"threads": 7}})
        self.assertTrue(model.settings_refused)
        self.assertFalse(model.needs_reload())

    def test_whisper_that_does_not_start_is_not_started_twice_for_settings_it_does_not_load_with(self) -> None:
        Transcriber._load.side_effect = OSError("no graphics memory")
        with self.assertRaises(OSError):
            Transcriber(WHISPER, {"whisper-large-v3-turbo": {"beam_size": 5}})
        self.assertEqual(Transcriber._load.call_count, 1)

    def test_a_fallback_uses_its_own_settings_and_follows_a_change(self) -> None:
        model = Transcriber(WHISPER, {"sensevoice": {"use_itn": False}})
        model._recognize_with(SENSE, SOUND)
        self.assertFalse(self.ran[-1]["use_itn"])
        first = model._backups[SENSE]
        model.needs_reload({"sensevoice": {"language": "auto"}})
        model._recognize_with(SENSE, SOUND)
        self.assertEqual((self.ran[-1]["use_itn"], self.ran[-1]["language"]), (True, "auto"))
        self.assertIsNot(model._backups[SENSE], first)

    def test_only_settings_read_while_loading_load_the_model_again(self) -> None:
        self.assertFalse(Transcriber(WHISPER).needs_reload({"whisper-large-v3-turbo": {"beam_size": 5, "language": "ar"}}))
        self.assertTrue(Transcriber(PARAKEET).needs_reload({"parakeet-tdt-v2": {"beam_size": 5}}))
        self.assertFalse(Transcriber(PARAKEET).needs_reload({"parakeet-tdt-v2": {"pause_seconds": 1.0}}))


class NewModelTest(unittest.TestCase):
    def test_kinds(self) -> None:
        self.assertEqual([Option("a", "A", "n", default, **more).kind for default, more in (
            ("x", {"choices": (("x", "X"),)}), (1, {"low": 0, "high": 3}), (True, {}), ("", {}))],
            ["choice", "number", "switch", "text"])


if __name__ == "__main__":
    unittest.main()
