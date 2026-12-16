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
from podbridge.ui.widgets.system_tabs import SystemTabs
from podbridge.video_engine.rockbox_video import QUALITY


class VideosPage(QWidget):
    """Videos for Rockbox iPods: pick or drop files, PodBridge converts them and copies them to /Videos."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._rows: list = []
        self._filling_dest = False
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
        self.tabs = SystemTabs()
        self.tabs.changed.connect(self._system_changed)
        root.addWidget(self.tabs)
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
        self.dest_label = label(tr("videos.dest"), "muted")
        self.dest = QComboBox()  # kept for the remembered destination; the tabs above choose it now
        self.dest.currentIndexChanged.connect(self._dest_changed)
        self.dest.hide()
        self.dest_label.hide()
        bar.addStretch()
        root.addLayout(bar)
        root.addWidget(label(tr("videos.on_ipod"), "title2"))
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
        self.delete_btn = QPushButton(tr("videos.delete"))
        self.delete_btn.clicked.connect(self._delete)
        fit_button(self.delete_btn)
        foot.addWidget(self.delete_btn)
        foot.addStretch()
        root.addLayout(foot)
        controller.videos_changed.connect(self.reload)
        controller.apple_db_ready.connect(lambda _uid: self.reload())
        controller.active_device_changed.connect(lambda _d: self._device_changed())
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.device_videos(device.uid) is None:
            self.controller.scan_device_videos()
        self._ensure_apple_db()

    def _ensure_apple_db(self) -> None:
        device = self.controller.active_device()
        if device is not None and self.controller.apple_db(device.uid) is None and self.controller.has_apple_db(device):
            self.controller.read_apple_db()

    def _device_changed(self) -> None:
        self.reload()
        self.controller.scan_device_videos()
        if self.isVisible():
            self._ensure_apple_db()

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

    def _system_changed(self, system: str) -> None:
        device = self.controller.active_device()
        values = {o.value for o in self.controller.video_options(device)} if device is not None else set()
        if system in values:  # the tab decides where new videos go
            self.controller.ctx.settings.set("video_destination", system)
        self.reload()

    def _dest_changed(self, _i: int) -> None:
        if self._filling_dest or self.dest.currentData() is None:
            return
        self.controller.ctx.settings.set("video_destination", self.dest.currentData())

    def _fill_destinations(self, device) -> None:
        options = self.controller.video_options(device) if device is not None else ()
        self._filling_dest = True
        try:
            self.dest.clear()
            for o in options:
                self.dest.addItem(tr(f"videos.dest.{o.value}"), o.value)
            current = self.controller.video_destination(device) if device is not None else None
            if current is not None:
                self.dest.setCurrentIndex(max(0, self.dest.findData(current.value)))
        finally:
            self._filling_dest = False
        values = {o.value for o in options}
        self.tabs.set_available(rockbox="rockbox" in values or "both" in values or not values,
                                apple="apple" in values or "both" in values)

    def reload(self) -> None:
        device = self.controller.active_device()
        self._fill_destinations(device)
        vids = self.controller.device_videos(device.uid) if device else None
        apple = self.controller.apple_videos(device.uid) if device else []
        # (system, title, size, path, key): Rockbox videos are files in /Videos, Apple ones are database entries
        if self.tabs.current == "rockbox":
            self._rows = [("rockbox", v.rel.rpartition("/")[2], v.size, v.rel, v.rel) for v in vids or []]
        else:
            self._rows = [("apple", t.display_title, t.size, t.location.strip(":").replace(":", "/"), t.id) for t in apple]
        self.table.setRowCount(len(self._rows))
        for r, (system, name, size, path, _key) in enumerate(self._rows):
            for c, text in enumerate((name, format_bytes(size), path)):
                item = QTableWidgetItem(text)
                if c == 1:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r, c, item)
        self.add_btn.setEnabled(device is not None)
        self.delete_btn.setEnabled(bool(self._rows))
        if device is None:
            self.status.setText(tr("device_library.no_device"))
        elif vids is None and not apple:
            self.status.setText(tr("device_library.not_scanned"))
        else:
            self.status.setText(tr("videos.count", count=len(self._rows), size=format_bytes(sum(r[2] for r in self._rows))))

    def _delete(self) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        rockbox = [self._rows[r][4] for r in rows if self._rows[r][0] == "rockbox"]
        apple = [self._rows[r][4] for r in rows if self._rows[r][0] == "apple"]
        device = self.controller.active_device()
        if apple and device is not None:
            problem = self.controller.apple_db_problem(device)
            if problem is not None:
                self.controller.message.emit(tr("apple_db.delete_locked", error=problem))
                return
        if rockbox and not self.confirm(tr("cleanup.confirm_selected", count=len(rockbox))):
            return
        if apple and not self.confirm(tr("apple_db.confirm_delete", count=len(apple))):
            return
        if rockbox:
            self.controller.delete_device_videos(rockbox)
        if apple:
            self.controller.delete_apple_tracks(apple)
