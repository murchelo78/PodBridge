from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.artwork.covers import prepare_cover_jpeg
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import fit_button, label

_ICON = 56


class ArtworkPage(QWidget):
    """Albums on the iPod without a cover picture: find one (tags, then optionally online), preview, save."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.needs: list = []
        self._scanning = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.smart_artwork"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        root.addLayout(head)
        root.addWidget(label(tr("artwork.intro"), "muted", wrap=True))
        bar = QHBoxLayout()
        self.scan_btn = QPushButton(tr("artwork.scan"))
        self.find_btn = QPushButton(tr("artwork.find"))
        self.find_btn.setProperty("primary", True)
        self.file_btn = QPushButton(tr("artwork.choose_file"))
        self.save_btn = QPushButton(tr("artwork.save"))
        self.save_btn.setProperty("primary", True)
        for b in (self.scan_btn, self.find_btn, self.file_btn):
            fit_button(b)
            bar.addWidget(b)
        bar.addStretch()
        fit_button(self.save_btn)
        bar.addWidget(self.save_btn)
        root.addLayout(bar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", tr("songs.col.album"), tr("songs.col.artist"),
                                              tr("artwork.col.source"), tr("device_library.col.path")])
        self.table.setIconSize(QSize(_ICON, _ICON))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(_ICON + 8)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, _ICON + 12)
        for c in (1, 2, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.scan_btn.clicked.connect(self._scan)
        self.find_btn.clicked.connect(self._find)
        self.file_btn.clicked.connect(self._choose_file)
        self.save_btn.clicked.connect(self._save)
        controller.artwork_ready.connect(self._on_ready)
        controller.artwork_saved.connect(lambda _n: self.controller.scan_artwork())
        controller.device_library_ready.connect(lambda _u: self._after_library_scan())
        controller.active_device_changed.connect(lambda _d: self._reset())
        self._buttons()

    # ---- hooks (overridden in tests)
    def confirm_online(self) -> bool:
        return QMessageBox.question(self, tr("artwork.online_title"), tr("artwork.online_body")) == QMessageBox.StandardButton.Yes

    def pick_image(self) -> Path | None:
        f, _ = QFileDialog.getOpenFileName(self, tr("artwork.choose_file"), "", "Images (*.jpg *.jpeg *.png)")
        return Path(f) if f else None

    # ---- flow
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self.needs and self.controller.active_device() is not None and not self.controller.artwork_busy():
            self._scan()

    def _reset(self) -> None:
        self.needs = []
        self._fill()

    def _after_library_scan(self) -> None:
        if self.isVisible() and not self.needs:
            self.controller.scan_artwork()

    def _scan(self) -> None:
        if self.controller.active_device() is None:
            self.status.setText(tr("device_library.no_device"))
            return
        self._scanning = True
        self.status.setText(tr("artwork.scanning"))
        self.controller.scan_artwork()
        self._buttons()

    def _targets(self) -> list:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.needs[r] for r in rows] if rows else list(self.needs)

    def _find(self) -> None:
        targets = [n for n in self._targets() if not n.data]
        if not targets:
            return
        online = self.confirm_online()
        self.status.setText(tr("artwork.searching", done=0, total=len(targets)))
        self.controller.find_artwork(targets, online)
        self._buttons()

    def _choose_file(self) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        path = self.pick_image()
        if path is None:
            return
        try:
            data = prepare_cover_jpeg(path.read_bytes())
        except Exception as exc:  # noqa: BLE001 - not an image / unreadable
            self.controller.message.emit(tr("artwork.bad_image", error=str(exc)))
            return
        for r in rows:
            self.needs[r].data, self.needs[r].source = data, "file"
        self._fill()

    def _save(self) -> None:
        ready = [n for n in self.needs if n.data]
        if ready:
            self.controller.save_artwork(ready)
            self._buttons()

    def _on_ready(self, needs) -> None:
        self._scanning = False
        if needs is None:
            self.status.setText("")
        else:
            self.needs = needs
        self._fill()

    def _buttons(self) -> None:
        busy = self.controller.artwork_busy()
        device = self.controller.active_device() is not None
        self.scan_btn.setEnabled(device and not busy)
        self.find_btn.setEnabled(device and not busy and any(not n.data for n in self.needs))
        self.file_btn.setEnabled(device and not busy and bool(self.needs))
        self.save_btn.setEnabled(device and not busy and any(n.data for n in self.needs))

    def _fill(self) -> None:
        self.table.setRowCount(len(self.needs))
        for r, n in enumerate(self.needs):
            icon_item = QTableWidgetItem()
            if n.data:
                pm = QPixmap()
                pm.loadFromData(n.data)
                icon_item.setIcon(QIcon(pm.scaled(_ICON, _ICON, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)))
            self.table.setItem(r, 0, icon_item)
            state = tr(f"artwork.source.{n.source}") if n.data else (n.error or (tr("artwork.source.none") if n.searched else "–"))
            for c, text in ((1, n.album), (2, n.artist), (3, state), (4, n.folder)):
                self.table.setItem(r, c, QTableWidgetItem(text))
        found = sum(1 for n in self.needs if n.data)
        self.status.setText(tr("artwork.summary", missing=len(self.needs), found=found) if self.needs
                            else (tr("artwork.scanning") if self._scanning else
                                  tr("artwork.none_missing") if self.controller.active_device() else ""))
        self._buttons()
