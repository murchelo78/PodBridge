import io
import json

import pytest
from PIL import Image

from podbridge.artwork import smart
from podbridge.core.tasks import CancelToken
from podbridge.device_manager.identify import identify_device
from podbridge.device_manager.library import scan_device_library
from podbridge.device_manager.providers import create_simulated_ipod
from podbridge.metadata.musicbrainz import MusicBrainz


def _jpeg(color=(200, 30, 30), size=(600, 400)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG", progressive=True)
    return b.getvalue()


@pytest.fixture
def rig(tmp_path, make_audio):
    from mutagen.id3 import APIC, ID3
    root = create_simulated_ipod(tmp_path / "ipod", rockbox_version="3.15")
    base = root / "Rockbox Music"
    for art, alb in (("A", "HasCover"), ("B", "InTags"), ("C", "Nothing")):
        make_audio(base / art / alb / "01 - x.mp3", "mp3", {"title": "x", "artist": art, "album": alb, "track": "1"})
    (base / "A" / "HasCover" / "cover.jpg").write_bytes(_jpeg())
    tags = ID3(base / "B" / "InTags" / "01 - x.mp3")
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=_jpeg((10, 200, 10))))
    tags.save()
    return identify_device(root, simulated=True)


def test_missing_tags_online_and_save(rig):
    dev = rig
    needs = smart.find_missing(dev, scan_device_library(dev))
    assert [n.album for n in needs] == ["InTags", "Nothing"]  # the folder with cover.jpg is skipped

    def opener(req):
        url = req.full_url
        body = json.dumps({"releases": [{"id": "r1", "score": 100, "status": "Official",
                                         "release-group": {"primary-type": "Album"}, "date": "1999"}]}) if "/release?" in url else _jpeg((0, 0, 200))
        return io.BytesIO(body.encode() if isinstance(body, str) else body)

    mb = MusicBrainz(opener=opener, min_interval=0, sleep=lambda s: None)
    smart.find_covers(dev, needs, CancelToken(), True, mb)
    assert [n.source for n in needs] == ["tags", "online"]
    assert all(n.data and Image.open(io.BytesIO(n.data)).size == (300, 300) for n in needs)
    # offline: only the embedded one is found
    again = smart.find_missing(dev, scan_device_library(dev))
    smart.find_covers(dev, again, CancelToken(), False)
    assert [bool(n.data) for n in again] == [True, False]
    saved, errors = smart.save_covers(dev, needs)
    assert saved == 2 and not errors
    out = dev.mount_point / "Rockbox Music" / "B" / "InTags" / "cover.jpg"
    assert Image.open(out).size == (300, 300) and not list(dev.mount_point.rglob("*.part"))
    assert smart.find_missing(dev, scan_device_library(dev)) == []
    with pytest.raises(FileExistsError):
        smart.write_cover(dev, "Rockbox Music/B/InTags", b"x")  # never overwrites
    with pytest.raises(ValueError):
        smart.write_cover(dev, "../..", b"x")  # cannot leave the device
