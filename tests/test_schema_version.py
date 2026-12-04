# -*- coding: utf-8 -*-
"""إصدار هيكل القاعدة لا يوقف التهيئة على libsql/Turso: لو رُفض PRAGMA user_version يُحفظ ويُقرأ من app_settings،
ولا تُعاد ترقيات قديمة على قاعدة مُرقّاة."""
import sqlite3

import pytest


class _RejectsUserVersion:
    """اتصال يحاكي libsql يرفض PRAGMA user_version (قراءة وكتابة) ويمرر الباقي لاتصال sqlite3 حقيقي."""

    def __init__(self, conn, error):
        self._c, self._error = conn, error

    def execute(self, sql, params=()):
        if "user_version" in sql.lower():
            raise self._error("PRAGMA user_version is not supported")
        return self._c.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._c, name)


def test_init_db_sets_both_and_is_repeatable(erp):
    F = erp
    from elhagry_core import engine as E
    F.init_db()
    with F.db() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == E.SCHEMA_VERSION
        assert conn.execute("SELECT value FROM app_settings WHERE key=?",
                            (E.SCHEMA_VERSION_KEY,)).fetchone()[0] == str(E.SCHEMA_VERSION)
        assert E.read_schema_version(conn) == E.SCHEMA_VERSION


@pytest.mark.parametrize("error", [ValueError, sqlite3.OperationalError])
def test_rejected_pragma_falls_back_to_app_settings(erp, error):
    from elhagry_core import engine as E
    raw = sqlite3.connect(E.DB_FILE)
    try:
        conn = _RejectsUserVersion(raw, error)
        raw.execute("DELETE FROM app_settings WHERE key=?", (E.SCHEMA_VERSION_KEY,))
        assert E.read_schema_version(conn) == 0                      # لا يتعطل
        E.write_schema_version(conn, E.SCHEMA_VERSION)                # لا يتعطل
        assert E.read_schema_version(conn) == E.SCHEMA_VERSION        # من app_settings
        E.write_schema_version(conn, E.SCHEMA_VERSION)                # آمن للتكرار
        assert raw.execute("SELECT COUNT(*) FROM app_settings WHERE key=?", (E.SCHEMA_VERSION_KEY,)).fetchone()[0] == 1
    finally:
        raw.close()


def test_init_db_survives_driver_rejecting_user_version(world, monkeypatch):
    """init_db كاملة بمشغّل يرفض PRAGMA user_version: تنجح، ولا تُعاد ترقيات الإصدارات القديمة (الأكواد لا تتغير)."""
    F = world["F"]
    from elhagry_core import engine as E
    with F.db() as conn:
        seq = conn.execute("SELECT name, prefix, next_value FROM sequences ORDER BY name").fetchall()
    real = E._connect
    monkeypatch.setattr(E, "_connect", lambda *a, **k: _RejectsUserVersion(real(*a, **k), ValueError))
    F.init_db()
    with F.db() as conn:
        assert conn.execute("SELECT name, prefix, next_value FROM sequences ORDER BY name").fetchall() == seq
        assert E.read_schema_version(conn) == E.SCHEMA_VERSION


def test_fresh_db_without_settings_table_reads_zero(tmp_path):
    from elhagry_core import engine as E
    conn = _RejectsUserVersion(sqlite3.connect(str(tmp_path / "new.db")), ValueError)
    try:
        assert E.read_schema_version(conn) == 0
    finally:
        conn.close()
