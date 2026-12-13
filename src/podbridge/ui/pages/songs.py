from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import QAbstractItemView, QDialog, QHBoxLayout, QMessageBox, QPushButton, QHeaderView, QLineEdit, QTableView, QVBoxLayout, QWidget

from podbridge.localization.i18n import tr
from podbridge.music_library.repository import TrackRow
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_duration
from podbridge.ui.widgets.basic import label
from podbridge.ui.widgets.enrich_dialog import EnrichDialog

_COLUMNS = ("title", "artist", "album", "track", "year", "duration", "genre", "format")


class TracksModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self._rows: list[TrackRow] = []

    def set_rows(self, rows: list[TrackRow]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return tr(f"songs.col.{_COLUMNS[section]}")
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r = self._rows[index.row()]
        col = _COLUMNS[index.column()]
        value = {
            "title": r.title, "artist": r.artist, "album": r.album, "track": r.track_no,
            "year": r.year, "duration": r.duration_s, "genre": r.genre,
            "format": (r.codec or "").upper(),
        }[col]
        if role == Qt.ItemDataRole.DisplayRole:
            if col == "duration":
                return format_duration(value)
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.EditRole:  # used for sorting
            return value if value is not None else ("" if col not in ("track", "year", "duration") else -1)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in ("track", "year", "duration"):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class SongsPage(QWidget):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        header.addWidget(label(tr("nav.songs"), "title"))
        header.addStretch()
        self.enrich_btn = QPushButton(tr("enrich.button"))
        self.enrich_btn.clicked.connect(self._start_enrich)
        header.addWidget(self.enrich_btn)
        self.remove_btn = QPushButton(tr("songs.remove"))
        self.remove_btn.clicked.connect(self._remove_selected)
        header.addWidget(self.remove_btn)
        self.count = label("", "muted")
        header.addWidget(self.count)
        layout.addLayout(header)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("songs.search"))
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)

        self.model = TracksModel()
        self.proxy = QSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setSortRole(Qt.ItemDataRole.EditRole)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.proxy.layoutChanged.connect(self._update_count)
        self.proxy.modelReset.connect(self._update_count)
        self.proxy.rowsInserted.connect(self._update_count)
        self.search.textChanged.connect(lambda _t: self._update_count())

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header_view = self.table.horizontalHeader()
        header_view.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        header_view.setStretchLastSection(False)
        for col in range(len(_COLUMNS)):
            mode = (QHeaderView.ResizeMode.Stretch if col in (0, 1, 2)
                    else QHeaderView.ResizeMode.ResizeToContents)
            header_view.setSectionResizeMode(col, mode)
        layout.addWidget(self.table, 1)

        controller.library_changed.connect(self.reload)
        controller.enrich_ready.connect(self._enrich_ready)
        self.reload()

    def confirm_remove(self, count: int) -> bool:
        """Ask before removing. Overridable in tests."""
        return QMessageBox.question(self, tr("songs.remove"), tr("songs.remove_confirm", count=count)) == QMessageBox.StandardButton.Yes

    def _remove_selected(self) -> None:
        rows = {self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()}
        if not rows:
            self.controller.message.emit(tr("songs.select_first"))
            return
        if self.confirm_remove(len(rows)):
            self.controller.remove_library_tracks([self.model._rows[r].id for r in rows])

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Delete and self.table.hasFocus():
            self._remove_selected()
            return
        super().keyPressEvent(event)

    def reload(self) -> None:
        self.model.set_rows(self.controller.ctx.library.all_tracks())
        self._update_count()

    def _update_count(self) -> None:
        self.count.setText(tr("songs.count", count=self.proxy.rowCount()))

    # ---- MusicBrainz suggestions
    def confirm_lookup(self) -> bool:
        """Say what will be sent before any network request. Overridable in tests."""
        return QMessageBox.question(self, tr("enrich.button"), tr("enrich.confirm")) == QMessageBox.StandardButton.Yes

    def review(self, suggestions: list) -> list | None:
        """Show the suggestions; returns the reviewed list or None if cancelled. Overridable in tests."""
        dialog = EnrichDialog(suggestions, self)
        return dialog.accepted_suggestions() if dialog.exec() == QDialog.DialogCode.Accepted else None

    def _start_enrich(self) -> None:
        if self.confirm_lookup():
            self.controller.start_enrichment()
            self.enrich_btn.setEnabled(False)

    def _enrich_ready(self, suggestions: list, notes: list) -> None:
        self.enrich_btn.setEnabled(True)
        if not suggestions:
            self.controller.message.emit(tr("enrich.none") + (" " + notes[0] if notes else ""))
            return
        reviewed = self.review(suggestions)
        if reviewed is not None:
            self.controller.apply_suggestions(reviewed)
