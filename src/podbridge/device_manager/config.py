"""Per-device persistent configuration (music folder, manual model), keyed by device uid."""

from __future__ import annotations

import dataclasses
from pathlib import Path, PurePosixPath

from podbridge.device_manager.models import DeviceInfo
from podbridge.device_profiles.profiles import MODEL_TABLE, lookup_model
from podbridge.settings.store import Settings


class DeviceConfigStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def get(self, uid: str) -> dict[str, str]:
        return dict(self._settings.get("device_config").get(uid, {}))

    def update(self, uid: str, **values: str | None) -> None:
        all_cfg = {k: dict(v) for k, v in self._settings.get("device_config").items()}
        cfg = all_cfg.setdefault(uid, {})
        for key, value in values.items():
            if value is None:
                cfg.pop(key, None)
            else:
                cfg[key] = value
        self._settings.set("device_config", all_cfg)

    # ---- music root (relative POSIX path on the device volume)
    def music_root(self, uid: str) -> str | None:
        return self.get(uid).get("music_root")

    def set_music_root(self, device: DeviceInfo, chosen: Path) -> str:
        """Store ``chosen`` (must be inside the device mount) as a relative path. Returns it."""
        rel = relative_to_mount(device.mount_point, chosen)
        self.update(device.uid, music_root=rel)
        return rel

    # ---- where music goes ("rockbox" | "apple" | "both"; absent = ask every time)
    def destination(self, uid: str):
        from podbridge.device_manager.destinations import Destination
        try:
            return Destination(self.get(uid).get("destination"))
        except ValueError:
            return None

    def set_destination(self, uid: str, destination) -> None:
        self.update(uid, destination=destination.value if destination is not None else None)

    # ---- manual model
    def apply_overrides(self, info: DeviceInfo) -> DeviceInfo:
        """Fill in the model from the user's choice only when the device itself gave none."""
        if info.profile is not None:
            return info
        override = self.get(info.uid).get("model_override")
        found = lookup_model(override)
        if found is None:
            return info
        profile, entry = found
        return dataclasses.replace(
            info, profile=profile, color=entry.color, nominal_capacity_gb=entry.capacity_gb,
            model_number=info.model_number or override, model_source="user",
        )


def relative_to_mount(mount: Path, chosen: Path) -> str:
    """Relative POSIX path of ``chosen`` under ``mount``; '' means the volume root.
    Raises ValueError if ``chosen`` is outside the device."""
    rel = Path(chosen).resolve().relative_to(Path(mount).resolve())
    return "" if str(rel) == "." else str(PurePosixPath(*rel.parts))


def model_choices() -> list[tuple[str, str]]:
    """(model-number key, human label) for the manual-model picker."""
    from podbridge.device_profiles.profiles import PROFILES

    out = []
    for key, entry in sorted(MODEL_TABLE.items(), key=lambda kv: (kv[1].profile_key, kv[1].capacity_gb, kv[0])):
        p = PROFILES[entry.profile_key]
        out.append((key, f"{p.display_name} {p.generation} · {entry.capacity_gb} GB {entry.color} (M{key})"))
    return out
