from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.core.tasks import TaskState
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import fit_button, label

_COLUMNS = ("title", "artist", "year", "tracks", "details", "source")


class SourcesPage(QWidget):
    """Search albums in a music folder / NAS or a trusted plugin and send the chosen one to the iPod."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.hits: list = []
        self._busy = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.sources"), "title"))
        head.addStretch()
        self.status = label("", "muted")
        head.addWidget(self.status)
        root.addLayout(head)
        root.addWidget(label(tr("src.intro"), "muted", wrap=True))

        folder_row = QHBoxLayout()
        self.folder_label = label("", None, wrap=True)
        folder_row.addWidget(self.folder_label, 1)
        self.folder_btn = QPushButton(tr("src.choose_folder"))
        fit_button(self.folder_btn)
        folder_row.addWidget(self.folder_btn)
        root.addLayout(folder_row)
        self.plugins_label = label("", "muted", wrap=True)
        root.addWidget(self.plugins_label)

        bar = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr("src.placeholder"))
        self.search_btn = QPushButton(tr("src.search"))
        self.search_btn.setProperty("primary", True)
        fit_button(self.search_btn)
        bar.addWidget(self.query, 1)
        bar.addWidget(self.search_btn)
        root.addLayout(bar)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(f"src.col_{c}") for c in _COLUMNS])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        for col, name in enumerate(_COLUMNS):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch if name in ("title", "artist", "details")
                                        else QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)
        self.empty = label("", "muted", wrap=True)
        root.addWidget(self.empty)

        foot = QHBoxLayout()
        self.send_btn = QPushButton(tr("src.send"))
        self.send_btn.setProperty("primary", True)
        fit_button(self.send_btn)
        foot.addWidget(self.send_btn)
        foot.addStretch()
        root.addLayout(foot)

        self.folder_btn.clicked.connect(self._choose_folder)
        self.search_btn.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        self.send_btn.clicked.connect(self.send)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        controller.active_device_changed.connect(lambda _d: self._update_buttons())
        self.reload()

    # ------------------------------------------------------------------
    def choose_folder(self) -> Path | None:
        """Overridable in tests."""
        text = QFileDialog.getExistingDirectory(self, tr("src.choose_folder"))
        return Path(text) if text else None

    def reload(self) -> None:
        self.providers, problems = self.controller.source_providers()
        root = self.controller.ctx.settings.get("source_folder")
        self.folder_label.setText(tr("src.folder", folder=root) if root else tr("src.no_folder"))
        text = tr("src.plugins", count=sum(1 for p in self.providers if type(p).__name__ != "LocalFolderProvider"))
        if problems:
            text += " " + tr("src.plugin_problems", problems="; ".join(problems))
        self.plugins_label.setText(text)
        self._update_buttons()

    def _choose_folder(self) -> None:
        chosen = self.choose_folder()
        if chosen is not None:
            self.controller.ctx.settings.set("source_folder", str(chosen))
            self.reload()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.hits[rows[0].row()] if rows and rows[0].row() < len(self.hits) else None

    def _update_buttons(self) -> None:
        self.search_btn.setEnabled(bool(self.providers) and not self._busy)
        self.send_btn.setEnabled(self._selected() is not None and not self._busy
                                 and self.controller.active_device() is not None)
        self.send_btn.setToolTip("" if self.controller.active_device() is not None else tr("src.no_device"))

    # ------------------------------------------------------------------
    def search(self) -> None:
        query = self.query.text().strip()
        if not query or self._busy or not self.providers:
            return
        self._busy = True
        self.status.setText(tr("src.searching"))
        self._update_buttons()
        self.controller.search_sources(self.providers, query, self._searched)

    def _searched(self, info) -> None:
        self._busy = False
        self.status.setText("")
        self.hits = []
        notes: list[str] = []
        if info.state is TaskState.SUCCEEDED:
            self.hits, notes = info.result
        elif info.state is TaskState.FAILED:
            notes = [info.error or "?"]
        self.table.setRowCount(len(self.hits))
        for row, hit in enumerate(self.hits):
            a = hit.album
            values = (a.title, a.artist, str(a.year or ""), str(a.track_count or ""), a.details or "", hit.provider.name)
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
        message = "" if self.hits else tr("src.nothing")
        if notes:
            message = (message + " " + tr("src.plugin_problems", problems="; ".join(notes))).strip()
        self.empty.setText(message)
        self._update_buttons()

    def send(self) -> None:
        hit = self._selected()
        if hit is None or self._busy:
            return
        if self.controller.send_source_album(hit):
            self.status.setText(tr("src.sending", name=hit.album.title))
