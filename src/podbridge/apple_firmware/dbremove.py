"""Remove tracks from an iTunesDB tree (works on an in-memory copy; nothing here touches a device).

The mirror image of ``dbadd``. A track lives in several places and every one of them is cleaned:

* the track list;
* its item in every playlist (the master playlist exists twice in this database version);
* the album entry, when no other track uses it any more;
* the master playlist's sort tables (``mhod`` 52: sorted lists of item positions) and jump tables (``mhod`` 53:
  letter -> start/count in the sorted list), whose numbers shift when an item disappears.

Status: Experimental. Layouts were derived from one database written by iTunes for an iPod Video 5G (version
0x73) and checked structurally; removal must be tried on the real iPod, after a backup, before it is Tested.
"""

from __future__ import annotations

import bisect
import struct
from dataclasses import dataclass, field

from podbridge.apple_firmware.dbadd import (
    O_ALBUM_ID, O_ART_ID, O_DBID, O_ID, DBAddError, _find_list, _mhod_kind, _mhod_text, _u32, check_writable)
from podbridge.apple_firmware.dbtree import Chunk

_SORT_HEADER = 48  # mhod 52 body: type, count, 40 bytes of padding, then count u32 item positions
_JUMP_HEADER = 16  # mhod 53 body: type, entries, 8 bytes of padding, then (letter, start, count) x entries


class DBRemoveError(DBAddError):
    """The tracks cannot be removed safely (message is safe to show)."""


@dataclass
class RemoveResult:
    locations: list[str] = field(default_factory=list)  # ":iPod_Control:Music:F05:ABCD.m4a" of every removed track
    dbids: set[bytes] = field(default_factory=set)  # 8-byte database ids of the removed tracks
    positions: list[int] = field(default_factory=list)  # their positions in the track list (for "Play Counts")
    image_ids: set[int] = field(default_factory=set)  # cover images that no remaining track uses any more
    albums_removed: int = 0


def _fix_sort_table(m: Chunk, removed: list[int]) -> list[int]:
    """Drop the removed item positions and renumber the rest; returns the sorted-list positions that were dropped."""
    body = m.body
    count = struct.unpack_from("<I", body, 4)[0]
    if len(body) != _SORT_HEADER + 4 * count:
        raise DBRemoveError("a sort table has an unexpected size")
    values = struct.unpack_from(f"<{count}I", body, _SORT_HEADER)
    gone = set(removed)
    dropped = [pos for pos, v in enumerate(values) if v in gone]
    kept = [v - bisect.bisect_left(removed, v) for v in values if v not in gone]
    m.body = body[:4] + struct.pack("<I", len(kept)) + body[8:_SORT_HEADER] + struct.pack(f"<{len(kept)}I", *kept)
    return dropped


def _fix_jump_table(m: Chunk, dropped: list[int]) -> None:
    body = m.body
    n = struct.unpack_from("<I", body, 4)[0]
    if len(body) != _JUMP_HEADER + 12 * n:
        raise DBRemoveError("a jump table has an unexpected size")
    entries = []
    for i in range(n):
        letter, start, count = struct.unpack_from("<III", body, _JUMP_HEADER + 12 * i)
        before = bisect.bisect_left(dropped, start)
        inside = bisect.bisect_left(dropped, start + count) - before
        if count - inside > 0:
            entries.append((letter, start - before, count - inside))
    m.body = (body[:4] + struct.pack("<I", len(entries)) + body[8:_JUMP_HEADER]
              + b"".join(struct.pack("<III", *e) for e in entries))


def _clean_master(master: Chunk, track_ids: set[int]) -> list[int]:
    """Remove the items and fix the tables of one master playlist; returns the removed item positions."""
    items = [c for c in master.children if c.tag == b"mhip"]
    removed = [i for i, c in enumerate(items) if _u32(c, 0x18) in track_ids]
    master.children = [c for c in master.children if not (c.tag == b"mhip" and _u32(c, 0x18) in track_ids)]
    sorted_dropped: dict[int, list[int]] = {}
    for m in master.children:
        if m.tag == b"mhod" and _mhod_kind(m) == 52:
            sorted_dropped[struct.unpack_from("<I", m.body, 0)[0]] = _fix_sort_table(m, removed)
    for m in master.children:
        if m.tag == b"mhod" and _mhod_kind(m) == 53:
            _fix_jump_table(m, sorted_dropped.get(struct.unpack_from("<I", m.body, 0)[0], []))
    return removed


def remove_tracks(root: Chunk, track_ids: set[int]) -> RemoveResult:
    """Remove the tracks with these ids from the tree in place."""
    check_writable(root)
    if not track_ids:
        raise DBRemoveError("no tracks selected")
    tracks = _find_list(root, 1)
    by_id = {_u32(t, O_ID): t for t in tracks.children}
    missing = track_ids - by_id.keys()
    if missing:
        raise DBRemoveError("some of the selected tracks are no longer in the database")
    result = RemoveResult()
    gone = [t for t in tracks.children if _u32(t, O_ID) in track_ids]
    result.positions = [i for i, t in enumerate(tracks.children) if _u32(t, O_ID) in track_ids]
    for t in gone:
        for m in t.children:
            if m.tag == b"mhod" and _mhod_kind(m) == 2:
                result.locations.append(_mhod_text(m))
        result.dbids.add(bytes(t.header[O_DBID:O_DBID + 8]))
    tracks.children = [t for t in tracks.children if _u32(t, O_ID) not in track_ids]

    positions_seen: list[list[int]] = []
    for section in root.children:
        if not section.children or section.children[0].tag != b"mhlp":
            continue
        for plist in section.children[0].children:
            if plist.header[0x14] == 1:
                positions_seen.append(_clean_master(plist, track_ids))
            else:
                plist.children = [c for c in plist.children if not (c.tag == b"mhip" and _u32(c, 0x18) in track_ids)]
            struct.pack_into("<I", plist.header, 0x10, sum(1 for c in plist.children if c.tag == b"mhip"))
    if any(p != positions_seen[0] for p in positions_seen):
        raise DBRemoveError("the two copies of the master playlist differ; nothing was changed")

    still_albums = {_u32(t, O_ALBUM_ID) for t in tracks.children}
    albums = _find_list(root, 4)
    used_by_removed = {_u32(t, O_ALBUM_ID) for t in gone}
    keep = [a for a in albums.children if not (_u32(a, 0x10) in used_by_removed and _u32(a, 0x10) not in still_albums)]
    result.albums_removed = len(albums.children) - len(keep)
    albums.children = keep

    still_images = {_u32(t, O_ART_ID) for t in tracks.children}
    result.image_ids = {_u32(t, O_ART_ID) for t in gone} - still_images - {0}
    return result
