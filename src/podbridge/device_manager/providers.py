"""Device providers: enumerate candidate volumes, then identify iPods among them.

``MountScanProvider`` talks to the real OS.  ``SimulatedProvider`` is a clearly separate
class that is only instantiated on explicit request (``--simulate`` / tests); devices it
returns carry ``simulated=True`` and the UI shows a SIMULATED badge.
"""

from __future__ import annotations

import logging
import os
import string
import sys
from abc import ABC, abstractmethod
from pathlib import Path

from podbridge.device_manager.identify import SIM_MARKER, identify_device, looks_like_ipod
from podbridge.device_manager.models import DeviceInfo

log = logging.getLogger(__name__)


class DeviceProvider(ABC):
    @abstractmethod
    def scan(self) -> list[DeviceInfo]: ...


def _windows_candidate_roots() -> list[Path]:
    """Drive letters that can hold an iPod: removable and fixed, minus the system drive.

    CD/DVD, network and empty drives are skipped so polling never blocks on them.
    iPods normally enumerate as removable disks; fixed drives are included because some
    SSD/adapter-modded devices report differently.  Checking is a cheap directory probe.
    """
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    mask = kernel32.GetLogicalDrives()
    system = os.environ.get("SystemDrive", "C:").upper().rstrip("\\")
    roots: list[Path] = []
    for index, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << index):
            continue
        drive = f"{letter}:\\"
        if f"{letter}:" == system:
            continue
        drive_type = kernel32.GetDriveTypeW(drive)
        if drive_type in (2, 3):  # DRIVE_REMOVABLE, DRIVE_FIXED
            roots.append(Path(drive))
    return roots


def _posix_candidate_roots() -> list[Path]:
    roots: list[Path] = []
    if sys.platform == "darwin":
        bases = [Path("/Volumes")]
    else:
        user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        bases = [Path("/media") / user, Path("/media"), Path("/run/media") / user, Path("/mnt")]
    for base in bases:
        try:
            if base.is_dir():
                roots.extend(p for p in sorted(base.iterdir()) if p.is_dir())
        except OSError:
            continue
    return roots


class MountScanProvider(DeviceProvider):
    """Real hardware provider. Detection is by filesystem markers, not by USB IDs, because
    that is what works uniformly for stock, Rockbox and modded (iFlash/SD) devices."""

    def candidate_roots(self) -> list[Path]:
        if sys.platform == "win32":
            return _windows_candidate_roots()
        return _posix_candidate_roots()

    def scan(self) -> list[DeviceInfo]:
        devices: list[DeviceInfo] = []
        for root in self.candidate_roots():
            try:
                info = identify_device(root)
            except Exception:
                log.exception("Failed to identify device at %s", root)
                continue
            if info is not None:
                devices.append(info)
        return devices


class SimulatedProvider(DeviceProvider):
    """Treats each directory in ``roots`` as a mounted simulated iPod."""

    def __init__(self, roots: list[Path]) -> None:
        self.roots = list(roots)

    def scan(self) -> list[DeviceInfo]:
        devices = []
        for root in self.roots:
            if root.is_dir() and looks_like_ipod(root):
                info = identify_device(root, simulated=True)
                if info is not None:
                    devices.append(info)
        return devices


def create_simulated_ipod(
    root: Path,
    *,
    model_number: str = "xA450",
    serial: str = "SIM000000001",
    guid: str = "0x000A27SIM0000001",
    rockbox_version: str | None = None,
    with_itunesdb: bool = True,
    capacity_bytes: int = 80 * 10**9,
    used_bytes: int = 12 * 10**9,
    name: str = "Simulated iPod",
) -> Path:
    """Build a fake iPod folder tree for development and tests. Never touches real devices."""
    device_dir = root / "iPod_Control" / "Device"
    device_dir.mkdir(parents=True, exist_ok=True)
    (device_dir / "SysInfo").write_text(
        f"ModelNumStr: {model_number}\npszSerialNumber: {serial}\nFirewireGuid: {guid}\n"
        "visibleBuildID: 0x01618000\n",
        encoding="utf-8",
    )
    itunes = root / "iPod_Control" / "iTunes"
    itunes.mkdir(parents=True, exist_ok=True)
    if with_itunesdb:
        (itunes / "iTunesDB").write_bytes(b"mhbd" + b"\0" * 252)  # placeholder, not a real DB
    if rockbox_version:
        rb = root / ".rockbox"
        rb.mkdir(exist_ok=True)
        (rb / "rockbox-info.txt").write_text(
            f"Version: {rockbox_version}\nTarget: ipodvideo\n", encoding="utf-8"
        )
        (rb / "config.cfg").write_text("", encoding="utf-8")
    import json

    (root / SIM_MARKER).write_text(
        json.dumps(
            {"capacity_bytes": capacity_bytes, "used_bytes": used_bytes,
             "filesystem": "FAT32", "name": name}
        ),
        encoding="utf-8",
    )
    return root
