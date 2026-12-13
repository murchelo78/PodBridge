# CLAUDE.md — working agreement for this repository

PodBridge: Windows-first PySide6 desktop app managing classic iPods (Apple firmware + Rockbox).
Product spec lives in the original brief; roadmap in `ROADMAP.md` (8 phases, build incrementally).

## Commands
- Install: `pip install -e ".[dev]"` (Python >= 3.12)
- Tests: `QT_QPA_PLATFORM=offscreen python -m pytest` (FFmpeg required for scanner tests)
- Run: `python -m podbridge [gui|devices|scan PATH]`, add `--simulate` for fake devices

## Architecture rules
- `src/podbridge/<module>/`; modules in the spec exist as packages. A package whose
  `__init__` says NOT IMPLEMENTED is planned — do not import from it.
- Only `podbridge/ui/` and `ui/controller.py` import PySide6. Everything else must stay Qt-free
  (tests and a future CLI depend on that).
- Long work goes through `core.tasks.TaskManager`; never block the GUI thread. Worker threads
  reach widgets only through `Controller` signals.
- All UI strings go through `localization.i18n.tr(key)`; add keys to **all four** JSON files
  (a test enforces identical keys and placeholders). Avoid number-dependent plural wording.
- DB changes = append a new migration in `database/db.py`; never edit a released one.
- Subprocess calls: argument lists only, never `shell=True`.

## Honesty rules (from the spec)
- Unknown device facts stay `None` and render as "Unavailable". Never guess model, firmware,
  battery, SMART, storage type.
- Never mark a device/model supported before it is implemented AND hardware-tested; update
  `DEVICE_COMPATIBILITY.md` in the same change.
- Never report a transfer successful before verification. No fake progress bars or buttons.
- Simulated devices must always carry `simulated=True` and the SIMULATED badge.
- Never write to an iPod database without: backup, validation, temp+commit, rollback.

## Status vocabulary
Implemented / Tested / Experimental / Planned / Unsupported — use exactly these in docs.
