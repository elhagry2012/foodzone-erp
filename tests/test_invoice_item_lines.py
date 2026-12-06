# -*- coding: utf-8 -*-
"""بنود فواتير HansaWorld المستوردة بالإجمالي عند فتحها من كشف الحساب: تُعرض من مرجع Sales Report أو حركات الأصناف
بنفس رقم الفاتورة (بعد تطبيع البادئات والمسافات والأصفار البادئة) ونفس الطرف، ومجموعها = قيمة الفاتورة؛ عرض فقط."""


def _inv(conn, no, party, sub, table="sales"):
    if table == "sales":
        conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                     "total_amount, paid_amount, status, invoice_no, source_type) VALUES ('2026-08-01',?,?,?,?,?,0,"
                     "'مفتوحة',?,'HansaWorld')", (party[0], party[1], sub, sub * .15, sub * 1.15, no))
        return conn.execute("SELECT MAX(invoice_id) FROM sales_invoices").fetchone()[0]
    conn.execute("INSERT INTO purchase_invoices (purchase_date, supplier_code, supplier_name, subtotal, vat_amount, "
                 "total_amount, paid_amount, status, invoice_no, source_type) VALUES ('2026-08-01',?,?,?,?,?,0,"
                 "'مفتوحة',?,'HansaWorld')", (party[0], party[1], sub, sub * .15, sub * 1.15, no))
    return conn.execute("SELECT MAX(purchase_id) FROM purchase_invoices").fetchone()[0]


def _move(conn, n, mtype, dtype, item, party, qty, no):
    conn.execute("INSERT INTO hw_item_history (row_key, item_code, item_name, unit, move_date, move_type, reference, "
                 "party_code, is_duplicate, qty, balance, link_doc_type, link_doc_no, src_row) "
                 "VALUES (?,?,?,'KG','2026-08-01',?,?,?,0,?,0,?,?,?)", (f"k{n}", item, item, mtype, f"R{n}", party, qty,
                                                                         dtype, no, n))


def _ref(conn, no, code, sku, qty, amount):
    conn.execute("INSERT INTO hw_sales_ref_lines (invoice_no, customer_code, sku, description, sales_type, "
                 "invoice_date, qty, price, amount, uom) VALUES (?,?,?,?,'REGULAR','2026-08-01',?,?,?,'KG')",
                 (no, code, sku, sku, qty, amount / qty, amount))


def test_norm_doc_no():
    from elhagry_core.engine import norm_doc_no
    assert norm_doc_no("INV-0010000123") == norm_doc_no(" 10000123 ") == norm_doc_no("inv 10000123") == "10000123"
    assert norm_doc_no("PINV25000001") == "25000001"
    assert norm_doc_no("ABC-12") == "ABC-12"


def test_lines_from_reference_moves_and_receipts(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    with F.db() as conn:
        a = _inv(conn, "10003201", cust, 400)
        _ref(conn, "INV 0010003201", cust[0], "T1", 10, 300)     # رقم بصيغة مختلفة: يُطابق بعد التطبيع
        _ref(conn, "10003201", cust[0], "T2", 5, 100)
        b = _inv(conn, "10003202", cust, 120)
        _ref(conn, "10003202", "C7777", "T1", 2, 120)              # عميل آخر: لا يُقبل
        _move(conn, 1, "Deld", "INV", "T1", cust[0], -4, "010003202")
        _move(conn, 2, "Deld", "INV", "T1", cust[0], -2, "10003202")
        c = _inv(conn, "10003203", cust, 90)                       # لا حركة مطابقة
        p = _inv(conn, "PINV-25000009", supp, 200, "purchase")
        _move(conn, 3, "G.Rec.", "PINV", "T2", supp[0], 8, "25000009")
        paid = conn.execute("SELECT status, paid_amount FROM sales_invoices WHERE invoice_id=?", (a,)).fetchone()

    r = F.invoice_item_lines("sales", a)
    assert [x["sku"] for x in r["rows"]] == ["T1", "T2"] and r["exact"]
    assert [x["subtotal"] for x in r["rows"]] == [300, 100] and [x["price"] for x in r["rows"]] == [30, 20]
    assert round(sum(x["vat"] for x in r["rows"]), 2) == 60 and round(sum(x["total"] for x in r["rows"]), 2) == 460

    r = F.invoice_item_lines("sales", b)                            # من حركات التسليم، مجمعة لنفس الصنف
    assert len(r["rows"]) == 1 and r["rows"][0]["qty"] == 6 and r["rows"][0]["price"] == 20
    assert F.invoice_item_lines("sales", c) is None

    r = F.invoice_item_lines("purchase", p)
    assert r["rows"][0]["qty"] == 8 and r["rows"][0]["price"] == 25 and r["rows"][0]["total"] == 230

    with F.db() as conn:                                            # عرض فقط: الفاتورة وسدادها كما هي
        assert conn.execute("SELECT status, paid_amount FROM sales_invoices WHERE invoice_id=?", (a,)).fetchone() == paid


def test_system_invoice_lines_untouched(world):
    from conftest import buy, sell
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 10, 5)
    iid, _d, _o = sell(F, cust, "ELH-T1", 2, 9)
    assert F.invoice_item_lines("sales", iid) is None              # لها بنود بالنظام: تُعرض كما هي
