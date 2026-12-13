"""Persist scanned tracks in SQLite and query the library."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path

from podbridge.database.db import Database
from podbridge.music_library.models import ScannedTrack

_SAMPLE = 64 * 1024


def quick_fingerprint(path: Path, size: int | None = None) -> str:
    """Cheap content fingerprint: SHA-1 over size + first/last 64 KiB.

    Good enough to recognise already-seen files for Smart Sync pre-filtering; a full
    checksum is used where integrity matters (verified transfers, Phase 2).
    """
    size = path.stat().st_size if size is None else size
    digest = hashlib.sha1(str(size).encode())
    with path.open("rb") as handle:
        digest.update(handle.read(_SAMPLE))
        if size > 2 * _SAMPLE:
            handle.seek(-_SAMPLE, 2)
            digest.update(handle.read(_SAMPLE))
    return "q1:" + digest.hexdigest()


@dataclass
class ImportStats:
    added: int = 0
    updated: int = 0
    unchanged: int = 0


@dataclass(frozen=True)
class TrackRow:
    id: int
    path: str
    title: str | None
    artist: str | None
    album: str | None
    track_no: int | None
    year: int | None
    duration_s: float | None
    genre: str | None
    codec: str | None
    added_at: float


class LibraryRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def import_tracks(self, tracks: list[ScannedTrack]) -> ImportStats:
        stats = ImportStats()
        now = time.time()
        with self.db.transaction() as conn:
            for t in tracks:
                key = str(t.path)
                row = conn.execute(
                    "SELECT id, size, mtime_ns, title, artist, album, inferred_fields FROM tracks WHERE path = ?", (key,)
                ).fetchone()
                same_tags = row is not None and (row["title"], row["artist"], row["album"], row["inferred_fields"]) == (
                    t.title, t.artist, t.album, ",".join(sorted(t.inferred)))
                if row is not None and row["size"] == t.size and row["mtime_ns"] == t.mtime_ns and same_tags:
                    stats.unchanged += 1
                    continue
                values = (
                    t.size, t.mtime_ns, quick_fingerprint(t.path, t.size), t.title, t.artist,
                    t.album_artist, t.album, t.track_no, t.track_total, t.disc_no, t.disc_total,
                    t.year, t.genre, t.duration_s, t.codec, t.container, t.bitrate,
                    t.sample_rate, t.bits_per_sample, t.channels, int(t.lossless),
                    int(t.has_artwork or t.folder_artwork is not None), int(t.compilation),
                    ",".join(sorted(t.inferred)), now,
                )
                if row is None:
                    conn.execute(
                        """INSERT INTO tracks (path, size, mtime_ns, fingerprint, title, artist,
                           album_artist, album, track_no, track_total, disc_no, disc_total, year,
                           genre, duration_s, codec, container, bitrate, sample_rate,
                           bits_per_sample, channels, lossless, has_artwork, compilation,
                           inferred_fields, added_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (key, *values, now),
                    )
                    stats.added += 1
                else:
                    conn.execute(
                        """UPDATE tracks SET size=?, mtime_ns=?, fingerprint=?, title=?, artist=?,
                           album_artist=?, album=?, track_no=?, track_total=?, disc_no=?,
                           disc_total=?, year=?, genre=?, duration_s=?, codec=?, container=?,
                           bitrate=?, sample_rate=?, bits_per_sample=?, channels=?, lossless=?,
                           has_artwork=?, compilation=?, inferred_fields=?, updated_at=?
                           WHERE id=?""",
                        (*values, row["id"]),
                    )
                    stats.updated += 1
        return stats

    @staticmethod
    def _row(r) -> TrackRow:  # type: ignore[no-untyped-def]
        """Row as shown in the app: tags the user approved (MusicBrainz suggestions) win over the scanned ones."""
        values = {"title": r["title"], "artist": r["artist"], "album": r["album"], "year": r["year"]}
        if r["override_fields"]:
            try:
                values.update({k: v for k, v in json.loads(r["override_fields"]).items() if k in values})
            except ValueError:
                pass
        return TrackRow(
            r["id"], r["path"], values["title"], values["artist"], values["album"], r["track_no"], values["year"],
            r["duration_s"], r["genre"], r["codec"], r["added_at"],
        )

    _SELECT = ("SELECT t.*, o.fields AS override_fields FROM tracks t "
               "LEFT JOIN tag_overrides o ON o.fingerprint = t.fingerprint ")

    def all_tracks(self) -> list[TrackRow]:
        rows = self.db.conn.execute(
            self._SELECT + "ORDER BY lower(coalesce(t.artist,'')), lower(coalesce(t.album,'')), "
            "coalesce(t.disc_no,1), coalesce(t.track_no,0), lower(coalesce(t.title,''))"
        ).fetchall()
        return [self._row(r) for r in rows]

    def remove_tracks(self, ids: list[int]) -> int:
        """Forget tracks in the library list. Only database rows are removed; audio files are never touched."""
        removed = 0
        with self.db.transaction() as conn:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                cur = conn.execute(f"DELETE FROM tracks WHERE id IN ({','.join('?' * len(chunk))})", chunk)
                removed += cur.rowcount
        return removed

    def recently_added(self, limit: int = 10) -> list[TrackRow]:
        rows = self.db.conn.execute(
            self._SELECT + "ORDER BY t.added_at DESC, t.id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._row(r) for r in rows]

    def count(self) -> int:
        return int(self.db.conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0])

    def missing_files(self) -> list[str]:
        """Library entries whose file no longer exists (missing-file detection)."""
        rows = self.db.conn.execute("SELECT path FROM tracks").fetchall()
        return [r["path"] for r in rows if not Path(r["path"]).exists()]
