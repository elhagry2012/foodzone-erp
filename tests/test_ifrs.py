# -*- coding: utf-8 -*-
"""القوائم المالية الخمس (IFRS / IAS): التوازن، مطابقة النقدية وحقوق الملكية، الزكاة بعد الربح قبل الزكاة،
المقارنات، والتصدير؛ والصفحة تعمل في الواجهة مع 👁️ كشف الحساب وصلاحية الدفتر العام."""
import os
import time
from datetime import date

import pytest

from conftest import ROOT, buy, sell

D1, D2 = "2026-01-01", "2026-12-31"


def _leaf(F, prefix):
    with F.db() as conn:
        r = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_code LIKE ? "
                         "AND COALESCE(is_group,0)=0 ORDER BY account_code LIMIT 1", (prefix + "%",)).fetchone()
    assert r, prefix
    return r


def _zakat_accounts(F):
    with F.db() as conn:
        rows = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_name LIKE ? "
                            "AND COALESCE(is_group,0)=0 ORDER BY account_code", ("%زكا%",)).fetchall()
    exp = next((r for r in rows if r[0].startswith("5")), None)
    pay = next((r for r in rows if r[0].startswith("22")), None)
    return exp, pay


def _line(lines, text):
    return next(l for l in lines if text in l["label"])


@pytest.fixture
def books(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 100, 10, d="2026-01-05")
    sell(F, cust, "ELH-T1", 40, 25, d="2026-02-10")
    cash, capital = _leaf(F, "111"), _leaf(F, "211")
    F.save_journal("2026-01-02", "رأس مال", [(cash[0], cash[1], 5000.0, 0.0, ""), (capital[0], capital[1], 0.0, 5000.0, "")])
    zexp, zpay = _zakat_accounts(F)
    if zexp and zpay:
        F.save_journal("2026-12-30", "مخصص زكاة", [(zexp[0], zexp[1], 50.0, 0.0, ""), (zpay[0], zpay[1], 0.0, 50.0, "")])
    return F, bool(zexp and zpay)


def test_statements_balance_and_reconcile(books):
    F, has_zakat = books
    fs = F.ifrs_statements(D1, D2)
    ch = fs["checks"]
    assert ch["balanced"] and ch["cash_reconciled"] and ch["equity_reconciled"]
    pl = fs["pl"]
    assert _line(pl, "الإيرادات من العقود")["cur"] == pytest.approx(1000.0)
    assert _line(pl, "تكلفة الإيرادات")["cur"] == pytest.approx(-400.0)
    assert _line(pl, "مجمل الربح")["cur"] == pytest.approx(600.0)
    pbt = _line(pl, "صافي الربح قبل الزكاة")["cur"]
    net = _line(pl, "صافي الربح / (الخسارة) للفترة")["cur"]
    labels = [l["label"] for l in pl]
    # الزكاة بعد «صافي الربح قبل الزكاة» مباشرة وقبل «صافي الربح للفترة» (IAS 12)
    assert labels.index("مخصص الزكاة وضريبة الدخل (IAS 12)") == labels.index("صافي الربح قبل الزكاة وضريبة الدخل") + 1
    assert labels.index("صافي الربح / (الخسارة) للفترة") == labels.index("مخصص الزكاة وضريبة الدخل (IAS 12)") + 1
    if has_zakat:
        assert pbt - net == pytest.approx(50.0)
        assert _line(fs["sfp"], "مخصص الزكاة وضريبة الدخل")["cur"] == pytest.approx(50.0)
    assert ch["profit"] == pytest.approx(net)
    sfp = fs["sfp"]
    assert _line(sfp, "النقد وما في حكمه")["cur"] == pytest.approx(5000.0)
    assert _line(sfp, "رأس المال")["cur"] == pytest.approx(5000.0)
    assert _line(sfp, "المخزون")["cur"] == pytest.approx(600.0)
    cf = fs["cf"]
    assert _line(cf, "رأس المال المدفوع")["cur"] == pytest.approx(5000.0)
    assert _line(cf, "صافي التغير في النقد")["cur"] == pytest.approx(5000.0)
    closing = fs["soce"][-1]["vals"]
    assert closing[0] == pytest.approx(5000.0) and closing[-1] == pytest.approx(ch["equity"])


def test_every_statement_has_english_name_and_standard(books):
    F = books[0]
    assert [s[0] for s in F.STATEMENTS] == ["sfp", "pl", "cf", "soce", "notes"]
    stds = {s[0]: s[3] for s in F.STATEMENTS}
    assert stds == {"sfp": "IAS 1", "pl": "IAS 1 & IFRS 15", "cf": "IAS 7", "soce": "IAS 1", "notes": "IAS 1 & IAS 8"}
    assert [s[2] for s in F.STATEMENTS] == ["Statement of Financial Position", "Statement of Profit or Loss & OCI",
                                            "Statement of Cash Flows", "Statement of Changes in Equity",
                                            "Notes & Accounting Policies"]
    fs = F.ifrs_statements(D1, D2)
    assert any("IAS 2" in l["label"] for l in fs["sfp"]) and any("IAS 16" in l["label"] for l in fs["sfp"])
    assert {p[1] for p in fs["policies"]} >= {"IAS 1", "IFRS 15", "IAS 2", "IAS 16", "IAS 12", "IAS 7", "IAS 8"}


def test_exports_build(books, tmp_path):
    F = books[0]
    fs = F.ifrs_statements(D1, D2)
    for key, *_ in F.STATEMENTS:
        rep = F.statement_report(fs, key)
        assert rep.rows
        F.export_report_xlsx(str(tmp_path / f"{key}.xlsx"), rep)
        F.build_report_pdf(str(tmp_path / f"{key}.pdf"), rep)
        assert (tmp_path / f"{key}.pdf").stat().st_size > 1000


def test_comparatives_use_prior_period(books):
    F = books[0]
    fs = F.ifrs_statements("2026-02-01", D2)
    assert fs["prior"] == ("2025-02-01", "2025-12-31") and fs["prior_position"] == "2026-01-31"
    sfp = fs["sfp"]
    assert _line(sfp, "النقد وما في حكمه")["pri"] == pytest.approx(5000.0)
    assert _line(sfp, "المخزون")["pri"] == pytest.approx(1000.0)
    assert fs["checks"]["balanced"] and fs["checks"]["cash_reconciled"] and fs["checks"]["equity_reconciled"]


def _app(F, page, user=None):
    st_testing = pytest.importorskip("streamlit.testing.v1")
    at = st_testing.AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = user or F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    return at


def test_ifrs_page_and_account_quick_view(books):
    F = books[0]
    at = _app(F, "ifrs")
    at.session_state["ifrs_from"] = date(2026, 1, 1)
    at.session_state["ifrs_to"] = date(2026, 12, 31)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert not [e.value for e in at.error]
    text = " ".join(m.value for m in at.markdown)
    for s in ("Statement of Financial Position", "Statement of Profit or Loss &amp; OCI", "Statement of Cash Flows",
              "Statement of Changes in Equity", "Notes &amp; Accounting Policies", "IAS 7", "IFRS 15", "IAS 12"):
        assert s in text, s
    labels = [t.label for t in at.tabs]
    assert labels[:5] == ["🏛️ المركز المالي", "📈 الدخل والدخل الشامل", "💧 التدفقات النقدية",
                          "🧾 التغيرات في حقوق الملكية", "📝 الإيضاحات والسياسات"]
    cash = _leaf(F, "111")[0]
    at.session_state["fz_chain"] = {"stack": [{"t": "account", "code": cash, "a": D1, "b": D2}],
                                    "open": True, "inputs": {}, "seq": 1}
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert any(m.label == "رصيد آخر المدة" and "5,000.00" in m.value for m in at.metric)


def test_ifrs_page_follows_ledger_permission(books):
    F = books[0]
    user = dict(F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"]))
    user["is_admin"] = False
    user["perms"] = {"dashboard"}
    at = _app(F, "ifrs", user)
    at.run()
    assert not at.exception
    assert at.session_state["nav"] != "ifrs"
