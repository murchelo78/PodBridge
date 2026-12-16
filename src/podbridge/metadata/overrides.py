"""Approved tag suggestions: stored per file fingerprint, applied to the iPod copy at transfer time."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

from podbridge.database.db import Database
from podbridge.music_library.models import ScannedAlbum, ScannedTrack
from podbridge.music_library.repository import quick_fingerprint
from podbridge.music_library.scanner import group_albums

_TAG_KEYS = {"title": "title", "artist": "artist", "album": "album", "album_artist": "albumartist", "year": "date"}


def save_override(db: Database, fingerprint: str, fields: dict[str, object], cover_path: str | None,
                  source: str) -> None:
    with db.transaction() as conn:
        old = conn.execute("SELECT fields, cover_path FROM tag_overrides WHERE fingerprint=?", (fingerprint,)).fetchone()
        merged = json.loads(old["fields"]) if old else {}
        merged.update(fields)
        conn.execute("INSERT OR REPLACE INTO tag_overrides VALUES (?,?,?,?,?)",
                     (fingerprint, json.dumps(merged, ensure_ascii=False),
                      cover_path or (old["cover_path"] if old else None), source, time.time()))


def apply_overrides(db: Database, albums: list[ScannedAlbum]) -> tuple[list[ScannedAlbum], dict[Path, dict[str, str]]]:
    """Update tracks in place from saved overrides, regroup albums if anything changed, and return the
    tags to write into the copies. Files without overrides are untouched."""
    tracks = [t for a in albums for t in a.tracks]
    patches: dict[Path, dict[str, str]] = {}
    for t in tracks:
        row = db.conn.execute("SELECT fields, cover_path FROM tag_overrides WHERE fingerprint=?",
                              (quick_fingerprint(t.path, t.size),)).fetchone()
        if row is None:
            continue
        fields = json.loads(row["fields"])
        for key, value in fields.items():
            if hasattr(t, key):
                setattr(t, key, value)
                t.inferred.discard(key)
        if row["cover_path"] and Path(row["cover_path"]).is_file():
            t.folder_artwork = Path(row["cover_path"])
        patches[t.path] = {_TAG_KEYS[k]: str(v) for k, v in fields.items() if k in _TAG_KEYS}
    if not patches:
        return albums, patches
    regrouped = group_albums(tracks)
    return regrouped, patches
