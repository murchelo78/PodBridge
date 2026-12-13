"""Bottom bar (like a player bar) showing the running task, its progress and a cancel button."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from podbridge.core.tasks import TaskInfo
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import label


class _PulseIcon(QWidget):
    """Round accent badge with a note glyph; dimmed when idle."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(44, 44)
        self.active = False
        self.accent = QColor("#1ed760")

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(self.accent)
        if not self.active:
            color.setAlpha(70)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(0, 0, 44, 44), 8, 8)
        p.setPen(QColor(0, 0, 0, 220))
        font = p.font()
        font.setPixelSize(24)
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(0, 0, 44, 44), Qt.AlignmentFlag.AlignCenter, "♪")


class TransferBar(QFrame):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.setObjectName("transferbar")
        self.controller = controller
        self._running: dict[int, TaskInfo] = {}
        self.setFixedHeight(84)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(14)
        self.icon = _PulseIcon()
        row.addWidget(self.icon)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = label(tr("activity.empty"), "h2")
        self.title.setStyleSheet("font-size: 15px;")
        self.sub = label(tr("app.tagline"), "muted")
        text.addStretch()
        text.addWidget(self.title)
        text.addWidget(self.sub)
        text.addStretch()
        row.addLayout(text, 3)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        row.addWidget(self.bar, 4)
        self.cancel = QPushButton(tr("activity.cancel"))
        self.cancel.hide()
        self.cancel.clicked.connect(self._cancel)
        row.addWidget(self.cancel)
        controller.task_updated.connect(self._on_task)

    def set_accent(self, color: str) -> None:
        self.icon.accent = QColor(color)
        self.icon.update()

    def _current(self) -> TaskInfo | None:
        return self._running[max(self._running)] if self._running else None

    def _cancel(self) -> None:
        info = self._current()
        if info is not None:
            self.controller.cancel_task(info.id)
            self.cancel.setEnabled(False)

    def _on_task(self, info: TaskInfo) -> None:
        if info.state.finished:
            self._running.pop(info.id, None)
        else:
            self._running[info.id] = info
        self._refresh()

    def _refresh(self) -> None:
        info = self._current()
        self.icon.active = info is not None
        self.icon.update()
        if info is None:
            self.title.setText(tr("activity.empty"))
            self.sub.setText(tr("app.tagline"))
            self.bar.setRange(0, 1000)
            self.bar.setValue(0)
            self.cancel.hide()
            return
        self.title.setText(info.name)
        self.sub.setText(info.message or "…")
        if info.progress is None:
            self.bar.setRange(0, 0)  # indeterminate: never a fake percentage
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(info.progress * 1000))
        self.cancel.setEnabled(True)
        self.cancel.show()
