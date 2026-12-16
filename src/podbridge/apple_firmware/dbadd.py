"""Add one track to an iTunesDB tree (step 2a: works on an in-memory copy; nothing here touches a device).

Method: the new track is cloned from a real track of the same database (so every header field this project
does not understand keeps a value that the firmware already accepted), then the fields that describe the file,
the ids and the links are overwritten. Anything per-track that cannot be derived (store ids, sort keys,
play counts, ratings) is zeroed or dropped, which is how a track that was never played or purchased looks.

Status: Experimental. The layout was derived from one database written by iTunes for an iPod Video 5G
(database version 0x73) and checked only structurally; it must be tried on the real iPod, after a backup, before
it is called Tested. Other database versions or generations are refused rather than guessed.
"""

from __future__ import annotations

import copy
import os
import struct
import time
from dataclasses import dataclass

from podbridge.apple_firmware.dbtree import Chunk, DBTreeError

_MAC_OFFSET = 2082844800
SUPPORTED_VERSIONS = {0x73}

# mhit header offsets (little-endian u32 unless noted)
O_ID, O_FTYPE, O_MODIFIED, O_SIZE, O_LENGTH, O_TRACKNO, O_TRACKS, O_YEAR, O_BITRATE, O_SAMPLERATE = (
    0x10, 0x18, 0x20, 0x24, 0x28, 0x2C, 0x30, 0x34, 0x38, 0x3C)
O_SOUNDCHECK, O_PLAYS, O_LASTPLAY, O_DISC, O_DISCS, O_ADDED, O_DBID = 0x4C, 0x50, 0x58, 0x5C, 0x60, 0x68, 0x70
O_RELEASED, O_DBID2, O_PREGAP, O_SAMPLES, O_POSTGAP, O_ALBUM_ID, O_SIZE2 = 0x8C, 0xA8, 0xB8, 0xBC, 0xC8, 0x120, 0x12C
O_MEDIATYPE = 0xD0  # 1 = audio, 2 = movie (video)
O_TYPE1, O_TYPE2 = 0x1C, 0x1D  # flags that depend on the file type (see NewTrack.kind)
O_ART_ID, O_LINK = 0x160, 0x1F4  # O_ART_ID: id of the track's image in the ArtworkDB (0 = none)
_ZERO_U32 = (0x54, 0x98, 0xA0, 0xDC, 0xE0, 0xE4, 0xE8, 0xEC, 0xF0, 0xF4, 0x1B0, 0x1B8, 0x1C0, 0x1C8, 0x1D0, 0x1D8,
             0x218)


class DBAddError(DBTreeError):
    """The database cannot be extended safely (message is safe to show)."""


@dataclass
class NewTrack:
    title: str
    artist: str
    album: str
    location: str  # ":iPod_Control:Music:F12:ABCD.m4a"
    size: int
    length_ms: int
    sample_rate: int = 44100
    bitrate_kbps: int = 0
    sample_count: int = 0  # exact number of samples (gapless); 0 = unknown
    filetype_desc: str = "Apple Lossless audio file"
    kind: str = "alac"  # "alac" / "aac" (both in .m4a), "mp3" or "video" (.m4v)
    vbr: bool = False  # MP3 only
    album_artist: str = ""
    genre: str = ""
    composer: str = ""
    track_no: int = 0
    track_total: int = 0
    disc_no: int = 1
    disc_total: int = 1
    year: int = 0


def _u32(node: Chunk, off: int) -> int:
    return struct.unpack_from("<I", node.header, off)[0]


def _set32(node: Chunk, off: int, value: int) -> None:
    struct.pack_into("<I", node.header, off, value & 0xFFFFFFFF)


def _mhod_kind(m: Chunk) -> int:
    return struct.unpack_from("<I", m.header, 12)[0]


def _string_mhod(kind: int, text: str) -> Chunk:
    raw = text.encode("utf-16-le")
    header = bytearray(b"mhod" + struct.pack("<II", 24, 0) + struct.pack("<I", kind) + b"\x00" * 8)
    body = struct.pack("<IIII", 1, len(raw), 1, 0) + raw
    return Chunk(b"mhod", header, [], body)


def _mhod_text(m: Chunk) -> str:
    if _mhod_kind(m) not in (1, 2, 3, 4, 5, 6, 12, 22, 200, 201, 202):
        return ""
    n = struct.unpack_from("<I", m.body, 4)[0]
    return m.body[16:16 + n].decode("utf-16-le", errors="replace")


def _all_ids(root: Chunk) -> int:
    top = 0
    for m in root.find(b"mhit"):
        top = max(top, _u32(m, O_ID), _u32(m, O_LINK), _u32(m, 0x1E0))
    for a in root.find(b"mhia"):
        top = max(top, _u32(a, 0x10))
    for p in root.find(b"mhip"):
        top = max(top, _u32(p, 0x14))
    return top


def _find_list(root: Chunk, section_type: int) -> Chunk:
    for sd in root.children:
        if struct.unpack_from("<I", sd.header, 12)[0] == section_type and sd.children:
            return sd.children[0]
    raise DBAddError(f"database has no section of type {section_type}")


def _now_mac(now: float | None) -> int:
    return int((time.time() if now is None else now) + _MAC_OFFSET)


def check_writable(root: Chunk) -> None:
    """Raise DBAddError unless this database is one of the kind this module has been verified on."""
    version = struct.unpack_from("<I", root.header, 16)[0]
    if version not in SUPPORTED_VERSIONS:
        raise DBAddError(f"database version {version:#x} is not supported for writing")
    if any(root.header[0x58:0x58 + 20]) or any(root.header[0x72:0x72 + 46]):
        raise DBAddError("this database is signed (hash fields are set); writing is not supported")
    tracks = _find_list(root, 1)
    if not any(bytes(t.header[O_FTYPE:O_FTYPE + 4]) == b" A4M" and len(t.children) >= 6 for t in tracks.children):
        raise DBAddError("the database needs at least one M4A track already on the iPod (used as a template)")


def add_track(root: Chunk, nt: NewTrack, now: float | None = None) -> int:
    """Add ``nt`` to the tree in place and return the new track id."""
    check_writable(root)
    tracks = _find_list(root, 1)
    albums = _find_list(root, 4)
    if not tracks.children:
        raise DBAddError("the database has no tracks to use as a template")
    template = next((t for t in tracks.children if bytes(t.header[O_FTYPE:O_FTYPE + 4]) == b" A4M"
                     and len(t.children) >= 6), None)
    if template is None:
        raise DBAddError("no suitable M4A track in the database to use as a template")

    next_id = _all_ids(root) + 1
    track_id, link_id, album_new_id = next_id, next_id + 1, next_id + 2
    next_id += 3
    dbid = os.urandom(8)
    stamp = _now_mac(now)

    # --- album entry ---------------------------------------------------------------------------
    album_artist = nt.album_artist or nt.artist
    album_id = None
    for a in albums.children:
        texts = {_mhod_kind(m): _mhod_text(m) for m in a.children}
        if texts.get(200) == nt.album and texts.get(202) == album_artist:
            album_id = _u32(a, 0x10)
            break
    if album_id is None:
        a = copy.deepcopy(albums.children[0])
        _set32(a, 0x10, album_new_id)
        a.header[0x14:0x1C] = os.urandom(8)
        a.header[0x20:0x28] = dbid
        a.children = [_string_mhod(200, nt.album), _string_mhod(201, album_artist), _string_mhod(202, album_artist)]
        _set32(a, 0x0C, len(a.children))
        albums.children.append(a)
        album_id = album_new_id

    # --- track entry ---------------------------------------------------------------------------
    t = copy.deepcopy(template)
    _set32(t, O_ID, track_id)
    _set32(t, O_MODIFIED, stamp)
    _set32(t, O_SIZE, nt.size)
    _set32(t, O_SIZE2, nt.size)
    _set32(t, O_LENGTH, nt.length_ms)
    _set32(t, O_TRACKNO, nt.track_no)
    _set32(t, O_TRACKS, nt.track_total)
    _set32(t, O_YEAR, nt.year)
    _set32(t, O_BITRATE, nt.bitrate_kbps)
    _set32(t, O_SAMPLERATE, (nt.sample_rate & 0xFFFF) << 16)
    _set32(t, 0x88, struct.unpack("<I", struct.pack("<f", float(nt.sample_rate)))[0])
    _set32(t, O_SOUNDCHECK, 0)
    _set32(t, O_PLAYS, 0)
    _set32(t, O_LASTPLAY, 0)
    _set32(t, O_DISC, nt.disc_no)
    _set32(t, O_DISCS, nt.disc_total)
    _set32(t, O_ADDED, stamp)
    _set32(t, O_RELEASED, 0)
    if nt.kind == "mp3":  # the template is an M4A track: switch its type markers to MP3's
        t.header[O_FTYPE:O_FTYPE + 4] = b" 3PM"
        t.header[O_TYPE1] = 1 if nt.vbr else 0
        t.header[O_TYPE2] = 1
    if nt.kind == "video":  # a movie: " V4M" marker (same pattern as " A4M") and media type 2 (shown under Videos)
        t.header[O_FTYPE:O_FTYPE + 4] = b" V4M"
        t.header[O_TYPE1] = 0
        t.header[O_TYPE2] = 0
        _set32(t, O_MEDIATYPE, 2)
    t.header[O_DBID:O_DBID + 8] = dbid
    t.header[O_DBID2:O_DBID2 + 8] = dbid
    _set32(t, O_PREGAP, 0)
    _set32(t, O_POSTGAP, 0)
    _set32(t, O_SAMPLES, nt.sample_count)
    _set32(t, O_ALBUM_ID, album_id)
    _set32(t, O_LINK, link_id)
    _set32(t, O_ART_ID, 0)  # a copied image id would show another track's cover
    t.header[0x1F:0x20] = b"\x00"  # rating
    for off in _ZERO_U32:
        _set32(t, off, 0)
    kinds = [(1, nt.title), (4, nt.artist), (22, album_artist), (12, nt.composer), (3, nt.album), (5, nt.genre),
             (6, nt.filetype_desc), (2, nt.location)]
    t.children = [_string_mhod(k, v) for k, v in kinds if v]
    _set32(t, 0x0C, len(t.children))
    tracks.children.append(t)

    # --- master playlist entries (the two playlist lists that hold items) ---------------------
    position = None
    for section in (2, 3):
        plist = _find_list(root, section)
        master = next((p for p in plist.children if p.header[0x14] == 1), None)
        if master is None:
            raise DBAddError("database has no master playlist")
        items = [c for c in master.children if c.tag == b"mhip"]
        if not items:
            raise DBAddError("the master playlist is empty; there is no item to use as a template")
        item = copy.deepcopy(items[-1])
        mhip_id = next_id
        next_id += 1
        _set32(item, 0x14, mhip_id)
        _set32(item, 0x18, track_id)
        _set32(item, 0x1C, stamp)
        item.header[0x28:0x30] = dbid
        item.header[0x38:0x40] = os.urandom(8)
        for m in item.children:
            if _mhod_kind(m) == 100:
                m.body = struct.pack("<I", mhip_id) + m.body[4:]
        master.children.append(item)
        _set32(master, 0x10, len([c for c in master.children if c.tag == b"mhip"]))
        position = len(items)
        for m in master.children:  # sorted-index tables: keep them a valid permutation (new track last)
            if m.tag == b"mhod" and _mhod_kind(m) == 52:
                count = struct.unpack_from("<I", m.body, 4)[0]
                m.body = m.body[:4] + struct.pack("<I", count + 1) + m.body[8:] + struct.pack("<I", position)
    return track_id
