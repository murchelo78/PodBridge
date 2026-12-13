from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QListWidget, QPushButton, QListWidgetItem, QScrollArea, QVBoxLayout, QWidget,
)

from podbridge.core.tasks import TaskInfo
from podbridge.device_manager.models import DeviceInfo
from podbridge.localization.i18n import tr
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.pages.device_text import rockbox_text
from podbridge.ui.widgets.artwork import track_thumbnail
from podbridge.ui.widgets.basic import DeviceIllustration, StorageBar, label
from podbridge.ui.widgets.dropzone import DropZone

_THUMB = 48


class OverviewPage(QWidget):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._running: set[int] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(32, 32, 32, 24)
        root.setSpacing(22)

        # ---- hero: device art + big title (like a playlist header)
        hero = QHBoxLayout()
        hero.setSpacing(26)
        art = QFrame()
        art.setObjectName("art")
        art.setFixedSize(220, 232)
        art_layout = QVBoxLayout(art)
        self.illustration = DeviceIllustration()
        art_layout.addWidget(self.illustration, alignment=Qt.AlignmentFlag.AlignCenter)
        hero.addWidget(art, alignment=Qt.AlignmentFlag.AlignBottom)

        info = QVBoxLayout()
        info.setSpacing(6)
        info.addStretch()
        self.eyebrow = label("DEVICE", "eyebrow")
        info.addWidget(self.eyebrow)
        title_row = QHBoxLayout()
        self.device_title = label("", "hero")
        self.device_title.setWordWrap(False)
        self.sim_badge = label(tr("device.simulated"), "badge")
        title_row.addWidget(self.device_title)
        title_row.addWidget(self.sim_badge, alignment=Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch()
        info.addLayout(title_row)
        self.device_subtitle = label("", "muted")
        info.addWidget(self.device_subtitle)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chip_firmware = label("", "chip")
        self.chip_rockbox = label("", "chip")
        chips.addWidget(self.chip_firmware)
        chips.addWidget(self.chip_rockbox)
        chips.addStretch()
        info.addLayout(chips)
        self.storage = StorageBar()
        info.addWidget(self.storage)
        self.eject_btn = QPushButton(tr("eject.button"))
        self.eject_btn.clicked.connect(self.controller.eject_active_device)
        info.addWidget(self.eject_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        hero.addLayout(info, 1)
        root.addLayout(hero)

        # ---- drop zone
        self.drop = DropZone()
        self.drop.paths_dropped.connect(self.controller.import_paths)
        root.addWidget(self.drop)
        self.status = label("", "muted", wrap=True)
        root.addWidget(self.status)

        # ---- recently added
        root.addWidget(label(tr("recent.title"), "h2"))
        self.recent = QListWidget()
        self.recent.setIconSize(QSize(_THUMB, _THUMB))
        self.recent.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent.setSpacing(2)
        root.addWidget(self.recent)
        root.addStretch()

        controller.active_device_changed.connect(self.show_device)
        controller.task_updated.connect(self._on_task)
        controller.library_changed.connect(self.refresh_recent)
        controller.message.connect(self.status.setText)
        self.show_device(controller.active_device())
        self.refresh_recent()

    # ---- theming
    def apply_tokens(self, t) -> None:
        self.storage.set_colors(t.surface_alt, t.accent, t.muted)
        self.drop.set_colors(t.border, t.accent, t.surface, t.drop_hover)

    # ---- device
    def show_device(self, device: DeviceInfo | None) -> None:
        self.illustration.set_device(device)
        self.sim_badge.setVisible(bool(device and device.simulated))
        self.eject_btn.setVisible(device is not None)
        if device is not None:
            self.eject_btn.setEnabled(not device.simulated)
            self.eject_btn.setToolTip(tr("eject.simulated") if device.simulated else "")
        if device is None:
            self.device_title.setText(tr("device.none_title"))
            self.device_subtitle.setText(tr("device.none_body"))
            self.storage.set_usage(None, None)
            self.chip_firmware.hide()
            self.chip_rockbox.hide()
            return
        self.device_title.setText(device.name)
        parts = []
        if device.profile:
            parts += [device.profile.display_name, device.profile.generation]
            if device.nominal_capacity_gb:
                parts.append(f"{device.nominal_capacity_gb} GB")
        else:
            parts.append(tr("device.unidentified"))
        if device.free_bytes is not None:
            parts.append(tr("device.free", size=format_bytes(device.free_bytes)))
        self.device_subtitle.setText(" · ".join(parts))
        self.storage.set_usage(device.used_bytes, device.capacity_bytes)
        fw = (tr("device.firmware_raw", raw=device.firmware_build_raw)
              if device.firmware_build_raw else tr("common.unavailable"))
        self.chip_firmware.setText(f"{tr('device.field.firmware')}: {fw}")
        self.chip_rockbox.setText(f"{tr('device.field.rockbox')}: {rockbox_text(device)}")
        self.chip_firmware.show()
        self.chip_rockbox.show()

    # ---- library
    def refresh_recent(self) -> None:
        self.recent.clear()
        rows = self.controller.ctx.library.recently_added(10)
        self.recent.setFixedHeight(max(1, len(rows)) * (_THUMB + 20) + 12)
        if not rows:
            item = QListWidgetItem(tr("recent.empty"))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent.addItem(item)
            return
        from PySide6.QtGui import QIcon

        for r in rows:
            item = QListWidgetItem(QIcon(track_thumbnail(r.path, _THUMB)),
                                   f"{r.title or '—'}\n{r.artist or '—'}")
            item.setSizeHint(QSize(100, _THUMB + 16))
            self.recent.addItem(item)

    # ---- tasks only affect the drop zone here; the bottom bar shows the progress
    def _on_task(self, info: TaskInfo) -> None:
        if info.state.finished:
            self._running.discard(info.id)
        else:
            self._running.add(info.id)
        self.drop.set_busy(bool(self._running))
