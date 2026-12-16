from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

import sys

from podbridge.audio_engine import ffmpeg_install
from podbridge.metadata import fpcalc_install
from podbridge.plugins_api import loader as plugin_loader
from podbridge.localization.i18n import SUPPORTED_LANGUAGES, tr
from podbridge.ui import theme
from podbridge.ui.controller import Controller
from podbridge.ui.widgets.basic import card, label


class SettingsPage(QWidget):
    def _fill_destination(self) -> None:
        """Offer the remembered 'where music goes' choice for the active iPod (only when it has a real choice)."""
        from podbridge.device_manager.destinations import available_destinations
        device = self.controller.active_device()
        options = available_destinations(device) if device is not None else ()
        self.destination.blockSignals(True)
        self.destination.clear()
        self.destination.addItem(tr("settings.dest_ask"), None)
        names = {"rockbox": "dest.rockbox", "apple": "dest.apple", "both": "dest.both"}
        for o in options:
            self.destination.addItem(tr(names[o.value]), o.value)
        enabled = len(options) > 1
        if enabled:
            current = self.controller.ctx.device_config.destination(device.uid)
            self.destination.setCurrentIndex(max(0, self.destination.findData(current.value if current else None)))
        self.destination.setEnabled(enabled)
        self.destination.blockSignals(False)

    def _destination_changed(self, _index: int) -> None:
        from podbridge.device_manager.destinations import Destination
        device = self.controller.active_device()
        if device is None or not self.destination.isEnabled():
            return
        value = self.destination.currentData()
        self.controller.ctx.device_config.set_destination(device.uid, Destination(value) if value else None)

    def __init__(self, controller: Controller, on_theme_changed) -> None:
        super().__init__()
        self.controller = controller
        settings = controller.ctx.settings
        self._settings = settings
        self._log_dir = controller.ctx.log_file.parent
        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(label(tr("nav.settings"), "title"))

        panel = card()
        form = QFormLayout(panel)
        form.setContentsMargins(20, 18, 20, 18)
        form.setVerticalSpacing(12)

        self.language = QComboBox()
        self.language.addItem(tr("settings.language.system"), None)
        for code, name in SUPPORTED_LANGUAGES.items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.get("language"))))
        self.language.currentIndexChanged.connect(
            lambda _i: settings.set("language", self.language.currentData())
        )
        form.addRow(label(tr("settings.language"), "muted"), self.language)
        form.addRow(label(""), label(tr("settings.restart_note"), "muted", wrap=True))

        self.theme = QComboBox()
        for key in ("system", "light", "dark"):
            self.theme.addItem(tr(f"settings.theme.{key}"), key)
        self.theme.setCurrentIndex(self.theme.findData(settings.get("theme")))

        def theme_changed(_i: int) -> None:
            settings.set("theme", self.theme.currentData())
            on_theme_changed()

        self.theme.currentIndexChanged.connect(theme_changed)
        form.addRow(label(tr("settings.theme"), "muted"), self.theme)

        self.accent_row = QHBoxLayout()
        self.accent_buttons: dict[str, QPushButton] = {}
        for key, (colour, _light) in theme.ACCENTS.items():
            b = QPushButton()
            b.setCheckable(True)
            b.setFixedSize(30, 30)
            b.setToolTip(tr(f"settings.accent.{key}"))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"QPushButton {{ background: {colour}; border: 2px solid transparent; border-radius: 15px;"
                            f" min-width: 30px; max-width: 30px; padding: 0; }}"
                            f"QPushButton:checked {{ border: 3px solid #ffffff; }}"
                            f"QPushButton:hover {{ border: 3px solid #b3b3b3; }}")
            b.clicked.connect(lambda _c=False, k=key: accent_changed(k))
            self.accent_buttons[key] = b
            self.accent_row.addWidget(b)
        self.accent_row.addStretch(1)

        def accent_changed(key: str) -> None:
            settings.set("accent", key)
            for k, btn in self.accent_buttons.items():
                btn.setChecked(k == key)
            on_theme_changed()

        for k, btn in self.accent_buttons.items():
            btn.setChecked(k == settings.get("accent"))
        form.addRow(label(tr("settings.accent"), "muted"), self.accent_row)

        self.split_cue = QComboBox()
        for value, key in (("ask", "settings.split_ask"), (True, "settings.split_always"), (False, "settings.split_never")):
            self.split_cue.addItem(tr(key), value)
        self.split_cue.setCurrentIndex(max(0, self.split_cue.findData(settings.get("split_cue"))))
        self.split_cue.currentIndexChanged.connect(lambda _i: settings.set("split_cue", self.split_cue.currentData()))
        form.addRow(label(tr("settings.split_cue"), "muted"), self.split_cue)
        form.addRow(label(""), label(tr("settings.split_cue_note"), "muted", wrap=True))

        self.destination = QComboBox()
        self.destination.currentIndexChanged.connect(self._destination_changed)
        form.addRow(label(tr("settings.destination"), "muted"), self.destination)
        self.destination_note = label(tr("settings.destination_note"), "muted", wrap=True)
        form.addRow(label(""), self.destination_note)
        controller.active_device_changed.connect(lambda _d: self._fill_destination())
        controller.devices_changed.connect(self._fill_destination)
        self._fill_destination()

        self.replaygain = QCheckBox(tr("settings.replaygain"))
        self.replaygain.setChecked(bool(settings.get("replaygain")))
        self.replaygain.toggled.connect(lambda on: settings.set("replaygain", bool(on)))
        form.addRow(label(tr("settings.replaygain_title"), "muted"), self.replaygain)
        form.addRow(label(""), label(tr("settings.replaygain_note"), "muted", wrap=True))

        self.playlists = QCheckBox(tr("settings.playlists"))
        self.playlists.setChecked(bool(settings.get("playlists")))
        self.playlists.toggled.connect(lambda on: settings.set("playlists", bool(on)))
        form.addRow(label(tr("settings.playlists_title"), "muted"), self.playlists)
        form.addRow(label(""), label(tr("settings.playlists_note"), "muted", wrap=True))

        self.contact = QLineEdit(str(settings.get("contact") or ""))
        self.contact.setPlaceholderText(tr("settings.contact_placeholder"))
        self.contact.editingFinished.connect(lambda: settings.set("contact", self.contact.text().strip()))
        form.addRow(label(tr("settings.contact"), "muted"), self.contact)
        form.addRow(label(""), label(tr("settings.contact_note"), "muted", wrap=True))
        self.acoustid = QLineEdit(str(settings.get("acoustid_key") or ""))
        self.acoustid.setPlaceholderText(tr("settings.acoustid_placeholder"))
        self.acoustid.editingFinished.connect(lambda: settings.set("acoustid_key", self.acoustid.text().strip()))
        form.addRow(label(tr("settings.acoustid"), "muted"), self.acoustid)
        form.addRow(label(""), label(tr("settings.acoustid_note"), "muted", wrap=True))

        self.ffmpeg_status = label("", "muted", wrap=True)
        self.ffmpeg_btn = QPushButton(tr("ffmpeg.download"))
        self.ffmpeg_btn.clicked.connect(self._download_ffmpeg)
        form.addRow(label(tr("ffmpeg.title"), "muted"), self.ffmpeg_status)
        form.addRow(label(""), self.ffmpeg_btn)
        self.fpcalc_status = label("", "muted", wrap=True)
        self.fpcalc_btn = QPushButton(tr("fpcalc.download"))
        self.fpcalc_btn.clicked.connect(self._download_fpcalc)
        form.addRow(label(tr("fpcalc.title"), "muted"), self.fpcalc_status)
        form.addRow(label(""), self.fpcalc_btn)
        controller.ffmpeg_changed.connect(self._refresh_ffmpeg)
        controller.task_updated.connect(self._on_task_progress)
        self._refresh_ffmpeg()

        self.plugins_box = QVBoxLayout()
        form.addRow(label(tr("settings.plugins"), "muted"), self.plugins_box)
        self.plugins_note = label(tr("settings.plugins_note", folder=str(plugin_loader.plugins_dir())), "muted", wrap=True)
        form.addRow(label(""), self.plugins_note)
        self._refresh_plugins()

        logs = QPushButton(tr("settings.open_logs"))
        logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._log_dir))))
        form.addRow(label(""), logs)
        root.addWidget(panel)
        root.addWidget(label(tr("settings.privacy"), "muted", wrap=True))
        root.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    # ---- FFmpeg
    def confirm_ffmpeg_download(self) -> bool:
        """Ask before downloading. Overridable in tests."""
        return QMessageBox.question(
            self, tr("ffmpeg.title"),
            tr("ffmpeg.confirm", size=ffmpeg_install.APPROX_MB, url=ffmpeg_install.SOURCE_URL),
        ) == QMessageBox.StandardButton.Yes

    def confirm_fpcalc_download(self) -> bool:
        """Ask before downloading. Overridable in tests."""
        return QMessageBox.question(
            self, tr("fpcalc.title"),
            tr("fpcalc.confirm", size=fpcalc_install.APPROX_MB, url=fpcalc_install.SOURCE_URL),
        ) == QMessageBox.StandardButton.Yes

    def _download_fpcalc(self) -> None:
        if self.confirm_fpcalc_download():
            self.controller.install_fpcalc()
            self.fpcalc_btn.setEnabled(False)

    def _download_ffmpeg(self) -> None:
        if self.confirm_ffmpeg_download():
            self.controller.install_ffmpeg()
            self.ffmpeg_btn.setEnabled(False)

    def _refresh_fpcalc(self) -> None:
        ok = self.controller.fpcalc_available()
        self.fpcalc_status.setText(tr("fpcalc.found") if ok else tr("fpcalc.not_found"))
        self.fpcalc_btn.setVisible(not ok and sys.platform == "win32")
        self.fpcalc_btn.setEnabled(True)

    def _refresh_ffmpeg(self) -> None:
        self._refresh_fpcalc()
        ok = self.controller.ffmpeg_available()
        self.ffmpeg_status.setText(tr("ffmpeg.found") if ok else tr("ffmpeg.not_found"))
        self.ffmpeg_btn.setVisible(not ok and sys.platform == "win32")
        self.ffmpeg_btn.setEnabled(True)

    def _on_task_progress(self, info) -> None:
        if info.name == tr("fpcalc.task_name") and not info.state.finished:
            self.fpcalc_status.setText(tr("fpcalc.downloading", text=info.message))
        if info.name == tr("ffmpeg.task_name") and not info.state.finished:
            self.ffmpeg_status.setText(tr("ffmpeg.downloading", text=info.message))

    # ---- plugins
    def confirm_plugin(self, name: str) -> bool:
        """Running a plugin means running its code with your permissions. Overridable in tests."""
        return QMessageBox.warning(self, tr("settings.plugins"), tr("settings.plugin_confirm", name=name),
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _refresh_plugins(self) -> None:
        while self.plugins_box.count():
            item = self.plugins_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        statuses = plugin_loader.discover(self._settings)
        if not statuses:
            self.plugins_box.addWidget(label(tr("settings.plugins_none"), "muted"))
        for st in statuses:
            if st.trusted:
                btn = QPushButton(tr("settings.plugin_revoke", name=st.path.name))
                btn.clicked.connect(lambda _c=False, n=st.path.name: (plugin_loader.revoke(self._settings, n), self._refresh_plugins()))
            else:
                btn = QPushButton(tr("settings.plugin_trust", name=st.path.name))
                btn.clicked.connect(lambda _c=False, s=st: self._trust_plugin(s))
            self.plugins_box.addWidget(btn)

    def _trust_plugin(self, status) -> None:
        if self.confirm_plugin(status.path.name):
            plugin_loader.trust(self._settings, status)
        self._refresh_plugins()
