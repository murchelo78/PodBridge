"""Create, change and delete ordinary playlists in an iTunesDB tree (works on an in-memory copy only).

Method (same idea as ``dbadd``): a new playlist is cloned from an ordinary playlist that already exists in the
same database, so every header field this project does not understand keeps a value the firmware accepted.
Only playlists that look "ordinary" (title + view settings + track items, nothing else) are listed as editable;
smart playlists, the master playlist and anything with extra data are never touched.

The playlist lists that hold items (sections 2 and 3) carry the same playlists; every change is applied to both.

Status: Experimental until a playlist made this way has been seen on the real iPod.
"""

from __future__ import annotations

import copy
import os
import struct
from dataclasses import dataclass

from podbridge.apple_firmware.dbadd import (
    DBAddError, _all_ids, _find_list, _mhod_kind, _mhod_text, _now_mac, _set32, _string_mhod, _u32,
    check_writable, O_DBID, O_ID,
)
from podbridge.apple_firmware.dbtree import Chunk

SECTIONS = (3, 2)
_PLAIN_MHODS = {1, 100, 102}
O_PID, O_PID_COPY, O_STAMP_A, O_STAMP_B = 0x1C, 0x44, 0x18, 0x58
MAX_NAME = 120


class DBPlaylistError(DBAddError):
    """The playlist change cannot be made safely (message is safe to show)."""


@dataclass
class PlaylistInfo:
    pid: str  # persistent id, hex
    name: str
    track_ids: list[int]
    editable: bool


def _is_master(p: Chunk) -> bool:
    return p.header[0x14] == 1


def _has_plain_structure(p: Chunk) -> bool:
    if _is_master(p):
        return False
    mhods = {_mhod_kind(c) for c in p.children if c.tag == b"mhod"}
    return mhods == _PLAIN_MHODS and p.header[O_PID_COPY:O_PID_COPY + 8] == p.header[O_PID:O_PID + 8]


def _is_plain(p: Chunk) -> bool:
    """An ordinary user playlist: plain structure and none of the special flags that iTunes sets on built-in
    lists such as "Purchased" or "Voice Memos" (those are listed but never edited)."""
    return _has_plain_structure(p) and not any(p.header[0x15:0x18]) and not any(p.header[0x50:0x54])


def _pid(p: Chunk) -> str:
    return bytes(p.header[O_PID:O_PID + 8]).hex()


def _name(p: Chunk) -> str:
    return next((_mhod_text(c) for c in p.children if c.tag == b"mhod" and _mhod_kind(c) == 1), "")


def list_playlists(root: Chunk) -> list[PlaylistInfo]:
    """Every non-master playlist of the database (section 3), with the track ids in play order."""
    out = []
    for p in _find_list(root, 3).children:
        if _is_master(p):
            continue
        ids = [_u32(c, 0x18) for c in p.children if c.tag == b"mhip"]
        out.append(PlaylistInfo(_pid(p), _name(p), ids, _is_plain(p)))
    return out


def _check(root: Chunk) -> None:
    check_writable(root)
    a, b = (_find_list(root, s) for s in SECTIONS)
    ka = sorted(_pid(p) for p in a.children)
    kb = sorted(_pid(p) for p in b.children)
    if ka != kb:
        raise DBPlaylistError("the two playlist lists of the database differ; playlists are not edited")


def _track_info(root: Chunk) -> dict[int, bytes]:
    return {_u32(t, O_ID): bytes(t.header[O_DBID:O_DBID + 8]) for t in _find_list(root, 1).children}


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise DBPlaylistError("the playlist needs a name")
    return name[:MAX_NAME]


def _make_items(template_item: Chunk, track_ids: list[int], dbids: dict[int, bytes], stamp: int,
                next_id: int) -> tuple[list[Chunk], int]:
    items = []
    for tid in track_ids:
        if tid not in dbids:
            raise DBPlaylistError("a selected track is not in the iPod database")
        item = copy.deepcopy(template_item)
        _set32(item, 0x14, next_id)
        _set32(item, 0x18, tid)
        _set32(item, 0x1C, stamp)
        item.header[0x28:0x30] = dbids[tid]
        item.header[0x38:0x40] = os.urandom(8)
        for m in item.children:
            if _mhod_kind(m) == 100:
                m.body = struct.pack("<I", next_id) + m.body[4:]
        items.append(item)
        next_id += 1
    return items, next_id


def _item_template(root: Chunk) -> Chunk:
    for section in SECTIONS:
        for p in _find_list(root, section).children:
            if _is_master(p):
                items = [c for c in p.children if c.tag == b"mhip"]
                if items:
                    return items[-1]
    raise DBPlaylistError("the database has no playlist item to use as a template")


def _fill(p: Chunk, items: list[Chunk]) -> None:
    mhods = [c for c in p.children if c.tag == b"mhod"]
    p.children = mhods + items
    _set32(p, 0x0C, len(mhods))
    _set32(p, 0x10, len(items))


def create_playlist(root: Chunk, name: str, track_ids: list[int], now: float | None = None) -> str:
    """Add a playlist with ``track_ids`` (in this order) to the tree in place; returns its persistent id."""
    _check(root)
    name = _clean_name(name)
    if not track_ids:
        raise DBPlaylistError("the playlist needs at least one track")
    dbids = _track_info(root)
    stamp = _now_mac(now)
    pid = os.urandom(8)
    first_id = _all_ids(root) + 1
    item_template = _item_template(root)
    for section in SECTIONS:  # iTunes gives the two copies the same item ids, so do the same
        next_id = first_id
        plist = _find_list(root, section)
        template = next((p for p in plist.children if _has_plain_structure(p)), None)
        if template is None:
            raise DBPlaylistError("the database has no ordinary playlist to use as a template; "
                                  "create one playlist with another program first")
        p = copy.deepcopy(template)
        p.header[0x15:0x18] = b"\x00\x00\x00"  # a user playlist carries none of the built-in lists' flags
        p.header[0x50:0x54] = b"\x00\x00\x00\x00"
        p.header[O_PID:O_PID + 8] = pid
        p.header[O_PID_COPY:O_PID_COPY + 8] = pid
        _set32(p, O_STAMP_A, stamp)
        _set32(p, O_STAMP_B, stamp)
        p.children = [_string_mhod(1, name) if _mhod_kind(c) == 1 else c for c in p.children if c.tag == b"mhod"]
        items, next_id = _make_items(item_template, track_ids, dbids, stamp, next_id)
        _fill(p, items)
        plist.children.append(p)
    return pid.hex()


def _targets(root: Chunk, pid: str) -> list[Chunk]:
    found = []
    for section in SECTIONS:
        p = next((p for p in _find_list(root, section).children if _pid(p) == pid), None)
        if p is None:
            raise DBPlaylistError("playlist not found in the database")
        if not _is_plain(p):
            raise DBPlaylistError("this playlist is not an ordinary playlist; it is not edited")
        found.append(p)
    return found


def rename_playlist(root: Chunk, pid: str, name: str) -> None:
    _check(root)
    name = _clean_name(name)
    for p in _targets(root, pid):
        p.children = [_string_mhod(1, name) if c.tag == b"mhod" and _mhod_kind(c) == 1 else c for c in p.children]


def delete_playlist(root: Chunk, pid: str) -> None:
    _check(root)
    targets = _targets(root, pid)
    for section, p in zip(SECTIONS, targets):
        lst = _find_list(root, section)
        lst.children = [c for c in lst.children if c is not p]


def set_playlist_tracks(root: Chunk, pid: str, track_ids: list[int], now: float | None = None) -> None:
    """Replace the items of a playlist by ``track_ids`` (order kept; items that stay keep their ids)."""
    _check(root)
    targets = _targets(root, pid)
    dbids = _track_info(root)
    stamp = _now_mac(now)
    first_id = _all_ids(root) + 1
    item_template = _item_template(root)
    for p in targets:
        next_id = first_id
        old = [c for c in p.children if c.tag == b"mhip"]
        pool: dict[int, list[Chunk]] = {}
        for c in old:
            pool.setdefault(_u32(c, 0x18), []).append(c)
        items: list[Chunk] = []
        for tid in track_ids:
            if pool.get(tid):
                items.append(pool[tid].pop(0))
                continue
            made, next_id = _make_items(item_template, [tid], dbids, stamp, next_id)
            items.append(made[0])
        _fill(p, items)
