from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from podbridge.localization.i18n import tr
from podbridge.ui.widgets.basic import fit_button


class SystemTabs(QWidget):
    """Two toggle buttons, Rockbox and Apple firmware, that split a page into one view per system."""

    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.current = "rockbox"
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.buttons = {"rockbox": QPushButton(tr("system.rockbox")), "apple": QPushButton(tr("system.apple"))}
        for name, b in self.buttons.items():
            b.setCheckable(True)
            fit_button(b)
            row.addWidget(b)
            b.clicked.connect(lambda _=False, n=name: self.select(n))
        row.addStretch()
        self.buttons["rockbox"].setChecked(True)

    def select(self, name: str) -> None:
        if not self.buttons[name].isEnabled():
            self.buttons[name].setChecked(False)
            self.buttons[self.current].setChecked(True)
            return
        for n, b in self.buttons.items():
            b.setChecked(n == name)
        if name != self.current:
            self.current = name
            self.changed.emit(name)

    def set_available(self, *, rockbox: bool, apple: bool, apple_tip: str = "") -> None:
        """Enable or disable the buttons; moves to the other system when the current one is gone."""
        self.buttons["rockbox"].setEnabled(rockbox)
        self.buttons["apple"].setEnabled(apple)
        self.buttons["apple"].setToolTip(apple_tip if not apple else "")
        if not self.buttons[self.current].isEnabled():
            other = "apple" if self.current == "rockbox" else "rockbox"
            if self.buttons[other].isEnabled():
                self.select(other)
