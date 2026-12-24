import unittest
from unittest.mock import Mock

from speaker import Speaker


class ShowInsteadOfSpeakTest(unittest.TestCase):
    def test_show_mode_plays_nothing_and_still_tells_listeners(self):
        hub = Mock()
        speaker = Speaker(hub)
        speaker.output = "show"
        shown = []
        speaker.on_text = lambda text, about: shown.append((text, about))
        count = speaker.say("First sentence. Second one.", speech_id="abc", about={"task": "Timer"})
        self.assertEqual(count, 2)
        self.assertEqual(shown, [("First sentence. Second one.", {"task": "Timer"})])
        self.assertFalse(speaker.busy)  # nothing queued for sound
        events = [call.args[0] for call in hub.publish.call_args_list]
        self.assertEqual(events, ["speaking.started", "speaking.finished"])
        finished = hub.publish.call_args_list[1].kwargs
        self.assertEqual((finished["status"], finished["shown"], finished["speech_id"]), ("completed", True, "abc"))

    def test_speak_mode_shows_nothing(self):
        speaker = Speaker(Mock())
        shown = []
        speaker.on_text = lambda text, about: shown.append(text)
        speaker.voice = "Windows: nobody"  # never really spoken in this test
        speaker.stop()
        self.assertEqual(shown, [])


if __name__ == "__main__":
    unittest.main()
