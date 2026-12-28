"""Was it said to the assistant? The owner's word in all its spellings, and talk that only sounds like it."""
import unittest

from calling import Call, problem, says_send, sound, stops_listening


class CallTest(unittest.TestCase):
    def test_every_spelling_the_speech_model_used_is_a_call(self):
        call = Call("Phantom")
        for text in ("Phantom, what time is it?", "Fantom, الساعة كام؟", "Fantum, افتح آخر session.", "يا فنتوم، شغل التايمر.",
                     "طيب يا فانتوم، ابعت الرسالة.", "Okay Phantom, open it.", "Fan Tom, open it", "يا فانتون، إيه الأخبار؟", "Phantom."):
            self.assertTrue(call.said_in(text), text)

    def test_the_word_may_come_at_the_end_when_it_calls_somebody(self):
        call = Call("Phantom")
        self.assertTrue(call.said_in("شغل التايمر يا فانتوم"))
        self.assertTrue(call.said_in("Start my timer, Phantom."))

    def test_the_name_anywhere_is_a_call(self):
        call = Call("Phantom")
        for text in ("Tell me, Phantom, what time it is", "I told Phantom to do it.", "وبعدين فانتوم هيعمله"):
            self.assertTrue(call.said_in(text), text)
        self.assertFalse(call.said_in(""))

    def test_the_owners_own_name_without_its_u_counts_at_the_beginning_only(self):
        call = Call("Phantom")
        for text in ("فانتم تاخد وقت عما ترد ليه", "فانتم", "يا فانتم، شغل التايمر"):
            self.assertTrue(call.said_in(text), text)
        self.assertFalse(call.said_in("الكلام ده فانتم عارفين"))
        self.assertEqual(call.without("فانتم، شغل التايمر"), "شغل التايمر")

    def test_words_that_sound_a_little_like_it_are_no_call(self):
        call = Call("فانتوم")
        for text in ("يا فندم حاضر", "أيوه يا فندم", "Fandom is big", "فين تمام كده", "فاهم، تمام", "Fantastic, thanks", "فانتازيا", "Found him there", "فأنتم بحاجة للتعامل معه"):
            self.assertFalse(call.said_in(text), text)

    def test_the_word_can_be_written_in_either_alphabet(self):
        for word, text in (("فانتوم", "Phantom, go"), ("Jarvis", "جارفيس، افتح الملف"), ("نوفا", "Hey Nova, go"), ("Hey Nova", "hey nova go")):
            self.assertTrue(Call(word).said_in(text), word)
        self.assertFalse(Call("نوفا").said_in("Naive people"))

    def test_the_request_is_left_without_the_call(self):
        call = Call("Phantom")
        for text, left in (("Phantom, stop talking.", "Stop talking."), ("Hey Phantom. What time is it?", "What time is it?"),
                           ("طيب يا فانتوم، ابعت الرسالة.", "ابعت الرسالة."), ("شغل التايمر يا فانتوم.", "شغل التايمر."), ("Phantom.", ""), ("Phantom Phantom", ""), ("Phantom. Phantom, stop.", "Stop."),
                           ("I told Phantom to do it.", "I told Phantom to do it.")):
            self.assertEqual(call.without(text), left)
        self.assertEqual(call.without("فنضم، شغل التايمر", said=True), "شغل التايمر")  # its sound was recognised: the spelling does not matter
        self.assertEqual(call.without("شغل التايمر", said=True), "شغل التايمر")

    def test_where_the_word_is_written(self):
        call = Call("Phantom")
        for text, word in (("Phantom, go", "Phantom"), ("شغل التايمر يا فانتوم", "فانتوم"), ("طيب يا فندم، ابعتها", "فندم"), ("فنضم شغل التايمر", "فنضم"),
                           ("ايه ده يا فندم؟ لا، وريني", "فندم")):
            place = call.written(text)
            self.assertEqual(text[slice(*place)] if place else None, word, text)
        for text in ("هنا يعني هو ده ممكن يبقى اللي هيفرق", "We put nineteen point two one", "ده تمام يا سيدي", ""):
            self.assertIsNone(call.written(text), text)

    def test_the_word_with_a_sound_missing_is_found_near_the_beginning(self):
        call = Call("Phantom")
        for text in ("أنا فانتو ما فيش مشكلة بس اقرأ الأول", "فانتو بالنسبة للفكرة", "Yeah the Fantum opens it"):
            self.assertIsNotNone(call.written(text), text)
        self.assertEqual(call.without("أنا فانتو ما فيش مشكلة", said=True), "أنا ما فيش مشكلة")
        for text in ("كنت فأنت شايف إيه", "كده فتمام يعني", "أنا قلت له إن فانتو موجود", "This is fun to watch"):
            self.assertIsNone(call.written(text), text)

    def test_only_a_whole_answer_says_that_it_shall_be_sent(self):
        for text in ("Send it.", "Yes, send it please", "ابعتها", "أيوه ابعته", "طيب، ابعت", "Send that"):
            self.assertTrue(says_send(text), text)
        for text in ("Don't send it", "Send it to Sam", "Yes", "أيوه", "", "ما تبعتهاش", "ابعتها لأحمد", "I would send it tomorrow"):
            self.assertFalse(says_send(text), text)

    def test_ordinary_talk_is_doubted_only_when_the_sound_was_half_sure(self):
        call = Call("Phantom")
        self.assertTrue(call.doubted("We put nineteen point two one", 1.9))
        self.assertFalse(call.doubted("We put nineteen point two one", 3.4))  # the speech model can miss the word
        self.assertFalse(call.doubted("Phantom, open the timer", 1.6))
        self.assertFalse(call.doubted("افتح التايمر يا فانتوم", 1.6))
        self.assertFalse(call.doubted("", 1.6))


class WordTest(unittest.TestCase):
    def test_a_word_that_cannot_work_is_refused_with_a_reason(self):
        for word in ("Phantom", "فانتوم", "Jarvis", "Hey Nova"):
            self.assertEqual(problem(word), "", word)
        for word in ("", "yo", "okay", "R2D2x", "صباح الخير", "one two three four", "eeeyyy"):
            self.assertTrue(problem(word), word)

    def test_dal_and_ta_stay_two_sounds(self):
        self.assertNotEqual(sound("فندم"), sound("فنتم"))

    def test_only_a_plain_order_switches_the_listening_off(self):
        for text in ("Stop listening.", "بطل تسمع", "Please stop listening now"):
            self.assertTrue(stops_listening(text), text)
        for text in ("Stop listening to music on Spotify", "Stop talking", ""):
            self.assertFalse(stops_listening(text), text)


if __name__ == "__main__":
    unittest.main()
