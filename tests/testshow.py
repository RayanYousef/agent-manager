import unittest
from unittest.mock import Mock

from speaker import Speaker


class ShowInsteadOfSpeakTest(unittest.TestCase):
    def test_show_mode_plays_nothing_and_still_tells_listeners(self):
        hub = Mock()
        speaker = Speaker(hub)
        speaker.output = "show"
        shown = []
        speaker.on_text = lambda text, about, silent: shown.append((text, about))
        count = speaker.say("First sentence. Second one.", speech_id="abc", about={"task": "Timer"})
        self.assertEqual(count, 2)
        self.assertEqual(shown, [("First sentence. Second one.", {"task": "Timer"})])
        self.assertFalse(speaker.busy)  # nothing queued for sound
        events = [call.args[0] for call in hub.publish.call_args_list]
        self.assertEqual(events, ["speaking.started", "speaking.finished"])
        finished = hub.publish.call_args_list[1].kwargs
        self.assertEqual((finished["status"], finished["shown"], finished["speech_id"]), ("completed", True, "abc"))

    def test_one_text_can_be_shown_without_a_sound_whatever_the_owner_chose(self):
        hub, shown = Mock(), []
        speaker = Speaker(hub)
        speaker.on_text = lambda text, about, silent: shown.append((text, silent))
        self.assertEqual(speaker.say("You decided on Thursday.", show_only=True), 1)
        self.assertEqual(shown, [("You decided on Thursday.", True)])
        self.assertFalse(speaker.busy)  # nothing queued for sound
        self.assertEqual(speaker.output, "speak")  # the next text is spoken again
        self.assertTrue(hub.publish.call_args_list[1].kwargs["shown"])

    def test_one_text_can_be_heard_although_replies_are_text_only_or_muted(self):
        import queue
        speaker = Speaker(Mock())
        speaker._texts, speaker._sounds = queue.Queue(), queue.Queue()  # nothing is made or played here
        shown = []
        speaker.on_text = lambda text, about, silent: shown.append((text, silent))
        speaker.output, speaker.muted = "show", True
        self.assertEqual(speaker.say("Thursday.", aloud=True), 1)
        self.assertEqual((shown, speaker.busy, speaker.coming), ([("Thursday.", False)], True, True))
        [speech] = speaker._pending
        speaker._now = speech
        self.assertTrue(speaker.heard)
        self.assertEqual((speaker.output, speaker.muted), ("show", True))  # no setting changed
        speaker.hush()  # the owner mutes it while it speaks
        self.assertEqual((speaker.heard, speaker.coming), (False, False))
        speaker.stop()
        speaker.say("The next one.")
        self.assertEqual((shown[-1], speaker.busy), (("The next one.", True), False))

    def test_speak_mode_shows_nothing(self):
        speaker = Speaker(Mock())
        shown = []
        speaker.on_text = lambda text, about, silent: shown.append(text)
        speaker.voice = "Windows: nobody"  # never really spoken in this test
        speaker.stop()
        self.assertEqual(shown, [])


if __name__ == "__main__":
    unittest.main()
