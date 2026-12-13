from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QListWidget,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.core import paths as app_paths
from podbridge.localization.i18n import tr
from podbridge.playlists import device_playlists as dp
from podbridge.playlists.m3u import PlaylistEntry
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_duration
from podbridge.ui.widgets.basic import fit_button, label
from podbridge.ui.widgets.track_picker import TrackPickerDialog


class PlaylistsPage(QWidget):
    """Playlists stored on the iPod (/Playlists/*.m3u8): view, create, add/remove/reorder tracks, delete."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._items: list[dp.PlaylistItem] = []
        self._current: dp.PlaylistFile | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.playlists"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        self.new_btn = QPushButton(tr("playlists.new"))
        self.new_btn.setProperty("primary", True)
        self.new_btn.clicked.connect(self._new)
        head.addWidget(self.new_btn)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.list = QListWidget()
        self.list.setFixedWidth(260)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.currentRowChanged.connect(self._selected)
        body.addWidget(self.list)
        right = QVBoxLayout()
        title_row = QHBoxLayout()
        self.title = label("", "title2")
        title_row.addWidget(self.title, 1)
        right.addLayout(title_row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", tr("songs.col.title"), tr("device_library.col.path"), tr("songs.col.duration")])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        right.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton(tr("playlists.add_tracks"))
        self.remove_btn = QPushButton(tr("playlists.remove"))
        self.up_btn = QPushButton(tr("playlists.up"))
        self.down_btn = QPushButton(tr("playlists.down"))
        self.delete_btn = QPushButton(tr("playlists.delete"))
        self.add_btn.clicked.connect(self._add_tracks)
        self.remove_btn.clicked.connect(self._remove)
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.delete_btn.clicked.connect(self._delete)
        for b in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn, self.delete_btn):
            fit_button(b)
        title_row.addWidget(self.delete_btn)
        for b in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn):
            row.addWidget(b)
        row.addStretch()
        right.addLayout(row)
        body.addLayout(right, 1)
        root.addLayout(body, 1)

        controller.active_device_changed.connect(lambda _d: self.reload())
        controller.playlists_changed.connect(self.reload)
        controller.device_library_ready.connect(lambda _u: self._show())
        self.reload()

    # ---- hooks (overridden in tests)
    def ask_name(self) -> str | None:
        name, ok = QInputDialog.getText(self, tr("playlists.new"), tr("playlists.name"))
        return name.strip() if ok and name.strip() else None

    def confirm_delete(self, name: str) -> bool:
        return QMessageBox.question(self, tr("playlists.delete"), tr("playlists.delete_confirm", name=name)) == QMessageBox.StandardButton.Yes

    def pick_tracks(self, tracks: list) -> list[str] | None:
        dlg = TrackPickerDialog(tracks, self)
        return dlg.selected_rels() if dlg.exec() == QDialog.DialogCode.Accepted else None

    # ---- helpers
    def _device(self):
        return self.controller.active_device()

    def _index(self) -> dict:
        device = self._device()
        return {t.rel: t for t in (self.controller.device_tracks(device.uid) or [])} if device else {}

    def reload(self) -> None:
        device = self._device()
        keep = self._current.name if self._current else None
        self.list.blockSignals(True)
        self.list.clear()
        playlists = dp.list_playlists(device) if device else []
        self._playlists = playlists
        for p in playlists:
            self.list.addItem(p.name)
        self.list.blockSignals(False)
        for b in (self.new_btn,):
            b.setEnabled(device is not None)
        self.status.setText(tr("playlists.count", count=len(playlists)) if device else tr("device_library.no_device"))
        idx = next((i for i, p in enumerate(playlists) if p.name == keep), 0 if playlists else -1)
        self.list.setCurrentRow(idx)
        self._selected(idx)

    def _selected(self, row: int) -> None:
        self._current = self._playlists[row] if 0 <= row < len(self._playlists) else None
        self._show()

    def _show(self) -> None:
        device = self._device()
        self.table.setRowCount(0)
        self._items = []
        has = self._current is not None and device is not None
        for b in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn, self.delete_btn):
            b.setEnabled(has)
        if not has:
            self.title.setText(tr("playlists.none"))
            return
        self.title.setText(self._current.name)
        try:
            self._items = dp.read_playlist(device, self._current)
        except OSError as exc:
            self.status.setText(str(exc))
            return
        index = self._index()
        self.table.setRowCount(len(self._items))
        for r, it in enumerate(self._items):
            t = index.get(it.rel)
            name = (t.display_title if t else None) or it.title or it.rel.rpartition("/")[2]
            if t and t.artist:
                name = f"{t.artist} - {name}"
            if not it.exists:
                name += "  " + tr("playlists.missing")
            cells = [str(r + 1), name, it.rel, format_duration(t.duration_s) if t and t.duration_s else ""]
            for c, text in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(text))

    def _save(self, name: str, items: list[dp.PlaylistItem], *, replace: bool) -> bool:
        device = self._device()
        try:
            self._current = dp.write_playlist(device, name, dp.entries_for(items, self._index()),
                                              app_paths.backup_dir(), replace=replace)
        except FileExistsError:
            self.status.setText(tr("playlists.exists", name=name))
            return False
        except OSError as exc:
            self.status.setText(tr("playlists.save_failed", error=str(exc)))
            return False
        self.reload()
        return True

    # ---- actions
    def _new(self) -> None:
        name = self.ask_name()
        if name:
            self._save(name, [], replace=False)

    def _add_tracks(self) -> None:
        device = self._device()
        tracks = self.controller.device_tracks(device.uid) if device else None
        if not tracks:
            self.status.setText(tr("playlists.scan_first"))
            self.controller.scan_device_library()
            return
        have = {i.rel for i in self._items}
        chosen = self.pick_tracks([t for t in tracks if t.rel not in have])
        if chosen and self._current:
            self._save(self._current.name, self._items + [dp.PlaylistItem(rel, None, True) for rel in chosen], replace=True)

    def _selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def _remove(self) -> None:
        rows = set(self._selected_rows())
        if rows and self._current:
            self._save(self._current.name, [it for n, it in enumerate(self._items) if n not in rows], replace=True)

    def _move(self, delta: int) -> None:
        rows = self._selected_rows()
        if len(rows) != 1 or not self._current:
            return
        r, to = rows[0], rows[0] + delta
        if 0 <= to < len(self._items):
            items = list(self._items)
            items[r], items[to] = items[to], items[r]
            if self._save(self._current.name, items, replace=True):
                self.table.selectRow(to)

    def _delete(self) -> None:
        if self._current and self.confirm_delete(self._current.name):
            dp.delete_playlist(self._current, app_paths.backup_dir())
            self._current = None
            self.reload()
