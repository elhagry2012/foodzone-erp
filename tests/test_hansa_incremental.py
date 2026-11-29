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


SUPP_COLS = ["Supplier Code", "Supplier Name", "VAT No", "Currency", "Trans Date", "Type", "Type Description", "Doc No",
             "Applied To Invoice", "Debit (SAR)", "Credit (SAR)", "Balance (SAR)", "Source Row"]


def _tb(tmp_path, tag, rows):
    """ميزان مبسط متوازن: [(الحساب، الاسم، الرصيد مدين موجب)]."""
    hdr = ["Account", None, None, "B/Fwd Bal", "Per Deb", "Per Cred", "Acc Deb", "Acc Cred", "Balance", None]
    body = [[c, n, None, None, max(b, 0), max(-b, 0), max(b, 0), max(-b, 0), b if b > 0 else None,
             -b if b < 0 else None] for c, n, b in rows]
    path = str(tmp_path / f"{tag}_tb.xlsx")
    pd.DataFrame(body, columns=hdr).to_excel(path, sheet_name="Analytical Balance Report", index=False)
    return path


def _period_files(tmp_path, tag, cust, supp, hist, stock, tb_rows):
    f = _files(tmp_path, tag, cust, hist, stock)
    f["suppliers"] = str(tmp_path / f"{tag}_supp.xlsx")
    with pd.ExcelWriter(f["suppliers"]) as xw:
        pd.DataFrame(supp, columns=SUPP_COLS).to_excel(xw, sheet_name="Supplier Transactions", index=False)
    f["balance"] = _tb(tmp_path, tag, tb_rows)
    return f


def _period_view(F, a, b):
    """كل ما يخص فترة سابقة: تكلفة مبيعاتها وقائمة دخلها وفتراتها المرجعية وقيود النظام المؤرخة داخلها."""
    with F.db() as conn:
        segs = [(s["d_from"], s["d_to"], sorted(s["amounts"].items())) for s in F.hw_ref_segments(conn) if s["d_to"] <= b]
        cogs = F.hw_cogs(conn, a, b)[""]
        entries = conn.execute(
            "SELECT e.source_type, e.entry_date, l.account_code, ROUND(l.debit,2), ROUND(l.credit,2) FROM journal_entries e "
            "JOIN journal_lines l ON l.entry_id=e.entry_id WHERE e.entry_date<=? ORDER BY 1,2,3,4,5", (b,)).fetchall()
    f = F.income_figures(a, b)
    return segs, dict(cogs), entries, (round(f["net_sales"], 2), round(f["cogs"], 2), round(f["net_profit"], 2))


def test_later_period_never_rewrites_earlier_periods(erp, tmp_path):
    """القاعدة الدائمة: كل فترة لاحقة (مستندات + ملف تكلفة + ميزان تراكمي) تُضاف فوق السابقة، وتبقى تكلفة مبيعات الفترة
    السابقة وقائمة دخلها وفتراتها المرجعية وقيودها (المخزون الختامي، تسويات الميزان، تجميع المصروفات) كما هي تماماً."""
    F = erp
    from elhagry_core import hansa_import as H
    s1 = [["C0060", "مورد تدريجي", "300000000000060", "SAR", D(2026, 11, 5), "PINV", "Purchase Invoice", 26000601,
           None, 0, 2300, 2300, 1]]
    tb1 = [("11111", "صندوق", 1200), ("31110", "مبيعات", -500), ("41110", "تكلفة المبيعات", 1300),
           ("43101", "رواتب", 300), ("22101", "موردين", -2300)]
    p1 = _period_files(tmp_path, "p1", P1, s1, H1, 70, tb1)
    H.run_hansa_import(**p1, tb_as_of="2026-11-25")
    H.post_tb_expense_aggregate()
    before = _period_view(F, "2026-11-01", "2026-11-25")
    assert before[1]["closing"] == 70 * 20                     # المخزون الختامي للفترة الأولى

    s2 = s1 + [["C0060", "مورد تدريجي", "300000000000060", "SAR", D(2026, 11, 27), "PINV", "Purchase Invoice",
                26000602, None, 0, 1150, 3450, 2]]
    tb2 = [("11111", "صندوق", 1500), ("31110", "مبيعات", -800), ("41110", "تكلفة المبيعات", 2600),
           ("43101", "رواتب", 450), ("22101", "موردين", -3750)]
    p2 = _period_files(tmp_path, "p2", P2, s2, H2, 65, tb2)
    out = H.run_hansa_import(**p2, tb_as_of="2026-11-29")
    H.post_tb_expense_aggregate()
    assert _period_view(F, "2026-11-01", "2026-11-25") == before    # لا شيء من الفترة السابقة تغيّر
    summary = {r[0]: r[1:] for r in out["summary"]}
    assert summary["فواتير مبيعات"] == (1, 0) and summary["فواتير مشتريات"] == (1, 1)
    assert summary["حركات أصناف"] == (1, 1)
    with F.db() as conn:
        new = F.hw_cogs(conn, "2026-11-26", "2026-11-29")[""]
        segs = [(s["d_from"], s["d_to"]) for s in F.hw_ref_segments(conn)]
        snaps = conn.execute("SELECT as_of, value FROM hw_stock_snapshots ORDER BY as_of").fetchall()
    # الفترة الجديدة بالجرد الدوري: مشترياتها + مخزون أولها (ختامي السابقة) − مخزون آخرها
    assert (new["opening"], new["closing"]) == (1400, 1300) and new["purchases"] == 1000
    assert segs[-1] == ("2026-11-26", "2026-11-29") and snaps == [("2026-11-25", 1400.0), ("2026-11-29", 1300.0)]
    # إعادة رفع الفترة الجديدة لا تغيّر شيئاً، وميزان أقدم من آخر ميزان يُرفض ولا يعيد كتابة الفترات
    view2 = _period_view(F, "2026-11-01", "2026-11-29")
    H.run_hansa_import(**p2, tb_as_of="2026-11-29")
    H.post_tb_expense_aggregate()
    assert _period_view(F, "2026-11-01", "2026-11-29") == view2
    old_tb = H.run_hansa_import(balance=p1["balance"], tb_as_of="2026-11-25")
    assert any("أقدم من آخر ميزان" in p for p in old_tb["problems"])
    assert _period_view(F, "2026-11-01", "2026-11-29") == view2


def test_import_recreates_missing_hansa_tables(erp, tmp_path):
    """خادم Streamlit شغّال قبل التحديث (boot مخزّن فلم يُعِد init_db): الاستيراد ينشئ جداول اللقطات بنفسه ولا يفشل."""
    F = erp
    from elhagry_core import hansa_import as H
    with F.db() as conn:
        for t in ("hw_stock_snapshots", "hw_tb_snapshots"):
            conn.execute(f"DROP TABLE {t}")
    H.run_hansa_import(**_files(tmp_path, "p1", P1, H1, 70))
    with F.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM hw_stock_snapshots").fetchone()[0] == 1


def test_unexpected_error_is_logged_not_shown(erp):
    """تفاصيل العطل غير المتوقع تُسجَّل محلياً ويُعرض للمستخدم رقم مرجعي فقط."""
    import os
    F = erp
    try:
        raise ValueError("no such column: secret_col")
    except ValueError as e:
        ref = F.log_error(e, "probe")
    assert len(ref) == 8 and "secret" not in ref
    with open(os.path.join(F.LOG_DIR, "app_errors.log"), encoding="utf-8") as f:
        text = f.read()
    assert f"REF {ref}" in text and "secret_col" in text
