import json

import pytest

from podbridge.database.db import MIGRATIONS, Database
from podbridge.localization.i18n import SUPPORTED_LANGUAGES, Translator, _load
from podbridge.settings.store import Settings


def test_migrations_apply_and_are_idempotent(tmp_path):
    path = tmp_path / "x.db"
    db = Database(path)
    assert db.schema_version() == len(MIGRATIONS)
    db.close()
    db2 = Database(path)
    assert db2.schema_version() == len(MIGRATIONS)
    tables = {r[0] for r in db2.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"tracks", "devices"} <= tables


def test_newer_schema_refused(tmp_path):
    path = tmp_path / "x.db"
    db = Database(path)
    db.conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 5}")
    db.close()
    with pytest.raises(RuntimeError):
        Database(path)


def test_transaction_rolls_back(tmp_path):
    db = Database(tmp_path / "x.db")
    with pytest.raises(ValueError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO devices (uid, uid_is_strong, first_seen, last_seen) VALUES ('a',1,0,0)")
            raise ValueError
    assert db.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 0


def test_settings_roundtrip_and_validation(tmp_path):
    path = tmp_path / "s.json"
    s = Settings(path)
    assert s.get("theme") == "system"
    s.set("theme", "dark")
    assert Settings(path).get("theme") == "dark"
    with pytest.raises(ValueError):
        s.set("theme", "neon")
    with pytest.raises(KeyError):
        s.set("nope", 1)


def test_corrupt_settings_are_preserved(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{not json")
    s = Settings(path)
    assert s.get("theme") == "system"
    assert path.with_suffix(".json.corrupt").exists()


def test_translation_keys_complete():
    base = set(_load("en"))
    for code in SUPPORTED_LANGUAGES:
        table = _load(code)
        assert set(table) == base, f"{code} key mismatch: {set(table) ^ base}"
        assert all(v.strip() for v in table.values())


def test_translation_placeholders_match():
    import re

    en = _load("en")
    for code in SUPPORTED_LANGUAGES:
        for key, text in _load(code).items():
            assert set(re.findall(r"{(\w+)}", text)) == set(re.findall(r"{(\w+)}", en[key])), (code, key)


def test_translator_fallback():
    t = Translator("pl")
    assert t.tr("nav.songs") == "Utwory"
    assert t.tr("does.not.exist") == "does.not.exist"
    t.set_language("xx")
    assert t.language in SUPPORTED_LANGUAGES
