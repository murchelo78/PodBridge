"""Videos for the Apple firmware: format choice, conversion, copy and database entry."""

import subprocess
from pathlib import Path

import pytest

from podbridge.apple_firmware.itunesdb import parse_itunesdb
from podbridge.core.tasks import CancelToken
from podbridge.database.db import Database
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.audio_engine import ffmpeg
from podbridge.video_engine import apple_video as av

SAMPLE = Path(__file__).parent / "data" / "itunesdb_5g_sample.bin"
needs_ffmpeg = pytest.mark.skipif(ffmpeg.find_tool("ffmpeg") is None, reason="FFmpeg required")


@pytest.mark.parametrize("w,h,expected", [(1920, 1080, (320, 176)), (640, 360, (320, 176)), (640, 480, (320, 240)),
                                          (320, 240, (320, 240)), (160, 120, (160, 128)), (1080, 1920, (128, 240)),
                                          (None, None, (320, 240))])
def test_target_size_fits_the_screen_in_multiples_of_16(w, h, expected):
    assert av.target_size(w, h) == expected


def test_ffmpeg_args_follow_the_iPod_limits():
    from podbridge.video_engine.rockbox_video import VideoInfo
    args = av.ffmpeg_args("ffmpeg", Path("in.mp4"), Path("out.m4v"), VideoInfo(10, 1920, 1080, 30, True), "high")
    joined = " ".join(args)
    assert "-profile:v baseline" in joined and "-level 1.3" in joined and "-refs 1" in joined and "-bf 0" in joined
    assert "scale=320:176" in joined and "pad" not in joined and "-movflags +faststart" in joined
    assert int(args[args.index("-b:v") + 1].rstrip("k")) <= 768 - 64


@needs_ffmpeg
def test_video_is_converted_copied_and_listed_as_a_movie(tmp_path):
    from podbridge.apple_firmware.dbtree import parse_tree
    root = create_simulated_ipod(tmp_path / "ipod")
    (root / "iPod_Control" / "iTunes" / "iTunesDB").write_bytes(SAMPLE.read_bytes())
    (root / "iPod_Control" / "Music").mkdir(parents=True, exist_ok=True)
    device = identify_device(root, simulated=True)
    src = tmp_path / "Holiday_clip.mp4"
    subprocess.run([ffmpeg.find_tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-c:a", "aac",
                    str(src)], check=True)
    before = len(parse_itunesdb(SAMPLE.read_bytes()).tracks)
    db = Database(tmp_path / "lib.sqlite")
    rep = av.send_videos_apple([src], device, db, CancelToken(), "medium", tmp_path / "bk", work_dir=tmp_path / "w")
    assert (rep.added, rep.failed, rep.db_error) == (1, [], None)
    live = (root / "iPod_Control/iTunes/iTunesDB").read_bytes()
    tracks = parse_itunesdb(live).tracks
    assert len(tracks) == before + 1
    t = tracks[-1]
    f = t.file_path(root)
    assert t.title == "Holiday clip" and f is not None and f.suffix == ".m4v" and f.stat().st_size == t.size
    assert t.length_ms == pytest.approx(2000, abs=150)
    mhit = parse_tree(live).find(b"mhit")[-1].header
    assert bytes(mhit[0x18:0x1C]) == b" V4M" and int.from_bytes(mhit[0xD0:0xD4], "little") == 2
    assert av.verify_output(f)
    again = av.send_videos_apple([src], device, db, CancelToken(), "medium", tmp_path / "bk", work_dir=tmp_path / "w2")
    assert (again.added, again.already_present) == (0, 1)


@needs_ffmpeg
def test_a_database_that_cannot_be_written_changes_nothing(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod")
    live = root / "iPod_Control" / "iTunes" / "iTunesDB"
    live.write_bytes(b"not a database")
    device = identify_device(root, simulated=True)
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    rep = av.send_videos_apple([src], device, Database(tmp_path / "l.sqlite"), CancelToken(), "low", tmp_path / "bk")
    assert rep.added == 0 and rep.db_error and live.read_bytes() == b"not a database"
    assert not list((root / "iPod_Control" / "Music").rglob("*.m4v"))
