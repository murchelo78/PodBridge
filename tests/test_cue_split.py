import shutil
import subprocess

import pytest

from podbridge.core.tasks import CancelToken
from podbridge.device_manager import cue_split
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.providers import create_simulated_ipod

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")


def _image_album(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    folder = root / "Rockbox Music" / "Band - Live"
    folder.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=9",
                    "-c:a", "flac", str(folder / "Band - Live.flac")], check=True)
    (folder / "Band - Live.cue").write_text(
        'PERFORMER "Band"\nTITLE "Live"\nREM DATE 2001\nFILE "Band - Live.flac" WAVE\n'
        '  TRACK 01 AUDIO\n    TITLE "One"\n    INDEX 01 00:00:00\n'
        '  TRACK 02 AUDIO\n    TITLE "Two"\n    INDEX 01 00:03:00\n'
        '  TRACK 03 AUDIO\n    TITLE "Three"\n    INDEX 01 00:06:00\n', encoding="utf-8")
    return identify_device(root, simulated=True), root


def test_find_split_and_remove_original(tmp_path):
    dev, root = _image_album(tmp_path)
    images = cue_split.find_images(dev)
    assert len(images) == 1 and images[0].title == "Band - Live"
    result = cue_split.split_image(dev, images[0], CancelToken(), work_dir=tmp_path)
    folder = root / "Rockbox Music" / "Band - Live"
    assert sorted(p.name for p in folder.glob("0*.flac")) == ["01 - One.flac", "02 - Two.flac", "03 - Three.flac"]
    import mutagen
    first = mutagen.File(folder / "01 - One.flac", easy=True)
    assert first["title"] == ["One"] and first["album"] == ["Live"] and first["artist"] == ["Band"]
    assert (folder / "Band - Live.flac").is_file()  # original untouched until asked
    assert cue_split.find_images(dev) == []  # now it has several audio files: no longer an image album
    assert cue_split.remove_original(dev, result, None) == []
    assert not (folder / "Band - Live.flac").exists() and not (folder / "Band - Live.cue").exists()
    assert len(list(folder.glob("*.flac"))) == 3


def test_split_refuses_to_overwrite_and_rolls_back(tmp_path):
    dev, root = _image_album(tmp_path)
    folder = root / "Rockbox Music" / "Band - Live"
    (folder / "02 - Two.flac").write_bytes(b"keep")
    image = cue_split.find_images(dev)
    assert image == []  # two audio files now: not offered
    (folder / "02 - Two.flac").unlink()
    img = cue_split.find_images(dev)[0]
    (folder / "03 - three.flac").write_bytes(b"x")  # case-insensitive clash with the 3rd track
    with pytest.raises(FileExistsError):
        cue_split.split_image(dev, img, CancelToken(), work_dir=tmp_path)
    assert not (folder / "01 - One.flac").exists() and (folder / "03 - three.flac").read_bytes() == b"x"

