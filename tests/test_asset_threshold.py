# -*- coding: utf-8 -*-
"""حد رسملة الأصول الثابتة (IAS 16 / الأهمية النسبية): الأقل من 1,500 ر.س مصروف مباشر بتاريخ اقتنائه بلا إهلاك ولا مجمع،
ويظهر مع «عرض المستبعد»؛ 1,500 فأعلى أصل يُهلك. الدفتر متوازن وقائمة الدخل = الدفتر العام، والتعديل للمدير الرئيسي وحده."""
import pytest

D1, D2 = "2026-01-01", "2026-12-31"


def bal(F, code):
    o, dr, cr = F.gl_balances("0000-01-01", "2099-12-31")[1].get(code, (0, 0, 0))
    return round(o + dr - cr, 2)


def books_ok(F):
    st = F.ledger_status()
    assert st["balanced"] and not st["last_error"]
    f = F.income_figures(D1, D2)
    gl = F.run_report("gl_pl", dict(d_from=D1, d_to=D2)).rows[-1][2]
    assert f["net_profit"] == pytest.approx(gl, abs=0.01)
    with F.db() as conn:   # لا قيود يتيمة لأصول محذوفة
        assert not conn.execute("SELECT 1 FROM gl_entries g WHERE g.source_type='asset' AND NOT EXISTS "
                                "(SELECT 1 FROM fixed_assets a WHERE a.asset_id=g.source_id)").fetchone()


def low_acc(F):
    with F.db() as conn:
        return F.gl_accounts(conn)[F.LOW_VALUE_EXP_KEY]


def test_below_threshold_is_expensed(world):
    F, supp = world["F"], world["supp"]
    assert F.cap_threshold() == 1500
    before = F.income_figures(D1, D2)
    pid, _ = F.save_service_invoice("2026-02-01", supp, [dict(account="12105", description="طابعة", amount=1000),
                                                          dict(account="12105", description="لابتوب", amount=1500)])
    active = F.list_assets()
    assert [a["cost"] for a in active] == [1500] and active[0]["dep"] > 0     # 1,500 بالضبط أصل
    (small,) = [a for a in F.list_assets(status=None) if a["expensed"]]           # «عرض المستبعد»
    assert (small["cost"], small["dep"], small["nbv"], small["monthly"], small["status"]) == (1000, 0, 0, 0, F.ASSET_EXPENSED)
    assert F.asset_plan(small) == []
    # الدفتر: الأصل 1,500 فقط، والـ 1,000 مصروف بتاريخ الاقتناء، والمجمع للأصل الكبير وحده
    assert bal(F, "12105") == 1500 and bal(F, low_acc(F)) == 1000
    assert -bal(F, "22205") == pytest.approx(active[0]["dep"])
    assert all(r["asset_id"] != small["id"] for r in F.depreciation_schedule())
    assert sum(a["cost"] for a in F.list_assets()) == sum(r[3] for r in F.asset_reconciliation() if r[0] == "12105")
    f = F.income_figures(D1, D2)
    assert f["opex"] - before["opex"] == pytest.approx(1000) and f["opex_groups"]["admin"] - before["opex_groups"]["admin"] == 1000
    assert f["dep"] == pytest.approx(active[0]["dep"])
    rows, _total = F.insights.expense_details(D1, D2)
    assert any(r[0] == low_acc(F) and r[3] == 1000 for r in rows)
    books_ok(F)
    # تعديل الحد يعيد التصنيف والقيود؛ وحذف المستند لا يترك أصلاً ولا قيداً
    F.set_cap_threshold(500)
    assert sorted(a["cost"] for a in F.list_assets()) == [1000, 1500] and bal(F, "12105") == 2500 and bal(F, low_acc(F)) == 0
    books_ok(F)
    F.set_cap_threshold(1500)
    assert bal(F, low_acc(F)) == 1000
    F.delete_invoice("purchase", pid)
    assert F.list_assets(status=None) == [] and bal(F, "12105") == 0 and bal(F, low_acc(F)) == 0
    books_ok(F)


def test_manual_small_asset_with_payment(world):
    F = world["F"]
    with F.db() as conn:
        bank = conn.execute("SELECT account_code FROM chart_of_accounts WHERE account_code LIKE '111%' "
                            "AND COALESCE(is_group,0)=0 ORDER BY 1 LIMIT 1").fetchone()[0]
    aid, eid = F.add_asset("كرسي مكتب", "12105", "2026-03-10", 800, counter=bank, vat=120)
    a = F.get_asset(aid)
    assert eid and a["expensed"] and bal(F, "12105") == 0 and bal(F, low_acc(F)) == 800
    books_ok(F)


def test_threshold_only_for_main_admin(erp):
    F = erp
    F.set_setting(F.MAIN_ADMIN_KEY, "momar")
    try:
        for name in ("m.omar", "M_Omar", "ali"):
            F.set_current_user(name, "test", user=dict(username=name, is_admin=True, perms=[]))
            with pytest.raises(F.UserError):
                F.set_cap_threshold(2000)
        F.set_current_user("momar", "test", user=dict(username="momar", is_admin=True, perms=[]))
        assert F.set_cap_threshold(2000) == 2000 and F.cap_threshold() == 2000
        with pytest.raises(F.UserError):
            F.set_cap_threshold(-1)
    finally:
        F.set_current_user("tester", "test")
