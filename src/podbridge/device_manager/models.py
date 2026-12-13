"""Data model for detected devices.  ``None`` always means "the device did not expose this"."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from podbridge.device_profiles.profiles import DeviceProfile


@dataclass(frozen=True)
class AppleInfo:
    ipod_control_present: bool
    itunesdb_present: bool
    itunesdb_size: int | None
    sysinfo_found: bool
    sysinfo_extended_found: bool


@dataclass(frozen=True)
class RockboxInfo:
    installed: bool
    version: str | None = None
    target: str | None = None
    config_present: bool = False
    # The filesystem cannot tell which firmware is currently booted; always None for now.
    running: str | None = None


@dataclass(frozen=True)
class DeviceInfo:
    uid: str
    uid_is_strong: bool  # True when derived from a hardware GUID / serial number
    name: str
    mount_point: Path
    model_number: str | None
    profile: DeviceProfile | None
    color: str | None
    serial: str | None
    firewire_guid: str | None
    firmware_build_raw: str | None
    nominal_capacity_gb: int | None  # from the model table, not measured
    capacity_bytes: int | None
    used_bytes: int | None
    free_bytes: int | None
    filesystem: str | None
    apple: AppleInfo
    rockbox: RockboxInfo
    simulated: bool = False
    model_source: str | None = None  # "device" (read from iPod) | "user" (chosen manually)
    raw_sysinfo: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def display_model(self) -> str | None:
        return self.profile.display_name if self.profile else None

    @property
    def generation(self) -> str | None:
        return self.profile.generation if self.profile else None
