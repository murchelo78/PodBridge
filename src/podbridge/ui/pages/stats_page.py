from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.statistics.playback import Row, TrackInfo, guess_from_path, summarize
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.barchart import BarChart
from podbridge.ui.widgets.basic import card, fit_button, label

_PERIODS = (("stats.period_all", None), ("stats.period_90", 90), ("stats.period_30", 30), ("stats.period_7", 7))


def hours_text(ms: int) -> str:
    minutes = ms // 60000
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def make_resolver(controller: Controller, uid: str):
    """rel path -> TrackInfo from the Device library scan (tags), or None to fall back to the folder layout."""
    index = {t.rel: t for t in (controller.device_tracks(uid) or [])}

    def resolve(rel: str) -> TrackInfo | None:
        t = index.get(rel)
        if t is None or not (t.title or t.artist):
            return None
        guess = guess_from_path(rel)
        return TrackInfo(t.title or guess.title, t.artist or guess.artist, t.album or guess.album)

    return resolve


class StatsPage(QWidget):
    """Listening statistics from the Rockbox playback log on the connected iPod."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.listening_stats"), "title"))
        head.addStretch()
        self.period = QComboBox()
        for key, _days in _PERIODS:
            self.period.addItem(tr(key))
        self.period.currentIndexChanged.connect(lambda _i: self.refresh())
        head.addWidget(self.period)
        self.reload_btn = QPushButton(tr("stats.reload"))
        fit_button(self.reload_btn)
        self.reload_btn.clicked.connect(controller.read_plays)
        head.addWidget(self.reload_btn)
        root.addLayout(head)
        self.note = label("", "muted", wrap=True)
        root.addWidget(self.note)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.values: dict[str, object] = {}
        for key in ("plays", "time", "tracks", "skips"):
            frame = card()
            box = QVBoxLayout(frame)
            value = label("–", "h2")
            box.addWidget(value)
            box.addWidget(label(tr(f"stats.{key}"), "muted"))
            self.values[key] = value
            cards.addWidget(frame)
        root.addLayout(cards)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.tables: dict[str, QTableWidget] = {}
        for n, (key, cols) in enumerate((("tracks_top", ("stats.col_track", "stats.col_artist")),
                                          ("artists_top", ("stats.col_artist", "")),
                                          ("albums_top", ("stats.col_album", "stats.col_artist")))):
            box = QVBoxLayout()
            box.addWidget(label(tr(f"stats.{key}"), "h2"))
            table = QTableWidget(0, 4)
            table.setHorizontalHeaderLabels([tr(cols[0]), tr(cols[1]) if cols[1] else "", tr("stats.col_plays"),
                                             tr("stats.col_time")])
            table.verticalHeader().hide()
            table.setShowGrid(False)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            table.setMinimumHeight(300)
            h = table.horizontalHeader()
            h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            if not cols[1]:
                table.setColumnHidden(1, True)
            box.addWidget(table)
            self.tables[key] = table
            grid.addLayout(box, 0 if n < 2 else 1, n if n < 2 else 0, 1, 1 if n < 2 else 2)
        root.addLayout(grid)

        root.addWidget(label(tr("stats.by_hour"), "h2"))
        self.hours = BarChart([f"{h}" for h in range(24)], every=2)
        root.addWidget(self.hours)
        root.addWidget(label(tr("stats.by_weekday"), "h2"))
        self.weekdays = BarChart([tr(f"stats.wd{d}") for d in range(7)])
        root.addWidget(self.weekdays)
        root.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        controller.active_device_changed.connect(lambda _d: self._device_changed())
        controller.plays_ready.connect(lambda _uid: self.refresh())
        controller.device_library_ready.connect(lambda _uid: self.refresh())
        self.refresh()

    def apply_tokens(self, t) -> None:
        for chart in (self.hours, self.weekdays):
            chart.set_colors(t.surface_alt, t.muted, t.accent)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        device = self.controller.active_device()
        if device is not None and self.controller.plays(device.uid) is None:
            self.controller.read_plays()

    def _device_changed(self) -> None:
        self.refresh()

    def _resolver(self, uid: str):
        return make_resolver(self.controller, uid)

    def refresh(self) -> None:
        device = self.controller.active_device()
        plays = self.controller.plays(device.uid) if device else None
        if device is None:
            self.note.setText(tr("device_library.no_device"))
            plays = []
        elif plays is None:
            self.note.setText(tr("stats.reading"))
            plays = []
        elif not plays:
            self.note.setText(tr("stats.none"))
        days = _PERIODS[self.period.currentIndex()][1]
        stats = summarize(plays, self._resolver(device.uid) if device else None, days)
        if plays:
            self.note.setText(tr("stats.range", first=stats.first.strftime("%Y-%m-%d") if stats.first else "",
                                 last=stats.last.strftime("%Y-%m-%d %H:%M") if stats.last else "",
                                 days=stats.active_days))
        self.values["plays"].setText(str(stats.plays))
        self.values["time"].setText(hours_text(stats.ms))
        self.values["tracks"].setText(str(stats.distinct_tracks))
        self.values["skips"].setText(str(stats.skips))
        unknown = tr("browse.unknown_artist")
        self._fill("tracks_top", stats.top_tracks, unknown)
        self._fill("artists_top", stats.top_artists, unknown)
        self._fill("albums_top", stats.top_albums, unknown)
        self.hours.set_values(stats.by_hour)
        self.weekdays.set_values(stats.by_weekday)

    def _fill(self, key: str, rows: list[Row], unknown: str) -> None:
        table = self.tables[key]
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            cells = [unknown if row.name == "?" else row.name, row.sub, str(row.plays), hours_text(row.ms)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c >= 2:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                table.setItem(r, c, item)
