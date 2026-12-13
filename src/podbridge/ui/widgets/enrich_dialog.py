from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from podbridge.localization.i18n import tr
from podbridge.ui.widgets.basic import label


class EnrichDialog(QDialog):
    """Review of suggested tags. Nothing is applied until the user confirms; each row can be unticked."""

    def __init__(self, suggestions: list, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("enrich.review_title"))
        self.resize(1150, 620)
        self.suggestions = suggestions
        layout = QVBoxLayout(self)
        layout.addWidget(label(tr("enrich.review_note", count=len(suggestions)), "muted", wrap=True))
        self.table = QTableWidget(len(suggestions), 4)
        self.table.setHorizontalHeaderLabels([tr("enrich.col_file"), tr("enrich.col_change"),
                                              tr("enrich.col_match"), tr("enrich.col_score")])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        for row, s in enumerate(suggestions):
            name = QTableWidgetItem(s.query.path.name)
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked if s.accepted else Qt.CheckState.Unchecked)
            change = "\n".join(
                f"{k}: {s.previous[k]} → {s.proposed[k]}" if k in s.previous else f"{k}: {s.proposed[k]}"
                for k in s.proposed if k != "album_artist")
            c = s.candidate
            match = f"{c.artist} - {c.title}" + (f"\n{c.album}" if c.album else "") + (f" ({c.year})" if c.year else "")
            for col, text in ((0, None), (1, change), (2, match), (3, f"{c.score}%")):
                if col == 0:
                    self.table.setItem(row, 0, name)
                else:
                    item = QTableWidgetItem(text)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    item.setToolTip(text)
                    self.table.setItem(row, col, item)
        self.table.setWordWrap(True)
        self.table.resizeRowsToContents()
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox()
        self.apply_btn = apply_btn = buttons.addButton(tr("enrich.apply"), QDialogButtonBox.ButtonRole.AcceptRole)
        apply_btn.setProperty("primary", True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.itemChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_args) -> None:
        """Dim the rows that are not ticked and show how many will be applied."""
        self.table.blockSignals(True)
        count = 0
        for row in range(self.table.rowCount()):
            on = self.table.item(row, 0).checkState() == Qt.CheckState.Checked
            count += on
            for col in range(self.table.columnCount()):
                item = self.table.item(row, col)
                item.setForeground(QBrush() if on else QBrush(QColor('#7a7a7a')))
                font = item.font()
                font.setStrikeOut(False)
                item.setFont(font)
        self.table.blockSignals(False)
        self.apply_btn.setText(tr("enrich.apply_n", n=count))
        self.apply_btn.setEnabled(count > 0)

    def accepted_suggestions(self) -> list:
        for row, s in enumerate(self.suggestions):
            s.accepted = self.table.item(row, 0).checkState() == Qt.CheckState.Checked
        return self.suggestions
