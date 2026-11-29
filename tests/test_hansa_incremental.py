# -*- coding: utf-8 -*-
"""الاستيراد التدريجي من HansaWorld: رفع فترة جديدة (26 → 29) فوق بيانات موجودة حتى 25 بدون تصفير ولا تكرار،
مع بقاء تقسيمات الإشعارات الدائنة وتوزيعات السندات القديمة كما هي، وحركات أصناف ملف متداخل تُضاف الجديدة فقط."""
import datetime as dt

import pandas as pd

D = dt.datetime
N = "شركة التدريجي"
CUST_COLS = ["Customer Code", "Customer Name", "Trans Date", "Type", "Doc No", "Applied To Doc", "Debit (SAR)",
             "Credit (SAR)", "Currency", "Running Balance (SAR)"]
HIST_COLS = ["Item", "Name", "Unit", "Date", "Type", "Reference", "Cust/Supp.", "Location", "Qty", "Balance"]

# الفترة الأولى حتى 25-11: إشعار دائن 460 تحت الحساب، فاتورتان، وسند يستهلك 345 من الإشعار لسداد الأولى
P1 = [["C0050", N, D(2026, 11, 1), "CRED", 10000500, None, 0, 460, "SAR", -460],
      ["C0050", N, D(2026, 11, 2), "INV", 10000501, None, 345, 0, "SAR", -115],
      ["C0050", N, D(2026, 11, 3), "INV", 10000502, None, 230, 0, "SAR", 115],
      ["C0050", N, D(2026, 11, 20), "REC", 25000500, 10000500, 345, 0, "SAR", 460],
      ["C0050", N, D(2026, 11, 20), "REC", 25000500, 10000501, 0, 345, "SAR", 115]]
# الفترة الجديدة 26 → 29 فقط: فاتورة جديدة، وسند يستهلك باقي الإشعار القديم (115) لها، وسند نقدي للفاتورة القديمة
P2 = [["C0050", N, D(2026, 11, 27), "INV", 10000503, None, 115, 0, "SAR", 230],
      ["C0050", N, D(2026, 11, 28), "REC", 25000501, 10000500, 115, 0, "SAR", 345],
      ["C0050", N, D(2026, 11, 28), "REC", 25000501, 10000503, 0, 115, "SAR", 230],
      ["C0050", N, D(2026, 11, 29), "REC", 25000502, 10000502, 0, 230, "SAR", 0]]
H1 = [["100050", "صنف تدريجي", "KG", D(2026, 11, 10), "G.Rec.", "25000510", None, "MAIN", 100, 100],
      ["100050", "صنف تدريجي", "KG", D(2026, 11, 25), "Deld", "25000520", N, "MAIN", -30, 70],
      ["100050", "صنف تدريجي", "KG", None, "End Balance", None, None, None, 0, 70]]
# ملف الفترة الجديدة يبدأ من 25-11 (تداخل يوم) ورصيده الجاري يبدأ من جديد — لا يجوز أن تتكرر حركة 25-11
H2 = [["100050", "صنف تدريجي", "KG", D(2026, 11, 25), "Deld", "25000520", N, "MAIN", -30, -30],
      ["100050", "صنف تدريجي", "KG", D(2026, 11, 27), "Deld", "25000521", N, "MAIN", -5, -35],
      ["100050", "صنف تدريجي", "KG", None, "End Balance", None, None, None, 0, 65]]


def _files(tmp_path, tag, cust, hist, stock):
    out = {}
    for key, df, sheet in (("customers", pd.DataFrame(cust, columns=CUST_COLS), "ورقة1"),
                           ("history", pd.DataFrame(hist, columns=HIST_COLS), "Item History"),
                           ("costs", pd.DataFrame([["100050", "صنف تدريجي", stock, 20, 20]],
                                                  columns=["Item", "Name", "In Stock", "Cost Pr.", "Last Price"]),
                            "Item Cost Price Analysis")):
        out[key] = str(tmp_path / f"{tag}_{key}.xlsx")
        with pd.ExcelWriter(out[key]) as xw:
            df.to_excel(xw, sheet_name=sheet, index=False)
    return out


def _state(F):
    with F.db() as conn:
        notes = conn.execute("SELECT d.discount_no, d.total_amount, COALESCE(i.invoice_no,'') FROM post_discounts d "
                             "LEFT JOIN sales_invoices i ON i.invoice_id=d.invoice_id ORDER BY d.discount_no").fetchall()
        st = dict(conn.execute("SELECT invoice_no, status FROM sales_invoices").fetchall())
        n = dict(vouchers=conn.execute("SELECT COUNT(*) FROM cash_transactions").fetchone()[0],
                 invoices=conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()[0],
                 moves=conn.execute("SELECT COUNT(*) FROM hw_item_history").fetchone()[0],
                 alloc=conn.execute("SELECT COUNT(*), ROUND(SUM(amount),2) FROM advance_allocations").fetchone())
    return notes, st, n


def test_new_period_added_without_duplicates_or_lost_splits(erp, tmp_path):
    F = erp
    from elhagry_core import hansa_import as H
    H.run_hansa_import(**_files(tmp_path, "p1", P1, H1, 70))
    notes, st, _ = _state(F)
    assert notes == [("10000500", 115.0, ""), ("10000500/1", 345.0, "10000501")]   # 115 باقية تحت الحساب
    assert st == {"10000501": "مغلقة", "10000502": "مفتوحة"}

    p2 = _files(tmp_path, "p2", P2, H2, 65)
    out = H.run_hansa_import(**p2)
    bad = [r for r in out["report"].rows if str(r[5]).startswith("❌")]
    assert not bad, bad                                    # المطابقة على فترة الملف فقط (لا فروق وهمية مع القديم)
    assert any(p.startswith("إضافة تدريجية: البيانات الموجودة حتى 2026-11-20") for p in out["problems"])
    assert any(p.startswith("نسخة احتياطية قبل الاستيراد") for p in out["problems"])
    notes, st, n = _state(F)
    # التقسيم القديم (345 على الفاتورة الأولى) باقٍ، والباقي 115 استُهلك للفاتورة الجديدة
    assert notes == [("10000500/1", 345.0, "10000501"), ("10000500/2", 115.0, "10000503")]
    assert set(st.values()) == {"مغلقة"} and n["invoices"] == 3
    assert n["moves"] == 3                                 # 2 قديمة + 1 جديدة (حركة 25-11 لم تتكرر)
    bal = {b["code"]: b["balance"] for b in F.partner_balances("9999-12-31")}
    assert abs(bal["C0050"]) < 0.005

    # إعادة رفع ملفات الفترة الجديدة، ثم إعادة رفع القديمة: لا تكرار ولا تغيير
    for files in (p2, _files(tmp_path, "p1b", P1, H1, 70), p2):
        H.run_hansa_import(**files)
        assert _state(F) == (notes, st, n)


def test_new_period_without_cost_file_warns(erp, tmp_path):
    F = erp
    from elhagry_core import hansa_import as H
    H.run_hansa_import(**_files(tmp_path, "p1", P1, H1, 70))
    p2 = _files(tmp_path, "p2", P2, H2, 65)
    p2.pop("costs")
    dry = H.run_hansa_import(**p2, dry_run=True)
    assert any("لم يُرفع ملف تسعير الأصناف" in p for p in dry["problems"])
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()[0] == 2   # المعاينة لا تحفظ
