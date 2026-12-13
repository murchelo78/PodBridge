"""Reading and writing equalizer presets on a Rockbox iPod (/.rockbox/eqs/*.cfg). Qt-free."""

from __future__ import annotations

import os
from pathlib import Path

from podbridge.device_manager.models import DeviceInfo
from podbridge.rockbox.equalizer import Preset, parse_cfg, to_cfg
from podbridge.transfer_queue.paths import sanitize_component

EQ_DIR = ".rockbox/eqs"


def eq_dir(device: DeviceInfo) -> Path:
    return device.mount_point / EQ_DIR


def list_presets(device: DeviceInfo) -> dict[str, Path]:
    folder = eq_dir(device)
    if not folder.is_dir():
        return {}
    return {p.stem: p for p in sorted(folder.glob("*.cfg"), key=lambda p: p.name.lower())}


def read_preset(path: Path) -> Preset:
    return parse_cfg(path.read_text("utf-8", errors="replace"))


def read_current(device: DeviceInfo) -> Preset | None:
    """The equalizer currently stored in the iPod's config.cfg (None if there is no config)."""
    cfg = device.mount_point / ".rockbox" / "config.cfg"
    if not cfg.is_file():
        return None
    return parse_cfg(cfg.read_text("utf-8", errors="replace"))


def write_preset(device: DeviceInfo, name: str, preset: Preset) -> Path:
    """Save a new preset. An existing file is never overwritten; a numbered name is used instead."""
    folder = eq_dir(device)
    if not (device.mount_point / ".rockbox").is_dir():
        raise FileNotFoundError("no .rockbox folder on this device")
    folder.mkdir(parents=True, exist_ok=True)
    base = sanitize_component(name, "preset")
    target, n = folder / f"{base}.cfg", 1
    while target.exists():
        n += 1
        target = folder / f"{base} ({n}).cfg"
    tmp = target.with_name(f".podbridge-{os.getpid()}-{target.name}.part")
    tmp.write_text(to_cfg(preset), encoding="utf-8", newline="\n")
    with tmp.open("r+b") as handle:
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    if parse_cfg(target.read_text("utf-8")) != preset.__class__(preset.enabled, preset.precut, tuple(b.clamped() for b in preset.bands)):
        target.unlink(missing_ok=True)
        raise OSError("verification failed: preset read back from the iPod differs")
    return target
