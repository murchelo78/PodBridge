"""User settings stored as JSON, written atomically (temp file + replace)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "language": None,  # None = follow the system language
    "theme": "system",  # system | light | dark
    "accent": "green",  # accent colour preset (see ui.theme.ACCENTS)
    "mode": "smart",  # smart | advanced (Advanced Mode UI arrives in a later phase)
    "preferred_destination": None,  # None | "apple" | "rockbox" | "both"
    "remember_destination": False,
    "trusted_plugins": {},  # {file name: sha256 the user approved}
    "source_folder": "",  # music folder / NAS (<root>/<Artist>/<Album>) searchable on the Sources page
    "contact": "",  # optional e-mail/URL put in the MusicBrainz User-Agent (their policy; reduces throttling)
    "acoustid_key": "",  # optional free AcoustID application key for fingerprint lookups
    "playlists": True,  # one .m3u8 per album in /Playlists on the iPod
    "replaygain": True,  # write ReplayGain tags into the iPod copy (needs FFmpeg)
    "video_destination": None,  # None | "apple" | "rockbox" | "both" (where the Videos page sends to when the iPod has both)
    "video_quality": "low",  # low | medium | high (Rockbox MPEG video bitrate)
    "split_cue": "ask",  # split single-image CUE albums into tracks (recommended for 5G memory/battery)
    "device_config": {},  # {device uid: {"music_root": "Music", "model_override": "A003"}}
}

_ALLOWED: dict[str, tuple[Any, ...]] = {
    "theme": ("system", "light", "dark"),
    "accent": ("green", "blue", "purple", "pink", "red", "orange", "yellow", "teal"),
    "mode": ("smart", "advanced"),
    "preferred_destination": (None, "apple", "rockbox", "both"),
    "split_cue": ("ask", True, False),
    "replaygain": (True, False),
    "playlists": (True, False),
    "video_destination": (None, "apple", "rockbox", "both"),
    "video_quality": ("low", "medium", "high"),
}


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._values: dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("settings root is not an object")
        except (OSError, ValueError) as exc:
            # Never silently discard: keep the broken file for inspection.
            backup = self.path.with_suffix(".json.corrupt")
            log.error("Settings unreadable (%s); moving to %s and using defaults", exc, backup)
            try:
                os.replace(self.path, backup)
            except OSError:
                pass
            return
        for key, value in data.items():
            if key in DEFAULTS and self._valid(key, value):
                self._values[key] = value

    @staticmethod
    def _valid(key: str, value: Any) -> bool:
        allowed = _ALLOWED.get(key)
        return allowed is None or value in allowed

    def get(self, key: str) -> Any:
        with self._lock:
            return self._values[key]

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise KeyError(f"Unknown setting: {key}")
        if not self._valid(key, value):
            raise ValueError(f"Invalid value for {key}: {value!r}")
        with self._lock:
            self._values[key] = value
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._values, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
