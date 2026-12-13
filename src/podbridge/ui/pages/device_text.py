"""Shared human-readable descriptions of detected device facts."""

from __future__ import annotations

from podbridge.device_manager.models import DeviceInfo
from podbridge.localization.i18n import tr


def rockbox_text(device: DeviceInfo) -> str:
    rb = device.rockbox
    if not rb.installed:
        return tr("device.rockbox.missing")
    if rb.version:
        return tr("device.rockbox.installed", version=rb.version)
    return tr("device.rockbox.installed_unknown")


def apple_db_text(device: DeviceInfo) -> str:
    a = device.apple
    if a.itunesdb_present:
        return tr("device.apple.found")
    if a.ipod_control_present:
        return tr("device.apple.folder_only")
    return tr("device.apple.missing")
