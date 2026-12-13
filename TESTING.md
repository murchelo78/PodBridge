# Testing
```bash
pip install -e ".[dev]"
QT_QPA_PLATFORM=offscreen python -m pytest      # 46 tests, ~2 s
```
FFmpeg must be on PATH (generates real audio fixtures; tests skip otherwise).

## Covered (Linux, Python 3.13)
Task manager, DB migrations/rollback, settings (incl. corruption), i18n key/placeholder parity,
device identification (simulated trees), manager diffing, destination rules, scanner (tags, inferred
fields, compilations, multi-disc, ALAC, cancel, read-only guarantee), repository incrementality, headless GUI flows.

## NOT covered / not yet verified
- Windows and macOS drive enumeration, volume labels, `.bat` installers: written, never run.
- Any real iPod hardware. Simulated devices prove parsing logic only.
- Visual review was done on offscreen screenshots only (Linux); Windows DPI scaling untested.

## Real-hardware log
- 2026-12-12: Windows 11, iPod Video 5G 60 GB (MA003) with 512 GB flash mod and Rockbox 4.0 — detected, capacity measured, scan OK. Model was not readable from the device (manual choice added). **Transfers not yet run on hardware.**

## Phase 2b - hardware checklist (not yet done)
- [ ] Safe eject on Windows 11 with the real iPod (busy and OK cases)
- [ ] CUE image with Polish/Russian tags copied and played in Rockbox
- [ ] DSD -> FLAC playback on Rockbox 4.0

## Phase 2c - hardware checklist (not yet done)
- [ ] ReplayGain: enable in Rockbox (Settings > Playback > ReplayGain) and confirm the gain is applied to a copied FLAC and MP3
- [ ] `.m3u8` from /Playlists opens in Rockbox with accented names
- [ ] Equalizer preset saved by PodBridge loads in Rockbox (Settings > Equalizer > Load) and the sound changes
- [ ] Check how many bands the Rockbox 4.0 equalizer has on the iPod (5 expected)
- [ ] MusicBrainz lookup on real files (needs network access to musicbrainz.org)

## Owner checklist (0.5)
- [x] Copy to Rockbox, CUE split, DSD to FLAC, drag & drop, safe eject
- [x] Device library, Playlists page (create/edit), Albums/Artists, remove from library
- [x] MusicBrainz review dialog and transfer with approved tags; AcoustID lookup (`check_online_tags.bat` writes `online_check_report.txt`)
- [ ] Rockbox shows approved tags/cover after a database update (Settings > General Settings > Database > Update now)
- [ ] ReplayGain audible in Rockbox (enable ReplayGain in Rockbox sound settings), EQ preset loads, `.m3u8` plays
- [ ] Apple database viewer on an iPod that still uses the Apple firmware
