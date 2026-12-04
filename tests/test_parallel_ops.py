# -*- coding: utf-8 -*-
"""التشغيل المتوازي على خادم مشترك: WAL وإعدادات الاتصال، القراءة أثناء كتابة مستخدم آخر، نسخ احتياطية مستقلة، وتتبع
منشئ الفواتير والسندات والقيود دون المساس بالمستندات القديمة ودون ضجيج في سجل التدقيق."""
import ast
import os
import sqlite3
import tempfile
import time

import pytest

from conftest import ROOT, buy, sell

APP = os.path.join(ROOT, "streamlit_app.py")
D = "2026-03-01"
# WAL ومزامنة القرص وحجم الصفحة إعدادات SQLite المحلي فقط (مع Turso/libsql تديرها Turso)
sqlite_only = pytest.mark.skipif(os.environ.get("ELHAGRY_DB_DRIVER", "").lower() == "libsql",
                                 reason="إعداد خاص بـ SQLite المحلي")


@sqlite_only
def test_wal_and_connection_settings(erp):
    F = erp
    with F.db() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1          # NORMAL
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert F.enable_wal() == "wal"                                            # آمن للتكرار


def test_readers_are_not_blocked_by_a_writer(world):
    F = world["F"]
    from elhagry_core import engine as E
    writer = sqlite3.connect(F.DB_FILE)
    E._register_functions(writer)                                             # مثل اتصالات البرنامج (دوال التدقيق)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE inventory SET item_name='تعديل لم يُحفظ' WHERE item_code='ELH-T1'")
        t = time.time()
        with F.db() as conn:                                                  # مستخدم آخر يقرأ أثناء الكتابة
            name = conn.execute("SELECT item_name FROM inventory WHERE item_code='ELH-T1'").fetchone()[0]
        assert name == "صنف أول" and time.time() - t < 2                      # لا انتظار ولا رؤية لغير المحفوظ
    finally:
        writer.rollback()
        writer.close()


def test_backup_is_a_standalone_consistent_file(world):
    F = world["F"]
    path = F.backup_database("test")
    assert not os.path.exists(path + "-wal")
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM business_partners").fetchone()[0] >= 2
    finally:
        conn.close()


def test_creator_is_recorded_for_invoices_vouchers_and_journals(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    F.set_current_user("ahmad", "web")
    try:
        pid = buy(F, supp, "ELH-T1", 10, 5, d=D)
        sid, _, _ = sell(F, cust, "ELH-T1", 2, 9, d=D)
        vid = F.save_voucher("قبض", D, "صندوق نقدية الرياض", F.CAT_PARTNER, cust, 5, ("sales", sid))
        with F.db() as conn:
            accs = [r[0] for r in conn.execute("SELECT account_code FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                               "ORDER BY account_code LIMIT 2")]
            audit_before = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        eid, _ = F.save_journal(D, "قيد", [(accs[0], "أ", 10.0, 0.0, ""), (accs[1], "ب", 0.0, 10.0, "")])
    finally:
        F.set_current_user("tester", "test")
    with F.db() as conn:
        got = [conn.execute(f"SELECT created_by FROM {t} WHERE {k}=?", (i,)).fetchone()[0] for t, k, i in (
            ("purchase_invoices", "purchase_id", pid), ("sales_invoices", "invoice_id", sid),
            ("cash_transactions", "trans_id", vid), ("journal_entries", "entry_id", eid))]
        assert got == ["ahmad"] * 4
        # تعبئة المنشئ بعد الإضافة لا تُسجَّل «تعديلاً» في سجل التدقيق
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE changed_fields LIKE '%created_by%'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == audit_before
        # التعديل اللاحق لا يغيّر المنشئ
        conn.execute("UPDATE sales_invoices SET notes='ملاحظة' WHERE invoice_id=?", (sid,))
        assert conn.execute("SELECT created_by FROM sales_invoices WHERE invoice_id=?", (sid,)).fetchone()[0] == "ahmad"


def test_upgrade_keeps_old_documents_untouched(tmp_path):
    from elhagry_core import engine as E
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    E._register_functions(conn)
    conn.execute("CREATE TABLE sales_invoices (invoice_id INTEGER PRIMARY KEY, invoice_no TEXT, subtotal REAL)")
    conn.execute("INSERT INTO sales_invoices (invoice_no, subtotal) VALUES ('OLD-1', 100)")
    E.ensure_created_by(conn)
    E.ensure_created_by(conn)                                                 # آمن للتكرار
    assert conn.execute("SELECT invoice_no, subtotal, created_by FROM sales_invoices").fetchone() == ("OLD-1", 100, None)
    conn.execute("INSERT INTO sales_invoices (invoice_no, subtotal) VALUES ('NEW-1', 50)")
    assert conn.execute("SELECT created_by FROM sales_invoices WHERE invoice_no='NEW-1'").fetchone()[0] == E.CREATED_BY_PENDING
    E.stamp_created_by(conn)                                                  # ما يفعله db() قبل الحفظ
    assert conn.execute("SELECT created_by FROM sales_invoices WHERE invoice_no='NEW-1'").fetchone()[0] == "النظام"
    assert conn.execute("SELECT created_by FROM sales_invoices WHERE invoice_no='OLD-1'").fetchone()[0] is None
    conn.close()
    assert E.created_by_label(None) == E.CREATED_BY_UNKNOWN and E.created_by_label("momar") == "momar"


@sqlite_only
def test_restore_aligns_page_size_for_wal(world):
    """استعادة ملف بحجم صفحة مختلف إلى قاعدة WAL (كان سيفشل) تنجح وتعيد بياناته."""
    F = world["F"]
    src = ast.parse(open(APP, encoding="utf-8").read())
    fn = next(n for n in src.body if isinstance(n, ast.FunctionDef) and n.name == "_restore_db")
    ns = dict(F=F, sqlite3=sqlite3, tempfile=tempfile, os=os, REQUIRED_TABLES={"business_partners", "sales_invoices"})
    exec(compile(ast.Module(body=[fn], type_ignores=[]), APP, "exec"), ns)
    old = F.backup_database("for_restore")
    small = old + ".1024.db"
    c = sqlite3.connect(old)
    c.execute("PRAGMA page_size = 1024")
    c.execute(f"VACUUM INTO '{small}'")
    c.close()
    c = sqlite3.connect(small)
    assert c.execute("PRAGMA page_size").fetchone()[0] == 1024
    c.close()
    with F.db() as conn:
        conn.execute("UPDATE business_partners SET name='بعد النسخة' WHERE partner_code=?", (world["cust"][0],))
    ns["_restore_db"](open(small, "rb").read())
    with F.db() as conn:
        assert conn.execute("SELECT name FROM business_partners WHERE partner_code=?",
                            (world["cust"][0],)).fetchone()[0] == world["cust"][1]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_registers_show_creator(world):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    F, cust = world["F"], world["cust"]
    F.set_current_user("ahmad", "web")
    try:
        with F.db() as conn:
            conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                         "total_amount, paid_amount, status, invoice_no) VALUES (date('now'),?,?,10,1.5,11.5,0,'مفتوحة','N1')",
                         cust)
            conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                         "total_amount, paid_amount, status, invoice_no, created_by) VALUES "
                         "(date('now'),?,?,10,1.5,11.5,0,'مفتوحة','OLD','')", cust)
            conn.execute("UPDATE sales_invoices SET created_by=NULL WHERE invoice_no='OLD'")   # مستند قديم بلا منشئ
    finally:
        F.set_current_user("tester", "test")
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "sales"
    at.session_state["flow_view_sales"] = "inv"
    at.run()
    assert not at.exception
    frames = [df.value for df in at.dataframe if "أنشأها" in getattr(df.value, "columns", [])]
    assert frames, "عمود «أنشأها» غير ظاهر في سجل الفواتير"
    who = dict(zip(frames[0]["رقم الفاتورة"].astype(str), frames[0]["أنشأها"]))
    assert who["N1"] == "ahmad" and who["OLD"] == F.CREATED_BY_UNKNOWN
