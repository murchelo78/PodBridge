from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QFormLayout, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QScrollArea,
                               QVBoxLayout, QWidget)
from PySide6.QtCore import Qt

from podbridge.device_manager.models import DeviceInfo
from podbridge.localization.i18n import tr
from podbridge.device_manager.config import model_choices
from podbridge.ui.controller import Controller
from podbridge.ui.formatting import format_bytes
from podbridge.ui.pages.device_text import apple_db_text, rockbox_text
from podbridge.ui.widgets.basic import card, label


def _or_unavailable(value: str | None) -> str:
    return value if value else tr("common.unavailable")


class DevicesPage(QWidget):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(label(tr("devices.title"), "title"))
        root.addWidget(label(tr("devices.limitations"), "muted", wrap=True))
        body = QHBoxLayout()
        body.setSpacing(16)
        list_card = card()
        ll = QVBoxLayout(list_card)
        self.list = QListWidget()
        ll.addWidget(self.list)
        list_card.setFixedWidth(280)
        self.details = card()
        self.form = QFormLayout(self.details)
        self.form.setContentsMargins(20, 18, 20, 18)
        self.form.setVerticalSpacing(10)
        self.hint = label(tr("devices.select_hint"), "muted")
        self.form.addRow(self.hint)
        body.addWidget(list_card)
        scroll = QScrollArea()  # long device info (and the model picker) must stay reachable on small windows
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.details)
        body.addWidget(scroll, 1)
        root.addLayout(body, 1)

        self.list.currentItemChanged.connect(self._on_select)
        controller.devices_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        current = self.controller.active_device()
        self.list.blockSignals(True)
        self.list.clear()
        for d in self.controller.devices():
            text = f"{d.name}\n{d.display_model or tr('device.unidentified')}"
            if d.simulated:
                text = f"[{tr('device.simulated')}] " + text
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, d.uid)
            self.list.addItem(item)
            if current and d.uid == current.uid:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self._show(current)

    def _on_select(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        uid = item.data(Qt.ItemDataRole.UserRole)
        self.controller.set_active_device(uid)
        self._show(self.controller.ctx.devices.get(uid))

    def _clear_form(self) -> None:
        while self.form.rowCount():
            self.form.removeRow(0)

    def _show(self, d: DeviceInfo | None) -> None:
        self._clear_form()
        if d is None:
            self.hint = label(tr("device.none_body") if not self.controller.devices()
                              else tr("devices.select_hint"), "muted", wrap=True)
            self.form.addRow(self.hint)
            return
        capacity = format_bytes(d.capacity_bytes) if d.capacity_bytes else None
        nominal = (tr("device.nominal_capacity", gb=d.nominal_capacity_gb)
                   if d.nominal_capacity_gb else None)
        fw = tr("device.firmware_raw", raw=d.firmware_build_raw) if d.firmware_build_raw else None
        rows = [
            ("device.field.model", d.display_model or tr("device.unidentified")),
            ("device.field.generation", _or_unavailable(d.generation)),
            ("device.field.serial", _or_unavailable(d.serial)),
            ("device.field.firmware", _or_unavailable(fw)),
            ("device.field.capacity", _or_unavailable(capacity)),
            ("device.field.filesystem", _or_unavailable(d.filesystem)),
            ("device.field.mount", str(d.mount_point)),
            ("device.field.apple_db", apple_db_text(d)),
            ("device.field.rockbox", rockbox_text(d)),
        ]
        for key, value in rows:
            self.form.addRow(label(tr(key), "muted"), label(value, wrap=True))
        if nominal:
            self.form.addRow(label(""), label(nominal, "muted"))
        if d.rockbox.installed:
            self.form.addRow(label(""), label(tr("device.rockbox.running_unknown"), "muted", wrap=True))
        if not d.uid_is_strong:
            self.form.addRow(label(""), label(tr("device.weak_id"), "muted", wrap=True))
        if d.model_source == "user":
            self.form.addRow(label(""), label(tr("device.model_user"), "muted", wrap=True))
        if d.profile is None or d.model_source == "user":
            self.form.addRow(label(tr("device.assign_model"), "muted", wrap=True))
            picker = QComboBox()
            picker.setMinimumHeight(40)
            picker.setMaxVisibleItems(14)
            picker.addItem(tr("device.assign_none"), None)
            for key, text in model_choices():
                picker.addItem(text, key)
            current = self.controller.ctx.device_config.get(d.uid).get("model_override")
            picker.setCurrentIndex(max(0, picker.findData(current)))
            picker.activated.connect(
                lambda _i, uid=d.uid, box=picker: self.controller.set_model_override(uid, box.currentData())
            )
            self.form.addRow(picker)
        if d.simulated:
            self.form.addRow(label(""), label(tr("device.simulated"), "badge"))
