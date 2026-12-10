# -*- coding: utf-8 -*-
"""
سجل التدقيق والرقابة الداخلية (Audit Log).

- كل تعديل أو حذف على المستندات والبيانات الأساسية يُسجَّل تلقائياً بمشغلات SQLite (Triggers)، فلا يمكن لأي شاشة
  (سطح المكتب أو الويب) أو أي كود أن يعدّل/يحذف دون أن يُسجَّل: اسم المستخدم، التوقيت، الواجهة، نوع المستند ورقمه،
  القيم قبل التعديل وبعده، والحقول التي تغيّرت.
- بنود المستندات المركبة (بنود الفواتير وأسطر القيود) تُسجَّل كلقطة كاملة قبل/بعد من المحرك نفسه (audit_event).
- السجل غير قابل للتعديل أو الحذف: مشغلات تمنع UPDATE و DELETE على الجدول نفسه. الاستثناء الوحيد: سطر «معلّق»
  كتبه مشغّل في المعاملة الجارية (بلا بصمة بعد) يُختم مرة واحدة قبل الحفظ (المستخدم والواجهة والوقت والبصمة فقط).
- المشغلات لا تستدعي أي دالة مسجلة من بايثون (غير مدعومة في libSQL/Turso): seal_pending يختم من بايثون.
- سلسلة بصمات SHA-256 (كل سطر يحمل بصمة السطر السابق): أي تلاعب خارجي بالملف (حذف/تعديل سطر أو إسقاط المشغلات)
  يكشفه verify_audit_chain().
"""
import hashlib
import json
import sqlite3
from datetime import datetime

from . import engine as E
from .engine import db, Report

# جدول السجل وفهارسه: كل عبارة تُنفَّذ وحدها (لا executescript) فتعمل بنفس الشكل على SQLite و libSQL/Turso
AUDIT_TABLE_SQL = (
    """CREATE TABLE IF NOT EXISTS audit_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at TEXT NOT NULL,
    username TEXT,
    source TEXT,
    action TEXT NOT NULL,
    doc_type TEXT,
    table_name TEXT,
    doc_ref TEXT,
    old_values TEXT,
    new_values TEXT,
    changed_fields TEXT,
    row_hash TEXT
)""",
    "CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(logged_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_log(table_name, doc_ref)",
    "CREATE INDEX IF NOT EXISTS idx_audit_pending ON audit_log(log_id) WHERE row_hash IS NULL",
)
# مشغلا حماية السجل (منع التعديل والحذف)، بالاسم ← نص الإنشاء
GUARD_TRIGGERS = {
    "audit_log_no_update": (
        "CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log "
        "WHEN OLD.row_hash IS NOT NULL OR NEW.log_id IS NOT OLD.log_id OR NEW.action IS NOT OLD.action "
        "OR NEW.doc_type IS NOT OLD.doc_type OR NEW.table_name IS NOT OLD.table_name OR NEW.doc_ref IS NOT OLD.doc_ref "
        "OR NEW.old_values IS NOT OLD.old_values OR NEW.new_values IS NOT OLD.new_values "
        "OR NEW.changed_fields IS NOT OLD.changed_fields OR NEW.row_hash IS NULL "
        "BEGIN SELECT RAISE(ABORT, 'سجل التدقيق غير قابل للتعديل'); END"),
    "audit_log_no_delete": (
        "CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log "
        "BEGIN SELECT RAISE(ABORT, 'سجل التدقيق غير قابل للحذف'); END"),
}
# أخطاء آخر تهيئة للمشغلات [(الاسم، الرسالة)]: مشغّل لم يُنشأ على هذه القاعدة (مثلاً عدم توافق في Turso) لا يوقف
# التشغيل؛ يُسجَّل هنا وفي سجل الأخطاء المحلي ويظهر في فحص سلامة البيانات.
TRIGGER_ERRORS = []

ACT_UPDATE, ACT_DELETE, ACT_EVENT = "تعديل", "حذف", "حدث إداري"

# الجدول ← (اسم المستند، تعبير الرقم المرجعي، أعمدة لا تُعد تعديلاً إدارياً (تتغير آلياً)، أعمدة تُخفى قيمتها، شرط إضافي)
AUDITED = {
    "sales_invoices": ("فاتورة مبيعات", "COALESCE(R.invoice_no, R.invoice_id)", {"paid_amount", "status"}, set(), None),
    "purchase_invoices": ("فاتورة مشتريات", "COALESCE(R.invoice_no, R.purchase_id)", {"paid_amount", "status"}, set(), None),
    "returns_invoices": ("مرتجع", "R.return_id", set(), set(), None),
    "cash_transactions": ("سند قبض/صرف", "R.trans_id", set(), set(), None),
    "journal_entries": ("قيد يومية", "R.entry_id", set(), set(), "R.source_type IS NULL"),
    "post_discounts": ("خصم لاحق / إشعار دائن", "COALESCE(R.discount_no, R.discount_id)",
                       {"journal_entry_id", "stock_applied"}, set(), None),
    "sales_orders": ("أمر بيع", "R.order_id", {"status"}, set(), None),
    "purchase_orders": ("أمر شراء", "R.order_id", {"status"}, set(), None),
    "sales_order_lines": ("بند أمر بيع", "R.order_id || '/' || R.line_id", {"delivered_qty", "invoiced_qty"}, set(), None),
    "purchase_order_lines": ("بند أمر شراء", "R.order_id || '/' || R.line_id", {"received_qty", "invoiced_qty"}, set(), None),
    "sales_deliveries": ("إذن تسليم", "R.delivery_id", {"invoice_id"}, set(), None),
    "purchase_receipts": ("إذن استلام", "R.receipt_id", {"invoice_id"}, set(), None),
    "sales_delivery_lines": ("بند إذن تسليم", "R.delivery_id || '/' || R.line_id", {"unit_cost"}, set(), None),
    "purchase_receipt_lines": ("بند إذن استلام", "R.receipt_id || '/' || R.line_id", set(), set(), None),
    "business_partners": ("عميل / مورد", "R.partner_code", set(), set(), None),
    "inventory": ("صنف", "R.item_code", {"quantity", "cost_price"}, set(), None),
    "fixed_assets": ("أصل ثابت", "R.asset_code", set(), set(), None),
    "chart_of_accounts": ("حساب بالدليل", "R.account_code", {"is_group"}, set(), None),
    "users": ("مستخدم", "R.username", {"failed_attempts", "locked_until", "last_login"}, {"password_hash"}, None),
    "sales_reps": ("مندوب", "COALESCE(R.rep_code, R.name)", set(), set(), None),
    "company_profile": ("بيانات المنشأة", "R.id", set(), set(), None),
    "cash_closures": ("إغلاق يومي للخزينة", "R.closure_date", set(), set(), None),
    "stock_counts": ("تسوية جردية", "R.count_no", {"journal_entry_id"}, set(), None),
    "stock_count_lines": ("بند تسوية جردية", "R.count_id || '/' || R.item_code", {"unit_cost"}, set(), None),
    "daily_closures": ("إغلاق يومي", "R.closure_date", set(), set(), None),
    "attachments": ("مرفق", "R.doc_type || '#' || R.doc_id || ' ' || R.file_name", set(), {"data"}, None),
    "budgets": ("موازنة تقديرية", "R.period || ' ' || R.line_key", set(), set(), None),
    "sequences": ("تسلسل ترقيم", "R.name", {"next_value"}, set(), None),
}
SECRET_TEXT = "*** (مخفي)"


def _hash(prev, payload):
    return hashlib.sha256(((prev or "") + "|" + (payload or "")).encode("utf-8")).hexdigest()


def _sql_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _json_expr(alias, cols, secret):
    parts = []
    for c in cols:
        if c in secret:
            parts.append(f"{_sql_quote(c)}, CASE WHEN {alias}.{c} IS NULL THEN NULL ELSE {_sql_quote(SECRET_TEXT)} END")
        else:
            parts.append(f"{_sql_quote(c)}, {alias}.{c}")
    return f"json_object({', '.join(parts)})" if parts else "'{}'"


def _norm_sql(sql):
    return " ".join((sql or "").split()).rstrip(";").strip()


def _record_error(name, exc):
    TRIGGER_ERRORS.append((name, str(exc)[:300]))
    try:
        E.log_error(exc, f"audit trigger {name}")
    except Exception:  # noqa: BLE001  التسجيل لا يوقف التهيئة أبداً
        pass


def _existing_triggers(conn):
    try:
        return {n: q for n, q in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'")}
    except Exception as e:  # noqa: BLE001
        _record_error("sqlite_master", e)
        return {}


def _ensure_trigger(conn, name, sql, existing):
    """ينشئ المشغّل أو يحدّثه فقط إذا تغيّر نصه (لا أوامر هيكلية مع كل تشغيل). لو فشل الإنشاء (SQLite أو libSQL)
    يُسجَّل الخطأ ويُعاد المشغّل السابق كما كان إن وُجد، ويكمل التشغيل. يرجع True عند النجاح."""
    old = existing.get(name)
    if old and _norm_sql(old) == _norm_sql(sql):
        return True
    try:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.execute(sql)
        return True
    except Exception as e:  # noqa: BLE001  ValueError من libsql أو sqlite3.Error: لا يوقف init_db
        _record_error(name, e)
        if old:
            try:
                conn.execute(old)   # الإبقاء على الحماية/التسجيل السابق بدل تركه بلا مشغّل
            except Exception:  # noqa: BLE001
                pass
        return False


def trigger_sql(conn, table):
    """نصا مشغلي التعديل والحذف لجدول مدقَّق {الاسم: الإنشاء}، أو {} لو الجدول غير موجود.
    تعبيرات SQL أساسية متوافقة مع SQLite و libSQL/Turso: بلا دوال بايثون وبلا 'localtime' (وقت السطر يُختم من بايثون
    في seal_pending)، و WHEN فقط عند وجود شرط."""
    label, ref, ignore, secret, cond = AUDITED[table]
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if not cols:
        return {}
    tracked = [c for c in cols if c not in ignore and c != "created_by"]   # تعبئة المنشئ ليست تعديلاً
    changed = " || ".join(f"CASE WHEN OLD.{c} IS NOT NEW.{c} THEN {_sql_quote(c + ', ')} ELSE '' END" for c in tracked)
    when_u = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in tracked) or "0"
    cond_old = f"({cond.replace('R.', 'OLD.')})" if cond else ""

    def body(action, old_json, new_json, ch, ref_alias):
        r = ref.replace("R.", f"{ref_alias}.")
        # سطر معلّق: المستخدم والواجهة والوقت والبصمة تُختم من بايثون قبل الحفظ (seal_pending)
        return (f"INSERT INTO audit_log (logged_at, username, source, action, doc_type, table_name, doc_ref, old_values, "
                f"new_values, changed_fields, row_hash) VALUES (datetime('now'), NULL, NULL, {_sql_quote(action)}, "
                f"{_sql_quote(label)}, {_sql_quote(table)}, CAST({r} AS TEXT), {old_json}, {new_json}, {ch}, NULL);")

    when_upd = f"({when_u})" + (f" AND {cond_old}" if cond_old else "")
    return {
        f"audit_{table}_u": (f"CREATE TRIGGER audit_{table}_u AFTER UPDATE ON {table} WHEN {when_upd} BEGIN "
                             + body(ACT_UPDATE, _json_expr("OLD", tracked, secret), _json_expr("NEW", tracked, secret),
                                    f"rtrim({changed or chr(39) * 2}, ', ')", "NEW") + " END"),
        f"audit_{table}_d": (f"CREATE TRIGGER audit_{table}_d AFTER DELETE ON {table} "
                             + (f"WHEN {cond_old} " if cond_old else "")
                             + "BEGIN " + body(ACT_DELETE, _json_expr("OLD", cols, secret), "NULL", "NULL", "OLD") + " END"),
    }


def _create_triggers(conn):
    """جدول السجل + مشغلات الحماية + مشغلات التعديل/الحذف لكل جدول مدقَّق. كل عبارة مستقلة: فشل واحدة (مثلاً عدم
    توافق في libSQL/Turso) يُسجَّل في TRIGGER_ERRORS وسجل الأخطاء ولا يوقف init_db ولا يمنع بقية المشغلات."""
    del TRIGGER_ERRORS[:]
    for stmt in AUDIT_TABLE_SQL:
        try:
            conn.execute(stmt)
        except Exception as e:  # noqa: BLE001
            _record_error(stmt.split("(")[0].strip()[:60], e)
    existing = _existing_triggers(conn)
    for name, sql in GUARD_TRIGGERS.items():
        _ensure_trigger(conn, name, sql, existing)
    for table in AUDITED:
        try:
            wanted = trigger_sql(conn, table)
        except Exception as e:  # noqa: BLE001
            _record_error(f"audit_{table}", e)
            continue
        for name, sql in wanted.items():
            _ensure_trigger(conn, name, sql, existing)


def setup_audit(conn):
    _create_triggers(conn)


def _register(conn):
    """للتوافق مع مشغلات قاعدة قديمة لم تُرقَّ بعد (sqlite3 فقط)."""
    if hasattr(conn, "create_function"):
        conn.create_function("audit_hash", 2, _hash)


def seal_pending(conn):
    """يختم سطور سجل التدقيق المعلّقة في المعاملة الجارية بترتيبها: المستخدم والواجهة ووقت بايثون المحلي لسطور
    المشغلات، ثم بصمة SHA-256 متسلسلة (نفس معادلة verify_audit_chain). آخر خطوة قبل الحفظ."""
    try:
        rows = conn.execute("SELECT log_id, logged_at, username, source, action, table_name, doc_ref, old_values, "
                            "new_values FROM audit_log WHERE row_hash IS NULL ORDER BY log_id").fetchall()
    except sqlite3.OperationalError:
        return
    if not rows:
        return
    prev = conn.execute("SELECT row_hash FROM audit_log WHERE row_hash IS NOT NULL AND log_id < ? "
                        "ORDER BY log_id DESC LIMIT 1", (rows[0][0],)).fetchone()
    prev = prev[0] if prev else None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    user, src = E.current_user_name(), E.current_user_source()
    for lid, ts, u, s, a, tn, rf, o, n in rows:
        if u is None:   # سطر من مشغّل: يُختم بالمستخدم الحالي ووقت البرنامج (لا وقت خادم Turso)
            ts, u, s = now, user, src
        h = _hash(prev, f"{ts}|{u}|{a}|{tn or ''}|{rf or ''}|{o or ''}|{n or ''}")
        conn.execute("UPDATE audit_log SET logged_at=?, username=?, source=?, row_hash=? WHERE log_id=?",
                     (ts, u, s, h, lid))
        prev = h


E.CONNECT_HOOKS.append(_register)
E.INIT_HOOKS.append(setup_audit)   # آخر وحدة تُهيأ: بعد إنشاء كل الجداول
E.FINALIZE_HOOKS.append(seal_pending)


def audit_event(conn, action, doc_type, doc_ref="", old=None, new=None, table_name="", changed=""):
    """تسجيل حدث من المحرك (لقطة بنود مستند قبل/بعد، تصفير، استعادة، إعادة ترحيل...). داخل نفس المعاملة."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    u, src = E.current_user_name(), E.current_user_source()
    o = json.dumps(old, ensure_ascii=False, default=str) if old is not None else None
    n = json.dumps(new, ensure_ascii=False, default=str) if new is not None else None
    ref = str(doc_ref or "")
    try:   # البصمة تُحسب عند الختم قبل الحفظ (seal_pending) بترتيب السجل
        conn.execute("INSERT INTO audit_log (logged_at, username, source, action, doc_type, table_name, doc_ref, "
                     "old_values, new_values, changed_fields, row_hash) VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                     (ts, u, src, action, doc_type, table_name, ref, o, n, changed))
    except sqlite3.OperationalError:
        return


def clear_audit_log(conn, backup_name, deleted=None):
    """مسح سجل التدقيق بالكامل عند التصفير فقط (داخل معاملة التصفير وبعد نسخته الاحتياطية).
    يُرفع مشغل منع الحذف مؤقتاً ثم يُعاد فوراً، ويُصفَّر الترقيم، ويُكتب سطر افتتاحي يبدأ سلسلة بصمات جديدة.
    يرجع عدد السطور الممسوحة."""
    (n,) = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()
    conn.execute("DROP TRIGGER IF EXISTS audit_log_no_delete")
    conn.execute("DELETE FROM audit_log")
    for name, sql in GUARD_TRIGGERS.items():   # إعادة الحماية فوراً (نفس المشغلين)
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.execute(sql)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
        conn.execute("DELETE FROM sqlite_sequence WHERE name='audit_log'")
    audit_event(conn, ACT_EVENT, "تصفير الحركات ومسح سجل التدقيق", "بداية سجل جديد",
                new={"backup": backup_name, "audit_rows_cleared": n,
                     "documents_deleted": sum((deleted or {}).values())})
    return n


def lines_snapshot(conn, table, key_col, key, cols):
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE {key_col}=? ORDER BY rowid", (key,)).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def verify_audit_chain():
    """يتحقق من سلسلة البصمات: (سليم؟، عدد السجلات، أول رقم سجل مخالف أو None)."""
    with db() as conn:
        rows = conn.execute("SELECT log_id, logged_at, username, action, table_name, doc_ref, old_values, new_values, row_hash "
                            "FROM audit_log ORDER BY log_id").fetchall()
        triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'audit_log_no_%'")}
    prev, expect_id = None, None
    for lid, ts, u, a, tn, rf, o, n, h in rows:
        if expect_id is not None and lid != expect_id:
            return False, len(rows), lid
        calc = _hash(prev, f"{ts}|{u}|{a}|{tn or ''}|{rf or ''}|{o or ''}|{n or ''}")
        if calc != h:
            return False, len(rows), lid
        prev, expect_id = h, lid + 1
    if {"audit_log_no_update", "audit_log_no_delete"} - triggers:
        return False, len(rows), None
    return True, len(rows), None


def missing_audit_triggers():
    """مشغلات التدقيق المتوقعة وغير الموجودة في القاعدة الحالية (مثلاً تعذّر إنشاؤها على Turso)، مع سبب آخر تهيئة إن
    عُرف: [(الاسم، السبب)]. قائمة فارغة = التسجيل التلقائي يعمل على كل الجداول المدقَّقة."""
    with db() as conn:
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    want = list(GUARD_TRIGGERS) + [f"audit_{t}_{k}" for t in AUDITED if t in tables for k in ("u", "d")]
    why = dict(TRIGGER_ERRORS)
    return [(n, why.get(n, "")) for n in want if n not in have]


def _diff_text(old, new):
    try:
        o = json.loads(old) if old else {}
        n = json.loads(new) if new else {}
    except (TypeError, ValueError):
        return ""
    if not isinstance(o, dict) or not isinstance(n, dict):
        return ""
    return " | ".join(f"{k}: {o.get(k)} ← {n.get(k)}" for k in n if o.get(k) != n.get(k))


def list_audit_log(d_from=None, d_to=None, user="", doc_type="", action="", q="", limit=2000):
    """[(رقم، التوقيت، المستخدم، الواجهة، العملية، نوع المستند، الرقم، الحقول المتغيرة، قبل، بعد)] الأحدث أولاً."""
    where, args = ["1=1"], []
    if d_from:
        where.append("logged_at >= ?")
        args.append(d_from)
    if d_to:
        where.append("logged_at <= ?")
        args.append(d_to + " 23:59:59")
    for col, v in (("username", user), ("doc_type", doc_type), ("action", action)):
        if v:
            where.append(f"{col} = ?")
            args.append(v)
    if q:
        where.append("(COALESCE(doc_ref,'') LIKE ? OR COALESCE(old_values,'') LIKE ? OR COALESCE(new_values,'') LIKE ?)")
        args += [f"%{q}%"] * 3
    with db() as conn:
        try:
            rows = conn.execute(f"SELECT log_id, logged_at, COALESCE(username,''), COALESCE(source,''), action, "
                                f"COALESCE(doc_type,''), COALESCE(doc_ref,''), COALESCE(changed_fields,''), "
                                f"COALESCE(old_values,''), COALESCE(new_values,'') FROM audit_log WHERE {' AND '.join(where)} "
                                f"ORDER BY log_id DESC LIMIT ?", args + [int(limit)]).fetchall()
        except sqlite3.OperationalError:
            return []
    return rows


def audit_filter_options():
    with db() as conn:
        try:
            users = [r[0] for r in conn.execute("SELECT DISTINCT username FROM audit_log WHERE username IS NOT NULL ORDER BY 1")]
            types = [r[0] for r in conn.execute("SELECT DISTINCT doc_type FROM audit_log WHERE doc_type IS NOT NULL ORDER BY 1")]
        except sqlite3.OperationalError:
            return [], []
    return users, types


def audit_report(**filters):
    rows = list_audit_log(**filters)
    out = [(r[0], r[1], r[2], {"web": "الويب", "desktop": "سطح المكتب"}.get(r[3], r[3] or "-"), r[4], r[5], r[6],
            r[7] or ("كل الحقول" if r[4] == ACT_DELETE else ""), _diff_text(r[8], r[9]) or r[8][:300], r[9][:300])
           for r in rows]
    cols = [("رقم السجل", "i"), ("التوقيت", "t"), ("المستخدم", "t"), ("الواجهة", "t"), ("العملية", "t"), ("نوع المستند", "t"),
            ("رقم المستند", "t"), ("الحقول المتغيرة", "t"), ("القيمة قبل ← بعد", "t"), ("القيمة بعد (كاملة)", "t")]
    ok, n, bad = verify_audit_chain()
    notes = ["السجل غير قابل للتعديل أو الحذف، ومحمي بسلسلة بصمات SHA-256.",
             f"فحص سلامة السلسلة: {'سليمة ✓' if ok else 'تنبيه: تلاعب محتمل عند السجل ' + str(bad)} ({n} سجل)."]
    return Report("سجل التدقيق والرقابة الداخلية", cols, out, None, notes, "")
