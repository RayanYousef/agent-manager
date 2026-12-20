import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from caption import EDGE, Caption  # noqa: E402

app = QApplication.instance() or QApplication([])

SHORT = "Done, the sidebar is fixed."
LONG = "word " * 120


class CaptionSizeTest(unittest.TestCase):
    def show(self, caption: Caption, text: str) -> int:
        caption.show_text(text)
        app.processEvents()
        return caption.height()

    def test_a_short_reply_after_a_long_one_shrinks_back(self):
        caption = Caption()
        short = self.show(caption, SHORT)
        caption.close_now()
        long = self.show(caption, LONG)
        self.assertGreater(long, short)
        caption.close_now()
        self.assertEqual(self.show(caption, SHORT), short)

    def test_the_box_sits_on_its_edge_after_shrinking(self):
        caption = Caption()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        for place in ("Bottom centre", "Top right"):
            caption.place = place
            self.show(caption, LONG)
            caption.close_now()
            self.show(caption, SHORT)
            if place.startswith("Bottom"):
                self.assertEqual(caption.y() + caption.height(), screen.bottom() - EDGE)
            else:
                self.assertEqual(caption.y(), screen.top() + EDGE)
            caption.close_now()

    def test_it_also_shrinks_while_still_open(self):
        caption = Caption()
        short = self.show(caption, SHORT)
        caption.close_now()
        self.show(caption, LONG)
        caption._replies = []  # as if the long reply were gone; only the new short one is shown
        self.assertEqual(self.show(caption, SHORT), short)


class CaptionVoiceButtonTest(unittest.TestCase):
    def test_the_voice_button_shows_its_state_and_reports_clicks(self):
        caption = Caption()
        heard = []
        caption.on_voice = heard.append
        self.assertTrue(caption.voice_button.isChecked())
        self.assertIn("on", caption.voice_button.text())
        caption.voice_button.click()
        self.assertEqual(heard, [False])
        self.assertIn("off", caption.voice_button.text())
        caption.voice_button.click()
        self.assertEqual(heard, [False, True])

    def test_a_change_from_elsewhere_is_shown_but_not_reported_back(self):
        caption = Caption()
        heard = []
        caption.on_voice = heard.append
        caption.set_voice(False)
        self.assertFalse(caption.voice_button.isChecked())
        self.assertIn("off", caption.voice_button.text())
        self.assertEqual(heard, [])

    def test_the_voice_button_sits_next_to_the_chat_button(self):
        caption = Caption()
        caption.show_text("Hi.")
        app.processEvents()
        self.assertTrue(caption.voice_button.isVisible())
        self.assertLess(abs(caption.voice_button.geometry().right() - caption.chat_button.geometry().left()), 16)


if __name__ == "__main__":
    unittest.main()
