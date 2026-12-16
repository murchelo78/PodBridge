"""Lossless chunk tree for iTunesDB files (step 1 of Apple-database writing; nothing here writes to a device).

The goal is a round trip that cannot lose data: every chunk keeps its raw header bytes (including fields this
project does not understand) and every ``mhod`` keeps its raw body. Only the length and count fields that depend
on the children are recomputed when the tree is serialised. An unmodified tree therefore serialises to exactly
the bytes it was parsed from, which ``tests/test_dbtree.py`` and ``roundtrip_report`` check.

Status: Experimental. Verified only on iTunesDB files from one iPod Video 5G (database version 0x73). Other
generations (especially those that hash the database) are not supported and nothing here claims they are.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

# Containers whose children are chunks that follow the header and are covered by the total-length field.
_CONTAINERS = {b"mhbd", b"mhfd", b"mhsd", b"mhit", b"mhyp", b"mhip", b"mhia", b"mhii"}
# List chunks: the third header field is the number of children (not a length) and the children follow.
_LISTS = {b"mhlt", b"mhla", b"mhlp", b"mhli", b"mhlf"}
_LEAVES = {b"mhod", b"mhif"}
_KNOWN = _CONTAINERS | _LISTS | _LEAVES
# Offsets of "number of children" fields inside container headers (for validation only; kept raw otherwise).
_COUNT_FIELDS = {b"mhbd": (20,), b"mhfd": (20,), b"mhit": (12,), b"mhip": (12,), b"mhia": (12,), b"mhii": (12,)}

MAX_DEPTH = 8


class DBTreeError(ValueError):
    """The bytes are not an iTunesDB this module can handle without risking data loss."""


@dataclass
class Chunk:
    tag: bytes
    header: bytearray  # raw header bytes (length = header length)
    children: list["Chunk"] = field(default_factory=list)
    body: bytes = b""  # raw payload after the header (leaves, or unknown blobs)

    @property
    def is_list(self) -> bool:
        return self.tag in _LISTS

    def total_len(self) -> int:
        return len(self.header) + len(self.body) + sum(c.total_len() for c in self.children)

    def find(self, tag: bytes) -> list["Chunk"]:
        out = [c for c in self.children if c.tag == tag]
        for c in self.children:
            out.extend(c.find(tag))
        return out


def _parse(data: bytes, pos: int, end: int, depth: int) -> tuple[Chunk, int]:
    if depth > MAX_DEPTH:
        raise DBTreeError("iTunesDB nests deeper than expected")
    if pos + 12 > end:
        raise DBTreeError("iTunesDB is truncated")
    tag = bytes(data[pos:pos + 4])
    hlen, third = struct.unpack_from("<II", data, pos + 4)
    if hlen < 12 or pos + hlen > end:
        raise DBTreeError(f"bad header length in {tag!r} at {pos}")
    node = Chunk(tag, bytearray(data[pos:pos + hlen]))
    if tag in _LISTS:
        cur = pos + hlen
        for _ in range(third):
            child, cur = _parse(data, cur, end, depth + 1)
            node.children.append(child)
        return node, cur
    total = third
    if total < hlen or pos + total > end:
        raise DBTreeError(f"bad total length in {tag!r} at {pos}")
    if tag in _CONTAINERS:
        cur = pos + hlen
        stop = pos + total
        if tag == b"mhsd":
            # exactly one list chunk whose type is a known list; anything else is kept as a raw blob
            if data[cur:cur + 4] in _LISTS:
                child, cur = _parse(data, cur, stop, depth + 1)
                node.children.append(child)
            node.body = bytes(data[cur:stop])
            return node, pos + total
        while cur < stop:
            if data[cur:cur + 4] not in _KNOWN:
                node.body = bytes(data[cur:stop])
                break
            child, cur = _parse(data, cur, stop, depth + 1)
            node.children.append(child)
        return node, pos + total
    node.body = bytes(data[pos + hlen:pos + total])
    return node, pos + total


def parse_tree(data: bytes) -> Chunk:
    if data[:4] != b"mhbd":
        raise DBTreeError("not an iTunesDB (missing 'mhbd')")
    root, end = _parse(data, 0, len(data), 0)
    if end != len(data):
        raise DBTreeError("unexpected bytes after the end of the database")
    return root


def parse_artwork_tree(data: bytes) -> Chunk:
    """The same lossless tree for an ``ArtworkDB`` file (root chunk ``mhfd``)."""
    if data[:4] != b"mhfd":
        raise DBTreeError("not an ArtworkDB (missing 'mhfd')")
    root, end = _parse(data, 0, len(data), 0)
    if end != len(data):
        raise DBTreeError("unexpected bytes after the end of the database")
    return root


def _emit(node: Chunk, out: bytearray) -> None:
    start = len(out)
    out += node.header
    if node.is_list:
        struct.pack_into("<I", out, start + 8, len(node.children))
        for c in node.children:
            _emit(c, out)
        return
    for c in node.children:
        _emit(c, out)
    out += node.body
    struct.pack_into("<I", out, start + 8, len(out) - start)


def serialize_tree(root: Chunk) -> bytes:
    out = bytearray()
    _emit(root, out)
    return bytes(out)


def validate_tree(root: Chunk) -> list[str]:
    """Consistency problems that would make the file unsafe to write (empty list = consistent)."""
    problems: list[str] = []

    def walk(n: Chunk, path: str) -> None:
        for off in _COUNT_FIELDS.get(n.tag, ()):
            if off + 4 <= len(n.header):
                stored = struct.unpack_from("<I", n.header, off)[0]
                kids = len(n.children) if n.tag in (b"mhbd", b"mhfd") else sum(1 for c in n.children if c.tag == b"mhod")
                if stored != kids:
                    problems.append(f"{path}/{n.tag.decode()}: count field says {stored}, found {kids}")
        if n.tag == b"mhyp" and len(n.header) >= 20:
            mods = struct.unpack_from("<I", n.header, 12)[0]
            items = struct.unpack_from("<I", n.header, 16)[0]
            real_m = sum(1 for c in n.children if c.tag == b"mhod")
            real_i = sum(1 for c in n.children if c.tag == b"mhip")
            if (mods, items) != (real_m, real_i):
                problems.append(f"{path}/mhyp: counts {mods}/{items}, found {real_m}/{real_i}")
        for c in n.children:
            walk(c, f"{path}/{n.tag.decode()}")

    walk(root, "")
    return problems


def roundtrip_report(data: bytes) -> dict:
    """Parse and re-serialise without changes. ``identical`` must be True before anything may be modified."""
    root = parse_tree(data)
    again = serialize_tree(root)
    counts: dict[str, int] = {}

    def walk(n: Chunk) -> None:
        counts[n.tag.decode()] = counts.get(n.tag.decode(), 0) + 1
        for c in n.children:
            walk(c)

    walk(root)
    first_diff = next((i for i, (a, b) in enumerate(zip(data, again)) if a != b), None)
    return {
        "identical": again == data,
        "bytes_in": len(data),
        "bytes_out": len(again),
        "first_difference": first_diff,
        "chunk_counts": counts,
        "problems": validate_tree(root),
        "version": struct.unpack_from("<I", data, 16)[0] if len(data) >= 20 else None,
    }
