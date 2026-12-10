# -*- coding: utf-8 -*-
"""
عمليات التشغيل اليومية:
    ✏️ التعديل المباشر بنفس رقم المستند (السندات، فواتير الإجمالي المستوردة، فواتير الخدمات) — لحساب المدير الرئيسي فقط
    ↩️ مرتجع فاتورة كاملة / جزء / بند محدد (مبيعات ومشتريات) مربوط بالفاتورة
    📋 التسوية الجردية وقائمة الجرد Excel
    🔒 الإغلاق اليومي للخزينة
    🚫 إلغاء إشعارات الخصم مع حفظ أثرها في سجل الملغاة
    🏷️ حالة كل حركة في كشف الحساب + تقرير الفواتير المفتوحة الموحد
    🛒 مؤشرات الصنف عند الشراء، وتعديل البيانات الأساسية للعميل/المورد
"""
import json
from collections import defaultdict
from datetime import datetime

from . import engine as E
from .controls import list_advances, open_invoices_rows
from .engine import (CAT_PARTNER, EPS, FLOW, PURCHASE_RETURN, REPORT_CATALOG, REPORT_FIN_REQUIRES, REPORT_GROUP_OF,
                     REPORT_INDEX, SALES_RETURN, STOCK_COUNT_SOURCE, Report, UserError, current_user_name, db, fmt,
                     parse_date, refresh_invoice_paid, require_perm, today)

__all__ = [
    "edit_voucher", "edit_invoice_totals", "update_service_invoice", "returnable_lines", "save_invoice_return",
    "delete_return_group", "load_return_group", "stock_on_date", "save_stock_count", "delete_stock_count",
    "list_stock_counts", "stock_count_lines", "build_stocktake_xlsx", "read_stocktake_xlsx", "close_cash_day",
    "reopen_cash_day", "list_cash_closures", "cancel_post_discount", "can_cancel_discount", "list_cancelled_discounts",
    "statement_statuses", "item_purchase_info", "partner_basics", "update_partner_basics",
    "load_order", "update_order", "load_fulfilment", "update_fulfilment",
    "ST_PAID", "ST_PARTIAL", "ST_OPEN", "ST_ADVANCE",
]


def _num(v, default=0.0):
    """رقم آمن من مدخلات الجداول: None و NaN والنص الفارغ = القيمة الافتراضية."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f or f in (float("inf"), float("-inf")) else f


def _iso(d, label="التاريخ"):
    d = parse_date(d or "")
    if not d:
        raise UserError(f"{label} غير صحيح (YYYY-MM-DD).")
    return d


def _hw_cutoff(conn):
    """تاريخ آخر لقطة مخزون HansaWorld: الرصيد الافتتاحي للأصناف هو رصيد ذلك اليوم."""
    rows = E._safe_rows(conn, "SELECT MAX(as_of) FROM hw_stock_snapshots")
    return rows[0][0] if rows else None


# ============================================================
# ✏️ التعديل المباشر للسندات
# ============================================================
def edit_voucher(trans_id, t_type, t_date, account_bank, category, party, amount, description="", alloc="keep"):
    """تعديل سند بنفس رقمه: النوع والتاريخ والخزينة والتصنيف والطرف والمبلغ والبيان والفاتورة المربوطة.
    alloc: "keep" = إبقاء الربط الحالي، None = بدون فاتورة، (kind, inv_id) = فاتورة محددة.
    تغيير النوع أو الطرف أو التصنيف يفك الربط القديم. ما يزيد من المبلغ عن متبقي الفواتير يبقى دفعة تحت الحساب،
    وتخفيضه عن الموزّع يقلص التوزيع (الأحدث أولاً)."""
    E.require_direct_edit("تعديل سند")
    t_date = _iso(t_date, "تاريخ السند")
    if t_type not in ("قبض", "صرف"):
        raise UserError("نوع السند غير صحيح.")
    if t_date > E.cash_work_date():
        raise UserError("لا يمكن تسجيل سند بتاريخ مستقبلي.")
    amount = round(_num(amount), 2)
    if amount <= 0:
        raise UserError("المبلغ يجب أن يكون أكبر من الصفر.")
    if not party or not party[1]:
        raise UserError("اختر الطرف / الحساب.")
    if category in (E.CAT_EXPENSE, E.CAT_ASSET) and t_type == "قبض":
        raise UserError("المصروفات والأصول الثابتة تُسجّل بسند صرف فقط.")
    if category in (CAT_PARTNER, E.CAT_EMPLOYEE) and not party[0]:
        raise UserError("اختر الطرف من القائمة.")
    with db() as conn:
        old = conn.execute("SELECT trans_type, category, party_code, COALESCE(alloc_type,''), alloc_id, amount "
                           "FROM cash_transactions WHERE trans_id=?", (trans_id,)).fetchone()
        if old is None:
            raise UserError("السند غير موجود.")
        if account_bank not in E.cash_account_names(conn):
            raise UserError(f"حساب الخزينة/البنك «{account_bank}» غير معرّف.")
        if category == CAT_PARTNER and conn.execute("SELECT 1 FROM business_partners WHERE partner_code=?",
                                                    (party[0],)).fetchone() is None:
            raise UserError("الطرف غير موجود.")
        links = [(k, i, a) for k, i, a in conn.execute("SELECT kind, invoice_id, amount FROM advance_allocations "
                                                       "WHERE trans_id=? ORDER BY alloc_id", (trans_id,))]
        direct = old[3] in FLOW and bool(old[4])
        if direct:
            links.insert(0, (old[3], old[4], old[5]))
        before = {(k, i) for k, i, _ in links}
        moved = (t_type, category, party[0]) != (old[0], old[1], old[2])
        kind = "sales" if t_type == "قبض" else "purchase"
        grow = False
        if alloc == "keep":
            links = [] if moved else links
            grow = direct          # سند لفاتورة واحدة: زيادة مبلغه تذهب لها حتى متبقيها
        elif alloc is None or category != CAT_PARTNER:
            links = []
        else:
            if alloc[0] != kind:
                raise UserError("نوع السند لا يناسب الفاتورة (القبض لفواتير المبيعات والصرف لفواتير المشتريات).")
            links, grow = [(alloc[0], alloc[1], amount)], True
        conn.execute("DELETE FROM advance_allocations WHERE trans_id=?", (trans_id,))
        conn.execute("UPDATE cash_transactions SET trans_type=?, trans_date=?, account_bank=?, category=?, party_code=?, "
                     "party_name=?, amount=?, description=?, alloc_type=NULL, alloc_id=NULL WHERE trans_id=?",
                     (t_type, t_date, account_bank, category, party[0], party[1], amount, (description or "").strip(), trans_id))
        for k, i in before:   # المتبقي على كل فاتورة بدون هذا السند
            refresh_invoice_paid(conn, k, i)
        new, left = [], amount
        for k, i, a in links:
            c = FLOW[k]
            h = conn.execute(f"SELECT total_amount, paid_amount, {c['pcode']} FROM {c['inv']} WHERE {c['iid']}=?",
                             (i,)).fetchone()
            if h is None or h[2] != party[0]:
                if alloc == "keep":
                    continue
                raise UserError("الفاتورة المحددة غير موجودة أو لا تخص هذا الطرف.")
            rem = round(h[0] - h[1] - E.invoice_discount_total(conn, k, i), 2)
            take = round(min(left, rem, amount if grow else a), 2)
            if take > 0.005:
                new.append((k, i, take))
                left = round(left - take, 2)
        if alloc not in ("keep", None) and links and not new:
            raise UserError("الفاتورة المحددة مسددة بالكامل.")
        if len(new) == 1 and left <= 0.005 and grow:
            conn.execute("UPDATE cash_transactions SET alloc_type=?, alloc_id=? WHERE trans_id=?", (*new[0][:2], trans_id))
        else:
            for k, i, a in new:
                conn.execute("INSERT INTO advance_allocations (trans_id, kind, invoice_id, amount, alloc_date, created_by) "
                             "VALUES (?,?,?,?,?,?)", (trans_id, k, i, a, t_date, current_user_name()))
        for k, i in before | {(k, i) for k, i, _ in new}:
            refresh_invoice_paid(conn, k, i)
        rep = E.voucher_rep(conn, party[0], t_date, *(new[0][:2] if new else (None, None))) if category == CAT_PARTNER else None
        conn.execute("UPDATE cash_transactions SET rep_name=? WHERE trans_id=?", (rep, trans_id))
    return left if category == CAT_PARTNER else 0.0


# ============================================================
# ✏️ التعديل المباشر لفواتير بلا بنود أصناف (مستوردة بالإجمالي / خدمات)
# ============================================================
def _invoice_head_update(conn, kind, inv_id, header, subtotal, vat):
    """تحديث رأس الفاتورة وقيمتها مع التحقق من الخصومات والمرتجعات المربوطة، ثم المسدد والحالة."""
    c = FLOW[kind]
    old = conn.execute(f"SELECT {c['pcode']} FROM {c['inv']} WHERE {c['iid']}=?", (inv_id,)).fetchone()
    if old is None:
        raise UserError("الفاتورة غير موجودة.")
    d, party = _iso(header.get("date"), "تاريخ الفاتورة"), header["party"]
    subtotal, vat = round(_num(subtotal), 2), round(_num(vat), 2)
    if subtotal <= 0 or vat < 0:
        raise UserError("قيمة الفاتورة يجب أن تكون أكبر من الصفر والضريبة غير سالبة.")
    if conn.execute("SELECT 1 FROM business_partners WHERE partner_code=?", (party[0],)).fetchone() is None:
        raise UserError("الطرف غير موجود.")
    cs, cv = conn.execute("SELECT COALESCE(SUM(subtotal),0), COALESCE(SUM(vat_amount),0) FROM v_invoice_credits WHERE kind=? "
                          "AND invoice_id=?", (kind, inv_id)).fetchone()
    if cs > 0.005 and party[0] != old[0]:
        raise UserError("لا يمكن تغيير الطرف في فاتورة عليها إشعارات خصم أو مرتجعات. ألغِها أولاً.")
    if cs > subtotal + 0.005 or cs + cv > subtotal + vat + 0.005:
        raise UserError(f"القيمة الجديدة أقل من الخصومات والمرتجعات المربوطة بالفاتورة ({fmt(cs)} قبل الضريبة).")
    if party[0] != old[0]:
        E.unlink_invoice_payments(conn, kind, inv_id)
    conn.execute(f"UPDATE {c['inv']} SET {c['idate']}=?, {c['pcode']}=?, {c['pname']}=?, notes=?, subtotal=?, vat_amount=?, "
                 f"total_amount=? WHERE {c['iid']}=?",
                 (d, party[0], party[1], header.get("notes", ""), subtotal, vat, round(subtotal + vat, 2), inv_id))
    if kind == "purchase" and "supplier_ref" in header:
        conn.execute("UPDATE purchase_invoices SET supplier_ref=? WHERE purchase_id=?", (header["supplier_ref"], inv_id))
    E.release_overpayment(conn, kind, inv_id)
    E.resync_hw_period(conn)
    return round(subtotal + vat, 2)


def edit_invoice_totals(kind, inv_id, header, subtotal, vat):
    """تعديل فاتورة مستوردة بالإجمالي (بلا بنود أصناف) بنفس رقمها. header = dict(date, party, notes, supplier_ref)."""
    E.require_direct_edit("تعديل فاتورة")
    c = FLOW[kind]
    with db() as conn:
        if conn.execute(f"SELECT 1 FROM {c['ilines']} WHERE {c['iid']}=? LIMIT 1", (inv_id,)).fetchone():
            raise UserError("هذه فاتورة لها بنود: عدّل بنودها.")
        if kind == "purchase" and conn.execute("SELECT 1 FROM purchase_service_lines WHERE purchase_id=? LIMIT 1",
                                               (inv_id,)).fetchone():
            raise UserError("هذه فاتورة خدمة: عدّل بنود الخدمة.")
        return _invoice_head_update(conn, kind, inv_id, header, subtotal, vat)


def update_service_invoice(inv_id, header, lines):
    """تعديل فاتورة خدمة بنفس رقمها. lines = [dict(account, description, amount, vat)]."""
    from .services import _insert_lines, _prepare
    E.require_direct_edit("تعديل فاتورة خدمة")
    with db() as conn:
        before = E._lines_snapshot(conn, "purchase_service_lines", "purchase_id", inv_id)
        if not before:
            raise UserError("ليست فاتورة خدمة.")
        ls = _prepare(conn, lines)
        conn.execute("DELETE FROM purchase_service_lines WHERE purchase_id=?", (inv_id,))
        _insert_lines(conn, ls, purchase_id=inv_id)
        total = _invoice_head_update(conn, "purchase", inv_id, header, sum(x["subtotal"] for x in ls),
                                     sum(x["vat"] for x in ls))
        E._audit_lines(conn, "تعديل", "بنود فاتورة خدمة", inv_id, "purchase_service_lines", "purchase_id", inv_id, before)
        # بنود الخدمة ليست ضمن مشغلات الترحيل: يُعاد ترحيل الفاتورة صراحةً
        conn.execute("INSERT OR IGNORE INTO gl_queue VALUES ('purchase_invoice', ?)", (inv_id,))
    return total


# ============================================================
# ✏️ التعديل المباشر للأوامر وأذون التسليم/الاستلام غير المفوترة
# ============================================================
def load_order(kind, order_id):
    """(الرأس dict، البنود [dict(line_id, code, name, unit, qty, price, discount, done)]) لمحرر الأمر."""
    c = FLOW[kind]
    disc = "COALESCE(discount_amount,0)" if kind == "sales" else "0"
    with db() as conn:
        h = conn.execute(f"SELECT order_date, expected_date, {c['pcode']}, {c['pname']}, COALESCE({c['rep']},''), "
                         f"COALESCE(notes,''), status FROM {c['order']} WHERE order_id=?", (order_id,)).fetchone()
        if h is None:
            raise UserError("الأمر غير موجود.")
        lines = [dict(zip(("line_id", "code", "name", "unit", "qty", "price", "discount", "done"), r)) for r in conn.execute(
            f"SELECT line_id, item_code, item_name, COALESCE(unit,''), quantity, {c['oprice']}, {disc}, {c['done']} "
            f"FROM {c['olines']} WHERE order_id=? ORDER BY line_id", (order_id,))]
    return dict(date=h[0], expected=h[1], party=(h[2], h[3]), rep=h[4], notes=h[5], status=h[6]), lines


def update_order(kind, order_id, header, lines):
    """تعديل أمر بنفس رقمه. ما نُفّذ منه ثابت: لا يُحذف بنده ولا يُبدَّل صنفه ولا تقل كميته عن المنفذ."""
    E.require_direct_edit("تعديل أمر")
    c, sales = FLOW[kind], kind == "sales"
    d, party = _iso(header.get("date"), "تاريخ الأمر"), header["party"]
    expected = _iso(header["expected"], "موعد التنفيذ") if header.get("expected") else None
    old_h, old_lines = load_order(kind, order_id)
    if not old_lines:
        raise UserError("أمر خدمة: يُعدَّل من فاتورة الخدمة.")
    if old_h["status"] == "ملغي":
        raise UserError("الأمر ملغي ولا يمكن تعديله.")
    if not lines:
        raise UserError("أضف صنفاً واحداً على الأقل للأمر.")
    old = {x["line_id"]: x for x in old_lines}
    done = {i for i, x in old.items() if x["done"] > EPS}
    if done and party[0] != old_h["party"][0]:
        raise UserError("لا يمكن تغيير الطرف في أمر نُفّذ منه جزء.")
    if done - {x.get("line_id") for x in lines}:
        raise UserError("لا يمكن حذف بند نُفّذ منه جزء.")
    built = []
    for x in lines:
        L = E.make_line(x["code"], x["name"], x.get("unit", ""), x["qty"], x["price"], x.get("discount", 0.0) if sales else 0.0)
        if L["qty"] <= 0 or L["price"] < 0:
            raise UserError(f"كمية/سعر غير صحيح للبند «{x['name']}».")
        lid = x.get("line_id") if x.get("line_id") in old else None
        if lid in done and (x["code"] != old[lid]["code"] or L["qty"] < old[lid]["done"] - EPS):
            raise UserError(f"البند «{x['name']}» نُفّذ منه {old[lid]['done']:g}؛ لا يمكن تبديل صنفه أو تخفيضه لأقل من ذلك.")
        built.append((lid, L))
    with db() as conn:
        before = E._lines_snapshot(conn, c["olines"], "order_id", order_id)
        for lid in set(old) - {i for i, _ in built}:
            conn.execute(f"DELETE FROM {c['olines']} WHERE line_id=?", (lid,))
        cols = ["item_code", "item_name", "unit", "quantity", c["oprice"], "subtotal", "vat_amount", "total_amount"]
        for lid, L in built:
            vals = [L["code"], L["name"], L["unit"], L["qty"], L["price"], L["subtotal"], L["vat"], L["total"]]
            names = cols + (["discount_amount"] if sales else [])
            vals += [L["discount"]] if sales else []
            if lid:
                conn.execute(f"UPDATE {c['olines']} SET {', '.join(n + '=?' for n in names)} WHERE line_id=?", (*vals, lid))
            else:
                conn.execute(f"INSERT INTO {c['olines']} ({', '.join(names)}, order_id) VALUES "
                             f"({','.join('?' * (len(names) + 1))})", (*vals, order_id))
        sub, vat = round(sum(L["subtotal"] for _, L in built), 2), round(sum(L["vat"] for _, L in built), 2)
        conn.execute(f"UPDATE {c['order']} SET order_date=?, expected_date=?, {c['pcode']}=?, {c['pname']}=?, {c['rep']}=?, "
                     "notes=?, subtotal=?, vat_amount=?, total_amount=? WHERE order_id=?",
                     (d, expected, *party, E.ensure_rep(conn, header.get("rep") or ""), header.get("notes", ""), sub, vat,
                      round(sub + vat, 2), order_id))
        E.refresh_order_status(conn, kind, order_id)
        E._audit_lines(conn, "تعديل", "بنود أمر " + ("بيع" if sales else "شراء"), order_id, c["olines"], "order_id", order_id,
                       before)
    return round(sub + vat, 2)


def load_fulfilment(kind, ful_id):
    c, sales = FLOW[kind], kind == "sales"
    extra = "COALESCE(discount_amount,0), NULL, NULL" if sales else "0, production_date, expiry_date"
    with db() as conn:
        h = conn.execute(f"SELECT {c['fdate']}, COALESCE(notes,''), invoice_id, order_id FROM {c['ful']} WHERE {c['fid']}=?",
                         (ful_id,)).fetchone()
        if h is None:
            raise UserError("الإذن غير موجود.")
        lines = [dict(zip(("line_id", "code", "name", "unit", "qty", "price", "discount", "production", "expiry"), r))
                 for r in conn.execute(f"SELECT line_id, item_code, item_name, COALESCE(unit,''), quantity, {c['fprice']}, {extra} "
                                       f"FROM {c['flines']} WHERE {c['fid']}=? ORDER BY line_id", (ful_id,))]
    return dict(date=h[0], notes=h[1], invoice_id=h[2], order_id=h[3]), lines


def update_fulfilment(kind, ful_id, f_date, notes, lines):
    """تعديل إذن تسليم/استلام غير مفوتر بنفس رقمه: الكمية والسعر والتاريخ، ويُعاد احتساب المخزون وكميات الأمر.
    الإذن المفوتر يُعدَّل من فاتورته (فيتعدل معها)."""
    E.require_direct_edit("تعديل إذن")
    c, sales = FLOW[kind], kind == "sales"
    f_date = _iso(f_date, "تاريخ الإذن")
    if f_date > today():
        raise UserError("تاريخ الإذن لا يكون مستقبلياً.")
    h, old_lines = load_fulfilment(kind, ful_id)
    if h["invoice_id"]:
        raise UserError("الإذن مفوتر: عدّل الفاتورة ويتعدل الإذن معها.")
    old = {x["line_id"]: x for x in old_lines}
    keep = {x["line_id"]: x for x in lines if x.get("line_id") in old}
    if not keep:
        raise UserError("الإذن يجب أن يحتوي على بند واحد على الأقل.")
    with db() as conn:
        before = E._lines_snapshot(conn, c["flines"], c["fid"], ful_id)
        for lid, o in old.items():
            x = keep.get(lid)
            (ol,) = conn.execute(f"SELECT order_line_id FROM {c['flines']} WHERE line_id=?", (lid,)).fetchone()
            inv = conn.execute(f"SELECT invoiced_qty FROM {c['olines']} WHERE line_id=?", (ol,)).fetchone() if ol else None
            L = None
            if x is not None:
                L = E.make_line(o["code"], o["name"], o["unit"], x["qty"], x["price"], x.get("discount", 0.0) if sales else 0.0)
                if L["qty"] <= 0 or L["price"] < 0:
                    raise UserError(f"كمية/سعر غير صحيح للبند «{o['name']}».")
            E._sync_linked_line(conn, kind, lid, o["qty"], L, removed=L is None)
            if inv:   # الإذن غير مفوتر: الكمية المفوترة من الأمر لا تتغير
                conn.execute(f"UPDATE {c['olines']} SET invoiced_qty=? WHERE line_id=?", (inv[0], ol))
            if L is not None and sales:
                conn.execute("UPDATE sales_delivery_lines SET unit_price=?, discount_amount=? WHERE line_id=?",
                             (L["price"], L["discount"], lid))
            elif L is not None:
                E.validate_batch_dates(x.get("production"), x.get("expiry"), o["name"])
                conn.execute("UPDATE purchase_receipt_lines SET unit_cost=?, production_date=?, expiry_date=? WHERE line_id=?",
                             (L["price"], x.get("production") or None, x.get("expiry") or None, lid))
        conn.execute(f"UPDATE {c['ful']} SET {c['fdate']}=?, notes=? WHERE {c['fid']}=?", (f_date, notes or "", ful_id))
        if h["order_id"]:
            E.refresh_order_status(conn, kind, h["order_id"])
        E._audit_lines(conn, "تعديل", "بنود إذن " + ("تسليم" if sales else "استلام"), ful_id, c["flines"], c["fid"], ful_id, before)
        E.recalc_items(conn, [x["code"] for x in old_lines])


# ============================================================
# ↩️ مرتجع مربوط بفاتورة
# ============================================================
def returnable_lines(kind, inv_id, exclude_no=None):
    """بنود الفاتورة القابلة للإرجاع. القيمة المتبقية لكل بند صافية من الخصومات اللاحقة المربوطة بالفاتورة (لا يُرد للعميل ما
    خُصم له بالفعل)، وبضريبة الفاتورة نفسها، فيساوي مرتجع الفاتورة كاملة صافيها تماماً.
    فواتير HansaWorld (بالإجمالي): البنود من مرجعها المستورد مجمعة لكل صنف.
    يرجع dict(head, rows=[dict(key, line_id, sku, name, unit, qty, returned, remaining, value, vat, cost, ok)], source)."""
    c, sales = FLOW[kind], kind == "sales"
    price = "unit_cost"
    with db() as conn:
        h = conn.execute(f"SELECT COALESCE(invoice_no, {c['iid']}), {c['idate']}, {c['pcode']}, {c['pname']}, subtotal, "
                         f"vat_amount, total_amount, COALESCE(source_type,'') FROM {c['inv']} WHERE {c['iid']}=?",
                         (inv_id,)).fetchone()
        if h is None:
            raise UserError("الفاتورة غير موجودة.")
        raw = [dict(key=str(r[0]), line_id=r[0], sku=r[1], name=r[2], unit=r[3] or "", qty=r[4], sub=r[5] or 0.0,
                    cost=r[6] or 0.0)
               for r in conn.execute(f"SELECT line_id, item_code, item_name, unit, quantity, subtotal, {price} "
                                     f"FROM {c['ilines']} WHERE {c['iid']}=? ORDER BY line_id", (inv_id,))]
    source, hw = "", False
    if not raw:
        info = E.invoice_item_lines(kind, inv_id)
        agg = {}
        for r in (info or {}).get("rows", []):
            if not r["sku"] or r["qty"] <= EPS:
                continue
            a = agg.setdefault(r["sku"], dict(key=f"sku:{r['sku']}", line_id=None, sku=r["sku"], name=r["name"],
                                              unit=r["unit"], qty=0.0, sub=0.0, cost=0.0))
            a["qty"] = round(a["qty"] + r["qty"], 3)
            a["sub"] = round(a["sub"] + max(r["subtotal"], 0.0), 2)
        raw, source, hw = list(agg.values()), (info or {}).get("source", ""), True
    with db() as conn:
        ds, dv = conn.execute("SELECT COALESCE(SUM(subtotal),0), COALESCE(SUM(vat_amount),0) FROM v_invoice_credits "
                              "WHERE kind=? AND invoice_id=? AND src='discount'", (kind, inv_id)).fetchone()
        done = defaultdict(lambda: [0.0, 0.0, 0.0])
        for r in E.invoice_returns(conn, kind, inv_id):
            if exclude_no and r[1] == exclude_no:
                continue
            d = done[f"sku:{r[3]}" if hw else str(r[9])]
            d[0] += r[5]
            d[1] += r[6]
            d[2] += r[7]
        stock = {r[0]: (r[1] or r[2] or 0.0) for r in conn.execute(
            "SELECT item_code, cost_price, last_purchase_price FROM inventory")}
    subs = E._allocate(round(h[4] - ds, 2), [x["sub"] for x in raw])
    vats = E._allocate(round(h[5] - dv, 2), [max(s, 0.0) for s in subs])
    rows = []
    for x, s, v in zip(raw, subs, vats):
        q, rs, rv = done[x["key"]]
        rows.append(dict(key=x["key"], line_id=x["line_id"], sku=x["sku"], name=x["name"], unit=x["unit"], qty=x["qty"],
                         returned=round(q, 3), remaining=max(round(x["qty"] - q, 3), 0.0),
                         value=max(round(s - rs, 2), 0.0), vat=max(round(v - rv, 2), 0.0),
                         cost=(x["cost"] if sales and not hw else stock.get(x["sku"], 0.0)), ok=x["sku"] in stock))
    head = dict(no=str(h[0]), date=h[1], party=(h[2], h[3]), subtotal=h[4], vat=h[5], total=h[6], hw=hw)
    return dict(head=head, rows=rows, source=source)


def save_invoice_return(kind, inv_id, r_date, items, notes="", return_no=None, allow_negative=False):
    """مرتجع من فاتورة: items = {مفتاح البند من returnable_lines: الكمية}. الفاتورة الأصلية لا تتغير؛ المرتجع المربوط بها
    يخفض صافيها ورصيد الطرف والضريبة والمخزون والتكلفة. ما سبق سداده زيادةً عن الصافي يصبح دفعة تحت حساب الطرف.
    return_no: تعديل سند مرتجع قائم بنفس رقمه (المدير الرئيسي). يرجع (رقم السند، الإجمالي، المحرر من السداد)."""
    require_perm("returns", "تسجيل مرتجع")
    if return_no:
        E.require_direct_edit("تعديل مرتجع")
    r_date = _iso(r_date, "تاريخ المرتجع")
    if r_date > today():
        raise UserError("لا يمكن تسجيل مرتجع بتاريخ مستقبلي.")
    if E.period_is_closed(r_date) and not E.is_direct_editor():
        raise UserError(f"يوم {r_date} مغلق (تم الإغلاق اليومي). لا يمكن التسجيل بتاريخه.")
    data = returnable_lines(kind, inv_id, exclude_no=return_no)
    head, by_key = data["head"], {r["key"]: r for r in data["rows"]}
    if r_date < head["date"]:
        raise UserError(f"تاريخ المرتجع ({r_date}) قبل تاريخ الفاتورة ({head['date']}).")
    r_type = SALES_RETURN if kind == "sales" else PURCHASE_RETURN
    built = []
    for key, qty in (items or {}).items():
        qty = round(_num(qty), 3)
        if qty < 0:
            raise UserError("كمية المرتجع لا تكون سالبة.")
        if qty <= EPS:
            continue
        L = by_key.get(str(key))
        if L is None:
            raise UserError("البند المحدد غير موجود في الفاتورة.")
        if not L["ok"]:
            raise UserError(f"الصنف {L['sku']} غير معرّف بالمخزن.")
        if qty > L["remaining"] + EPS:
            raise UserError(f"«{L['name']}»: الكمية المرتجعة ({qty:g}) أكبر من المتاح للإرجاع ({L['remaining']:g}).")
        full = qty >= L["remaining"] - EPS
        share = 1.0 if full else qty / L["remaining"]
        built.append((L, qty, round(L["value"] * share, 2), round(L["vat"] * share, 2)))
    if not built:
        raise UserError("أدخل كمية مرتجعة لبند واحد على الأقل.")
    c = FLOW[kind]
    with db() as conn:
        cut = _hw_cutoff(conn) if head["hw"] else None
        if cut and r_date < cut:
            raise UserError(f"رصيد المخزون المستورد من HansaWorld بتاريخ {cut}؛ سجّل المرتجع بهذا التاريخ أو بعده.")
        codes = [L["sku"] for L, *_ in built]
        if return_no:
            own = conn.execute("SELECT item_code FROM returns_invoices WHERE return_no=? AND invoice_id=? AND return_type=?",
                               (return_no, inv_id, r_type)).fetchall()
            if not own:
                raise UserError("سند المرتجع غير موجود.")
            codes += [r[0] for r in own]
            (old_id,) = conn.execute("SELECT MIN(return_id) FROM returns_invoices WHERE return_no=?", (return_no,)).fetchone()
            conn.execute("DELETE FROM returns_invoices WHERE return_no=?", (return_no,))
        else:
            old_id, return_no = None, E.next_serial(conn, "return")
        if not head["hw"]:   # مرتجعات قديمة غير مربوطة بفاتورة تُحتسب ضمن حد الطرف لنفس الصنف
            need = defaultdict(float)
            for L, qty, *_ in built:
                need[L["sku"]] += qty
            for sku, qty in need.items():
                (total_q,) = conn.execute(f"SELECT COALESCE(SUM(l.quantity),0) FROM {c['ilines']} l JOIN {c['inv']} h ON "
                                          f"h.{c['iid']}=l.{c['iid']} WHERE h.{c['pcode']}=? AND l.item_code=?",
                                          (head["party"][0], sku)).fetchone()
                (ret_q,) = conn.execute("SELECT COALESCE(SUM(quantity),0) FROM returns_invoices WHERE return_type=? AND "
                                        "party_code=? AND item_code=? AND hw_line=0", (r_type, head["party"][0], sku)).fetchone()
                if qty > total_q - ret_q + EPS:
                    raise UserError(f"الصنف {sku}: سبق إرجاع {ret_q:g} من إجمالي {total_q:g} لهذا الطرف.")
        total = 0.0
        for L, qty, sub, vat in built:
            t = round(sub + vat, 2)
            total = round(total + t, 2)
            conn.execute("INSERT INTO returns_invoices (return_date, return_type, party_code, party_name, item_code, item_name, "
                         "quantity, unit_price, unit_cost, subtotal, vat_amount, total_amount, notes, return_no, invoice_id, "
                         "invoice_line_id, hw_line) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (r_date, r_type, *head["party"], L["sku"], L["name"], qty, round(sub / qty, 4),
                          L["cost"] if kind == "sales" else 0.0, sub, vat, t,
                          (notes or "").strip() or f"مرتجع من الفاتورة {head['no']}", return_no, inv_id, L["line_id"],
                          int(head["hw"])))
        if old_id:   # تعديل السند يعيد إنشاء أسطره: المرفقات تنتقل لأول سطر جديد
            conn.execute("UPDATE attachments SET doc_id=(SELECT MIN(return_id) FROM returns_invoices WHERE return_no=?) "
                         "WHERE doc_type='return' AND doc_id=?", (return_no, old_id))
        E.recalc_items(conn, codes, allow_negative)
        freed = E.release_overpayment(conn, kind, inv_id)
    return return_no, total, freed


def load_return_group(return_no):
    """سند مرتجع: dict(no, kind, invoice_id, date, notes, rows=[(return_id, كود, اسم, كمية, قبل الضريبة, ضريبة, إجمالي, مفتاح)])."""
    with db() as conn:
        rows = conn.execute("SELECT return_id, item_code, item_name, quantity, subtotal, vat_amount, total_amount, "
                            "invoice_line_id, return_type, invoice_id, return_date, COALESCE(notes,''), hw_line "
                            "FROM returns_invoices WHERE return_no=? ORDER BY return_id", (return_no,)).fetchall()
    if not rows:
        raise UserError("سند المرتجع غير موجود.")
    f = rows[0]
    return dict(no=return_no, kind="sales" if f[8] == SALES_RETURN else "purchase", invoice_id=f[9], date=f[10], notes=f[11],
                rows=[(*r[:7], f"sku:{r[1]}" if r[12] else str(r[7])) for r in rows])


def delete_return_group(return_no, allow_negative=False):
    """حذف سند مرتجع كامل: المخزون والأرصدة والفاتورة تعود كما كانت (السداد الذي تحرر يبقى دفعة متاحة للتسوية)."""
    require_perm("modify", "حذف مرتجع")
    g = load_return_group(return_no)
    if E.period_is_closed(g["date"]) and not E.is_direct_editor():
        raise UserError(f"المرتجع مسجل بيوم مغلق ({g['date']}) ولا يمكن حذفه.")
    with db() as conn:
        E._delete_doc_attachments(conn, "return", g["rows"][0][0])
        conn.execute("DELETE FROM returns_invoices WHERE return_no=?", (return_no,))
        if g["invoice_id"]:
            refresh_invoice_paid(conn, g["kind"], g["invoice_id"])
        E.recalc_items(conn, [r[1] for r in g["rows"]], allow_negative)


# ============================================================
# 📋 التسوية الجردية
# ============================================================
def stock_on_date(d=None, conn=None):
    """{كود الصنف: الرصيد الدفتري بنهاية اليوم d} من الافتتاحي وكل الحركات."""
    d = d or today()

    def run(cn):
        q = {c: v or 0.0 for c, v in cn.execute("SELECT item_code, opening_qty FROM inventory")}
        for sign, sql in (
                (1, "SELECT item_code, SUM(qty) FROM v_stock_in WHERE mdate<=? GROUP BY item_code"),
                (-1, "SELECT item_code, SUM(qty) FROM v_stock_out WHERE mdate<=? GROUP BY item_code"),
                (1, f"SELECT item_code, SUM(CASE return_type WHEN '{SALES_RETURN}' THEN quantity ELSE -quantity END) "
                    "FROM returns_invoices WHERE return_date<=? GROUP BY item_code"),
                (1, "SELECT l.item_code, SUM(l.diff) FROM stock_count_lines l JOIN stock_counts h ON h.count_id=l.count_id "
                    "WHERE h.count_date<=? GROUP BY l.item_code")):
            for code, v in cn.execute(sql, (d,)):
                if code in q:
                    q[code] += sign * (v or 0.0)
        return {k: round(v, 3) for k, v in q.items()}
    if conn is not None:
        return run(conn)
    with db() as cn:
        return run(cn)


def save_stock_count(count_date, counts, notes="", costs=None):
    """اعتماد جرد فعلي: counts = {كود الصنف: الكمية الفعلية} للأصناف المجرودة فقط. الفرق = الفعلي − الدفتري في نهاية يوم الجرد،
    يُسجَّل حركة مخزون بمتوسط التكلفة وقيداً: العجز من ح/ عجز الجرد إلى ح/ المخزون، والزيادة بالعكس.
    costs = {كود: تكلفة الوحدة} لأصناف ظهرت زيادة ولا تكلفة لها. يرجع dict(no, lines, shortage, surplus, entry_id)."""
    require_perm("inventory", "تسوية جردية")
    require_perm("modify", "اعتماد تسوية جردية")
    count_date = _iso(count_date, "تاريخ الجرد")
    if count_date > today():
        raise UserError("تاريخ الجرد لا يكون مستقبلياً.")
    if E.period_is_closed(count_date) and not E.is_direct_editor():
        raise UserError(f"يوم {count_date} مغلق (تم الإغلاق اليومي).")
    with db() as conn:
        cut = _hw_cutoff(conn)
        if cut and count_date < cut:
            raise UserError(f"رصيد المخزون المستورد من HansaWorld بتاريخ {cut}؛ اختر هذا التاريخ أو بعده.")
        book = stock_on_date(count_date, conn)
        info = {r[0]: r[1:] for r in conn.execute("SELECT item_code, item_name, unit, cost_price, last_purchase_price "
                                                  "FROM inventory")}
        rows = []
        for code, actual in (counts or {}).items():
            if code not in info:
                raise UserError(f"الصنف {code} غير موجود بالمخزن.")
            actual = _num(actual, None)
            if actual is None:
                continue
            if actual < 0:
                raise UserError(f"الكمية الفعلية للصنف {code} لا تكون سالبة.")
            actual = round(actual, 3)
            name, unit, avg, last = info[code]
            diff = round(actual - book[code], 3)
            cost = avg or _num((costs or {}).get(code)) or last or 0.0
            if diff > 0.0005 and cost <= 0:
                raise UserError(f"الصنف «{name}» ({code}) زيادة بلا تكلفة معروفة. أدخل تكلفة الوحدة له.")
            rows.append((code, name, unit or "", book[code], actual, diff, cost))
        if not rows:
            raise UserError("أدخل الكمية الفعلية لصنف واحد على الأقل.")
        no = E.next_serial(conn, "stock_count")
        # بعد كل حركات يومه: وقت الإنشاء يُثبَّت آخر اليوم لأن الفرق محسوب على رصيد نهاية اليوم
        cid = conn.execute("INSERT INTO stock_counts (count_no, count_date, notes, created_by, created_at) VALUES (?,?,?,?,?)",
                           (no, count_date, (notes or "").strip(), current_user_name(),
                            f"{count_date} 23:59:59" if count_date < today() else
                            datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
        conn.executemany("INSERT INTO stock_count_lines (count_id, item_code, item_name, unit, book_qty, counted_qty, diff, "
                         "unit_cost) VALUES (?,?,?,?,?,?,?,?)", [(cid, *r) for r in rows])
        E.recalc_items(conn, [r[0] for r in rows if abs(r[5]) > 0.0005])
        eid = post_stock_count_journal(conn, cid)
    res = next(x for x in list_stock_counts() if x["id"] == cid)
    return dict(id=cid, no=no, lines=len(rows), shortage=res["shortage"], surplus=res["surplus"], entry_id=eid)


def post_stock_count_journal(conn, count_id):
    """إنشاء/تحديث قيد التسوية الجردية من بنودها بتكلفتها الحالية. يرجع رقم القيد أو None لو لا فروق بقيمة."""
    from .ledger import _ensure_account
    h = conn.execute("SELECT count_no, count_date, journal_entry_id FROM stock_counts WHERE count_id=?", (count_id,)).fetchone()
    if h is None:
        return None
    vals = [round((d or 0) * (c or 0), 2) for d, c in conn.execute(
        "SELECT diff, unit_cost FROM stock_count_lines WHERE count_id=?", (count_id,))]
    over, short = round(sum(v for v in vals if v > 0), 2), round(-sum(v for v in vals if v < 0), 2)
    eid = h[2]
    if over <= 0.005 and short <= 0.005:
        if eid:
            conn.execute("DELETE FROM journal_lines WHERE entry_id=?", (eid,))
            conn.execute("DELETE FROM journal_entries WHERE entry_id=?", (eid,))
            conn.execute("UPDATE stock_counts SET journal_entry_id=NULL WHERE count_id=?", (count_id,))
        return None
    stock, a_short, a_over = (_ensure_account(conn, k) for k in ("gl_acc_stock", "gl_acc_stock_short", "gl_acc_stock_over"))
    names = dict(conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_code IN (?,?,?)",
                              (stock, a_short, a_over)))
    desc = f"قيد آلي: تسوية جردية رقم {h[0]}"
    if eid:
        conn.execute("UPDATE journal_entries SET entry_date=?, description=? WHERE entry_id=?", (h[1], desc, eid))
        conn.execute("DELETE FROM journal_lines WHERE entry_id=?", (eid,))
    else:
        eid = conn.execute("INSERT INTO journal_entries (entry_date, description, source_type, source_id) VALUES (?,?,?,?)",
                           (h[1], desc, STOCK_COUNT_SOURCE, count_id)).lastrowid
        conn.execute("UPDATE stock_counts SET journal_entry_id=? WHERE count_id=?", (eid, count_id))
    lines = []
    if short > 0.005:
        lines += [(a_short, short, 0.0, "عجز / خسارة جردية"), (stock, 0.0, short, "تخفيض المخزون بالعجز")]
    if over > 0.005:
        lines += [(stock, over, 0.0, "زيادة المخزون بالفائض"), (a_over, 0.0, over, "زيادة جردية")]
    conn.executemany("INSERT INTO journal_lines (entry_id, account_code, account_name, debit, credit, memo) VALUES (?,?,?,?,?,?)",
                     [(eid, a, names[a], dr, cr, m) for a, dr, cr, m in lines])
    return eid


def refresh_stock_count_journals(conn, line_ids):
    """بعد إعادة احتساب المخزون: قيود التسويات التي تغيرت تكلفة بنودها."""
    ids = list(line_ids)
    cids = set()
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        cids.update(r[0] for r in conn.execute(f"SELECT DISTINCT count_id FROM stock_count_lines WHERE line_id IN "
                                               f"({','.join('?' * len(part))})", part))
    for cid in cids:
        post_stock_count_journal(conn, cid)


def repost_stock_counts(conn):
    for (cid,) in conn.execute("SELECT count_id FROM stock_counts").fetchall():
        post_stock_count_journal(conn, cid)


def list_stock_counts():
    with db() as conn:
        return [dict(id=r[0], no=r[1], date=r[2], notes=r[3] or "", entry_id=r[4], user=r[5] or "", items=r[6] or 0,
                     diffs=r[7] or 0, surplus=round(r[8] or 0.0, 2), shortage=round(r[9] or 0.0, 2))
                for r in conn.execute(
                    "SELECT h.count_id, h.count_no, h.count_date, h.notes, h.journal_entry_id, h.created_by, COUNT(l.line_id), "
                    "SUM(CASE WHEN ABS(l.diff)>0.0005 THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN l.diff>0 THEN ROUND(l.diff*l.unit_cost,2) ELSE 0 END), "
                    "SUM(CASE WHEN l.diff<0 THEN ROUND(-l.diff*l.unit_cost,2) ELSE 0 END) "
                    "FROM stock_counts h LEFT JOIN stock_count_lines l ON l.count_id=h.count_id GROUP BY h.count_id "
                    "ORDER BY h.count_date DESC, h.count_id DESC")]


def stock_count_lines(count_id):
    """[(الكود، الصنف، الوحدة، الدفتري، الفعلي، الفرق، التكلفة، قيمة الفرق)]"""
    with db() as conn:
        return [(*r, round((r[5] or 0) * (r[6] or 0), 2)) for r in conn.execute(
            "SELECT item_code, item_name, unit, book_qty, counted_qty, diff, unit_cost FROM stock_count_lines WHERE count_id=? "
            "ORDER BY line_id", (count_id,))]


def delete_stock_count(count_id):
    """إلغاء تسوية جردية: الكميات تعود للرصيد الدفتري ويُحذف قيدها (مسجل في سجل التدقيق). للمدير الرئيسي."""
    E.require_direct_edit("إلغاء تسوية جردية")
    with db() as conn:
        h = conn.execute("SELECT journal_entry_id FROM stock_counts WHERE count_id=?", (count_id,)).fetchone()
        if h is None:
            raise UserError("التسوية غير موجودة.")
        codes = [r[0] for r in conn.execute("SELECT item_code FROM stock_count_lines WHERE count_id=?", (count_id,))]
        if h[0]:
            conn.execute("DELETE FROM journal_lines WHERE entry_id=?", (h[0],))
            conn.execute("DELETE FROM journal_entries WHERE entry_id=?", (h[0],))
        conn.execute("DELETE FROM stock_count_lines WHERE count_id=?", (count_id,))
        conn.execute("DELETE FROM stock_counts WHERE count_id=?", (count_id,))
        E.recalc_items(conn, codes)


COUNT_COL = "الكمية الفعلية"


def build_stocktake_xlsx(path, hide_zero=True, as_of=None, codes=None):
    """قائمة جرد منسقة للطباعة (A4 بالعرض، من اليمين لليسار): الرصيد الدفتري + خانة الفعلي والفرق (معادلة) والملاحظات.
    codes: أكواد الأصناف المعروضة بعد البحث (None = الكل). يرجع عدد الأصناف."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    as_of = as_of or today()
    book = stock_on_date(as_of)
    with db() as conn:
        items = conn.execute("SELECT item_code, item_name, unit FROM inventory ORDER BY item_name, item_code").fetchall()
    only = None if codes is None else set(codes)
    items = [r for r in items if (only is None or r[0] in only) and not (hide_zero and abs(book[r[0]]) < 0.0005)]
    wb = Workbook()
    ws = wb.active
    ws.title = "قائمة الجرد"
    ws.sheet_view.rightToLeft = True
    thin = Side(style="thin", color="B8C2CC")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for i, (text, size) in enumerate(((E.company_name(), 14), ("قائمة جرد المخزون", 13),
                                      (f"الرصيد الدفتري في {as_of}   |   عدد الأصناف: {len(items)}", 10)), 1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=8)
        ws.cell(i, 1, text).font = Font(bold=size > 10, size=size)
        ws.cell(i, 1).alignment = center
    headers = ["م", "الكود", "الصنف", "الوحدة", "الرصيد الدفتري", COUNT_COL, "الفرق", "ملاحظات"]
    for j, text in enumerate(headers, 1):
        cell = ws.cell(5, j, text)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
        cell.alignment, cell.border = center, box
    for i, (code, name, unit) in enumerate(items, 1):
        r = 5 + i
        for j, v in enumerate((i, code, name, unit or "", book[code], None, f'=IF(F{r}="","",F{r}-E{r})', None), 1):
            cell = ws.cell(r, j)
            cell.value = v
            if j in (2, 3) and isinstance(v, str):
                cell.data_type = "s"   # نص دائماً: كود أو اسم يبدأ بعلامة = لا يُفسَّر معادلة
            cell.border = box
            cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True) if j in (3, 8) else center
            if j in (5, 6, 7):
                cell.number_format = "#,##0.000"
        ws.row_dimensions[r].height = 21
    last = 5 + len(items)
    ws.cell(last + 2, 2, "أمين المخزن: ......................      لجنة الجرد: ......................      "
                         "المراجع: ......................      التاريخ: ....../....../......")
    for col, w in zip("ABCDEFGH", (6, 15, 46, 9, 16, 16, 14, 26)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A6"
    ws.print_title_rows = "5:5"
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.oddFooter.center.text = "صفحة &P من &N"
    wb.save(path)
    return len(items)


def read_stocktake_xlsx(data):
    """قراءة قائمة الجرد بعد تعبئة «الكمية الفعلية»: {الكود: الكمية}. الخانات الفارغة تُتجاهل (لم تُجرد)."""
    import io

    from openpyxl import load_workbook
    try:
        ws = load_workbook(io.BytesIO(data), data_only=True, read_only=True).worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
    except Exception as e:  # noqa: BLE001
        raise UserError("تعذرت قراءة الملف. ارفع قائمة الجرد Excel التي صدّرتها من البرنامج.") from e
    hdr = next((i for i, r in enumerate(rows) if r and "الكود" in r and COUNT_COL in r), None)
    if hdr is None:
        raise UserError(f"الملف لا يحتوي عمودي «الكود» و«{COUNT_COL}».")
    ic, iq = rows[hdr].index("الكود"), rows[hdr].index(COUNT_COL)
    out = {}
    for n, r in enumerate(rows[hdr + 1:], hdr + 2):
        if len(r) <= max(ic, iq) or r[ic] is None or r[iq] is None or str(r[iq]).strip() == "":
            continue
        q = _num(E.normalize_digits(str(r[iq])).replace(",", ""), None)
        if q is None or q < 0:
            raise UserError(f"السطر {n}: الكمية الفعلية «{r[iq]}» غير صحيحة.")
        code = r[ic]
        out[str(int(code)) if isinstance(code, float) and code == int(code) else str(code).strip()] = q
    if not out:
        raise UserError("لا توجد كميات فعلية معبأة في الملف.")
    return out


# ============================================================
# 🔒 الإغلاق اليومي للخزينة
# ============================================================
def close_cash_day(closure_date=None, notes=""):
    """إقفال حركة الخزينة والبنوك حتى نهاية اليوم المحدد وحفظ أرصدة كل حساب. بعدها تُسجَّل السندات بتاريخ اليوم التالي."""
    require_perm("closure", "الإغلاق اليومي للخزينة")
    d = _iso(closure_date or today(), "تاريخ الإغلاق")
    if d > today():
        raise UserError("لا يمكن إغلاق يوم لم يأتِ بعد.")
    with db() as conn:
        last = E.last_cash_closure(conn)
        if last and d <= last:
            raise UserError(f"الخزينة مغلقة بالفعل حتى {last}.")
        moves = E.cash_movements(conn, d, d)
        det = [dict(account=a, opening=round(v[0], 2), receipts=round(v[1], 2), payments=round(v[2], 2),
                    closing=round(v[0] + v[1] - v[2], 2)) for a, v in moves.items()]
        tot = [round(sum(x[k] for x in det), 2) for k in ("opening", "receipts", "payments", "closing")]
        conn.execute("INSERT INTO cash_closures (closure_date, opening, receipts, payments, closing, details, notes, closed_by) "
                     "VALUES (?,?,?,?,?,?,?,?)", (d, *tot, json.dumps(det, ensure_ascii=False), (notes or "").strip(),
                                                  current_user_name()))
        nxt = E.cash_work_date(conn)
    return dict(date=d, opening=tot[0], receipts=tot[1], payments=tot[2], closing=tot[3], details=det, next_day=nxt)


def reopen_cash_day():
    """إعادة فتح آخر يوم مغلق (المدير الرئيسي فقط). يرجع تاريخه."""
    E.require_direct_edit("إعادة فتح يوم الخزينة")
    with db() as conn:
        last = E.last_cash_closure(conn)
        if not last:
            raise UserError("لا يوجد يوم مغلق.")
        conn.execute("DELETE FROM cash_closures WHERE closure_date=?", (last,))
    return last


def list_cash_closures(limit=60):
    """سجل الإغلاقات + الرصيد الحالي لنفس اليوم (يختلف لو عُدّل سند قديم بعد الإغلاق)."""
    with db() as conn:
        rows = conn.execute("SELECT closure_date, opening, receipts, payments, closing, details, COALESCE(notes,''), "
                            "COALESCE(closed_by,''), closed_at FROM cash_closures ORDER BY closure_date DESC LIMIT ?",
                            (limit,)).fetchall()
        return [dict(date=r[0], opening=r[1], receipts=r[2], payments=r[3], closing=r[4], details=json.loads(r[5] or "[]"),
                     notes=r[6], user=r[7], at=r[8], now=round(sum(E.cash_balances(conn, r[0]).values()), 2)) for r in rows]


# ============================================================
# 🚫 إلغاء إشعار الخصم
# ============================================================
def can_cancel_discount(kind, user=None):
    """المدير، أو مستخدم مُنح صراحةً صلاحية الإلغاء لهذا النوع."""
    return E.has_explicit_perm("sales.discount_cancel" if kind == "sales" else "purchase.discount_cancel", user)


def _discount_family(conn, d):
    """الإشعار المستورد المقسّم على فواتير (رقم/1، رقم/2 …) إشعار واحد: يُلغى بكل أجزائه."""
    did = d["discount_id"]
    role = "customer" if d["kind"] == "sales" else "supplier"
    m = E._safe_rows(conn, "SELECT party_code FROM hw_import_map WHERE role=? AND target IN ('post_discounts','post_discounts-base') "
                           "AND target_id=? LIMIT 1", (role, did))
    if not m:
        return [did], False
    base = str(d["discount_no"]).split("/")[0]
    ids = {did} | {r[0] for r in conn.execute(
        "SELECT DISTINCT d.discount_id FROM post_discounts d JOIN hw_import_map m ON m.target_id=d.discount_id "
        "AND m.target IN ('post_discounts','post_discounts-base') AND m.role=? AND m.party_code=? "
        "WHERE d.kind=? AND d.party_code=? AND (d.discount_no=? OR substr(d.discount_no,1,?)=?)",
        (role, m[0][0], d["kind"], d["party_code"], base, len(base) + 1, base + "/"))}
    return sorted(ids), True


def cancel_post_discount(discount_id, reason):
    """إلغاء إشعار خصم (مرفوض من المدير مثلاً): يُزال أثره من رصيد الطرف وكشفه والفاتورة والضريبة والمخزون والقيد، ويُحفظ في
    سجل الإشعارات الملغاة بالسبب والمستخدم. الإشعار المستورد لا يعود عند رفع الملفات مرة أخرى. يرجع (الأرقام، الإجمالي)."""
    reason = (reason or "").strip()
    if not reason:
        raise UserError("اكتب سبب الإلغاء.")
    with db() as conn:
        d = E._discount_row(conn, discount_id)
        if d is None:
            raise UserError("الإشعار غير موجود (ربما أُلغي).")
        if not can_cancel_discount(d["kind"]):
            raise UserError("ليس لديك صلاحية إلغاء إشعارات الخصم. راجع مدير النظام.")
        if E.period_is_closed(d["discount_date"]) and not E.is_direct_editor():
            raise UserError(f"الإشعار مسجل بيوم مغلق ({d['discount_date']}). يلغيه المدير الرئيسي.")
        ids, imported = _discount_family(conn, d)
        docs = [E._discount_row(conn, i) for i in ids]
        for x in docs:
            if x["invoice_id"] and E.invoice_returns(conn, x["kind"], x["invoice_id"]):
                raise UserError("فاتورة هذا الإشعار عليها مرتجع محسوب بصافيها بعد الخصم. احذف المرتجع، ثم ألغِ الإشعار، "
                                "ثم أعد تسجيل المرتجع.")
        codes = []
        for x in docs:
            c, i = FLOW[x["kind"]], x["discount_id"]
            inv = conn.execute(f"SELECT COALESCE(invoice_no, {c['iid']}) FROM {c['inv']} WHERE {c['iid']}=?",
                               (x["invoice_id"],)).fetchone() if x["invoice_id"] else None
            conn.execute("INSERT INTO cancelled_discounts (discount_no, kind, discount_date, party_code, party_name, invoice_no, "
                         "subtotal, vat_amount, total_amount, original_reason, cancel_reason, cancelled_by) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (x["discount_no"], x["kind"], x["discount_date"], x["party_code"], x["party_name"],
                          str(inv[0]) if inv else "", x["subtotal"], x["vat_amount"], x["total_amount"], x["reason"], reason,
                          current_user_name()))
            codes += [r[0] for r in conn.execute("SELECT item_code FROM post_discount_lines WHERE discount_id=?", (i,))]
            conn.execute("DELETE FROM journal_lines WHERE entry_id IN (SELECT entry_id FROM journal_entries WHERE source_type=? "
                         "AND source_id=?)", (E.DISC_SOURCE, i))
            conn.execute("DELETE FROM journal_entries WHERE source_type=? AND source_id=?", (E.DISC_SOURCE, i))
            conn.execute("DELETE FROM post_discount_lines WHERE discount_id=?", (i,))
            conn.execute("DELETE FROM post_discounts WHERE discount_id=?", (i,))
            E._delete_doc_attachments(conn, "discount", i)
            if x["invoice_id"]:
                refresh_invoice_paid(conn, x["kind"], x["invoice_id"])
        if codes:
            E.recalc_items(conn, codes, allow_negative=True)
        if imported:   # سطر الإشعار الأصلي يبقى في سجل الاستيراد (فلا يُستورد ثانية)، وأجزاؤه تُحذف
            q = ",".join("?" * len(ids))
            conn.execute(f"DELETE FROM hw_import_map WHERE doc_type='CRED-SPLIT' AND target IN ('post_discounts',"
                         f"'post_discounts-base') AND target_id IN ({q})", ids)
            E.resync_hw_period(conn)
    return [x["discount_no"] for x in docs], round(sum(x["total_amount"] for x in docs), 2)


def list_cancelled_discounts(kind=None):
    """[(رقم الإشعار، النوع، تاريخه، الكود، الطرف، الفاتورة، الإجمالي، سبب الإلغاء، ألغاه، وقت الإلغاء)]"""
    with db() as conn:
        return conn.execute("SELECT discount_no, kind, discount_date, party_code, party_name, invoice_no, total_amount, "
                            "cancel_reason, COALESCE(cancelled_by,''), cancelled_at FROM cancelled_discounts "
                            + ("WHERE kind=? " if kind else "") + "ORDER BY cancel_id DESC", (kind,) if kind else ()).fetchall()


# ============================================================
# 🏷️ حالة كل حركة في كشف الحساب
# ============================================================
ST_PAID, ST_PARTIAL, ST_OPEN = "مسددة بالكامل", "مسدد جزئي", "مفتوحة"
ST_ADVANCE = "دفعة مقدمة / تحت الحساب"


def statement_statuses(keys):
    """حالة كل سطر في كشف الحساب بترتيب مفاتيحه (fetch_partner_statement with_keys): حالة سداد الفاتورة، وربط السند
    والإشعار والمرتجع بفاتورة. الحالة لحظية حتى الآن."""
    ids = defaultdict(set)
    for k in keys:
        if k:
            ids[k[0]].add(k[1])
    info = {}

    def each(conn, sql, values, extra=()):
        values = list(values)
        for i in range(0, len(values), 500):
            part = values[i:i + 500]
            yield from conn.execute(sql.format(",".join("?" * len(part))), (*extra, *part))

    with db() as conn:
        for kind, c in FLOW.items():
            for i, total, paid, cred in each(conn, f"SELECT h.{c['iid']}, h.total_amount, h.paid_amount, (SELECT "
                                                   f"COALESCE(SUM(total_amount),0) FROM v_invoice_credits WHERE kind=? AND "
                                                   f"invoice_id=h.{c['iid']}) FROM {c['inv']} h WHERE h.{c['iid']} IN ({{}})",
                                             ids[kind], (kind,)):
                rem = round((total or 0) - (paid or 0) - (cred or 0), 2)
                done = round((paid or 0) + (cred or 0), 2)
                info[(kind, i)] = ST_PAID if rem <= 0.005 else (
                    f"{ST_PARTIAL} (متبقي {fmt(rem)})" if done > 0.005 else ST_OPEN)
        for i, at, amt, typ, used, is_c, is_s in each(
                conn, "SELECT t.trans_id, COALESCE(t.alloc_type,''), t.amount, t.trans_type, (SELECT COALESCE(SUM(a.amount),0) "
                      "FROM advance_allocations a WHERE a.trans_id=t.trans_id), COALESCE(b.is_customer,0), "
                      "COALESCE(b.is_supplier,0) FROM cash_transactions t LEFT JOIN business_partners b "
                      "ON b.partner_code=t.party_code WHERE t.trans_id IN ({})", ids["cash"]):
            free = round(amt - used, 2)
            if at or free <= 0.005:
                s = "مربوطة بفاتورة"
            elif (typ == "صرف" and is_c and not is_s) or (typ == "قبض" and is_s and not is_c):
                s = "رد مبلغ غير مربوط بفاتورة"
            elif used > 0.005:
                s = f"مربوطة جزئياً ({fmt(free)} تحت الحساب)"
            else:
                s = ST_ADVANCE
            info[("cash", i)] = s
        for i, inv in each(conn, "SELECT discount_id, invoice_id FROM post_discounts WHERE discount_id IN ({})", ids["discount"]):
            info[("discount", i)] = "مربوط بفاتورة" if inv else "تحت الحساب (غير مربوط بفاتورة)"
        for i, inv in each(conn, "SELECT return_id, invoice_id FROM returns_invoices WHERE return_id IN ({})", ids["return"]):
            info[("return", i)] = "مربوط بفاتورة" if inv else "تحت الحساب (غير مربوط بفاتورة)"
    return [info.get(tuple(k), "") if k else "" for k in keys]


def rep_open_all(p):
    """الفواتير المفتوحة والمسددة جزئياً للعملاء والموردين معاً + الدفعات المقدمة غير المربوطة بفاتورة."""
    d_to = p.get("d_to") or today()
    rows, sums = [], defaultdict(float)
    for kind, who in (("sales", "عميل"), ("purchase", "مورد")):
        for no, d, code, name, total, cash, alloc, cred, rem, status, age, _adv in open_invoices_rows(kind, d_to):
            rows.append((who, no, d, code, name, total, round(cash + alloc + cred, 2), rem, None,
                         ST_PARTIAL if status == "مسددة جزئياً" else ST_OPEN, age))
            sums[who] += rem
        for a in list_advances(kind=kind):
            if a["date"] <= d_to:
                age = (datetime.strptime(d_to, "%Y-%m-%d") - datetime.strptime(a["date"], "%Y-%m-%d")).days
                rows.append((who, f"سند-{a['trans_id']}", a["date"], a["party_code"], a["party_name"], a["amount"],
                             a["allocated"], None, a["available"], ST_ADVANCE, age))
                sums[who + "+"] += a["available"]
    cols = [("النوع", "t"), ("رقم المستند", "t"), ("التاريخ", "t"), ("الكود", "t"), ("الطرف", "t"), ("الإجمالي", "m"),
            ("المسدد / المسوّى", "m"), ("المتبقي على الفاتورة", "m"), ("دفعة غير مربوطة", "m"), ("الحالة", "t"),
            ("العمر (يوم)", "i")]
    total = ("", "الإجمالي", "", "", f"{len(rows)} سطر", None, None, sum(r[7] or 0 for r in rows),
             sum(r[8] or 0 for r in rows), "", None)
    notes = [f"العملاء: متبقي فواتير {fmt(sums['عميل'])} ر.س، ودفعات غير مربوطة {fmt(sums['عميل+'])} ر.س",
             f"الموردون: متبقي فواتير {fmt(sums['مورد'])} ر.س، ودفعات غير مربوطة {fmt(sums['مورد+'])} ر.س",
             "الفواتير المسددة بالكامل لا تظهر. الحالة لحظية؛ «حتى تاريخ» يحدد المستندات حتى ذلك اليوم وعمرها."]
    return Report("الفواتير المفتوحة والمسددة جزئياً (عملاء وموردون)", cols, rows, total, notes, f"حتى {d_to}")


def _register():
    if "open_all" in REPORT_INDEX:
        return
    title = "الفواتير المفتوحة والمسددة جزئياً (عملاء وموردون)"
    desc = "الفواتير غير المسددة بالكامل للطرفين في جدول واحد، مع الدفعات المقدمة / تحت الحساب غير المربوطة بفاتورة."
    next(items for t, items in REPORT_CATALOG if "الذمم" in t).append(("open_all", title, rep_open_all, desc))
    REPORT_INDEX["open_all"] = (title, rep_open_all, desc)
    REPORT_GROUP_OF["open_all"] = "reports.debts"
    REPORT_FIN_REQUIRES["open_all"] = ("sales.customer_fin", "purchase.supplier_fin")


_register()


# ============================================================
# 🛒 مؤشرات الصنف عند الشراء + البيانات الأساسية للطرف
# ============================================================
def item_purchase_info(code):
    """dict(qty, unit, avg, last, last_date, last_party, last_src): آخر تكلفة من أحدث استلام/فاتورة شراء بالنظام، وإلا آخر سعر
    شراء مستورد. last=None لو لا يوجد سعر سابق."""
    with db() as conn:
        r = conn.execute("SELECT quantity, unit, cost_price, last_purchase_price FROM inventory WHERE item_code=?",
                         (code,)).fetchone()
        if r is None:
            return None
        m = conn.execute("SELECT unit_cost, mdate, party FROM v_stock_in WHERE item_code=? AND unit_cost > 0 "
                         "ORDER BY mdate DESC, created_at DESC LIMIT 1", (code,)).fetchone()
        hw = None if m else (E._safe_rows(conn, "SELECT MAX(move_date) FROM hw_item_history WHERE item_code=? AND "
                                                "move_type='G.Rec.'", (code,)) or [(None,)])[0][0]
    last = m[0] if m else (r[3] or None)
    return dict(qty=r[0] or 0.0, unit=r[1] or "", avg=r[2] or 0.0, last=last, last_date=(m[1] if m else hw) if last else None,
                last_party=m[2] if m else "", last_src="system" if m else ("import" if last else ""))


def partner_basics(code):
    with db() as conn:
        r = conn.execute("SELECT partner_code, name, COALESCE(phone,''), COALESCE(email,''), COALESCE(address,''), "
                         "COALESCE(cr_number,''), COALESCE(vat_number,''), is_customer, is_supplier, COALESCE(rep_name,'') "
                         "FROM business_partners WHERE partner_code=?", (code,)).fetchone()
        if r is None:
            raise UserError("الطرف غير موجود.")
        first = min((x[0] for x in (conn.execute("SELECT MIN(invoice_date) FROM sales_invoices WHERE customer_code=?", (code,)).fetchone(),
                                    conn.execute("SELECT MIN(purchase_date) FROM purchase_invoices WHERE supplier_code=?",
                                                 (code,)).fetchone()) if x[0]), default=None)
    return dict(zip(("code", "name", "phone", "email", "address", "cr", "vat", "is_customer", "is_supplier", "rep"), r),
                first_invoice=first)


def update_partner_basics(code, name, phone="", email="", address="", cr="", vat="", rep="", rep_date=None):
    """تعديل البيانات الأساسية والمندوب من المعاينة السريعة. لا يدمج الأطراف ولا يغيّر الأرصدة.
    تكرار الاسم يُفحص فقط لو تغيّر الاسم (أسماء مكررة قائمة لا تمنع تعديل الهاتف)."""
    old = partner_basics(code)
    u = E._CURRENT_PERMS.get()
    pages = [p for p, f in (("customers", "is_customer"), ("suppliers", "is_supplier")) if old[f]] or ["customers"]
    if u is not None and not any(E.user_can(u, p) for p in pages):
        require_perm(pages[0], "تعديل بيانات الطرف")
    name = E.clean_name(name or "")
    if not name:
        raise UserError("الاسم مطلوب.")
    vat = E.normalize_digits(vat or "").replace(" ", "").strip()
    with db() as conn:
        if E.norm_name(name) != E.norm_name(old["name"]):
            for c_, n_ in conn.execute("SELECT partner_code, name FROM business_partners WHERE partner_code != ? AND "
                                       "((is_customer=1 AND ?=1) OR (is_supplier=1 AND ?=1))",
                                       (code, old["is_customer"], old["is_supplier"])):
                if E.norm_name(n_) == E.norm_name(name):
                    raise UserError(f"الاسم مستخدم بالفعل (الكود {c_}).")
        conn.execute("UPDATE business_partners SET name=?, phone=?, email=?, address=?, cr_number=?, vat_number=? "
                     "WHERE partner_code=?", (name, (phone or "").strip(), (email or "").strip(), (address or "").strip(),
                                              (cr or "").strip(), vat, code))
        changed = E.set_partner_rep(conn, code, rep or "", rep_date, current_user_name())
    return changed
