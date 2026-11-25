# -*- coding: utf-8 -*-
"""
تقرير «مديونية العملاء والموردين» (بالريال السعودي) مع خيار «المشتركين».

- كل العملاء وكل الموردين يظهرون دائماً (لا يُخفى أحد).
- «المشتركين» مفعّل: كل كيان مشترك (عميل ومورد معاً: نفس الكود، أو نفس الاسم، أو نفس الرقم الضريبي) يُدمج في سطر
  واحد بثلاث خانات مستقلة: رصيد العميل (عليه)، رصيد المورد (له)، صافي المديونية بعد المقاصة. بقية الأطراف كما هي.
- «المشتركين» غير مفعّل: الكيان المشترك يظهر سطرين منفصلين (سطر كعميل وسطر كمورد) مثل أي طرف آخر.
الأرصدة من كشف الحساب الموحد نفسه (_pt_side_entries) حتى تاريخ النهاية، فتطابق كشف الحساب والمقاصة.
"""
from . import engine as E
from .engine import Report, db, fmt, search_norm

PTYPES = {"all": "الكل (عملاء وموردون)", "customer": "العملاء فقط", "supplier": "الموردون فقط"}


def _status(net):
    return "مدين لنا (عليه)" if net > 0.005 else ("دائن (له)" if net < -0.005 else "متوازن")


def party_debts(d_from=None, d_to=None, ptype="all", q="", nonzero=True, merge_shared=True):
    """سطور المديونية: [dict(c_codes, s_codes, name, kind, shared, c_bal, s_bal, net, moves, phone, vat)]."""
    if ptype not in PTYPES:
        raise E.UserError("نوع الطرف غير معروف.")
    with db() as conn:
        parts = E._pt_parties(conn)
        shared = E.shared_partners(conn, parts)
        links = E.partner_link_map(conn)
        sides = {c: E._pt_side_entries(conn, c, "c" if parts[c][1] else "s") for c in parts}
    nq = search_norm(q) if q else ""

    def balance(entries):
        prior, inside = E._split_period(entries, d_from, d_to)
        return round(prior + sum(e[5] - e[6] for e in inside), 2), len(inside)

    groups, seen = [], set()
    for code in parts:
        if code in seen:
            continue
        g = [c for c in links.get(code, [code]) if c in parts]
        seen.update(g)
        groups.append(g)
    out = []
    for g in groups:
        c_codes = [c for c in g if parts[c][1]]
        s_codes = [c for c in g if parts[c][2]]
        is_shared = bool(c_codes and s_codes)
        reason = next((shared[c][1] for c in g if c in shared), "") if is_shared else ""
        c_ent = [e for c in g for e in sides[c]["c"]]
        s_ent = [e for c in g for e in sides[c]["s"]]
        c_bal, c_n = balance(c_ent)
        s_raw, s_n = balance(s_ent)
        s_bal = round(-s_raw, 2)
        name = parts[g[0]][0]
        phone = next((parts[c][3] for c in g if parts[c][3]), "")
        vat = next((parts[c][4] for c in g if parts[c][4]), "")
        if is_shared and merge_shared:
            cand = [dict(c_codes=c_codes, s_codes=s_codes, name=name, kind="مشترك (عميل ومورد)", shared=reason,
                         c_bal=c_bal, s_bal=s_bal, net=round(c_bal - s_bal, 2), moves=c_n + s_n, phone=phone, vat=vat)]
        else:
            cand = []
            if c_codes:
                cand.append(dict(c_codes=c_codes, s_codes=[], name=name, kind="عميل", shared=reason, c_bal=c_bal,
                                 s_bal=None, net=c_bal, moves=c_n, phone=phone, vat=vat))
            if s_codes:
                cand.append(dict(c_codes=[], s_codes=s_codes, name=name, kind="مورد", shared=reason, c_bal=None,
                                 s_bal=s_bal, net=round(-s_bal, 2), moves=s_n, phone=phone, vat=vat))
        for r in cand:
            if ptype == "customer" and not r["c_codes"]:
                continue
            if ptype == "supplier" and not r["s_codes"]:
                continue
            if nonzero and abs(r["c_bal"] or 0) < 0.005 and abs(r["s_bal"] or 0) < 0.005:
                continue
            if nq and nq not in search_norm(" ".join(r["c_codes"] + r["s_codes"] + [r["name"], r["phone"], r["vat"]])):
                continue
            out.append(r)
    out.sort(key=lambda r: (0 if r["kind"].startswith("مشترك") else 1, -abs(r["net"]), r["name"]))
    return out


DEBT_COLS = [("كود العميل", "t"), ("كود المورد", "t"), ("الاسم", "t"), ("النوع", "t"), ("مشترك (السبب)", "t"),
             ("رصيد العميل (عليه)", "m"), ("رصيد المورد (له)", "m"), ("صافي المديونية بعد المقاصة", "m"), ("الوضع", "t")]


def rep_party_debts(p):
    """تقرير مديونية العملاء والموردين (SAR)."""
    d_from, d_to = p.get("d_from"), p.get("d_to")
    merge = bool(p.get("merge_shared", True))
    rows_d = party_debts(d_from, d_to, p.get("ptype") or "all", p.get("q") or "", bool(p.get("nonzero", True)), merge)
    rows, styles = [], {}
    for r in rows_d:
        if r["kind"].startswith("مشترك"):
            styles[len(rows)] = "shared"
        rows.append((" ، ".join(r["c_codes"]) or "-", " ، ".join(r["s_codes"]) or "-", r["name"], r["kind"],
                     r["shared"] or "-", r["c_bal"], r["s_bal"], r["net"], _status(r["net"])))
    tc = round(sum(r["c_bal"] or 0 for r in rows_d), 2)
    ts = round(sum(r["s_bal"] or 0 for r in rows_d), 2)
    n_sh = sum(1 for r in rows_d if r["kind"].startswith("مشترك"))
    total = ("", "", f"الإجمالي ({len(rows_d)} سطر)", "", f"{n_sh} مشترك مدمج" if merge else "", tc, ts, round(tc - ts, 2), "")
    notes = [
        "المبالغ بالريال السعودي (SAR). الرصيد حتى تاريخ النهاية من كشف الحساب الموحد.",
        ("«المشتركين» مفعّل: كل كيان مشترك (عميل ومورد معاً) في سطر واحد بثلاث خانات: رصيد العميل، رصيد المورد، "
         "والصافي بعد المقاصة — وبقية العملاء والموردين ظاهرون كما هم." if merge else
         "«المشتركين» غير مفعّل: الكيان المشترك يظهر سطرين منفصلين (كعميل وكمورد)."),
        "صافي المديونية = رصيد العميل (عليه) − رصيد المورد (له): الموجب مستحق لنا والسالب مستحق للطرف.",
        f"إجمالي ما لنا على العملاء {fmt(tc)} • إجمالي ما علينا للموردين {fmt(ts)} • الصافي {fmt(tc - ts)}",
    ]
    rep = Report("مديونية العملاء والموردين (SAR)", DEBT_COLS, rows, total, notes, E.period_label(d_from, d_to))
    rep.row_styles = styles
    return rep


def _register():
    """إضافة التقرير لمجموعة «الذمم والمديونيات» مع صلاحياتها (بيانات العملاء والموردين المالية)."""
    if "party_debts" in E.REPORT_INDEX:
        return
    item = ("party_debts", "مديونية العملاء والموردين (المشتركين في سطر واحد)", rep_party_debts,
            "أرصدة العملاء والموردين بالريال مع فلاتر النوع والبحث، وخيار «المشتركين» لدمج الكيان المشترك في سطر واحد "
            "(رصيد العميل / رصيد المورد / الصافي بعد المقاصة) مع إبقاء الباقين.")
    for title, items in E.REPORT_CATALOG:
        if title.endswith("الذمم والمديونيات"):
            items.insert(0, item)
            break
    E.REPORT_INDEX["party_debts"] = item[1:]
    E.REPORT_GROUP_OF["party_debts"] = "reports.debts"
    E.REPORT_FIN_REQUIRES["party_debts"] = ("sales.customer_fin", "purchase.supplier_fin")


_register()
