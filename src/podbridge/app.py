"""Composition root: builds the long-lived services and wires them together.

No Qt imports here, so the same context powers the GUI, the CLI and the tests.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from podbridge.core import paths
from podbridge.core.logging_setup import setup_logging
from podbridge.core.tasks import TaskManager
from podbridge.database.db import Database
from podbridge.device_manager.config import DeviceConfigStore
from podbridge.device_manager.manager import DeviceManager
from podbridge.device_manager.providers import DeviceProvider, MountScanProvider, SimulatedProvider
from podbridge.localization import i18n
from podbridge.music_library.repository import LibraryRepository
from podbridge.settings.store import Settings

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    settings: Settings
    db: Database
    library: LibraryRepository
    tasks: TaskManager
    devices: DeviceManager
    device_config: DeviceConfigStore
    log_file: Path

    def close(self) -> None:
        self.tasks.shutdown()
        self.db.close()


def build_context(simulated_roots: list[Path] | None = None, console_log: bool = True) -> AppContext:
    log_file = setup_logging(paths.log_dir(), console=console_log)
    settings = Settings(paths.config_dir() / "settings.json")
    i18n.set_language(settings.get("language"))
    db = Database(paths.data_dir() / "podbridge.db")
    providers: list[DeviceProvider] = [MountScanProvider()]
    if simulated_roots:
        log.warning("Simulation enabled: %d simulated device(s)", len(simulated_roots))
        providers.append(SimulatedProvider(simulated_roots))
    device_config = DeviceConfigStore(settings)
    return AppContext(
        settings=settings,
        db=db,
        library=LibraryRepository(db),
        tasks=TaskManager(),
        devices=DeviceManager(providers, transform=device_config.apply_overrides),
        device_config=device_config,
        log_file=log_file,
    )
