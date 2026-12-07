# -*- coding: utf-8 -*-
"""مصروفات دفتر أستاذ HansaWorld (43 / 5 / 41125) بتاريخها الحقيقي ضمن الاستيراد: بلا تكرار عند إعادة الرفع، وتعود وحدها
بعد التصفير، وفواتير الخدمات وما سجّله المستخدم يدوياً لا يتكرر — ومعادلات لوحة المؤشرات متسقة مع الدفتر العام."""
import pandas as pd
import pytest
from openpyxl import load_workbook

from elhagry_core import hansa_import as H
from test_hansa_8files import hw_folder  # noqa: F401

EXTRA = [("43101", "رواتب بيعية", [("2026.26000001", "31/01/2026", 500), ("2026.2600001", "28/02/2026", 200)]),
         ("51001", "رواتب ادارية", [("2025.25000001", "31/12/2025", 300), ("2026.26000001", "31/01/2026", 40),
                                    ("2026.26000001", "31/01/2026", 60)]),
         ("41125", "ايجار سيارات", [("2026.26000001", "31/01/2026", 100)])]
TOTAL = 1200


@pytest.fixture
def files(hw_folder):  # noqa: F811
    """الملفات الثمانية + قيود مصروفات يدوية من HansaWorld في الدفتر والميزان (مقابل الصندوق)."""
    _folder, f = hw_folder
    wb = load_workbook(f["ledger"])
    ws = wb.worksheets[0]
    for acc, name, rows in EXTRA:
        ws.append([f"ACCOUNT {acc}  {name}"])
        for t, d, v in rows:
            ws.append([t, d, "TESTER", "مصروف", v, None, 0])
    ws.append(["ACCOUNT 11111  صندوق نقدية الرياض"])
    for _acc, _n, rows in EXTRA:
        for t, d, v in rows:
            ws.append([t, d, "TESTER", "مصروف", None, v, 0])
    wb.save(f["ledger"])
    wb = load_workbook(f["balance"])
    ws = wb.worksheets[0]
    last = ws.max_row
    for c in (5, 6, 7, 8):
        ws.cell(last, c).value = 13050 + TOTAL
    ws.cell(2, 6).value = ws.cell(2, 8).value = 2300 + TOTAL
    ws.cell(2, 9).value = 2700 - TOTAL
    for acc, name, rows in EXTRA:
        v = sum(r[2] for r in rows)
        ws.insert_rows(last)
        for c, x in enumerate((int(acc), name, None, None, v, None, v, None, v, None), start=1):
            ws.cell(last, c).value = x
    wb.save(f["balance"])
    return f


def _lines(F):
    with F.db() as conn:
        return conn.execute(
            "SELECT e.entry_date, l.account_code, ROUND(SUM(l.debit - l.credit), 2) FROM journal_lines l JOIN journal_entries e "
            "ON e.entry_id=l.entry_id WHERE e.source_type IN ('hw_ledger_exp', 'hw_tb_expenses') AND "
            "substr(l.account_code,1,1) IN ('4','5') GROUP BY 1, 2 ORDER BY 1, 2").fetchall()


DATED = [("2025-12-31", "51001", 300), ("2026-01-31", "41125", 100), ("2026-01-31", "43101", 500),
         ("2026-01-31", "51001", 100), ("2026-02-28", "43101", 200)]


def test_real_dates_no_duplicates_and_reset(erp, files):
    F = erp
    out = H.run_hansa_import(**files)
    assert out["stats"]["ledger_expenses"] == 3 and _lines(F) == DATED        # لا قيد تجميع: الفرق صفر
    again = H.run_hansa_import(**files)
    assert not again["stats"].get("ledger_expenses") and _lines(F) == DATED
    assert H.clearing_statement()[2] == pytest.approx(0, abs=0.01)
    # كل سنة بمصروفاتها، وفاتورة الخدمة (52014 = 1000 في 2025) مرة واحدة
    assert F.income_figures("2025-01-01", "2025-12-31")["opex"] == pytest.approx(1300)
    assert F.income_figures("2026-01-01", "2026-12-31")["opex"] == pytest.approx(900)
    p = dict(d_from="2025-01-01", d_to="2025-12-31")
    assert F.rep_monthly_pnl(p).total[6] == pytest.approx(1300)
    assert H.tb_expense_status()["posted"][2] == pytest.approx(TOTAL)
    assert not F.fetch_dashboard_metrics()["warnings"]
    # قيد نظام: لا يُحذف من شاشة القيود
    with F.db() as conn:
        eid = conn.execute("SELECT entry_id FROM journal_entries WHERE source_type='hw_ledger_exp'").fetchone()[0]
    with pytest.raises(F.UserError):
        F.delete_journal_entry(eid)
    F.set_reset_password("reset-test")
    F.reset_transactions("reset-test")
    assert _lines(F) == []
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM hw_tb_snapshots").fetchone()[0] == 0
    H.run_hansa_import(**files)
    assert _lines(F) == DATED


def test_old_lump_is_replaced_by_dated_entries(erp, files):
    F = erp
    H.run_hansa_import(**{k: v for k, v in files.items() if k != "ledger"}, tb_as_of="2026-02-28")
    H.post_tb_expense_aggregate()
    assert {r[0] for r in _lines(F)} == {"2026-02-28"}
    H.run_hansa_import(**files)
    got = [r for r in _lines(F) if r[1] != "52014"]   # فاتورة 25000003 استُوردت أولاً بلا دفتر فبقيت فاتورة بضاعة
    assert got == DATED


def test_manually_recorded_expense_is_not_posted_twice(erp, files, tmp_path):
    F = erp
    H.run_hansa_import(**{k: v for k, v in files.items() if k != "ledger"}, tb_as_of="2026-02-28")
    F.save_journal("2026-02-28", "راتب مسجل بالنظام", [("43101", "رواتب بيعية", 200, 0, ""),
                                                       (F.OPENING_ACCOUNT, "وسيط", 0, 200, "")])
    out = H.run_hansa_import(**files)
    assert out["stats"]["ledger_expenses_manual"] == 1
    assert [r for r in _lines(F) if r[1] != "52014"] == DATED[:-1]
    # ملف حركات تفصيلية لمصروف مُرحَّل من الدفتر: يُتخطّى
    path = tmp_path / "exp.xlsx"
    pd.DataFrame([["2026-01-31", "43101", 500, "", "راتب", "E1"]], columns=H.EXP_TEMPLATE).to_excel(path, index=False)
    res = H.import_expense_movements(str(path))
    assert res["stats"] == {"skipped_existing": 1}


def test_dashboard_equations_match_gl(erp, files):
    F = erp
    H.run_hansa_import(**files)
    m = F.fetch_dashboard_metrics()
    assert (m["opex_selling"], m["opex_admin"], m["opex_other"]) == (700, 1400, 100)
    assert m["expenses"] == pytest.approx(2100) and m["total_expenses"] == pytest.approx(2200)
    assert m["gross"] == pytest.approx(m["sales"] - m["cogs"])
    assert m["profit"] == pytest.approx(m["gross"] + m["other_income"] - m["expenses"] - m["opex_other"] - m["depreciation"])
    assert m["cash_total"] == pytest.approx(m["cash_box"] + m["banks"])
    assert m["net_position"] == pytest.approx(m["cash_total"] + m["recv"] - m["payb"])
    _info, gl = F.gl_balances("0000-01-01", "2099-12-31")
    bal = {c: o + d - k for c, (o, d, k) in gl.items()}
    assert m["profit"] == pytest.approx(-sum(v for c, v in bal.items() if c[0] in "345"))
    assert m["cash_total"] == pytest.approx(sum(v for c, v in bal.items() if c.startswith("111")))


def test_trans_key_restores_dropped_zero():
    assert H.ledger_trans_key("2026.2600001") == "2026.26000010" == H.ledger_trans_key("2026.26000010")
    assert H.ledger_trans_key("RETPU.25000002") == "RETPU.25000002"
