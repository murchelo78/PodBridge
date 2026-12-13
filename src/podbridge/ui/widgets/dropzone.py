from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from podbridge.localization.i18n import tr
from podbridge.ui.widgets.basic import label


class _DropIcon(QWidget):
    """Accent circle with an arrow pointing down into a tray."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(56, 56)
        self.accent = QColor("#1ed760")
        self.hover = False

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent if self.hover else QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 60))
        p.drawEllipse(QRectF(0, 0, 56, 56))
        pen = QPen(QColor(0, 0, 0) if self.hover else self.accent, 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawLine(28, 15, 28, 34)
        p.drawLine(19, 26, 28, 35)
        p.drawLine(37, 26, 28, 35)
        p.drawLine(17, 43, 39, 43)


class DropZone(QFrame):
    """Central drag-and-drop target. Accepts any mix of files and folders."""

    paths_dropped = Signal(list)  # list[Path]

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumHeight(200)
        self._hover = False
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon = _DropIcon()
        self.title = label(tr("drop.title"), "h2")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle = label(tr("drop.subtitle"), "muted")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row = QHBoxLayout()
        row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_files = QPushButton(tr("drop.btn_files"))
        self.btn_files.setProperty("primary", True)
        self.btn_folder = QPushButton(tr("drop.btn_folder"))
        self.btn_files.clicked.connect(self._choose_files)
        self.btn_folder.clicked.connect(self._choose_folder)
        row.addWidget(self.btn_files)
        row.addWidget(self.btn_folder)
        layout.setSpacing(8)
        layout.addWidget(self.icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addLayout(row)
        self._colors = ("#333333", "#1ed760", "#1a1a1a", "#1f2a24")
        self._apply_style()

    def set_colors(self, border: str, accent: str, surface: str, hover: str) -> None:
        self._colors = (border, accent, surface, hover)
        self._apply_style()

    def _apply_style(self) -> None:
        border, accent, surface, hover = self._colors
        bg = hover if self._hover else surface
        edge = accent if self._hover else border
        self.icon.accent = QColor(accent)
        self.icon.hover = self._hover
        self.icon.update()
        self.setStyleSheet(
            f"DropZone {{ background: {bg}; border: 2px dashed {edge}; border-radius: 16px; }}"
        )

    def set_busy(self, busy: bool) -> None:
        self.setAcceptDrops(not busy)
        self.btn_files.setEnabled(not busy)
        self.btn_folder.setEnabled(not busy)
        self.title.setText(tr("drop.busy") if busy else tr("drop.title"))

    # ---- drag & drop
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
            self._hover = True
            self._apply_style()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()

    def dropEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.paths_dropped.emit(paths)

    # ---- manual choosers
    def _choose_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, tr("drop.choose_files"))
        if files:
            self.paths_dropped.emit([Path(f) for f in files])

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("drop.choose_folder"))
        if folder:
            self.paths_dropped.emit([Path(folder)])
