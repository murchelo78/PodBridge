from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLineEdit,
                               QCheckBox, QDialogButtonBox, QListView, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter,
                               QStackedWidget, QTableView, QVBoxLayout, QWidget)

from podbridge.apple_firmware import dbplaylist
from podbridge.apple_firmware.itunesdb import AppleDB, AppleTrack
from podbridge.device_manager.cleanup import find_duplicates
from podbridge.device_manager.albums import album_artist, album_dir, find_cover
from podbridge.device_manager.library import DeviceTrack
from podbridge.core.tasks import TaskState
from podbridge.localization.i18n import tr
from podbridge.core import paths as app_paths
from podbridge.playlists import device_playlists as dp
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes, format_duration
from podbridge.ui.widgets.basic import fit_button, label
from podbridge.ui.widgets.enrich_dialog import EnrichDialog

_COLUMNS = ("title", "artist", "album", "track", "duration", "format", "size", "path")


class _Model(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[DeviceTrack] = []

    def set_rows(self, rows: list[DeviceTrack]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return tr(f"songs.col.{_COLUMNS[section]}") if _COLUMNS[section] not in ("size", "path") else tr(f"device_library.col.{_COLUMNS[section]}")
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        t = self.rows[index.row()]
        col = _COLUMNS[index.column()]
        value = {"title": t.display_title, "artist": t.artist, "album": t.album, "track": t.track_no,
                 "duration": t.duration_s, "format": (t.codec or "").upper(), "size": t.size, "path": t.rel}[col]
        if role == Qt.ItemDataRole.DisplayRole:
            if col == "duration":
                return format_duration(value)
            if col == "size":
                return format_bytes(value)
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.EditRole:
            return value if value is not None else ("" if col not in ("track", "duration", "size") else -1)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in ("track", "duration", "size"):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


_APPLE_COLUMNS = ("title", "artist", "album", "track", "duration", "format", "plays", "file")


class _AppleModel(QAbstractTableModel):
    """Tracks listed in the iPod's own Apple database (read-only view)."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[AppleTrack] = []
        self.mount = None

    def set_rows(self, rows: list[AppleTrack], mount) -> None:
        self.beginResetModel()
        self.rows, self.mount = rows, mount
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_APPLE_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            name = _APPLE_COLUMNS[section]
            return tr(f"apple_db.col.{name}") if name in ("plays", "file") else tr(f"songs.col.{name}")
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        t = self.rows[index.row()]
        col = _APPLE_COLUMNS[index.column()]
        if col == "file":
            path = t.file_path(self.mount) if self.mount else None
            value = t.location.replace(":", "/").lstrip("/")
            if role == Qt.ItemDataRole.DisplayRole:
                return value + ("" if path is not None and path.is_file() else "  " + tr("playlists.missing"))
            return value if role == Qt.ItemDataRole.EditRole else None
        value = {"title": t.display_title, "artist": t.artist, "album": t.album, "track": t.track_no,
                 "duration": t.length_ms / 1000, "format": t.filetype.strip().upper(), "plays": t.play_count}[col]
        if role == Qt.ItemDataRole.DisplayRole:
            if col == "duration":
                return format_duration(value)
            return "" if value in (None, 0) and col in ("track", "plays") else str(value)
        if role == Qt.ItemDataRole.EditRole:
            return value
        if role == Qt.ItemDataRole.TextAlignmentRole and col in ("track", "duration", "plays"):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


_GRID = 148  # cover size in the album grid


def _placeholder(text: str, size: int) -> QPixmap:
    """A neutral tile with the first letter, used until (or instead of) a real cover."""
    pm = QPixmap(size, size)
    grad = QLinearGradient(0, 0, size, size)
    h = sum(ord(c) for c in text) % 360
    grad.setColorAt(0, QColor.fromHsl(h, 70, 60))
    grad.setColorAt(1, QColor.fromHsl((h + 40) % 360, 70, 30))
    p = QPainter(pm)
    p.fillRect(0, 0, size, size, grad)
    p.setPen(QColor(255, 255, 255, 200))
    f = QFont()
    f.setPixelSize(size // 2)
    f.setBold(True)
    p.setFont(f)
    letter = next((c for c in text if c.isalnum()), "♪")
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, letter.upper())
    p.end()
    return pm


def group_tracks(tracks: list[DeviceTrack], mode: str, unknown_album: str, unknown_artist: str, various: str):
    """Group device files into albums or artists. Returns list of (key, title, subtitle, tracks).

    Albums are told apart by album tag + folder, so two copies of one album in different folders show up
    as two albums (that is how duplicates become visible). Artists are the albums' artists, so guest
    credits ("Mata & Roxie") stay under "Mata"."""
    albums: dict[tuple, list[DeviceTrack]] = defaultdict(list)
    for t in tracks:
        albums[((t.album or unknown_album).casefold(), album_dir(t.rel).casefold())].append(t)
    out = []
    if mode == "artists":
        by_artist: dict[str, list[tuple[str, list[DeviceTrack]]]] = defaultdict(list)
        names: dict[str, str] = {}
        for key, items in albums.items():
            if album_artist(items) is None and any(t.artist for t in items):
                # compilation: each track belongs to its own artist
                for t in items:
                    name = (t.artist or unknown_artist).strip()
                    by_artist[name.casefold()].append((key[0], [t]))
                    names.setdefault(name.casefold(), name)
                continue
            name = album_artist(items) or unknown_artist
            by_artist[name.casefold()].append((key[0], items))
            names.setdefault(name.casefold(), name)
        for ckey, parts in by_artist.items():
            items = [t for _a, ts in parts for t in ts]
            items.sort(key=lambda t: ((t.album or "").casefold(), t.rel.rpartition("/")[0], t.track_no or 0, t.rel))
            out.append(((ckey,), names[ckey], (len({a for a, _ in parts}), len(items)), items))
    else:
        for key, items in albums.items():
            items.sort(key=lambda t: (t.rel.rpartition("/")[0], t.track_no or 0, t.rel))
            top = album_artist(items)
            title = next((t.album for t in items if t.album), unknown_album)
            sub = top or (various if any(t.artist for t in items) else unknown_artist)
            out.append((key, title, sub, items))
    out.sort(key=lambda g: (g[1].casefold(), str(g[2]).casefold()))
    return out


class DeviceLibraryPage(QWidget):
    """Everything on the connected iPod (read-only scan of the volume)."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.device_library"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        self.refresh_btn = QPushButton(tr("device_library.refresh"))
        self.refresh_btn.clicked.connect(controller.scan_device_library)
        head.addWidget(self.refresh_btn)
        layout.addLayout(head)
        modes = QHBoxLayout()
        self.albums_btn = QPushButton(tr("nav.albums"))
        self.artists_btn = QPushButton(tr("nav.artists"))
        self.files_btn = QPushButton(tr("device_library.view_songs"))
        self.apple_btn = QPushButton(tr("apple_db.view"))
        self._view_buttons = {"albums": self.albums_btn, "artists": self.artists_btn,
                              "files": self.files_btn, "apple": self.apple_btn}
        for name, b in self._view_buttons.items():
            b.setCheckable(True)
            fit_button(b)
            modes.addWidget(b)
            b.clicked.connect(lambda _=False, n=name: self._set_view(n))
        self.albums_btn.setChecked(True)
        self.sort_box = QComboBox()
        self.sort_box.addItem(tr("device_library.sort_album"), "album")
        self.sort_box.addItem(tr("device_library.sort_artist"), "artist")
        self.sort_box.currentIndexChanged.connect(lambda _i: self._fill_groups())
        modes.addWidget(self.sort_box)
        self.view_note = label("", "muted", wrap=True)
        modes.addWidget(self.view_note, 1)
        layout.addLayout(modes)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("songs.search"))
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.model = _Model()
        self.apple_model = _AppleModel()
        self._view = "albums"
        self._groups: list = []
        self._covers: dict[str, QPixmap | None] = {}
        self._cover_queue: list = []
        self._cover_timer = QTimer(self)
        self._cover_timer.setInterval(15)
        self._cover_timer.timeout.connect(self._load_covers)
        self.proxy = QSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setSortRole(Qt.ItemDataRole.EditRole)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.search.textChanged.connect(lambda t: self._filter_groups(t))
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for col, name in enumerate(_COLUMNS):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch if name in ("title", "artist", "album", "path")
                                        else QHeaderView.ResizeMode.ResizeToContents)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self._build_browse())
        layout.addWidget(self.stack, 1)
        foot = QHBoxLayout()
        self.add_btn = QPushButton(tr("device_library.add_to_playlist"))
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self._add_to_playlist)
        foot.addWidget(self.add_btn)
        self.tags_btn = QPushButton(tr("tags.button").replace("&", "&&"))
        self.tags_btn.clicked.connect(self._check_tags)
        self.dupes_btn = QPushButton(tr("cleanup.find"))
        self.dupes_btn.clicked.connect(self._remove_duplicates)
        self.cue_btn = QPushButton(tr("cue.button"))
        self.cue_btn.clicked.connect(self._split_cue)
        self.delete_btn = QPushButton(tr("cleanup.delete_selected"))
        self.delete_btn.clicked.connect(self._delete_selected)
        self.manage_btn = QPushButton(tr("apple_pl.manage"))
        self.manage_btn.clicked.connect(self._manage_apple_playlists)
        self.manage_btn.setVisible(False)
        for b in (self.add_btn, self.tags_btn, self.dupes_btn, self.cue_btn, self.delete_btn, self.manage_btn):
            fit_button(b)
        foot.addWidget(self.tags_btn)
        foot.addWidget(self.dupes_btn)
        foot.addWidget(self.cue_btn)
        foot.addWidget(self.delete_btn)
        foot.addWidget(self.manage_btn)
        foot.addStretch()
        layout.addLayout(foot)

        controller.active_device_changed.connect(lambda _d: self.reload())
        controller.device_library_ready.connect(lambda _uid: self.reload())
        controller.device_library_scanning.connect(self._scanning)
        controller.apple_db_ready.connect(lambda _uid: self.reload())
        controller.device_tags_ready.connect(self._tags_ready)
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.device_tracks(device.uid) is None:
            self.controller.scan_device_library()

    def _scanning(self, on: bool) -> None:
        self.refresh_btn.setEnabled(not on)
        if on:
            self.status.setText(tr("device_library.scanning_short"))

    def _set_view(self, view: str) -> None:
        self._view = view
        for name, b in self._view_buttons.items():
            b.setChecked(name == view)
        if view == "apple":
            device = self.controller.active_device()
            if device is not None and self.controller.apple_db(device.uid) is None and self.controller.has_apple_db(device):
                self.controller.read_apple_db()
        self.reload()

    # ---- albums / artists browser
    def _build_browse(self) -> QWidget:
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.group_list = QListWidget()
        self.group_list.setUniformItemSizes(True)
        self.group_list.setMovement(QListView.Movement.Static)
        self.group_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.group_list.currentItemChanged.connect(lambda *_: self._show_group())
        self.split.addWidget(self.group_list)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 0, 0, 0)
        self.cover_big = QPixmap()
        from PySide6.QtWidgets import QLabel
        self.detail_head = QHBoxLayout()
        self.cover_label = QLabel()
        self.cover_label.setFixedSize(110, 110)
        self.detail_head.setSpacing(14)
        self.detail_head.addWidget(self.cover_label, 0, Qt.AlignmentFlag.AlignTop)
        self.detail_title = label("", "title2", wrap=True)
        self.detail_title.setMaximumHeight(70)
        self.detail_sub = label("", "muted", wrap=True)
        tcol = QVBoxLayout()
        tcol.addStretch()
        tcol.addWidget(self.detail_title)
        tcol.addWidget(self.detail_sub)
        tcol.addStretch()
        self.detail_head.addLayout(tcol, 1)
        rl.addLayout(self.detail_head)
        rl.addSpacing(8)
        self.detail_model = _Model()
        self.detail = QTableView()
        self.detail.setModel(self.detail_model)
        self.detail.setShowGrid(False)
        self.detail.verticalHeader().hide()
        self.detail.verticalHeader().setDefaultSectionSize(36)
        self.detail.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.detail.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.detail.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.detail.setWordWrap(False)
        for col, name in enumerate(_COLUMNS):
            self.detail.setColumnHidden(col, name in ("path", "size"))
            self.detail.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeMode.Stretch if name in ("title", "artist", "album")
                else QHeaderView.ResizeMode.ResizeToContents)
        rl.addWidget(self.detail, 1)
        self.split.addWidget(right)
        self.split.setChildrenCollapsible(False)
        self.group_list.setMinimumWidth(420)
        right.setMinimumWidth(380)
        self.split.setStretchFactor(0, 5)
        self.split.setStretchFactor(1, 4)
        self.split.setSizes([560, 460])
        return self.split

    def _fill_groups(self) -> None:
        """Rebuild the album grid / artist list from the last scan."""
        self._cover_timer.stop()
        device = self.controller.active_device()
        tracks = self.controller.device_tracks(device.uid) if device else None
        mode = self._view if self._view in ("albums", "artists") else None
        self.group_list.blockSignals(True)
        self.group_list.clear()
        self._groups = []
        if mode and tracks:
            ua, ar, va = tr("browse.unknown_album"), tr("browse.unknown_artist"), tr("device_library.various")
            groups = group_tracks(tracks, mode, ua, ar, va)
            if mode == "albums" and self.sort_box.currentData() == "artist":
                groups.sort(key=lambda g: (str(g[2]).casefold(), g[1].casefold()))
            self._groups = groups
            grid = mode == "albums"
            self.group_list.setViewMode(QListView.ViewMode.IconMode if grid else QListView.ViewMode.ListMode)
            self.group_list.setIconSize(QSize(_GRID, _GRID) if grid else QSize(44, 44))
            self.group_list.setGridSize(QSize(_GRID + 28, _GRID + 64) if grid else QSize())
            self.group_list.setWordWrap(True)
            self.group_list.setSpacing(6 if grid else 0)
            self.group_list.setTextElideMode(Qt.TextElideMode.ElideRight)
            self.group_list.setUniformItemSizes(not grid)
            for idx, (_key, title, sub, items) in enumerate(self._groups):
                if mode == "artists":
                    subtitle = tr("device_library.artist_sub", albums=sub[0], count=sub[1])
                else:
                    subtitle = str(sub)
                if grid:
                    text = f"{title}\n{subtitle}"
                else:
                    text = f"{title}\n{subtitle}"
                item = QListWidgetItem(QIcon(_placeholder(title, 2 * _GRID if grid else 96)), text)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                item.setToolTip(f"{title} — {subtitle}\n" + tr("browse.tracks", count=len(items)))
                if grid:
                    item.setSizeHint(QSize(_GRID + 20, _GRID + 56))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                else:
                    item.setSizeHint(QSize(0, 54))
                self.group_list.addItem(item)
            self._cover_queue = list(range(len(self._groups)))
            self._cover_timer.start()
        self.group_list.blockSignals(False)
        self._filter_groups(self.search.text())
        first = next((i for i in range(self.group_list.count()) if not self.group_list.item(i).isHidden()), -1)
        self.group_list.setCurrentRow(first)
        self._show_group()

    def _filter_groups(self, text: str) -> None:
        words = text.casefold().split()
        for i in range(self.group_list.count()):
            item = self.group_list.item(i)
            _k, title, sub, tracks = self._groups[item.data(Qt.ItemDataRole.UserRole)]
            hay = " ".join([title, str(sub), *(t.display_title for t in tracks)]).casefold()
            item.setHidden(not all(w in hay for w in words))

    def _load_covers(self) -> None:
        """A few covers per tick so the page stays responsive while reading the iPod."""
        device = self.controller.active_device()
        if device is None or not self._cover_queue:
            self._cover_timer.stop()
            return
        for _ in range(4):
            if not self._cover_queue:
                break
            idx = self._cover_queue.pop(0)
            if idx >= self.group_list.count():
                continue
            item = self.group_list.item(idx)
            _k, title, _sub, tracks = self._groups[item.data(Qt.ItemDataRole.UserRole)]
            pm = self._cover_for(device.mount_point, tracks[0].rel, 2 * _GRID if self._view == "albums" else 96)
            if pm is not None:
                item.setIcon(QIcon(pm))

    def _cover_for(self, mount: Path, rel: str, size: int) -> QPixmap | None:
        folder = rel.rpartition("/")[0]
        key = f"{folder}|{size}"
        if key not in self._covers:
            pm = None
            try:
                f = find_cover(mount, rel)
                if f is not None:
                    raw = QPixmap(str(f))
                    if not raw.isNull():
                        pm = raw.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                        Qt.TransformationMode.SmoothTransformation)
            except OSError:
                pm = None
            self._covers[key] = pm
        return self._covers[key]

    def _current_group(self):
        item = self.group_list.currentItem()
        return self._groups[item.data(Qt.ItemDataRole.UserRole)] if item is not None else None

    def _show_group(self) -> None:
        g = self._current_group()
        self.detail_model.set_rows(list(g[3]) if g else [])
        album_col, artist_col = _COLUMNS.index("album"), _COLUMNS.index("artist")
        self.detail.setColumnHidden(album_col, self._view == "albums")
        self.detail.setColumnHidden(artist_col, self._view == "artists")
        if g is None:
            self.detail_title.setText("")
            self.detail_sub.setText("")
            self.cover_label.clear()
            return
        _k, title, sub, tracks = g
        device = self.controller.active_device()
        size = sum(t.size for t in tracks)
        total = sum(t.duration_s or 0 for t in tracks)
        self.detail_title.setText(title)
        if self._view == "artists":
            sub = tr("device_library.artist_sub", albums=sub[0], count=sub[1])
        self.detail_sub.setText(f"{sub} · " + tr("browse.tracks", count=len(tracks)) + f" · {format_duration(total)} · {format_bytes(size)}")
        pm = self._cover_for(device.mount_point, tracks[0].rel, 192) if device else None
        self.cover_label.setPixmap((pm or _placeholder(title, 192)).scaled(
            110, 110, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def selected_tracks(self) -> list[DeviceTrack]:
        """What the footer buttons act on: highlighted rows; in albums/artists with no row highlighted, the whole album."""
        if self._view in ("albums", "artists"):
            rows = sorted({i.row() for i in self.detail.selectionModel().selectedRows()})
            if rows:
                return [self.detail_model.rows[r] for r in rows]
            return list(self.detail_model.rows)
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()})
        return [self.model.rows[r] for r in rows]

    def reload(self) -> None:
        device = self.controller.active_device()
        self.apple_btn.setEnabled(device is not None)
        browse = self._view in ("albums", "artists")
        self.stack.setCurrentIndex(1 if browse else 0)
        self.sort_box.setVisible(self._view == "albums")
        if self._view == "apple":
            self._reload_apple(device)
            return
        self.proxy.setSourceModel(self.model)
        self.manage_btn.setVisible(False)
        for b in (self.tags_btn, self.dupes_btn, self.cue_btn):
            b.setVisible(True)
        self.view_note.setText("")
        self.delete_btn.setToolTip("")
        tracks = self.controller.device_tracks(device.uid) if device else None
        self.model.set_rows(tracks or [])
        if device is None:
            self.status.setText(tr("device_library.no_device"))
        elif tracks is None:
            self.status.setText(tr("device_library.not_scanned"))
        else:
            self.status.setText(tr("device_library.count", count=len(tracks), name=device.name))
        self.add_btn.setEnabled(bool(tracks))
        self.dupes_btn.setEnabled(bool(tracks))
        self.cue_btn.setEnabled(bool(tracks))
        self.delete_btn.setEnabled(bool(tracks))
        self.tags_btn.setEnabled(bool(tracks))
        if browse:
            self._fill_groups()

    def _reload_apple(self, device) -> None:
        self.proxy.setSourceModel(self.apple_model)
        for b in (self.tags_btn, self.dupes_btn, self.cue_btn):  # these work on Rockbox files, not on the Apple database
            b.setVisible(False)
        self.add_btn.setEnabled(False)
        self.dupes_btn.setEnabled(False)
        self.cue_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.tags_btn.setEnabled(False)
        self.view_note.setText(tr("apple_db.note"))
        db = self.controller.apple_db(device.uid) if device else None
        if device is None:
            self.apple_model.set_rows([], None)
            self.status.setText(tr("device_library.no_device"))
        elif not self.controller.has_apple_db(device):
            self.apple_model.set_rows([], None)
            self.status.setText(tr("apple_db.none"))
        elif db is None:
            self.apple_model.set_rows([], None)
            self.status.setText(tr("apple_db.reading"))
        elif isinstance(db, str):
            self.apple_model.set_rows([], None)
            self.status.setText(tr("apple_db.failed", error=db))
        else:
            self.apple_model.set_rows(db.tracks, device.mount_point)
            self.status.setText(tr("apple_db.count", tracks=len(db.tracks), playlists=len(db.playlists)))
            problem = self.controller.apple_db_problem(device)
            self.delete_btn.setEnabled(problem is None)
            self.delete_btn.setToolTip("" if problem is None else tr("apple_db.delete_locked", error=problem))
            for b in (self.add_btn, self.manage_btn):
                b.setEnabled(problem is None)
                b.setToolTip("" if problem is None else tr("apple_db.delete_locked", error=problem))
            self.manage_btn.setVisible(True)

    # ---- add to playlist
    def choose_playlist(self, existing: list[str]) -> str | None:
        """Pick an existing playlist or type a new name. Overridable in tests."""
        new = tr("playlists.new_option")
        item, ok = QInputDialog.getItem(self, tr("device_library.add_to_playlist"), tr("playlists.choose"),
                                        [new, *existing], 0, False)
        if not ok:
            return None
        if item == new:
            name, ok = QInputDialog.getText(self, tr("playlists.new"), tr("playlists.name"))
            return name.strip() if ok and name.strip() else None
        return item

    def _editable_apple_playlists(self, device) -> dict[str, object]:
        """Label -> playlist for the ordinary playlists of the iPod database (labels are unique)."""
        out: dict[str, object] = {}
        for p in self.controller.apple_playlists(device):
            if not p.editable:
                continue
            label, n = f"{p.name} ({len(p.track_ids)})", 2
            while label in out:
                label = f"{p.name} ({len(p.track_ids)}) #{n}"
                n += 1
            out[label] = p
        return out

    def pick_apple_playlist(self, labels: list[str]) -> str | None:
        """Pick one playlist. Overridable in tests."""
        item, ok = QInputDialog.getItem(self, tr("apple_pl.manage"), tr("apple_pl.pick"), labels, 0, False)
        return item if ok else None

    def pick_apple_action(self) -> str | None:
        """'rename' or 'delete'. Overridable in tests."""
        names = {tr("apple_pl.rename"): "rename", tr("apple_pl.delete"): "delete"}
        item, ok = QInputDialog.getItem(self, tr("apple_pl.manage"), tr("apple_pl.action"), list(names), 0, False)
        return names[item] if ok else None

    def ask_playlist_name(self, current: str) -> str | None:
        """Overridable in tests."""
        name, ok = QInputDialog.getText(self, tr("apple_pl.rename"), tr("apple_pl.new_name"), text=current)
        return name.strip() if ok and name.strip() else None

    def _add_to_apple_playlist(self) -> None:
        device = self.controller.active_device()
        picked = self.selected_apple_tracks()
        if device is None or not picked:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        existing = self._editable_apple_playlists(device)
        label = self.choose_playlist(list(existing))
        if not label:
            return
        ids = [t.id for t in picked]
        target = existing.get(label)
        if target is None:  # a new name
            name = label
            self.controller.edit_apple_playlists(
                lambda root: dbplaylist.create_playlist(root, name, ids),
                tr("apple_pl.done_create", name=name, count=len(ids)))
            return
        fresh = [i for i in ids if i not in set(target.track_ids)]
        if not fresh:
            self.controller.message.emit(tr("apple_pl.already"))
            return
        pid, full = target.pid, [*target.track_ids, *fresh]
        self.controller.edit_apple_playlists(
            lambda root: dbplaylist.set_playlist_tracks(root, pid, full),
            tr("apple_pl.done_add", name=target.name, count=len(fresh)))

    def _manage_apple_playlists(self) -> None:
        device = self.controller.active_device()
        if device is None:
            return
        existing = self._editable_apple_playlists(device)
        if not existing:
            self.controller.message.emit(tr("apple_pl.none"))
            return
        label = self.pick_apple_playlist(list(existing))
        target = existing.get(label) if label else None
        action = self.pick_apple_action() if target is not None else None
        if target is None or action is None:
            return
        pid = target.pid
        if action == "rename":
            name = self.ask_playlist_name(target.name)
            if name:
                self.controller.edit_apple_playlists(lambda root: dbplaylist.rename_playlist(root, pid, name),
                                                     tr("apple_pl.done_rename", name=name))
        elif self.confirm(tr("apple_pl.confirm_delete", name=target.name)):
            self.controller.edit_apple_playlists(lambda root: dbplaylist.delete_playlist(root, pid),
                                                 tr("apple_pl.done_delete", name=target.name))

    def _add_to_playlist(self) -> None:
        if self._view == "apple":
            self._add_to_apple_playlist()
            return
        device = self.controller.active_device()
        chosen = self.selected_tracks()
        if device is None or not chosen:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        name = self.choose_playlist([p.name for p in dp.list_playlists(device)])
        if not name:
            return
        try:
            pl, added = dp.append_tracks(device, name, chosen, app_paths.backup_dir())
        except OSError as exc:
            self.controller.message.emit(tr("playlists.save_failed", error=str(exc)))
            return
        self.controller.message.emit(tr("playlists.added", count=added, name=pl.name))
        self.controller.playlists_changed.emit()

    # ---- delete from the iPod
    def confirm(self, text: str) -> bool:
        """Ask before anything is deleted. Overridable in tests."""
        box = QMessageBox(QMessageBox.Icon.Warning, tr("cleanup.title"), text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def _remove_duplicates(self) -> None:
        device = self.controller.active_device()
        tracks = self.controller.device_tracks(device.uid) if device else None
        if not device or not tracks:
            return
        groups = find_duplicates(tracks, device.mount_point)
        if not groups:
            self.controller.message.emit(tr("cleanup.none"))
            return
        extras = [t for g in groups for t in g.extras]
        example = "\n".join(f"• {g.keep.display_title} — {len(g.extras)}×" for g in groups[:5])
        if self.confirm(tr("cleanup.confirm_dupes", count=len(extras), groups=len(groups), example=example)):
            self.controller.delete_device_files([t.rel for t in extras],
                                                {e.rel: g.keep.rel for g in groups for e in g.extras})

    def selected_apple_tracks(self) -> list:
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()})
        return [self.apple_model.rows[r] for r in rows]

    def _delete_selected(self) -> None:
        if self._view == "apple":
            picked = self.selected_apple_tracks()
            if not picked:
                self.controller.message.emit(tr("device_library.select_first"))
                return
            if self.confirm(tr("apple_db.confirm_delete", count=len(picked))):
                self.controller.delete_apple_tracks([t.id for t in picked])
            return
        chosen = self.selected_tracks()
        if not chosen:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        rels = [t.rel for t in chosen]
        if self.confirm(tr("cleanup.confirm_selected", count=len(rels))):
            self.controller.delete_device_files(rels)

    # ---- check and fix tags
    def confirm_tag_lookup(self, count: int) -> bool:
        """Online lookups need the user's OK. Overridable in tests."""
        return QMessageBox.question(self, tr("tags.button"), tr("tags.confirm", count=count)) == QMessageBox.StandardButton.Yes

    def review(self, suggestions: list):
        """Show old -> new for each change; returns the reviewed list or None. Overridable in tests."""
        dialog = EnrichDialog(suggestions, self)
        return dialog.accepted_suggestions() if dialog.exec() == QDialog.DialogCode.Accepted else None

    def choose_cue_albums(self, images: list):
        """Let the user pick albums to cut: (chosen images, delete_original) or None. Overridable in tests."""
        from podbridge.ui.formatting import format_bytes
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("cue.title"))
        dialog.setMinimumSize(620, 420)
        lay = QVBoxLayout(dialog)
        lay.addWidget(label(tr("cue.intro"), "muted", wrap=True))
        lst = QListWidget()
        for img in images:
            item = QListWidgetItem(tr("cue.item", title=img.title, tracks=len(img.sheet.tracks), size=format_bytes(img.size)))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            lst.addItem(item)
        lay.addWidget(lst, 1)
        delete = QCheckBox(tr("cue.delete_original"))
        lay.addWidget(delete)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("cue.start"))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        chosen = [img for i, img in enumerate(images) if lst.item(i).checkState() == Qt.CheckState.Checked]
        return (chosen, delete.isChecked()) if chosen else None

    def _split_cue(self) -> None:
        def found(info) -> None:
            if info.state is not TaskState.SUCCEEDED:
                self.controller.message.emit(tr("tags.failed", error=info.error or "?"))
                return
            if not info.result:
                self.controller.message.emit(tr("cue.none"))
                return
            picked = self.choose_cue_albums(info.result)
            if picked is None:
                return
            chosen, delete = picked

            def finished(done_info) -> None:
                if done_info.state is TaskState.SUCCEEDED:
                    r = done_info.result
                    text = tr("cue.done", done=r["done"], removed=r["removed"])
                    if r["errors"]:
                        text += " " + tr("cue.errors", count=len(r["errors"]), error=r["errors"][0])
                else:
                    text = tr("cue.errors", count=1, error=done_info.error or "?")
                self.controller.message.emit(text)
                self.controller.scan_device_library()

            self.controller.split_cue_images(chosen, delete, finished)

        self.controller.find_cue_images(found)

    def ask_after_options(self):
        """What else to do after fixing tags: (covers, covers_online, reorganize) or None. Overridable in tests."""
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("tags.options_title"))
        dialog.setMinimumWidth(520)
        lay = QVBoxLayout(dialog)
        covers = QCheckBox(tr("tags.opt_covers"))
        covers.setChecked(True)
        online = QCheckBox(tr("tags.opt_covers_online"))
        reorg = QCheckBox(tr("tags.opt_reorg"))
        for box in (covers, online, reorg):
            lay.addWidget(box)
        online.setEnabled(True)
        covers.toggled.connect(lambda on: (online.setEnabled(on), online.setChecked(online.isChecked() and on)))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return covers.isChecked(), covers.isChecked() and online.isChecked(), reorg.isChecked()

    def _check_tags(self) -> None:
        chosen = self.selected_tracks()
        if not chosen:
            self.controller.message.emit(tr("device_library.select_first"))
            return
        if self.controller.device_tags_busy():
            return
        if self.confirm_tag_lookup(len(chosen)):
            self.tags_btn.setEnabled(False)
            self.controller.check_device_tags(chosen)

    def _tags_ready(self, suggestions, notes) -> None:
        self.tags_btn.setEnabled(True)
        if not suggestions:
            self.controller.message.emit(tr("tags.none") + (" " + notes[0] if notes else ""))
            return
        reviewed = self.review(suggestions)
        if reviewed is not None:
            options = self.ask_after_options()
            if options is not None:
                self.controller.apply_device_tags(reviewed, *options)
