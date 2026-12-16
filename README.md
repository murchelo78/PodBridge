# PodBridge — Old iPod. New Experience.

**Plug. Drop. Listen.** A local-first desktop app that replaces iTunes for classic iPods
(Apple firmware and Rockbox). No account, no telemetry, no ads, works offline.

> **Status: 0.7 - works on the author's iPod Video 5G (Rockbox 4.0 and the original Apple firmware, Windows 11).**
> Everything marked *Tested* was confirmed by the author on that one device; the rest is marked honestly.
> Apple-firmware writing (music, covers, playlists, video, photos) is **Experimental**. Source files are never
> modified, but back up your iPod first (PodBridge has a Backup page for the iPod's metadata) and try new features
> on a few disposable files.

## Download (Windows 10/11, no Python needed)

**[Download the latest PodBridge-portable.zip](https://github.com/murchelo78/PodBridge/releases/latest)**

1. Unzip it anywhere (a USB stick works too).
2. In PowerShell, inside the unzipped folder, run `Get-ChildItem -Recurse | Unblock-File` (removes the Windows "downloaded from the internet" mark).
3. Run `PodBridge.exe`.

If Windows blocks it (Smart App Control, the exe is not code-signed yet), see *Portable build* below for the run-from-source alternative.

## Screenshots

Real screenshots from the author's iPod Video 5G with Rockbox.

![Device library with covers and the action bar](docs/screenshots/device-library.png)

![Review of suggested tag fixes: only clearly matching values, tick what to apply](docs/screenshots/tag-review.png)

## More screenshots

**Overview: iPod detection, drag & drop**

![Overview: iPod detection, drag & drop](docs/screenshots/overview.png)

**Songs in the computer library**

![Songs in the computer library](docs/screenshots/songs.png)

**Videos (Experimental)**

![Videos (Experimental)](docs/screenshots/videos.png)

**Sources: find an album in a folder/NAS/plugin and send it to the iPod**

![Sources: find an album in a folder/NAS/plugin and send it to the iPod](docs/screenshots/sources.png)

**Rockbox equalizer (Experimental)**

![Rockbox equalizer (Experimental)](docs/screenshots/equalizer.png)

**Listening statistics from the Rockbox playback log**

![Listening statistics from the Rockbox playback log](docs/screenshots/listening-statistics.png)

**PodBridge Wrapped**

![PodBridge Wrapped](docs/screenshots/wrapped.png)

**Settings: language, accent colour, ReplayGain, playlists**

![Settings: language, accent colour, ReplayGain, playlists](docs/screenshots/settings.png)

**Device library: artists with covers**

![Device library: artists with covers](docs/screenshots/device-library-artists.png)

**Device library: songs and action bar**

![Device library: songs and action bar](docs/screenshots/device-library-songs.png)

**Apple database (Experimental)**

![Apple database (Experimental)](docs/screenshots/apple-database.png)

**Diagnostics: read-only health check**

![Diagnostics: read-only health check](docs/screenshots/diagnostics.png)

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
| Send music to the **original Apple firmware**: FLAC/lossless to ALAC, verified copy, `iTunesDB` updated with backup and rollback (audio, covers, removing tracks, playlists, video and photos; asks "Rockbox / Apple / both" per drop, can remember per iPod) | Experimental (one 5G: tracks, albums and covers verified by the owner, including an album sent from the app with its cover; removing tracks, playlists, MP3 files, video and photos verified on the owner's iPod) |
| Other lossy formats (Ogg, Opus, WMA) for the Apple firmware; other iPod generations (hash-signed databases); built-in player | **Planned** |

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

## How PodBridge differs from other tools

PodBridge is a young project written by one person for his own iPod, so it does not replace a mature library
manager. This is an honest, short comparison (as far as the author knows; check each project's own documentation):

- **MusicBee / MediaMonkey:** full-featured music players and library managers for Windows, with far more features,
  plugins and polish than PodBridge. If you only need to manage a big library on your PC, use them.
- **MusicBrainz Picard:** a dedicated tagger. PodBridge's tag review is much smaller; it only suggests values that
  clearly match and never applies anything without your tick.
- **Rockbox Utility:** installs and updates Rockbox itself. PodBridge does not install Rockbox; it manages the music
  and data on an iPod that already runs it.

What PodBridge focuses on: the iPod as the main target, verified copies (SHA-256, never overwrites), tags/covers/
ReplayGain written only into the iPod copy, CUE+FLAC splitting on the way to the iPod, a read-only Diagnostics check,
metadata Backup/restore, repairing playlists, and Listening Statistics / Wrapped from the Rockbox playback log.

## Known limitations

- Tested on **one** iPod (Video 5G, Rockbox 4.0, Windows 11). Other models are not claimed to work.
- **Apple firmware support is Experimental (audio, covers, playlists, video, photos).** PodBridge can add lossless music (as ALAC) and AAC/ALAC `.m4a`
  files to the `iTunesDB` of an iPod Video 5G whose database is not hash-signed and already contains at least one
  `.m4a` track. Covers (`ArtworkDB`, 100x100 and 200x200 RGB565 thumbnails) are added when the iPod already has an
  `ArtworkDB` in that format; verified on the owner's iPod, including an album sent from the app. MP3 files are copied as they are (one CBR file verified on
  the owner's iPod). Ordinary playlists can be created and edited in the Apple database view (verified on the owner's iPod). Videos for the Apple firmware (Videos page, "Send to: Apple firmware") are converted to H.264 `.m4v` and shown under Videos on the iPod (verified on the owner's iPod Video 5G with short clips). Photos (Photos page, two tabs) are Experimental and verified on the owner's iPod Video 5G (TV out not tried): Rockbox gets 640x480 JPEG files in `/Photos`, the Apple firmware gets a new photo database with thumbnails (iPod Video 5G/5.5G only). No other lossy formats (Ogg, Opus, WMA). Selected tracks can be removed from the Apple database (their audio files are
  deleted too, after a confirmation; the databases and play counts are backed up first and put back on any error); this is
  verified on the owner's iPod. Newer iPods (Classic, Nano 3G+) sign their database and are not supported. Back up first (PodBridge also makes
  a snapshot before every database write).
- Artwork for Rockbox's album view (PictureFlow) is not resized/placed automatically yet (Planned).
- ReplayGain is written when copying to the iPod; computing it into the files in your PC library is not done.
- The `.exe` is not code-signed (see *Portable build*).
- Windows only for now; Linux/macOS are development-only.

## Safety rules (enforced by design)

Source files are only ever opened read-only. Writes to the iPod are limited to copied music files (verified, never
overwriting), `.m3u8` playlists and EQ presets (old playlist versions are backed up). The Apple database is changed
only when you send music to the Apple firmware: it is backed up first, the new file is checked against the old one and
swapped in, and the old database is put back if anything looks wrong.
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
