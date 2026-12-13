"""Rounded album thumbnails (with a generated placeholder when there is no cover)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPixmap

from podbridge.artwork.covers import find_cover_bytes
from podbridge.music_library.scanner import find_folder_artwork

_cache: dict[tuple[str, int], QPixmap] = {}


def _rounded(source: QPixmap, size: int, radius: float) -> QPixmap:
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, source)
    p.end()
    return out


def placeholder(size: int, seed: str = "", radius: float = 6) -> QPixmap:
    hue = (sum(map(ord, seed)) * 37) % 360
    base = QPixmap(size, size)
    p = QPainter(base)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor.fromHsl(hue, 110, 70))
    grad.setColorAt(1, QColor.fromHsl((hue + 40) % 360, 120, 38))
    p.fillRect(0, 0, size, size, grad)
    font = QFont()
    font.setPixelSize(int(size * 0.5))
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor(255, 255, 255, 190))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "♪")
    p.end()
    return _rounded(base, size, radius)


def track_thumbnail(track_path: str, size: int = 48) -> QPixmap:
    key = (track_path, size)
    if key in _cache:
        return _cache[key]
    path = Path(track_path)
    pix = None
    try:
        data = find_cover_bytes(path, find_folder_artwork(path.parent))
        if data:
            source = QPixmap()
            if source.loadFromData(data):
                source = source.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
                x, y = (source.width() - size) // 2, (source.height() - size) // 2
                pix = _rounded(source.copy(x, y, size, size), size, 6)
    except Exception:
        pix = None
    if pix is None:
        pix = placeholder(size, path.parent.name)
    if len(_cache) > 400:
        _cache.clear()
    _cache[key] = pix
    return pix
