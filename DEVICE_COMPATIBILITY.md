# Device compatibility matrix
Support levels: **Detect-only** (identified, nothing written) · Read-only · Experimental · Tested (real hardware) · Unsupported.
**Tested on exactly one device: the owner's iPod Video 5G (MA003) with Rockbox 4.0 and a 512 GB flash mod, Windows 11.** Writes to a device are limited to music files, tag edits and covers in the iPod's copies (backup kept), folder tidy-up moves, deletions you confirm, `.m3u8` playlists, EQ presets and Rockbox videos (`/Videos/*.mpg`, Experimental: owner-tested on this one iPod, Low quality plays well, High stutters); the Apple database is only read.

| Model | Rockbox target | Detect | Apple DB read | Apple DB write | Rockbox transfer | Hardware-tested |
|---|---|---|---|---|---|---|
| iPod Video 5G (30/60 GB) | ipodvideo | Implemented (MA003 verified by the owner's device; model may need manual choice on Rockbox-only iPods) | Experimental (parser checked on one real iTunesDB, 9 tracks) | Planned | Tested by the owner (copy, CUE split, DSD to FLAC, playlists, library view); ReplayGain, EQ and video (Low quality) confirmed by the owner | One 5G, Rockbox 4.0, 512 GB flash mod |
| iPod Video 5.5G (30/80 GB) | ipodvideo | Implemented | Experimental (same parser, untested on this model) | Planned | Planned | No |
| iPod Classic 6G (80/160 GB) | ipod6g | Implemented | Experimental (same parser, untested on this model) | Planned (checksum needed) | Planned | No |
| iPod Classic 7G (160 GB) | ipod6g | Implemented | Experimental (same parser, untested on this model) | Planned (checksum needed) | Planned | No |
| Mini / Nano / Shuffle / older / Touch | — | Planned | — | — | — | — |

Model-number table (`device_profiles/profiles.py`) was written from memory of Apple's box labels and
**must be cross-checked against libgpod's table** before release; unknown numbers are reported as unidentified.
Modified devices (SSD, iFlash, SD): detected by filesystem markers; capacity is measured, so larger
capacities show correctly. Mac-formatted (HFS+) iPods are not readable on Windows.
Video limits in profiles come from Apple's published specs and are unverified on hardware.
