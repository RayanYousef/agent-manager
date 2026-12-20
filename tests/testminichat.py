import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from caption import Caption  # noqa: E402
from minichat import KEPT, ChatLog, MiniChat  # noqa: E402

app = QApplication.instance() or QApplication([])


class ChatLogTest(unittest.TestCase):
    def test_keeps_the_last_messages_and_skips_empty_ones(self):
        log = ChatLog()
        self.assertFalse(log.add("you", "   "))
        for number in range(KEPT + 5):
            log.add("manager" if number % 2 else "you", f"  message   {number} ")
        self.assertEqual(len(log.items), KEPT)
        self.assertEqual(log.items[-1], ("you", f"message {KEPT + 4}"))


class MiniChatTest(unittest.TestCase):
    def setUp(self):
        self.chat = MiniChat()
        self.sent: list[str] = []
        self.quiet: list[bool] = []
        self.chat.on_send = self.sent.append
        self.chat.on_quiet = self.quiet.append

    def tearDown(self):
        self.chat.close()

    def test_shows_both_sides_of_the_conversation(self):
        self.chat.add("you", "Start my timer.")
        self.chat.add("manager", "Your timer is running.")
        self.assertEqual(self.chat.shown_texts(), [("you", "Start my timer."), ("manager", "Your timer is running.")])

    def test_enter_sends_and_clears_shift_enter_makes_a_new_line(self):
        self.chat.open_chat()
        box = self.chat.input
        QTest.keyClicks(box, "First line")
        QTest.keyClick(box, Qt.Key_Return, Qt.ShiftModifier)
        QTest.keyClicks(box, "second line")
        self.assertEqual(self.sent, [])
        QTest.keyClick(box, Qt.Key_Return)
        self.assertEqual(self.sent, ["First line\nsecond line"])
        self.assertEqual(box.toPlainText(), "")
        self.assertEqual(self.chat.shown_texts()[-1], ("you", "First line second line"))

    def test_ctrl_enter_and_the_send_button_send_too_but_never_an_empty_message(self):
        box = self.chat.input
        QTest.keyClick(box, Qt.Key_Return)
        self.chat.send_button.click()
        self.assertEqual(self.sent, [])
        QTest.keyClicks(box, "one")
        QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
        QTest.keyClicks(box, "two")
        self.chat.send_button.click()
        self.assertEqual(self.sent, ["one", "two"])

    def test_maximize_fills_the_screen_and_restore_gives_back_the_exact_place(self):
        self.chat.open_chat()
        self.chat.setGeometry(QRect(200, 150, 480, 560))  # as if the owner moved and resized it
        app.processEvents()
        before = self.chat.geometry()
        self.chat.max_button.click()
        app.processEvents()
        self.assertTrue(self.chat.maximized)
        self.assertEqual(self.chat.geometry(), QGuiApplication.primaryScreen().availableGeometry())
        self.assertEqual(self.chat.max_button.toolTip(), "Restore")
        self.chat.max_button.click()
        app.processEvents()
        self.assertFalse(self.chat.maximized)
        self.assertEqual(self.chat.geometry(), before)
        self.assertEqual(self.chat.max_button.toolTip(), "Maximize")

    def test_it_can_be_resized(self):
        self.chat.open_chat()
        self.chat.resize(700, 650)
        app.processEvents()
        self.assertEqual((self.chat.width(), self.chat.height()), (700, 650))
        self.assertTrue(self.chat.grip.isVisibleTo(self.chat))

    def test_the_quiet_switch_reports_clicks_but_not_changes_from_outside(self):
        self.chat.set_quiet(True)
        self.assertTrue(self.chat.quiet_box.isChecked())
        self.assertEqual(self.quiet, [])
        self.chat.quiet_box.click()
        self.assertEqual(self.quiet, [False])


class CaptionChatButtonTest(unittest.TestCase):
    def test_the_reply_box_opens_the_chat(self):
        caption = Caption()
        opened = []
        caption.on_open_chat = lambda: opened.append(True)
        caption.show_text("Your timer is running.")
        caption.chat_button.click()
        self.assertEqual(opened, [True])
        self.assertFalse(caption.isVisible())  # the chat takes over from the reply box


if __name__ == "__main__":
    unittest.main()
