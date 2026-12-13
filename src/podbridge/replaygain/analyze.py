"""Loudness measurement with FFmpeg's ebur128 filter and ReplayGain 2.0 tag values.

ReplayGain 2.0 reference level is -18 LUFS: gain = -18 - integrated loudness. Peak is the true peak
as a linear ratio. Album values come from measuring the tracks concatenated.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from podbridge.audio_engine import ffmpeg
from podbridge.core.tasks import CancelToken

REFERENCE_LUFS = -18.0


@dataclass(frozen=True)
class Loudness:
    lufs: float
    true_peak_db: float  # dBTP (relative to full scale)

    @property
    def gain_db(self) -> float:
        return REFERENCE_LUFS - self.lufs

    @property
    def peak_linear(self) -> float:
        return 10 ** (self.true_peak_db / 20)


def parse_ebur128(stderr: str) -> Loudness:
    """Read the final Summary block (the per-frame lines before it are ignored)."""
    block = stderr[stderr.rfind("Summary:"):] if "Summary:" in stderr else ""
    i = re.search(r"\bI:\s+(-?\d+(?:\.\d+)?|-inf)\s+LUFS", block)
    p = re.search(r"Peak:\s+(-?\d+(?:\.\d+)?|-inf)\s+dBFS", block)
    if not i or not p:
        raise ffmpeg.FFmpegError("could not read loudness from FFmpeg output")
    lufs = float(i.group(1))
    peak = float(p.group(1))
    if math.isinf(lufs) or math.isinf(peak):
        raise ffmpeg.FFmpegError("file is silent")
    return Loudness(lufs, peak)


def analyze_track(path: Path, cancel: CancelToken | None = None) -> Loudness:
    tool = ffmpeg.require()
    _out, err = ffmpeg.run(
        [tool, "-nostdin", "-hide_banner", "-nostats", "-i", path, "-map", "0:a:0",
         "-af", "ebur128=peak=true", "-f", "null", "-"], cancel, with_stderr=True)
    return parse_ebur128(err)


def combine_album(parts: list[tuple[Loudness, float]]) -> Loudness:
    """Album loudness estimated from track results: energy mean weighted by duration (seconds).

    Close to a true album measurement (which gates the concatenated audio) but needs no second pass.
    """
    total = sum(d for _l, d in parts) or float(len(parts))
    energy = sum((d or 1.0) * 10 ** (l.lufs / 10) for l, d in parts) / total
    return Loudness(10 * math.log10(energy), max(l.true_peak_db for l, _d in parts))


def format_gain(db: float) -> str:
    return f"{db:+.2f} dB"


def format_peak(linear: float) -> str:
    return f"{linear:.6f}"
