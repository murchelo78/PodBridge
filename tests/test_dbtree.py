"""Round-trip tests for the lossless iTunesDB tree. Synthetic data only (no real device data in the repo)."""

import struct
from pathlib import Path

import pytest

from podbridge.apple_firmware.dbtree import (DBTreeError, parse_tree, roundtrip_report, serialize_tree,
                                              validate_tree)


def _chunk(tag: bytes, header_extra: bytes, third: int, body: bytes = b"", hlen: int = 24) -> bytes:
    head = tag + struct.pack("<II", hlen, third) + header_extra
    head = head.ljust(hlen, b"\x00")
    return head + body


def _mhod(kind: int, text: str) -> bytes:
    raw = text.encode("utf-16-le")
    body = struct.pack("<II", 1, 0) + struct.pack("<I", len(raw)) + b"\x00" * 8 + raw  # simplified, valid lengths
    head = b"mhod" + struct.pack("<II", 24, 24 + len(body)) + struct.pack("<I", kind) + b"\x00" * 8
    return head + body


def _synthetic_db() -> bytes:
    mods = _mhod(1, "Song A") + _mhod(4, "Artist")
    mhit_hdr = b"mhit" + struct.pack("<II", 32, 32 + len(mods)) + struct.pack("<I", 2) + struct.pack("<I", 7) + b"\xAA" * 8 + b"\x00" * 4
    mhit = mhit_hdr + mods
    mhlt = _chunk(b"mhlt", b"", 1, mhit, hlen=92)
    mhsd1 = b"mhsd" + struct.pack("<II", 96, 96 + len(mhlt)) + struct.pack("<I", 1) + b"\x00" * 80 + mhlt
    mhsd_blob = b"mhsd" + struct.pack("<II", 96, 96 + 8) + struct.pack("<I", 9) + b"\x00" * 80 + b"\x01\x02\x03\x04\x05\x06\x07\x08"
    kids = mhsd1 + mhsd_blob
    return b"mhbd" + struct.pack("<II", 244, 244 + len(kids)) + struct.pack("<II", 1, 0x73) + struct.pack("<I", 2) + b"\x00" * 220 + kids


def test_unmodified_tree_serialises_to_identical_bytes():
    data = _synthetic_db()
    rep = roundtrip_report(data)
    assert rep["identical"] and rep["problems"] == []
    assert rep["chunk_counts"]["mhit"] == 1 and rep["chunk_counts"]["mhod"] == 2


def test_adding_a_child_updates_lengths_and_keeps_old_data():
    data = _synthetic_db()
    root = parse_tree(data)
    mhlt = root.find(b"mhlt")[0]
    mhlt.children.append(mhlt.children[0])  # duplicate a track chunk just to grow the list
    out = serialize_tree(root)
    assert len(out) > len(data)
    assert struct.unpack_from("<I", out, 8)[0] == len(out)  # mhbd total length recomputed
    again = parse_tree(out)
    assert len(again.find(b"mhit")) == 2
    assert b"\xAA" * 8 in out  # unknown header bytes survive


def test_unknown_blob_section_is_preserved():
    data = _synthetic_db()
    assert serialize_tree(parse_tree(data)) == data


def test_damaged_files_are_rejected_not_guessed():
    data = _synthetic_db()
    with pytest.raises(DBTreeError):
        parse_tree(data[:-5])
    with pytest.raises(DBTreeError):
        parse_tree(b"XXXX" + data[4:])


def test_count_mismatch_is_reported():
    root = parse_tree(_synthetic_db())
    mhit = root.find(b"mhit")[0]
    struct.pack_into("<I", mhit.header, 12, 5)
    assert validate_tree(root)
