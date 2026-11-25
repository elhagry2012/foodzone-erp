# -*- coding: utf-8 -*-
"""👁️ المعاينة السريعة والسلاسل المنبثقة: أمر بيع ← إذن تسليم (كلي/جزئي) ← فاتورة نهائية داخل نافذة واحدة،
مع شريط المسار والرجوع والإغلاق دون فقدان المدخلات، والقيد العكسي، وكشف الطرف، وكارت الصنف."""
import os
import time

import pytest

from conftest import ROOT, buy, sell

st_testing = pytest.importorskip("streamlit.testing.v1")
APP = os.path.join(ROOT, "streamlit_app.py")
D = "2026-03-10"


def _at(F, page, chain=None, **state):
    at = st_testing.AppTest.from_file(APP, default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    if chain:
        at.session_state["fz_chain"] = {"stack": list(chain), "open": True, "inputs": {}, "seq": 1}
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    _ok(at)
    return at


def _ok(at):
    assert not at.exception, [e.message for e in at.exception]
    assert not [e.value for e in at.error], [e.value for e in at.error]


def _btn(at, text):
    return next(b for b in at.button if text in (b.label or ""))


def _top(at):
    return at.session_state["fz_chain"]["stack"][-1]


def _order(F, cust, qty=10, price=100, d=D):
    oid = F.create_order("sales", d, cust, "", [F.make_line("ELH-T1", "صنف أول", "KG", qty, price)])
    return oid


def test_sales_chain_order_delivery_invoice(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10)
    oid = _order(F, cust)
    at = _at(F, "sales", chain=[{"t": "order", "k": "sales", "id": oid}])
    _btn(at, "الخطوة التالية: إذن تسليم").click().run()
    _ok(at)
    assert _top(at) == {"t": "deliver", "k": "sales", "order": oid}
    # تسليم جزئي: 4 من 10
    seg = next(s for s in at.get("button_group") if "dl_mode_sales" in (s.key or ""))
    seg.set_value("partial").run()
    _ok(at)
    q = next(n for n in at.number_input if "dl_q_sales" in (n.key or ""))
    assert q.value == 10.0
    q.set_value(4.0).run()
    # رجوع للأمر ثم التقدم مرة أخرى: الكمية المعدلة والوضع الجزئي محفوظان
    _btn(at, "رجوع للخطوة السابقة").click().run()
    assert _top(at)["t"] == "order"
    _btn(at, "الخطوة التالية: إذن تسليم").click().run()
    q = next(n for n in at.number_input if "dl_q_sales" in (n.key or ""))
    assert q.value == 4.0
    _btn(at, "حفظ إذن تسليم").click().run()
    _ok(at)
    top = _top(at)
    assert top["t"] == "ful"
    with F.db() as conn:
        delivered = conn.execute("SELECT delivered_qty FROM sales_order_lines WHERE order_id=?", (oid,)).fetchone()[0]
    assert delivered == 4.0
    _btn(at, "فاتورة نهائية من هذا الإذن").click().run()
    _ok(at)
    assert _top(at) == {"t": "review", "k": "sales", "ful": top["id"]}
    _btn(at, "اعتماد وإصدار الفاتورة").click().run()
    _ok(at)
    inv = _top(at)
    assert inv["t"] == "invoice"
    with F.db() as conn:
        total = conn.execute("SELECT total_amount FROM sales_invoices WHERE invoice_id=?", (inv["id"],)).fetchone()[0]
    assert total == pytest.approx(460.0)                 # 4 × 100 + 15%
    labels = [s for s in (_b.label for _b in at.button) if s]
    # شريط المسار: الأمر ← الإذن ← الفاتورة (القديم يُنقر للرجوع)
    assert any(f"أمر بيع #{oid}" in s for s in labels) and any("فاتورة ضريبية" in s for s in labels)
    # المتبقي من الأمر ما زال مفتوحاً للتسليم التالي
    _btn(at, f"أمر بيع #{oid}").click().run()
    assert _top(at)["t"] == "order"
    _btn(at, "الخطوة التالية: إذن تسليم").click().run()
    _ok(at)
    # بعد الحفظ تُنسى مدخلات الإذن السابق: الإذن التالي يبدأ «كلي» بالمتبقي (6)
    assert "الكمية الآن: **6**" in " ".join(m.value for m in at.markdown)


def test_close_keeps_inputs_and_resume(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10)
    oid = _order(F, cust)
    at = _at(F, "sales", chain=[{"t": "deliver", "k": "sales", "order": oid}])
    next(s for s in at.get("button_group") if "dl_mode_sales" in (s.key or "")).set_value("partial").run()
    next(n for n in at.number_input if "dl_q_sales" in (n.key or "")).set_value(3.0).run()
    _btn(at, "إغلاق").click().run()
    _ok(at)
    assert not at.session_state["fz_chain"]["open"]
    _btn(at, "استئناف المعاينة").click().run()
    _ok(at)
    assert at.session_state["fz_chain"]["open"]
    assert next(n for n in at.number_input if "dl_q_sales" in (n.key or "")).value == 3.0


def test_journal_quick_view_and_reverse(world):
    F = world["F"]
    with F.db() as conn:
        accs = [r[0] for r in conn.execute("SELECT account_code FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                           "ORDER BY account_code LIMIT 2")]
    eid, _ = F.save_journal(D, "قيد اختبار", [(accs[0], "أ", 500.0, 0.0, ""), (accs[1], "ب", 0.0, 500.0, "")])
    at = _at(F, "journal", chain=[{"t": "journal", "id": eid}])
    assert "متزن ✓" in " ".join(m.value for m in at.markdown)
    next(c for c in at.checkbox if "jv_rev_ok" in (c.key or "")).check().run()
    _btn(at, "قيد عكسي").click().run()
    _ok(at)
    rev = _top(at)
    assert rev["t"] == "journal" and rev["id"] != eid
    with F.db() as conn:
        lines = conn.execute("SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=? ORDER BY line_id",
                             (rev["id"],)).fetchall()
    assert lines == [(accs[0], 0.0, 500.0), (accs[1], 500.0, 0.0)]


@pytest.mark.parametrize("page,step", [
    ("customers", lambda w: {"t": "partner", "role": "customer", "code": w["cust"][0]}),
    ("inventory", lambda w: {"t": "item", "code": "ELH-T1"}),
])
def test_partner_and_item_quick_views(world, page, step):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10)
    sell(F, cust, "ELH-T1", 5, 20, d=D)
    at = _at(F, page, chain=[step(world)])
    assert at.session_state["fz_chain"]["open"]


def test_main_tables_have_eye_column(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    today = time.strftime("%Y-%m-%d")                    # الصفحات تعرض آخر 90 يوماً افتراضياً
    buy(F, supp, "ELH-T1", 50, 10, d=today)
    sell(F, cust, "ELH-T1", 5, 20, d=today)
    with F.db() as conn:
        accs = [r[0] for r in conn.execute("SELECT account_code FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                           "ORDER BY account_code LIMIT 2")]
    F.save_journal(today, "قيد", [(accs[0], "أ", 10.0, 0.0, ""), (accs[1], "ب", 0.0, 10.0, "")])
    for page, state in (("journal", {}), ("sales", {"flow_view_sales": "ord"}), ("sales", {"flow_view_sales": "inv"}),
                        ("inventory", {}), ("customers", {})):
        at = _at(F, page, **state)
        assert any("👁️" in list(df.value.columns) for df in at.dataframe), page


def test_journal_cannot_be_reversed_twice(world):
    """بعد عكس القيد والرجوع إليه: لا يظهر زر العكس مرة ثانية، والمحرك يرفض العكس الثاني."""
    F = world["F"]
    with F.db() as conn:
        accs = [r[0] for r in conn.execute("SELECT account_code FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                           "ORDER BY account_code LIMIT 2")]
    eid, _ = F.save_journal(D, "قيد اختبار", [(accs[0], "أ", 500.0, 0.0, ""), (accs[1], "ب", 0.0, 500.0, "")])
    at = _at(F, "journal", chain=[{"t": "journal", "id": eid}])
    next(c for c in at.checkbox if "jv_rev_ok" in (c.key or "")).check().run()
    _btn(at, "قيد عكسي").click().run()
    _ok(at)
    rev_id = _top(at)["id"]
    _btn(at, "رجوع للخطوة السابقة").click().run()
    _ok(at)
    assert _top(at) == {"t": "journal", "id": eid}
    assert not [c for c in at.checkbox if "jv_rev_ok" in (c.key or "")]
    assert not [b for b in at.button if (b.label or "") == "↩️ قيد عكسي"]
    assert any(f"القيد العكسي #{rev_id}" in (b.label or "") for b in at.button)
    with pytest.raises(F.UserError):
        F.reverse_journal(eid, D)
    with F.db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM journal_entries WHERE description LIKE ?", (f"قيد عكسي للقيد رقم {eid}%",)).fetchone()[0]
    assert n == 1


def test_partner_full_statement_button_navigates(world):
    """زر «فتح الكشف الكامل» داخل النافذة يغلقها وينتقل لصفحة كشف الحساب على الطرف نفسه."""
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10)
    sell(F, cust, "ELH-T1", 5, 20, d=D)
    at = _at(F, "customers", chain=[{"t": "partner", "role": "customer", "code": cust[0]}])
    _btn(at, "فتح الكشف الكامل").click().run()
    _ok(at)
    assert at.session_state["nav"] == "statement"
    assert not at.session_state["fz_chain"]["open"]
    assert at.session_state["stmt_party"] == cust[0]


def test_invoice_quick_view_hides_remaining_without_fin_permission(world):
    F, cust, supp = world["F"], world["cust"], world["supp"]
    buy(F, supp, "ELH-T1", 50, 10)
    inv_id = sell(F, cust, "ELH-T1", 5, 20, d=D)[0]
    at = _at(F, "sales", chain=[{"t": "invoice", "k": "sales", "id": inv_id}])
    assert any("المتبقي" in (m.value or "") or "مسددة" in (m.value or "") for m in at.markdown) or \
        any(mt.label == "المتبقي" for mt in at.metric)
    user = dict(at.session_state["user"])
    user["is_admin"] = False
    user["perms"] = {"sales", "sales.invoices", "sales.orders"}   # صفحة المبيعات بصلاحية تفصيلية لا تشمل sales.customer_fin
    assert not F.user_can_fin(user, "customer")
    at.session_state["user"] = user
    at.run()
    _ok(at)
    assert not any("المتبقي" in (m.value or "") for m in at.markdown)
    assert not any(mt.label in ("المتبقي", "المسدد") for mt in at.metric)
