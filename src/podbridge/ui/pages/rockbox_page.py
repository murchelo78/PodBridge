from __future__ import annotations

import time

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from podbridge.localization.i18n import tr
from podbridge.rockbox.info import RockboxOverview, read_overview
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.widgets.basic import card, fit_button, label

_SHOWN = 12  # names listed per group before "+N more"


def _names(items: list[str]) -> str:
    if not items:
        return tr("rbm.none")
    text = ", ".join(items[:_SHOWN])
    return text + (f" (+{len(items) - _SHOWN})" if len(items) > _SHOWN else "")


class RockboxManagerPage(QWidget):
    """Read-only look at the Rockbox installation: version, content, changed settings, database."""

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.overview: RockboxOverview | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        head = QHBoxLayout()
        head.addWidget(label(tr("nav.rockbox_manager"), "title"))
        head.addStretch()
        root.addLayout(head)
        root.addWidget(label(tr("rbm.intro"), "muted", wrap=True))
        bar = QHBoxLayout()
        self.refresh_btn = QPushButton(tr("rbm.refresh"))
        self.folder_btn = QPushButton(tr("rbm.open_folder"))
        self.web_btn = QPushButton(tr("rbm.website"))
        for b in (self.refresh_btn, self.folder_btn, self.web_btn):
            fit_button(b)
            bar.addWidget(b)
        bar.addStretch()
        root.addLayout(bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inner = QWidget()
        self.body = QVBoxLayout(self.inner)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(12)
        self.scroll.setWidget(self.inner)
        root.addWidget(self.scroll, 1)
        self.refresh_btn.clicked.connect(self.reload)
        self.folder_btn.clicked.connect(self._open_folder)
        self.web_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://www.rockbox.org")))
        controller.active_device_changed.connect(lambda _d: self.reload())
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.reload()

    def _open_folder(self) -> None:
        if self.overview and self.overview.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.overview.folder)))

    def _clear(self) -> None:
        while self.body.count():
            item = self.body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _section(self, title: str, rows: list[tuple[str, str]]) -> QFrame:
        box = card()
        lay = QVBoxLayout(box)
        lay.addWidget(label(title, "h2"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        for i, (key, value) in enumerate(rows):
            grid.addWidget(label(key, "muted"), i, 0)
            grid.addWidget(label(value, None, wrap=True), i, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        return box

    def reload(self) -> None:
        self._clear()
        device = self.controller.active_device()
        self.overview = None
        enabled = False
        if device is None:
            self.body.addWidget(label(tr("rbm.no_device"), "muted", wrap=True))
        else:
            ov = read_overview(device)
            if not ov.installed:
                self.body.addWidget(label(tr("rbm.no_rockbox"), "muted", wrap=True))
            else:
                self.overview = ov
                enabled = True
                version = ov.info.get("Version") or device.rockbox.version or tr("rbm.none")
                target = ov.info.get("Target") or device.rockbox.target or tr("rbm.none")
                self.body.addWidget(self._section(tr("rbm.install"), [
                    (tr("rbm.version"), version), (tr("rbm.target"), target),
                    (tr("rbm.size"), format_bytes(ov.size_bytes))]))
                self.body.addWidget(self._section(tr("rbm.content"), [
                    (tr("rbm.themes"), _names(ov.themes)), (tr("rbm.wps"), _names(ov.wps)),
                    (tr("rbm.eq"), _names(ov.eq_presets)), (tr("rbm.plugins"), str(ov.plugins)),
                    (tr("rbm.codecs"), str(ov.codecs)), (tr("rbm.fonts"), str(ov.fonts)),
                    (tr("rbm.langs"), str(ov.languages))]))
                cfg_rows = list(ov.config.items()) or [(tr("rbm.settings_none"), "")]
                settings = self._section(tr("rbm.settings"), cfg_rows)
                settings.layout().insertWidget(1, label(tr("rbm.settings_note", count=ov.config_lines), "muted", wrap=True))
                self.body.addWidget(settings)
                when = (time.strftime("%Y-%m-%d %H:%M", time.localtime(ov.database_mtime))
                        if ov.database_mtime else tr("rbm.db_none"))
                db_box = self._section(tr("rbm.database"), [(tr("rbm.db_files"), str(ov.database_files)),
                                                           (tr("rbm.db_date"), when)])
                db_box.layout().addWidget(label(tr("rbm.db_hint"), "muted", wrap=True))
                self.body.addWidget(db_box)
        self.body.addStretch()
        self.folder_btn.setEnabled(enabled)
