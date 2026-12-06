# -*- coding: utf-8 -*-
"""مشغلات سجل التدقيق متوافقة مع SQLite و libSQL/Turso: نص SQL أساسي، كل عبارة مستقلة، لا أوامر هيكلية مع كل تشغيل،
وفشل مشغّل واحد (ValueError من libsql أو خطأ SQLite) لا يوقف init_db: يُسجَّل، ويبقى المشغّل السابق، ويظهر في الفحص."""
import sqlite3

import pytest


class _Flaky:
    """اتصال يرمي ValueError (كما تفعل libsql) عند إنشاء مشغّل بعينه، ويمرر كل شيء آخر للاتصال الحقيقي."""

    def __init__(self, conn, bad_name, exc=ValueError):
        self._conn, self.bad, self.exc, self.ddl = conn, bad_name, exc, []

    def execute(self, sql, params=()):
        head = " ".join(sql.split()[:3])
        if head.startswith(("CREATE TRIGGER", "DROP TRIGGER")):
            self.ddl.append(head)
        if sql.startswith(f"CREATE TRIGGER {self.bad} ") and "localtime" not in sql:   # النص الجديد فقط يفشل
            raise self.exc("SQL parse error: unsupported expression (simulated libsql)")
        return self._conn.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _triggers(conn):
    return dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall())


def test_trigger_sql_is_portable(erp):
    from elhagry_core import audit as A
    F = erp
    with F.db() as conn:
        trg = _triggers(conn)
        for name, sql in trg.items():
            if name.startswith("audit_"):
                assert "localtime" not in sql and "WHEN 1 " not in sql and "audit_hash" not in sql, name
        for t in A.AUDITED:
            for name, sql in A.trigger_sql(conn, t).items():
                assert " ".join(trg[name].split()) == " ".join(sql.split())


def test_reinit_runs_no_trigger_ddl_when_unchanged(erp):
    from elhagry_core import audit as A
    F = erp
    with F.db() as conn:
        spy = _Flaky(conn, "nothing")
        A._create_triggers(spy)
        assert spy.ddl == [] and A.TRIGGER_ERRORS == []


@pytest.mark.parametrize("exc", [ValueError, sqlite3.OperationalError])
def test_one_failing_trigger_does_not_block_init(erp, exc, monkeypatch):
    from elhagry_core import audit as A
    F = erp
    old_sql = ("CREATE TRIGGER audit_inventory_u AFTER UPDATE ON inventory WHEN OLD.item_name IS NOT NEW.item_name "
               "BEGIN INSERT INTO audit_log (logged_at, action, doc_type, table_name, doc_ref) VALUES "
               "(strftime('%Y-%m-%d %H:%M:%S','now','localtime'), 'تعديل', 'صنف', 'inventory', OLD.item_code); END")
    with F.db() as conn:   # نسخة أقدم من المشغّل موجودة في القاعدة (تحتاج تحديثاً)
        conn.execute("DROP TRIGGER audit_inventory_u")
        conn.execute(old_sql)
        conn.execute("DROP TRIGGER audit_sales_reps_d")
    with F.db() as conn:
        flaky = _Flaky(conn, "audit_inventory_u", exc)
        A._create_triggers(flaky)                     # لا يرمي
        trg = _triggers(conn)
    assert [n for n, _ in A.TRIGGER_ERRORS] == ["audit_inventory_u"]
    assert " ".join(trg["audit_inventory_u"].split()) == " ".join(old_sql.split())   # المشغّل السابق باقٍ
    assert "audit_sales_reps_d" in trg                # بقية المشغلات أُنشئت رغم الفشل
    assert {"audit_log_no_update", "audit_log_no_delete"} <= set(trg)
    # التسجيل ما زال يعمل على الجداول الأخرى
    code = F.save_partner_record("customer", None, "عميل فحص التدقيق")
    with F.db() as conn:
        conn.execute("UPDATE business_partners SET phone = '0500000000' WHERE partner_code = ?", (code,))
        n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE table_name='business_partners'").fetchone()[0]
    assert n >= 1
    assert F.verify_audit_chain()[0]


def test_init_db_survives_failure_and_reports_missing(erp, monkeypatch):
    from elhagry_core import audit as A, engine as E
    F = erp
    real_connect = E._connect

    def flaky_connect(*a, **k):
        return _Flaky(real_connect(*a, **k), "audit_users_d")

    with F.db() as conn:
        conn.execute("DROP TRIGGER audit_users_d")
    monkeypatch.setattr(E, "_connect", flaky_connect)
    F.init_db()                                       # لا يتوقف التشغيل
    monkeypatch.setattr(E, "_connect", real_connect)
    assert ("audit_users_d" in dict(A.TRIGGER_ERRORS))
    missing = F.missing_audit_triggers()
    assert [n for n, _ in missing] == ["audit_users_d"] and "simulated libsql" in missing[0][1]
    F.init_db()                                       # التهيئة التالية تصلحه
    assert F.missing_audit_triggers() == [] and A.TRIGGER_ERRORS == []


def test_fresh_init_on_libsql_driver(tmp_path, monkeypatch):
    pytest.importorskip("libsql")
    from elhagry_core import engine as E
    import elhagry_core as F
    from elhagry_core import audit as A
    monkeypatch.setenv("ELHAGRY_DB_DRIVER", "libsql")
    monkeypatch.delenv("ELHAGRY_TURSO_URL", raising=False)
    monkeypatch.setattr(E, "DB_FILE", str(tmp_path / "fresh.db"))
    F.init_db()
    F.init_db()
    assert A.TRIGGER_ERRORS == [] and F.missing_audit_triggers() == []
