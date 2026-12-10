# -*- coding: utf-8 -*-
"""بطاقات «تفصيل المصروفات بالحساب»: المصروف على حساب تكلفة مبيعات (41123 إيجار مستودعات) يدخل تكلفة المبيعات كما في
قائمة الدخل IFRS، لا «مصروفات أخرى»؛ فمجموع (عمومية + بيعية + أخرى + الإهلاك) = إجمالي المصروفات من الدفتر العام."""
import pytest

D1, D2 = "2026-01-01", "2026-12-31"


def _leaf(F, prefix):
    with F.db() as conn:
        r = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_code LIKE ? "
                         "AND COALESCE(is_group,0)=0 ORDER BY account_code LIMIT 1", (prefix + "%",)).fetchone()
    assert r, prefix
    return r


def test_cost_of_sales_account_is_not_other_expense(erp):
    F = erp
    with F.db() as conn:
        for code, name in (("41123", "ايجار مستودعات(ثلاجات)"), ("41125", "ايجار سيارات")):
            conn.execute("INSERT OR IGNORE INTO chart_of_accounts (account_code, account_name, account_type) VALUES (?,?,?)",
                         (code, name, F.TYPE_EXP))
    cash = _leaf(F, "111")
    before = F.income_figures(D1, D2)
    for code, amt in (("41123", 5000.0), ("41125", 300.0)):
        F.save_journal("2026-03-01", "إيجار", [(code, "", amt, 0.0, ""), (cash[0], cash[1], 0.0, amt, "")])
    f = F.income_figures(D1, D2)
    assert f["opex_groups"]["other"] == pytest.approx(300)          # 41125 فقط
    assert f["cos_exp"] == pytest.approx(5000)                      # 41123 تكلفة مبيعات
    assert f["cogs"] - before["cogs"] == pytest.approx(5000)
    assert f["opex"] - before["opex"] == pytest.approx(300)
    assert f["net_profit"] - before["net_profit"] == pytest.approx(-5300)   # صافي الربح لا يتغير بالتصنيف
    # المجموعات = إجمالي المصروفات بالحساب من الدفتر العام (نفس تصنيف IFRS)
    rows, total = F.insights.expense_details(D1, D2)
    assert sum(f["opex_groups"].values()) + f["dep"] == pytest.approx(total)
    assert "41123" not in {r[0] for r in rows}
    # التقرير الشهري يطابق قائمة الدخل
    tot = F.rep_monthly_pnl(dict(d_from=D1, d_to=D2)).total
    assert tot[2] == pytest.approx(f["cogs"]) and tot[7] == pytest.approx(300)
