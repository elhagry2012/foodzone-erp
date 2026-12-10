# -*- coding: utf-8 -*-
"""التعديل المباشر، المرتجعات من الفاتورة، التسوية الجردية، إغلاق الخزينة، إلغاء الإشعارات، حالات كشف الحساب، بطاقات اللوحة.
بعد كل عملية تُطابَق حسابات المراقبة في الدفتر العام مع الدفاتر المساعدة."""
import io
import os
import time
from datetime import date, timedelta

import pytest

from conftest import ROOT, buy, sell
from elhagry_core import engine as E

TODAY = date.today().isoformat()
BANK = "الصندوق"


def ok_books(F):
    bad = [r for r in F.ledger.ledger_reconciliation(TODAY) if abs(r[3]) > 0.02]
    assert not bad, bad
    errs = [r for r in F.integrity_check() if r[0] == "خطأ"]
    assert not errs, errs


def bal(F, code):
    return round(F.fetch_partner_statement(code, scope="both")[4], 2)


def stock(F, code="ELH-T1"):
    with F.db() as conn:
        return conn.execute("SELECT quantity, cost_price FROM inventory WHERE item_code=?", (code,)).fetchone()


def bank(F):
    with F.db() as conn:
        return F.cash_account_names(conn)[0]


def invoice(F, kind, iid):
    c = F.FLOW[kind]
    with F.db() as conn:
        return conn.execute(f"SELECT total_amount, paid_amount, status FROM {c['inv']} WHERE {c['iid']}=?", (iid,)).fetchone()


@pytest.fixture
def w(world):
    F = world["F"]
    world["pid"] = buy(F, world["supp"], "ELH-T1", 100, 10)
    world["sid"], world["did"], world["oid"] = sell(F, world["cust"], "ELH-T1", 20, 15)   # 300 + 45 = 345
    ok_books(F)
    return world


def as_user(F, name="other.admin", is_admin=True, perms=()):
    E.set_current_user(name, "test", dict(username=name, is_admin=is_admin, perms=set(perms)))


# ------------------------------------------------------------ التعديل المباشر
def test_direct_edit_only_for_main_admin(w):
    F = w["F"]
    v = F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 100, ("sales", w["sid"]), "")
    head, lines = F.load_invoice("sales", w["sid"])
    oh, ol = F.load_order("sales", w["oid"])
    calls = [lambda: F.edit_voucher(v, "قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 90),
             lambda: F.update_invoice("sales", w["sid"], dict(date="2026-01-10", party=w["cust"]), lines),
             lambda: F.edit_invoice_totals("sales", w["sid"], dict(date="2026-01-10", party=w["cust"]), 1, 0),
             lambda: F.update_order("sales", w["oid"], oh, ol),
             lambda: F.update_fulfilment("sales", w["did"], "2026-01-10", "", [])]
    for name, adm, perms in (("other.admin", True, ()), ("clerk", False, ("modify", "cash", "sales")),
                             ("test.admin", False, ("modify",))):
        as_user(F, name, adm, perms)
        for call in calls:
            with pytest.raises(F.UserError, match="المدير الرئيسي"):
                call()
    as_user(F, "Test.Admin")   # نفس الاسم بحالة أحرف مختلفة
    calls[0]()


def test_edit_voucher_same_number_reposts(w):
    F = w["F"]
    v = F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 345, ("sales", w["sid"]), "")
    assert bal(F, w["cust"][0]) == 0 and invoice(F, "sales", w["sid"])[2] != "مفتوحة"
    assert F.edit_voucher(v, "قبض", "2026-01-13", bank(F), F.CAT_PARTNER, w["cust"], 200, "تصحيح") == 0
    assert bal(F, w["cust"][0]) == 145 and invoice(F, "sales", w["sid"])[1:] == (200, "مفتوحة")
    assert F.edit_voucher(v, "قبض", "2026-01-13", bank(F), F.CAT_PARTNER, w["cust"], 400) == 55   # الزيادة تحت الحساب
    assert bal(F, w["cust"][0]) == -55 and invoice(F, "sales", w["sid"])[1] == 345
    ok_books(F)
    F.edit_voucher(v, "صرف", "2026-01-13", bank(F), F.CAT_PARTNER, w["supp"], 50)   # تبديل النوع والطرف يفك الربط
    assert invoice(F, "sales", w["sid"])[1] == 0 and bal(F, w["cust"][0]) == 345 and bal(F, w["supp"][0]) == -1100
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*), MAX(trans_id) FROM cash_transactions").fetchone() == (1, v)
    ok_books(F)


def test_edit_invoice_lines_changes_delivery_stock_and_balance(w):
    F = w["F"]
    no = F.invoice_number("sales", w["sid"])
    F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 345, ("sales", w["sid"]), "")
    _, lines = F.load_invoice("sales", w["sid"])
    lines[0]["qty"] = 10
    F.update_invoice("sales", w["sid"], dict(date="2026-01-10", party=w["cust"]), lines)
    assert F.invoice_number("sales", w["sid"]) == no
    assert stock(F)[0] == 90 and bal(F, w["cust"][0]) == -172.5
    assert invoice(F, "sales", w["sid"])[:2] == (172.5, 172.5)
    ok_books(F)
    _, pl = F.load_invoice("purchase", w["pid"])
    pl[0]["price"] = 12
    F.update_invoice("purchase", w["pid"], dict(date="2026-01-05", party=w["supp"]), pl)
    assert stock(F) == (90, 12) and bal(F, w["supp"][0]) == -1380
    ok_books(F)


def test_edit_order_and_uninvoiced_delivery(w):
    F = w["F"]
    _, did, oid = sell(F, w["cust"], "ELH-T1", 10, 20, invoice=False)
    h, lines = F.load_fulfilment("sales", did)
    lines[0]["qty"] = 4
    F.update_fulfilment("sales", did, "2026-01-11", "", lines)
    assert stock(F)[0] == 76
    oh, ol = F.load_order("sales", oid)
    assert ol[0]["done"] == 4 and oh["status"] == F.FLOW["sales"]["partial"]
    with F.db() as conn:
        assert conn.execute("SELECT invoiced_qty FROM sales_order_lines WHERE order_id=?", (oid,)).fetchone()[0] == 0
    ok_books(F)
    ol[0]["qty"] = 3
    with pytest.raises(F.UserError):
        F.update_order("sales", oid, oh, ol)
    ol[0]["qty"] = 4
    F.update_order("sales", oid, oh, ol)
    assert F.load_order("sales", oid)[0]["status"] == F.FLOW["sales"]["full"]
    iid = F.invoice_from_fulfilments("sales", w["cust"][0], [did], "2026-01-12")[0]
    assert invoice(F, "sales", iid)[0] == 92
    ok_books(F)


# ------------------------------------------------------------ المرتجعات
@pytest.mark.parametrize("kind,iid,sign", [("sales", "sid", 1), ("purchase", "pid", -1)])
def test_invoice_return_partial_full_edit_delete(w, kind, iid, sign):
    F, inv = w["F"], w[iid]
    party = w["cust" if kind == "sales" else "supp"][0]
    q0, b0 = stock(F)[0], bal(F, party)
    key = F.returnable_lines(kind, inv)["rows"][0]["key"]
    no, total, freed = F.save_invoice_return(kind, inv, "2026-02-01", {key: 5})
    unit = 17.25 if kind == "sales" else 11.5
    assert total == 5 * unit and freed == 0
    assert stock(F)[0] == q0 + sign * 5 and bal(F, party) == round(b0 - sign * total, 2)
    assert F.invoice_payment_prefill(kind, inv)["remaining"] == round(abs(b0) - total, 2)
    ok_books(F)
    with pytest.raises(F.UserError, match="أكبر من المتاح"):
        F.save_invoice_return(kind, inv, "2026-02-01", {key: 1000})
    no2, total2, _ = F.save_invoice_return(kind, inv, "2026-02-01", {key: 8}, return_no=no)   # تعديل بنفس الرقم
    assert no2 == no and total2 == 8 * unit and stock(F)[0] == q0 + sign * 8
    ok_books(F)
    F.delete_return_group(no)
    assert stock(F)[0] == q0 and bal(F, party) == b0
    ok_books(F)


def test_full_return_of_paid_and_discounted_invoice(w):
    F = w["F"]
    F.save_post_discount("sales", "2026-01-11", w["cust"], 30, invoice_id=w["sid"])   # 34.5
    F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 310.5, ("sales", w["sid"]), "")
    r = F.returnable_lines("sales", w["sid"])["rows"][0]
    no, total, freed = F.save_invoice_return("sales", w["sid"], "2026-02-01", {r["key"]: r["remaining"]})
    assert (total, freed) == (310.5, 310.5) and bal(F, w["cust"][0]) == -310.5
    assert [a["available"] for a in F.list_advances(kind="sales")] == [310.5]
    ok_books(F)
    with F.db() as conn:
        did = conn.execute("SELECT discount_id FROM post_discounts").fetchone()[0]
    with pytest.raises(F.UserError, match="مرتجع"):
        F.cancel_post_discount(did, "رفض")


# ------------------------------------------------------------ إلغاء الإشعار
def test_cancel_discount_restores_everything(w):
    F = w["F"]
    did, no, _ = F.save_post_discount("sales", "2026-01-11", w["cust"], 100, invoice_id=w["sid"])
    assert bal(F, w["cust"][0]) == 230
    with pytest.raises(F.UserError, match="سبب"):
        F.cancel_post_discount(did, " ")
    as_user(F, "clerk", False, ("sales", "sales.discount", "modify"))
    with pytest.raises(F.UserError, match="صلاحية"):
        F.cancel_post_discount(did, "رفض المدير")
    as_user(F, "clerk", False, ("sales", "sales.discount", "sales.discount_cancel"))
    F.cancel_post_discount(did, "رفض المدير")
    E.set_current_user("tester", "test")
    assert bal(F, w["cust"][0]) == 345 and not F.list_post_discounts("sales")
    assert F.list_cancelled_discounts("sales")[0][7] == "رفض المدير"
    pid, *_ = F.save_post_discount("purchase", "2026-01-11", w["supp"], 100, invoice_id=w["pid"], method=F.DISC_STOCK)
    F.cancel_post_discount(pid, "رفض")
    assert bal(F, w["supp"][0]) == -1150 and stock(F) == (80, 10)
    ok_books(F)


# ------------------------------------------------------------ الجرد
def test_stock_count_shortage_surplus_and_cancel(w):
    F = w["F"]
    p0 = F.fetch_dashboard_metrics()["profit"]
    res = F.save_stock_count(TODAY, {"ELH-T1": 77, "ELH-T2": 4}, costs={"ELH-T2": 5})
    assert (res["shortage"], res["surplus"]) == (30, 20) and stock(F)[0] == 77 and stock(F, "ELH-T2") == (4, 5)
    assert round(F.fetch_dashboard_metrics()["profit"] - p0, 2) == -10
    ok_books(F)
    with pytest.raises(F.UserError):
        F.save_stock_count(TODAY, {"ELH-T1": -1})
    with pytest.raises(F.UserError):
        F.save_stock_count(TODAY, {"ELH-T1": float("nan")})
    F.delete_stock_count(res["id"])
    assert stock(F)[0] == 80 and stock(F, "ELH-T2")[0] == 0
    ok_books(F)


def test_stocktake_sheet_round_trip(w, tmp_path):
    from openpyxl import load_workbook
    F, p = w["F"], str(tmp_path / "s.xlsx")
    assert F.build_stocktake_xlsx(p, True) == 1 and F.build_stocktake_xlsx(p, False) == 2
    wb = load_workbook(p)
    ws = wb.active
    assert ws.sheet_view.rightToLeft and [c.value for c in ws[5]][1] == "الكود"
    row = next(r for r in ws.iter_rows(min_row=6) if r[1].value == "ELH-T1")
    assert row[4].value == 80
    row[5].value = 79
    buf = io.BytesIO()
    wb.save(buf)
    assert F.read_stocktake_xlsx(buf.getvalue()) == {"ELH-T1": 79}


# ------------------------------------------------------------ إغلاق الخزينة
def test_cash_day_close_and_next_day(w):
    F, tomorrow = w["F"], (date.today() + timedelta(days=1)).isoformat()
    v = F.save_voucher("قبض", TODAY, bank(F), F.CAT_PARTNER, w["cust"], 100, None, "")
    res = F.close_cash_day(TODAY)
    assert res["closing"] == 100 and res["next_day"] == tomorrow == F.cash_work_date()
    as_user(F, "clerk", False, ("cash", "modify", "closure"))
    with pytest.raises(F.UserError, match="مغلق"):
        F.save_voucher("قبض", TODAY, bank(F), F.CAT_PARTNER, w["cust"], 1, None, "")
    with pytest.raises(F.UserError):
        F.delete_voucher(v)
    with pytest.raises(F.UserError, match="المدير الرئيسي"):
        F.reopen_cash_day()
    F.save_voucher("قبض", tomorrow, bank(F), F.CAT_PARTNER, w["cust"], 5, None, "")
    as_user(F, "test.admin")
    F.edit_voucher(v, "قبض", TODAY, bank(F), F.CAT_PARTNER, w["cust"], 90)
    assert F.list_cash_closures()[0]["now"] == 90
    assert F.reopen_cash_day() == TODAY and F.cash_work_date() == TODAY


# ------------------------------------------------------------ حالات الكشف والتقرير
def test_statement_statuses_and_open_report(w):
    F = w["F"]
    s2, *_ = sell(F, w["cust"], "ELH-T1", 2, 100)
    s3, *_ = sell(F, w["cust"], "ELH-T1", 1, 100)
    F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 345, ("sales", w["sid"]), "")
    F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 30, ("sales", s2), "")
    F.save_voucher("قبض", "2026-01-12", bank(F), F.CAT_PARTNER, w["cust"], 50, None, "")
    keys = F.fetch_partner_statement(w["cust"][0], True)[5]
    got = dict(zip(keys, F.statement_statuses(keys)))
    assert got[("sales", w["sid"])] == F.ST_PAID and got[("sales", s2)].startswith(F.ST_PARTIAL) and got[("sales", s3)] == F.ST_OPEN
    assert list(got.values()).count(F.ST_ADVANCE) == 1
    rep = F.run_report("open_all", {})
    assert {(r[1], r[9]) for r in rep.rows if r[0] == "عميل"} >= {(F.invoice_number("sales", s2), F.ST_PARTIAL),
                                                                  (F.invoice_number("sales", s3), F.ST_OPEN)}
    assert F.invoice_number("sales", w["sid"]) not in {r[1] for r in rep.rows}
    assert [r[8] for r in rep.rows if r[9] == F.ST_ADVANCE] == [50] and any(r[0] == "مورد" for r in rep.rows)


def test_item_info_and_partner_basics(w):
    F = w["F"]
    buy(F, w["supp"], "ELH-T1", 20, 15, d="2026-02-01")
    i = F.item_purchase_info("ELH-T1")
    assert (i["qty"], i["avg"], i["last"], i["last_date"]) == (100, 11, 15, "2026-02-01")
    assert F.item_purchase_info("ELH-T2")["last"] is None
    b = F.partner_basics(w["cust"][0])
    F.update_partner_basics(w["cust"][0], b["name"], "0500", "", "الرياض", "1010", "3000", "مندوب أ", b["first_invoice"])
    b = F.partner_basics(w["cust"][0])
    assert (b["phone"], b["address"], b["cr"], b["vat"], b["rep"]) == ("0500", "الرياض", "1010", "3000", "مندوب أ")


def test_full_reset_leaves_nothing(w):
    F = w["F"]
    F.save_stock_count(TODAY, {"ELH-T1": 70})
    F.close_cash_day(TODAY)
    F.reset_transactions("2026", True, True, F.FULL_RESET_PHRASE)
    with F.db() as conn:
        for t in ("business_partners", "inventory", "sales_invoices", "cash_transactions", "stock_counts", "cash_closures",
                  "sales_reps", "gl_entries", "journal_entries", "returns_invoices", "cancelled_discounts"):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
                assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t
    m = F.fetch_dashboard_metrics()
    assert all(abs(m[k]) < 0.005 for k in ("sales", "gross", "expenses", "profit", "cash_total", "recv", "payb", "stock"))


# ------------------------------------------------------------ الواجهة
def _open(F, page, user=None, chain=None, **state):
    st_testing = pytest.importorskip("streamlit.testing.v1")
    at = st_testing.AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=180)
    at.session_state["user"] = user or F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    if chain:
        at.session_state["fz_chain"] = {"stack": list(chain), "open": True, "inputs": {}, "seq": 1}
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    return at


def test_dashboard_cards_per_user(w):
    F = w["F"]
    F.save_user_account(None, "clerk.d", "موظف", "Clerk-1234", "Clerk-1234", False, True, ["dashboard", "dashboard.sales"])
    at = _open(F, "dashboard", F.authenticate("clerk.d", "Clerk-1234"))
    assert [m.label for m in at.metric] == ["صافي المبيعات (قبل الضريبة)"]
    labels = [m.label for m in _open(F, "dashboard").metric]
    assert {"إجمالي المصروفات", "صافي الربح", "البنوك", "قيمة المخزون"} <= set(labels) and len(labels) == 10


DIRECT = "تعديل مباشر بنفس الرقم"


def test_edit_tools_hidden_from_other_admin(w):
    F = w["F"]
    F.save_user_account(None, "admin.b", "مدير", "Admin-1234", "Admin-1234", True, True, [])
    v = F.save_voucher("قبض", TODAY, bank(F), F.CAT_PARTNER, w["cust"], 100, None, "")
    j = F.save_journal("2026-01-01", "قيد", [(c, n, dr, cr, "") for (c, n), dr, cr in zip(_two_accounts(F), (5, 0), (0, 5))])[0]
    other = F.authenticate("admin.b", "Admin-1234")
    for page, step in (("cash", {"t": "voucher", "id": v}), ("sales", {"t": "invoice", "k": "sales", "id": w["sid"]}),
                       ("sales", {"t": "order", "k": "sales", "id": w["oid"]}), ("journal", {"t": "journal", "id": j}),
                       ("sales", {"t": "ful", "k": "sales", "id": w["did"]})):
        assert any(DIRECT in e.label for e in _open(F, page, chain=[step]).expander), step
        assert not any(DIRECT in e.label for e in _open(F, page, other, [step]).expander), step


def _two_accounts(F):
    with F.db() as conn:
        return conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 AND "
                            "account_code LIKE '5%' LIMIT 2").fetchall()


def test_edit_forms_render_and_save(w):
    F = w["F"]
    v = F.save_voucher("قبض", TODAY, bank(F), F.CAT_PARTNER, w["cust"], 100, None, "")
    at = _open(F, "cash", chain=[{"t": "voucher", "id": v}], **{f"qv_x_ve_{v}": True})
    next(n for n in at.number_input if n.key == f"qv_ve_{v}_m").set_value(120.0).run()
    next(b for b in at.button if b.key == f"qv_ve_{v}_go").click().run()
    assert not at.exception and not at.error
    with F.db() as conn:
        assert conn.execute("SELECT amount FROM cash_transactions WHERE trans_id=?", (v,)).fetchone()[0] == 120
    sid, did, oid = sell(F, w["cust"], "ELH-T1", 1, 10, invoice=False)
    j = F.save_journal("2026-01-01", "قيد", [(c, n, dr, cr, "") for (c, n), dr, cr in zip(_two_accounts(F), (5, 0), (0, 5))])[0]
    for step, key, go in (({"t": "invoice", "k": "sales", "id": w["sid"]}, f"qv_x_ie_sales_{w['sid']}", f"qv_ie_sales_{w['sid']}_go"),
                          ({"t": "invoice", "k": "purchase", "id": w["pid"]}, f"qv_x_ie_purchase_{w['pid']}",
                           f"qv_ie_purchase_{w['pid']}_go"),
                          ({"t": "order", "k": "sales", "id": oid}, f"qv_x_oe_sales_{oid}", f"qv_oe_sales_{oid}_go"),
                          ({"t": "ful", "k": "sales", "id": did}, f"qv_x_fe_sales_{did}", f"qv_fe_sales_{did}_go"),
                          ({"t": "journal", "id": j}, f"qv_x_je_{j}", f"qv_je_{j}_go")):
        before = (stock(F), bal(F, w["cust"][0]), bal(F, w["supp"][0]))
        at = _open(F, "sales", chain=[step], **{key: True})
        next(b for b in at.button if b.key == go).click().run()
        assert not at.exception and not at.error, (step, [e.value for e in at.error])
        assert before == (stock(F), bal(F, w["cust"][0]), bal(F, w["supp"][0]))   # حفظ بلا تغيير لا يغيّر شيئاً
    ok_books(F)


def test_return_from_quick_view_and_lists(w):
    F = w["F"]
    k = f"qv_rt_sales_{w['sid']}_new"
    at = _open(F, "sales", chain=[{"t": "invoice", "k": "sales", "id": w["sid"]}], **{f"qv_x_rt_sales_{w['sid']}": True})
    next(b for b in at.button if b.key == f"{k}_all").click().run()
    next(b for b in at.button if b.key == f"{k}_go").click().run()
    assert not at.exception and not at.error
    assert stock(F)[0] == 100 and bal(F, w["cust"][0]) == 0
    with F.db() as conn:
        rid = conn.execute("SELECT return_id FROM returns_invoices").fetchone()[0]
    _open(F, "sales", chain=[{"t": "return", "id": rid}])
    _open(F, "sales", flow_view_sales="ret")
    did = F.save_post_discount("purchase", "2026-01-11", w["supp"], 10, invoice_id=w["pid"])[0]
    _open(F, "discounts", chain=[{"t": "discount", "id": did}])
    ok_books(F)


def test_partner_edit_and_pages(w):
    F, code = w["F"], w["cust"][0]
    at = _open(F, "customers", chain=[{"t": "partner", "role": "customer", "code": code}])
    next(b for b in at.button if b.key == f"qv_pt_editbtn_{code}").click().run()
    next(t for t in at.text_input if t.label == "الهاتف" and not t.value and t.form_id == f"qv_pt_form_{code}").set_value("0555")
    next(b for b in at.button if b.label == "💾 حفظ البيانات").click().run()
    assert not at.exception and not at.error and F.partner_basics(code)["phone"] == "0555"
    at = _open(F, "inventory")
    assert any("التسوية الجردية" in t.label for t in at.tabs)
    _open(F, "cash", cash_close_box=True)
    _open(F, "statement", stmt_party=code)
    at = _open(F, "purchase", flow_view_purchase="ord", ord_item_purchase="ELH-T1")
    assert {"متوسط التكلفة الحالي", "الكمية المتواجدة في المخزن", "آخر سعر شراء"} <= {m.label for m in at.metric}
