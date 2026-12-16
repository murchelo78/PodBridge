from __future__ import annotations

import sys

import logging

from pathlib import Path

from PySide6.QtCore import QTimer, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, 
    QApplication, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QMessageBox, QVBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QStackedWidget, QWidget,
)

from podbridge.app import AppContext
from podbridge.localization.i18n import tr
from podbridge.ui import theme
from podbridge.ui.controller import Controller
from podbridge.ui.pages.devices import DevicesPage
from podbridge.ui.pages.browse_page import BrowsePage
from podbridge.ui.pages.device_library_page import DeviceLibraryPage
from podbridge.ui.pages.equalizer_page import EqualizerPage
from podbridge.ui.pages.playlists_page import PlaylistsPage
from podbridge.ui.pages.overview import OverviewPage
from podbridge.ui.pages.settings_page import SettingsPage
from podbridge.ui.pages.stats_page import StatsPage
from podbridge.ui.pages.sources_page import SourcesPage
from podbridge.ui.pages.photos_page import PhotosPage
from podbridge.ui.pages.videos_page import VideosPage
from podbridge.ui.pages.artwork_page import ArtworkPage
from podbridge.ui.pages.backup_page import BackupPage
from podbridge.ui.pages.wrapped_page import WrappedPage
from podbridge.ui.pages.diagnostics_page import DiagnosticsPage
from podbridge.ui.pages.rockbox_page import RockboxManagerPage
from podbridge.ui.pages.songs import SongsPage
from podbridge.ui.widgets.basic import PagePlaceholder, label
from podbridge.ui.widgets.sidebar import FIRST_ROLE, HEADER_ROLE, SidebarDelegate
from podbridge.ui.widgets.transferbar import TransferBar

# (nav key, phase in which the page becomes real). None = implemented in this version.
_SECTIONS: list[tuple[str, list[tuple[str, str | None]]]] = [
    ("nav.library", [("nav.overview", None), ("nav.songs", None), ("nav.albums", None),
                     ("nav.artists", None), ("nav.videos", None), ("nav.photos", None), ("nav.sources", None),
                     ("nav.playlists", None)]),
    ("nav.devices", [("nav.connected_ipods", None), ("nav.device_library", None)]),
    ("nav.tools", [("nav.equalizer", None), ("nav.smart_artwork", None),
                   ("nav.rockbox_manager", None), ("nav.diagnostics", None),
                   ("nav.backup", None)]),
    ("nav.personal", [("nav.listening_stats", None), ("nav.wrapped", None)]),
    ("", [("nav.settings", None)]),
]


log = logging.getLogger(__name__)


def _running_elevated() -> bool:
    """True when the app runs as Windows administrator (drops from a normal Explorer are blocked)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext, controller: Controller) -> None:
        super().__init__()
        self.ctx = ctx
        self.controller = controller
        self.setWindowTitle(f"{tr('app.title')} — {tr('app.tagline')}")
        self.resize(1280, 820)
        self.setMinimumSize(900, 620)

        central = QWidget()
        central.setObjectName("root")
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)
        columns = QHBoxLayout()
        columns.setSpacing(8)
        side = QFrame()
        side.setObjectName("sidebarPanel")
        side.setFixedWidth(248)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 18, 8, 8)
        side_layout.setSpacing(0)
        brand = label(tr("app.title"), "brand")
        brand.setContentsMargins(18, 0, 0, 0)
        tagline = label(tr("app.tagline"), "muted")
        tagline.setContentsMargins(18, 0, 0, 10)
        side_layout.addWidget(brand)
        side_layout.addWidget(tagline)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar_delegate = SidebarDelegate(self.sidebar)
        self.sidebar.setItemDelegate(self.sidebar_delegate)
        side_layout.addWidget(self.sidebar, 1)
        content = QFrame()
        content.setObjectName("content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        content_layout.addWidget(self.stack)
        columns.addWidget(side)
        columns.addWidget(content, 1)
        outer.addLayout(columns, 1)
        self.transfer_bar = TransferBar(controller)
        outer.addWidget(self.transfer_bar)
        self.setCentralWidget(central)

        self.overview = OverviewPage(controller)
        factories = {
            "nav.overview": lambda: self.overview,
            "nav.songs": lambda: SongsPage(controller),
            "nav.albums": lambda: BrowsePage(controller, "albums"),
            "nav.artists": lambda: BrowsePage(controller, "artists"),
            "nav.connected_ipods": lambda: DevicesPage(controller),
            "nav.equalizer": lambda: EqualizerPage(controller),
            "nav.device_library": lambda: DeviceLibraryPage(controller),
            "nav.playlists": lambda: PlaylistsPage(controller),
            "nav.videos": lambda: VideosPage(controller),
            "nav.photos": lambda: PhotosPage(controller),
            "nav.sources": lambda: SourcesPage(controller),
            "nav.smart_artwork": lambda: ArtworkPage(controller),
            "nav.rockbox_manager": lambda: RockboxManagerPage(controller),
            "nav.diagnostics": lambda: DiagnosticsPage(controller),
            "nav.backup": lambda: BackupPage(controller),
            "nav.listening_stats": lambda: StatsPage(controller),
            "nav.wrapped": lambda: WrappedPage(controller),
            "nav.settings": lambda: SettingsPage(controller, self.apply_theme),
        }
        self._index_for_row: dict[int, int] = {}
        first_row = None
        for header, items in _SECTIONS:
            if header:
                item = QListWidgetItem(tr(header).upper())
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                item.setData(HEADER_ROLE, True)
                item.setData(FIRST_ROLE, self.sidebar.count() == 0)
                self.sidebar.addItem(item)
            for key, phase in items:
                page = factories[key]() if key in factories else PagePlaceholder(tr(key), phase or "")
                self.stack.addWidget(page)
                entry = QListWidgetItem(tr(key))
                self.sidebar.addItem(entry)
                row = self.sidebar.row(entry)
                self._index_for_row[row] = self.stack.count() - 1
                if first_row is None:
                    first_row = row
        self._header_color_rows = [
            i for i in range(self.sidebar.count())
            if not (self.sidebar.item(i).flags() & Qt.ItemFlag.ItemIsSelectable)
        ]
        self.sidebar.currentRowChanged.connect(self._on_row)
        self.sidebar.setCurrentRow(first_row or 0)
        controller.music_root_needed.connect(self._ask_music_root)
        controller.cue_choice_needed.connect(self._ask_cue_choice)
        controller.destination_choice_needed.connect(self._ask_destination)
        self.setAcceptDrops(True)  # drop anywhere in the window, not only on the drop zone
        if _running_elevated():
            log.warning("Running as administrator: Windows blocks drag and drop from Explorer")
            QTimer.singleShot(800, lambda: controller.message.emit(tr("drop.elevated")))
        self.apply_theme()
        app = QApplication.instance()
        if app is not None:
            app.styleHints().colorSchemeChanged.connect(lambda _s: self.apply_theme())

    def choose_music_root(self, device) -> Path | None:
        """Ask where the music lives on the iPod. Overridable in tests."""
        QMessageBox.information(self, tr("transfer.root_title"), tr("transfer.root_body"))
        start = device.mount_point / "Music"
        start = start if start.is_dir() else device.mount_point
        folder = QFileDialog.getExistingDirectory(self, tr("transfer.root_title"), str(start))
        return Path(folder) if folder else None

    def choose_cue_mode(self, count: int) -> tuple[str | None, bool]:
        """Ask whether CUE images are split into tracks. Overridable in tests."""
        box = QMessageBox(self)
        box.setWindowTitle(tr("cue.ask_title"))
        box.setText(tr("cue.ask_body", count=count))
        split = box.addButton(tr("cue.ask_split"), QMessageBox.ButtonRole.AcceptRole)
        copy = box.addButton(tr("cue.ask_copy"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        remember = QCheckBox(tr("cue.ask_remember"))
        box.setCheckBox(remember)
        box.exec()
        clicked = box.clickedButton()
        if clicked is split:
            return "split", remember.isChecked()
        if clicked is copy:
            return "copy", remember.isChecked()
        return None, False

    def choose_destination(self, device, options) -> tuple[object | None, bool]:
        """Ask where this batch of music goes (Rockbox, Apple firmware or both). Overridable in tests."""
        from podbridge.device_manager.destinations import Destination
        labels = {Destination.ROCKBOX: tr("dest.rockbox"), Destination.APPLE: tr("dest.apple"),
                  Destination.BOTH: tr("dest.both")}
        box = QMessageBox(self)
        box.setWindowTitle(tr("dest.title"))
        box.setText(tr("dest.body", name=device.name.replace("&", "&&")))
        buttons = {box.addButton(labels[o].replace("&", "&&"), QMessageBox.ButtonRole.AcceptRole): o for o in options}
        box.addButton(QMessageBox.StandardButton.Cancel)
        remember = QCheckBox(tr("dest.remember"))
        box.setCheckBox(remember)
        box.exec()
        chosen = buttons.get(box.clickedButton())
        return chosen, bool(chosen is not None and remember.isChecked())

    def _ask_destination(self, device, options) -> None:
        choice, remember = self.choose_destination(device, options)
        self.controller.provide_destination_choice(choice, remember)

    def _ask_cue_choice(self, count: int) -> None:
        choice, remember = self.choose_cue_mode(count)
        self.controller.provide_cue_choice(choice, remember)

    # ---- window-wide drag & drop
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        log.info("drag enter: formats=%s", event.mimeData().formats())
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.controller.import_paths(paths)

    def _ask_music_root(self, device) -> None:
        self.controller.provide_music_root(self.choose_music_root(device))

    def _on_row(self, row: int) -> None:
        index = self._index_for_row.get(row)
        if index is not None:
            self.stack.setCurrentIndex(index)
            self._fade_in(self.stack.currentWidget())

    def _fade_in(self, widget: QWidget) -> None:
        """Short fade when switching pages (micro-interaction)."""
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", widget)
        anim.setDuration(180)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda: widget.setGraphicsEffect(None))
        anim.start()
        self._anim = anim

    def apply_theme(self) -> None:
        tokens = theme.tokens_for(self.ctx.settings.get("theme"), self.ctx.settings.get("accent"))
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.stylesheet(tokens))
        self.overview.apply_tokens(tokens)
        for i in range(self.stack.count()):
            page = self.stack.widget(i)
            if page is not self.overview and hasattr(page, "apply_tokens"):
                page.apply_tokens(tokens)
        self.transfer_bar.set_accent(tokens.accent)
        from PySide6.QtGui import QColor

        self.sidebar_delegate.set_colors(tokens.accent, tokens.muted, tokens.border)
        self.sidebar.viewport().update()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.controller.stop()
        super().closeEvent(event)
