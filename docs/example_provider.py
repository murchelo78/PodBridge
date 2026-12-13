"""Example PodBridge album source plugin.

Put this file in PodBridge's plugins folder (Settings -> Plugins shows the path), then press "Trust" in
Settings. Trust is tied to the exact file content: edit the file and you must trust it again.

This example looks for albums in an "archive" folder laid out as  <ROOT>/<Artist>/<Album>/<audio files>
and COPIES the chosen album into the folder PodBridge gives it. A real plugin does the same job for any
place you legitimately have access to (a NAS share, a library you own, ...): find albums, then make one
available as a local folder. PodBridge does the rest (tags, cover, ReplayGain, transfer to the iPod).
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from podbridge.core.tasks import CancelToken
from podbridge.plugins_api import AlbumInfo, BaseAlbumProvider

ROOT = Path(r"D:\Muzyka archiwum")  # <- change this
AUDIO = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aiff", ".alac"}


class ExampleArchive(BaseAlbumProvider):
    # Shown in the "Source" column on the Sources page. Needs a no-argument constructor.
    name = "Example archive"

    def search_albums(self, query: str, limit: int = 20) -> list[AlbumInfo]:
        """Return albums matching a free-text query. Runs in a background thread; may raise (the error is shown,
        other sources keep working). Return at most ``limit`` items.

        AlbumInfo fields:
          id:           str          opaque id, handed back to fetch_album unchanged
          title:        str          album title
          artist:       str          album artist
          year:         int | None   optional
          track_count:  int | None   optional
          details:      str | None   optional free text, e.g. "FLAC, 24-bit"
        """
        words = query.casefold().split()
        found: list[AlbumInfo] = []
        if not ROOT.is_dir():
            return found
        for artist in sorted(p for p in ROOT.iterdir() if p.is_dir()):
            for album in sorted(p for p in artist.iterdir() if p.is_dir()):
                if not all(w in f"{artist.name} {album.name}".casefold() for w in words):
                    continue
                files = [f for f in album.rglob("*") if f.suffix.lower() in AUDIO]
                if files:
                    found.append(AlbumInfo(
                        id=str(album.relative_to(ROOT)), title=album.name, artist=artist.name,
                        year=None, track_count=len(files), details=files[0].suffix.lstrip(".").upper()))
                if len(found) >= limit:
                    return found
        return found

    def fetch_album(self, album_id: str, dest_dir: Path, cancel: CancelToken,
                    progress: Callable[[float, str], None] | None = None) -> Path:
        """Make the album available as a LOCAL FOLDER and return that folder (it must exist).

        album_id:  the ``id`` you put in AlbumInfo.
        dest_dir:  a fresh empty folder owned by PodBridge; put anything you download or copy under it
                   (it is cleaned up automatically later). If the files already sit on this PC you may instead
                   return their existing folder, and nothing is copied.
        cancel:    call ``cancel.raise_if_cancelled()`` regularly so the user can stop the job.
        progress:  optional ``progress(fraction_0_to_1, "text")`` for the progress bar.

        Never modify the originals. Raise an exception on failure (its text is shown to the user).
        """
        source = (ROOT / album_id).resolve()
        source.relative_to(ROOT.resolve())  # refuse ids that point outside ROOT
        if not source.is_dir():
            raise FileNotFoundError(album_id)
        files = [f for f in sorted(source.rglob("*")) if f.is_file()]
        target = dest_dir / source.name
        for n, f in enumerate(files, 1):
            cancel.raise_if_cancelled()
            out = target / f.relative_to(source)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, out)
            if progress:
                progress(n / len(files), f.name)
        return target


# PodBridge reads this list. Each class needs a no-argument constructor.
PROVIDERS = [ExampleArchive]
