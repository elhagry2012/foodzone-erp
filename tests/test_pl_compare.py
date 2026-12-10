# -*- coding: utf-8 -*-
"""مرجع P&L من HansaWorld Standard ERP للمقارنة فقط: قراءة مرنة (Excel / PDF / نص)، تجاهل الترويسات والتذييلات،
فصل الأقسام والإجماليات، ضبط إشارة الربح، استبدال آمن، ولا أثر على أي قيد أو حساب أو مرجع آخر."""
import io
import os
import time

import pytest

from conftest import ROOT, sell

APP = os.path.join(ROOT, "streamlit_app.py")
HEAD = ["Period", "Accumulated"]

# صافي ربح 1,576,512.68 (الإيرادات أكبر من التكاليف) يظهر في تصدير Standard ERP بالسالب
EXCEL_ROWS = [
    [None, None, "Period", "Accumulated"],
    ["Revenues"],
    [31110, "ايراد مبيعات مجمدات", -9999000.00, -19999000.00],
    [31120, "ایراد مبيعات مبردات", -1000.00, -1000.00],
    ["Total Revenues", -10000000.00, -20000000.00, 123.45, 0.15],            # أرقام جانبية بعد العمودين
    ["Cost of Sale Expenses"],
    [41110, "تكلفة المبيعات", 8000000.00, 16000000.00],
    ["Total Cost of Sale Expenses", 8000000.00, 16000000.00],
    ["Operating Exepenses"],
    [43101, "رواتب و اجور - بيعية", 223487.32, 446974.64],
    ["Total Operating Exepenses", 223487.32, 446974.64],
    ["Administration Expenses"],
    [51001, "رواتب واجور - ادارية", 200000.00, 400000.00],
    [None, "x", "—"],                                                          # رموز غير رقمية
    ["Total Administration Expenses", 200000.00, 400000.00],
    ["Gross Profit", -1576512.68, -3153025.36],
    ["Gross Profit After Add Other Revenues", -1576512.68, -3153025.36],
    ["Net Profit Befor Zakat", -1576512.68, -3153025.36],
    ["Net Profit Or Loos After Zakat", -1576512.68, -3153025.36],
]

PDF_TEXT = """Profit & Loss Standard ERP, Print date: 23/11/2026 22:29    Page: 1
Food Zone Company Period  01/10/2026 : 31/10/2026
Last Reg Date  23/11/2026 Budget Period  01/10/2026 : 31/10/2026
Acc Period  01/01/2026 : 31/10/2026
Exact Notation
Comparison: Accumulated in %
Only used accounts
Period Accumulated
Revenues
31110 ايراد مبيعات مجمدات- 1,921,225.56 -23,889,163.49
33100 فروق عملة- 0.50 -901.44
Total Revenues -1,921,226.06 -23,890,064.93
Cost of Sale Expenses
41110 تكلفة المبيعات 1,831,090.78 22,270,257.57
Total Cost of Sale Expenses 1,831,090.78 22,270,257.57
Page: 1Standard ERP (First Page)
Profit & Loss Standard ERP, Print date: 23/11/2026 22:29    Page: 2
Administration Expenses
52015 عموﻻت بنكية - ادارية 149.50 1,697.48
{named} 50,485.88 470,741.08
Total Administration Expenses 50,635.38 472,438.56
Gross Profit -39,499.90 -1,147,368.80
Net Profit Befor Zakat -39,499.90 -1,147,368.80
Net Profit Or Loos After Zakat -39,499.90 -1,147,368.80
Page: 2Standard ERP (Last Page)
"""


def _xlsx(rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Profit & Loss"
    for r in rows:
        ws.append(r)
    wb.create_sheet("Sheet1")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _named_expense(F):
    """حساب مصروف موجود في دليل حسابات الاختبار (لاختبار التعرف بالاسم بلا كود)."""
    with F.db() as conn:
        rows = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_type=? "
                            "AND COALESCE(is_group,0)=0 ORDER BY account_code", (F.TYPE_EXP,)).fetchall()
    names = {}
    for c, n in rows:
        names.setdefault(n, []).append(c)
    return next((c, n) for c, n in rows if len(names[n]) == 1 and not n.strip().isdigit())


def _fingerprint(F):
    with F.db() as conn:
        q = lambda s: conn.execute(s).fetchone()   # noqa: E731
        return dict(gl=q("SELECT COUNT(*), ROUND(SUM(debit),2), ROUND(SUM(credit),2) FROM gl_lines"),
                    je=q("SELECT COUNT(*) FROM journal_entries"), si=q("SELECT COUNT(*) FROM sales_invoices"),
                    cash=q("SELECT COUNT(*) FROM cash_transactions"), hw=q("SELECT COUNT(*) FROM hw_pl_reference"),
                    audit=q("SELECT COUNT(*) FROM audit_log"))


def test_normalization_handles_spelling_variants():
    from elhagry_core.pl_compare import norm
    assert norm("Net Profit Or Loos After Zakat") == "net profit or loss after zakat"
    assert norm("Operating Exepenses") == "operating expenses"
    assert norm("إيراد مبيعات") == norm("ایراد مبيعات") == norm("ايراد مبيعات")
    assert norm("عموﻻت بنكية") == norm("عمولات بنكيه")
    assert norm("Profit & Loss") == "profit and loss"


def test_excel_profit_is_read_as_profit_and_comparison_is_in_sar(world):
    F = world["F"]
    before = _fingerprint(F)
    data = _xlsx(EXCEL_ROWS)
    with pytest.raises(F.UserError, match="فترة"):                     # Excel بلا Period: يطلب التاريخين
        F.preview_pl_reference(io.BytesIO(data), "p&l.xlsx")
    pv = F.preview_pl_reference(io.BytesIO(data), "p&l.xlsx", "2026-01-01", "2026-06-30")
    assert pv["mode"] == "debit" and pv["accounts"] == 5 and pv["acc_period"] == ("2026-01-01", "2026-06-30")
    kinds = [ln["kind"] for ln in pv["lines"]]
    assert kinds.count("section") == 4 and kinds.count("subtotal") == 4 and kinds.count("total") == 4
    assert all(st.startswith("✓") for *_, st in pv["checks"]), pv["checks"]
    net = [c for c in pv["checks"] if c[0].startswith("Net Profit Or Loos")]
    assert net[0][1] == pytest.approx(1576512.68) and net[0][2] == pytest.approx(1576512.68)   # ربح موجب لا خسارة
    assert any("أرقام إضافية" in n for n in pv["notes"])
    res = F.import_pl_reference_compare(io.BytesIO(data), "p&l.xlsx", "2026-01-01", "2026-06-30")
    rep = F.pl_compare_report(res["ref_id"])
    hdr = [h for h, _ in rep.columns]
    assert "HansaWorld الفترة (SAR)" in hdr and "الفرق الفترة (النظام − HansaWorld)" in hdr
    rows = {r[2]: r for r in rep.rows}
    assert rows["صافي الربح بعد الزكاة"][3] == pytest.approx(1576512.68)
    assert rows["إجمالي الإيرادات"][3] == pytest.approx(10000000.00)
    assert rows["إجمالي تكلفة المبيعات"][3] == pytest.approx(8000000.00)
    assert any("صافي الربح حسب HansaWorld" in n and "1,576,512.68" in n for n in rep.notes)
    after = _fingerprint(F)
    assert after == before                       # لا قيود ولا حركات ولا مبيعات ولا تدقيق ولا مساس بـ hw_pl_reference


def test_system_side_includes_journal_entries(world):
    """مصروفات 43xxx/5xxxx المرحّلة بقيود يومية (يدوية أو قيد تجميع HansaWorld) كانت تظهر 0.00 في المقارنة."""
    F = world["F"]
    with F.db() as conn:
        for code, name in (("43101", "رواتب بيعية"), ("51001", "رواتب ادارية")):
            conn.execute("INSERT OR IGNORE INTO chart_of_accounts (account_code, account_name, account_type, is_group) "
                         "VALUES (?,?,?,0)", (code, name, F.TYPE_EXP))
        for day, src, code, dr, cr in (("2026-03-31", "hw_tb_expenses", "43101", 223487.32, 0),
                                       ("2026-03-31", None, "51001", 250000, 0), ("2026-04-30", None, "51001", 0, 50000),
                                       ("2026-07-01", None, "51001", 999, 0)):            # الأخير خارج الفترة
            eid = conn.execute("INSERT INTO journal_entries (entry_date, description, source_type) VALUES (?,?,?)",
                               (day, "قيد", src)).lastrowid
            for acc, d, c in ((code, dr, cr), ("11111", cr, dr)):
                conn.execute("INSERT INTO journal_lines (entry_id, account_code, account_name, debit, credit) "
                             "VALUES (?,?,?,?,?)", (eid, acc, acc, d, c))
    res = F.import_pl_reference_compare(io.BytesIO(_xlsx(EXCEL_ROWS)), "p&l.xlsx", "2026-01-01", "2026-06-30")
    rows = {r[1]: r for r in F.pl_compare_report(res["ref_id"]).rows if r[1]}
    assert rows["43101"][4] == pytest.approx(223487.32) and rows["43101"][7] == "✓ مطابق"
    assert rows["51001"][4] == pytest.approx(200000.00) and rows["51001"][7] == "✓ مطابق"     # مدين − دائن داخل الفترة


def test_identical_accumulated_column_uses_same_period(world):
    rows = [r[:3] + [r[2]] if len(r) >= 4 and isinstance(r[0], int) else r for r in EXCEL_ROWS]
    pv = world["F"].preview_pl_reference(io.BytesIO(_xlsx(rows)), "p&l.xlsx", "2025-01-01", "2026-06-30")
    assert pv["acc_period"] == ("2025-01-01", "2026-06-30")
    pv = world["F"].preview_pl_reference(io.BytesIO(_xlsx(EXCEL_ROWS)), "p&l.xlsx", "2026-06-01", "2026-06-30")
    assert pv["acc_period"] == ("2026-01-01", "2026-06-30")                                   # مختلفان: أول السنة


def test_internal_mismatch_in_report_is_flagged(world):
    """إجمالي في التقرير لا يساوي مجموع بنوده: يُعلَّم «فرق داخل التقرير» ولا يُخفى."""
    F = world["F"]
    bad = PDF_TEXT.replace("{named}", "").replace("Total Revenues -1,921,226.06", "Total Revenues -1,921,000.00")
    pv = F.preview_pl_reference(io.BytesIO(bad.encode("utf-8")), "p&l.txt")
    tr = next(c for c in pv["checks"] if c[0] == "Total Revenues")
    assert tr[1] == pytest.approx(1921000.00) and tr[2] == pytest.approx(1921226.06) and tr[3] == "فرق داخل التقرير"


def test_pdf_text_layout_headers_rtl_minus_and_name_lookup(world):
    F = world["F"]
    code, name = _named_expense(F)
    text = PDF_TEXT.replace("{named}", name)
    pv = F.preview_pl_reference(io.BytesIO(text.encode("utf-8")), "p&l.txt")
    assert pv["period"] == ("2026-10-01", "2026-10-31") and pv["acc_period"] == ("2026-01-01", "2026-10-31")
    acc = {ln["code"]: ln for ln in pv["lines"] if ln["kind"] == "account"}
    assert acc["31110"]["period"] == pytest.approx(-1921225.56)                 # «مجمدات- 1,921,225.56» = سالب
    assert acc["33100"]["period"] == pytest.approx(-0.50)
    assert code in acc and acc[code]["section"] == "admin"                     # بلا كود: عُرف باسمه من الدليل
    assert all(st.startswith("✓") for *_, st in pv["checks"]), pv["checks"]
    assert len(pv["ignored"]) >= 8 and not any("Budget" in i for i in pv["ignored"] if "31110" in i)
    net = [c for c in pv["checks"] if c[0].startswith("Net Profit Or Loos")]
    assert net[0][1] == pytest.approx(39499.90) and net[1][1] == pytest.approx(1147368.80)


def test_real_pdf_is_read_with_pypdf(world, tmp_path):
    pytest.importorskip("pypdf")
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    F = world["F"]
    path = tmp_path / "p&l.pdf"
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for ln in ("Profit & Loss Standard ERP, Print date: 23/11/2026 22:29 Page: 1",
               "Food Zone Company Period 01/10/2026 : 31/10/2026", "Acc Period 01/01/2026 : 31/10/2026",
               "Period Accumulated", "Revenues", "31110 Frozen sales -100,000.00 -900,000.00",
               "Total Revenues -100,000.00 -900,000.00", "Cost of Sale Expenses", "41110 COGS 60,000.00 500,000.00",
               "Total Cost of Sale Expenses 60,000.00 500,000.00", "Net Profit Or Loos After Zakat -40,000.00 -400,000.00",
               "Page: 1Standard ERP (Last Page)"):
        c.drawString(40, y, ln)
        y -= 18
    c.save()
    pv = F.preview_pl_reference(open(path, "rb"), "p&l.pdf")
    assert pv["period"] == ("2026-10-01", "2026-10-31") and pv["accounts"] == 2
    assert [x[1] for x in pv["checks"] if x[0].startswith("Net")] == [pytest.approx(40000.0), pytest.approx(400000.0)]


def test_replace_is_explicit_and_remove_touches_nothing_else(world):
    F = world["F"]
    cust = world["cust"]
    from conftest import buy
    buy(F, world["supp"], "ELH-T1", 10, 5, d="2026-03-01")
    sell(F, cust, "ELH-T1", 2, 9, d="2026-03-02")
    before = _fingerprint(F)
    data = _xlsx(EXCEL_ROWS)
    a = F.import_pl_reference_compare(io.BytesIO(data), "p&l.xlsx", "2026-01-01", "2026-06-30")
    with pytest.raises(F.UserError, match="استبدال"):
        F.import_pl_reference_compare(io.BytesIO(data), "p&l.xlsx", "2026-01-01", "2026-06-30")
    changed = [list(r) for r in EXCEL_ROWS]
    changed[2][2] = -9999999.00
    b = F.import_pl_reference_compare(io.BytesIO(_xlsx(changed)), "p&l v2.xlsx", "2026-01-01", "2026-06-30", replace=True)
    assert b["replaced"] and len(F.list_pl_compare_refs()) == 1 and b["ref_id"] != a["ref_id"]
    rep = F.pl_compare_report()
    r31 = next(r for r in rep.rows if r[1] == "31110")                # المبيعات الفعلية مقابل نفس حساب المرجع
    assert r31[3] == pytest.approx(9999999.00) and r31[4] == pytest.approx(18.0)
    assert r31[5] == pytest.approx(18.0 - 9999999.00) and r31[7] == "فرق"
    assert _fingerprint(F) == before
    assert F.remove_pl_compare_ref(b["ref_id"]) == 1 and F.list_pl_compare_refs() == []
    assert _fingerprint(F) == before
    with pytest.raises(F.UserError):
        F.pl_compare_report()


def test_reset_does_not_list_reference_tables_and_no_triggers(world):
    F = world["F"]
    from elhagry_core import engine as E
    assert not any(t.startswith("pl_compare") for t in E.RESET_TABLES)   # تصفير الحركات لا يمس المرجع
    assert {"pl_compare_lines", "pl_compare_refs"} <= set(E.FULL_RESET_TABLES)   # التصفير الكامل يمسحه
    with F.db() as conn:
        trg = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name LIKE 'pl_compare%'").fetchall()
    assert trg == []


def test_import_center_tab_and_report_render(world):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    F = world["F"]
    F.import_pl_reference_compare(io.BytesIO(_xlsx(EXCEL_ROWS)), "p&l.xlsx", "2026-01-01", "2026-06-30")
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "import"
    at.run()
    assert not at.exception
    assert any("مرجع P&L" in t.label for t in at.tabs)
    assert any("مقارنة قائمة الدخل مع مرجع HansaWorld" in m.value for m in at.markdown)
