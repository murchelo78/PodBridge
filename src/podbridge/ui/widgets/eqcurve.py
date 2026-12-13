from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from podbridge.rockbox import equalizer as eq

F_LO, F_HI = 20.0, 20000.0
DB_RANGE = 15.0  # the plot shows +-15 dB; values beyond that stay editable in the spin boxes


class EqCurve(QWidget):
    """Interactive response curve: drag a node to change cutoff (x) and gain (y); wheel changes Q."""

    changed = Signal(object)  # Preset

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(560, 260)
        self.setMouseTracking(True)
        self._preset = eq.Preset()
        self._drag: int | None = None
        self._colors = ("#1a1a1a", "#333333", "#b3b3b3", "#1ed760")

    def set_colors(self, panel: str, border: str, muted: str, accent: str) -> None:
        self._colors = (panel, border, muted, accent)
        self.update()

    def set_preset(self, preset: eq.Preset) -> None:
        self._preset = preset
        self.update()

    # ---- coordinate mapping
    def _plot(self) -> QRectF:
        return QRectF(44, 12, max(self.width() - 60, 10), max(self.height() - 38, 10))

    def _x(self, f: float) -> float:
        r = self._plot()
        return r.left() + r.width() * math.log(f / F_LO) / math.log(F_HI / F_LO)

    def _y(self, db: float) -> float:
        r = self._plot()
        return r.center().y() - (max(-DB_RANGE, min(DB_RANGE, db)) / DB_RANGE) * r.height() / 2

    def _freq(self, x: float) -> float:
        r = self._plot()
        t = min(max((x - r.left()) / r.width(), 0.0), 1.0)
        return F_LO * (F_HI / F_LO) ** t

    def _db(self, y: float) -> float:
        r = self._plot()
        return (r.center().y() - y) / (r.height() / 2) * DB_RANGE

    def node_pos(self, index: int) -> QPointF:
        b = self._preset.bands[index]
        return QPointF(self._x(b.cutoff), self._y(b.gain / 10))

    # ---- painting
    def paintEvent(self, _e) -> None:  # noqa: N802
        panel, border, muted, accent = (QColor(c) for c in self._colors)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        p.fillRect(self.rect(), panel)
        p.setFont(QFont(self.font().family(), 8))
        grid = QPen(border, 1)
        for db in range(-15, 16, 5):
            y = self._y(db)
            p.setPen(QPen(muted if db == 0 else border, 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(muted)
            p.drawText(QRectF(0, y - 8, 38, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{db:+d}")
        for f in (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000):
            x = self._x(f)
            p.setPen(grid)
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.setPen(muted)
            p.drawText(QRectF(x - 24, r.bottom() + 4, 48, 16), Qt.AlignmentFlag.AlignCenter,
                       f"{f // 1000}k" if f >= 1000 else str(f))
        freqs = eq.log_grid(200)
        resp = eq.response_db(self._preset, freqs)
        path = QPainterPath()
        for i, (f, db) in enumerate(zip(freqs, resp)):
            pt = QPointF(self._x(f), self._y(db))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        p.setPen(QPen(accent, 2.4))
        p.drawPath(path)
        for i in range(len(self._preset.bands)):
            pos = self.node_pos(i)
            p.setPen(QPen(QColor("#000000"), 2))
            p.setBrush(accent if i == self._drag else panel)
            p.drawEllipse(pos, 8, 8)
            p.setPen(muted if i != self._drag else QColor("#000000"))
            p.drawText(QRectF(pos.x() - 8, pos.y() - 8, 16, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))

    # ---- interaction
    def _hit(self, pos: QPointF) -> int | None:
        best, dist = None, 16.0
        for i in range(len(self._preset.bands)):
            d = math.hypot(self.node_pos(i).x() - pos.x(), self.node_pos(i).y() - pos.y())
            if d < dist:
                best, dist = i, d
        return best

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = self._hit(e.position())
            self.update()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is None:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._hit(e.position()) is not None
                           else Qt.CursorShape.ArrowCursor)
            return
        b = self._preset.bands[self._drag]
        self._set(self._drag, eq.Band(round(self._freq(e.position().x())), b.q, round(self._db(e.position().y()) * 10)))

    def mouseReleaseEvent(self, _e) -> None:  # noqa: N802
        self._drag = None
        self.update()

    def wheelEvent(self, e) -> None:  # noqa: N802
        i = self._hit(e.position()) if self._drag is None else self._drag
        if i is None:
            return
        b = self._preset.bands[i]
        step = 1 if e.angleDelta().y() > 0 else -1
        self._set(i, eq.Band(b.cutoff, b.q + step, b.gain))

    def _set(self, index: int, band: eq.Band) -> None:
        self._preset = self._preset.with_band(index, band)
        self.update()
        self.changed.emit(self._preset)
