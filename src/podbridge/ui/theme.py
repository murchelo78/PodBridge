"""Theming: a Spotify-inspired dark look (default) plus a light variant, from colour tokens.

Inspired by modern streaming apps: near-black canvas, rounded panels, one vivid green accent,
pill buttons, bold large headings.  No third-party logos or assets are used.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

FONT_STACK = '"Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif'


@dataclass(frozen=True)
class Tokens:
    bg: str  # window canvas behind the panels
    panel: str  # sidebar / content panels
    surface: str  # cards
    surface_alt: str  # hovered / selected cards and rows
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str  # text on top of the accent colour
    drop_hover: str
    header_tint: str  # top colour of the content gradient


DARK = Tokens(
    bg="#000000", panel="#121212", surface="#1a1a1a", surface_alt="#2a2a2a", border="#333333",
    text="#ffffff", muted="#b3b3b3", accent="#1ed760", accent_hover="#3be477",
    accent_text="#000000", drop_hover="#1f2a24", header_tint="#1d4a31",
)
LIGHT = Tokens(
    bg="#e8e8ea", panel="#ffffff", surface="#f4f4f6", surface_alt="#e6e6ea", border="#d0d0d6",
    text="#121212", muted="#5c5c64", accent="#169c46", accent_hover="#1db954",
    accent_text="#ffffff", drop_hover="#e3f3ea", header_tint="#cdeedb",
)


def is_dark(preference: str) -> bool:
    if preference == "dark":
        return True
    if preference == "light":
        return False
    return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light


# accent presets: key -> (colour on dark, colour on light). "green" is the original look.
ACCENTS: dict[str, tuple[str, str]] = {
    "green": ("#1ed760", "#169c46"),
    "blue": ("#3b9cff", "#1d6fd1"),
    "purple": ("#a970ff", "#7b3fd6"),
    "pink": ("#ff5fa2", "#d1317a"),
    "red": ("#ff5a5f", "#d02f36"),
    "orange": ("#ff9a3c", "#d97410"),
    "yellow": ("#ffd23f", "#b88a00"),
    "teal": ("#2ee6d0", "#128f80"),
}


def _rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _mix(a: str, b: str, amount: float) -> str:
    """``amount`` of colour a over colour b."""
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x * amount + y * (1 - amount)) for x, y in zip(ra, rb))


def _text_on(h: str) -> str:
    r, g, b = _rgb(h)
    return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 140 else "#ffffff"


def tokens_for(preference: str, accent: str = "green") -> Tokens:
    dark = is_dark(preference)
    base = DARK if dark else LIGHT
    if accent not in ACCENTS or accent == "green":
        return base
    colour = ACCENTS[accent][0 if dark else 1]
    if dark:
        return replace(base, accent=colour, accent_hover=_mix(colour, "#ffffff", 0.8), accent_text=_text_on(colour),
                       drop_hover=_mix(colour, base.surface, 0.12), header_tint=_mix(colour, "#121212", 0.30))
    return replace(base, accent=colour, accent_hover=_mix(colour, "#ffffff", 0.85), accent_text=_text_on(colour),
                   drop_hover=_mix(colour, "#ffffff", 0.14), header_tint=_mix(colour, "#ffffff", 0.22))


def _check_icon(colour: str) -> str:
    """Path of a small tick image in the given colour (written once, used by the checkbox styles)."""
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.gettempdir()) / "podbridge-ui"
    path = folder / f"check_{colour.lstrip('#')}.svg"
    try:
        if not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
                f'<path d="M3.5 8.5l3 3 6-7" fill="none" stroke="{colour}" stroke-width="2.4" '
                'stroke-linecap="round" stroke-linejoin="round"/></svg>', encoding="utf-8")
    except OSError:
        return ""
    return path.as_posix()


def stylesheet(t: Tokens) -> str:
    tick = _check_icon(t.accent_text)
    tick_rule = f"image: url({tick});" if tick else ""
    return f"""
    * {{ font-family: {FONT_STACK}; font-size: 14px; }}
    QWidget {{ color: {t.text}; }}
    QMainWindow, QDialog, QMessageBox, QFileDialog {{ background: {t.panel}; }}
    QWidget#root {{ background: {t.bg}; }}
    QToolTip {{ background: {t.surface_alt}; color: {t.text}; border: 1px solid {t.border};
                padding: 4px 8px; }}

    QFrame#sidebarPanel {{ background: {t.panel}; border-radius: 12px; }}
    QFrame#content {{ border-radius: 12px; background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {t.header_tint}, stop:0.38 {t.panel}, stop:1 {t.panel}); }}
    QFrame#transferbar {{ background: {t.panel}; border-radius: 12px; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}

    QLabel {{ background: transparent; }}
    QLabel[role="brand"] {{ font-size: 20px; font-weight: 800; }}
    QLabel[role="hero"] {{ font-size: 46px; font-weight: 800; }}
    QLabel[role="title"] {{ font-size: 30px; font-weight: 800; }}
    QLabel[role="h2"] {{ font-size: 21px; font-weight: 700; }}
    QLabel[role="eyebrow"] {{ font-size: 11px; font-weight: 700; color: {t.muted}; letter-spacing: 2px; }}
    QLabel[role="muted"] {{ color: {t.muted}; }}
    QLabel[role="chip"] {{ background: {t.surface_alt}; border-radius: 13px; padding: 4px 12px;
                           font-weight: 600; }}
    QLabel[role="badge"] {{ background: {t.accent}; color: {t.accent_text}; border-radius: 9px;
                            padding: 3px 10px; font-size: 11px; font-weight: 800; }}
    QFrame#art {{ border-radius: 10px; background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {t.surface_alt}, stop:1 {t.surface}); }}
    QFrame[card="true"] {{ background: {t.surface}; border: none; border-radius: 12px; }}

    QListWidget#sidebar {{ background: transparent; border: none; outline: 0; padding: 4px 8px; }}
    QListWidget#sidebar::item {{ padding: 6px 14px 6px 20px; border-radius: 8px; color: {t.muted};
                                 font-weight: 600; font-size: 13px; }}
    QListWidget#sidebar::item:hover {{ color: {t.text}; }}
    QListWidget#sidebar::item:selected {{ background: {t.surface_alt}; color: {t.text}; }}
    QTableView, QTableWidget {{ outline: 0; }}
    QTableView::item:focus, QTableWidget::item:focus {{ border: none; outline: none; }}
    QListWidget {{ background: transparent; border: none; outline: 0; }}
    QListWidget::item {{ padding: 6px 10px; border-radius: 8px; }}
    QListWidget::item:hover {{ background: {t.surface_alt}; }}
    QListWidget::item:selected {{ background: {t.surface_alt}; color: {t.text}; }}

    QPushButton {{ background: transparent; border: 1px solid {t.muted}; border-radius: 17px;
                   padding: 8px 22px; font-weight: 700; }}
    QPushButton:hover {{ border-color: {t.text}; background: {t.surface_alt}; }}
    QPushButton:focus {{ border: 2px solid {t.accent}; }}
    QPushButton:disabled {{ color: {t.muted}; border-color: {t.border}; }}
    QPushButton[primary="true"] {{ background: {t.accent}; color: {t.accent_text}; border: none; }}
    QPushButton:checked {{ background: {t.surface_alt}; border-color: {t.accent}; color: {t.text}; }}
    QPushButton[primary="true"]:disabled {{ background: {t.surface_alt}; color: {t.muted}; border: none; }}
    QPushButton[primary="true"]:hover {{ background: {t.accent_hover}; }}

    QCheckBox {{ spacing: 10px; font-weight: 600; }}
    QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 2px solid {t.muted}; }}
    QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; {tick_rule} }}

    QLineEdit {{ background: {t.surface_alt}; border: 2px solid transparent; border-radius: 20px;
                 padding: 9px 16px; }}
    QLineEdit:hover {{ border-color: {t.border}; }}
    QLineEdit:focus {{ border-color: {t.text}; }}
    QSpinBox, QDoubleSpinBox {{ background: {t.surface_alt}; border: 2px solid transparent; border-radius: 10px;
                 padding: 6px 10px; color: {t.text}; }}
    QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t.border}; }}
    QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {t.accent}; }}
    QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {t.muted}; }}
    QScrollArea, QScrollArea > QWidget > QWidget#eqInner {{ background: transparent; border: none; }}
    QComboBox {{ background: {t.surface_alt}; border: 2px solid transparent; border-radius: 10px;
                 padding: 7px 12px; }}
    QComboBox:hover {{ border-color: {t.border}; }}
    QComboBox:focus {{ border-color: {t.accent}; }}
    QComboBox QAbstractItemView {{ background: {t.surface_alt}; color: {t.text}; border: none;
        selection-background-color: {t.accent}; selection-color: {t.accent_text}; padding: 4px; }}

    QTableView {{ background: transparent; alternate-background-color: transparent; border: none;
                  gridline-color: transparent; outline: 0;
                  selection-background-color: {t.surface_alt}; selection-color: {t.text}; }}
    QTableView::item {{ padding: 0 8px; border-radius: 0; }}
    QTableView::indicator {{ width: 16px; height: 16px; border: 2px solid {t.muted}; border-radius: 4px;
                             background: transparent; }}
    QTableView::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; {tick_rule} }}
    QTableView::item:hover {{ background: {t.surface_alt}; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ background: transparent; color: {t.muted}; border: none;
        border-bottom: 1px solid {t.border}; padding: 8px; font-weight: 700; font-size: 12px; }}

    QProgressBar {{ background: {t.surface_alt}; border: none; border-radius: 2px; max-height: 4px;
                    min-height: 4px; text-align: center; color: transparent; }}
    QProgressBar::chunk {{ background: {t.accent}; border-radius: 2px; }}

    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t.surface_alt}; border-radius: 4px; min-height: 36px; }}
    QScrollBar::handle:vertical:hover {{ background: {t.muted}; }}
    QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {t.surface_alt}; border-radius: 4px; min-width: 36px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """
