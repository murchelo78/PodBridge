"""Built-in provider for music folders on this PC or a NAS: <root>/<Artist>/<Album>/..."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from podbridge.core.tasks import CancelToken
from podbridge.music_library.scanner import AUDIO_EXTENSIONS
from podbridge.plugins_api.base import AlbumInfo, BaseAlbumProvider


class LocalFolderProvider(BaseAlbumProvider):
    name = "Local folder / NAS"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _albums(self):
        if not self.root.is_dir():
            return
        for artist in sorted(p for p in self.root.iterdir() if p.is_dir()):
            for album in sorted(p for p in artist.iterdir() if p.is_dir()):
                yield artist, album

    def search_albums(self, query: str, limit: int = 20) -> list[AlbumInfo]:
        words = query.casefold().split()
        out: list[AlbumInfo] = []
        for artist, album in self._albums():
            haystack = f"{artist.name} {album.name}".casefold()
            if all(w in haystack for w in words):
                count = sum(1 for f in album.rglob("*") if f.suffix.lower() in AUDIO_EXTENSIONS)
                if count:
                    out.append(AlbumInfo(str(album.relative_to(self.root)), album.name, artist.name,
                                         None, count, str(self.root)))
            if len(out) >= limit:
                break
        return out

    def fetch_album(self, album_id: str, dest_dir: Path, cancel: CancelToken,
                    progress: Callable[[float, str], None] | None = None) -> Path:
        target = (self.root / album_id).resolve()
        target.relative_to(self.root.resolve())  # never leave the configured root
        if not target.is_dir():
            raise FileNotFoundError(album_id)
        return target  # imported in place, nothing is copied
