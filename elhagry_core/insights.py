# -*- coding: utf-8 -*-
"""
مؤشرات وتفاصيل إضافية للوحة المؤشرات والقوائم:
    - expense_details      تفصيل المصروفات التشغيلية بالحساب من الدفتر العام (لكل مصدر: سندات، قيود، فواتير خدمات، تجميع
                           HansaWorld) — نفس تصنيف قوائم IFRS فلا يختلف المجموع.
    - cash_movements       الحركات التفصيلية للسدادات والمقبوضات على الخزائن والبنوك: داخل/خارج، الخزينة/البنك ورمز
                           الدفع (CA / RJ / RB / NB)، الحساب المقابل ونوع المصروف، والطرف — من الدفتر العام (بلا ازدواج).
    - dashboard_bests      أفضل عميل ومورد وصنف (بنود الفواتير، وإلا حركات أصناف HansaWorld).
    - stagnant_out_items   الأصناف الراكدة: لها رصيد ولم يحدث لها صرف/بيع/حركة خروج خلال عدد أيام يختاره المستخدم.
"""
import json
from collections import defaultdict
from datetime import date, datetime

from . import engine as E
from . import ifrs as I
from . import ledger as L
from .engine import Report, db, fmt

PAY_MODES_SETTING = "hw_pay_modes"     # {كود حساب النقدية: رمز طريقة الدفع في HansaWorld} يُحفظ عند الاستيراد
OPEX_CATS = ("selling", "admin", "depreciation", "other_expenses", "finance_costs", "zakat")
OPEX_LABEL = {"selling": "بيعية وتسويقية", "admin": "عمومية وإدارية", "depreciation": "استهلاك وإهلاك",
              "other_expenses": "مصروفات أخرى", "finance_costs": "تكاليف تمويل", "zakat": "زكاة وضريبة دخل"}


def expense_details(d_from, d_to):
    """[(الكود، الاسم، المجموعة، المبلغ مدين موجب، عدد الحركات)] للمصروفات التشغيلية في الفترة + الإجمالي."""
    info, data = L.gl_balances(d_from, d_to)
    m = I.ifrs_map()
    with db() as conn:
        counts = dict(conn.execute(f"SELECT acc, COUNT(*) FROM ({L._GL_UNION}) WHERE d BETWEEN ? AND ? GROUP BY acc",
                                   (d_from, d_to)).fetchall())
    rows = []
    for acc, (_o, dr, cr) in data.items():
        cat = I.classify(acc, info, m)
        amt = round(dr - cr, 2)
        if cat in OPEX_CATS and abs(amt) > 0.005:
            rows.append((acc, (info.get(acc) or {}).get("name") or acc, OPEX_LABEL[cat], amt, counts.get(acc, 0)))
    rows.sort(key=lambda r: -r[3])
    return rows, round(sum(r[3] for r in rows), 2)


def pay_modes():
    raw = E.get_setting(PAY_MODES_SETTING, "")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def cash_movements(d_from, d_to, account=None, direction=None):
    """الحركات التفصيلية على الخزائن والبنوك: قيد واحد ← سطر لكل سطر نقدية فيه، مع الحساب المقابل (غير النقدي).
    يرجع [dict(date, ref, src, direction, cash_code, cash_name, mode, counter, kind, party, memo, amount_in, amount_out)]."""
    with db() as conn:
        L.process_gl_queue(conn)
        cash = {c: n for n, c in E.cash_accounts(conn).items()}
        names = dict(conn.execute("SELECT account_code, account_name FROM chart_of_accounts"))
        types = dict(conn.execute("SELECT account_code, account_type FROM chart_of_accounts"))
        partners = dict(conn.execute("SELECT partner_code, name FROM business_partners"))
        entries = defaultdict(list)
        for eid, d, desc, src, acc, dr, cr, memo, partner in conn.execute(
                "SELECT 'G' || g.gl_id, g.entry_date, COALESCE(g.description,''), g.source_type, l.account_code, l.debit, "
                "l.credit, COALESCE(l.memo,''), l.partner_code FROM gl_lines l JOIN gl_entries g ON g.gl_id=l.gl_id "
                "WHERE g.entry_date BETWEEN ? AND ? "
                "UNION ALL SELECT 'J' || e.entry_id, e.entry_date, COALESCE(e.description,''), "
                "COALESCE(e.source_type,'journal'), l.account_code, l.debit, l.credit, COALESCE(l.memo,''), NULL "
                "FROM journal_lines l JOIN journal_entries e ON e.entry_id=l.entry_id WHERE e.entry_date BETWEEN ? AND ?",
                (d_from, d_to, d_from, d_to)):
            entries[eid].append((d, desc, src, acc, dr or 0.0, cr or 0.0, memo, partner))
    modes = pay_modes()
    out = []
    for eid, lines in entries.items():
        cash_lines = [x for x in lines if x[3] in cash]
        if not cash_lines:
            continue
        others = [x for x in lines if x[3] not in cash]
        for d, desc, src, acc, dr, cr, memo, partner in cash_lines:
            amt = round(dr - cr, 2)
            if abs(amt) < 0.005:
                continue
            # الحساب المقابل: سطور غير نقدية بالإشارة المعاكسة (في القيد المزدوج بندين: الحساب المذكور في البيان)
            opp = [x for x in others if (x[4] - x[5]) * amt < 0] or others
            if not opp:   # تحويل بين خزينتين/بنكين
                opp = [x for x in cash_lines if x[3] != acc]
                kind = "تحويل بين الخزائن والبنوك"
            else:
                t = types.get(opp[0][3])
                kind = {E.TYPE_EXP: "مصروف", E.TYPE_REV: "إيراد"}.get(t) or (
                    "عميل" if any(x[7] and partners.get(x[7]) and str(x[3]).startswith("112") for x in opp) else
                    "مورد" if any(x[7] and str(x[3]).startswith("221") for x in opp) else
                    "وسيط ترحيل HansaWorld" if names.get(opp[0][3]) == E.HW_CLEARING_NAME else t or "أخرى")
            counter = "، ".join(dict.fromkeys(f"{x[3]} {names.get(x[3], '')}".strip() for x in opp))
            party = next((partners.get(x[7]) for x in opp + [(d, desc, src, acc, dr, cr, memo, partner)]
                          if x[7] and partners.get(x[7])), "")
            row = dict(date=d, ref=eid, src=L.SRC_LABEL.get(src, src or ""), direction="داخل" if amt > 0 else "خارج",
                       cash_code=acc, cash_name=cash[acc], mode=modes.get(acc, ""), counter=counter, kind=kind,
                       party=party, memo=memo or desc, amount_in=max(amt, 0.0), amount_out=max(-amt, 0.0))
            if account and acc != account:
                continue
            if direction and row["direction"] != direction:
                continue
            out.append(row)
    out.sort(key=lambda r: (r["date"], r["ref"]))
    return out


def rep_cash_movements(p):
    a, b = p.get("d_from") or f"{date.today().year}-01-01", p.get("d_to") or date.today().isoformat()
    rows = cash_movements(a, b, p.get("account") or None, p.get("direction") or None)
    data = [(r["date"], r["direction"], f"{r['cash_code']} {r['cash_name']}", r["mode"], r["kind"], r["counter"], r["party"],
             r["memo"], r["amount_in"], r["amount_out"], r["src"]) for r in rows]
    tin = round(sum(r["amount_in"] for r in rows), 2)
    tout = round(sum(r["amount_out"] for r in rows), 2)
    per = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        per[f"{r['cash_name']}" + (f" ({r['mode']})" if r["mode"] else "")][0] += r["amount_in"]
        per[f"{r['cash_name']}" + (f" ({r['mode']})" if r["mode"] else "")][1] += r["amount_out"]
    notes = ["من الدفتر العام: كل حركة مرة واحدة على خزينتها/بنكها الفعلي مع الحساب المقابل (لا ازدواج بين السند وقيده).",
             "رموز الدفع من HansaWorld: CA صندوق نقدي • RJ بنك الراجحي • RB بنك الإنماء • NB البنك الأهلي (حسب ربط دفتر الأستاذ).",
             "الصافي لكل خزينة/بنك: " + " • ".join(f"{k}: داخل {fmt(v[0])} / خارج {fmt(v[1])}" for k, v in sorted(per.items()))]
    cols = [("التاريخ", "t"), ("الاتجاه", "t"), ("الخزينة / البنك", "t"), ("رمز الدفع", "t"), ("نوع الحركة", "t"),
            ("الحساب المقابل / نوع المصروف", "t"), ("الطرف", "t"), ("البيان", "t"), ("داخل (SAR)", "m"), ("خارج (SAR)", "m"),
            ("المصدر", "t")]
    return Report("حركات السدادات والمقبوضات التفصيلية (الخزائن والبنوك)", cols, data,
                  ("الإجمالي", "", "", "", "", "", "", f"الصافي {fmt(tin - tout)}", tin, tout, ""), notes, f"من {a} إلى {b}")


def rep_expense_details(p):
    a, b = p.get("d_from") or f"{date.today().year}-01-01", p.get("d_to") or date.today().isoformat()
    rows, total = expense_details(a, b)
    return Report("تفصيل المصروفات التشغيلية بالحساب", [("الحساب", "t"), ("اسم الحساب", "t"), ("المجموعة", "t"),
                                                        ("المبلغ (SAR)", "m"), ("عدد الحركات", "i")],
                  rows, ("", "الإجمالي", "", total, sum(r[4] for r in rows)),
                  ["من الدفتر العام (سندات صرف، قيود يومية، فواتير خدمات الموردين، وقيد تجميع HansaWorld) بنفس تصنيف قوائم IFRS."],
                  f"من {a} إلى {b}", chart=(1, 3))


def dashboard_bests():
    """dict(customer, supplier, item): كل منها dict(name, value, extra) أو None. القيم قبل الضريبة (SAR)."""
    out = {}
    with db() as conn:
        r = conn.execute("SELECT customer_code, MAX(customer_name), SUM(subtotal), COUNT(*) FROM sales_invoices "
                         "GROUP BY customer_code ORDER BY SUM(subtotal) DESC LIMIT 1").fetchone()
        out["customer"] = dict(code=r[0], name=r[1], value=r[2] or 0.0, extra=f"{r[3]:,} فاتورة") if r else None
        r = conn.execute("SELECT supplier_code, MAX(supplier_name), SUM(subtotal), COUNT(*) FROM purchase_invoices "
                         "WHERE COALESCE(invoice_kind,'')<>'service' GROUP BY supplier_code ORDER BY SUM(subtotal) DESC "
                         "LIMIT 1").fetchone()
        out["supplier"] = dict(code=r[0], name=r[1], value=r[2] or 0.0, extra=f"{r[3]:,} فاتورة") if r else None
        r = conn.execute("SELECT item_code, MAX(item_name), SUM(quantity), SUM(subtotal) FROM sales_invoice_lines "
                         "GROUP BY item_code ORDER BY SUM(subtotal) DESC LIMIT 1").fetchone()
        item = None
        if r:
            item = dict(code=r[0], name=r[1], value=r[3] or 0.0, extra=f"{r[2]:,.0f} مباع")
        else:
            try:   # فواتير HansaWorld بلا بنود: الأكثر صرفاً للعملاء من حركات الأصناف المستوردة (بالتكلفة الحالية)
                r = conn.execute("SELECT h.item_code, MAX(COALESCE(i.item_name, h.item_name)), -SUM(h.qty), "
                                 "-SUM(h.qty) * MAX(COALESCE(i.cost_price,0)), MAX(COALESCE(i.unit, h.unit, '')) "
                                 "FROM hw_item_history h LEFT JOIN inventory i ON i.item_code=h.item_code "
                                 "WHERE h.move_type='Deld' AND h.is_duplicate=0 GROUP BY h.item_code "
                                 "ORDER BY -SUM(h.qty) DESC LIMIT 1").fetchone()
            except Exception:  # noqa: BLE001
                r = None
            if r:   # القيمة بالتكلفة الحالية إن وُجد رصيد، وإلا الكمية فقط (فواتير HansaWorld بلا بنود أسعار)
                item = dict(code=r[0], name=r[1], value=(r[3] or None) and round(r[3], 2),
                            extra=f"{r[2]:,.0f} {r[4] or ''} مصروف للعملاء (HansaWorld)")
        out["item"] = item
    return out


OUT_TYPES_HW = ("Deld", "Ret. to Supp.", "St. Depr.")


def last_out_movements(conn, as_of):
    """آخر حركة خروج لكل صنف حتى as_of: {الكود: (التاريخ، النوع)} — بيع/تسليم، مرتجع لمورد، وحركات خروج HansaWorld."""
    last = {}

    def take(code, d, label):
        if d and (code not in last or d > last[code][0]):
            last[code] = (d[:10], label)

    for code, d in conn.execute("SELECT item_code, MAX(mdate) FROM v_stock_out WHERE mdate <= ? GROUP BY item_code", (as_of,)):
        take(code, d, "بيع / تسليم")
    for code, d in conn.execute("SELECT item_code, MAX(return_date) FROM returns_invoices WHERE return_type=? "
                                "AND return_date <= ? GROUP BY item_code", (E.PURCHASE_RETURN, as_of)):
        take(code, d, "مرتجع لمورد")
    try:
        for code, d, t in conn.execute(
                f"SELECT item_code, MAX(move_date), move_type FROM hw_item_history WHERE qty < 0 AND move_date <= ? "
                f"AND move_type IN ({','.join('?' * len(OUT_TYPES_HW))}) GROUP BY item_code", (as_of, *OUT_TYPES_HW)):
            take(code, d, E.HW_MOVE_LABELS.get(t, t) + " (HansaWorld)")
    except Exception:  # noqa: BLE001
        pass
    return last


def stagnant_out_items(days=30, as_of=None):
    """الأصناف الراكدة: رصيد > 0 ولم يحدث لها صرف/بيع/خروج منذ أكثر من days يوماً.
    الصنف الذي لم يخرج منه شيء قط يُقاس من أول حركة دخول له (أو بداية النظام). يرجع (الصفوف، القيمة الإجمالية)."""
    as_of = as_of or date.today().isoformat()
    ref = datetime.strptime(as_of, "%Y-%m-%d").date()
    with db() as conn:
        last = last_out_movements(conn, as_of)
        first_in = {}
        for code, d in conn.execute("SELECT item_code, MIN(mdate) FROM v_stock_in GROUP BY item_code"):
            first_in[code] = d
        try:
            for code, d in conn.execute("SELECT item_code, MIN(move_date) FROM hw_item_history WHERE qty > 0 GROUP BY item_code"):
                if d and (code not in first_in or d < first_in[code]):
                    first_in[code] = d
        except Exception:  # noqa: BLE001
            pass
        start = E.system_start_date(conn) or L._opening_date(conn)
        rows = []
        for code, name, unit, q, cost, val in conn.execute(
                "SELECT item_code, item_name, unit, quantity, cost_price, quantity*cost_price FROM inventory WHERE quantity > ?",
                (E.EPS,)):
            if code in last:
                ld, label = last[code]
            else:
                ld, label = (first_in.get(code) or start), "لا توجد أي حركة خروج"
            if not ld:
                continue
            try:
                since = (ref - datetime.strptime(ld[:10], "%Y-%m-%d").date()).days
            except ValueError:
                continue
            if since > days:
                rows.append((code, name, unit or "", round(q, 3), round(cost, 4), round(val, 2), ld[:10], label, since))
    rows.sort(key=lambda r: -r[5])
    return rows, round(sum(r[5] for r in rows), 2)


def _register():
    for title, items in E.REPORT_CATALOG:
        if title.endswith("الخزينة والمصروفات"):
            keys = {k for k, *_ in items}
            if "cash_moves" not in keys:
                items.insert(0, ("cash_moves", "حركات السدادات والمقبوضات التفصيلية (خزائن وبنوك)", rep_cash_movements,
                                 "كل حركة داخلة/خارجة على الخزائن والبنوك برمز الدفع (CA/RJ/RB/NB) والحساب المقابل ونوع "
                                 "المصروف والطرف — من الدفتر العام بلا ازدواج."))
                items.insert(1, ("exp_details", "تفصيل المصروفات التشغيلية بالحساب", rep_expense_details,
                                 "إجمالي المصروفات وتفصيلها بالحساب والمجموعة من الدفتر العام (نفس تصنيف قوائم IFRS)."))
                for k, t, f, d in items[:2]:
                    E.REPORT_INDEX[k] = (t, f, d)
                    E.REPORT_GROUP_OF[k] = "reports.cash"
            break


_register()
