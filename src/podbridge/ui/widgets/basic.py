"""Small reusable widgets: labels with roles, cards, storage bar, device illustration."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from podbridge.device_manager.models import DeviceInfo
from podbridge.localization.i18n import tr
from podbridge.ui.formatting import format_bytes


def label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def card() -> QFrame:
    frame = QFrame()
    frame.setProperty("card", True)
    return frame


class StorageBar(QWidget):
    """Used/total bar. Shows an explicit 'unavailable' state instead of an empty bar."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._used: int | None = None
        self._total: int | None = None
        self._track = QColor("#c8c8d0")
        self._fill = QColor("#5148e8")
        self._text = QColor("#1d1d1f")

    def set_colors(self, track: str, fill: str, text: str) -> None:
        self._track, self._fill, self._text = QColor(track), QColor(fill), QColor(text)
        self.update()

    def set_usage(self, used: int | None, total: int | None) -> None:
        self._used, self._total = used, total
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar = QRectF(0, 0, self.width(), 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(self._track))
        p.drawRoundedRect(bar, 3, 3)
        if self._used is not None and self._total:
            frac = max(0.0, min(1.0, self._used / self._total))
            p.setBrush(QBrush(self._fill))
            p.drawRoundedRect(QRectF(0, 0, max(8.0, self.width() * frac), 6), 3, 3)
            text = tr("storage.usage", used=format_bytes(self._used), total=format_bytes(self._total))
        else:
            text = tr("common.unavailable")
        p.setPen(QPen(self._text))
        p.drawText(QRectF(0, 12, self.width(), 24), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


class DeviceIllustration(QWidget):
    """Stylised vector iPod (body colour from the model table). Not a photo-realistic render."""

    _BODY = {"white": "#f2f2f4", "black": "#2b2b2e", "silver": "#c9cbd1"}

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(132, 216)
        self._device: DeviceInfo | None = None

    def set_device(self, device: DeviceInfo | None) -> None:
        self._device = device
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.width() / 110, self.height() / 180)
        d = self._device
        body = QColor(self._BODY.get(d.color or "", "#9a9aa2") if d else "#6c6c74")
        dark_body = body.lightness() < 90
        edge = QColor("#707078") if not dark_body else QColor("#8a8a92")
        p.setPen(QPen(edge, 2))
        p.setBrush(QBrush(body))
        p.drawRoundedRect(QRectF(6, 4, 98, 172), 14, 14)
        screen = QRectF(18, 16, 74, 56)
        p.setBrush(QBrush(QColor("#0e1a2b") if d else QColor("#3a3a40")))
        p.setPen(QPen(QColor("#555560"), 1))
        p.drawRoundedRect(screen, 4, 4)
        wheel = QColor("#d8d8dc") if dark_body else QColor("#e9e9ec")
        if body.lightness() > 200:
            wheel = QColor("#d6d6da")
        p.setPen(QPen(edge, 1))
        p.setBrush(QBrush(wheel))
        p.drawEllipse(QRectF(17, 88, 76, 76))
        p.setBrush(QBrush(body))
        p.drawEllipse(QRectF(43, 114, 24, 24))


class PagePlaceholder(QWidget):
    """Honest 'not available yet' page for features scheduled in later phases."""

    def __init__(self, feature: str, phase: str) -> None:
        super().__init__()
        outer = QHBoxLayout(self)
        outer.setContentsMargins(32, 32, 32, 32)
        column = QVBoxLayout()
        column.setSpacing(10)
        title = label(tr("planned.title", feature=feature), "title", wrap=True)
        body = label(tr("planned.body", phase=phase), "muted", wrap=True)
        for w in (title, body):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setMinimumWidth(420)
            w.setMaximumWidth(560)
        column.addStretch()
        column.addWidget(title)
        column.addWidget(body)
        column.addStretch()
        outer.addStretch()
        outer.addLayout(column)
        outer.addStretch()


def fit_button(button, extra: int = 56) -> None:
    """Make a button at least as wide as its (bold) text plus the theme's padding, so labels never get clipped."""
    from PySide6.QtGui import QFont, QFontMetrics

    font = QFont(button.font())
    font.setPixelSize(14)
    font.setBold(True)
    button.setMinimumWidth(QFontMetrics(font).horizontalAdvance(button.text()) + extra)
