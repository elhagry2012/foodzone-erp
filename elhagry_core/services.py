# -*- coding: utf-8 -*-
"""
فواتير الخدمات من الموردين (إيجار مخزن، إيجار عربيات/نقل، صيانة، أي خدمة أخرى).

المسار:
    فاتورة خدمة مباشرة            ← فاتورة مشتريات نوعها «خدمة» مباشرة
    أمر توريد نوعه «خدمة»          ← يتخطى الاستلام المخزني ← فاتورة الخدمة من الأمر
لا حركة مخزنية ولا أثر على كارت الصنف: البنود حسابات مصروفات (لا أصناف) في جدول purchase_service_lines.

الفاتورة تُحفظ في purchase_invoices نفسها (invoice_kind = 'service')، فتظهر تلقائياً في كشف حساب المورد،
والفواتير المفتوحة / المسددة جزئياً وقت السداد من الخزينة، والمقاصة للأطراف المشتركة، وأعمار الديون.
الترحيل (ledger._post_purchase_invoice): من ح/ المصروف المختار (لكل بند) + ح/ ضريبة المدخلات  إلى ح/ المورد.
وتدخل المصروفات في قائمة الدخل التحليلية (expense_breakdown / expense_groups) وقوائم IFRS من الدفتر العام.
"""
from . import engine as E
from .engine import UserError, VAT_RATE, db, next_serial, require_perm, TYPE_EXP

SERVICE = "service"
SERVICE_SOURCE = "خدمة"


def expense_accounts():
    """كل حسابات المصروفات الفرعية في الدليل [(الكود، الاسم)] (القائمة التي يختار منها المستخدم نوع الخدمة)."""
    with db() as conn:
        return conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_type=? "
                            "AND COALESCE(is_group,0)=0 ORDER BY account_code", (TYPE_EXP,)).fetchall()


def service_accounts():
    """حسابات بنود فاتورة الخدمة: المصروفات + حسابات الأصول (12xxx، فيُضاف الأصل لسجل الأصول تلقائياً)."""
    from .assets import asset_accounts
    return expense_accounts() + asset_accounts()


def _prepare(conn, lines):
    """بنود الخدمة: [dict(account, description, amount, vat=True)] ← بنود محسوبة بالضريبة والاسم من الدليل."""
    out = []
    for i, ln in enumerate(lines or [], 1):
        acc = (ln.get("account") or "").strip()
        amt = round(float(ln.get("amount") or 0), 2)
        if not acc and amt <= 0.005:
            continue
        r = conn.execute("SELECT account_name, account_type, COALESCE(is_group,0) FROM chart_of_accounts WHERE account_code=?",
                         (acc,)).fetchone()
        if r is None:
            raise UserError(f"البند {i}: اختر حساب المصروف.")
        if r[2] or not (r[1] == TYPE_EXP or (r[1] == E.TYPE_ASSET and acc.startswith("12"))):
            raise UserError(f"البند {i}: الحساب {acc} ليس حساب مصروف أو أصل ثابت فرعياً.")
        if amt <= 0.005:
            raise UserError(f"البند {i}: أدخل قيمة الخدمة قبل الضريبة.")
        vat = round(amt * VAT_RATE, 2) if ln.get("vat", True) else 0.0
        out.append(dict(account=acc, name=r[0], description=(ln.get("description") or "").strip() or r[0],
                        subtotal=amt, vat=vat, total=round(amt + vat, 2)))
    if not out:
        raise UserError("أضف بند خدمة واحداً على الأقل (حساب المصروف + القيمة).")
    return out


def _insert_lines(conn, lines, purchase_id=None, order_id=None):
    for ln in lines:
        conn.execute("INSERT INTO purchase_service_lines (purchase_id, order_id, account_code, account_name, description, "
                     "subtotal, vat_amount, total_amount) VALUES (?,?,?,?,?,?,?,?)",
                     (purchase_id, order_id, ln["account"], ln["name"], ln["description"], ln["subtotal"], ln["vat"],
                      ln["total"]))


def create_service_order(o_date, party, lines, notes="", expected=None, rep=""):
    """أمر توريد نوعه «خدمة»: بنود مصروفات بلا أصناف ولا استلام مخزني. يرجع رقم الأمر."""
    require_perm("purchase.orders_create", "إنشاء أمر شراء")
    if not party or not party[0]:
        raise UserError("اختر المورد.")
    with db() as conn:
        ls = _prepare(conn, lines)
        sub, vat = round(sum(l["subtotal"] for l in ls), 2), round(sum(l["vat"] for l in ls), 2)
        rep = E.ensure_rep(conn, rep)
        oid = conn.execute("INSERT INTO purchase_orders (order_date, expected_date, supplier_code, supplier_name, purchase_rep, "
                           "subtotal, vat_amount, total_amount, notes, order_kind) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (o_date, expected, party[0], party[1], rep, sub, vat, round(sub + vat, 2), notes, SERVICE)).lastrowid
        _insert_lines(conn, ls, order_id=oid)
    return oid


def service_orders(status_open=True):
    """أوامر الخدمة: [dict(order_id, date, code, name, total, status)] (المفتوحة فقط افتراضياً)."""
    sql = ("SELECT order_id, order_date, supplier_code, supplier_name, total_amount, status FROM purchase_orders "
           "WHERE order_kind=?" + (" AND status NOT IN ('مفوتر','ملغي','مغلق')" if status_open else "") + " ORDER BY order_id DESC")
    with db() as conn:
        return [dict(order_id=r[0], date=r[1], code=r[2], name=r[3], total=r[4], status=r[5])
                for r in conn.execute(sql, (SERVICE,))]


def service_lines(purchase_id=None, order_id=None):
    """بنود الخدمة لفاتورة أو أمر: [(الحساب، اسم الحساب، البيان، قبل الضريبة، الضريبة، الإجمالي)]."""
    col, key = ("purchase_id", purchase_id) if purchase_id is not None else ("order_id", order_id)
    with db() as conn:
        return conn.execute(f"SELECT account_code, account_name, COALESCE(description,''), subtotal, vat_amount, total_amount "
                            f"FROM purchase_service_lines WHERE {col}=? ORDER BY line_id", (key,)).fetchall()


def is_service_invoice(conn, purchase_id):
    r = conn.execute("SELECT COALESCE(invoice_kind,'') FROM purchase_invoices WHERE purchase_id=?", (purchase_id,)).fetchone()
    return bool(r and r[0] == SERVICE)


def save_service_invoice(inv_date, party=None, lines=None, notes="", supplier_ref="", order_id=None):
    """فاتورة خدمة من المورد (مباشرة، أو من أمر خدمة order_id ببنوده). لا تمس المخزن.
    يرجع (رقم الفاتورة الداخلي، الإجمالي)."""
    require_perm("purchase.invoices", "تسجيل فاتورة مورد")
    if not E.parse_date(inv_date or ""):
        raise UserError("تاريخ الفاتورة غير صحيح.")
    user = E._CURRENT_PERMS.get()
    if E.period_is_closed(inv_date) and user and not user.get("is_admin"):
        raise UserError("هذا التاريخ مغلق بالإغلاق اليومي. التسجيل فيه للمدير فقط.")
    with db() as conn:
        rep = ""
        if order_id is not None:
            o = conn.execute("SELECT supplier_code, supplier_name, status, COALESCE(order_kind,''), COALESCE(purchase_rep,'') "
                             "FROM purchase_orders WHERE order_id=?", (order_id,)).fetchone()
            if o is None or o[3] != SERVICE:
                raise UserError("أمر الخدمة غير موجود.")
            if o[2] in ("مفوتر", "ملغي", "مغلق"):
                raise UserError(f"أمر الخدمة رقم {order_id} حالته «{o[2]}» ولا يمكن فوترته.")
            party, rep = (o[0], o[1]), o[4]
            if not lines:
                lines = [dict(account=a, description=d, amount=s, vat=v > 0.005)
                         for a, _n, d, s, v, _t in conn.execute(
                             "SELECT account_code, account_name, description, subtotal, vat_amount, total_amount "
                             "FROM purchase_service_lines WHERE order_id=? ORDER BY line_id", (order_id,))]
        if not party or not party[0]:
            raise UserError("اختر المورد.")
        ls = _prepare(conn, lines)
        sub, vat = round(sum(l["subtotal"] for l in ls), 2), round(sum(l["vat"] for l in ls), 2)
        total = round(sub + vat, 2)
        iid = conn.execute("INSERT INTO purchase_invoices (order_id, purchase_date, supplier_code, supplier_name, purchase_rep, "
                           "subtotal, vat_amount, total_amount, notes, source_type, supplier_ref, invoice_no, invoice_kind) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (order_id, inv_date, party[0], party[1], rep, sub, vat, total, notes, SERVICE_SOURCE, supplier_ref,
                            next_serial(conn, "purchase_invoice"), SERVICE)).lastrowid
        _insert_lines(conn, ls, purchase_id=iid)
        if order_id is not None:
            conn.execute("UPDATE purchase_orders SET status='مفوتر' WHERE order_id=?", (order_id,))
    return iid, total
