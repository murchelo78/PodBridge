from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from podbridge.localization.i18n import tr


class TrackPickerDialog(QDialog):
    """Tick tracks from what is on the iPod. ``tracks`` are DeviceTrack objects."""

    def __init__(self, tracks: list, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("playlists.pick_title"))
        self.resize(640, 520)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("songs.search"))
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self._items: list[tuple[QListWidgetItem, str, str]] = []
        for t in tracks:
            text = f"{t.artist or '?'} - {t.display_title}" + (f"  ({t.album})" if t.album else "")
            item = QListWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
            self._items.append((item, t.rel, f"{text} {t.rel}".casefold()))
        layout.addWidget(self.list, 1)
        self.search.textChanged.connect(self._filter)
        buttons = QDialogButtonBox()
        ok = buttons.addButton(tr("playlists.add_selected"), QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setProperty("primary", True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _filter(self, text: str) -> None:
        words = text.casefold().split()
        for item, _rel, hay in self._items:
            item.setHidden(not all(w in hay for w in words))

    def selected_rels(self) -> list[str]:
        return [rel for item, rel, _h in self._items if item.checkState() == Qt.CheckState.Checked]
