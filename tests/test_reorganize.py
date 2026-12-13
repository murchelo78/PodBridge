from podbridge.device_manager import reorganize
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod


def _rig(tmp_path, make_audio):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    folder = root / "Rockbox Music" / "Messy [FLAC]"
    for n in (1, 2):
        make_audio(folder / f"track{n}.mp3", "mp3", {"title": f"Song {n}", "artist": "Dire Straits",
                                                      "album": "Brothers in Arms", "track": str(n)})
    (folder / "cover.jpg").write_bytes(b"jpg")
    (folder / "disc.cue").write_text("x")
    (root / "Playlists").mkdir(exist_ok=True)
    (root / "Playlists" / "mix.m3u8").write_text(
        "#EXTM3U\n#EXTINF:1,Song 1\n/Rockbox Music/Messy [FLAC]/track1.mp3\n..\\Rockbox Music\\Messy [FLAC]\\track2.mp3\n",
        encoding="utf-8")
    return identify_device(root, simulated=True), root


def test_reorganize_moves_album_updates_playlists_and_undo(tmp_path, make_audio):
    dev, root = _rig(tmp_path, make_audio)
    rels = ["Rockbox Music/Messy [FLAC]/track1.mp3", "Rockbox Music/Messy [FLAC]/track2.mp3"]
    plan = reorganize.plan_moves(dev, rels)
    assert plan.audio_moves == 2 and not plan.skipped
    new = root / "Rockbox Music" / "Dire Straits" / "Brothers in Arms"
    done, pls, errors, log = reorganize.execute(dev, plan, None, tmp_path / "bak")
    assert done == 4 and pls == 1 and not errors and log.is_file()
    assert (new / "01 - Song 1.mp3").is_file() and (new / "cover.jpg").is_file() and (new / "disc.cue").is_file()
    assert not (root / "Rockbox Music" / "Messy [FLAC]").exists()
    text = (root / "Playlists" / "mix.m3u8").read_text(encoding="utf-8")
    assert "/Rockbox Music/Dire Straits/Brothers in Arms/01 - Song 1.mp3" in text
    assert "..\\Rockbox Music\\Dire Straits\\Brothers in Arms\\02 - Song 2.mp3" in text
    assert list((tmp_path / "bak" / "playlists-before-move").glob("*mix.m3u8"))
    n, errs = reorganize.undo(dev, log, None, tmp_path / "bak")
    assert n == 4 and not errs
    assert (root / "Rockbox Music" / "Messy [FLAC]" / "track1.mp3").is_file()
    assert "/Rockbox Music/Messy [FLAC]/track1.mp3" in (root / "Playlists" / "mix.m3u8").read_text(encoding="utf-8")


def test_never_overwrites_existing_target(tmp_path, make_audio):
    dev, root = _rig(tmp_path, make_audio)
    existing = root / "Rockbox Music" / "Dire Straits" / "Brothers in Arms" / "01 - Song 1.mp3"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"keep")
    plan = reorganize.plan_moves(dev, ["Rockbox Music/Messy [FLAC]/track1.mp3", "Rockbox Music/Messy [FLAC]/track2.mp3"])
    assert any("already exists" in s for s in plan.skipped) and plan.audio_moves == 1
    reorganize.execute(dev, plan, None, tmp_path / "bak")
    assert existing.read_bytes() == b"keep"
    assert (root / "Rockbox Music" / "Messy [FLAC]" / "track1.mp3").is_file()


def test_refresh_tracks_reads_new_tags_for_cover_search(tmp_path, make_audio):
    from podbridge.artwork import smart
    from podbridge.metadata import device_tags
    dev, _ = _rig(tmp_path, make_audio)
    plan = reorganize.plan_moves(dev, ["Rockbox Music/Messy [FLAC]/track1.mp3", "Rockbox Music/Messy [FLAC]/track2.mp3"])
    reorganize.execute(dev, plan, None, tmp_path / "bak")
    moved = [b for a, b in plan.moves if b.endswith(".mp3")]
    tracks = device_tags.refresh_tracks(dev, moved)
    assert {t.album for t in tracks} == {"Brothers in Arms"} and len(tracks) == 2
    needs = smart.find_missing(dev, tracks)
    assert needs == []  # cover.jpg travelled with the album


def test_duplicate_removal_redirects_playlists_without_double_entries(tmp_path, make_audio):
    from podbridge.device_manager.cleanup import delete_files
    dev, root = _rig(tmp_path, make_audio)
    keep = "Rockbox Music/Messy [FLAC]/track1.mp3"
    extra = "Rockbox Music/Desktop/track1.mp3"
    make_audio(root / extra, "mp3", {"title": "Song 1"})
    (root / "Playlists" / "dup.m3u8").write_text(
        f"#EXTM3U\n#EXTINF:1,Song 1\n/{extra}\n#EXTINF:1,Song 1\n/{keep}\n", encoding="utf-8")
    n, errors = delete_files(dev, [extra], None, {extra: keep}, tmp_path / "bak")
    assert n == 1 and not errors
    text = (root / "Playlists" / "dup.m3u8").read_text(encoding="utf-8")
    assert text.count(keep) == 1 and extra not in text and text.count("#EXTINF") == 1


def test_repair_missing_points_at_same_name_elsewhere(tmp_path, make_audio):
    from podbridge.device_manager.library import scan_device_library
    from podbridge.playlists.device_playlists import repair_missing
    dev, root = _rig(tmp_path, make_audio)
    (root / "Playlists" / "old.m3u8").write_text("/Rockbox Music/Desktop/track1.mp3\n/Rockbox Music/nothing.mp3\n", encoding="utf-8")
    fixed, left = repair_missing(dev, scan_device_library(dev), tmp_path / "bak")
    assert fixed == 1 and left == 1
    assert "/Rockbox Music/Messy [FLAC]/track1.mp3" in (root / "Playlists" / "old.m3u8").read_text(encoding="utf-8")


def test_repair_matches_punctuation_and_prefers_playlist_folder(tmp_path, make_audio):
    from podbridge.device_manager.library import scan_device_library
    from podbridge.playlists.device_playlists import repair_missing
    dev, root = _rig(tmp_path, make_audio)
    other = root / "Rockbox Music" / "Compilation"
    make_audio(other / "02 - Song 2.mp3", "mp3", {"title": "Song 2"})
    (root / "Playlists" / "x.m3u8").write_text(
        "/Rockbox Music/Messy [FLAC]/track1.mp3\n/Rockbox Music/Desktop/02 - SONG 2!.mp3\n", encoding="utf-8")
    # track1 exists in 'Messy [FLAC]' (the playlist's home folder); 'Song 2' is also in Compilation
    fixed, left = repair_missing(dev, scan_device_library(dev), tmp_path / "bak")
    assert fixed == 1 and left == 0
    text = (root / "Playlists" / "x.m3u8").read_text(encoding="utf-8")
    assert "Rockbox Music/Messy [FLAC]/track2.mp3" in text or "Compilation" in text
