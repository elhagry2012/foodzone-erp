# -*- coding: utf-8 -*-
"""مرجع Sales Manager كمرجع دقيق للسطور المستوردة: Net Cost سطر المرجع المطابق (رقم الفاتورة بعد التطبيع + الصنف،
وبالتاريخ عند التعدد)، والمندوب والقناة من المرجع لنفس الفاتورة بأسماء موحدة؛ وفواتير النظام الجديدة بتكلفة الصرف كما هي.
نفس المعادلات لكل السطور: Sales Amount = QNT × Price، COGS = QNT × Net Cost، Profit = Price − Net Cost، GP = Sales − COGS."""
from datetime import datetime

import pytest

from conftest import buy, sell

P = dict(d_from="2026-01-01", d_to="2026-12-31")
HEAD = ["Salesman Name", "Channel", "CUSTOMER CODE", "DISTRIBUTOR SKU CODE", "PRODUCT DESCRIPTION", "SALES TYPE",
        "INVOICE DATE", "QNT", "Price", "Sales Amount", "INVOICE_NO", "Net Cost", "COGS"]


def _hw_invoice(conn, no, d, party, sub):
    conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                 "total_amount, paid_amount, status, invoice_no, source_type) VALUES (?,?,?,?,?,?,0,'مفتوحة',?,"
                 "'HansaWorld')", (d, party[0], party[1], sub, sub * .15, sub * 1.15, no))


def _deld(conn, n, item, d, party, qty, no):
    conn.execute("INSERT INTO hw_item_history (row_key, item_code, item_name, unit, move_date, move_type, reference, "
                 "party_code, is_duplicate, qty, balance, link_doc_type, link_doc_no, src_row) "
                 "VALUES (?,?,?,?,?,'Deld',?,?,0,?,0,'INV',?,?)", (f"m{n}", item, item, "KG", d, f"D{n}", party, qty, no, n))


def _ref(conn, no, code, sku, d, qty, amt, cost, salesman=None, channel=None):
    conn.execute("INSERT INTO hw_sales_ref_lines (invoice_no, customer_code, sku, description, sales_type, invoice_date, "
                 "qty, price, amount, net_cost, cogs, uom, salesman, channel, src_file) "
                 "VALUES (?,?,?,?,'REGULAR',?,?,?,?,?,?,'KG',?,?,'t.xlsx')",
                 (no, code, sku, sku, d, qty, amt / qty, amt, cost, qty * cost, salesman, channel))


def _rows(F, no):
    rep = F.run_report("sales_mgr", dict(P))
    idx = {h: i for i, (h, _) in enumerate(rep.columns)}
    return [dict(zip(idx, r)) for r in rep.rows if str(r[idx["INVOICE_NO"]]) == no], rep


@pytest.fixture
def ref_world(world):
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        conn.execute("INSERT INTO sales_reps (name) VALUES ('مصطفى')")
        _hw_invoice(conn, "10004001", "2026-08-01", cust, 300)
        _deld(conn, 1, "ELH-T1", "2026-08-01", cust[0], -10, "10004001")
        _ref(conn, "INV-0010004001", cust[0], "ELH-T1", "2026-08-01", 10, 300, 21.5, "Mostafa ", "عملاء مطاعم")
        # نفس الفاتورة والصنف بتاريخين (تصدير مكرر): يُختار سطر تاريخ الفاتورة
        _hw_invoice(conn, "10004002", "2026-08-02", cust, 200)
        _deld(conn, 2, "ELH-T1", "2026-08-02", cust[0], -10, "10004002")
        _ref(conn, "10004002", cust[0], "ELH-T1", "2026-07-15", 10, 200, 99.0, "Waleed Ismail")
        _ref(conn, "10004002", cust[0], "ELH-T1", "2026-08-02", 10, 200, 17.25, "Waleed Ismail")
    return world


def test_imported_line_uses_matching_reference_net_cost(ref_world):
    F = ref_world["F"]
    rows, rep = _rows(F, "10004001")
    assert len(rows) == 1
    r = rows[0]
    assert r["Net Cost"] == pytest.approx(21.5)
    assert r["QNT"] == pytest.approx(10) and r["Sales Amount"] == pytest.approx(300)
    assert r["Price"] == pytest.approx(r["Sales Amount"] / r["QNT"])                      # Sales = QNT × Price
    assert r["COGS"] == pytest.approx(r["QNT"] * r["Net Cost"])                          # COGS = QNT × Net Cost
    assert r["Profit"] == pytest.approx(r["Price"] - r["Net Cost"])                      # Profit = Price − Net Cost
    assert r["GP"] == pytest.approx(r["Sales Amount"] - r["COGS"])                       # GP = Sales − COGS
    assert any("سطر Sales Manager المطابق" in n for n in rep.notes)
    rows2, _ = _rows(F, "10004002")
    assert rows2[0]["Net Cost"] == pytest.approx(17.25)                                  # سطر نفس تاريخ الفاتورة


def test_salesman_and_channel_from_reference_with_mapping(ref_world):
    F = ref_world["F"]
    r = _rows(F, "10004001")[0][0]
    assert r["Salesman Name"] == "Mostafa" and r["Channel"] == "عملاء مطاعم"            # اسم المرجع بلا مسافات
    assert dict((n, c) for n, _, c in F.sales_ref_salesmen())["Mostafa"] == "Mostafa"
    F.save_sales_ref_rep_aliases({"Mostafa": "مصطفى", "Waleed Ismail": ""})
    assert _rows(F, "10004001")[0][0]["Salesman Name"] == "مصطفى"                       # موحد مع مندوب النظام
    assert _rows(F, "10004002")[0][0]["Salesman Name"] == "Waleed Ismail"                # غير مربوط: اسم المرجع
    rep = F.run_report("sales_mgr", dict(P, rep="مصطفى"))
    assert {str(r[17]) for r in rep.rows} == {"10004001"}                                # فلتر المندوب بالاسم الموحد


def test_new_system_invoice_keeps_posting_cost_and_rep(ref_world):
    F, cust, supp = ref_world["F"], ref_world["cust"], ref_world["supp"]
    buy(F, supp, "ELH-T1", 50, 8, d="2026-09-01")
    iid, _d, _o = sell(F, cust, "ELH-T1", 5, 20, d="2026-09-02")
    with F.db() as conn:
        no, line_cost = conn.execute("SELECT h.invoice_no, l.unit_cost FROM sales_invoices h JOIN sales_invoice_lines l "
                                     "ON l.invoice_id=h.invoice_id WHERE h.invoice_id=?", (iid,)).fetchone()
        _ref(conn, no, cust[0], "ELH-T1", "2026-09-02", 5, 100, 77.0, "Mostafa")       # رقم مطابق صدفةً: يُتجاهل
    rows, _ = _rows(F, str(no))
    assert rows and rows[0]["Net Cost"] == pytest.approx(line_cost)                       # تكلفة الصرف وقت الترحيل
    assert rows[0]["Salesman Name"] != "Mostafa"


def test_reimport_fills_salesman_without_rewriting(world, tmp_path):
    from openpyxl import Workbook
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        _hw_invoice(conn, "10004010", "2026-08-05", cust, 100)
        _ref(conn, "10004010", cust[0], "ELH-T1", "2026-08-05", 4, 100, 20.0)            # مرجع قديم بلا مندوب
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales Report"
    ws.append(HEAD)
    ws.append(["Ahmed Ramdan", "عملاء جملة", cust[0], "ELH-T1", "x", "REGULAR", datetime(2026, 8, 5), 9, 50, 450,
               10004010, 33.0, 297])                                                     # أرقام مختلفة: لا تُكتب
    path = str(tmp_path / "ref.xlsx")
    wb.save(path)
    res = F.import_sales_report_reference(path, "ref.xlsx")
    assert res["skipped"] == 1 and res["added"] == 0 and res["enriched"] == 1
    with F.db() as conn:
        row = conn.execute("SELECT qty, amount, net_cost, salesman, channel FROM hw_sales_ref_lines "
                           "WHERE invoice_no='10004010'").fetchall()
    assert row == [(4, 100, 20.0, "Ahmed Ramdan", "عملاء جملة")]
