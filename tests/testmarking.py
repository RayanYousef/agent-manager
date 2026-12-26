"""Finding a spoken sentence in a text that is written a little differently."""
import unittest

from marking import find_sentence


class FindSentenceTest(unittest.TestCase):
    def found(self, shown: str, sentence: str, before: int = 0) -> str | None:
        place = find_sentence(shown, sentence, before)
        return None if place is None else shown[place[0]:place[1]]

    def test_the_same_words_are_found_whatever_the_marks_around_them(self) -> None:
        self.assertEqual(self.found("One. **Two** is `here`.\n\nThree.", "Two is here."), "Two** is `here`.")
        self.assertEqual(self.found("- First point\n- Second point", "Second point."), "Second point")
        self.assertEqual(self.found("\u0623\u0647\u0644\u0627. \u062a\u0645\u0627\u0645.", "\u062a\u0645\u0627\u0645."), "\u062a\u0645\u0627\u0645.")

    def test_the_nearest_of_two_equal_sentences(self) -> None:
        self.assertEqual(find_sentence("Yes. No. Yes.", "Yes.", 0), (0, 4))
        self.assertEqual(find_sentence("Yes. No. Yes.", "Yes.", 5), (9, 13))

    def test_a_long_sentence_with_a_link_in_the_middle(self) -> None:
        shown = "Before. The whole story is on [the page](https://example.com/a/b), which you can open. After."
        self.assertEqual(self.found(shown, "The whole story is on the page, which you can open."), shown[8:-7])

    def test_what_is_not_there_is_not_guessed(self) -> None:
        for sentence in ("Something else.", "...", ""):
            self.assertIsNone(find_sentence("It runs. All is well.", sentence))


if __name__ == "__main__":
    unittest.main()
