"""Delegate that gives the navigation sidebar clear sections: spaced, letter-spaced headers with a rule,
and a green bar on the selected entry."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

HEADER_ROLE = Qt.ItemDataRole.UserRole + 1
FIRST_ROLE = Qt.ItemDataRole.UserRole + 2


class SidebarDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.accent = QColor("#1ed760")
        self.muted = QColor("#b3b3b3")
        self.rule = QColor("#333333")

    def set_colors(self, accent: str, muted: str, rule: str) -> None:
        self.accent, self.muted, self.rule = QColor(accent), QColor(muted), QColor(rule)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        if index.data(HEADER_ROLE):
            return QSize(0, 34 if index.data(FIRST_ROLE) else 52)
        return QSize(0, 38)

    def paint(self, painter: QPainter, option, index) -> None:
        if not index.data(HEADER_ROLE):
            super().paint(painter, option, index)
            if option.state & QStyle.StateFlag.State_Selected:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self.accent)
                r = option.rect
                painter.drawRoundedRect(QRectF(r.left() + 2, r.top() + 9, 4, r.height() - 18), 2, 2)
                painter.restore()
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        font = QFont(option.font)
        font.setPixelSize(11)
        font.setBold(True)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.6)
        painter.setFont(font)
        first = bool(index.data(FIRST_ROLE))
        if not first:
            painter.setPen(QPen(self.rule, 1))
            y = r.top() + 14
            painter.drawLine(r.left() + 14, y, r.right() - 14, y)
        text_rect = QRectF(r.left() + 14, r.top() + (6 if first else 26), r.width() - 28, 20)
        painter.setPen(self.accent)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()
