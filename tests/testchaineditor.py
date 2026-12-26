"""The fallback order editor: move, remove, add, and only what this PC can use."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QPushButton  # noqa: E402

from chain_editor import NOT_HERE, ChainEditor  # noqa: E402

app = QApplication.instance() or QApplication([])

AUSTIN = "Groq (English): Austin (male)"
MICHAEL = "Kokoro: Michael (American, male)"
ADAM = "Kokoro: Adam (American, male)"


class ChainEditorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.saved: list[list[str]] = []
        self.editor = ChainEditor([AUSTIN, MICHAEL, ADAM], [AUSTIN, MICHAEL], self.saved.append)

    def button(self, name: str, row: int = 0) -> QPushButton:
        found = [b for b in self.editor.findChildren(QPushButton) if b.accessibleName() == name and not b.isHidden()]
        return found[row]

    def menus(self) -> list[QComboBox]:
        return [menu for menu in self.editor.findChildren(QComboBox) if menu.parent() is self.editor and menu.isVisibleTo(self.editor)]

    def test_moving_one_down_changes_the_order_and_saves_it(self) -> None:
        self.button("Try this one later").click()
        self.assertEqual(self.saved[-1], [MICHAEL, AUSTIN])

    def test_adding_takes_the_next_unused_choice(self) -> None:
        [add] = [b for b in self.editor.findChildren(QPushButton) if b.text().endswith("Add a backup")]
        add.click()
        self.assertEqual(self.saved[-1], [AUSTIN, MICHAEL, ADAM])

    def test_removing_keeps_at_least_one(self) -> None:
        self.button("Take this one out of the list", 1).click()
        self.assertEqual(self.saved[-1], [AUSTIN])
        editor = ChainEditor([AUSTIN, MICHAEL], [AUSTIN], lambda chain: None)
        [remove] = [b for b in editor.findChildren(QPushButton) if b.accessibleName() == "Take this one out of the list"]
        self.assertFalse(remove.isEnabled())  # the last one stays: something must speak

    def test_a_choice_is_offered_once_across_rows(self) -> None:
        editor = ChainEditor([AUSTIN, MICHAEL, ADAM], [AUSTIN, MICHAEL], lambda chain: None)
        menus = [menu for menu in editor.findChildren(QComboBox)]
        first = [menus[0].itemText(i) for i in range(menus[0].count())]
        self.assertEqual(first, [AUSTIN, ADAM])

    def test_a_change_made_elsewhere_is_shown_and_not_reported_back(self) -> None:
        self.editor.show_chain([ADAM])
        self.assertEqual((self.editor.chain, self.saved), ([ADAM], []))
        self.assertEqual([menu.currentText() for menu in self.menus()][-1:], [ADAM])  # the old rows go with the next event

    def test_an_entry_no_longer_on_this_pc_is_shown_marked(self) -> None:
        editor = ChainEditor([MICHAEL], [AUSTIN, MICHAEL], lambda chain: None)
        menu = editor.findChildren(QComboBox)[0]
        self.assertEqual(menu.currentText(), AUSTIN + NOT_HERE)


if __name__ == "__main__":
    unittest.main()
