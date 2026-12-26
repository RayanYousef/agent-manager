"""Exercise the recording lifecycle without using the microphone or keyboard."""
from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

import numpy as np

import dictation


class Microphone:
    def __init__(self, *, callback, **_options):
        self.callback = callback
        self.open = False

    def start(self):
        self.open = True

    def stop(self):
        self.open = False

    def close(self):
        pass

    def speak(self):
        if self.open:
            sound = np.full((512, 1), 0.2, dtype=np.float32)
            self.callback(sound, len(sound), None, None)


class Transcriber:
    window_size = 512
    model = "test"
    in_memory = True

    def reset(self):
        self.heard_speech = False

    def feed(self, _samples):
        self.heard_speech = True
        return []

    def partial(self):
        return None

    def finish(self):
        return ["Last words."] if self.heard_speech else []


class DictationStopTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(dictation.sd, "InputStream", side_effect=Microphone))
        self.enterContext(patch.object(dictation, "real_microphone", return_value=0))
        self.enterContext(patch.object(dictation, "copy_text"))
        self.enterContext(patch.object(dictation.keyboard, "Controller"))
        self.enterContext(patch.object(dictation.winsound, "Beep"))
        self.pending = []
        self.finished = []
        self.cancelled = []
        self.processing = []
        self.done = threading.Event()
        self.recorder = dictation.Dictation(
            Transcriber(),
            on_state=lambda _recording: None,
            on_sentence=lambda _sentence: None,
            on_error=self.fail,
            on_finished=self.record_finished,
            on_cancelled=self.record_cancelled,
            on_processing=self.processing.append,
            schedule_stop=lambda delay, finish: self.pending.append((delay, finish)),
        )
        self.recorder.stop_delay_ms = 500
        self.recorder.too_short_seconds = 0
        self.addCleanup(self.clean_up_recording)

    def record_finished(self, text, typed):
        self.finished.append((text, typed))
        self.done.set()

    def record_cancelled(self, typed):
        self.cancelled.append(typed)
        self.done.set()

    def clean_up_recording(self):
        self.recorder.cancel()
        if self.recorder._worker is not None:
            self.recorder._worker.join(timeout=2)

    def start(self, typing=True):
        self.recorder.start(typing)
        return self.recorder._stream

    def test_paste_taps_the_windows_v_key(self):
        self.recorder.live = False
        self.recorder._deliver("Last words.")
        self.recorder._typer.tap.assert_called_once_with(dictation.keyboard.KeyCode.from_vk(0x56))

    def test_a_voice_request_leaves_the_clipboard_alone(self):
        self.recorder.typing = False  # Mouse 4: the words go to a program, not to the cursor
        self.recorder._deliver("Look at my screenshot.")
        dictation.copy_text.assert_not_called()
        self.recorder._typer.tap.assert_not_called()

    def test_dictation_still_copies_the_whole_text(self):
        self.recorder.typing = True
        self.recorder.live = True
        self.recorder._deliver("Typed words.")
        dictation.copy_text.assert_called_once_with("Typed words.")

    def test_stop_keeps_mic_open_and_includes_speech_after_click(self):
        mic = self.start()
        self.recorder.stop()
        self.assertTrue(self.recorder.recording)
        self.assertTrue(mic.open)
        self.assertEqual(self.processing, [])
        mic.speak()
        [(delay, finish)] = self.pending
        self.assertEqual(delay, 500)
        finish()
        self.assertTrue(self.done.wait(2))
        self.assertFalse(mic.open)
        self.assertEqual(self.finished, [("Last words.", True)])
        self.assertEqual(self.processing, [True, False])

    def test_repeated_stop_keeps_the_original_deadline_for_voice_requests(self):
        self.recorder.stop_delay_ms = 900
        mic = self.start(typing=False)
        self.recorder.toggle(False)
        self.assertTrue(mic.open)
        self.recorder.toggle(True)
        self.assertEqual(len(self.pending), 1)
        [(delay, finish)] = self.pending
        self.assertEqual(delay, 900)
        mic.speak()
        finish()
        self.assertTrue(self.done.wait(2))
        self.assertEqual(self.finished, [("Last words.", False)])

    def test_cancelling_during_delay_leaves_the_next_recording_alone(self):
        mic = self.start()
        self.recorder.stop()
        self.assertTrue(mic.open)
        [(_, finish)] = self.pending
        self.recorder.cancel()
        self.assertFalse(mic.open)
        self.assertTrue(self.done.wait(2))
        self.assertEqual(self.cancelled, [True])
        new_mic = self.start()
        finish()
        self.assertTrue(new_mic.open)
        self.assertEqual(self.finished, [])
        self.assertEqual(self.processing, [])

    def test_accidental_short_recording_is_cancelled_at_click(self):
        self.recorder.too_short_seconds = 0.7
        # Guarantee the click is earlier than the cutoff regardless of test machine load.
        with patch.object(dictation.time, "monotonic", return_value=10.0):
            mic = self.start()
            self.recorder.stop()
        self.assertFalse(mic.open)
        self.assertTrue(self.done.wait(2))
        self.assertEqual(self.cancelled, [True])
        self.assertEqual(self.pending, [])

    def test_zero_delay_closes_the_mic_at_click(self):
        self.recorder.stop_delay_ms = 0
        mic = self.start()
        mic.speak()
        self.recorder.stop()
        self.assertFalse(mic.open)
        self.assertTrue(self.done.wait(2))
        self.assertEqual(self.pending, [])
        self.assertEqual(self.finished, [("Last words.", True)])


if __name__ == "__main__":
    unittest.main()
