"""The interface an album source implements.

A provider finds albums somewhere the user already has legitimate access to (a folder, a NAS, a
library they own) and hands PodBridge a local folder to import. PodBridge does not ship, and will not
accept into its own tree, providers that circumvent copy protection or a service's terms.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from podbridge.core.tasks import CancelToken


@dataclass(frozen=True)
class AlbumInfo:
    id: str  # opaque, provider-specific
    title: str
    artist: str
    year: int | None = None
    track_count: int | None = None
    details: str | None = None  # e.g. "FLAC, 24-bit"


class BaseAlbumProvider(ABC):
    name: str = "Unnamed source"

    @abstractmethod
    def search_albums(self, query: str, limit: int = 20) -> list[AlbumInfo]:
        """Albums matching a free-text query (artist and/or title)."""

    @abstractmethod
    def fetch_album(self, album_id: str, dest_dir: Path, cancel: CancelToken,
                    progress: Callable[[float, str], None] | None = None) -> Path:
        """Make the album available as a local folder and return it. Providers that already point at
        local files may return the existing folder; anything copied goes under ``dest_dir``."""
