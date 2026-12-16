"""Tests for adding a track to an iTunesDB tree. They use tests/data/itunesdb_5g_sample.bin, a database written by
iTunes for an iPod Video 5G with every name replaced by a placeholder (set PODBRIDGE_TEST_ITUNESDB to try another)."""

import dataclasses
import os
from pathlib import Path

import pytest

from podbridge.apple_firmware.dbadd import DBAddError, NewTrack, add_track
from podbridge.apple_firmware.dbtree import parse_tree, roundtrip_report, serialize_tree, validate_tree
from podbridge.apple_firmware.itunesdb import parse_itunesdb

_SRC = os.environ.get("PODBRIDGE_TEST_ITUNESDB") or str(Path(__file__).parent / "data" / "itunesdb_5g_sample.bin")
real = pytest.mark.skipif(not Path(_SRC).is_file(), reason="sample iTunesDB missing")


def _new() -> NewTrack:
    return NewTrack(title="Test Song", artist="Test Artist", album="Test Album",
                    location=":iPod_Control:Music:F05:TEST.m4a", size=1_000_000, length_ms=60_000,
                    bitrate_kbps=700, sample_count=60 * 44100, track_no=1, track_total=1, year=2020)


@real
def test_added_track_is_readable_and_old_tracks_are_untouched():
    data = Path(_SRC).read_bytes()
    before = parse_itunesdb(data)
    root = parse_tree(data)
    tid = add_track(root, _new(), now=1_800_000_000)
    out = serialize_tree(root)
    assert validate_tree(root) == [] and roundtrip_report(out)["identical"]
    after = parse_itunesdb(out)
    assert len(after.tracks) == len(before.tracks) + 1
    old = {t.id: dataclasses.asdict(t) for t in before.tracks}
    for t in after.tracks:
        if t.id != tid:
            assert dataclasses.asdict(t) == old[t.id]
    new = next(t for t in after.tracks if t.id == tid)
    assert (new.title, new.artist, new.album, new.size, new.length_ms) == ("Test Song", "Test Artist", "Test Album", 1_000_000, 60_000)
    assert new.play_count == 0 and new.rating == 0
    master = next(p for p in after.playlists if p.is_master)
    assert master.track_ids[-1] == tid
    others_before = [len(p.track_ids) for p in before.playlists if not p.is_master]
    assert [len(p.track_ids) for p in after.playlists if not p.is_master] == others_before


@real
def test_ids_are_unique_after_adding_two_tracks():
    root = parse_tree(Path(_SRC).read_bytes())
    a = add_track(root, _new())
    second = _new()
    second.title = "Another"
    b = add_track(root, second)
    assert a != b
    ids = [int.from_bytes(m.header[0x10:0x14], "little") for m in root.find(b"mhit")]
    assert len(ids) == len(set(ids))


def test_signed_or_unknown_version_databases_are_refused():
    from podbridge.apple_firmware.dbtree import Chunk
    root = Chunk(b"mhbd", bytearray(b"mhbd" + (244).to_bytes(4, "little") + bytes(236)))
    root.header[16:20] = (0x30).to_bytes(4, "little")
    with pytest.raises(DBAddError):
        add_track(root, _new())
