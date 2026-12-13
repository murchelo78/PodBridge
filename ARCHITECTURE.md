# PodBridge Architecture

## Layers
```
ui (PySide6)  ──►  ui/controller (Qt signals)  ──►  app.AppContext (composition root)
                                                      ├─ core.tasks.TaskManager   (worker threads, cancel, progress)
                                                      ├─ device_manager           (providers → identify → DeviceInfo)
                                                      ├─ music_library            (scanner, repository)
                                                      ├─ database (SQLite, versioned migrations)
                                                      └─ settings (atomic JSON), localization (JSON i18n)
```
Everything below the controller is Qt-free. Worker threads never touch widgets; the controller
re-emits service callbacks as Qt signals (queued onto the GUI thread).

## Module status
Implemented in Phase 1: core, database, settings, localization, device_profiles,
device_manager, music_library, ui, app. All other packages in the spec exist as empty,
documented placeholders (`__init__` says NOT IMPLEMENTED).

## Key decisions
* **Device detection by filesystem markers** (`iPod_Control`, `.rockbox/rockbox-info.txt`), not USB IDs:
  works the same for stock, Rockbox and iFlash/SD-modded devices. Windows enumerates drive letters
  (skipping system, CD, network drives so polling never blocks).
* **Unknown stays unknown**: `DeviceInfo` fields are `None` when not exposed; UI shows "Unavailable".
  Model numbers outside the verified table give *no* profile instead of a guess.
* **Device identity**: FireWire GUID → serial → weak hash (flagged `uid_is_strong=False`).
* **Installed ≠ running firmware**: the filesystem cannot show what is booted; `RockboxInfo.running` is always None.
* **Destination logic** (`device_manager.destinations`): one option → skip dialog; remembered choice honoured only if the device supports it.
* **Simulation** is a separate provider, opt-in (`--simulate`), always `simulated=True` + badge.

## Difficult / uncertain features (investigate before implementing)
| Area | Risk | Plan |
|---|---|---|
| libgpod on Windows | No official Windows build; needs glib/libplist; LGPL | Phase 3 spike: (a) MSYS2 build bundled as helper, vs (b) own iTunesDB/ArtworkDB reader/writer in Python following libgpod's documented structure. Default: (b), validated against libgpod-written DBs. |
| iTunesDB checksums | Per libgpod, Classic 6G/7G need a checksum keyed to the FireWire GUID; 5G/5.5G do not. Must be verified. | Read-only for any model until write path is hardware-tested. |
| Artwork formats | ArtworkDB formats differ per model | Take tables from libgpod; not guessed in profiles yet. |
| HFS+ iPods on Windows | Windows cannot read Mac-formatted iPods | Detect & explain; PodBridge never formats automatically. |
| Rockbox video | H.264 is not generally playable on Rockbox | Phase 4 research against the installed build's capabilities. |
| Dual firmware file reuse | Apple stores files under `iPod_Control/Music/Fxx` with opaque names; Rockbox visibility of that folder unverified | Default to separate copies with an explained storage estimate until hardware-verified. |
| AcoustID/MusicBrainz | Needs `fpcalc` binary, an AcoustID application key, rate limits (MusicBrainz ~1 req/s), User-Agent | Phase 2; cached, rate-limited, only fingerprints leave the machine. |
| Safe eject on Windows | Needs volume lock/eject APIs | Phase 2. |
| Gapless/media keys | QtMultimedia gapless is limited | Phase 7 evaluation. |
| Battery/SMART | Rarely exposed by iPods | Show "Unavailable" unless read. |

## Licensing (decided)
PodBridge is free and open source under **GPL-3.0-or-later** (`LICENSE`); there is no paid edition. Mutagen is
GPL-2.0-or-later, which is compatible. PySide6/Qt is used under the LGPL (dynamic linking). FFmpeg and Chromaprint
`fpcalc` are separate programs started as processes (never linked, never bundled in the source tree; the app can
download them only on click). Rockbox (GPL) is not redistributed. See `THIRD_PARTY.md`.
