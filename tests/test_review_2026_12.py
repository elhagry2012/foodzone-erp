# -*- coding: utf-8 -*-
"""مراجعة 2026-12: شاشة الدخول بلا اقتراحات تلقائية، تسريع التقارير بنفس النتائج، ونسبة الزكاة للسنة الميلادية."""
import os

import pytest

from conftest import ROOT, buy, sell

APP = os.path.join(ROOT, "streamlit_app.py")


def test_login_inputs_have_no_browser_suggestions_and_title_is_not_clipped(erp):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    user, pwd = at.text_input[0], at.text_input[1]
    assert user.label == "اسم المستخدم" and pwd.label == "كلمة المرور"
    assert user.proto.autocomplete == "off"
    assert pwd.proto.autocomplete == "one-time-code"
    css = "".join(m.value for m in at.markdown)
    assert 'InputInstructions"] { display:none' in css           # لا يظهر «Press Enter to submit form» داخل الخانة
    assert "padding-top:4.75rem" in css                           # العنوان أسفل شريط Streamlit العلوي
    assert "تسجيل الدخول" in css


def test_login_still_works_with_new_input_attributes(erp):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    at.text_input[0].set_value(erp.main_admin_user())
    at.text_input[1].set_value(os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["user"]["username"] == erp.main_admin_user()
    assert "login_pass" not in at.session_state                    # كلمة المرور لا تُحفظ في حالة الجلسة


def test_open_invoices_due_subtracts_post_discounts(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    pi = buy(F, supp, "ELH-T1", 100, 10)
    si, _, _ = sell(F, cust, "ELH-T1", 10, 50)
    with F.db() as conn:
        s_total = conn.execute("SELECT total_amount FROM sales_invoices WHERE invoice_id=?", (si,)).fetchone()[0]
        p_total = conn.execute("SELECT total_amount FROM purchase_invoices WHERE purchase_id=?", (pi,)).fetchone()[0]
    F.save_post_discount("sales", "2026-01-15", cust, 100, invoice_id=si)
    F.save_post_discount("purchase", "2026-01-15", supp, 20, invoice_id=pi, method=F.DISC_STOCK)
    with F.db() as conn:
        s_disc = F.invoice_discount_total(conn, "sales", si)
        p_disc = F.invoice_discount_total(conn, "purchase", pi)
    assert s_disc > 0 and p_disc > 0
    rem = {(r[0], r[4]): r[6] for r in F.open_invoices_due("2026-02-01")}
    assert rem[("c", cust[0])] == round(s_total - s_disc, 2)
    assert rem[("s", supp[0])] == round(p_total - p_disc, 2)


def test_credit_report_batch_balances_match_single_customer_status(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 100, 5)
    F.save_partner_record("customer", cust[0], cust[1], credit=(1000, "", "warn"))
    sell(F, cust, "ELH-T1", 50, 20)
    sell(F, cust, "ELH-T1", 5, 20, invoice=False)
    from elhagry_core import credit as C
    with F.db() as conn:
        assert C._all_balances(conn)[cust[0]] == pytest.approx(C._balance(conn, cust[0]))
    row = next(r for r in C.rep_credit_limits({}).rows if r[0] == cust[0])
    single = F.credit_status(cust[0], 0.0, "order")
    assert (row[5], row[6], row[8]) == (single["balance"], single["unbilled"], single["exposure"])


def test_zakat_rate_follows_period_days_over_354(erp):
    from elhagry_core import ifrs as I
    assert I.zakat_effective_rate("2026-01-01", "2026-12-31") == pytest.approx(0.025 * 365 / 354)
    assert I.zakat_effective_rate("2026-01-01", "2026-06-30") == pytest.approx(0.025 * 181 / 354)
    z = I.zakat_provision("2026-01-01", "2026-12-31")
    assert z["estimate"] == round(max(z["base"], 0.0) * z["rate"], 2)


def test_report_excel_and_pdf_open_directly_and_offer_save_as(erp, tmp_path, monkeypatch):
    """«📂 فتح» يبني الملف ويحفظ نسخة في exports ويفتحها مباشرة (لا تنزيل يدوي)، ثم «💾 حفظ باسم» للحفظ في أي مكان."""
    pytest.importorskip("streamlit")
    import time
    from streamlit.testing.v1 import AppTest
    if not hasattr(os, "startfile"):
        pytest.skip("الفتح المباشر لويندوز فقط")
    monkeypatch.setattr(erp.engine, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ELHAGRY_OPEN_LOCAL", "1")   # AppTest لا يمثّل متصفح localhost (عنوان IP وهمي)
    user = erp.authenticate(erp.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["user"] = user
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "reports"
    at.run()
    assert not at.exception
    opens = [b for b in at.button if (b.key or "").startswith("prep_rx_") or (b.key or "").startswith("prep_rp_")]
    assert {b.label for b in opens} == {"📂 فتح Excel", "📂 فتح PDF"}
    next(b for b in opens if b.label == "📂 فتح Excel").click().run()
    assert not at.exception and not at.error
    files = os.listdir(tmp_path / "exports")
    assert len(files) == 1 and files[0].startswith("report_") and files[0].endswith(".xlsx")
    assert (tmp_path / "exports" / files[0]).read_bytes()[:2] == b"PK"          # ملف Excel صالح
    saves = [b for b in at.get("download_button") if "حفظ Excel" in b.proto.label]
    assert saves


def test_open_locally_sanitizes_name_and_cleans_old_exports(erp, tmp_path, monkeypatch):
    import ast
    import re as _re
    import time as _time
    src = open(APP, encoding="utf-8").read()
    tree = ast.parse(src)
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("export_dir", "open_locally")
            or isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "EXPORT_KEEP_DAYS" for t in n.targets)]
    ns = {"os": os, "re": _re, "time": _time, "F": erp}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "x", "exec"), ns)
    monkeypatch.setattr(erp.engine, "DATA_DIR", str(tmp_path))
    old = tmp_path / "exports"
    old.mkdir()
    (old / "stale.pdf").write_bytes(b"x")
    os.utime(old / "stale.pdf", (_time.time() - 8 * 86400,) * 2)
    path = ns["open_locally"](b"%PDF-1.4", r'..\..\evil:/name?.pdf')
    assert os.path.dirname(path) == str(old) and path.endswith(".pdf")
    assert not (old / "stale.pdf").exists()
