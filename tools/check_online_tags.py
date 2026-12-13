"""Live check of the MusicBrainz / Cover Art Archive / AcoustID code on this computer.

Sends only artist + title (+ album) of a few tracks to musicbrainz.org, and a cover request to coverartarchive.org.
AcoustID is queried only if a key is set in Settings AND fpcalc is installed. Nothing is written to your library
or your music files. The result is saved to online_check_report.txt next to this script's folder.
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

lines: list[str] = []


def out(text: str = "") -> None:
    print(text)
    lines.append(text)


def step(name: str, fn):
    t = time.time()
    try:
        result = fn()
        out(f"[OK]   {name} ({time.time() - t:.1f}s)")
        return result
    except Exception as exc:  # report everything, never crash
        out(f"[FAIL] {name}: {type(exc).__name__}: {exc}")
        out("       " + traceback.format_exc().strip().splitlines()[-3].strip())
        return None


def main() -> None:
    from podbridge.app import build_context
    from podbridge.core.tasks import CancelToken
    from podbridge.metadata import acoustid, enrich as enrichment
    from podbridge.metadata.musicbrainz import MusicBrainz

    out(f"PodBridge online check, {time.strftime('%Y-%m-%d %H:%M:%S')}")
    ctx = build_context([], console_log=False)
    mb = MusicBrainz(contact=ctx.settings.get("contact"))
    out(f"User-Agent: {mb._ua}")
    rows = ctx.db.conn.execute(
        "SELECT path, fingerprint, title, artist, album, album_artist, year, duration_s, inferred_fields, has_artwork "
        "FROM tracks WHERE title IS NOT NULL AND artist IS NOT NULL LIMIT 200").fetchall()
    own = [r for r in rows if Path(r["path"]).is_file()][:: max(1, len(rows) // 3 or 1)][:3]

    out("\n== 1. MusicBrainz search (known song) ==")
    res = step("search Nirvana - Smells Like Teen Spirit",
               lambda: mb.search_recordings("Smells Like Teen Spirit", "Nirvana", limit=10))
    for c in sorted(res or [], key=lambda c: (-c.score, c.rank))[:3]:
        out(f"       {c.score:>3} rank{c.rank}  {c.artist} - {c.title} | {c.album} ({c.year}) track {c.track_no}")
    best = min(res or [], key=lambda c: (-c.score, c.rank), default=None)
    first_release = best.release_mbid if best else None

    out("\n== 2. Cover Art Archive ==")
    if first_release:
        cover = step("front cover 500px", lambda: mb.front_cover(first_release))
        out(f"       {len(cover)} bytes" if cover else "       no cover for this release (that can be normal)")
    else:
        out("       skipped (no release from step 1)")

    out("\n== 3. Your own tracks (artist + title sent to musicbrainz.org) ==")
    for r in own:
        out(f"   {r['artist']} - {r['title']}")
        for label, args in (("title+artist+cleaned album", (r["title"], r["artist"], enrichment.clean_album(r["album"]))),
                            ("title+artist", (r["title"], r["artist"]))):
            res = step(f"   search {label}", lambda a=args: mb.search_recordings(*a))
            out(f"       {len(res or [])} result(s) for album tag {r['album']!r}")
            for c in sorted(res or [], key=lambda c: (-c.score, c.rank))[:2]:
                out(f"       {c.score:>3} rank{c.rank}  {c.artist} - {c.title} | {c.album} ({c.year})")

    out("\n== 4. Full suggestion run (same code as the Songs button), up to 5 tracks ==")
    queries = [enrichment.TrackQuery(
        Path(r["path"]), r["fingerprint"], r["title"], r["artist"], r["album"], r["album_artist"], r["year"],
        r["duration_s"], frozenset(filter(None, (r["inferred_fields"] or "").split(","))), bool(r["has_artwork"]))
        for r in rows if Path(r["path"]).is_file()][:5]
    key = str(ctx.settings.get("acoustid_key") or "").strip() or None
    run = step("run_enrichment", lambda: enrichment.run_enrichment(queries, mb, key, CancelToken(), lambda n, t: None))
    if run:
        suggestions, notes = run
        out(f"       {len(suggestions)} suggestion(s); notes: {notes}")
        for sg in suggestions[:5]:
            out(f"       {sg.query.path.name}: {sg.proposed}")

    out("\n== 5. AcoustID ==")
    tool = acoustid.find_fpcalc()
    out(f"       fpcalc: {tool or 'NOT FOUND'}")
    out(f"       AcoustID key set: {'yes' if key else 'no'}")
    if tool and key and own:
        fp = step("fingerprint", lambda: acoustid.fingerprint(Path(own[0]["path"])))
        if fp:
            cands = step("lookup", lambda: acoustid.lookup(key, fp[0], fp[1]))
            for c in (cands or [])[:3]:
                out(f"       {c.score:>3}  {c.artist} - {c.title} | {c.album}")
    else:
        out("       skipped (needs both fpcalc and a key)")
    ctx.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        out("CRASH:\n" + traceback.format_exc())
    report = ROOT / "online_check_report.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport saved: {report}")
