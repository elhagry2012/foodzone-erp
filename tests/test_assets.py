# -*- coding: utf-8 -*-
"""الأصول الثابتة والإهلاك: السحب التلقائي من المستندات ودفتر HansaWorld بلا تكرار، الإهلاك = الدفتر = قائمة الدخل،
والمرفقات الموحدة المرتبطة بكود المستند."""
from datetime import date

import pytest
from openpyxl import load_workbook

from elhagry_core import hansa_import as H
from test_hansa_8files import hw_folder  # noqa: F401
from test_operations import _open

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


@pytest.fixture(autouse=True)
def no_threshold(erp):
    """آلية الرسملة والإهلاك بمبالغ صغيرة: حد الرسملة صفر هنا (قاعدة 1,500 في test_asset_threshold.py)."""
    erp.set_setting(erp.assets.CAP_THRESHOLD_KEY, "0")


def bal(F, code, d="2099-12-31"):
    o, dr, cr = F.gl_balances("0000-01-01", d)[1].get(code, (0, 0, 0))
    return round(o + dr - cr, 2)


def books_ok(F):
    assert F.ledger_status()["balanced"] and not F.ledger_status()["last_error"]
    f = F.income_figures("2026-01-01", "2026-12-31")
    gl = F.run_report("gl_pl", dict(d_from="2026-01-01", d_to="2026-12-31")).rows[-1][2]
    assert f["net_profit"] == pytest.approx(gl, abs=0.01)


def test_depreciation_rule(erp):
    F = erp
    dep = lambda d, life=1, cost=1200: F.accumulated_depreciation(cost, 0, life, "2025-01-16", date.fromisoformat(d))  # noqa: E731
    assert dep("2025-01-30") == 0 and dep("2025-01-31") == round(100 * 16 / 31, 2)
    assert dep("2025-02-28") == round(100 * (1 + 16 / 31), 2) == dep("2025-03-30")
    assert dep("2025-12-31") < 1200 and dep("2026-01-31") == 1200 == dep("2030-01-01")
    assert len(F.depreciation_dates("2025-01-16", 1)) == 13 and len(F.depreciation_dates("2025-01-01", 1)) == 12
    assert dep("2026-01-31", life=0) == 0 and F.accumulated_depreciation(100, None, None, None, date.today()) == 0
    assert F.accumulated_depreciation(100, 100, 1, "2025-01-01", date(2026, 1, 1)) == 0


def test_service_invoice_becomes_asset_and_follows_it(world):
    F, supp = world["F"], world["supp"]
    line = [dict(account="12105", description="لابتوب", amount=4800, vat=True)]
    pid, total = F.save_service_invoice("2026-02-01", supp, line)
    (a,) = F.list_assets()
    assert total == 5520 and (a["cost"], a["date"], a["life"], a["account"]) == (4800, "2026-02-01", 4, "12105")
    assert F.asset_source(a["key"]) == ("purchase", pid) and a["name"].startswith("لابتوب")
    assert bal(F, "12105") == 4800 and bal(F, "22205") == -a["dep"] and bal(F, "42105") == a["dep"] > 0
    books_ok(F)
    F.update_asset(a["id"], "لابتوب المدير", 0, 2, "2026-03-01")
    b = F.get_asset(a["id"])
    assert b["monthly"] == 200 and b["name"] == "لابتوب المدير" and bal(F, "22205") == -b["dep"]
    F.save_service_invoice("2026-02-01", supp, [dict(account="12151", amount=100)])   # حفظ آخر لا يغيّر تعديل المستخدم
    assert F.get_asset(a["id"])["name"] == "لابتوب المدير" and F.get_asset(a["id"])["life"] == 2
    F.set_asset_status(a["id"], True)
    assert bal(F, "22205") == 0 and bal(F, "12105") == 4800 and len(F.list_assets()) == 1
    F.set_asset_status(a["id"], False)
    F.delete_invoice("purchase", pid)
    assert [x["account"] for x in F.list_assets()] == ["12151"] and bal(F, "22205") == 0 and bal(F, "12105") == 0
    books_ok(F)


def test_add_asset_entry_reversal_and_voucher(world):
    F = world["F"]
    with F.db() as conn:
        bank, code = next(iter(F.cash_accounts(conn).items()))
    aid, eid = F.add_asset("ثلاجة", "12110", "2026-01-01", 10000, 1000, 10, None, code, 1500)
    a = F.get_asset(aid)
    assert a["name"] == "ثلاجة" and a["monthly"] == 75 and len(F.list_assets()) == 1
    assert bal(F, code) == -11500 and bal(F, "12110") == 10000
    books_ok(F)
    F.reverse_journal(eid, F.today())
    assert F.list_assets() == [] and bal(F, "12110") == 0 and bal(F, "22210") == 0
    F.save_voucher("صرف", F.today(), bank, F.CAT_ASSET, ("12107", "اثاث"), 700)
    assert [x["cost"] for x in F.list_assets()] == [700] and bal(F, "12107") == 700
    old, none = F.add_asset("قديم", "12107", "2025-01-01", 600, 0, 10)
    assert none is None and F.asset_reconciliation() == [("12107", F.asset_accounts()[6][1], 1300, 700, -600)]
    for bad in (dict(cost=0), dict(cost=10, salvage=10), dict(cost=10, life=0.5)):
        with pytest.raises(F.UserError):
            F.add_asset("x", "12107", "2026-01-01", **bad)
    fs = F.ifrs_statements("2026-01-01", F.today())
    assert fs["checks"]["balanced"] and fs["checks"]["cash_reconciled"]


ASSETS = [("2026.26000002", "31/01/2026", 900), ("2026.2600001", "25/04/2026", 360)]


@pytest.fixture
def files(hw_folder):  # noqa: F811
    _folder, f = hw_folder
    total = sum(r[2] for r in ASSETS)
    wb = load_workbook(f["ledger"])
    ws = wb.worksheets[0]
    ws.append(["ACCOUNT 12105  حاسبات"])
    for t, d, v in ASSETS:
        ws.append([t, d, "TESTER", "اثبات اصول", v, None, 0])
    ws.append(["ACCOUNT 11111  صندوق نقدية الرياض"])
    for t, d, v in ASSETS:
        ws.append([t, d, "TESTER", "اثبات اصول", None, v, 0])
    wb.save(f["ledger"])
    wb = load_workbook(f["balance"])
    ws = wb.worksheets[0]
    last = ws.max_row
    for c in (5, 6, 7, 8):
        ws.cell(last, c).value = 13050 + total
    ws.cell(2, 6).value = ws.cell(2, 8).value = 2300 + total
    ws.cell(2, 9).value = 2700 - total
    ws.insert_rows(last)
    for c, x in enumerate((12105, "حاسبات", None, None, total, None, total, None, total, None), start=1):
        ws.cell(last, c).value = x
    wb.save(f["balance"])
    return f


def test_hansa_import_dated_assets_once(erp, files):
    F = erp
    for _ in range(2):      # إعادة الرفع لا تكرر أصلاً ولا تعكس الإهلاك
        H.run_hansa_import(**files)
        assert [(a["date"], a["cost"]) for a in F.list_assets()] == [("2026-01-31", 900), ("2026-04-25", 360)]
        assert bal(F, "12105") == 1260 and bal(F, "22205") == -sum(a["dep"] for a in F.list_assets()) < 0
        assert H.clearing_statement()[2] == pytest.approx(0, abs=0.01)
    books_ok(F)


def test_pull_from_existing_bridge_keeps_balances(erp, files, monkeypatch):
    """قاعدة استُوردت بالإصدار السابق: الأصول مجمّعة في قيد التسويات ← تُفصَّل من الدفتر وحده دون تغيير أي رصيد."""
    F = erp
    monkeypatch.setattr(F.assets, "post_ledger_assets", lambda *a, **k: 0)
    H.run_hansa_import(**files)
    monkeypatch.undo()
    with F.db() as conn:
        assert F.bridge_asset_balances(conn) == {"12105": 1260}
    cash, clearing = bal(F, "11111"), H.clearing_statement()[2]
    assert F.list_assets() == []
    r = F.pull_hw_assets(files["ledger"])
    assert r["entries"] == 2 and r["left"] == {} and len(F.list_assets()) == 2
    assert bal(F, "12105") == 1260 and bal(F, "11111") == cash and H.clearing_statement()[2] == pytest.approx(clearing)
    assert F.pull_hw_assets(files["ledger"])["entries"] == 0
    H.run_hansa_import(**files)
    assert len(F.list_assets()) == 2 and bal(F, "12105") == 1260
    books_ok(F)


def test_linked_attachments_by_code(world):
    F, supp = world["F"], world["supp"]
    pid, total = F.save_service_invoice("2026-02-01", supp, [dict(account="12105", amount=100)], supplier_ref="INV-9")
    with F.db() as conn:
        bank = F.cash_account_names(conn)[0]
    tid = F.save_voucher("صرف", F.today(), bank, F.CAT_PARTNER, supp, total, ("purchase", pid))
    tid = tid[0] if isinstance(tid, tuple) else tid
    F.add_attachment("purchase", pid, "inv.png", PNG)
    F.add_attachment("voucher", tid, "pay.png", PNG)
    aid = F.list_assets()[0]["id"]
    names = lambda t, i: {a["name"] for a in F.attachments_of(F.linked_documents(t, i))}  # noqa: E731
    assert names("purchase", pid) == names("voucher", tid) == names("asset", aid) == {"inv.png", "pay.png"}
    hit = lambda q: {(d["type"], d["id"]) for d in F.find_documents(q)}  # noqa: E731
    assert hit("") == {("purchase", pid), ("voucher", tid)}
    assert ("purchase", pid) in hit("INV-9") and hit(f"سند-{tid}") == {("voucher", tid)} and ("asset", aid) in hit("ast-001")
    docs = F.gl_account_statement("12105", "2026-01-01", "2026-12-31")["docs"]
    assert docs == [f"purchase_invoice:{pid}"]


def test_screens(world):
    pytest.importorskip("streamlit")
    F, supp = world["F"], world["supp"]
    pid, _ = F.save_service_invoice("2026-02-01", supp, [dict(account="12105", amount=1200)])
    F.add_attachment("purchase", pid, "inv.txt", b"x")
    aid = F.list_assets()[0]["id"]
    for view in ("reg", "add", "dep"):
        assert not _open(F, "assets", ast_view=view).exception
    for step in ({"t": "asset", "id": aid}, {"t": "invoice", "k": "purchase", "id": pid}):
        at = _open(F, "assets", chain=[step])
        assert not at.exception and any("inv.txt" in c.value for c in at.caption)
    at = _open(F, "journal", jv_view="arc")
    assert not at.exception and any("inv.txt" in c.value for c in at.caption)
    at = _open(F, "purchase", flow_view_purchase="svc")
    assert not at.exception and any("فاتورة المورد" in u.label for u in at.get("file_uploader"))
