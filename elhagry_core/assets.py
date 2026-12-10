# -*- coding: utf-8 -*-
"""
الأصول الثابتة وغير الملموسة والإهلاك (IAS 16 / IAS 38).

- سجل الأصول مشتق من الدفتر: كل سطر مدين على حساب أصل (12xxx) في فاتورة خدمة أو سند أو قيد يومية يصبح أصلاً في السجل
  تلقائياً (sync_assets مع كل حفظ) بتاريخه وتكلفته، بلا أي قيد شراء جديد. تعديل المستند يحدّث الأصل وحذفه يزيله.
- أصول HansaWorld المجمّعة في قيد تسويات الميزان تُفصَّل من دفتر الأستاذ: قيد بتاريخ كل حركة الحقيقي مقابل الوسيط،
  ويُخفَّض قيد التسويات بنفس المبلغ (نقل تاريخ لا تكرار).
- حد الرسملة (IAS 16 + الأهمية النسبية): بند تكلفته أقل من الحد (الافتراضي 1,500 ر.س، يعدّله المدير الرئيسي) لا يُرسمل:
  حالته «مصروف مباشر»، ويُرحَّل له قيد واحد بتاريخ اقتنائه (من ح/ مصروف أصول منخفضة القيمة إلى ح/ الأصل) فيدخل
  المصروفات وقائمة الدخل، ولا إهلاك له ولا مجمع. يظهر في السجل مع «عرض المستبعد» فقط. البند بالحد فأعلى أصل يُهلك.
- الإهلاك قسط ثابت من تاريخ بدء الاستخدام الفعلي: الشهر الأول بنسبة أيامه، وقيد آلي في آخر يوم من كل شهر
  (من ح/ مصروف إهلاك الفئة إلى ح/ مجمع إهلاك الفئة) — ينشئه ledger._post_asset.
"""
import os
import re
from collections import defaultdict
from datetime import date

from . import engine as E
from . import ledger as _ledger
from .engine import TYPE_ASSET, UserError, db, fmt

ASSET_PREFIX = "12"
HW_ASSET_SOURCE = E.HW_LEDGER_ASSET_SOURCE
ACTIVE, EXCLUDED = "نشط", "مستبعد"
EXPENSED = E.ASSET_EXPENSED          # أقل من حد الرسملة: مصروف مباشر بلا إهلاك
CAP_THRESHOLD_KEY = "asset_cap_threshold"
DEFAULT_CAP_THRESHOLD = 1500.0
DEFAULT_LIFE = 5
# العمر الافتراضي بالسنوات لكل حساب (تقدير يعدّله المستخدم لكل أصل)
LIFE_YEARS = {"12101": 10, "12102": 4, "12103": 4, "12104": 10, "12105": 4, "12106": 10, "12107": 10, "12108": 4, "12109": 4,
              "12110": 10, "12111": 10, "12151": 4, "12201": 4}
_DOC_SOURCES = ("purchase_invoice", "voucher")


def default_life(account):
    return LIFE_YEARS.get(str(account or ""), DEFAULT_LIFE)


def asset_accounts(conn=None):
    """حسابات تكلفة الأصول الفرعية [(الكود، الاسم)]."""
    sql = ("SELECT account_code, account_name FROM chart_of_accounts WHERE account_type=? AND COALESCE(is_group,0)=0 "
           "AND account_code LIKE ? ORDER BY account_code")
    if conn is not None:
        return conn.execute(sql, (TYPE_ASSET, ASSET_PREFIX + "%")).fetchall()
    with db() as c:
        return c.execute(sql, (TYPE_ASSET, ASSET_PREFIX + "%")).fetchall()


def cap_threshold(conn=None):
    """حد الرسملة بالريال (الافتراضي 1,500): البند الأقل منه مصروف مباشر لا أصل."""
    if conn is None:
        raw = E.get_setting(CAP_THRESHOLD_KEY, "")
    else:
        r = conn.execute("SELECT value FROM app_settings WHERE key=?", (CAP_THRESHOLD_KEY,)).fetchone()
        raw = r[0] if r else ""
    v = E.parse_float(raw) if raw not in (None, "") else None
    return DEFAULT_CAP_THRESHOLD if v is None or v < 0 else round(v, 2)


def set_cap_threshold(value):
    """تعديل حد الرسملة: للمدير الرئيسي وحده (momar). يُعاد تصنيف السجل وقيوده تلقائياً مع الحفظ. يرجع الحد الجديد."""
    if not E.is_direct_editor():
        raise UserError("تعديل حد رسملة الأصول الثابتة متاح لحساب المدير الرئيسي فقط.")
    v = E.parse_float(value)
    if v is None or v < 0 or v > 1_000_000:
        raise UserError("حد الرسملة مبلغ من صفر إلى 1,000,000 ر.س.")
    v = round(v, 2)
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?,?)", (CAP_THRESHOLD_KEY, f"{v:.2f}"))
    return v


def _apply_threshold(conn):
    """يصنّف السجل بحد الرسملة: نشط أقل من الحد ← مصروف مباشر، ومصروف مباشر بلغ الحد ← نشط. ما استبعده المستخدم يبقى.
    يرجع عدد التغييرات (تغيير الحالة يعيد ترحيل قيود الأصل عبر مشغّل الدفتر)."""
    thr = cap_threshold(conn)
    n = conn.execute("UPDATE fixed_assets SET status=? WHERE COALESCE(status,?)=? AND purchase_cost < ?",
                     (EXPENSED, ACTIVE, ACTIVE, thr - 0.004)).rowcount
    n += conn.execute("UPDATE fixed_assets SET status=? WHERE status=? AND purchase_cost >= ?",
                      (ACTIVE, EXPENSED, thr - 0.004)).rowcount
    return n


def _category(name):
    """اسم الحساب بلا كلمة «قيمة» في أوله."""
    return re.sub(r"^(قيمه|قيمة)\s+", "", (name or "").strip())


def _next_code(conn):
    (n,) = conn.execute("SELECT COALESCE(MAX(asset_id),0)+1 FROM fixed_assets").fetchone()
    while conn.execute("SELECT 1 FROM fixed_assets WHERE asset_code=?", (f"AST-{n:03d}",)).fetchone():
        n += 1
    return f"AST-{n:03d}"


def _monthly(cost, salvage, life):
    return round((cost - (salvage or 0.0)) / (life * 12), 2)


def _insert(conn, name, d, start, cost, salvage, life, account, key):
    return conn.execute(
        "INSERT INTO fixed_assets (asset_code, asset_name, purchase_date, start_date, purchase_cost, salvage_value, "
        "useful_life_years, monthly_depreciation, account_code, source_key, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (_next_code(conn), name, d, start, cost, salvage, life, _monthly(cost, salvage, life), account, key, ACTIVE)).lastrowid


# ============================================================
# الاكتشاف التلقائي من الدفتر
# ============================================================
def _ledger_asset_rows(conn):
    """{مفتاح المصدر: dict(name, date, cost, account)} لكل سطر مدين على حساب أصل (عدا قيد التسويات المجمّع والقيود المعكوسة)."""
    accs = dict(asset_accounts(conn))
    if not accs:
        return {}
    ph = ",".join("?" * len(accs))
    journal = conn.execute(
        f"SELECT e.entry_id, e.entry_date, l.account_code, l.debit, COALESCE(l.memo,''), COALESCE(e.description,''), "
        f"COALESCE(e.source_type,'') FROM journal_lines l JOIN journal_entries e ON e.entry_id=l.entry_id "
        f"WHERE l.account_code IN ({ph}) AND l.debit > 0.005 AND COALESCE(e.source_type,'') IN ('', ?) ORDER BY l.line_id",
        [*accs, HW_ASSET_SOURCE]).fetchall()
    docs = conn.execute(
        f"SELECT g.source_type, g.source_id, g.entry_date, l.account_code, l.debit, COALESCE(l.memo,''), "
        f"COALESCE(g.description,''), COALESCE(g.ref,'') FROM gl_lines l JOIN gl_entries g ON g.gl_id=l.gl_id "
        f"WHERE l.account_code IN ({ph}) AND l.debit > 0.005 AND g.source_type IN ({','.join('?' * len(_DOC_SOURCES))}) "
        f"ORDER BY l.line_id", [*accs, *_DOC_SOURCES]).fetchall()
    reversed_ids = set()
    if journal:
        for eid, desc in conn.execute("SELECT entry_id, description FROM journal_entries WHERE description LIKE ?",
                                      (E.REVERSAL_DESC_PREFIX + "%",)):
            m = re.match(re.escape(E.REVERSAL_DESC_PREFIX) + r"(\d+)", desc)
            if m:
                reversed_ids |= {eid, int(m.group(1))}
    out, seq = {}, defaultdict(int)

    def add(src, sid, d, acc, amt, name):
        seq[(src, sid, acc)] += 1
        n = seq[(src, sid, acc)]
        out[f"{src}:{sid}:{acc}:{n}"] = dict(name=name + (f" ({n})" if n > 1 else ""), date=d, cost=round(amt, 2), account=acc)

    for eid, d, acc, amt, memo, desc, src in journal:
        if eid in reversed_ids:
            continue
        cat = _category(accs[acc])
        if src:   # دفتر HansaWorld: البيان مقتطع في التقرير المصدَّر، فالاسم من الحساب ورقم الحركة
            m = re.search(r"(\S+)\)$", memo)
            name = f"{cat} — HansaWorld {m.group(1) if m else eid}"
        else:
            name = memo or desc or f"{cat} — قيد {eid}"
        add("journal", eid, d, acc, amt, name)
    for src, sid, d, acc, amt, memo, desc, ref in docs:
        cat = _category(accs[acc])
        if src == "purchase_invoice":
            r = conn.execute("SELECT supplier_name FROM purchase_invoices WHERE purchase_id=?", (sid,)).fetchone()
            text = "" if not memo or memo.startswith("HansaWorld") or memo == accs[acc] else memo
            name = f"{text or cat} — {r[0] if r else ''} ({ref})"
        else:
            name = memo or f"{cat} — {ref}"
        add(src, sid, d, acc, amt, name)
    return out


def sync_assets(conn):
    """يوفّق سجل الأصول مع الدفتر. ما عدّله المستخدم (الاسم، العمر، الخردة، بدء الاستخدام، الاستبعاد) يبقى. يرجع عدد التغييرات."""
    found = _ledger_asset_rows(conn)
    have = {r[0]: r[1:] for r in conn.execute(
        "SELECT source_key, asset_id, purchase_date, COALESCE(start_date,''), purchase_cost, COALESCE(salvage_value,0), "
        "useful_life_years, COALESCE(account_code,'') FROM fixed_assets WHERE COALESCE(source_key,'')!=''")}
    n = 0
    for key, f in found.items():
        if key not in have:
            _insert(conn, f["name"], f["date"], f["date"], f["cost"], 0.0, default_life(f["account"]), f["account"], key)
            n += 1
            continue
        aid, d, start, cost, salv, life, _acc = have[key]
        if d != f["date"] or abs(cost - f["cost"]) > 0.004:
            start = f["date"] if start in ("", d) else start
            salv = salv if salv < f["cost"] else 0.0
            conn.execute("UPDATE fixed_assets SET purchase_date=?, start_date=?, purchase_cost=?, salvage_value=?, "
                         "monthly_depreciation=? WHERE asset_id=?",
                         (f["date"], start, f["cost"], salv, _monthly(f["cost"], salv, life), aid))
            n += 1
    for key, row in have.items():
        if key not in found:   # المستند المصدر حُذف أو عُكس: لا تكلفة في الدفتر فلا أصل
            E._delete_doc_attachments(conn, "asset", row[0])
            conn.execute("DELETE FROM fixed_assets WHERE asset_id=?", (row[0],))
            n += 1
    return n + _apply_threshold(conn)


def _sync_hook(conn):
    """مع كل حفظ بعد الترحيل الآلي. خطأ هنا لا يُفشل حفظ المستند."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gl_lines'").fetchone() is None:
        return
    conn.execute("SAVEPOINT asset_sync")
    try:
        changed = sync_assets(conn)
        conn.execute("RELEASE SAVEPOINT asset_sync")
    except Exception as exc:  # noqa: BLE001
        conn.execute("ROLLBACK TO SAVEPOINT asset_sync")
        conn.execute("RELEASE SAVEPOINT asset_sync")
        E.log_error(exc, "assets.sync")
        return
    if changed:
        _ledger.process_gl_queue(conn)


def setup_assets(conn):
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_source ON fixed_assets(source_key) WHERE source_key IS NOT NULL")


E.INIT_HOOKS.append(setup_assets)
E.COMMIT_HOOKS.append(_sync_hook)   # بعد ترحيل الدفتر العام (ledger مستورد قبلها)


# ============================================================
# أصول HansaWorld: من دفتر الأستاذ بتاريخها الحقيقي
# ============================================================
def bridge_asset_balances(conn):
    """{الحساب: المبلغ} أصول مسجلة مجمّعة في قيد تسويات ميزان HansaWorld بلا تفاصيل (ليست في سجل الأصول)."""
    accs = dict(asset_accounts(conn))
    return {a: round(v, 2) for a, v in conn.execute(
        "SELECT l.account_code, SUM(l.debit - l.credit) FROM journal_lines l JOIN journal_entries e ON e.entry_id=l.entry_id "
        "WHERE e.source_type='hw_tb_bridge' AND l.account_code LIKE ? GROUP BY 1", (ASSET_PREFIX + "%",))
        if a in accs and abs(v or 0.0) > 0.005}


def _shrink_bridge(conn, acc, day, amount):
    """يخفّض سطر الحساب ومقابله في قيد التسويات (أقرب قيد بتاريخ الحركة أو بعده) بما رُحّل بتاريخه الحقيقي."""
    left = round(amount, 2)
    for eid, lid, dr in conn.execute(
            "SELECT e.entry_id, l.line_id, l.debit FROM journal_lines l JOIN journal_entries e ON e.entry_id=l.entry_id "
            "WHERE e.source_type='hw_tb_bridge' AND l.account_code=? AND l.debit > 0.005 AND e.entry_date>=? "
            "ORDER BY e.entry_date, l.line_id", (acc, day)).fetchall():
        pair = conn.execute("SELECT line_id, credit FROM journal_lines WHERE entry_id=? AND memo LIKE ? AND credit > 0.005",
                            (eid, f"مقابل {acc} %")).fetchone()
        take = min(left, dr, pair[1] if pair else 0.0)
        if take <= 0.005:
            continue
        for line, col, val in ((lid, "debit", dr), (pair[0], "credit", pair[1])):
            rest = round(val - take, 2)
            if rest > 0.005:
                conn.execute(f"UPDATE journal_lines SET {col}=? WHERE line_id=?", (rest, line))
            else:
                conn.execute("DELETE FROM journal_lines WHERE line_id=?", (line,))
        if conn.execute("SELECT 1 FROM journal_lines WHERE entry_id=?", (eid,)).fetchone() is None:
            conn.execute("DELETE FROM journal_entries WHERE entry_id=?", (eid,))
        left = round(left - take, 2)
        if left <= 0.005:
            break
    return left


def post_ledger_assets(conn, led, until, clearing, stats, problems, strict=False):
    """قيد نظام بتاريخ كل حركة أصول في دفتر أستاذ HansaWorld مقابل الوسيط. إضافة فقط: حركة سبق ترحيلها أو سجّلها المستخدم
    بالنظام (نفس الحساب والتاريخ والمبلغ) تُتخطّى، وفواتير الخدمات أصولها من الفاتورة نفسها.
    strict=True (بلا ميزان مرفوع): لا يُرحَّل إلا ما يغطيه قيد التسويات الحالي، فلا تتغير أرصدة الحسابات إطلاقاً."""
    from . import hansa_import as H
    accs = dict(asset_accounts(conn))
    services = H.ledger_service_invoices(led)
    done = {(doc, acc) for doc, acc in conn.execute("SELECT doc_no, party_code FROM hw_import_map WHERE role=?", (H.LEDGER_ROLE,))}
    groups = defaultdict(list)
    for x in led["lines"]:
        prefix, _, no = x["trans"].partition(".")
        if x["acc"] in accs and x["date"] and x["date"] <= until and not (prefix == "P/INV" and no.strip() in services):
            groups[(x["date"], H.ledger_trans_key(x["trans"]), x["acc"])].append(x)
    manual = H._movement_pool(conn, ("journal", "voucher", "purchase_invoice"))
    room = bridge_asset_balances(conn)
    (cname,) = conn.execute("SELECT account_name FROM chart_of_accounts WHERE account_code=?", (clearing,)).fetchone()
    skipped, total = [], 0.0
    for (day, trans, acc), xs in sorted(groups.items()):
        net = round(sum(x["debit"] - x["credit"] for x in xs), 2)
        if (trans, acc) in done or abs(net) <= 0.005:
            continue
        if manual.get((acc, day, net)):
            manual[(acc, day, net)] -= 1
            continue
        if strict and not 0 < net <= room.get(acc, 0.0) + 0.005:
            skipped.append(f"{trans} / {acc}: {fmt(net)}")
            continue
        eid = conn.execute("INSERT INTO journal_entries (entry_date, description, source_type) VALUES (?,?,?)",
                           (day, f"قيد نظام — أصول ثابتة من {H.HW_LEDGER_LABEL}: حركة {trans} — {accs[acc]}",
                            HW_ASSET_SOURCE)).lastrowid
        rows = [(acc, accs[acc], x["debit"], x["credit"], (x["text"] or "") + f" ({H.HW_LEDGER_LABEL} {trans})") for x in xs]
        rows.append((clearing, cname, max(-net, 0.0), max(net, 0.0), f"مقابل {H.HW_LEDGER_LABEL} {trans}"))
        conn.executemany("INSERT INTO journal_lines (entry_id, account_code, account_name, debit, credit, memo) "
                         "VALUES (?,?,?,?,?,?)", [(eid, *r) for r in rows])
        H._map(conn, H.LEDGER_ROLE, "NL", trans, acc, "journal_entries", eid, day, net)
        if net > 0:
            if _shrink_bridge(conn, acc, day, net) > 0.005 and strict:
                raise UserError(f"الحركة {trans} على {acc} أكبر من المجمّع في قيد التسويات. لم يتغير شيء.")
            room[acc] = round(room.get(acc, 0.0) - net, 2)
        stats["ledger_assets"] += 1
        total += net
    if stats.get("ledger_assets"):
        problems.append(f"الأصول الثابتة: رُحّل {stats['ledger_assets']} قيد بتاريخ كل حركة الحقيقي (إجمالي {fmt(total)} ر.س) "
                        "وأُضيفت لسجل الأصول.")
    if skipped:
        problems.append("⚠ حركات أصول لا يغطيها قيد التسويات الحالي (ارفع الملفات الثمانية لتحديثها): " + "، ".join(skipped[:5]))
    return stats.get("ledger_assets", 0)


def pull_hw_assets(ledger_file):
    """تفصيل الأصول المجمّعة من ملف دفتر الأستاذ وحده (بلا إعادة استيراد). يرجع dict(entries, problems, left)."""
    from . import hansa_import as H
    E.require_perm("import", "سحب الأصول من دفتر HansaWorld")
    led = H.read_nominal_ledger(ledger_file)
    stats, problems = defaultdict(int), []
    with db() as conn:
        until = conn.execute("SELECT MAX(as_of) FROM hw_tb_snapshots").fetchone()[0]
        if not until or not bridge_asset_balances(conn):
            return dict(entries=0, problems=problems, left={})
    E.backup_database("before_assets")
    with db() as conn:
        n = post_ledger_assets(conn, led, until, H.clearing_account(conn), stats, problems, strict=True)
        left = bridge_asset_balances(conn)
    return dict(entries=n, problems=problems, left=left)


def find_ledger_file(folder):
    """مسار ملف دفتر الأستاذ في مجلد ملفات HansaWorld، أو None."""
    from . import hansa_import as H
    if not folder or not os.path.isdir(folder):
        return None
    try:
        return H.detect_hansa_files(folder).get("ledger")
    except (UserError, OSError, ValueError):
        return None


# ============================================================
# السجل والإضافة والتعديل
# ============================================================
def _as_date(v, what):
    v = E.parse_date(str(v or ""))
    if not v:
        raise UserError(f"{what}: استخدم الصيغة YYYY-MM-DD.")
    return v


def _check(name, cost, salvage, life):
    name = (name or "").strip()
    cost, salvage = E.parse_float(cost), E.parse_float(salvage or 0)
    life_f = E.parse_float(life)
    if not name:
        raise UserError("أدخل اسم الأصل.")
    if cost is None or cost <= 0:
        raise UserError("التكلفة يجب أن تكون أكبر من الصفر.")
    if salvage is None or salvage < 0 or salvage >= cost:
        raise UserError("القيمة التخريدية يجب أن تكون صفراً أو أكثر وأقل من التكلفة.")
    if life_f is None or life_f < 1 or life_f != int(life_f) or life_f > 100:
        raise UserError("العمر الإنتاجي عدد صحيح من السنوات (1 على الأقل).")
    return name, round(cost, 2), round(salvage, 2), int(life_f)


def list_assets(as_of=None, status=ACTIVE):
    """سجل الأصول حتى تاريخ: [dict(...)] بمجمع الإهلاك وصافي القيمة الدفترية. status=None يشمل المستبعد والمصروف المباشر
    (أقل من حد الرسملة: لا إهلاك، وصافي قيمته صفر لأنه حُمّل على المصروفات بالكامل)."""
    d = min(date.fromisoformat(as_of), date.today()) if as_of else date.today()
    with db() as conn:
        names = dict(conn.execute("SELECT account_code, account_name FROM chart_of_accounts"))
        rows = conn.execute("SELECT asset_id, asset_code, asset_name, COALESCE(account_code,''), purchase_date, "
                            "COALESCE(NULLIF(start_date,''), purchase_date), purchase_cost, COALESCE(salvage_value,0), "
                            "useful_life_years, COALESCE(source_key,''), COALESCE(status,?) FROM fixed_assets "
                            "ORDER BY purchase_date, asset_id", (ACTIVE,)).fetchall()
    out = []
    for aid, code, name, acc, pd_, sd, cost, salv, life, key, stt in rows:
        if (status and stt != status) or (as_of and pd_ > as_of):
            continue
        dep = E.accumulated_depreciation(cost, salv, life, sd, d) if stt == ACTIVE else 0.0
        exp = stt == EXPENSED
        out.append(dict(id=aid, code=code, name=name, account=acc, category=_category(names.get(acc, "")) or "غير مصنف",
                        intangible=acc.startswith("1215"), date=pd_, start=sd, cost=cost, salvage=salv, life=life,
                        monthly=0.0 if exp else _monthly(cost, salv, life), dep=dep,
                        nbv=0.0 if exp else round(cost - dep, 2), key=key, status=stt, expensed=exp))
    return out


def get_asset(asset_id):
    return next((a for a in list_assets(status=None) if a["id"] == int(asset_id)), None)


def asset_source(key):
    """(نوع المستند، رقمه) الذي جاء منه الأصل، أو None للمسجل يدوياً بلا قيد."""
    p = (key or "").split(":")
    kind = {"journal": "journal", "purchase_invoice": "purchase", "voucher": "voucher"}.get(p[0])
    return (kind, int(p[1])) if kind and len(p) > 1 and p[1].isdigit() else None


def add_asset(name, account, purchase_date, cost, salvage=0, life=None, start_date=None, counter=None, vat=0):
    """أصل جديد. counter = حساب السداد/المصدر: ينشئ قيد الشراء (من ح/ الأصل + ضريبة المدخلات إلى ح/ المقابل).
    counter=None: الشراء مسجل بالدفتر من قبل أو خارج النظام، فلا يُنشأ قيد. يرجع (رقم الأصل، رقم القيد أو None)."""
    E.require_perm("assets", "إضافة أصل ثابت")
    name, cost, salvage, life = _check(name, cost, salvage, life or default_life(account))
    d = _as_date(purchase_date, "تاريخ الاقتناء")
    start = _as_date(start_date or d, "تاريخ بدء الاستخدام")
    if start < d:
        raise UserError("تاريخ بدء الاستخدام لا يسبق تاريخ الاقتناء.")
    if d > E.today():
        raise UserError("لا يمكن تسجيل أصل بتاريخ اقتناء مستقبلي.")
    u = E._CURRENT_PERMS.get()
    if E.period_is_closed(d) and u and not u.get("is_admin"):
        raise UserError("هذا التاريخ مغلق بالإغلاق اليومي. التسجيل فيه للمدير فقط.")
    vat = round(E.parse_float(vat or 0) or 0.0, 2)
    if vat < 0:
        raise UserError("الضريبة لا تكون سالبة.")
    accs = dict(asset_accounts())
    if account not in accs:
        raise UserError("اختر تصنيف الأصل (حساب الأصل).")
    if not counter:
        with db() as conn:
            return _insert(conn, name, d, start, cost, salvage, life, account, None), None
    with db() as conn:
        c = conn.execute("SELECT account_name FROM chart_of_accounts WHERE account_code=?", (counter,)).fetchone()
        A = _ledger.gl_accounts(conn)
        vat_name = (conn.execute("SELECT account_name FROM chart_of_accounts WHERE account_code=?",
                                 (A["gl_acc_vat_in"],)).fetchone() or ("",))[0]
        if counter in (A["gl_acc_ap"], A["gl_acc_ar"]):
            raise UserError("الشراء الآجل من مورد يُسجَّل بفاتورة خدمة على حساب الأصل (المشتريات ← فواتير الخدمات)، فيُضاف الأصل تلقائياً.")
    lines = [(account, accs[account], cost, 0.0, name)]
    if vat > 0.005:
        lines.append((A["gl_acc_vat_in"], vat_name, vat, 0.0, f"ضريبة مدخلات — {name}"))
    lines.append((counter, c[0] if c else counter, 0.0, round(cost + vat, 2), f"شراء أصل: {name}"))
    eid, _ = E.save_journal(d, f"شراء أصل ثابت: {name}", lines)   # الأصل يُضاف من القيد نفسه مع الحفظ
    with db() as conn:
        (aid,) = conn.execute("SELECT asset_id FROM fixed_assets WHERE source_key=?", (f"journal:{eid}:{account}:1",)).fetchone()
        conn.execute("UPDATE fixed_assets SET asset_name=?, start_date=?, salvage_value=?, useful_life_years=?, "
                     "monthly_depreciation=? WHERE asset_id=?",
                     (name, start, salvage, life, _monthly(cost, salvage, life), aid))
    return aid, eid


def update_asset(asset_id, name, salvage, life, start_date, account=None, purchase_date=None, cost=None):
    """تعديل بيانات الأصل ويُعاد احتساب إهلاكه وقيوده. تكلفة وتاريخ وتصنيف الأصل المأخوذ من مستند تتبع المستند."""
    E.require_perm("modify", "تعديل أصل ثابت")
    a = get_asset(asset_id)
    if a is None:
        raise UserError("الأصل غير موجود.")
    if a["key"]:
        account, purchase_date, cost = a["account"], a["date"], a["cost"]
    d = _as_date(purchase_date or a["date"], "تاريخ الاقتناء")
    start = _as_date(start_date or d, "تاريخ بدء الاستخدام")
    name, cost, salvage, life = _check(name, a["cost"] if cost is None else cost, salvage, life)
    account = account or a["account"]
    with db() as conn:
        conn.execute("UPDATE fixed_assets SET asset_name=?, purchase_date=?, start_date=?, purchase_cost=?, salvage_value=?, "
                     "useful_life_years=?, monthly_depreciation=?, account_code=? WHERE asset_id=?",
                     (name, d, start, cost, salvage, life, _monthly(cost, salvage, life), account, int(asset_id)))


def set_asset_status(asset_id, excluded):
    """استبعاد أصل من السجل والإهلاك (مثل بند ليس أصلاً) أو إعادته. لا يغيّر قيد شرائه."""
    E.require_perm("modify", "استبعاد أصل ثابت")
    with db() as conn:
        r = conn.execute("SELECT COALESCE(source_key,'') FROM fixed_assets WHERE asset_id=?", (int(asset_id),)).fetchone()
        if r is None:
            raise UserError("الأصل غير موجود.")
        conn.execute("UPDATE fixed_assets SET status=? WHERE asset_id=?", (EXCLUDED if excluded else ACTIVE, int(asset_id)))


def depreciation_schedule(d_from=None, d_to=None, asset_id=None):
    """جدول الإهلاك من قيوده المرحّلة: [dict(gl_id, date, asset_id, code, name, dep_acc, amount)]."""
    _ledger.sync_ledger()
    with db() as conn:
        return [dict(zip(("date", "asset_id", "code", "name", "exp", "acc", "amount"), r)) for r in conn.execute(
            "SELECT g.entry_date, a.asset_id, a.asset_code, a.asset_name, MAX(CASE WHEN l.debit>0 THEN l.account_code END), "
            "MAX(CASE WHEN l.credit>0 THEN l.account_code END), SUM(l.debit) FROM gl_entries g "
            "JOIN gl_lines l ON l.gl_id=g.gl_id JOIN fixed_assets a ON a.asset_id=g.source_id WHERE g.source_type='asset' "
            "AND g.entry_date BETWEEN ? AND ? AND (? IS NULL OR a.asset_id=?) AND COALESCE(a.status,'')!=? "
            "GROUP BY g.gl_id, g.entry_date, a.asset_id, a.asset_code, a.asset_name ORDER BY g.entry_date DESC, a.asset_id",
            (d_from or "0000-01-01", d_to or "9999-12-31", asset_id, asset_id, EXPENSED))]


def asset_plan(a):
    """خطة إهلاك أصل حتى نهاية عمره: [(آخر الشهر، القسط، المجمع، صافي القيمة الدفترية، مرحّل؟)]. المصروف المباشر: لا خطة."""
    if a.get("status") == EXPENSED:
        return []
    out, prev = [], 0.0
    for d in E.depreciation_dates(a["start"], a["life"]):
        acc = E.accumulated_depreciation(a["cost"], a["salvage"], a["life"], a["start"], d)
        out.append((d.isoformat(), round(acc - prev, 2), acc, round(a["cost"] - acc, 2), d <= date.today()))
        prev = acc
    return out


def run_depreciation():
    """ترحيل الإهلاك المستحق حتى آخر شهر مكتمل (يعمل تلقائياً أيضاً؛ إعادة التشغيل لا تكرر شيئاً). يرجع (عدد القيود، الإجمالي)."""
    E.require_perm("assets", "تشغيل الإهلاك")
    with db() as conn:
        conn.execute("INSERT INTO gl_queue SELECT 'asset', asset_id FROM fixed_assets WHERE 1 ON CONFLICT DO NOTHING")
    rows = depreciation_schedule()
    return len(rows), round(sum(r["amount"] for r in rows), 2)


def asset_reconciliation():
    """مطابقة السجل مع الدفتر لكل حساب أصل: [(الحساب، الاسم، تكلفة السجل، تكلفة الدفتر، الفرق)]."""
    reg = defaultdict(float)
    for a in list_assets():
        reg[a["account"]] += a["cost"]
    _, data = _ledger.gl_balances("0000-01-01", E.today())
    names = dict(asset_accounts())
    out = []
    for acc in sorted(set(names) | set(reg)):
        o, dr, cr = data.get(acc, (0.0, 0.0, 0.0))
        g, r = round(o + dr - cr, 2), round(reg.get(acc, 0.0), 2)
        if abs(g) > 0.005 or abs(r) > 0.005:
            out.append((acc, names.get(acc, "غير مصنف"), r, g, round(g - r, 2)))
    return out
