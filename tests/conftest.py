from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("PODBRIDGE_HOME", str(tmp_path / "home"))


@pytest.fixture(autouse=True)
def not_elevated(monkeypatch):
    """CI runners run as administrator; keep the 'drag and drop blocked' notice out of UI tests."""
    monkeypatch.setattr("podbridge.ui.main_window._running_elevated", lambda: False)


def _make_audio(path: Path, fmt: str, tags: dict[str, str], seconds: float = 0.5) -> Path:
    """Generate a tiny real audio file with FFmpeg (tests are skipped if FFmpeg is absent)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
           f"sine=frequency=440:duration={seconds}"]
    for k, v in tags.items():
        cmd += ["-metadata", f"{k}={v}"]
    if fmt == "m4a-alac":
        cmd += ["-c:a", "alac"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def make_audio():
    return _make_audio
