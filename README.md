# PodBridge — Old iPod. New Experience.

**Plug. Drop. Listen.** A local-first desktop app that replaces iTunes for classic iPods
(Apple firmware and Rockbox). No account, no telemetry, no ads, works offline.

> **Status: 0.6 - works on the author's iPod Video 5G with Rockbox 4.0 (Windows 11).** Everything marked
> *Tested* was confirmed by the author on that one device; the rest is marked honestly. Apple-firmware *writing*
> does not exist. Source files are never modified, but back up your iPod first (PodBridge has a Backup page for
> the iPod's metadata) and try new features on a few disposable files.

## Screenshots

Real screenshots from the author's iPod Video 5G with Rockbox.

![Device library with covers and the action bar](docs/screenshots/device-library.png)

![Review of suggested tag fixes: only clearly matching values, tick what to apply](docs/screenshots/tag-review.png)

## What works today

Legend: **Tested** = confirmed on real hardware by the owner (one iPod) - **Experimental** = implemented, not
(fully) hardware-verified - **Planned** = not built. Details: `DEVICE_COMPATIBILITY.md`, `ROADMAP.md`.

| Feature | Status |
|---|---|
| Modern dark/light UI, 4 languages (en/pl/uk/ru), drag & drop of files or whole folders | Tested |
| iPod detection, model/capacity/filesystem, Rockbox + Apple DB presence | Tested (one 5G) |
| Verified copy to Rockbox (`.part` file, SHA-256 check, never overwrites), `Artist/Album/NN - Title` layout | Tested |
| CUE + big FLAC image: split into tracks (FFmpeg) or copy, choice dialog; DSD (.dsf) to FLAC | Tested |
| Safe eject | Tested (Experimental label kept) |
| Library: Songs / Albums / Artists, search, remove from library (files untouched), send album/artist to iPod | Tested by owner |
| Device library: everything actually on the iPod (read-only scan) | Tested by owner |
| Playlists on the iPod (`/Playlists/*.m3u8`): create, edit, reorder, delete (backup kept) | Tested by owner |
| Per-album `.m3u8` generated on transfer | Experimental |
| ReplayGain written into the iPod copy only | Experimental |
| Rockbox 5-band equalizer presets | Experimental |
| MusicBrainz / Cover Art Archive / AcoustID tag suggestions (review dialog, nothing changes until accepted) | Experimental (live-checked on the owner's computer with one album; optional contact e-mail and AcoustID key in Settings) |
| Optional in-app download of FFmpeg and Chromaprint `fpcalc` (only on click, checksum verified) | Tested (FFmpeg) / Experimental (fpcalc) |
| Apple database (iTunesDB) viewer, read-only | Experimental (one real file) |
| Listening statistics from the Rockbox playback log, Wrapped (year in review cards) | Tested by owner (one iPod) |
| Check & fix tags on the iPod (only clearly matching values; review dialog; undo data kept), covers from Cover Art Archive, tags from a `.cue` sheet | Tested by owner |
| Tidy folders on the iPod into `Artist/Album` (playlists are updated, undo log kept) | Tested by owner |
| Split a whole-album FLAC on the iPod by its `.cue` (original kept unless you ask to delete it) | Tested by owner |
| Remove duplicates on the iPod (playlists are redirected to the copy kept) | Experimental |
| Diagnostics (health check, repair broken playlists), Backup / Restore of iPod metadata and playlists, Rockbox Manager (read-only overview) | Tested by owner |
| Sources: search a music folder/NAS or trusted plugins and send an album to the iPod | Experimental |
| Plugins (`BaseAlbumProvider`, user-installed Python files, each approved by hash) | Experimental |
| Accent colours, dark/light themes | Tested by owner |
| Writing to the Apple database, Apple-firmware transfers, built-in player | **Planned** |

## Install (Windows 10/11)

1. Install Python 3.12 or newer from python.org (tick "Add python.exe to PATH").
2. Double-click `install_windows.bat`, then `run_podbridge.bat`.

(If the `.bat` files fail, open a terminal in this
folder and run: `python -m venv .venv`, `.venv\Scripts\activate`, `pip install -e .`,
`python -m podbridge`.)

Start with `start_podbridge.bat` (as a normal user, not administrator, otherwise Windows blocks drag & drop).
FFmpeg is needed only for CUE splitting and DSD conversion; Settings can download it for you.

## Install (Linux/macOS, development)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m podbridge                 # GUI
python -m podbridge gui --simulate  # GUI with two clearly-labelled simulated iPods
python -m podbridge devices         # list detected iPods
python -m podbridge scan ~/Music    # read-only scan summary (JSON)
```

Tests: see `TESTING.md`.

## Safety rules (enforced by design)

Source files are only ever opened read-only. Writes to the iPod are limited to copied music files (verified, never
overwriting), `.m3u8` playlists and EQ presets (old playlist versions are backed up). The Apple database is only read.
Nothing is sent over the network except when you click a lookup/download button.

## Writing plugins

A plugin is one `.py` file in the plugins folder (Settings -> Plugins shows where) that defines
`PROVIDERS = [YourClass]`, where `YourClass` derives from `podbridge.plugins_api.BaseAlbumProvider` and implements
`search_albums(query, limit)` and `fetch_album(album_id, dest_dir, cancel, progress)` (returns a local folder).
Plugins run with your permissions, so every file must be trusted in Settings, and any edit needs trust again.
Plugins that bypass copy protection or a service's terms of use will not be accepted into this repository.
See `docs/example_provider.py`.

## Contributing and support

Issues and pull requests are welcome. Please keep to the rules in `CLAUDE.md` (no support claims without hardware
tests, no overwriting, strings in all four languages). If you want to support the project, a donation link will be
added here.

## Documents

`ARCHITECTURE.md` · `ROADMAP.md` · `DEVICE_COMPATIBILITY.md` · `TESTING.md` · `CHANGELOG.md` · `CLAUDE.md` · `THIRD_PARTY.md`

## Licence

GPL-3.0-or-later, see `LICENSE`. Third-party components: `THIRD_PARTY.md`.

## Portable build (Windows)

Download `PodBridge-portable.zip` from the Releases page, unzip anywhere (a USB stick works too) and run
`PodBridge.exe`. Nothing is installed and no Python is needed. Settings, library and backups are kept in the
`PodBridgeData` folder next to the program (because `portable.txt` is there); delete that file to use your Windows
profile instead, and delete the folder to uninstall. To build it yourself: run `build_windows.bat`, or use the
GitHub Actions workflow `Build Windows portable`. FFmpeg (for CUE splitting) is downloaded from Settings on click.

**Known limitation:** the `.exe` is not code-signed. Windows 11 with *Smart App Control* switched on blocks every
unsigned program ("could not verify its publisher"), even one you built yourself, and SmartScreen may show a warning
for downloaded zips (choose "More info" -> "Run anyway"). If that blocks you, run PodBridge from source instead:
install Python 3.12+, run `install_windows.bat` once, then `start_podbridge.bat` (Python itself is signed, so this
works with Smart App Control). Files downloaded from the internet carry a "blocked" mark; in PowerShell run
`Get-ChildItem -Recurse | Unblock-File` inside the unzipped folder first. Code signing is planned.
