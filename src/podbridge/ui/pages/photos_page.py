from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.photo_engine.rockbox_photos import PHOTO_EXTENSIONS
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.widgets.basic import fit_button, label
from podbridge.ui.widgets.system_tabs import SystemTabs


class PhotosPage(QWidget):
    """Photos for Rockbox iPods: pick pictures, PodBridge converts them and copies them to /Photos."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._rows: list = []
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.photos"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        self.refresh_btn = QPushButton(tr("device_library.refresh"))
        self.refresh_btn.clicked.connect(controller.scan_device_photos)
        head.addWidget(self.refresh_btn)
        root.addLayout(head)
        self.tabs = SystemTabs()
        self.tabs.changed.connect(self._system_changed)
        root.addWidget(self.tabs)
        self.intro = label(tr("photos.intro"), "muted", wrap=True)
        root.addWidget(self.intro)
        bar = QHBoxLayout()
        self.add_btn = QPushButton(tr("photos.add"))
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self._add)
        fit_button(self.add_btn)
        bar.addWidget(self.add_btn)
        bar.addStretch()
        root.addLayout(bar)
        root.addWidget(label(tr("photos.on_ipod"), "title2"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("songs.col.title"), tr("device_library.col.size"),
                                              tr("device_library.col.path")])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)
        foot = QHBoxLayout()
        self.delete_btn = QPushButton(tr("photos.delete"))
        self.delete_btn.clicked.connect(self._delete)
        fit_button(self.delete_btn)
        foot.addWidget(self.delete_btn)
        foot.addStretch()
        root.addLayout(foot)
        controller.photos_changed.connect(self.reload)
        controller.active_device_changed.connect(lambda _d: self._device_changed())
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.device_photos(device.uid) is None:
            self.controller.scan_device_photos()

    def _device_changed(self) -> None:
        self.reload()
        self.controller.scan_device_photos()

    def confirm(self, text: str) -> bool:
        """Ask before deleting. Overridable in tests."""
        box = QMessageBox(QMessageBox.Icon.Warning, tr("cleanup.title"), text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def pick_files(self) -> list[Path]:
        """File dialog. Overridable in tests."""
        pattern = " ".join(f"*{e}" for e in sorted(PHOTO_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(self, tr("photos.add"), "", f"{tr('nav.photos')} ({pattern})")
        return [Path(f) for f in files]

    def _system_changed(self, _system: str) -> None:
        self.reload()

    def _add(self) -> None:
        paths = self.pick_files()
        if paths:
            self.controller.message.emit(self.controller.send_photos(paths, self.tabs.current))

    def reload(self) -> None:
        device = self.controller.active_device()
        problem = self.controller.apple_photos_problem(device) if device else "-"
        self.tabs.set_available(rockbox=True, apple=problem is None, apple_tip=tr("photos.apple_unavailable", error=problem or ""))
        apple = self.tabs.current == "apple"
        self.intro.setText(tr("photos.intro_apple" if apple else "photos.intro"))
        if apple:
            pics = self.controller.apple_photos(device) if device else []
            self._rows = [("apple", p.name, p.size, f"Photo Database #{p.image_id}", p.image_id) for p in pics]
            photos = pics
        else:
            photos = self.controller.device_photos(device.uid) if device else None
            self._rows = [("rockbox", p.rel.rpartition("/")[2], p.size, p.rel, p.rel) for p in photos or []]
        self.table.setRowCount(len(self._rows))
        for r, (_system, name, size, path, _key) in enumerate(self._rows):
            for c, text in enumerate((name, format_bytes(size), path)):
                item = QTableWidgetItem(text)
                if c == 1:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r, c, item)
        self.add_btn.setEnabled(device is not None)
        self.delete_btn.setEnabled(bool(self._rows))
        if device is None:
            self.status.setText(tr("device_library.no_device"))
        elif photos is None:
            self.status.setText(tr("device_library.not_scanned"))
        else:
            self.status.setText(tr("photos.count", count=len(self._rows), size=format_bytes(sum(r[2] for r in self._rows))))

    def _delete(self) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        if not self.confirm(tr("cleanup.confirm_selected", count=len(rows))):
            return
        if self.tabs.current == "apple":
            self.controller.delete_apple_photos([self._rows[r][4] for r in rows])
        else:
            self.controller.delete_device_photos([self._rows[r][4] for r in rows])
