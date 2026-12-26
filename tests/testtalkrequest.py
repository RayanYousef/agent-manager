"""When does a request ask for the last moments of talk? What this says yes to sends other people's words."""
import unittest

from talk_request import asked_seconds

ASKED = {
    "Check the last two minutes.": 120,
    "check the last 2 minutes": 120,
    "Listen to the last thirty seconds and tell me what we decided": 30,
    "Send the last half a minute.": 30,
    "Summarize the last half minute": 30,
    "Can you summarise the last couple of minutes?": 120,
    "What did we say in the last minute?": 60,
    "What did we decide in the past five minutes?": 300,
    "What did I miss in the last 45 seconds?": 45,
    "Look at the last two minutes of the meeting, please": 120,
    "Review the last minute and a half": 90,
    "Check the last minutes": 0,
    "Go over the last two-minutes of our conversation": 120,
    "شوف آخر دقيقتين": 120,
    "شوف اخر تلاتين ثانية وقولي قررنا إيه": 30,
    "لخصلي آخر ٣٠ ثانية": 30,
    "ابعت آخر 30 ثانية": 30,
    "راجع آخر نص دقيقة": 30,
    "إحنا قلنا إيه في آخر دقيقة؟": 60,
    "اسمع آخر خمس دقايق ولخصهم": 300,
    "شوف آخر دقيقة ونص": 90,
    "شوف آخر two minutes كده": 120,
    "check آخر دقيقتين": 120,
    "لخص last thirty seconds": 30,
    "لخص الدقيقتين اللي فاتوا": 120,
    "قررنا إيه في آخر دقيقتين من الاجتماع؟": 120,
    "Check the last two minutes, reply without sound.": 120,
    "Check the last two minutes and answer me without voice": 120,
    "Answer without sound: what did we say in the last minute?": 60,
    "Check the last thirty seconds. Without sound, please.": 30,
    "شوف آخر تلاتين ثانية ورد عليا من غير صوت": 30,
    "رد عليا من غير صوت، شوف آخر دقيقتين": 120,
    "شوف آخر دقيقتين، من غير صوت": 120,
    "What did we just decide?": 0,
    "What did we just say?": 0,
    "What were they just talking about?": 0,
    "إحنا قررنا إيه دلوقتي؟": 0,
    "إيه اللي لسه قررناه؟": 0,
}
NOT_ASKED = [
    "Don't check the last two minutes, answer without sound", "متبعتش آخر دقيقتين ورد عليا من غير صوت", "Answer without sound",
    "Check the last two minutes of the video, without sound", "Check the last two minutes without the video",
    "", "Phantom", "Check the last session.", "What did the last session say?", "Open the last message",
    "Stop talking", "Check the time", "It took two minutes", "Remind me in two minutes to check the oven",
    "Set a timer for two minutes", "Start a timer, two minutes", "Wait thirty seconds and then check the build",
    "Don't send the last two minutes", "Do not check the last two minutes", "Never send the last 30 seconds.",
    "Check the last two minutes of the video", "Summarize the last five minutes of the podcast", "Look at the last two minutes of the log",
    "Check the last 30 seconds of that song", "Review the last ten minutes of the session",
    "The build failed in the last two minutes", "Two minutes", "The last two minutes were boring",
    "Keep the last two minutes from now on", "Set the talk memory to the last five minutes",
    "What did we decide yesterday?", "What did we say about the plugin?", "Check the last second",
    "متبعتش آخر دقيقتين", "ما تبعتش آخر دقيقتين", "بلاش تشوف آخر دقيقتين", "شوف آخر دقيقتين من الفيديو", "لخص آخر خمس دقايق في الحلقة",
    "شوف آخر سيشن", "فكرني بعد دقيقتين", "استنى دقيقتين وشوف", "إيه آخر رسالة؟", "إحنا قررنا إيه امبارح؟",
    "خليه يحفظ آخر دقيقتين كلام", "آخر دقيقتين",
]


class TalkRequest(unittest.TestCase):
    def test_what_asks_for_it(self) -> None:
        for text, seconds in ASKED.items():
            with self.subTest(text):
                self.assertEqual(asked_seconds(text), seconds)

    def test_what_does_not(self) -> None:
        for text in NOT_ASKED:
            with self.subTest(text):
                self.assertIsNone(asked_seconds(text))


if __name__ == "__main__":
    unittest.main()
