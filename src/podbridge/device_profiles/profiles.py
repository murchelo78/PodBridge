"""Device profiles: what we know about each iPod model family.

Rules for this file:
* Only record facts that come from Apple's published specifications or from Rockbox's
  documented target names.  Anything unverified stays ``None`` rather than guessed.
* Having a profile does NOT mean the device is supported for writing.  Support levels
  are tracked in ``DEVICE_COMPATIBILITY.md`` and exposed as :class:`SupportLevel`.
* Model numbers are matched on their last four characters (SysInfo reports e.g.
  ``xA002`` where the box says ``MA002``).  The table below must be cross-checked
  against libgpod's ``ipod_info_table`` before any model is declared supported.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class SupportLevel(enum.Enum):
    UNSUPPORTED = "unsupported"
    DETECT_ONLY = "detect_only"  # identified and inspected, nothing is written
    READ_ONLY = "read_only"
    EXPERIMENTAL = "experimental"
    TESTED = "tested"  # verified on real hardware


@dataclass(frozen=True)
class VideoSpec:
    """Apple's published video playback envelope (not yet hardware-verified by PodBridge)."""

    codec: str
    profile: str
    max_width: int
    max_height: int
    max_bitrate_kbps: int
    max_fps: int


@dataclass(frozen=True)
class DeviceProfile:
    key: str
    display_name: str
    family: str  # "video" | "classic"
    generation: str
    rockbox_target: str | None
    screen: tuple[int, int]
    apple_audio_codecs: frozenset[str]
    apple_video: tuple[VideoSpec, ...]
    support: SupportLevel = SupportLevel.DETECT_ONLY


# Audio formats listed by Apple for the iPod video and iPod classic.
_APPLE_AUDIO = frozenset({"aac", "mp3", "alac", "wav", "aiff", "audible"})

_VIDEO_5G = (
    VideoSpec("h264", "baseline", 320, 240, 768, 30),
    VideoSpec("mpeg4", "simple", 480, 480, 2500, 30),
)
_VIDEO_5_5G_AND_CLASSIC = (
    VideoSpec("h264", "baseline", 640, 480, 2500, 30),
    VideoSpec("mpeg4", "simple", 640, 480, 2500, 30),
)

PROFILES: dict[str, DeviceProfile] = {
    p.key: p
    for p in (
        DeviceProfile(
            "ipod_video_5g", "iPod Video", "video", "5th generation", "ipodvideo",
            (320, 240), _APPLE_AUDIO, _VIDEO_5G,
        ),
        DeviceProfile(
            "ipod_video_5_5g", "iPod Video", "video", "5.5th generation", "ipodvideo",
            (320, 240), _APPLE_AUDIO, _VIDEO_5_5G_AND_CLASSIC,
        ),
        DeviceProfile(
            "ipod_classic_6g", "iPod Classic", "classic", "6th generation", "ipod6g",
            (320, 240), _APPLE_AUDIO, _VIDEO_5_5G_AND_CLASSIC,
        ),
        DeviceProfile(
            "ipod_classic_7g", "iPod Classic", "classic", "7th generation", "ipod6g",
            (320, 240), _APPLE_AUDIO, _VIDEO_5_5G_AND_CLASSIC,
        ),
    )
}


@dataclass(frozen=True)
class ModelEntry:
    profile_key: str
    capacity_gb: int
    color: str


# Keyed by the last four characters of the model number (box label minus the leading "M").
MODEL_TABLE: dict[str, ModelEntry] = {
    "A002": ModelEntry("ipod_video_5g", 30, "white"),
    "A146": ModelEntry("ipod_video_5g", 30, "black"),
    "A003": ModelEntry("ipod_video_5g", 60, "white"),
    "A147": ModelEntry("ipod_video_5g", 60, "black"),
    "A444": ModelEntry("ipod_video_5_5g", 30, "white"),
    "A446": ModelEntry("ipod_video_5_5g", 30, "black"),
    "A448": ModelEntry("ipod_video_5_5g", 80, "white"),
    "A450": ModelEntry("ipod_video_5_5g", 80, "black"),
    "B029": ModelEntry("ipod_classic_6g", 80, "silver"),
    "B147": ModelEntry("ipod_classic_6g", 80, "black"),
    "B145": ModelEntry("ipod_classic_6g", 160, "silver"),
    "B150": ModelEntry("ipod_classic_6g", 160, "black"),
    "C293": ModelEntry("ipod_classic_7g", 160, "silver"),
    "C297": ModelEntry("ipod_classic_7g", 160, "black"),
}


def lookup_model(model_number: str | None) -> tuple[DeviceProfile, ModelEntry] | None:
    """Identify a profile from a SysInfo ``ModelNumStr``. Returns None if unknown."""
    if not model_number:
        return None
    entry = MODEL_TABLE.get(model_number.strip().upper()[-4:])
    if entry is None:
        return None
    return PROFILES[entry.profile_key], entry
