"""DeviceManager: polls providers and reports connect/disconnect changes."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from podbridge.device_manager.models import DeviceInfo
from podbridge.device_manager.providers import DeviceProvider

log = logging.getLogger(__name__)


@dataclass
class DeviceChanges:
    connected: list[DeviceInfo] = field(default_factory=list)
    disconnected: list[DeviceInfo] = field(default_factory=list)
    updated: list[DeviceInfo] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.connected or self.disconnected or self.updated)


class DeviceManager:
    def __init__(
        self,
        providers: list[DeviceProvider],
        transform: Callable[[DeviceInfo], DeviceInfo] | None = None,
    ) -> None:
        self._providers = providers
        self._transform = transform
        self._devices: dict[str, DeviceInfo] = {}
        self._lock = threading.Lock()
        self._listeners: list[Callable[[DeviceChanges], None]] = []

    def subscribe(self, listener: Callable[[DeviceChanges], None]) -> None:
        self._listeners.append(listener)

    def devices(self) -> list[DeviceInfo]:
        with self._lock:
            return list(self._devices.values())

    def get(self, uid: str) -> DeviceInfo | None:
        with self._lock:
            return self._devices.get(uid)

    def refresh(self) -> DeviceChanges:
        """Scan all providers and diff against the previous state. Safe to call from workers."""
        found: dict[str, DeviceInfo] = {}
        for provider in self._providers:
            try:
                for info in provider.scan():
                    if self._transform is not None:
                        info = self._transform(info)
                    found.setdefault(info.uid, info)
            except Exception:
                log.exception("Provider %s failed", type(provider).__name__)
        changes = DeviceChanges()
        with self._lock:
            for uid, info in found.items():
                old = self._devices.get(uid)
                if old is None:
                    changes.connected.append(info)
                elif old != info:
                    changes.updated.append(info)
            for uid, old in self._devices.items():
                if uid not in found:
                    changes.disconnected.append(old)
            self._devices = found
        if changes:
            for listener in list(self._listeners):
                try:
                    listener(changes)
                except Exception:
                    log.exception("device listener failed")
        return changes
