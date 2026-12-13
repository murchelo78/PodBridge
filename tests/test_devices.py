from pathlib import Path

from podbridge.device_manager.destinations import Destination, resolve_destination
from podbridge.device_manager.identify import identify_device, parse_key_values
from podbridge.device_manager.manager import DeviceManager
from podbridge.device_manager.providers import SimulatedProvider, create_simulated_ipod


def test_identify_video_5_5g_with_rockbox(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod", model_number="xA450", rockbox_version="3.15")
    info = identify_device(root, simulated=True)
    assert info is not None and info.simulated
    assert info.profile.key == "ipod_video_5_5g"
    assert info.profile.rockbox_target == "ipodvideo"
    assert info.color == "black" and info.nominal_capacity_gb == 80
    assert info.serial == "SIM000000001"
    assert info.uid_is_strong and info.uid.startswith("guid:")
    assert info.rockbox.installed and info.rockbox.version == "3.15"
    assert info.rockbox.running is None  # cannot be determined from the filesystem
    assert info.apple.itunesdb_present
    assert info.capacity_bytes == 80 * 10**9 and info.free_bytes == 68 * 10**9


def test_unknown_model_is_not_guessed(tmp_path):
    root = create_simulated_ipod(tmp_path / "ipod", model_number="xZ999")
    info = identify_device(root, simulated=True)
    assert info.profile is None and info.color is None and info.nominal_capacity_gb is None
    assert info.model_number == "xZ999"


def test_weak_uid_when_no_serial(tmp_path):
    root = tmp_path / "ipod"
    (root / "iPod_Control").mkdir(parents=True)
    info = identify_device(root)
    # no serial number: a weak id (on Windows it is derived from the volume serial: "vol:...")
    assert info is not None and not info.uid_is_strong and info.uid.startswith(("weak:", "vol:"))
    assert info.serial is None and info.model_number is None


def test_not_an_ipod(tmp_path):
    (tmp_path / "docs").mkdir()
    assert identify_device(tmp_path) is None


def test_bare_rockbox_folder_is_not_an_install(tmp_path):
    (tmp_path / ".rockbox" / "themes").mkdir(parents=True)
    assert identify_device(tmp_path) is None


def test_rockbox_only_device(tmp_path):
    rb = tmp_path / ".rockbox"
    rb.mkdir()
    (rb / "rockbox-info.txt").write_text("Version: 3.15\nTarget: ipod6g\n")
    info = identify_device(tmp_path)
    assert info.rockbox.installed and not info.apple.ipod_control_present
    res = resolve_destination(info)
    assert res.destination is Destination.ROCKBOX and not res.needs_dialog


def test_destination_logic(tmp_path):
    both = identify_device(create_simulated_ipod(tmp_path / "a", rockbox_version="3.15"), simulated=True)
    apple_only = identify_device(create_simulated_ipod(tmp_path / "b"), simulated=True)
    assert resolve_destination(both).needs_dialog
    assert resolve_destination(both, Destination.BOTH).destination is Destination.BOTH
    assert resolve_destination(apple_only).destination is Destination.APPLE
    # a remembered choice the device cannot satisfy must not be honoured
    assert resolve_destination(apple_only, Destination.ROCKBOX).destination is Destination.APPLE


def test_manager_diff(tmp_path):
    a = create_simulated_ipod(tmp_path / "a", guid="0xAAAA")
    b = create_simulated_ipod(tmp_path / "b", guid="0xBBBB")
    provider = SimulatedProvider([a])
    mgr = DeviceManager([provider])
    events = []
    mgr.subscribe(events.append)
    assert len(mgr.refresh().connected) == 1
    assert not mgr.refresh()  # unchanged
    provider.roots.append(b)
    assert len(mgr.refresh().connected) == 1 and len(mgr.devices()) == 2
    provider.roots.remove(a)
    changes = mgr.refresh()
    assert len(changes.disconnected) == 1 and len(mgr.devices()) == 1
    assert len(events) == 3


def test_parse_key_values():
    kv = parse_key_values("ModelNumStr: xA002\nbad line\nvisibleBuildID: 0x01: x\n")
    assert kv["ModelNumStr"] == "xA002" and kv["visibleBuildID"] == "0x01: x"
