from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.statistics.playback import Row
from podbridge.ui.controller import Controller
from podbridge.ui.pages.stats_page import hours_text, make_resolver
from podbridge.ui.widgets.basic import fit_button, label
from podbridge.wrapped.build import Wrapped, build_wrapped, years_with_plays


class Slide(QWidget):
    """One story card: accent gradient background, big white text."""

    def __init__(self) -> None:
        super().__init__()
        self.top = QColor("#1d4a31")
        self.bottom = QColor("#101010")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(48, 40, 48, 40)
        self.lay.setSpacing(10)

    def set_colors(self, top: str, bottom: str) -> None:
        self.top, self.bottom = QColor(top), QColor(bottom)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        grad = QLinearGradient(QPointF(0, 0), QPointF(0, self.height()))
        grad.setColorAt(0, self.top)
        grad.setColorAt(1, self.bottom)
        p.fillRect(self.rect(), grad)

    def text(self, content: str, size: int, bold: bool = True, color: str = "#ffffff", align=Qt.AlignmentFlag.AlignLeft) -> QLabel:
        lab = QLabel(content)
        lab.setWordWrap(True)
        lab.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lab.setAlignment(align)
        lab.setStyleSheet(f"color: {color}; font-size: {size}px; font-weight: {800 if bold else 400}; background: transparent;")
        self.lay.addWidget(lab)
        return lab


def _rows(slide: Slide, rows: list[Row], unknown: str, with_sub: bool) -> None:
    for n, r in enumerate(rows, 1):
        name = unknown if r.name == "?" else r.name
        slide.text(f"{n}.  {name}", 24)
        detail = tr("wrapped.plays_n", count=r.plays) + (f" · {r.sub}" if with_sub and r.sub else "")
        slide.text(detail, 15, False, "#c8c8c8")


class WrappedPage(QWidget):
    """A year in music from the iPod's playback log, as swipeable cards that can be saved as pictures."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.data: Wrapped | None = None
        self.slides: list[Slide] = []
        self._accent, self._deep = "#1d4a31", "#101010"
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.wrapped"), "title"))
        head.addStretch()
        self.year = QComboBox()
        self.year.currentIndexChanged.connect(lambda _i: self._build())
        head.addWidget(self.year)
        root.addLayout(head)
        self.note = label("", "muted", wrap=True)
        root.addWidget(self.note)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        nav = QHBoxLayout()
        self.prev_btn = QPushButton(tr("wrapped.prev"))
        self.next_btn = QPushButton(tr("wrapped.next"))
        self.save_btn = QPushButton(tr("wrapped.save"))
        self.count = label("", "muted")
        for b in (self.prev_btn, self.next_btn, self.save_btn):
            fit_button(b)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.next_btn)
        nav.addWidget(self.count)
        nav.addStretch()
        nav.addWidget(self.save_btn)
        root.addLayout(nav)
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        self.next_btn.clicked.connect(lambda: self._go(1))
        self.save_btn.clicked.connect(self._save)
        controller.active_device_changed.connect(lambda _d: self.refresh())
        controller.plays_ready.connect(lambda _uid: self.refresh())
        controller.device_library_ready.connect(lambda _uid: self._build())
        self.refresh()

    def apply_tokens(self, t) -> None:
        self._accent, self._deep = t.header_tint, "#101010" if t.bg == "#000000" else t.panel
        for slide in self.slides:
            slide.set_colors(self._accent, self._deep)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.plays(device.uid) is None:
            self.controller.read_plays()
        if device is not None and self.controller.device_tracks(device.uid) is None:
            self.controller.scan_device_library()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        device = self.controller.active_device()
        plays = self.controller.plays(device.uid) if device else None
        self.year.blockSignals(True)
        self.year.clear()
        if device is None:
            self.note.setText(tr("device_library.no_device"))
        elif plays is None:
            self.note.setText(tr("stats.reading"))
        elif not plays:
            self.note.setText(tr("stats.none"))
        else:
            self.note.setText(tr("wrapped.note"))
            for y in years_with_plays(plays):
                self.year.addItem(str(y), y)
        self.year.blockSignals(False)
        self._build()

    def _clear(self) -> None:
        self.slides = []
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()

    def _build(self) -> None:
        self._clear()
        device = self.controller.active_device()
        plays = self.controller.plays(device.uid) if device else None
        year = self.year.currentData()
        self.data = None
        if device is not None and plays and year is not None:
            self.data = build_wrapped(plays, year, make_resolver(self.controller, device.uid))
        if self.data is None:
            self.count.setText("")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            self.save_btn.setEnabled(False)
            return
        for slide in self._slides(self.data):
            slide.set_colors(self._accent, self._deep)
            self.slides.append(slide)
            scroll = QScrollArea()  # keeps long cards readable instead of squeezing the text
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(slide)
            self.stack.addWidget(scroll)
        self.stack.setCurrentIndex(0)
        self._update_nav()

    def _slides(self, d: Wrapped) -> list[Slide]:
        unknown = tr("browse.unknown_artist")
        out = []
        s = Slide()
        s.lay.addStretch()
        s.text(tr("wrapped.intro", year=d.year), 20, False, "#d8d8d8")
        s.text(hours_text(d.minutes * 60000), 64)
        s.text(tr("wrapped.intro_sub"), 20, False, "#d8d8d8")
        s.text(tr("wrapped.totals", plays=d.plays, tracks=d.distinct_tracks, days=d.active_days), 16, False, "#bdbdbd")
        s.lay.addStretch()
        out.append(s)
        if d.top_artists:
            a = d.top_artists[0]
            s = Slide()
            s.lay.addStretch()
            s.text(tr("wrapped.top_artist"), 20, False, "#d8d8d8")
            s.text(unknown if a.name == "?" else a.name, 52)
            s.text(tr("wrapped.plays_n", count=a.plays) + " · " + hours_text(a.ms), 20, False, "#d8d8d8")
            s.lay.addStretch()
            out.append(s)
        for title, rows, sub in ((tr("wrapped.top_tracks"), d.top_tracks, True), (tr("wrapped.top_albums"), d.top_albums, True),
                                 (tr("wrapped.top_artists"), d.top_artists, False)):
            if rows:
                s = Slide()
                s.text(title, 30)
                s.lay.addSpacing(8)
                _rows(s, rows, unknown, sub)
                s.lay.addStretch()
                out.append(s)
        s = Slide()
        s.lay.addStretch()
        s.text(tr("wrapped.rhythm"), 30)
        if d.peak_hour is not None:
            s.text(tr("wrapped.peak_hour", hour=f"{d.peak_hour:02d}:00"), 22, False)
        if d.peak_weekday is not None:
            s.text(tr("wrapped.peak_day", day=tr(f"stats.wd{d.peak_weekday}")), 22, False)
        if d.busiest_day:
            s.text(tr("wrapped.busiest", date=d.busiest_day.isoformat(), time=hours_text(d.busiest_minutes * 60000)), 22, False)
        if d.longest_streak:
            s.text(tr("wrapped.streak", days=d.longest_streak, end=d.longest_streak_end.isoformat()), 22, False)
        s.lay.addStretch()
        out.append(s)
        s = Slide()
        s.lay.addStretch()
        s.text(tr("wrapped.summary", year=d.year), 30)
        s.text(hours_text(d.minutes * 60000), 52)
        s.text(tr("wrapped.summary_counts", plays=d.plays, tracks=d.distinct_tracks, artists=d.distinct_artists), 20, False)
        s.text(tr("wrapped.skips", count=d.skips), 16, False, "#bdbdbd")
        s.text("PodBridge · Plug. Drop. Listen.", 14, False, "#9a9a9a")
        s.lay.addStretch()
        out.append(s)
        return out

    def _go(self, step: int) -> None:
        self.stack.setCurrentIndex(max(0, min(self.stack.count() - 1, self.stack.currentIndex() + step)))
        self._update_nav()

    def _update_nav(self) -> None:
        i, n = self.stack.currentIndex(), self.stack.count()
        self.prev_btn.setEnabled(i > 0)
        self.next_btn.setEnabled(i < n - 1)
        self.save_btn.setEnabled(n > 0)
        self.count.setText(f"{i + 1} / {n}")

    def choose_path(self) -> Path | None:
        """Where to save the picture. Overridable in tests."""
        name, _ = QFileDialog.getSaveFileName(self, tr("wrapped.save"), f"podbridge-wrapped-{self.year.currentData()}.png",
                                              "PNG (*.png)")
        return Path(name) if name else None

    def _save(self) -> None:
        i = self.stack.currentIndex()
        widget = self.slides[i] if 0 <= i < len(self.slides) else None
        path = self.choose_path()
        if widget is None or path is None:
            return
        try:
            ok = widget.grab().save(str(path), "PNG")
        except OSError:
            ok = False
        self.controller.message.emit(tr("wrapped.saved", path=str(path)) if ok else tr("wrapped.save_failed"))
