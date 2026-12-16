"""Playlists in the iTunesDB tree (on a copy of a real Video 5G database)."""

from pathlib import Path

import pytest

from podbridge.apple_firmware import dbplaylist as pl
from podbridge.apple_firmware.dbremove import remove_tracks
from podbridge.apple_firmware.dbtree import parse_tree, serialize_tree, validate_tree
from podbridge.apple_firmware.itunesdb import parse_itunesdb

SAMPLE = Path(__file__).parent / "data" / "itunesdb_5g_sample.bin"


def _tree():
    return parse_tree(SAMPLE.read_bytes())


def _ids(root):
    return [t.id for t in parse_itunesdb(serialize_tree(root)).tracks]


def _roundtrip(root):
    assert validate_tree(root) == []
    return parse_tree(serialize_tree(root))


def test_lists_the_existing_playlists_and_marks_the_ordinary_ones():
    infos = pl.list_playlists(_tree())
    assert len(infos) == 3 and [i.editable for i in infos] == [False, False, False]  # built-in lists
    assert [len(i.track_ids) for i in infos] == [8, 1, 1]


def test_create_playlist_in_both_lists_keeps_everything_else():
    root = _tree()
    before = pl.list_playlists(root)
    ids = _ids(root)
    pid = pl.create_playlist(root, "  My   mix ", [ids[3], ids[1], ids[3]])
    root = _roundtrip(root)
    after = pl.list_playlists(root)
    assert [i for i in after if i.pid != pid] == before
    new = next(i for i in after if i.pid == pid)
    assert new.name == "My mix" and new.track_ids == [ids[3], ids[1], ids[3]] and new.editable
    assert len(parse_itunesdb(serialize_tree(root)).tracks) == len(ids)
    # the same playlist is in the second list too, with unique item ids
    for section in pl.SECTIONS:
        items = [pl._u32(c, 0x14) for p in pl._find_list(root, section).children for c in p.children if c.tag == b"mhip"]
        assert len(items) == len(set(items))
    assert sum(1 for p in root.find(b"mhyp") if pl._pid(p) == pid) == 2


def test_rename_set_tracks_and_delete():
    root = _tree()
    ids = _ids(root)
    pid = pl.create_playlist(root, "A", [ids[0], ids[1]])
    pl.rename_playlist(root, pid, "B")
    pl.set_playlist_tracks(root, pid, [ids[1], ids[2], ids[0]])
    root = _roundtrip(root)
    cur = next(i for i in pl.list_playlists(root) if i.pid == pid)
    assert (cur.name, cur.track_ids) == ("B", [ids[1], ids[2], ids[0]])
    pl.delete_playlist(root, pid)
    root = _roundtrip(root)
    assert all(i.pid != pid for i in pl.list_playlists(root))
    assert sum(1 for p in root.find(b"mhyp") if pl._pid(p) == pid) == 0


def test_refuses_bad_input_and_special_playlists():
    root = _tree()
    ids = _ids(root)
    with pytest.raises(pl.DBPlaylistError):
        pl.create_playlist(root, "x", [])
    with pytest.raises(pl.DBPlaylistError):
        pl.create_playlist(root, "   ", [ids[0]])
    with pytest.raises(pl.DBPlaylistError):
        pl.create_playlist(root, "x", [999999])
    special = pl.list_playlists(root)[0]
    for call in (lambda: pl.delete_playlist(root, special.pid), lambda: pl.rename_playlist(root, special.pid, "n"),
                 lambda: pl.set_playlist_tracks(root, special.pid, [ids[0]])):
        with pytest.raises(pl.DBPlaylistError):
            call()
    with pytest.raises(pl.DBPlaylistError):
        pl.delete_playlist(root, "00" * 8)


def test_removing_a_track_removes_it_from_new_playlists():
    root = _tree()
    ids = _ids(root)
    pid = pl.create_playlist(root, "Gone", [ids[0], ids[5], ids[6]])
    remove_tracks(root, [ids[5]])
    root = _roundtrip(root)
    cur = next(i for i in pl.list_playlists(root) if i.pid == pid)
    assert cur.track_ids == [ids[0], ids[6]]


def test_edit_playlists_on_a_simulated_ipod_backs_up_and_rolls_back(tmp_path, monkeypatch):
    from podbridge.device_manager.identify import identify_device
    from podbridge.device_manager.providers import create_simulated_ipod
    from podbridge.transfer_queue import apple

    ipod = create_simulated_ipod(tmp_path / "ipod")
    live = ipod / "iPod_Control" / "iTunes" / "iTunesDB"
    live.write_bytes(SAMPLE.read_bytes())
    device = identify_device(ipod, simulated=True)
    ids = _ids(_tree())
    snap = apple.edit_playlists(device, lambda r: pl.create_playlist(r, "Road", [ids[0], ids[2]]),
                                tmp_path / "bk")
    assert (snap / "iPod_Control/iTunes/iTunesDB").read_bytes() == SAMPLE.read_bytes()
    assert [i.name for i in apple.read_playlists(device)][-1] == "Road"
    saved = live.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(apple, "_swap", boom)
    with pytest.raises(OSError):
        apple.edit_playlists(device, lambda r: pl.delete_playlist(r, apple.read_playlists(device)[-1].pid),
                             tmp_path / "bk")
    assert live.read_bytes() == saved
    with pytest.raises(pl.DBPlaylistError):
        apple.edit_playlists(device, lambda r: pl.create_playlist(r, "", [ids[0]]), tmp_path / "bk")
    assert live.read_bytes() == saved
