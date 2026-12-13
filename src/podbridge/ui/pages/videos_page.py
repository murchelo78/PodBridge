from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.music_library.scanner import VIDEO_EXTENSIONS
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.widgets.basic import fit_button, label
from podbridge.video_engine.rockbox_video import QUALITY


class VideosPage(QWidget):
    """Videos for Rockbox iPods: pick or drop files, PodBridge converts them and copies them to /Videos."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._rows: list = []
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.videos"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        self.refresh_btn = QPushButton(tr("device_library.refresh"))
        self.refresh_btn.clicked.connect(controller.scan_device_videos)
        head.addWidget(self.refresh_btn)
        root.addLayout(head)
        root.addWidget(label(tr("videos.intro"), "muted", wrap=True))
        bar = QHBoxLayout()
        self.add_btn = QPushButton(tr("videos.add"))
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self._add)
        fit_button(self.add_btn)
        bar.addWidget(self.add_btn)
        bar.addWidget(label(tr("videos.quality"), "muted"))
        self.quality = QComboBox()
        for q in QUALITY:
            self.quality.addItem(tr(f"videos.quality.{q}"), q)
        self.quality.setCurrentIndex(max(0, self.quality.findData(controller.ctx.settings.get("video_quality"))))
        self.quality.currentIndexChanged.connect(
            lambda _i: controller.ctx.settings.set("video_quality", self.quality.currentData()))
        bar.addWidget(self.quality)
        bar.addStretch()
        root.addLayout(bar)
        root.addWidget(label(tr("videos.on_ipod"), "title2"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("songs.col.title"), tr("device_library.col.size"), tr("device_library.col.path")])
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
        self.delete_btn = QPushButton(tr("videos.delete"))
        self.delete_btn.clicked.connect(self._delete)
        fit_button(self.delete_btn)
        foot.addWidget(self.delete_btn)
        foot.addStretch()
        root.addLayout(foot)
        controller.videos_changed.connect(self.reload)
        controller.active_device_changed.connect(lambda _d: self._device_changed())
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.device_videos(device.uid) is None:
            self.controller.scan_device_videos()

    def _device_changed(self) -> None:
        self.reload()
        self.controller.scan_device_videos()

    def confirm(self, text: str) -> bool:
        """Ask before deleting. Overridable in tests."""
        box = QMessageBox(QMessageBox.Icon.Warning, tr("cleanup.title"), text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def pick_files(self) -> list[Path]:
        """File dialog. Overridable in tests."""
        pattern = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(self, tr("videos.add"), "", f"{tr('nav.videos')} ({pattern})")
        return [Path(f) for f in files]

    def _add(self) -> None:
        paths = self.pick_files()
        if not paths:
            return
        self.controller.message.emit(self.controller._start_video_if_possible(paths))

    def reload(self) -> None:
        device = self.controller.active_device()
        vids = self.controller.device_videos(device.uid) if device else None
        self._rows = vids or []
        self.table.setRowCount(len(self._rows))
        for r, v in enumerate(self._rows):
            name = v.rel.rpartition("/")[2]
            for c, text in enumerate((name, format_bytes(v.size), v.rel)):
                item = QTableWidgetItem(text)
                if c == 1:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r, c, item)
        self.add_btn.setEnabled(device is not None)
        self.delete_btn.setEnabled(bool(self._rows))
        if device is None:
            self.status.setText(tr("device_library.no_device"))
        elif vids is None:
            self.status.setText(tr("device_library.not_scanned"))
        else:
            self.status.setText(tr("videos.count", count=len(self._rows), size=format_bytes(sum(v.size for v in self._rows))))

    def _delete(self) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        if self.confirm(tr("cleanup.confirm_selected", count=len(rows))):
            self.controller.delete_device_videos([self._rows[r].rel for r in rows])
