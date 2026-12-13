"""Album sources the user can search: the built-in local folder / NAS plus any plugin they have trusted.

Everything here is Qt-free. A provider only ever hands back a local folder; PodBridge then imports that folder
through the normal pipeline (tags, cover, ReplayGain, never overwriting anything). Source files are never modified.
"""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from podbridge.core import paths
from podbridge.core.tasks import CancelToken
from podbridge.plugins_api.base import AlbumInfo, BaseAlbumProvider
from podbridge.plugins_api.loader import load_trusted
from podbridge.plugins_api.local_folder import LocalFolderProvider
from podbridge.settings.store import Settings

log = logging.getLogger(__name__)

STALE_AFTER_S = 24 * 3600  # fetched copies older than this are removed before the next fetch


@dataclass(frozen=True)
class Hit:
    provider: BaseAlbumProvider
    album: AlbumInfo


def build_providers(settings: Settings, plugins_folder: Path | None = None) -> tuple[list[BaseAlbumProvider], list[str]]:
    """The local folder (when configured) followed by the trusted plugins. Returns (providers, problems)."""
    providers: list[BaseAlbumProvider] = []
    root = settings.get("source_folder")
    if root and Path(root).is_dir():
        providers.append(LocalFolderProvider(Path(root)))
    plugin_providers, problems = load_trusted(settings, plugins_folder)
    return providers + plugin_providers, problems


def search_all(providers: list[BaseAlbumProvider], query: str, cancel: CancelToken,
               limit: int = 30) -> tuple[list[Hit], list[str]]:
    """Ask every provider. One that fails (a plugin bug, a network error) is reported but never stops the others."""
    hits: list[Hit] = []
    problems: list[str] = []
    for provider in providers:
        cancel.raise_if_cancelled()
        try:
            for album in provider.search_albums(query, limit)[:limit]:
                hits.append(Hit(provider, album))
        except Exception as exc:  # plugin code: contain everything
            log.warning("search in %s failed: %s", provider.name, exc, exc_info=True)
            problems.append(f"{provider.name}: {exc}")
    return hits, problems


def _clean_stale(folder: Path) -> None:
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        try:
            if child.is_dir() and time.time() - child.stat().st_mtime > STALE_AFTER_S:
                shutil.rmtree(child, ignore_errors=True)
        except OSError:
            pass


def fetch(hit: Hit, cancel: CancelToken, progress=None, base: Path | None = None) -> Path:
    """Let the provider make the album available locally and return that folder (must exist and be a directory)."""
    base = base or (paths.cache_dir() / "sources")
    _clean_stale(base)
    dest = base / uuid.uuid4().hex
    dest.mkdir(parents=True, exist_ok=True)
    folder = Path(hit.provider.fetch_album(hit.album.id, dest, cancel, progress))
    if not folder.is_dir():
        raise FileNotFoundError(f"{hit.provider.name} did not return a folder for {hit.album.title}")
    return folder
