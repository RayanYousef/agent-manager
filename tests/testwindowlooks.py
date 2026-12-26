"""The four looks of the small assistant view: what each shows, where clicks go, and that nothing gets lost."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import assistant_window
from assistant_board import AssistantStore
from assistant_window import DROPPED, GLOW, Assistant
from look_page import LookPicker
from testassistantwindow import board, question, texts
from window_looks import CARD, LOOKS, NOW, SENTENCE, SIGN, first_sentence

app = QApplication.instance() or QApplication([])
FIRST, SECOND = "The page is ready.", "I checked it on a phone and on a big screen, and both look right."
REPLY = f"{FIRST} {SECOND} " + "Then I looked at the menu and found nothing wrong with it. " * 6 + "That is all."
ARABIC = "خلصت الصفحة الجديدة. جربتها على الـ laptop والموبايل."
SMALLER = [look for look in LOOKS if look != NOW]
FOUR = [{"id": name, "label": name, "style": "plain"} for name in ("Yes, delete them", "No, keep them", "Change the list", "Say it again")]


class LooksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.start(NOW)

    def start(self, look: str) -> None:
        self.store = AssistantStore(Path(self.enterContext(tempfile.TemporaryDirectory())) / "assistant.json")
        self.window = Assistant(self.store, lambda: 0.5, lambda: 0.25)
        self.store.on_change = self.window.changed
        self.window.voice_busy = lambda: True
        self.small = self.window.small
        self.addCleanup(self.window.close)
        self.window.set_look(look)

    def reply(self, text: str = REPLY, silent: bool = False, name: str = "m1") -> None:
        self.window.show_reply(text, {"task": "Start page", "message_id": name}, silent)
        app.processEvents()

    def speak(self, sentence: str, name: str = "m1") -> None:
        start = REPLY.index(sentence)
        self.window.follow_voice({"message_id": name}, start, start + len(sentence), sentence)
        app.processEvents()

    def ask(self, **more) -> None:
        self.window.set_program(True)
        self.store.set_board(board(questions=[question(**more)]))
        app.processEvents()

    @property
    def through(self) -> bool:
        return bool(self.small.windowHandle().flags() & Qt.WindowTransparentForInput)

    def in_sight(self) -> None:
        """Every button of the question is there with its whole height."""
        flow = self.small.question_box.flow
        self.assertEqual(self.small.shape, CARD)
        self.assertFalse(self.through)
        self.assertFalse(self.small._pinned.isHidden())
        for button in flow.buttons:
            self.assertTrue(button.isVisible())
            self.assertTrue(flow.rect().contains(button.geometry()), f"{button.text()} is cut off")
            self.assertTrue(self.small._pinned.rect().contains(flow.geometry()))

    def test_now_is_the_window_from_before(self) -> None:
        self.reply()
        self.speak(SECOND)
        self.assertEqual((self.small.look, self.small.shape, self.small.width()), (NOW, CARD, 408 + 2 * GLOW))
        self.assertFalse(self.through)
        self.assertFalse(self.small.grip.isVisible())
        self.assertTrue(self.small.wave.isVisible())
        self.assertEqual(texts(self.small._inner), ["Start page", REPLY])
        self.assertIn(self.window.name, texts(self.small.header))

    def test_one_sentence_follows_the_voice(self) -> None:
        self.start("one-sentence")
        self.reply()
        self.assertEqual((self.small.shape, self.small.said.text()), (SENTENCE, FIRST))  # before the voice begins
        self.speak(SECOND)
        self.assertEqual(self.small.said.text(), SECOND)
        self.reply(REPLY + " One more.")  # it is still being written
        self.assertEqual(self.small.said.text(), SECOND)
        self.reply("Another one. With two sentences.", name="m2")
        self.assertEqual(self.small.said.text(), "Another one.")
        self.assertTrue(self.small.windowFlags() & Qt.WindowDoesNotAcceptFocus)

    def test_clicks_go_through_the_sentence_but_not_through_the_wave(self) -> None:
        self.start("one-sentence")
        self.reply()
        self.assertTrue(self.through)
        grip = self.small.grip
        self.assertTrue(grip.isVisible())
        self.assertFalse(grip.windowFlags() & Qt.WindowTransparentForInput)
        self.assertLess(grip.width(), 90)
        self.assertTrue(self.small.geometry().contains(grip.geometry()))
        self.assertTrue(grip.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        QTest.mouseClick(grip, Qt.LeftButton)
        self.assertEqual(self.small.shape, CARD)
        self.assertFalse(self.through)
        self.assertFalse(grip.isVisible())
        self.assertEqual(texts(self.small._inner), [REPLY])
        QTest.mouseClick(self.small.mini, Qt.LeftButton)
        self.assertEqual(self.small.shape, SENTENCE)
        self.assertTrue(self.through and grip.isVisible())

    def test_the_handle_drags_the_window_and_the_place_is_remembered(self) -> None:
        moved = []
        for look in ("one-sentence", "small-sign"):
            self.start(look)
            self.window.on_moved = lambda x, y: moved.append((x, y))
            self.window.set_place(DROPPED, (100, 60))
            self.reply()
            grip = self.small.grip
            QTest.mousePress(grip, Qt.LeftButton, Qt.NoModifier, QPoint(20, 10))
            QTest.mouseMove(grip, QPoint(60, 40))
            QTest.mouseRelease(grip, Qt.LeftButton, Qt.NoModifier, QPoint(20, 10))  # the handle came along
            self.assertEqual(moved[-1], (140, 90), look)
            self.assertNotEqual(self.small.shape, CARD, look)  # a drag is not a click
            self.assertEqual(grip.pos(), self.small.pos() + QPoint(GLOW, GLOW))
            self.window.end_replies()
            self.assertFalse(grip.isVisible())
            self.reply(name="m2")
            self.assertEqual((self.small.x(), self.small.y()), (140, 90))

    def pull(self, part: QWidget, at: QPoint | None = None) -> tuple[int, int]:
        """Drags with the mouse from the middle of a part. Returns how far the window went."""
        before, at = self.small.pos(), at or part.rect().center()
        QTest.mousePress(part, Qt.LeftButton, Qt.NoModifier, at)
        for step in (1, 8, 40):  # the window comes along, so the mouse is `step` further on it each time
            QTest.mouseMove(part, at + QPoint(step, step // 2))
        QTest.mouseRelease(part, Qt.LeftButton, Qt.NoModifier, at)
        way = self.small.pos() - before
        return way.x(), way.y()

    def test_every_look_is_moved_by_all_its_parts_and_remembers_the_place(self) -> None:
        for look in LOOKS:
            for asked in (False, True):
                self.start(look)
                moved, opened = [], []
                self.window.on_moved = lambda x, y: moved.append((x, y))
                self.small.open_full.connect(lambda: opened.append(1))
                self.window.set_place(DROPPED, (100, 60))
                self.reply()
                self.speak(SECOND)
                if asked:
                    self.ask(choices=FOUR)
                small = self.small
                if small.shape != CARD:
                    parts = {"handle": small.grip}
                elif look == NOW:
                    parts = {"header": small.header, "dots": small.dots, "wave": small.wave}
                else:  # the small wave took the press and did nothing with it
                    parts = {"header": small.header, "dots": small.dots, "small wave": small.mini, "task": small.about}
                if asked:
                    parts["around the buttons"] = small._pinned
                if small.shape == CARD and small._reply is not None:
                    parts["the text that is read"] = small._reply
                for name, part in parts.items():
                    with self.subTest(f"{look}, question {asked}: {name}"):
                        shape, at = small.shape, QPoint(2, 2) if name == "around the buttons" else None
                        way = self.pull(part, at)
                        self.assertGreater(way[0], 30)
                        self.assertGreater(way[1], 15)
                        self.assertEqual(moved[-1], (small.x(), small.y()))
                        self.assertEqual((small.place, small.shape, opened), (DROPPED, shape, []))  # no click
                        self.speak("That is all.")
                        self.assertEqual(moved[-1], (small.x(), small.y()))  # nothing pulls it back
                        self.speak(SECOND)

    def test_it_shows_where_it_is_held(self) -> None:
        for look in LOOKS:
            self.start(look)
            self.reply()
            small = self.small
            dots = {SENTENCE: small.strip_dots, SIGN: small.sign_dots}.get(small.shape, small.dots)
            self.assertTrue(dots.isVisible(), look)
            held = small.grip if small.shape != CARD else small.header
            self.assertEqual(held.cursor().shape(), Qt.SizeAllCursor, look)
            self.assertTrue(held.testAttribute(Qt.WA_AlwaysShowToolTips) or small.testAttribute(Qt.WA_AlwaysShowToolTips))
            if small.shape != CARD:
                self.assertIn("Drag to move", small.grip.toolTip())
                self.assertTrue(small.grip.geometry().contains(dots.mapToGlobal(dots.rect().center())))
            inside = small.geometry().center()
            with patch.object(assistant_window.QCursor, "pos", return_value=inside), patch.object(assistant_window.QToolTip, "showText") as tip:
                for _ in range(20):
                    small._show_the_handle()
                self.assertTrue(dots.lit, look)
                self.assertEqual(tip.call_count, 1 if small.shape == SENTENCE else 0, look)  # once, where clicks go through
            with patch.object(assistant_window.QCursor, "pos", return_value=QPoint(-500, -500)):
                small._show_the_handle()
            self.assertFalse(dots.lit, look)
            self.window.end_replies()
            self.assertFalse(small._pointing.isActive())

    def test_text_can_still_be_selected_when_nobody_reads_it(self) -> None:
        self.start("slim")
        self.reply(silent=True)
        self.assertEqual(self.pull(self.small._reply), (0, 0))
        self.assertTrue(self.small._reply.hasSelectedText())

    def test_a_click_on_the_large_wave_still_opens_the_large_window(self) -> None:
        self.reply()
        place = self.small.place
        QTest.mouseClick(self.small.wave, Qt.LeftButton)
        self.assertTrue(self.window.full.isVisible())
        self.assertEqual(self.small.place, place)

    def test_the_slim_window_shows_four_whole_lines(self) -> None:
        self.start("slim")
        self.reply()
        line = self.small._reply.fontMetrics().lineSpacing()
        self.assertEqual(self.small._scroll.height(), 4 * line + 4)
        before = self.small.height()
        self.speak("That is all.")
        self.assertGreater(self.small._scroll.verticalScrollBar().value(), 0)
        self.assertEqual((self.small._scroll.verticalScrollBar().value() - self.small._reply.y()) % line, 0)
        self.assertFalse(self.through)
        QTest.mouseClick(self.small.mini, Qt.LeftButton)
        self.assertGreater(self.small.height(), before)

    def test_the_sign_opens_while_the_mouse_is_there(self) -> None:
        self.start("small-sign")
        self.reply()
        self.assertEqual((self.small.shape, self.small.sign_about.whole), (SIGN, "Start page"))
        self.assertLess(self.small.height() - 2 * GLOW, 40)
        self.small.grip.rested.emit()
        self.assertEqual(self.small.shape, CARD)
        self.assertIn(REPLY, texts(self.small._inner))
        with patch.object(assistant_window.QCursor, "pos", return_value=self.small.geometry().center()):
            self.small._look_for_mouse()
        self.assertEqual(self.small.shape, CARD)
        self.assertFalse(self.small._timer.isActive())  # it is being read
        with patch.object(assistant_window.QCursor, "pos", return_value=QPoint(-500, -500)):
            self.small._look_for_mouse()
        self.assertEqual(self.small.shape, SIGN)
        self.assertFalse(self.small._mouse.isActive())
        QTest.mouseClick(self.small.grip, Qt.LeftButton)  # a click keeps it open
        self.assertEqual(self.small.shape, CARD)
        self.assertFalse(self.small._mouse.isActive())

    def test_a_click_keeps_what_the_mouse_opened(self) -> None:
        self.start("small-sign")
        self.reply()
        away, there = QPoint(-500, -500), self.small.geometry().center()
        for part in (self.small.mini, self.small.header):
            self.small.grip.rested.emit()
            QTest.mouseClick(part, Qt.LeftButton)
            self.assertTrue(self.small.opened)
            self.assertEqual((self.small.shape, self.small._mouse.isActive()), (CARD, False))
            self.assertIsNone(self.small._grab)  # nothing thinks it is still being dragged
            with patch.object(assistant_window.QCursor, "pos", return_value=there):
                QTest.mouseClick(self.small.mini, Qt.LeftButton)  # close it, with the mouse still there
            self.assertEqual((self.small.shape, self.small.opened), (CARD, False))
            with patch.object(assistant_window.QCursor, "pos", return_value=away):
                self.small._look_for_mouse()
            self.assertEqual(self.small.shape, SIGN)

    def test_a_new_sentence_does_not_pull_the_window_out_of_the_hand(self) -> None:
        self.start("one-sentence")
        self.window.set_place(DROPPED, (100, 60))
        self.reply()
        grip = self.small.grip
        QTest.mousePress(grip, Qt.LeftButton, Qt.NoModifier, QPoint(20, 10))
        QTest.mouseMove(grip, QPoint(60, 40))
        self.speak(SECOND)
        self.assertEqual((self.small.x(), self.small.y()), (140, 90))
        QTest.mouseRelease(grip, Qt.LeftButton, Qt.NoModifier, QPoint(20, 10))
        self.speak("That is all.")
        self.assertEqual((self.small.x(), self.small.y()), (140, 90))

    def test_a_question_opens_by_itself_with_every_button_in_every_look(self) -> None:
        for look in LOOKS:
            with self.subTest(look):
                self.start(look)
                self.ask(choices=FOUR)  # two rows, and no window was open: the second row was cut off
                self.in_sight()
                self.assertTrue(any("Apply both fixes" in text for text in texts(self.small)))

    def test_a_question_comes_over_a_spoken_reply(self) -> None:
        for look in SMALLER:
            with self.subTest(look):
                self.start(look)
                self.reply()
                self.speak(SECOND)
                self.ask(choices=FOUR)
                self.in_sight()
                shown = texts(self.small._inner)
                self.assertNotIn(REPLY, shown)
                self.assertEqual(SECOND in shown, look != "small-sign")
                self.speak("That is all.")
                self.assertEqual("That is all." in texts(self.small._inner), look != "small-sign")
                QTest.mouseClick(self.small.mini, Qt.LeftButton)
                self.assertIn(REPLY, texts(self.small._inner))
                self.in_sight()
                QTest.mouseClick(self.small.mini, Qt.LeftButton)
                self.store.set_board(board())  # answered: the voice goes on
                self.assertEqual(self.small.shape, LOOKS[look].small)

    def test_without_a_voice_the_whole_text_is_there(self) -> None:
        for look in SMALLER:
            with self.subTest(look):
                self.start(look)
                self.reply(silent=True)  # text only
                self.assertEqual(self.small.shape, CARD)
                self.assertIn(REPLY, texts(self.small._inner))
                self.assertFalse(self.small.follower.whole_lines)
                self.window.end_replies()
                self.reply()
                self.assertEqual(self.small.shape, LOOKS[look].small)
                self.window.set_voice(False)  # muted in the middle
                self.assertTrue(self.small.whole)
                self.assertEqual(self.small.shape, CARD)
                self.window.set_voice(True)
                self.assertEqual(self.small.shape, LOOKS[look].small)

    def test_a_voice_that_never_comes_does_not_hide_the_reply(self) -> None:
        self.start("one-sentence")
        self.reply()
        self.window._heard.timeout.emit()
        self.assertEqual(self.small.shape, SENTENCE)  # it is still being made
        self.window.voice_busy = lambda: False
        self.window._heard.timeout.emit()
        self.assertEqual(self.small.shape, CARD)
        self.start("one-sentence")
        self.reply()
        self.speak(FIRST)
        self.window.voice_busy = lambda: False
        self.window._heard.timeout.emit()
        self.assertEqual(self.small.shape, SENTENCE)

    def test_another_look_counts_at_once(self) -> None:
        self.reply()
        self.speak(SECOND)
        for look, each in list(LOOKS.items()) * 2:
            self.window.set_look(look)
            self.assertEqual(self.small.shape, each.small, look)
            self.assertEqual(self.through, each.small != CARD, look)
            self.assertEqual(self.small.grip.isVisible(), each.small != CARD, look)
            self.assertTrue(self.window.showing_reply)
        self.window.set_look("nonsense")
        self.assertEqual(self.small.look, NOW)
        self.window.end_replies()
        self.assertFalse(self.small.isVisible() or self.small.grip.isVisible())

    def test_what_was_opened_is_small_again_the_next_time(self) -> None:
        self.start("small-sign")
        self.reply()
        QTest.mouseClick(self.small.grip, Qt.LeftButton)
        self.window.end_replies()
        self.reply(name="m2")
        self.assertEqual(self.small.shape, SIGN)

    def test_arabic_and_english_in_one_text(self) -> None:
        self.assertEqual(first_sentence(ARABIC), "خلصت الصفحة الجديدة.")
        self.start("one-sentence")
        self.reply(ARABIC)
        self.assertIn('dir="rtl"', super(type(self.small.said), self.small.said).text())
        self.start("small-sign")
        self.window.show_reply(ARABIC, {"task": "صفحة البداية"})
        self.assertEqual(self.small.sign_about.layoutDirection(), Qt.RightToLeft)

    def test_it_opens_on_the_screen_also_from_its_edge(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.start("small-sign")
        self.window.set_place(DROPPED, (screen.right() - 150, screen.bottom() - 60))
        self.reply()
        spot = self.small.pos()
        QTest.mouseClick(self.small.grip, Qt.LeftButton)
        self.assertTrue(screen.contains(self.small.geometry().adjusted(GLOW, GLOW, -GLOW, -GLOW)))
        self.small.toggle()
        self.assertEqual(self.small.pos(), spot)

    def test_the_sign_that_it_listens_is_never_covered(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        sign = QWidget(None, Qt.Tool | Qt.FramelessWindowHint)
        self.addCleanup(sign.close)
        panel = lambda: self.small.geometry().adjusted(GLOW, GLOW, -GLOW, -GLOW)
        for look in LOOKS:
            for place, top in (("Top centre", screen.top() + 12), ("Bottom centre", screen.bottom() - 38)):
                with self.subTest(f"{look}, {place}"):
                    self.start(look)
                    self.small.keep_clear_of(QWidget(), sign)  # the sign of a recording and the small one
                    self.window.set_place(place)
                    sign.setGeometry(screen.center().x() - 60, top, 120, 26)
                    sign.show()
                    self.reply()
                    self.assertFalse(panel().intersects(sign.geometry()))
                    self.assertTrue(screen.contains(panel()))
                    sign.hide()
                    self.window.end_replies()
                    self.reply(name="m2")  # nobody listens: at its place again
                    self.assertTrue(panel().intersects(sign.geometry()))
                    sign.show()  # switched on while a reply is there
                    app.processEvents()
                    self.assertFalse(panel().intersects(sign.geometry()))
                    sign.hide()

    def test_the_waves_show_who_is_talking(self) -> None:
        for look, wave in (("one-sentence", "strip_wave"), ("slim", "mini"), ("small-sign", "sign_wave")):
            self.start(look)
            self.reply()
            shown = getattr(self.small, wave)
            with patch("robot_view.animations_on", return_value=True):
                self.window.set_talking(True)
                self.assertTrue(shown.isVisible() and shown.moving, look)
                self.window.set_effects(False)
                self.assertFalse(shown.moving, look)


class PickerTest(unittest.TestCase):
    def test_all_looks_with_a_picture_and_the_words_of_the_chosen_one(self) -> None:
        picker, picked = LookPicker("slim"), []
        picker.picked.connect(picked.append)
        self.assertEqual([button.look.name for button in picker.buttons.values()], ["Now", "One sentence", "Slim window", "Only a small sign"])
        self.assertTrue(picker.buttons["slim"].isChecked())
        picker.resize(600, 220)
        picker.show()
        QTest.mouseClick(picker.buttons["one-sentence"], Qt.LeftButton)
        self.assertEqual(picked, ["one-sentence"])
        self.assertIn("Clicks go through", picker.note.text())
        self.assertFalse(picker.grab().isNull())
        picker.show_look("nonsense")
        self.assertTrue(picker.buttons[NOW].isChecked())
        self.assertEqual(picked, ["one-sentence"])
        picker.hide()


if __name__ == "__main__":
    unittest.main()
