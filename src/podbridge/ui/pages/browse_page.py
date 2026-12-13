from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.music_library.repository import TrackRow
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_duration
from podbridge.ui.widgets.artwork import track_thumbnail
from podbridge.ui.widgets.basic import fit_button, label


class BrowsePage(QWidget):
    """Library grouped by album or by artist. Left: groups; right: their tracks.

    ``mode`` is "albums" or "artists". Sending to the iPod reuses the normal import/transfer flow, so nothing
    is overwritten and files already on the iPod are recognised and skipped.
    """

    def __init__(self, controller: Controller, mode: str) -> None:
        super().__init__()
        assert mode in ("albums", "artists")
        self.controller = controller
        self.mode = mode
        self._groups: dict[str, list[TrackRow]] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr(f"nav.{mode}"), "title"))
        head.addStretch()
        self.count = label("", "muted")
        head.addWidget(self.count)
        root.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("songs.search"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        root.addWidget(self.search)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.list = QListWidget()
        self.list.setIconSize(QSize(48, 48))
        self.list.setMinimumWidth(300)
        self.list.setMaximumWidth(420)
        self.list.currentItemChanged.connect(lambda *_: self._show())
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.title = label("", "title2")
        right.addWidget(self.title)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["#", tr("songs.col.title"), tr("songs.col.album") if mode == "artists" else tr("songs.col.artist"),
             tr("songs.col.duration")])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        right.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.send_btn = QPushButton(tr("browse.send"))
        self.send_btn.setProperty("primary", True)
        self.send_btn.clicked.connect(self._send)
        self.remove_btn = QPushButton(tr("songs.remove"))
        self.remove_btn.clicked.connect(self._remove)
        for b in (self.send_btn, self.remove_btn):
            fit_button(b)
            row.addWidget(b)
        row.addStretch()
        right.addLayout(row)
        body.addLayout(right, 1)
        root.addLayout(body, 1)

        controller.library_changed.connect(self.reload)
        controller.active_device_changed.connect(lambda _d: self._buttons())
        self.reload()

    # ---- hooks (overridden in tests)
    def confirm_remove(self, count: int) -> bool:
        return QMessageBox.question(self, tr("songs.remove"), tr("songs.remove_confirm", count=count)) == QMessageBox.StandardButton.Yes

    # ---- data
    def _key(self, t: TrackRow) -> str:
        if self.mode == "artists":
            return t.artist or tr("browse.unknown_artist")
        return f"{t.album or tr('browse.unknown_album')}\x1f{t.artist or tr('browse.unknown_artist')}"

    def reload(self) -> None:
        keep = self._current_key()
        groups: dict[str, list[TrackRow]] = defaultdict(list)
        for t in self.controller.ctx.library.all_tracks():
            groups[self._key(t)].append(t)
        self._groups = dict(sorted(groups.items(), key=lambda kv: kv[0].casefold()))
        self.list.blockSignals(True)
        self.list.clear()
        for key, tracks in self._groups.items():
            if self.mode == "albums":
                album, artist = key.split("\x1f")
                text = f"{album}\n{artist} · " + tr("browse.tracks", count=len(tracks))
            else:
                albums = {t.album for t in tracks}
                text = f"{key}\n" + tr("browse.artist_sub", albums=len(albums), count=len(tracks))
            item = QListWidgetItem(QIcon(track_thumbnail(tracks[0].path, 48)), text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setSizeHint(QSize(0, 60))
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.count.setText(tr("browse.count", count=len(self._groups)))
        self._filter(self.search.text())
        target = next((i for i in range(self.list.count()) if self.list.item(i).data(Qt.ItemDataRole.UserRole) == keep), 0)
        self.list.setCurrentRow(target if self.list.count() else -1)
        self._show()

    def _filter(self, text: str) -> None:
        words = text.casefold().split()
        for i in range(self.list.count()):
            item = self.list.item(i)
            hay = item.text().casefold()
            item.setHidden(not all(w in hay for w in words))

    def _current_key(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def current_tracks(self) -> list[TrackRow]:
        return self._groups.get(self._current_key() or "", [])

    def _show(self) -> None:
        tracks = self.current_tracks()
        self.table.setRowCount(len(tracks))
        if tracks:
            self.title.setText(self._current_key().replace("\x1f", " — "))
        else:
            self.title.setText(tr("browse.empty"))
        for r, t in enumerate(tracks):
            second = (t.album if self.mode == "artists" else t.artist) or ""
            cells = [str(t.track_no or ""), t.title or Path(t.path).stem, second, format_duration(t.duration_s)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c in (0, 3):
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(r, c, item)
        self._buttons()

    def _buttons(self) -> None:
        has = bool(self.current_tracks())
        self.send_btn.setEnabled(has and self.controller.active_device() is not None)
        self.remove_btn.setEnabled(has)

    # ---- actions
    def _send(self) -> None:
        paths = [Path(t.path) for t in self.current_tracks() if Path(t.path).exists()]
        missing = len(self.current_tracks()) - len(paths)
        if missing:
            self.controller.message.emit(tr("browse.missing", count=missing))
        if paths:
            self.controller.import_paths(paths)

    def _remove(self) -> None:
        tracks = self.current_tracks()
        if tracks and self.confirm_remove(len(tracks)):
            self.controller.remove_library_tracks([t.id for t in tracks])
