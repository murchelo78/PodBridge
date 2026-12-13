"""Entry point: ``python -m podbridge [gui|devices|scan PATH...]``."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


def _simulated_roots(count: int) -> list[Path]:
    from podbridge.device_manager.providers import create_simulated_ipod

    base = Path(tempfile.mkdtemp(prefix="podbridge-sim-"))
    roots = [
        create_simulated_ipod(base / "sim_video", model_number="xA450", rockbox_version="3.15",
                              guid="0xSIM01", name="Simulated iPod Video"),
        create_simulated_ipod(base / "sim_classic", model_number="xC297", guid="0xSIM02",
                              capacity_bytes=160 * 10**9, used_bytes=40 * 10**9,
                              name="Simulated iPod Classic"),
    ]
    return roots[:count]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="podbridge", description="PodBridge - Plug. Drop. Listen.")
    sub = parser.add_subparsers(dest="command")
    for name in ("gui", "devices"):
        p = sub.add_parser(name)
        p.add_argument("--simulate", type=int, nargs="?", const=2, default=0, metavar="N",
                       help="add N SIMULATED iPods (development only, clearly labelled)")
    scan = sub.add_parser("scan", help="scan files/folders and print a JSON summary (read-only)")
    scan.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args(argv)
    command = args.command or "gui"

    if command == "scan":
        from podbridge.music_library.scanner import scan_paths

        result = scan_paths(args.paths)
        print(json.dumps({
            "tracks": len(result.tracks), "albums": len(result.albums),
            "videos": len(result.videos), "playlists": len(result.playlists),
            "other_files": result.other_files,
            "errors": [{"path": str(e.path), "reason": e.reason} for e in result.errors],
        }, indent=2, ensure_ascii=False))
        return 0

    simulate = getattr(args, "simulate", 0)
    from podbridge.app import build_context

    ctx = build_context(_simulated_roots(simulate) if simulate else None,
                        console_log=(command != "devices"))
    try:
        if command == "devices":
            ctx.devices.refresh()
            devices = ctx.devices.devices()
            if not devices:
                print("No iPods detected.")
            for d in devices:
                print(f"{'[SIMULATED] ' if d.simulated else ''}{d.name} - "
                      f"{d.display_model or 'Unidentified'} {d.generation or ''} at {d.mount_point}")
            return 0
        from podbridge.ui.main import run_gui

        return run_gui(ctx)
    finally:
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
