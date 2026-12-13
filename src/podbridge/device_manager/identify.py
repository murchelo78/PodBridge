"""Identify an iPod from a mounted volume, using only what is on its filesystem.

Sources (all read-only):
* ``iPod_Control/Device/SysInfo``          - ``key: value`` text (model number, serial, GUID)
* ``iPod_Control/Device/SysInfoExtended``  - XML plist on newer models
* ``iPod_Control/iTunes/iTunesDB``         - only checked for presence/size in Phase 1
* ``.rockbox/rockbox-info.txt``            - ``Key: value`` text written by Rockbox builds
* ``.rockbox/config.cfg``                  - presence only

Nothing here fabricates values: missing data stays ``None``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import plistlib
import shutil
import sys
from pathlib import Path

from podbridge.device_manager.models import AppleInfo, DeviceInfo, RockboxInfo
from podbridge.device_profiles.profiles import lookup_model

log = logging.getLogger(__name__)

SIM_MARKER = ".podbridge-sim.json"


def looks_like_ipod(mount: Path) -> bool:
    try:
        return (mount / "iPod_Control").is_dir() or (mount / ".rockbox").is_dir()
    except OSError:
        return False


def _read_text(path: Path, limit: int = 256 * 1024) -> str | None:
    try:
        with path.open("rb") as handle:
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return None


def parse_key_values(text: str) -> dict[str, str]:
    """Parse ``key: value`` lines.  Keys are kept as written, lookups are case-insensitive."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key:
            result[key] = value
    return result


def _ci_get(data: dict[str, str], *names: str) -> str | None:
    lowered = {k.lower(): v for k, v in data.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value:
            return value
    return None


def parse_sysinfo_extended(path: Path) -> dict[str, str]:
    try:
        with path.open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError, Exception) as exc:  # noqa: BLE001
        log.warning("Could not parse %s: %s", path, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int))}


def detect_rockbox(mount: Path) -> RockboxInfo:
    rb = mount / ".rockbox"
    try:
        if not rb.is_dir():
            return RockboxInfo(installed=False)
    except OSError:
        return RockboxInfo(installed=False)
    info_text = _read_text(rb / "rockbox-info.txt")
    version = target = None
    if info_text:
        kv = parse_key_values(info_text)
        version = _ci_get(kv, "Version")
        target = _ci_get(kv, "Target")
    # A bare .rockbox folder (themes only, say) without the firmware binary is not an install.
    has_firmware = any((rb / name).exists() for name in ("rockbox.ipod", "rockbox-info.txt"))
    if not has_firmware:
        return RockboxInfo(installed=False)
    return RockboxInfo(
        installed=True,
        version=version,
        target=target,
        config_present=(rb / "config.cfg").is_file(),
    )


def detect_apple(mount: Path) -> tuple[AppleInfo, dict[str, str]]:
    device_dir = mount / "iPod_Control" / "Device"
    db = mount / "iPod_Control" / "iTunes" / "iTunesDB"
    sysinfo_path = device_dir / "SysInfo"
    ext_path = device_dir / "SysInfoExtended"
    raw: dict[str, str] = {}
    sysinfo_found = ext_found = False
    if (text := _read_text(sysinfo_path)) is not None:
        sysinfo_found = True
        raw.update(parse_key_values(text))
    if ext_path.is_file():
        ext_found = True
        for key, value in parse_sysinfo_extended(ext_path).items():
            raw.setdefault(key, value)
    try:
        db_present = db.is_file()
        db_size = db.stat().st_size if db_present else None
        control = (mount / "iPod_Control").is_dir()
    except OSError:
        db_present, db_size, control = False, None, False
    return AppleInfo(control, db_present, db_size, sysinfo_found, ext_found), raw


def _filesystem_type(mount: Path) -> str | None:
    """Best-effort filesystem name; None when the platform gives no reliable answer."""
    if sys.platform.startswith("linux"):
        try:
            best, best_len = None, -1
            resolved = str(mount.resolve())
            for line in Path("/proc/mounts").read_text().splitlines():
                parts = line.split()
                if len(parts) < 3:
                    continue
                point = parts[1].replace("\\040", " ")
                if (resolved == point or resolved.startswith(point.rstrip("/") + "/")) and len(
                    point
                ) > best_len:
                    best, best_len = parts[2], len(point)
            return best
        except OSError:
            return None
    if sys.platform == "win32":
        return _windows_volume_info(mount)[1]
    return None


def _windows_volume_info(mount: Path) -> tuple[str | None, str | None, int | None]:
    """(volume label, filesystem, volume serial) via GetVolumeInformationW. Windows only."""
    import ctypes

    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    serial = ctypes.c_uint32(0)
    root = str(mount.anchor or mount)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(  # type: ignore[attr-defined]
        ctypes.c_wchar_p(root), label, 261, ctypes.byref(serial), None, None, fs, 261
    )
    if not ok:
        return None, None, None
    return (label.value or None), (fs.value or None), int(serial.value)


def _volume_label(mount: Path) -> str | None:
    if sys.platform == "win32":
        return _windows_volume_info(mount)[0]
    name = mount.name
    return name or None


def _volume_serial(mount: Path) -> int | None:
    if sys.platform == "win32":
        try:
            return _windows_volume_info(mount)[2]
        except Exception:
            return None
    return None


def _make_uid(
    guid: str | None, serial: str | None, mount: Path, capacity: int | None,
    volume_serial: int | None = None,
) -> tuple[str, bool]:
    if guid:
        return "guid:" + guid.lower().removeprefix("0x"), True
    if serial:
        return "serial:" + serial.upper(), True
    if volume_serial:
        # Stable across drive-letter changes, but changes if the volume is reformatted.
        return f"vol:{volume_serial:08x}", False
    # Weak identity: fall back to a hash of where/what it is.  Flagged so the UI/DB know.
    digest = hashlib.sha1(f"{mount}|{capacity}".encode()).hexdigest()[:16]
    return "weak:" + digest, False


def identify_device(mount: Path, *, simulated: bool = False) -> DeviceInfo | None:
    """Inspect ``mount``. Returns None if it is not an iPod volume."""
    if not looks_like_ipod(mount):
        return None

    apple, raw = detect_apple(mount)
    rockbox = detect_rockbox(mount)
    if not apple.ipod_control_present and not rockbox.installed:
        return None

    model_number = _ci_get(raw, "ModelNumStr")
    found = lookup_model(model_number)
    profile, entry = found if found else (None, None)

    serial = _ci_get(raw, "pszSerialNumber", "SerialNumber")
    guid = _ci_get(raw, "FirewireGuid", "FireWireGUID")
    build = _ci_get(raw, "visibleBuildID", "VisibleBuildID")

    capacity = used = free = None
    filesystem = _filesystem_type(mount)
    sim = {}
    if simulated:
        try:
            sim = json.loads((mount / SIM_MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sim = {}
        filesystem = sim.get("filesystem", filesystem)
    if simulated and "capacity_bytes" in sim:
        capacity = int(sim["capacity_bytes"])
        used = int(sim.get("used_bytes", 0))
        free = capacity - used
    else:
        try:
            usage = shutil.disk_usage(mount)
            capacity, used, free = usage.total, usage.used, usage.free
        except OSError as exc:
            log.warning("disk_usage failed for %s: %s", mount, exc)

    uid, strong = _make_uid(guid, serial, mount, capacity, _volume_serial(mount))
    name = _volume_label(mount) or (profile.display_name if profile else "iPod")
    if simulated and sim.get("name"):
        name = str(sim["name"])

    return DeviceInfo(
        uid=uid,
        uid_is_strong=strong,
        name=name,
        mount_point=mount,
        model_number=model_number,
        profile=profile,
        color=entry.color if entry else None,
        serial=serial,
        firewire_guid=guid,
        firmware_build_raw=build,
        nominal_capacity_gb=entry.capacity_gb if entry else None,
        capacity_bytes=capacity,
        used_bytes=used,
        free_bytes=free,
        filesystem=filesystem,
        apple=apple,
        rockbox=rockbox,
        simulated=simulated,
        model_source="device" if profile else None,
        raw_sysinfo=raw,
    )
