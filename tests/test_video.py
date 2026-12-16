import subprocess
from pathlib import Path

import pytest

from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.library import scan_device_library
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.video_engine import rockbox_video as rv


@pytest.fixture
def rig(tmp_path):
    exe = ffmpeg.find_tool("ffmpeg")
    if not exe or not ffmpeg.find_tool("ffprobe"):
        pytest.skip("ffmpeg/ffprobe not available")
    src = tmp_path / "My Film (2020).mp4"
    subprocess.run([exe, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest", str(src)], check=True)
    ipod = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15", capacity_bytes=10**9, used_bytes=0)
    return src, identify_device(ipod, simulated=True), Database(tmp_path / "db.sqlite"), tmp_path


def test_send_converts_verifies_and_skips_repeat(rig):
    src, dev, db, tmp = rig
    before = src.read_bytes()
    seen = []
    rep = rv.send_videos([src], dev, db, CancelToken(), "medium", lambda f, t: seen.append(f))
    assert rep.copied == 1 and not rep.failed and rep.dests == ["Videos/My Film (2020).mpg"]
    out = dev.mount_point / rep.dests[0]
    info = rv.probe(out)
    assert (info.width, info.height, info.has_audio) == (320, 240, True)
    codecs = subprocess.run([ffmpeg.find_tool("ffprobe"), "-v", "error", "-show_entries", "stream=codec_name",
                             "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.replace(",", " ").split()
    assert "mpeg1video" in codecs and "mp2" in codecs
    assert src.read_bytes() == before and seen and seen[-1] == 1.0
    assert not list(dev.mount_point.rglob("*.part"))
    rep2 = rv.send_videos([src], dev, db, CancelToken(), "medium")
    assert rep2.copied == 0 and rep2.already_present == 1
    assert [v.rel for v in rv.list_device_videos(dev)] == rep.dests
    assert scan_device_library(dev) == []  # videos are not shown as music


def test_delete_only_inside_videos(rig):
    src, dev, db, _ = rig
    rep = rv.send_videos([src], dev, db, CancelToken(), "low")
    keep = dev.mount_point / "Rockbox Music" / "a.mpg"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_bytes(b"x")
    n, errs = rv.delete_device_videos(dev, [rep.dests[0], "Rockbox Music/a.mpg", "../x.mpg"], db)
    assert n == 1 and len(errs) == 2 and keep.exists() and rv.list_device_videos(dev) == []


def test_bad_file_is_reported_not_fatal(rig):
    src, dev, db, tmp = rig
    bad = tmp / "broken.mkv"
    bad.write_bytes(b"not a video")
    rep = rv.send_videos([bad, src], dev, db, CancelToken(), "medium")
    assert rep.copied == 1 and len(rep.failed) == 1
