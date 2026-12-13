from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget


class BarChart(QWidget):
    """Small column chart: one bar per label. Colours are set from the theme tokens."""

    def __init__(self, labels: list[str], every: int = 1) -> None:
        super().__init__()
        self._labels = labels
        self._values = [0] * len(labels)
        self._every = every
        self._colors = ("#2a2a2a", "#b3b3b3", "#1ed760")  # track, text, bar
        self.setMinimumHeight(120)

    def set_colors(self, track: str, text: str, bar: str) -> None:
        self._colors = (track, text, bar)
        self.update()

    def set_values(self, values: list[int]) -> None:
        self._values = list(values)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        track, text, bar = (QColor(c) for c in self._colors)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self._values)
        if not n:
            return
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        label_h = 16
        top = 4
        height = self.height() - label_h - top
        slot = self.width() / n
        width = max(2.0, slot * 0.62)
        peak = max(self._values) or 1
        for i, v in enumerate(self._values):
            x = i * slot + (slot - width) / 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track)
            p.drawRoundedRect(QRectF(x, top, width, height), 3, 3)
            if v:
                h = max(3.0, height * v / peak)
                p.setBrush(bar)
                p.drawRoundedRect(QRectF(x, top + height - h, width, h), 3, 3)
            if i % self._every == 0:
                p.setPen(text)
                p.drawText(QRectF(i * slot - slot / 2, top + height + 2, slot * 2, label_h),
                           Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self._labels[i])
        p.end()
