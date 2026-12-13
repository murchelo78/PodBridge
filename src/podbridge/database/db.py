"""SQLite access layer with versioned migrations (PRAGMA user_version)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Each entry migrates from version N-1 to N. Never edit a released migration; append.
MIGRATIONS: list[str] = [
    # --- v1 -----------------------------------------------------------------
    """
    CREATE TABLE devices (
        id              INTEGER PRIMARY KEY,
        uid             TEXT NOT NULL UNIQUE,
        uid_is_strong   INTEGER NOT NULL,
        name            TEXT,
        model_number    TEXT,
        profile_key     TEXT,
        serial          TEXT,
        first_seen      REAL NOT NULL,
        last_seen       REAL NOT NULL
    );

    CREATE TABLE tracks (
        id              INTEGER PRIMARY KEY,
        path            TEXT NOT NULL UNIQUE,
        size            INTEGER NOT NULL,
        mtime_ns        INTEGER NOT NULL,
        fingerprint     TEXT NOT NULL,
        title           TEXT,
        artist          TEXT,
        album_artist    TEXT,
        album           TEXT,
        track_no        INTEGER,
        track_total     INTEGER,
        disc_no         INTEGER,
        disc_total      INTEGER,
        year            INTEGER,
        genre           TEXT,
        duration_s      REAL,
        codec           TEXT,
        container       TEXT,
        bitrate         INTEGER,
        sample_rate     INTEGER,
        bits_per_sample INTEGER,
        channels        INTEGER,
        lossless        INTEGER NOT NULL DEFAULT 0,
        has_artwork     INTEGER NOT NULL DEFAULT 0,
        compilation     INTEGER NOT NULL DEFAULT 0,
        inferred_fields TEXT NOT NULL DEFAULT '',
        added_at        REAL NOT NULL,
        updated_at      REAL NOT NULL
    );
    CREATE INDEX idx_tracks_artist ON tracks(artist);
    CREATE INDEX idx_tracks_album ON tracks(album);
    CREATE INDEX idx_tracks_fingerprint ON tracks(fingerprint);
    CREATE INDEX idx_tracks_added ON tracks(added_at);
    """,
    # --- v2: verified transfers (Smart Sync memory) ----------------------------
    """
    CREATE TABLE transfers (
        id            INTEGER PRIMARY KEY,
        device_uid    TEXT NOT NULL,
        destination   TEXT NOT NULL,
        source_path   TEXT NOT NULL,
        fingerprint   TEXT NOT NULL,
        dest_rel      TEXT NOT NULL,
        size          INTEGER NOT NULL,
        sha256        TEXT NOT NULL,
        verified_at   REAL NOT NULL,
        UNIQUE(device_uid, destination, dest_rel)
    );
    CREATE INDEX idx_transfers_fp ON transfers(device_uid, destination, fingerprint)
    """,
    # --- v3: cached loudness analysis (ReplayGain) ------------------------------
    """
    CREATE TABLE loudness (
        fingerprint   TEXT PRIMARY KEY,
        lufs          REAL NOT NULL,
        true_peak_db  REAL NOT NULL,
        analyzed_at   REAL NOT NULL
    )
    """,
    # --- v4: user-approved tag suggestions (applied to the iPod copy, never to the source) ---
    """
    CREATE TABLE tag_overrides (
        fingerprint   TEXT PRIMARY KEY,
        fields        TEXT NOT NULL,
        cover_path    TEXT,
        source        TEXT NOT NULL,
        created_at    REAL NOT NULL
    )
    """,
]


class Database:
    """Thin wrapper: one connection per thread, explicit transactions, WAL journal."""

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, isolation_level=None, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL")
            self._local.conn = conn
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        return self._connect()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> None:
        with self._init_lock:
            current = self.schema_version()
            if current > len(MIGRATIONS):
                raise RuntimeError(
                    f"Database schema v{current} is newer than this PodBridge "
                    f"(supports v{len(MIGRATIONS)}). Refusing to open to avoid data loss."
                )
            for version in range(current + 1, len(MIGRATIONS) + 1):
                conn = self.conn
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in _split_statements(MIGRATIONS[version - 1]):
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {version}")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


def _split_statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]
