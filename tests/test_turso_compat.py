# -*- coding: utf-8 -*-
"""توافق Turso (libSQL): المشغلات لا تستدعي أي دالة مسجلة من بايثون، وسجل التدقيق والمنشئ يُختمان من بايثون قبل الحفظ،
فتعمل نفس القاعدة على sqlite3 محلياً وعلى libsql (مكتبة Turso) دون فرق. اختبارات libsql تُتخطى لو المكتبة غير مثبتة."""
import os
import sqlite3

import pytest

from conftest import buy, sell

D = "2026-03-01"


def _no_udf_triggers(conn):
    return [n for n, s in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'")
            if any(f in (s or "") for f in ("app_user(", "app_source(", "audit_hash("))]


def _scenario(F, world):
    cust, supp = world["cust"], world["supp"]
    F.set_current_user("ahmad", "web")
    try:
        pid = buy(F, supp, "ELH-T1", 10, 5, d=D)
        sid, _, _ = sell(F, cust, "ELH-T1", 2, 9, d=D)
        with F.db() as conn:
            conn.execute("UPDATE business_partners SET name='اسم معدل' WHERE partner_code=?", (cust[0],))
            conn.execute("UPDATE sales_invoices SET notes='ملاحظة' WHERE invoice_id=?", (sid,))
    finally:
        F.set_current_user("tester", "test")
    return pid, sid


def _check(F, pid, sid):
    with F.db() as conn:
        assert _no_udf_triggers(conn) == []
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE row_hash IS NULL").fetchone()[0] == 0
        who = conn.execute("SELECT username, source FROM audit_log WHERE table_name='business_partners' "
                           "ORDER BY log_id DESC LIMIT 1").fetchone()
        assert who == ("ahmad", "web")
        got = [conn.execute(f"SELECT created_by FROM {t} WHERE {k}=?", (i,)).fetchone()[0]
               for t, k, i in (("purchase_invoices", "purchase_id", pid), ("sales_invoices", "invoice_id", sid))]
        assert got == ["ahmad", "ahmad"]
        dr, cr = conn.execute("SELECT ROUND(SUM(debit),2), ROUND(SUM(credit),2) FROM gl_lines").fetchone()
        assert dr == cr and dr > 0
    ok, n, bad = F.verify_audit_chain()
    assert ok and n > 0, bad


def test_sqlite_triggers_need_no_python_functions(world):
    F = world["F"]
    pid, sid = _scenario(F, world)
    _check(F, pid, sid)


def test_sealed_audit_rows_stay_immutable(world):
    F = world["F"]
    _scenario(F, world)
    conn = sqlite3.connect(F.DB_FILE)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE audit_log SET username='x' WHERE log_id=(SELECT MAX(log_id) FROM audit_log)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_log")
    finally:
        conn.close()


def test_rolled_back_change_leaves_no_pending_rows(world):
    F, cust = world["F"], world["cust"]
    with pytest.raises(RuntimeError):
        with F.db() as conn:
            conn.execute("UPDATE business_partners SET name='لن يُحفظ' WHERE partner_code=?", (cust[0],))
            raise RuntimeError("stop")
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE row_hash IS NULL").fetchone()[0] == 0
    assert F.verify_audit_chain()[0]


def test_legacy_udf_triggers_are_replaced_on_upgrade(world):
    """قاعدة قديمة (مشغلات تستدعي app_user/audit_hash) تُرقّى عند التهيئة دون أن تُكسر سلسلة البصمات القائمة."""
    F = world["F"]
    from elhagry_core import engine as E
    with F.db() as conn:
        conn.execute("DROP TRIGGER IF EXISTS created_by_sales_invoices")
        conn.execute("CREATE TRIGGER created_by_sales_invoices AFTER INSERT ON sales_invoices WHEN NEW.created_by IS NULL "
                     "BEGIN UPDATE sales_invoices SET created_by = app_user() WHERE rowid = NEW.rowid; END")
        assert _no_udf_triggers(conn) == ["created_by_sales_invoices"]
    F.init_db()
    with F.db() as conn:
        assert _no_udf_triggers(conn) == []
    assert E.created_by_label(E.CREATED_BY_PENDING) == E.CREATED_BY_UNKNOWN
    pid, sid = _scenario(F, world)
    _check(F, pid, sid)


def test_same_flow_runs_on_libsql_driver(world, monkeypatch):
    """نفس الدورة بمكتبة libsql (محرك Turso) على ملف محلي: بلا دوال بايثون، أخطاء sqlite3 المعتادة، ونفس النتائج."""
    pytest.importorskip("libsql")
    F = world["F"]
    monkeypatch.setenv("ELHAGRY_DB_DRIVER", "libsql")
    monkeypatch.delenv("ELHAGRY_TURSO_URL", raising=False)
    assert F.db_driver() == "libsql" and not F.using_turso()
    with F.db() as conn:
        assert not isinstance(conn, sqlite3.Connection)
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("SELECT * FROM no_such_table")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO business_partners (partner_code, name) VALUES (?, 'x')", (world["cust"][0],))
    F.init_db()
    pid, sid = _scenario(F, world)
    _check(F, pid, sid)
    rep = F.run_report("gl_tb", dict(d_from="2026-01-01", d_to="2026-12-31"))
    assert rep.rows
    path = F.backup_database("libsql")
    c = sqlite3.connect(path)
    try:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()


def test_turso_settings_from_env(monkeypatch):
    from elhagry_core import engine as E
    for k in ("ELHAGRY_TURSO_URL", "ELHAGRY_TURSO_TOKEN", "ELHAGRY_TURSO_SYNC_SECONDS", "ELHAGRY_DB_DRIVER"):
        monkeypatch.delenv(k, raising=False)
    assert not E.using_turso() and E.db_driver() == "sqlite3" and E.enable_wal() in ("wal", "delete")
    monkeypatch.setenv("ELHAGRY_TURSO_URL", " libsql://x-y.turso.io ")
    monkeypatch.setenv("ELHAGRY_TURSO_TOKEN", "t")
    monkeypatch.setenv("ELHAGRY_TURSO_SYNC_SECONDS", "bad")
    assert E.turso_settings() == ("libsql://x-y.turso.io", "t", E.TURSO_SYNC_SECONDS_DEFAULT)
    assert E.using_turso() and E.db_driver() == "libsql" and E.enable_wal() == "libsql"


class _FakeLibsql:
    """بديل libsql.connect: يسجل المعاملات ويرمي ValueError كما تفعل المكتبة عند فشل المزامنة الأولى."""

    def __init__(self, error=None):
        self.error, self.calls = error, []

    def connect(self, path, **kw):
        self.calls.append((path, kw))
        if self.error:
            raise ValueError(self.error)
        return object()


def test_turso_values_are_cleaned(monkeypatch):
    from elhagry_core import engine as E
    monkeypatch.setenv("ELHAGRY_TURSO_URL", '  "my-db-org.turso.io/"\n')
    monkeypatch.setenv("ELHAGRY_TURSO_TOKEN", " 'Bearer abc.def' ")
    monkeypatch.setenv("ELHAGRY_TURSO_SYNC_SECONDS", "  ")
    assert E.turso_settings() == ("libsql://my-db-org.turso.io", "abc.def", E.TURSO_SYNC_SECONDS_DEFAULT)
    monkeypatch.setenv("ELHAGRY_TURSO_SYNC_SECONDS", "-5")
    assert E.turso_settings()[2] == 0.0


def test_replica_open_creates_parent_and_passes_clean_values(tmp_path):
    from elhagry_core import engine as E
    fake = _FakeLibsql()
    path = str(tmp_path / "new" / "dir" / "accounting.turso.db")
    E._open_turso_replica(fake, path, "libsql://db-org.turso.io", "tok")
    assert os.path.isdir(os.path.dirname(path))
    assert fake.calls == [(path, {"sync_url": "libsql://db-org.turso.io", "auth_token": "tok"})]


@pytest.mark.parametrize("err, hint", [
    ("sync error: failed to pull db export: status=401 Unauthorized SECRET-TOKEN", "ELHAGRY_TURSO_TOKEN"),
    ("sync error: failed to pull db export: status=404 Not Found, error=Host not found", "ELHAGRY_TURSO_URL"),
    ("connection reset", "الشبكة"),
])
def test_connect_errors_are_explained_without_the_token(tmp_path, monkeypatch, err, hint):
    from elhagry_core import engine as E
    monkeypatch.setattr(E.time, "sleep", lambda s: None)
    fake = _FakeLibsql(err)
    with pytest.raises(E.TursoConnectError) as ei:
        E._open_turso_replica(fake, str(tmp_path / "r.db"), "libsql://db-org.turso.io", "SECRET-TOKEN")
    assert hint in str(ei.value) and "SECRET-TOKEN" not in str(ei.value) and len(fake.calls) == 2


@pytest.mark.parametrize("url, token, hint", [("libsql://db-org.turso.io", "", "ELHAGRY_TURSO_TOKEN"),
                                              ("libsql://bad host", "t", "ELHAGRY_TURSO_URL")])
def test_bad_settings_stop_before_calling_libsql(tmp_path, url, token, hint):
    from elhagry_core import engine as E
    fake = _FakeLibsql()
    with pytest.raises(E.TursoConnectError, match=hint):
        E._open_turso_replica(fake, str(tmp_path / "r.db"), url, token)
    assert fake.calls == []


def test_plain_local_file_is_set_aside_never_deleted(tmp_path):
    from elhagry_core import engine as E
    path = tmp_path / "accounting.turso.db"
    path.write_bytes(b"plain sqlite")
    fake = _FakeLibsql()
    E._open_turso_replica(fake, str(path), "libsql://db-org.turso.io", "t")
    kept = [p for p in os.listdir(tmp_path) if p.startswith("accounting.turso.db.not-replica-")]
    assert not path.exists() and len(kept) == 1 and (tmp_path / kept[0]).read_bytes() == b"plain sqlite"
    path.write_bytes(b"replica")
    (tmp_path / "accounting.turso.db-info").write_text("{}")
    E._open_turso_replica(fake, str(path), "libsql://db-org.turso.io", "t")         # نسخة حقيقية: تبقى
    E._open_turso_replica(fake, str(tmp_path / "x.db"), "libsql://db-org.turso.io", "t", first=False)
    assert path.read_bytes() == b"replica"
