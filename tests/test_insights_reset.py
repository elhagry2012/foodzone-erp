# -*- coding: utf-8 -*-
"""التصفير الكامل (بعد نسخة احتياطية + عبارة تأكيد، مع بقاء المستخدمين)، تفصيل المصروفات، الحركات التفصيلية للسدادات
والمقبوضات، أفضل عميل/مورد/صنف، والأصناف الراكدة بلا خروج — والواجهات."""
import os
import time

import pytest

from conftest import ROOT, buy, sell


def _bank(F):
    with F.db() as conn:
        return F.cash_account_names(conn)[0]


def _exp(F):
    return next((c, n) for c, n in F.expense_accounts() if c.startswith("5"))


@pytest.fixture
def data(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10, d="2026-01-05")
    buy(F, supp, "ELH-T2", 20, 5, d="2026-01-05")
    sell(F, cust, "ELH-T1", 10, 20, d="2026-02-10")
    acc, name = _exp(F)
    F.save_voucher("صرف", "2026-02-15", _bank(F), F.CAT_EXPENSE, (acc, name), 700.0, None, "إيجار مخزن فبراير")
    F.save_voucher("قبض", "2026-02-20", _bank(F), F.CAT_PARTNER, cust, 230.0, None, "تحصيل")
    return F, cust, supp, acc


def test_full_reset_requires_phrase_and_keeps_users(data):
    F = data[0]
    F.set_reset_password("rp-test")
    with pytest.raises(F.UserError):
        F.reset_transactions("rp-test", full=True, confirm="خطأ")
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM business_partners").fetchone()[0] > 0
    res = F.reset_transactions("rp-test", full=True, confirm=F.FULL_RESET_PHRASE)
    assert os.path.exists(res["backup"]) and res["full"]
    with F.db() as conn:
        for t in ("business_partners", "inventory", "sales_invoices", "cash_transactions", "gl_lines", "journal_entries"):
            assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] >= 1
        assert conn.execute("SELECT COUNT(*) FROM chart_of_accounts").fetchone()[0] > 50
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] <= 2      # سطر افتتاحي يوثّق المسح
    assert F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])  # الدخول مستمر


def test_expense_details_and_cash_movements(data):
    F, cust, supp, acc = data
    rows, total = F.insights.expense_details("2026-01-01", "2026-12-31")
    assert total == pytest.approx(700.0) and rows[0][0] == acc
    moves = F.insights.cash_movements("2026-01-01", "2026-12-31")
    out = [m for m in moves if m["direction"] == "خارج"]
    inn = [m for m in moves if m["direction"] == "داخل"]
    assert len(out) == 1 and out[0]["kind"] == "مصروف" and out[0]["amount_out"] == pytest.approx(700.0)
    assert acc in out[0]["counter"]
    assert len(inn) == 1 and inn[0]["kind"] == "عميل" and inn[0]["party"] == cust[1]
    rep = F.run_report("cash_moves", dict(d_from="2026-01-01", d_to="2026-12-31"))
    assert rep.total[8] == pytest.approx(230.0) and rep.total[9] == pytest.approx(700.0)


def test_bests_and_stagnant_out(data):
    F, cust, supp, _ = data
    b = F.insights.dashboard_bests()
    assert b["customer"]["name"] == cust[1] and b["supplier"]["name"] == supp[1]
    assert b["item"]["code"] == "ELH-T1"
    rows, value = F.insights.stagnant_out_items(30, "2026-12-31")
    codes = {r[0]: r for r in rows}
    assert "ELH-T2" in codes and codes["ELH-T2"][7] == "لا توجد أي حركة خروج"       # لم يُبع قط
    assert codes["ELH-T1"][6] == "2026-02-10"                                         # آخر بيع
    assert value == pytest.approx(sum(r[5] for r in rows))
    rows, _ = F.insights.stagnant_out_items(400, "2026-12-31")
    assert not rows


def _app(F, page, **state):
    st_testing = pytest.importorskip("streamlit.testing.v1")
    at = st_testing.AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert not [e.value for e in at.error], [e.value for e in at.error]
    return at


def test_pages_show_new_sections(data):
    F = data[0]
    at = _app(F, "dashboard")
    text = " ".join(m.value for m in at.markdown)
    assert "أفضل عميل" in text and "أفضل مورد" in text and "أفضل صنف" in text
    assert {"تفصيل المصروفات", "الأصناف الراكدة"} <= {w for w in ("تفصيل المصروفات", "الأصناف الراكدة")
                                                      for e in at.expander if w in e.label}
    at = _app(F, "company")
    assert any("التصفير الكامل" in t.label for t in at.tabs)
    assert any("تصفير الآن" in (b.label or "") for b in at.button)
    _app(F, "cash")
    _app(F, "income")
