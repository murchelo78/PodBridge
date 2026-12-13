import time

import pytest

from podbridge.backup import device_backup as db
from podbridge.diagnostics.checks import run_checks
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.library import scan_device_library
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.rockbox.info import read_overview


@pytest.fixture
def rig(tmp_path, make_audio):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    make_audio(root / "Rockbox Music" / "A" / "B" / "01 - x.mp3", "mp3", {"title": "x", "artist": "A", "album": "B"})
    (root / "Playlists").mkdir(exist_ok=True)
    (root / "Playlists" / "p.m3u8").write_text("/Rockbox Music/A/B/01 - x.mp3\n/Rockbox Music/gone.mp3\n", encoding="utf-8")
    (root / ".rockbox" / "config.cfg").write_text("volume: -20\nwps: /.rockbox/wps/x.wps\n", encoding="utf-8")
    return identify_device(root, simulated=True), root, tmp_path / "bak"


def test_snapshot_list_restore_and_safety_copy(rig):
    dev, root, bak = rig
    snap = db.backup_device_metadata(dev, bak, force=True)
    assert snap is not None
    names = [f for f, _ in db.list_snapshots(dev, bak)[0].files]
    assert ".rockbox/config.cfg" in names and "Playlists/p.m3u8" in names
    (root / ".rockbox" / "config.cfg").write_text("volume: 0\n", encoding="utf-8")
    time.sleep(1.1)  # distinct snapshot folder names
    shot = db.list_snapshots(dev, bak)[0]
    done, errors, safety = db.restore_files(dev, shot, [".rockbox/config.cfg", "../evil.txt"], bak)
    assert done == 1 and len(errors) == 1 and safety is not None
    assert "volume: -20" in (root / ".rockbox" / "config.cfg").read_text(encoding="utf-8")
    assert "volume: 0" in (safety / ".rockbox" / "config.cfg").read_text(encoding="utf-8")  # undo copy
    assert not list(root.rglob("*.part"))
    db.delete_snapshot(shot, bak)
    assert not shot.path.exists()


def test_diagnostics_findings(rig):
    dev, root, _ = rig
    (root / "Rockbox Music" / "empty.mp3").write_bytes(b"")
    (root / "Rockbox Music" / "left.mp3.part").write_bytes(b"x")
    found = {f.code: f for f in run_checks(dev, scan_device_library(dev))}
    assert found["empty_files"].severity == "error"
    assert found["leftover_parts"].severity == "warn"
    assert found["playlists_broken"].params["count"] == 1
    assert "replaygain_off" in found and "no_covers" in found
    assert "not_scanned" in {f.code for f in run_checks(dev, None)}


def test_rockbox_overview(rig):
    dev, root, _ = rig
    (root / ".rockbox" / "themes").mkdir(exist_ok=True)
    (root / ".rockbox" / "themes" / "nice.cfg").write_text("x", encoding="utf-8")
    ov = read_overview(dev)
    assert ov.installed and ov.themes == ["nice"] and ov.config["volume"] == "-20" and ov.config_lines == 2
