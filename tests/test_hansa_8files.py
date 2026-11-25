# -*- coding: utf-8 -*-
"""استيراد ملفات HansaWorld الثمانية الخام (أول شيت، Sheet1 الفارغ يُتجاهل) بصيغها كما تُصدَّر:
كشوف العملاء/الموردين الدورية، دفتري المقبوضات والسدادات، دفتر الأستاذ، وميزان المراجعة —
مع توجيه كل سند لبنكه من دفتر الأستاذ، وفواتير الخدمات، وقيد تسويات الميزان مقابل حساب الوسيط خارج النقدية."""
import os

import pytest
from openpyxl import Workbook

from elhagry_core import hansa_import as H


def _book(path, title, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(list(r))
    wb.create_sheet("Sheet1")            # الشيت الفارغ كما في التصدير الأصلي
    wb.save(path)
    return str(path)


@pytest.fixture
def hw_folder(tmp_path):
    d = tmp_path / "hw"
    d.mkdir()
    tb = _book(d / "ميزان مراجعه.xlsx", "Analytical Balance Report", [
        ("Account", None, None, "B/Fwd Bal", "Per Deb", "Per Cred", "Acc Deb", "Acc Cred", "Balance", None),
        (11111, "صندوق نقدية الرياض", None, None, 5000, 2300, 5000, 2300, 2700, None),
        (11121, "بنك الراجحى", None, None, 1150, None, 1150, None, 1150, None),
        (11250, "عملاء جملة", None, None, 1150, 1150, 1150, 1150, None, None),
        (21101, "راس مال الشريك", None, None, None, 5000, None, 5000, None, 5000),
        (22101, "موردين محليين", None, None, 2300, 3450, 2300, 3450, None, 1150),
        (22501, "قيمه مضافه مدينه", None, None, 450, None, 450, None, 450, None),
        (22502, "قيمه مضافه دائنه", None, None, None, 150, None, 150, None, 150),
        (31110, "ايراد مبيعات مجمدات", None, None, None, 1000, None, 1000, None, 1000),
        (41110, "تكلفة المبيعات", None, None, 2000, None, 2000, None, 2000, None),
        (52014, "ايجارات - ادارية", None, None, 1000, None, 1000, None, 1000, None),
        (None, None, None, None, 13050, 13050, 13050, 13050, None, None),
    ])
    cust = _book(d / "حركات العملاء بالتفصيل.xlsx", "Periodic Customer Statement", [
        (None,) * 8,
        ("C0001", "عميل الاختبار الخام", 300000000000003, None, None, None, None, None),
        ("Trans. Date", "Type", "No", "Debit", None, "Credit", "SAR", None),
        (None, None, "Fwd Balance", None, None, None, None, 0),
        ("15/09/2025", "INV", 10000001, 1150, "SAR", None, None, 1150),
        ("20/09/2025", "REC", "25000001 (10000001)", None, None, 1150, "SAR", 0),
        (None, None, "Total", 1150, None, 1150, None, None),
        (None, None, "Balance", None, None, None, None, 0),
    ])
    supp = _book(d / "حركات الموردين بالتفصيل.xlsx", "Periodic Supplier Statement", [
        ("C0002", "مورد الاختبار الخام", 300000000000013, "SAR", None, None, None),
        ("Trans. Date", "Type", "No", "Debit", "Credit", None, "Balance"),
        ("10/09/2025", "PINV", 25000001, None, 2300, "SAR", 2300),
        ("12/09/2025", "PINV", 25000003, None, 1150, "SAR", 3450),
        ("25/09/2025", "PAYM", "25000002, (25000001)", 2300, None, "SAR", 1150),
    ])
    rec = _book(d / "حركات المقبوضات بالتفصيل.xlsx", "Receipts Journal", [
        ("No", "Pay Mode", "Pay Date", None, None, None),
        ("Invoice", "Customer", "Name", "Cheque No", "Paid", None),
        (25000001, " بنك الراجحي", "RJ", "20/09/2025", None, None),
        (10000001, "C0001", "عميل الاختبار الخام", None, 1150, "SAR"),
        (1150, None, None, None, None, None),
    ])
    pay = _book(d / "حركات السدادات بالتفصيل.xlsx", "Payments Journal", [
        ("No", "Reg Date", "Trans. Date", None, "Sign", "Our A/C", None, None, None),
        ("Ser. No", "A/C", "Cheque No", "Text", None, None, "Discount", "Amount", None),
        (25000002, "25/09/2025", "25/09/2025", None, "TESTER", None, None, None, None),
        (25000001, None, None, "مورد الاختبار الخام", None, None, None, 2300, "SAR"),
        (None, None, None, None, None, None, None, 2300, None),
    ])
    led = _book(d / "دفتر استاذ.xlsx", "Nominal Ledger", [
        (None,) * 8,
        ("ACCOUNT 11111  صندوق نقدية الرياض", None, None, None, None, None, None, None),
        ("Trans. No.", "Trans. Date", "Text", None, "Debit", "Credit", "Balance", None),
        ("Fwd balance", None, None, None, None, None, 0, None),
        ("PAYMT.25000002", "25/09/2025", "TESTER", "مورد", None, 2300, -2300, None),
        ("ACCOUNT 11121  بنك الراجحى", None, None, None, None, None, None, None),
        ("RECPT.25000001", "20/09/2025", "TESTER", "عميل", 1150, None, 1150, None),
        ("ACCOUNT 11250  عملاء جملة", None, None, None, None, None, None, None),
        ("S/INV.10000001", "15/09/2025", "TESTER", "", 1150, None, 1150, None),
        ("RECPT.25000001", "20/09/2025", "TESTER", "", None, 1150, 0, None),
        ("ACCOUNT 22101  موردين محليين", None, None, None, None, None, None, None),
        ("P/INV.25000001", "10/09/2025", "TESTER", "", None, 2300, -2300, None),
        ("P/INV.25000003", "12/09/2025", "TESTER", "", None, 1150, -3450, None),
        ("PAYMT.25000002", "25/09/2025", "TESTER", "", 2300, None, -1150, None),
        ("ACCOUNT 22501  قيمه مضافه مدينه", None, None, None, None, None, None, None),
        ("P/INV.25000001", "10/09/2025", "TESTER", "", 300, None, 300, None),
        ("P/INV.25000003", "12/09/2025", "TESTER", "", 150, None, 450, None),
        ("ACCOUNT 22502  قيمه مضافه دائنه", None, None, None, None, None, None, None),
        ("S/INV.10000001", "15/09/2025", "TESTER", "", None, 150, -150, None),
        ("ACCOUNT 31110  ايراد مبيعات مجمدات", None, None, None, None, None, None, None),
        ("S/INV.10000001", "15/09/2025", "TESTER", "", None, 1000, -1000, None),
        ("ACCOUNT 41110  تكلفة المبيعات", None, None, None, None, None, None, None),
        ("P/INV.25000001", "10/09/2025", "TESTER", "", 2000, None, 2000, None),
        ("ACCOUNT 52014  ايجارات - ادارية", None, None, None, None, None, None, None),
        ("P/INV.25000003", "12/09/2025", "TESTER", "ايجار مخزن", 1000, None, 1000, None),
    ])
    return str(d), dict(balance=tb, customers=cust, suppliers=supp, receipts=rec, payments=pay, ledger=led)


def _gl(F, code):
    _info, data = F.gl_balances("0000-01-01", "2099-12-31")
    o, dr, cr = data.get(code, (0.0, 0.0, 0.0))
    return round(o + dr - cr, 2)


def test_readers_handle_raw_layouts(hw_folder):
    _folder, f = hw_folder
    c = H.read_customer_file(f["customers"])
    assert [(r["type"], r["doc"], r["applied"], r["date"]) for r in c["recs"]] == [
        ("INV", "10000001", None, "2025-09-15"), ("REC", "25000001", "10000001", "2025-09-20")]
    assert c["final"]["C0001"] == 0
    s = H.read_supplier_file(f["suppliers"])
    assert {(r["type"], r["doc"], r["applied"]) for r in s["recs"]} == {
        ("PINV", "25000001", None), ("PINV", "25000003", None), ("PAYM", "25000002", "25000001")}
    led = H.read_nominal_ledger(f["ledger"])
    assert led["voucher_bank"][("REC", "25000001")] == "11121" and led["voucher_bank"][("PAYM", "25000002")] == "11111"
    assert H.ledger_service_invoices(led) == {"25000003": dict(lines=[("52014", "ايجارات - ادارية", 1000.0)], vat=150.0)}
    rj, pj = H.read_receipts_journal(f["receipts"]), H.read_payments_journal(f["payments"])
    assert rj["vouchers"]["25000001"]["mode_code"] == "RJ" and pj["vouchers"]["25000002"]["total"] == 2300


def test_detect_eight_files(hw_folder):
    folder, f = hw_folder
    found = H.detect_hansa_files(folder)
    assert {k: os.path.basename(v) for k, v in found.items()} == {k: os.path.basename(v) for k, v in f.items()}


def test_full_import_routes_cash_and_bridges_tb(erp, hw_folder):
    F = erp
    _folder, f = hw_folder
    out = H.run_hansa_import(**f)
    st = out["stats"]
    assert st["vouchers_bank_matched"] == 2 and not st.get("vouchers_to_clearing")
    assert st["service_invoices"] == 1
    clearing = out["clearing"]
    assert not clearing.startswith(F.CASH_PREFIX)                  # الوسيط خارج النقدية
    with F.db() as conn:
        assert clearing not in F.cash_accounts(conn).values()
        banks = dict(conn.execute("SELECT description, account_bank FROM cash_transactions"))
        svc = conn.execute("SELECT invoice_kind FROM purchase_invoices WHERE invoice_no='25000003'").fetchone()[0]
        lines = conn.execute("SELECT account_code, subtotal, vat_amount FROM purchase_service_lines").fetchall()
    assert sorted(banks.values()) == sorted(["بنك الراجحى", "صندوق نقدية الرياض"])
    assert svc == "service" and lines == [("52014", 1000.0, 150.0)]
    # الخزائن والبنوك = الميزان (السندات + بند تسوية الإيداع غير المصدَّر)، ورأس المال من قيد التسويات
    assert _gl(F, "11111") == pytest.approx(2700.0)
    assert _gl(F, "11121") == pytest.approx(1150.0)
    assert _gl(F, "21101") == pytest.approx(-5000.0)
    assert _gl(F, "52014") == pytest.approx(1000.0)                 # المصروف من فاتورة الخدمة (بلا تكرار)
    _code, rows, bal = H.clearing_statement()
    assert bal == pytest.approx(0.0, abs=0.01) and rows            # كل بند ظاهر في كشف الوسيط ويصفر بالمطابقة
    cash_rows = [r for r in out["report"].rows if r[0] == "الخزائن والبنوك"]
    assert cash_rows and all(str(r[5]).startswith("✅") for r in cash_rows)
    fs = F.ifrs_statements("2025-01-01", out["as_of"])
    assert fs["checks"]["balanced"] and fs["checks"]["cash_reconciled"] and fs["checks"]["equity_reconciled"]
    cash_line = next(l for l in fs["sfp"] if "النقد وما في حكمه" in l["label"])
    assert cash_line["cur"] == pytest.approx(3850.0)              # بدون حساب الوسيط
    # إعادة التشغيل لا تكرر شيئاً
    again = H.run_hansa_import(**f)
    assert not again["stats"].get("receipts") and _gl(F, "11111") == pytest.approx(2700.0)


def test_reset_clears_service_lines(erp, hw_folder):
    F = erp
    _folder, f = hw_folder
    H.run_hansa_import(**f)
    F.set_reset_password("reset-test")
    res = F.reset_transactions("reset-test")
    assert os.path.exists(res["backup"])
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM purchase_service_lines").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM purchase_invoices").fetchone()[0] == 0


def test_import_page_hansa_tab_detects_files(erp, hw_folder):
    import time
    F = erp
    folder, _f = hw_folder
    st_testing = pytest.importorskip("streamlit.testing.v1")
    from conftest import ROOT
    at = st_testing.AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "import"
    at.session_state["hw_src"] = "folder"
    at.session_state["hw_folder"] = folder
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.tabs[0].label == "🔁 رفع ملفات HansaWorld الثمانية"          # أول تبويب في مركز الاستيراد
    assert any(b.label == "🔍 معاينة بدون حفظ" and not b.disabled for b in at.button)
    at.button(key="hw_dry").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("نتيجة المعاينة" in m.value for m in at.markdown)


def test_uploaded_files_detected_and_imported(erp, hw_folder):
    """الملفات المرفوعة من المتصفح (BytesIO بأسمائها) تُطابق تلقائياً وتُستورد مثل المجلد — معاً أو المتاح منها."""
    import io
    F = erp
    _folder, f = hw_folder
    items = [(os.path.basename(p), io.BytesIO(open(p, "rb").read())) for p in f.values()]
    items.append(("ملاحظات.xlsx", io.BytesIO(open(f["balance"], "rb").read())))   # ملف إضافي بنفس شيت الميزان
    files, names, unknown = H.match_hansa_sources(items)
    assert set(files) == set(f) and names["ledger"] == "دفتر استاذ.xlsx" and unknown == ["ملاحظات.xlsx"]
    out = H.run_hansa_import(dry_run=True, **files)            # معاينة بدون حفظ
    assert out["dry_run"] and out["stats"]["vouchers_bank_matched"] == 2
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cash_transactions").fetchone()[0] == 0
    for src in files.values():
        src.seek(0)
    out = H.run_hansa_import(**files)
    assert _gl(F, "11111") == pytest.approx(2700.0) and H.clearing_statement()[2] == pytest.approx(0.0, abs=0.01)
    # الملفات المتاحة فقط (بدون دفتر الأستاذ): تُستورد والسندات تذهب للوسيط، بلا تكرار لما سبق
    part = {k: io.BytesIO(open(f[k], "rb").read()) for k in ("customers", "suppliers")}
    again = H.run_hansa_import(**part)
    assert not again["stats"].get("receipts") and again["stats"]["skipped_existing"] > 0
