# -*- coding: utf-8 -*-
"""مرجع Sales Report المستورد (manage sales.xlsx) كخط استرجاع لتقرير مدير المبيعات: يُكمل أصناف وكميات وNet Cost فواتير
HansaWorld بلا حركات أصناف (نفس الرقم ونفس العميل وإجمالي مطابق) وتكلفة الأصناف بلا أي مصدر، ولا يُعزل إلا ما لا يوجد في
أي مصدر؛ والاستيراد تدريجي ولا يغيّر أي مستند."""
import os
import time

import pytest

from conftest import ROOT

APP = os.path.join(ROOT, "streamlit_app.py")
HEAD = ["Salesman Name", "CUSTOMER CODE", "CUSTOMER NAME", "DISTRIBUTOR SKU CODE", "PRODUCT DESCRIPTION", "SALES TYPE",
        "INVOICE DATE", "QNT", "Price", "Sales Amount", "INVOICE_NO", "Net Cost", "Profit", "GP", "GP%", "GPM%", "COGS"]
COLS = ["Salesman Name", "Channel", "CUSTOMER CODE", "CUSTOMER NAME", "DISTRIBUTOR SKU CODE", "PRODUCT DESCRIPTION",
        "SKU DES", "CAT", "Main CAT", "SALES TYPE", "INVOICE DATE", "YEAR", "MONTH", "UOM", "QNT", "Price", "Sales Amount",
        "INVOICE_NO", "Net Cost", "Profit", "GP", "GP%", "GPM%", "COGS"]
C = {h: i for i, h in enumerate(COLS)}
P = dict(d_from="2026-01-01", d_to="2026-12-31")


def _line(code, sku, typ, d, qty, amt, no, cost):
    from datetime import datetime
    r = dict.fromkeys(HEAD)
    r.update({"CUSTOMER CODE": code, "DISTRIBUTOR SKU CODE": sku, "SALES TYPE": typ,
              "INVOICE DATE": datetime.strptime(d, "%Y-%m-%d"), "QNT": qty, "Sales Amount": amt,
              "INVOICE_NO": int(no), "Net Cost": cost, "Price": round(amt / qty, 2) if qty else None})
    return [r[h] for h in HEAD]


def _workbook(path, sheets):
    from openpyxl import Workbook
    wb = Workbook()
    pv = wb.active
    pv.title = "Sheet4"
    pv.append(["Sum of Sales Amount", "Column Labels"])     # شيت Pivot بلا ترويسة Sales Report: يُتجاهل
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        ws.append(HEAD)
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


def _hw_invoice(conn, no, d, party, sub):
    conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                 "total_amount, paid_amount, status, invoice_no, source_type) VALUES (?,?,?,?,?,?,0,'مفتوحة',?,"
                 "'HansaWorld')", (d, party[0], party[1], sub, sub * .15, sub * 1.15, no))


def _deld(conn, n, item, d, party, qty, no):
    conn.execute("INSERT INTO hw_item_history (row_key, item_code, item_name, unit, move_date, move_type, reference, "
                 "party_code, is_duplicate, qty, balance, link_doc_type, link_doc_no, src_row) "
                 "VALUES (?,?,?,?,?,'Deld',?,?,0,?,0,'INV',?,?)", (f"k{n}", item, item, "KG", d, f"D{n}", party, qty, no, n))


@pytest.fixture
def ref_world(world, tmp_path):
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        conn.execute("INSERT INTO inventory (item_code, item_name, unit, opening_qty, opening_cost, quantity, cost_price) "
                     "VALUES ('ELH-T3','صنف بلا تكلفة','KG',0,0,0,0)")
        _hw_invoice(conn, "10003201", "2026-08-01", cust, 400)    # في المرجع: صنفان
        _hw_invoice(conn, "10003202", "2026-08-02", cust, 50)     # في المرجع لعميل آخر: لا يُقبل
        _hw_invoice(conn, "10003203", "2026-08-03", cust, 999)    # في المرجع بإجمالي مختلف: لا يُقبل
        _hw_invoice(conn, "10003204", "2026-08-04", cust, 90)     # غير موجود في المرجع: يبقى معزولاً
        _hw_invoice(conn, "10003205", "2026-08-05", cust, 120)    # مربوط بتسليم Deld لصنف بلا تكلفة
        _deld(conn, 1, "ELH-T3", "2026-08-05", cust[0], -10, "10003205")
    x = _workbook(str(tmp_path / "manage sales.xlsx"), [
        ("Sales Report", [
            _line(cust[0], "ELH-T1", "REGULAR", "2026-08-01", 10, 300.004, "10003201", 20),
            _line(cust[0], "ELH-T2", "REGULAR", "2026-08-01", 5, 100, "10003201", 15),
            _line("C7777", "ELH-T1", "REGULAR", "2026-08-02", 2, 50, "10003202", 20),
            _line(cust[0], "ELH-T1", "REGULAR", "2026-08-03", 10, 500, "10003203", 20),
            _line("C0100", "ELH-T3", "REGULAR", "2026-07-01", 4, 44, "10003100", 9),       # تكلفة الصنف قبل البيع
            _line("C0100", "ELH-T3", "REGULAR", "2026-09-01", 4, 48, "10003300", 11),      # بعد البيع: لا تُستخدم
        ] + [[None] * len(HEAD)] * 3),
        ("10", [_line(cust[0], "ELH-T1", "REGULAR", "2026-08-01", 99, 400, "10003201", 1)]),   # تكرار: أول شيت يفوز
    ])
    return F, cust, x


def test_reference_completes_lines_and_isolates_only_what_is_missing(ref_world):
    F, cust, x = ref_world
    before = F.run_report("sales_mgr", P).total[C["Sales Amount"]]
    res = F.import_sales_report_reference(x)
    assert (res["invoices"], res["added"], res["skipped"], res["lines"]) == (5, 5, 0, 6)
    rep = F.run_report("sales_mgr", P)
    g = lambda r, h: r[C[h]]   # noqa: E731
    by = {}
    for r in rep.rows:
        by.setdefault(g(r, "INVOICE_NO"), []).append(r)
    assert [(g(r, "DISTRIBUTOR SKU CODE"), g(r, "QNT"), g(r, "Sales Amount"), g(r, "Net Cost"), g(r, "COGS"))
            for r in by["10003201"]] == [("ELH-T1", 10, 300, 20, 200), ("ELH-T2", 5, 100, 15, 75)]
    for no in ("10003202", "10003203", "10003204"):        # عميل مختلف / إجمالي مختلف / غير موجود: معزولة بتنبيه
        (r,) = by[no]
        assert g(r, "QNT") is None and g(r, "COGS") is None and g(r, "GP") is None
        assert any(no in a for a in rep.alerts)
    (t3,) = by["10003205"]                                   # صنف بلا تكلفة بأي مصدر: Net Cost المرجع الأقرب قبل البيع
    assert (g(t3, "DISTRIBUTOR SKU CODE"), g(t3, "QNT"), g(t3, "Net Cost"), g(t3, "COGS")) == ("ELH-T3", 10, 9, 90)
    assert rep.total[C["Sales Amount"]] == pytest.approx(before)   # إجمالي المبيعات لا يتغير أبداً
    assert any("مرجع Sales Report" in n and "1 فاتورة" in n for n in rep.notes)
    assert any("مرجع Sales Report المستورد (5 فاتورة حتى 2026-09-01)" in a for a in rep.alerts)


def test_import_is_incremental_and_touches_no_documents(ref_world, tmp_path):
    F, cust, x = ref_world
    with F.db() as conn:
        docs = conn.execute("SELECT COUNT(*), SUM(subtotal) FROM sales_invoices").fetchone()
        gl = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()
    F.import_sales_report_reference(x)
    again = F.import_sales_report_reference(x)
    assert (again["added"], again["skipped"], again["lines"]) == (0, 5, 0)   # لا تكرار ولا إعادة كتابة
    newer = _workbook(str(tmp_path / "newer.xlsx"), [("Sales Report", [
        _line(cust[0], "ELH-T1", "REGULAR", "2026-08-04", 3, 90, "10003204", 20),              # فاتورة جديدة: تُضاف
        _line(cust[0], "ELH-T1", "REGULAR", "2026-08-01", 13, 400, "10003201", 25)])])        # موجودة: تبقى كما هي
    res = F.import_sales_report_reference(newer)
    assert (res["added"], res["skipped"]) == (1, 1)
    rep = F.run_report("sales_mgr", P)
    rows = {r[C["INVOICE_NO"]]: r for r in rep.rows}
    assert rows["10003204"][C["QNT"]] == 3 and rows["10003204"][C["Net Cost"]] == 20
    assert [r[C["Net Cost"]] for r in rep.rows if r[C["INVOICE_NO"]] == "10003201"] == [20, 15]
    assert F.import_sales_report_reference(newer, replace=True)["replaced"] == 2   # الاستبدال بطلب صريح فقط
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*), SUM(subtotal) FROM sales_invoices").fetchone() == docs
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone() == gl
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE table_name='hw_sales_ref_lines'").fetchone()[0] == 0


def test_alert_says_reference_not_imported_yet(ref_world):
    F, *_ = ref_world
    rep = F.run_report("sales_mgr", P)
    assert any("لم يُستورد مرجع Sales Report بعد" in a for a in rep.alerts)


def test_import_center_has_reference_tab(ref_world):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    F, *_ = ref_world
    F.import_sales_report_reference(ref_world[2])
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "import"
    at.run()
    assert not at.exception
    assert any("مرجع Sales Report" in t.label for t in at.tabs)
    assert any("5" in i.value and "2026-09-01" in i.value for i in at.info)
