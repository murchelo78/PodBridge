from __future__ import annotations

import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.backup import device_backup as db
from podbridge.core import paths as app_paths
from podbridge.core.tasks import TaskState
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.widgets.basic import fit_button, label


class BackupPage(QWidget):
    """Backups of the iPod's small important files: create, browse, restore selected files, delete."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.snapshots: list[db.Snapshot] = []
        self._busy = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.backup"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        root.addLayout(head)
        root.addWidget(label(tr("backup.intro"), "muted", wrap=True))

        bar = QHBoxLayout()
        self.create_btn = QPushButton(tr("backup.create"))
        self.create_btn.setProperty("primary", True)
        self.restore_btn = QPushButton(tr("backup.restore"))
        self.delete_btn = QPushButton(tr("backup.delete"))
        self.open_btn = QPushButton(tr("backup.open_folder"))
        for b in (self.create_btn, self.restore_btn, self.delete_btn, self.open_btn):
            fit_button(b)
            bar.addWidget(b)
        bar.addStretch()
        root.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("backup.col_date"), tr("backup.col_files"), tr("backup.col_size")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._show_files)
        split.addWidget(self.table)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 0, 0, 0)
        rl.addWidget(label(tr("backup.files_title"), "muted"))
        self.files = QTableWidget(0, 2)
        self.files.setHorizontalHeaderLabels([tr("backup.col_files"), tr("backup.col_size")])
        self.files.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.files.verticalHeader().setVisible(False)
        self.files.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.files.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        rl.addWidget(self.files)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        root.addWidget(split, 1)
        self.empty = label("", "muted", wrap=True)
        root.addWidget(self.empty)

        self.create_btn.clicked.connect(self._create)
        self.restore_btn.clicked.connect(self._restore)
        self.delete_btn.clicked.connect(self._delete)
        self.open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_paths.backup_dir()))))
        controller.active_device_changed.connect(lambda _d: self.reload())
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.reload()

    # ------------------------------------------------------------------
    def confirm(self, text: str) -> bool:
        """Ask the user. Overridable in tests."""
        return QMessageBox.question(self, tr("nav.backup"), text) == QMessageBox.StandardButton.Yes

    def _device(self):
        return self.controller.active_device()

    def reload(self) -> None:
        device = self._device()
        self.table.setRowCount(0)
        self.files.setRowCount(0)
        self.snapshots = db.list_snapshots(device, app_paths.backup_dir()) if device else []
        for snap in self.snapshots:
            row = self.table.rowCount()
            self.table.insertRow(row)
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(snap.taken))
            self.table.setItem(row, 0, QTableWidgetItem(when))
            self.table.setItem(row, 1, QTableWidgetItem(str(len(snap.files))))
            self.table.setItem(row, 2, QTableWidgetItem(format_bytes(snap.total_bytes)))
        self.empty.setText("" if self.snapshots else tr("backup.none" if device else "backup.no_device"))
        if self.snapshots:
            self.table.selectRow(0)
        self._show_files()

    def _update_buttons(self) -> None:
        device = self._device() is not None
        has = bool(self.snapshots) and self.table.currentRow() >= 0
        self.create_btn.setEnabled(device and not self._busy)
        self.restore_btn.setEnabled(has and device and not self._busy)
        self.delete_btn.setEnabled(has and not self._busy)

    def _selected(self) -> db.Snapshot | None:
        row = self.table.currentRow()
        return self.snapshots[row] if 0 <= row < len(self.snapshots) else None

    def _show_files(self) -> None:
        self.files.setRowCount(0)
        snap = self._selected()
        if snap is not None:
            for rel, size in snap.files:
                row = self.files.rowCount()
                self.files.insertRow(row)
                item = QTableWidgetItem(rel)
                item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.files.setItem(row, 0, item)
                self.files.setItem(row, 1, QTableWidgetItem(format_bytes(size)))
        self._update_buttons()

    def _checked(self) -> list[str]:
        return [self.files.item(r, 0).text() for r in range(self.files.rowCount())
                if self.files.item(r, 0).checkState() == Qt.CheckState.Checked]

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self.status.setText(text)
        self._update_buttons()

    # ------------------------------------------------------------------ actions
    def _create(self) -> None:
        device = self._device()
        if device is None or self._busy:
            return
        self._set_busy(True, tr("backup.task_create"))

        def done(info) -> None:
            self._set_busy(False)
            if info.state is TaskState.SUCCEEDED:
                snap = info.result
                self.controller.message.emit(tr("backup.created", name=snap.name) if snap else tr("backup.unchanged"))
            else:
                self.controller.message.emit(tr("backup.failed", error=info.error or "?"))
            self.reload()

        self.controller.run_job(tr("backup.task_create"),
                                lambda _t: db.backup_device_metadata(device, app_paths.backup_dir(), force=True), done)

    def _restore(self) -> None:
        device, snap = self._device(), self._selected()
        if device is None or snap is None or self._busy:
            return
        rels = self._checked()
        if not rels:
            self.controller.message.emit(tr("backup.select_files"))
            return
        if not self.confirm(tr("backup.confirm_restore", count=len(rels))):
            return
        self._set_busy(True, tr("backup.task_restore"))

        def done(info) -> None:
            self._set_busy(False)
            if info.state is TaskState.SUCCEEDED:
                restored, errors, safety = info.result
                text = tr("backup.restored", count=restored)
                if errors:
                    text += " " + tr("backup.restore_errors", count=len(errors), error=errors[0])
                if safety:
                    text += " " + tr("backup.safety", name=safety.name)
                self.controller.message.emit(text)
            else:
                self.controller.message.emit(tr("backup.failed", error=info.error or "?"))
            self.reload()

        self.controller.run_job(tr("backup.task_restore"),
                                lambda _t: db.restore_files(device, snap, rels, app_paths.backup_dir()), done)

    def _delete(self) -> None:
        snap = self._selected()
        if snap is None or self._busy or not self.confirm(tr("backup.confirm_delete")):
            return
        try:
            db.delete_snapshot(snap, app_paths.backup_dir())
            self.controller.message.emit(tr("backup.deleted"))
        except (OSError, ValueError) as exc:
            self.controller.message.emit(tr("backup.failed", error=str(exc)))
        self.reload()
