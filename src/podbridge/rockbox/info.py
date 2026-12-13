"""Read-only overview of the Rockbox installation on an iPod. Qt-free; nothing here writes to the device."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from podbridge.device_manager.identify import parse_key_values
from podbridge.device_manager.models import DeviceInfo

# config.cfg keys worth showing (Rockbox writes "key: value" lines; only changed settings appear).
INTERESTING = ("volume", "wps", "sbs", "theme", "font", "lang", "eq enabled", "eq precut", "replaygain type",
               "replaygain preamp", "replaygain noclip", "shuffle", "repeat mode", "crossfade", "backlight timeout",
               "scroll speed", "start directory", "playlist viewer indices", "browse current")


@dataclass
class RockboxOverview:
    installed: bool
    info: dict[str, str] = field(default_factory=dict)  # rockbox-info.txt
    size_bytes: int = 0
    themes: list[str] = field(default_factory=list)
    wps: list[str] = field(default_factory=list)
    eq_presets: list[str] = field(default_factory=list)
    plugins: int = 0
    codecs: int = 0
    fonts: int = 0
    languages: int = 0
    config: dict[str, str] = field(default_factory=dict)
    config_lines: int = 0
    database_files: int = 0
    database_mtime: float | None = None
    folder: Path | None = None


def _names(folder: Path, pattern: str) -> list[str]:
    try:
        return sorted((p.stem for p in folder.glob(pattern) if p.is_file() and not p.name.startswith(".")),
                      key=str.casefold)
    except OSError:
        return []


def _count(folder: Path, pattern: str) -> int:
    try:
        return sum(1 for p in folder.glob(pattern) if p.is_file())
    except OSError:
        return 0


def read_config(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() and not key.lstrip().startswith("#"):
            out[key.strip()] = value.strip()
    return out


def read_overview(device: DeviceInfo) -> RockboxOverview:
    rb = device.mount_point / ".rockbox"
    if not rb.is_dir():
        return RockboxOverview(False)
    ov = RockboxOverview(True, folder=rb)
    try:
        ov.info = parse_key_values((rb / "rockbox-info.txt").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass
    total = 0
    for root, _dirs, files in os.walk(rb):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    ov.size_bytes = total
    ov.themes = _names(rb / "themes", "*.cfg")
    ov.wps = _names(rb / "wps", "*.wps")
    ov.eq_presets = _names(rb / "eqs", "*.cfg")
    ov.plugins = _count(rb / "rocks", "**/*.rock")
    ov.codecs = _count(rb / "codecs", "*.codec")
    ov.fonts = _count(rb / "fonts", "*.fnt")
    ov.languages = _count(rb / "langs", "*.lng")
    cfg = read_config(rb / "config.cfg")
    ov.config_lines = len(cfg)
    ov.config = {k: cfg[k] for k in INTERESTING if k in cfg}
    db = sorted(rb.glob("database_*.tcd"))
    ov.database_files = len(db)
    if db:
        try:
            ov.database_mtime = max(p.stat().st_mtime for p in db)
        except OSError:
            pass
    return ov
