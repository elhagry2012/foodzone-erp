# -*- coding: utf-8 -*-
"""فواتير الخدمات من الموردين، الفواتير المفتوحة/المسددة جزئياً في الخزينة، تقرير مديونية العملاء والموردين
مع «المشتركين»، تقرير مخصص الزكاة (IAS 12)، وتنظيم أقسام التقارير."""
import os
import time

import pytest

from conftest import ROOT, buy, sell

D = "2026-03-10"


def _bank(F):
    with F.db() as conn:
        return F.cash_account_names(conn)[0]


def _exp_account(F, prefix="5"):
    return next((c, n) for c, n in F.expense_accounts() if c.startswith(prefix))


def _stock(F):
    with F.db() as conn:
        return conn.execute("SELECT COALESCE(SUM(quantity),0), COALESCE(SUM(quantity*cost_price),0) FROM inventory").fetchone()


def _gl(F, code):
    info, data = F.gl_balances("0000-01-01", "2099-12-31")
    o, dr, cr = data.get(code, (0.0, 0.0, 0.0))
    return round(o + dr - cr, 2)


# ---------------------------------------------------------------- فواتير الخدمات
def test_direct_service_invoice_posts_expense_without_stock(world):
    F, supp = world["F"], world["supp"]
    buy(F, supp, "ELH-T1", 10, 10)
    before = _stock(F)
    acc, name = _exp_account(F)
    iid, total = F.save_service_invoice(D, supp, [dict(account=acc, description="إيجار مخزن مارس", amount=1000.0)],
                                        supplier_ref="R-77")
    assert total == pytest.approx(1150.0)
    assert _stock(F) == before                       # لا حركة مخزنية
    with F.db() as conn:
        h = conn.execute("SELECT invoice_kind, source_type, status FROM purchase_invoices WHERE purchase_id=?", (iid,)).fetchone()
        assert conn.execute("SELECT COUNT(*) FROM purchase_invoice_lines WHERE purchase_id=?", (iid,)).fetchone()[0] == 0
    assert h == ("service", "خدمة", "مفتوحة")
    # الترحيل: المصروف مدين، والمورد دائن بالإجمالي
    assert _gl(F, acc) == pytest.approx(1000.0)
    # قائمة الدخل: المصروف ظاهر، وصافي المشتريات (بضاعة) لا يشمل الخدمة، وضريبة المدخلات تشملها
    f = F.income_figures("2026-01-01", "2026-12-31")
    assert dict(f["expenses"]).get(name) == pytest.approx(1000.0)
    assert f["net_purchases"] == pytest.approx(100.0)
    assert f["in_vat"] == pytest.approx(15.0 + 150.0)
    # كشف حساب المورد
    info, rows, d, c, bal = F.fetch_partner_statement(supp[0], scope="supplier")
    assert bal == pytest.approx(-(115.0 + 1150.0))
    # الفواتير المفتوحة للسداد + سداد جزئي ثم كلي
    opens = {r["inv_id"]: r for r in F.party_open_invoices("purchase", supp[0])}
    assert opens[iid]["status"] == "مفتوحة" and opens[iid]["remaining"] == pytest.approx(1150.0)
    F.save_voucher("صرف", D, _bank(F), F.CAT_PARTNER, supp, 400.0, ("purchase", iid))
    opens = {r["inv_id"]: r for r in F.party_open_invoices("purchase", supp[0])}
    assert opens[iid]["status"] == "مسددة جزئياً"
    assert (opens[iid]["paid"], opens[iid]["remaining"]) == (pytest.approx(400.0), pytest.approx(750.0))
    F.save_voucher("صرف", D, _bank(F), F.CAT_PARTNER, supp, 750.0, ("purchase", iid))
    assert iid not in {r["inv_id"] for r in F.party_open_invoices("purchase", supp[0])}
    with F.db() as conn:
        assert conn.execute("SELECT status FROM purchase_invoices WHERE purchase_id=?", (iid,)).fetchone()[0] == "مغلقة"
    # فحص سلامة البيانات لا يعتبر فاتورة الخدمة «بلا بنود»
    problems = [p for p in F.integrity_check() if "فواتير" in str(p) and str(iid) in str(p)]
    assert not problems


def test_service_order_skips_receipt_and_reopens_on_delete(world):
    F, supp = world["F"], world["supp"]
    acc, _ = _exp_account(F, "4")
    oid = F.create_service_order(D, supp, [dict(account=acc, description="نقل بضاعة", amount=500.0, vat=False)])
    assert oid in {o["order_id"] for o in F.service_orders()}
    iid, total = F.save_service_invoice(D, order_id=oid)
    assert total == pytest.approx(500.0)
    assert oid not in {o["order_id"] for o in F.service_orders()}
    with pytest.raises(F.UserError):
        F.save_service_invoice(D, order_id=oid)          # لا فوترة مزدوجة
    F.delete_invoice("purchase", iid)
    assert oid in {o["order_id"] for o in F.service_orders()}
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM purchase_service_lines WHERE purchase_id=?", (iid,)).fetchone()[0] == 0


def test_service_lines_validate_accounts(world):
    F, supp = world["F"], world["supp"]
    with pytest.raises(F.UserError):
        F.save_service_invoice(D, supp, [dict(account="11310", amount=100.0)])   # حساب أصول وليس مصروفاً
    with pytest.raises(F.UserError):
        F.save_service_invoice(D, supp, [])


# ---------------------------------------------------------------- تقرير المديونية و«المشتركين»
@pytest.fixture
def shared(world):
    F = world["F"]
    c = F.save_partner_record("customer", None, "شركة المشترك")
    s = F.save_partner_record("supplier", None, "شركة المشترك")
    buy(F, (s, "شركة المشترك"), "ELH-T1", 10, 10)               # له 115
    sell(F, (c, "شركة المشترك"), "ELH-T1", 4, 50, d=D)          # عليه 230
    buy(F, world["supp"], "ELH-T1", 5, 10)                      # مورد عادي له 57.5
    sell(F, world["cust"], "ELH-T1", 2, 20, d=D)                # عميل عادي عليه 46
    return F, c, s


def test_debts_merge_shared_keeps_everyone(shared, world):
    F, c, s = shared
    rows = F.party_debts(d_to="2026-12-31", merge_shared=True)
    merged = [r for r in rows if r["kind"].startswith("مشترك")]
    assert len(merged) == 1
    m = merged[0]
    assert m["c_codes"] == [c] and m["s_codes"] == [s]
    assert (m["c_bal"], m["s_bal"], m["net"]) == (pytest.approx(230.0), pytest.approx(115.0), pytest.approx(115.0))
    # بقية العملاء والموردين ظاهرون كما هم
    kinds = {(r["kind"], r["name"]) for r in rows}
    assert ("عميل", world["cust"][1]) in kinds and ("مورد", world["supp"][1]) in kinds
    # بدون دمج: سطران منفصلان للمشترك
    rows2 = F.party_debts(d_to="2026-12-31", merge_shared=False)
    sh = [r for r in rows2 if r["name"] == "شركة المشترك"]
    assert {r["kind"] for r in sh} == {"عميل", "مورد"} and len(rows2) == len(rows) + 1
    # الفلاتر: نوع الطرف والبحث
    assert all(r["c_codes"] for r in F.party_debts(d_to="2026-12-31", ptype="customer"))
    assert [r["name"] for r in F.party_debts(d_to="2026-12-31", q="المشترك")] == ["شركة المشترك"]
    rep = F.run_report("party_debts", dict(d_from="2026-01-01", d_to="2026-12-31", merge_shared=True))
    assert rep.columns[5][0] == "رصيد العميل (عليه)" and rep.columns[6][0] == "رصيد المورد (له)"
    assert rep.columns[7][0] == "صافي المديونية بعد المقاصة"


# ---------------------------------------------------------------- الزكاة والتقارير
def test_zakat_report_and_groups(world):
    F = world["F"]
    rep = F.run_report("zakat", dict(d_from="2026-01-01", d_to="2026-12-31"))
    assert "IAS 12" in rep.title and rep.rows
    for k in ("ifrs_sfp", "ifrs_pl", "ifrs_cf", "ifrs_soce", "ifrs_notes"):
        assert F.run_report(k, dict(d_from="2026-01-01", d_to="2026-12-31")).rows
    assert F.REPORT_GROUP_OF["zakat"] == "reports.ifrs" and F.REPORT_GROUP_OF["party_debts"] == "reports.debts"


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


def test_report_sections_do_not_overlap():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sa_sections", os.path.join(ROOT, "streamlit_app.py"))
    src = open(spec.origin, encoding="utf-8").read()
    assert "REPORT_SECTIONS = [" in src
    ns = {}
    block = src.split("REPORT_SECTIONS = [", 1)[1].split("]\n", 1)[0]
    exec("REPORT_SECTIONS = [" + block + "]", ns)
    groups = [g for _, gs in ns["REPORT_SECTIONS"] for g in gs]
    assert len(groups) == len(set(groups))
    names = [n for n, _ in ns["REPORT_SECTIONS"]]
    assert any("IFRS" in n for n in names) and any("المديونيات" in n for n in names) and any("المخزون" in n for n in names)


def test_pages_render_debts_services_and_cash(shared, world):
    F, c, s = shared
    at = _app(F, "reports", rep_section="💳 المديونيات والأرصدة", rep_group="💳 الذمم والمديونيات",
              rep_key="party_debts")
    assert any("مديونية العملاء والموردين" in m.value for m in at.markdown)
    at = _app(F, "purchase", flow_view_purchase="svc")
    assert any("فاتورة خدمة مباشرة" in t.label for t in at.tabs)
    acc, _ = _exp_account(F)
    iid, _ = F.save_service_invoice(D, world["supp"], [dict(account=acc, amount=200.0)])
    at = _app(F, "cash", cv_type="صرف", cv_cat=F.CAT_PARTNER, cv_party=tuple(world["supp"]))
    assert any("المفتوحة والمسددة جزئياً" in m.value for m in at.markdown)
    # 👁️ المعاينة المجمعة للطرف المشترك
    at = _app(F, "reports", fz_chain={"stack": [{"t": "partner", "role": "both", "code": c}], "open": True,
                                      "inputs": {}, "seq": 1})
    assert any("العميل والمورد (مقاصة)" in m.value for m in at.markdown)
