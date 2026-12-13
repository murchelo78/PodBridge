"""Rockbox 5-band parametric equalizer: model, response curve, automatic precut, .cfg read/write.

Rockbox has a low shelf, three peak filters and a high shelf. Settings use these units (as in the
`config.cfg` of Rockbox 4.0): cutoff in Hz, Q in tenths (7 = 0.7), gain in tenths of a dB, precut in
tenths of a dB (stored positive). The curve drawn here uses standard RBJ biquads, so it is a close
approximation of what Rockbox's own filters do, not an exact copy of them.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

SAMPLE_RATE = 44100
GAIN_LIMIT = 240  # +-24 dB
PRECUT_LIMIT = 240
Q_RANGE = (5, 64)
CUTOFF_RANGE = (20, 22000)

BAND_KEYS = ("eq low shelf filter", "eq peak filter 1", "eq peak filter 2", "eq peak filter 3",
             "eq high shelf filter")
BAND_KINDS = ("lowshelf", "peak", "peak", "peak", "highshelf")


@dataclass(frozen=True)
class Band:
    cutoff: int
    q: int  # tenths
    gain: int  # tenths of dB

    def clamped(self) -> Band:
        return Band(min(max(int(self.cutoff), CUTOFF_RANGE[0]), CUTOFF_RANGE[1]),
                    min(max(int(self.q), Q_RANGE[0]), Q_RANGE[1]),
                    min(max(int(self.gain), -GAIN_LIMIT), GAIN_LIMIT))


DEFAULT_BANDS = (Band(32, 7, 0), Band(64, 10, 0), Band(250, 10, 0), Band(1000, 10, 0), Band(16000, 7, 0))


@dataclass(frozen=True)
class Preset:
    enabled: bool = True
    precut: int = 0  # tenths of dB, positive
    bands: tuple[Band, ...] = field(default_factory=lambda: DEFAULT_BANDS)

    def with_band(self, index: int, band: Band) -> Preset:
        bands = list(self.bands)
        bands[index] = band.clamped()
        return replace(self, bands=tuple(bands))


def _biquad(kind: str, fs: float, f0: float, q: float, gain_db: float) -> tuple[float, ...]:
    a_ = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * min(f0, fs / 2 * 0.99) / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2 * q)
    if kind == "peak":
        b0, b1, b2 = 1 + alpha * a_, -2 * cw, 1 - alpha * a_
        a0, a1, a2 = 1 + alpha / a_, -2 * cw, 1 - alpha / a_
    else:
        sq = 2 * math.sqrt(a_) * alpha
        if kind == "lowshelf":
            b0 = a_ * ((a_ + 1) - (a_ - 1) * cw + sq)
            b1 = 2 * a_ * ((a_ - 1) - (a_ + 1) * cw)
            b2 = a_ * ((a_ + 1) - (a_ - 1) * cw - sq)
            a0 = (a_ + 1) + (a_ - 1) * cw + sq
            a1 = -2 * ((a_ - 1) + (a_ + 1) * cw)
            a2 = (a_ + 1) + (a_ - 1) * cw - sq
        else:
            b0 = a_ * ((a_ + 1) + (a_ - 1) * cw + sq)
            b1 = -2 * a_ * ((a_ - 1) + (a_ + 1) * cw)
            b2 = a_ * ((a_ + 1) + (a_ - 1) * cw - sq)
            a0 = (a_ + 1) - (a_ - 1) * cw + sq
            a1 = 2 * ((a_ - 1) - (a_ + 1) * cw)
            a2 = (a_ + 1) - (a_ - 1) * cw - sq
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _mag_db(coef: tuple[float, ...], f: float, fs: float) -> float:
    b0, b1, b2, a1, a2 = coef
    w = 2 * math.pi * f / fs
    z1 = complex(math.cos(-w), math.sin(-w))
    z2 = z1 * z1
    h = (b0 + b1 * z1 + b2 * z2) / (1 + a1 * z1 + a2 * z2)
    return 20 * math.log10(max(abs(h), 1e-12))


def band_response_db(index: int, band: Band, f: float, fs: float = SAMPLE_RATE) -> float:
    if band.gain == 0:
        return 0.0
    return _mag_db(_biquad(BAND_KINDS[index], fs, band.cutoff, band.q / 10, band.gain / 10), f, fs)


def response_db(preset: Preset, freqs: list[float], fs: float = SAMPLE_RATE) -> list[float]:
    """Combined gain in dB at each frequency (precut not included)."""
    coefs = [(_biquad(BAND_KINDS[i], fs, b.cutoff, b.q / 10, b.gain / 10) if b.gain else None)
             for i, b in enumerate(preset.bands)]
    return [sum(_mag_db(c, f, fs) for c in coefs if c is not None) for f in freqs]


def log_grid(points: int = 240, lo: float = 20.0, hi: float = 20000.0) -> list[float]:
    return [lo * (hi / lo) ** (i / (points - 1)) for i in range(points)]


def auto_precut(preset: Preset, fs: float = SAMPLE_RATE) -> int:
    """Smallest precut (tenths of dB) that keeps the loudest boost of the curve at or below 0 dBFS."""
    peak = max(response_db(preset, log_grid(480), fs))
    return min(PRECUT_LIMIT, max(0, math.ceil(peak * 10 - 1e-9)))


def to_cfg(preset: Preset) -> str:
    lines = [f"eq enabled: {'on' if preset.enabled else 'off'}", f"eq precut: {int(preset.precut)}"]
    for key, band in zip(BAND_KEYS, preset.bands):
        b = band.clamped()
        lines.append(f"{key}: {b.cutoff}, {b.q}, {b.gain}")
    return "\n".join(lines) + "\n"


_FILTER = re.compile(r"^(eq (?:low shelf filter|peak filter [123]|high shelf filter))\s*:\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*$")


def parse_cfg(text: str) -> Preset:
    """Read eq settings from a preset or a config.cfg. Missing bands keep Rockbox-style defaults."""
    enabled, precut = True, 0
    bands = list(DEFAULT_BANDS)
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip().lower()
        if key == "eq enabled":
            enabled = value in ("on", "1", "yes")
        elif key == "eq precut":
            try:
                precut = min(max(int(value), 0), PRECUT_LIMIT)
            except ValueError:
                pass
        elif (m := _FILTER.match(line.lower())) and m.group(1) in BAND_KEYS:
            bands[BAND_KEYS.index(m.group(1))] = Band(int(m.group(2)), int(m.group(3)), int(m.group(4))).clamped()
    return Preset(enabled, precut, tuple(bands))


# Ready-made starting points (gains in tenths of dB). Subjective; shown as examples, not as "correct" sound.
BUILTIN = {
    "Flat": Preset(True, 0, DEFAULT_BANDS),
    "Bass boost": Preset(True, 0, (Band(60, 7, 60), Band(120, 10, 30), Band(250, 10, 0), Band(1000, 10, 0), Band(16000, 7, 0))),
    "Vocal": Preset(True, 0, (Band(80, 7, -20), Band(300, 10, -10), Band(2500, 10, 30), Band(5000, 10, 20), Band(16000, 7, 0))),
    "Treble boost": Preset(True, 0, (Band(32, 7, 0), Band(250, 10, 0), Band(4000, 10, 20), Band(8000, 10, 30), Band(12000, 7, 40))),
    "Loudness": Preset(True, 0, (Band(60, 7, 50), Band(250, 10, -10), Band(1000, 10, -10), Band(5000, 10, 10), Band(12000, 7, 40))),
}
