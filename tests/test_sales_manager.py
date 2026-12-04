# -*- coding: utf-8 -*-
"""تقرير مدير المبيعات: الترتيب الحرفي للأعمدة، دقة الحسابات، الفلاتر، المركز الأول، والتصدير بالتمييز الأصفر."""
import os
import time

import pytest

from conftest import ROOT, buy, sell

COLS = ["Salesman Name", "Channel", "CUSTOMER CODE", "CUSTOMER NAME", "DISTRIBUTOR SKU CODE", "PRODUCT DESCRIPTION",
        "SKU DES", "CAT", "Main CAT", "SALES TYPE", "INVOICE DATE", "YEAR", "MONTH", "UOM", "QNT", "Price", "Sales Amount",
        "INVOICE_NO", "Net Cost", "Profit", "GP", "GP%", "GPM%", "COGS"]
C = {h: i for i, h in enumerate(COLS)}
P = dict(d_from="2026-01-01", d_to="2026-12-31")


@pytest.fixture
def data(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    F.save_rep(None, dict(name="خالد", commission_pct=1, active=1))
    F.save_partner_record("customer", cust[0], cust[1], rep="خالد", rep_date="2026-01-01")
    other = (F.save_partner_record("customer", None, "عميل آخر"), "عميل آخر")
    buy(F, supp, "ELH-T1", 100, 10, d="2026-02-01")
    si, _, _ = sell(F, cust, "ELH-T1", 10, 25, d="2026-02-05", discount=10)      # 240 صافي، تكلفة 100
    sell(F, other, "ELH-T1", 5, 20, d="2026-02-06")                               # 100، تكلفة 50
    F.save_return(F.SALES_RETURN, "2026-02-07", cust, ("ELH-T1", "صنف أول"), 2, 24)  # -48، تكلفة -20
    F.save_post_discount("sales", "2026-02-08", cust, 12, invoice_id=si)          # إشعار دائن -12
    return F, cust, other, si


def test_first_in_catalog_and_exact_columns(erp):
    F = erp
    assert F.REPORT_CATALOG[0][1][0][0] == "sales_mgr"
    assert F.REPORT_GROUP_OF["sales_mgr"] == "reports.salesmgr" and "reports.salesmgr" in F.ALL_PERMISSION_KEYS
    rep = F.run_report("sales_mgr", P)
    assert [h for h, _ in rep.columns] == COLS
    assert [COLS[i] for i in rep.highlight] == ["Sales Amount", "GP"] and rep.ltr


def test_calculations(data):
    F, cust, other, si = data
    rep = F.run_report("sales_mgr", P)
    g = lambda r, h: r[C[h]]   # noqa: E731
    by = {(g(r, "CUSTOMER CODE"), g(r, "SALES TYPE")): r for r in rep.rows}
    s = by[(cust[0], "REGULAR")]
    assert g(s, "Salesman Name") == "خالد" and g(s, "DISTRIBUTOR SKU CODE") == "ELH-T1"
    assert (g(s, "INVOICE DATE"), g(s, "YEAR"), g(s, "MONTH"), g(s, "UOM")) == ("2026-02-05", "2026", "February , 2026", "KG")
    assert (g(s, "QNT"), g(s, "Price"), g(s, "Sales Amount")) == (10, 24, 240)   # QNT × Price = Sales Amount (بعد الخصم)
    assert (g(s, "Net Cost"), g(s, "Profit"), g(s, "GP"), g(s, "COGS")) == (10, 14, 140, 100)
    assert g(s, "GP%") == pytest.approx(140.0) and g(s, "GPM%") == pytest.approx(140 / 240 * 100)
    r = by[(cust[0], "RETERN")]
    assert g(r, "QNT") == -2 and g(r, "Sales Amount") == -48 and g(r, "COGS") == -20 and g(r, "GP") == -28
    assert g(r, "INVOICE_NO").startswith("RET-")
    c = by[(cust[0], "Credit Note")]
    assert g(c, "Sales Amount") == -12 and g(c, "COGS") == 0 and g(c, "QNT") is None
    assert g(by[(other[0], "REGULAR")], "Salesman Name") == F.NO_REP
    # الإجماليات = صافي المبيعات ومجمل الربح في قائمة الدخل
    t = rep.total
    assert t[C["Sales Amount"]] == pytest.approx(240 + 100 - 48 - 12) and t[C["COGS"]] == pytest.approx(100 + 50 - 20)
    assert t[C["GP"]] == pytest.approx(t[C["Sales Amount"]] - t[C["COGS"]])
    assert t[C["GPM%"]] == pytest.approx(t[C["GP"]] / t[C["Sales Amount"]] * 100)
    txt = F.build_income_report("2026-01-01", "2026-12-31")
    assert "280.00" in txt and "150.00" in txt              # صافي المبيعات 280 ومجمل الربح 150


def _hw_move(conn, n, item, d, typ, ref, party, qty, link_type, link_no):
    conn.execute("INSERT INTO hw_item_history (row_key, item_code, item_name, unit, move_date, move_type, reference, "
                 "party_code, is_duplicate, qty, balance, link_doc_type, link_doc_no, src_row) "
                 "VALUES (?,?,?,?,?,?,?,?,0,?,0,?,?,?)",
                 (f"k{n}", item, item, "KG", d, typ, ref, party, qty, link_type, link_no, n))


def test_hansaworld_invoices_rebuilt_per_item(world):
    """فواتير HansaWorld المستوردة بالإجمالي (بلا بنود) تظهر سطراً لكل صنف من حركات Deld المربوطة، والإشعار الدائن
    المربوط بحركات Cust. Ret. يظهر مرتجعاً RETERN بأصنافه؛ ولا يقتصر التقرير على الإشعارات الدائنة."""
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        conn.execute("UPDATE inventory SET cost_price=20, selling_price=30, category='FRZEN', main_category='Meat', "
                     "sku_desc='Frozen Lamb' WHERE item_code='ELH-T1'")
        conn.execute("UPDATE inventory SET cost_price=10, selling_price=10 WHERE item_code='ELH-T2'")
        conn.execute("UPDATE business_partners SET channel='عملاء جملة' WHERE partner_code=?", (cust[0],))
        for no, sub in (("10003021", 1000.0), ("10003022", 500.0)):
            conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                         "total_amount, paid_amount, status, invoice_no, source_type) VALUES ('2026-03-03',?,?,?,?,?,0,"
                         "'مفتوحة',?,'HansaWorld')", (cust[0], cust[1], sub, sub * .15, sub * 1.15, no))
        _hw_move(conn, 1, "ELH-T1", "2026-03-03", "Deld", "25000001", cust[0], -20, "INV", "10003021")   # 20×30 = 600
        _hw_move(conn, 2, "ELH-T2", "2026-03-03", "Deld", "25000001", cust[0], -40, "INV", "10003021")   # 40×10 = 400
        conn.execute("INSERT INTO post_discounts (discount_no, kind, discount_date, party_code, party_name, method, "
                     "subtotal, vat_amount, total_amount) VALUES ('10003078','sales','2026-03-10',?,?,'pl',90,13.5,103.5)",
                     cust)
        _hw_move(conn, 3, "ELH-T1", "2026-03-10", "Cust. Ret.", "10003078", cust[0], 3, "CRED", "10003078")
    rep = F.run_report("sales_mgr", P)
    g = lambda r, h: r[C[h]]   # noqa: E731
    reg = [r for r in rep.rows if g(r, "INVOICE_NO") == "10003021"]
    assert [(g(r, "DISTRIBUTOR SKU CODE"), g(r, "QNT"), g(r, "Sales Amount")) for r in reg] == \
        [("ELH-T1", 20, 600), ("ELH-T2", 40, 400)]
    a = reg[0]
    assert (g(a, "SALES TYPE"), g(a, "Channel"), g(a, "SKU DES"), g(a, "CAT"), g(a, "Main CAT")) == \
        ("REGULAR", "عملاء جملة", "Frozen Lamb", "FRZEN", "Meat")
    assert (g(a, "Price"), g(a, "Net Cost"), g(a, "COGS"), g(a, "GP"), g(a, "Profit")) == (30, 20, 400, 200, 10)
    only = [r for r in rep.rows if g(r, "INVOICE_NO") == "10003022"]   # فاتورة بلا حركات: سطر واحد بقيمتها كاملة
    assert len(only) == 1 and g(only[0], "Sales Amount") == 500 and g(only[0], "QNT") is None
    # بلا بنود ولا تسليمات: معزولة بلا تكلفة تقديرية (لا COGS ولا GP) وتظهر في تنبيه التقرير برقمها
    assert g(only[0], "COGS") is None and g(only[0], "GP") is None
    assert any("10003022" in a for a in rep.alerts) and rep.notes[0] == rep.alerts[0]
    ret = [r for r in rep.rows if g(r, "INVOICE_NO") == "10003078"]
    assert [(g(r, "SALES TYPE"), g(r, "QNT"), g(r, "Price"), g(r, "Sales Amount"), g(r, "COGS")) for r in ret] == \
        [("RETERN", -3, 30, -90, -60)]
    assert rep.total[C["Sales Amount"]] == pytest.approx(1000 + 500 - 90)


def test_sales_report_attributes_import(world, tmp_path):
    F, cust = world["F"], world["cust"]
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(COLS)
    row = [""] * len(COLS)
    row[C["Channel"]], row[C["CUSTOMER CODE"]] = "عملاء جملة", cust[0]
    row[C["DISTRIBUTOR SKU CODE"]], row[C["SKU DES"]], row[C["CAT"]], row[C["Main CAT"]] = "ELH-T1", "Lamb", "FRZEN", "Meat"
    ws.append(row)
    x = str(tmp_path / "manage.xlsx")
    wb.save(x)
    assert F.import_sales_report_attributes(x) == dict(customers=1, items=1)
    with F.db() as conn:
        assert conn.execute("SELECT channel FROM business_partners WHERE partner_code=?", cust[:1]).fetchone()[0] == "عملاء جملة"
        assert conn.execute("SELECT sku_desc, category, main_category FROM inventory WHERE item_code='ELH-T1'").fetchone() == \
            ("Lamb", "FRZEN", "Meat")


def test_filters(data):
    F, cust, other, si = data
    assert {r[C["CUSTOMER CODE"]] for r in F.run_report("sales_mgr", dict(P, customer=other[0])).rows} == {other[0]}
    assert {r[0] for r in F.run_report("sales_mgr", dict(P, rep="خالد")).rows} == {"خالد"}
    assert not F.run_report("sales_mgr", dict(d_from="2026-03-01", d_to="2026-03-31")).rows


def test_exports_keep_order_and_yellow(data, tmp_path):
    F = data[0]
    from openpyxl import load_workbook
    rep = F.run_report("sales_mgr", P)
    x = str(tmp_path / "smr.xlsx")
    F.export_report_xlsx(x, rep)
    ws = load_workbook(x).active
    head = next(r for r in ws.iter_rows(values_only=True) if r and r[0] == "Salesman Name")
    assert list(head[:len(COLS)]) == COLS and not ws.sheet_view.rightToLeft
    hrow = next(c.row for c in ws["A"] if c.value == "Salesman Name")
    assert ws.cell(hrow, C["Sales Amount"] + 1).fill.fgColor.rgb.endswith("FACC15") and ws.cell(hrow + 1, C["GP"] + 1).fill.fgColor.rgb.endswith("FEF08A")
    assert not ws.cell(hrow + 1, C["Price"] + 1).fill.fgColor.rgb.endswith("FEF08A")
    pdf = str(tmp_path / "smr.pdf")
    F.build_report_pdf(pdf, rep)
    assert os.path.getsize(pdf) > 2000


def test_web_shows_it_first_with_filters(data):
    F = data[0]
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "reports"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.selectbox(key="rep_key").value == "sales_mgr"          # أول تقرير يظهر افتراضياً
    assert any("Sales Manager Report" in m.value for m in at.markdown)
    at.selectbox(key="smr_rep").set_value("خالد").run()
    assert not at.exception


def test_desktop_marks_highlighted_columns(data, monkeypatch):
    tk = pytest.importorskip("tkinter")
    F = data[0]
    from elhagry_desktop import app as A
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("لا توجد شاشة متاحة لـ Tk")
    root.withdraw()
    errors = []
    monkeypatch.setattr(A, "handle_error", lambda e: errors.append(e))
    try:
        erp = A.ElhagryERP(root)
        erp.show_page("reports")
        erp.on_reports_shown()
        assert erp.rep_catalog.selection() == ("sales_mgr",)
        erp.rep_from_e.delete(0, "end")
        erp.rep_from_e.insert(0, "2026-01-01")
        erp.rep_rep_cb.set("خالد")
        erp.rep_current = "sales_mgr"
        erp.run_current_report()
        assert not errors, errors
        assert str(erp.rep_tree.heading(f"c{C['Sales Amount']}", "text")).startswith("🟨") and str(erp.rep_tree.heading(f"c{C['GP']}", "text")).startswith("🟨")
        assert all(erp.rep_tree.item(i, "values")[0] in ("خالد", "الإجمالي") for i in erp.rep_tree.get_children())
    finally:
        root.destroy()


def test_old_db_without_sales_report_columns(world):
    """قاعدة لم تُرقَّ (خادم Streamlit شغّال قبل التحديث فلم يُعِد init_db): التقرير لا يرمي «no such column: sku_desc»
    بل يضيف الأعمدة تلقائياً ويعمل."""
    F = world["F"]
    with F.db() as conn:
        for table in {t for t, _ in F.SALES_REPORT_COLUMNS}:   # قاعدة قديمة: مشغلات التدقيق لا تعرف الأعمدة الجديدة
            for kind in ("u", "d"):
                conn.execute(f"DROP TRIGGER IF EXISTS audit_{table}_{kind}")
        for table, c in F.SALES_REPORT_COLUMNS:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {c}")
        assert "sku_desc" not in {r[1] for r in conn.execute("PRAGMA table_info(inventory)")}
    rep = F.run_report("sales_mgr", P)
    assert [h for h, _ in rep.columns] == COLS
    with F.db() as conn:
        for table, c in F.SALES_REPORT_COLUMNS:
            assert c in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        assert F.ensure_sales_report_columns(conn)["inventory"] >= {"sku_desc", "category", "main_category"}


def _hw_invoice(conn, table, no, d, party, sub):
    if table == "sales":
        conn.execute("INSERT INTO sales_invoices (invoice_date, customer_code, customer_name, subtotal, vat_amount, "
                     "total_amount, paid_amount, status, invoice_no, source_type) VALUES (?,?,?,?,?,?,0,'مفتوحة',?,"
                     "'HansaWorld')", (d, party[0], party[1], sub, sub * .15, sub * 1.15, no))
    else:
        conn.execute("INSERT INTO purchase_invoices (purchase_date, supplier_code, supplier_name, subtotal, vat_amount, "
                     "total_amount, paid_amount, status, invoice_no, source_type) VALUES (?,?,?,?,?,?,0,'مفتوحة',?,"
                     "'HansaWorld')", (d, party[0], party[1], sub, sub * .15, sub * 1.15, no))


def test_net_cost_never_left_zero(world):
    """صنف نفد من ملف التكلفة (Cost Pr. = Last Pr. = 0): Net Cost = آخر سعر شراء من فواتير مشتريات HansaWorld المربوطة
    حتى تاريخ البيع (وفاتورة عدة أصناف تعطي الصنف المجهول بالباقي)؛ وفاتورة بيع بلا حركات تُربط بتسليمات نفس العميل
    واليوم غير المربوطة؛ فلا يبقى سطر بكمية وتكلفة صفرية ولا يتضخم GP."""
    F, cust, supp = world["F"], world["cust"], world["supp"]
    with F.db() as conn:
        conn.execute("UPDATE inventory SET cost_price=0, last_purchase_price=0, selling_price=0")
        conn.execute("INSERT INTO inventory (item_code, item_name, unit, opening_qty, opening_cost, quantity, cost_price) "
                     "VALUES ('ELH-T3','صنف ثالث','KG',0,0,0,8)")
        _hw_invoice(conn, "purchase", "P1", "2026-04-01", supp, 1000)    # ELH-T1: 100 × 10
        _hw_invoice(conn, "purchase", "P2", "2026-05-20", supp, 1200)    # ELH-T1: 100 × 12 (بعد البيع)
        _hw_invoice(conn, "purchase", "P3", "2026-04-02", supp, 380)     # ELH-T3 10 × 8 + ELH-T2 بالباقي 300 ÷ 20 = 15
        _hw_move(conn, 1, "ELH-T1", "2026-04-01", "G.Rec.", "P1", supp[0], 100, "PINV", "P1")
        _hw_move(conn, 2, "ELH-T1", "2026-05-20", "G.Rec.", "P2", supp[0], 100, "PINV", "P2")
        _hw_move(conn, 3, "ELH-T3", "2026-04-02", "G.Rec.", "P3", supp[0], 10, "PINV", "P3")
        _hw_move(conn, 4, "ELH-T2", "2026-04-02", "G.Rec.", "P3", supp[0], 20, "PINV", "P3")
        _hw_invoice(conn, "sales", "S1", "2026-05-01", cust, 300)        # 20 × 15
        _hw_move(conn, 5, "ELH-T1", "2026-05-01", "Deld", "D1", cust[0], -20, "INV", "S1")
        # فاتورتان لنفس العميل في نفس اليوم بلا ربط: تُربطان بالتسليمين الأقرب قيمة
        _hw_invoice(conn, "sales", "S2", "2026-05-02", cust, 400)        # 10 × 40 من ELH-T2 (تكلفة 15 = 150)
        _hw_invoice(conn, "sales", "S3", "2026-05-02", cust, 130)        # 10 × 13 من ELH-T1 (تكلفة 10 = 100)
        _hw_move(conn, 6, "ELH-T1", "2026-05-02", "Deld", "D2", cust[0], -10, None, None)
        _hw_move(conn, 7, "ELH-T2", "2026-05-02", "Deld", "D3", cust[0], -10, None, None)
    rep = F.run_report("sales_mgr", P)
    g = lambda r, h: r[C[h]]   # noqa: E731
    by = {g(r, "INVOICE_NO"): r for r in rep.rows}
    assert (g(by["S1"], "Net Cost"), g(by["S1"], "COGS"), g(by["S1"], "GP")) == (10, 200, 100)   # آخر شراء قبل البيع
    assert (g(by["S2"], "DISTRIBUTOR SKU CODE"), g(by["S2"], "QNT"), g(by["S2"], "Net Cost")) == ("ELH-T2", 10, 15)
    assert (g(by["S3"], "DISTRIBUTOR SKU CODE"), g(by["S3"], "QNT"), g(by["S3"], "COGS")) == ("ELH-T1", 10, 100)
    assert not [r for r in rep.rows if g(r, "QNT") and not g(r, "Net Cost")]
    assert rep.total[C["COGS"]] == pytest.approx(200 + 150 + 100)
    assert rep.total[C["GP"]] == pytest.approx(830 - 450)
    assert any("فواتير مشتريات HansaWorld" in n and "3 سطر" in n for n in rep.notes)


def test_unknown_cost_is_excluded_not_profit(world):
    """لا تكلفة في أي مصدر ولا سطر معلوم التكلفة في الفترة: COGS فارغة والسطر خارج GP بدل احتسابه ربحاً كاملاً."""
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        _hw_invoice(conn, "sales", "S9", "2026-06-01", cust, 700)
    rep = F.run_report("sales_mgr", P)
    r = [x for x in rep.rows if x[C["INVOICE_NO"]] == "S9"][0]
    assert r[C["COGS"]] is None and r[C["GP"]] is None
    assert rep.total[C["Sales Amount"]] == pytest.approx(700) and rep.total[C["GP"]] == pytest.approx(0)
    assert any("خارج GP" in n for n in rep.alerts) and not any("تقديرية =" in n for n in rep.notes)


def test_same_company_two_codes_and_unequal_counts_link_real_items(world):
    """فاتورة على كود العميل وتسليمها على كود آخر لنفس المنشأة (اسم مطابق) تُربط بأصنافها؛ وعند فواتير أكثر من التسليمات
    يُربط المتطابق بالقيمة فقط (±15%) والفاتورة المكررة بلا تسليم تُعزل بتنبيه برقمها، لا تكلفة تقديرية."""
    F, cust = world["F"], world["cust"]
    with F.db() as conn:
        conn.execute("UPDATE inventory SET cost_price=20, selling_price=30 WHERE item_code='ELH-T1'")
        conn.execute("UPDATE inventory SET cost_price=10, selling_price=12 WHERE item_code='ELH-T2'")
        conn.execute("INSERT INTO business_partners (partner_code, name, is_customer, is_supplier) "
                     "VALUES ('C9001', ?, 1, 0)", (cust[1],))                     # نفس المنشأة بكود آخر
        _hw_invoice(conn, "sales", "20000001", "2026-07-01", cust, 600)
        _hw_move(conn, 1, "ELH-T1", "2026-07-01", "Deld", "D1", "C9001", -20, None, None)   # 20×30 = 600
        other = ("C9002", "عميل الفواتير المتعددة")
        conn.execute("INSERT INTO business_partners (partner_code, name, is_customer, is_supplier) VALUES (?,?,1,0)", other)
        for no, sub in (("20000010", 1210.0), ("20000011", 300.0), ("20000012", 1210.0)):   # 12 مكررة لـ 10 بلا تسليم
            _hw_invoice(conn, "sales", no, "2026-07-02", other, sub)
        _hw_move(conn, 2, "ELH-T2", "2026-07-02", "Deld", "D2", "C9002", -100, None, None)  # 100×12 = 1,200
        _hw_move(conn, 3, "ELH-T1", "2026-07-02", "Deld", "D3", "C9002", -10, None, None)   # 10×30 = 300
    rep = F.run_report("sales_mgr", P)
    g = lambda r, h: r[C[h]]   # noqa: E731
    by = {}
    for r in rep.rows:
        by.setdefault(g(r, "INVOICE_NO"), []).append(r)
    a = by["20000001"]
    assert [(g(r, "CUSTOMER CODE"), g(r, "DISTRIBUTOR SKU CODE"), g(r, "QNT"), g(r, "Price"), g(r, "Net Cost"))
            for r in a] == [(cust[0], "ELH-T1", 20, 30, 20)]
    assert [(g(r, "DISTRIBUTOR SKU CODE"), g(r, "QNT"), g(r, "COGS")) for r in by["20000010"]] == [("ELH-T2", 100, 1000)]
    assert [(g(r, "DISTRIBUTOR SKU CODE"), g(r, "QNT"), g(r, "COGS")) for r in by["20000011"]] == [("ELH-T1", 10, 200)]
    dup = by["20000012"]
    assert len(dup) == 1 and g(dup[0], "QNT") is None and g(dup[0], "COGS") is None and g(dup[0], "GP") is None
    assert any("20000012" in x and "20000010" not in x for x in rep.alerts)


def test_unequal_counts_refuse_far_values():
    """عدد مختلف: لا ربط لقيمة بعيدة عن التسليم (أكثر من ±15% تقريباً) حتى لو كانت داخل حدود العدد المتساوي."""
    from elhagry_core.engine import _match_deliveries
    refs = {"D1": [("S", "n", "KG", 10.0)]}
    val = lambda mv: 1000.0   # noqa: E731
    assert _match_deliveries([("A", 1400.0), ("B", 1600.0)], refs, val) == {}
    assert _match_deliveries([("A", 1400.0)], refs, val) == {"A": refs["D1"]}          # عدد متساوٍ: تسامح واسع كما كان
    assert _match_deliveries([("A", 1100.0), ("B", 1100.0)], refs, val) == {"A": refs["D1"]}   # تساوي القيم: الأسبق
