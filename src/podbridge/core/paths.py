"""Per-user application directories.

``PODBRIDGE_HOME`` overrides everything (used by tests and portable installs).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_APP_DIR = "PodBridge"


def portable_home() -> Path | None:
    """Portable build: a ``portable.txt`` next to PodBridge.exe keeps settings, library and backups in a
    ``PodBridgeData`` folder beside it, so the whole folder can live on a USB stick and be deleted to uninstall."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.txt").is_file():
            return exe_dir / "PodBridgeData"
    return None


def _override() -> Path | None:
    value = os.environ.get("PODBRIDGE_HOME")
    return Path(value).expanduser() if value else portable_home()


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_dir() -> Path:
    if (home := _override()) is not None:
        return _ensure(home / "config")
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return _ensure(base / _APP_DIR)


def data_dir() -> Path:
    if (home := _override()) is not None:
        return _ensure(home / "data")
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return _ensure(base / _APP_DIR)


def cache_dir() -> Path:
    return _ensure(data_dir() / "cache")


def log_dir() -> Path:
    return _ensure(data_dir() / "logs")


def backup_dir() -> Path:
    """Local backups live here (see Backup and Recovery, Phase 7)."""
    return _ensure(data_dir() / "backups")
