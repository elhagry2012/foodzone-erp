# -*- coding: utf-8 -*-
"""
مرجع قائمة الدخل (P&L) من HansaWorld Standard ERP — للمقارنة والمطابقة (Variance) فقط.

- مسار مستقل تماماً عن hw_pl_reference (الذي يقسم فترات الميزان ويعيد بناء قيود): هنا جدولان خاصان
  (pl_compare_refs / pl_compare_lines) لا يُقرأان من أي قيد أو ترحيل أو تقرير محاسبي، بلا مشغلات، ولا يُصفَّران.
- القراءة مرنة: Excel / CSV / PDF (نص التقرير) / نص منسوخ. تُتجاهل ترويسات وتذييلات الصفحات، ويُعرف البند بكود الحساب
  أولاً ثم باسمه (مع توحيد الهمزات والياء والتاء المربوطة والحروف المركبة والأخطاء الإملائية الشائعة في التصدير)،
  وتُفصل الأقسام والإجماليات الفرعية والنهائية عن البنود التفصيلية.
- الإشارة: تصدير Standard ERP مدين موجب (الإيرادات والربح بالسالب). في المقارنة: الإيرادات والمصروفات موجبة،
  وصافي الربح = الإيرادات − التكاليف والمصروفات (موجب = ربح)، ويُتحقق من سطر صافي الربح المصدَّر بقيمته المطلقة.
- العملة: SAR.
"""
import io
import math
import re
import sqlite3
import unicodedata
from datetime import datetime

import pandas as pd

from . import engine as E
from .engine import db, Report, UserError, fmt

CURRENCY = "SAR"
TOL = 0.05   # فرق تقريب مقبول (ريال)

PL_COMPARE_SQL = """
CREATE TABLE IF NOT EXISTS pl_compare_refs (
    ref_id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_from TEXT NOT NULL,
    period_to TEXT NOT NULL,
    acc_from TEXT,
    acc_to TEXT,
    currency TEXT NOT NULL DEFAULT 'SAR',
    sign_mode TEXT NOT NULL,
    source_name TEXT,
    imported_by TEXT,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (period_from, period_to)
);
CREATE TABLE IF NOT EXISTS pl_compare_lines (
    ref_id INTEGER NOT NULL REFERENCES pl_compare_refs(ref_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,            -- account | section | subtotal | total
    section TEXT,                  -- revenue | other_rev | cogs | opex | admin | other_exp | zakat
    total_key TEXT,                -- gross | gross_other | net_before | net_after (لسطور الإجماليات النهائية)
    account_code TEXT,
    account_name TEXT,
    period_amount REAL,            -- كما في التقرير (بعد تصحيح علامة السالب المنقولة في PDF)
    accum_amount REAL,
    PRIMARY KEY (ref_id, seq)
);
"""

# ---------------------------------------------------------------- توحيد النص
_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ی": "ي", "ى": "ي", "ئ": "ي", "ک": "ك",
                         "ة": "ه", "ؤ": "و", "ـ": None})
_TYPOS = (("exepenses", "expenses"), ("expences", "expenses"), ("expensess", "expenses"), ("exepense", "expense"),
          ("loos", "loss"), ("befor ", "before "), ("profite", "profit"), ("revenus", "revenues"),
          ("adminstration", "administration"), ("administrative", "administration"), ("&", " and "))


def norm(text):
    """توحيد للمطابقة: NFKC (يفك ﻻ وأشكال العرض)، بلا تشكيل، همزات/ياء/تاء موحدة، أخطاء إملائية شائعة، مسافات مفردة."""
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = "".join(ch for ch in t if not unicodedata.category(ch).startswith("M"))
    t = t.translate(_AR_MAP).lower()
    t = re.sub(r"[^\w&]+", " ", t + " ")
    for a, b in _TYPOS:
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


# الأقسام: (المفتاح، الاسم العربي، طبيعة الرصيد) — الترتيب = ترتيب العرض
SECTIONS = [("revenue", "الإيرادات", "cr"), ("other_rev", "إيرادات أخرى", "cr"), ("cogs", "تكلفة المبيعات", "dr"),
            ("opex", "المصروفات التشغيلية / البيعية", "dr"), ("admin", "المصروفات الإدارية", "dr"),
            ("other_exp", "مصروفات أخرى", "dr"), ("zakat", "الزكاة", "dr")]
SECTION_NAME = {k: n for k, n, _ in SECTIONS}
SECTION_NATURE = {k: s for k, _, s in SECTIONS}
_SECTION_WORDS = [  # (عبارات موحدة، القسم) — الأطول أولاً
    (("other revenues", "other revenue", "other income", "ايرادات اخري", "ايرادات اخرى"), "other_rev"),
    (("cost of sale expenses", "cost of sales expenses", "cost of sale", "cost of sales", "cost of goods sold",
      "تكلفه المبيعات", "تكاليف المبيعات"), "cogs"),
    (("operating expenses", "selling expenses", "sales expenses", "مصروفات تشغيليه", "مصاريف بيعيه", "مصروفات بيعيه",
      "مصاريف تشغيليه"), "opex"),
    (("administration expenses", "administrative expenses", "general and administration expenses",
      "مصروفات اداريه", "مصاريف اداريه", "مصاريف عموميه واداريه"), "admin"),
    (("other expenses", "مصروفات اخري", "مصاريف اخري", "مصروفات اخرى", "مصاريف اخرى"), "other_exp"),
    (("zakat", "زكاه", "الزكاه"), "zakat"),
    (("revenues", "revenue", "sales", "income", "الايرادات", "ايرادات", "ايراد", "المبيعات"), "revenue"),
]
_TOTAL_WORDS = [  # الإجماليات النهائية (بعد توحيد النص)
    (("net profit or loss after zakat", "net profit after zakat", "net loss after zakat", "net profit or loss",
      "صافي الربح بعد الزكاه", "صافي الربح او الخساره بعد الزكاه", "صافي الربح او الخساره"), "net_after"),
    (("net profit before zakat", "net loss before zakat", "صافي الربح قبل الزكاه"), "net_before"),
    (("gross profit after add other revenues", "gross profit after other revenues", "gross profit after add other"),
     "gross_other"),
    (("gross profit", "gross loss", "مجمل الربح", "اجمالي الربح"), "gross"),
]
TOTAL_NAME = {"gross": "Gross Profit (كما في التقرير)", "gross_other": "Gross Profit After Add Other Revenues",
              "net_before": "Net Profit Before Zakat", "net_after": "Net Profit Or Loss After Zakat"}

# ترويسات وتذييلات صفحات Standard ERP (بعد التوحيد) — السطر الذي يحتويها بلا كود حساب يُتجاهل
_NOISE = ("standard erp", "print date", "page ", "last reg date", "budget period", "exact notation", "comparison",
          "only used accounts", "first page", "last page", "profit and loss", "profit loss", "acc period",
          "period accumulated", "accumulated in")
_DATE_RANGE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\s*[:\-–]\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})")
_CODE = re.compile(r"^\d{4,8}$")
_AMOUNT = re.compile(r"^\(?[-−–]?\d{1,3}(?:,\d{3})*(?:\.\d+)?\)?[-−–]?$|^\(?[-−–]?\d+(?:\.\d+)?\)?[-−–]?$")


def _date(d, m, y):
    y = int(y)
    y = y + 2000 if y < 100 else y
    return datetime(y, int(m), int(d)).strftime("%Y-%m-%d")


def _amount(tok):
    """رقم من خلية/نص: فواصل الآلاف، الأقواس = سالب، علامة سالب في البداية أو النهاية. None لو ليس رقماً."""
    if isinstance(tok, bool):
        return None
    if isinstance(tok, (int, float)):
        return None if (isinstance(tok, float) and math.isnan(tok)) else float(tok)
    t = unicodedata.normalize("NFKC", str(tok)).strip().replace("‏", "").replace("‎", "")
    if not t or "%" in t or "/" in t or not _AMOUNT.match(t):
        return None
    neg = t.startswith("(") and t.endswith(")") or t[:1] in "-−–" or t[-1:] in "-−–"
    v = float(re.sub(r"[^\d.]", "", t) or 0)
    return -v if neg else v


def _match(words, table):
    for phrases, key in table:
        for ph in phrases:
            if words == ph or words.startswith(ph + " ") or words.endswith(" " + ph):
                return key
    return None


# ---------------------------------------------------------------- قراءة الملف
def _pdf_lines(raw):
    try:
        import pypdf
    except ImportError:
        raise UserError("قراءة PDF تحتاج مكتبة pypdf (مدرجة في requirements.txt). أو ارفع نسخة Excel من التقرير.")
    try:
        reader = pypdf.PdfReader(io.BytesIO(raw))
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
    except Exception as e:  # noqa: BLE001
        raise UserError(f"تعذر قراءة ملف PDF: {e}")
    if not text.strip():
        raise UserError("ملف PDF بلا نص قابل للقراءة (صورة ممسوحة؟). صدّر التقرير من Standard ERP كـ Excel أو PDF نصي.")
    return [ln.split() for ln in text.splitlines() if ln.strip()]


def read_rows(src, name=None):
    """سطور التقرير كقوائم خلايا (أرقام Excel تبقى أرقاماً، ونص PDF/TXT يُقسم لكلمات)."""
    name = str(name or getattr(src, "name", src) or "").lower()
    raw = src.read() if hasattr(src, "read") else open(src, "rb").read()
    if name.endswith(".pdf") or raw[:5] == b"%PDF-":
        return _pdf_lines(raw)
    if name.endswith(".txt"):
        text = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, bytes) else raw
        return [ln.split() for ln in text.splitlines() if ln.strip()]
    try:
        if name.endswith(".csv"):
            sheets = {"csv": pd.read_csv(io.BytesIO(raw), header=None, dtype=object)}
        else:
            sheets = pd.read_excel(io.BytesIO(raw), sheet_name=None, header=None, dtype=object)
    except Exception as e:  # noqa: BLE001
        raise UserError(f"تعذر قراءة ملف قائمة الدخل: {e}")
    rows = []
    for df in sheets.values():
        for rec in df.itertuples(index=False):
            cells = []
            for v in rec:
                if v is None or (isinstance(v, float) and math.isnan(v)):
                    continue
                if isinstance(v, (datetime, pd.Timestamp)):
                    cells.append(pd.Timestamp(v).strftime("%d/%m/%Y"))
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    cells.append(float(v))
                elif str(v).strip():
                    cells.append(str(v).strip())
            if cells:
                rows.append(cells)
    return rows


def _chart_names(conn):
    """{الاسم الموحد: الكود} لحسابات الإيرادات والمصروفات (لتعرّف البنود بلا كود). الأسماء المكررة تُستبعد."""
    seen, dup = {}, set()
    try:
        rows = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE account_type IN (?,?)",
                            (E.TYPE_REV, E.TYPE_EXP)).fetchall()
    except sqlite3.Error:
        return {}
    for code, name in rows:
        k = norm(name)
        if k in seen and seen[k] != code:
            dup.add(k)
        seen[k] = code
    return {k: v for k, v in seen.items() if k not in dup}


def _section_by_code(code, chart_types):
    c = str(code)
    if chart_types.get(c) == E.TYPE_REV or c[:1] == "3":
        return "revenue"
    if c == "41125":   # إيجار سيارات: مصروف آخر (مثل لوحة المؤشرات وقوائم IFRS) لا تكلفة مبيعات
        return "other_exp"
    if c[:2] == "41":
        return "cogs"
    if c[:2] in ("42", "43", "44"):
        return "opex"
    return "admin"


def parse_report(rows, chart_names=None, chart_types=None):
    """تحليل تقرير Profit & Loss. يرجع dict(period, acc_period, lines=[dict(kind, section, total_key, code, name,
    period, accum)], ignored, notes). لا يرمي بسبب صف غير مفهوم: يُسجَّل في ignored."""
    chart_names, chart_types = chart_names or {}, chart_types or {}
    period = acc_period = None
    lines, ignored, notes = [], [], []
    section = None
    extra_cols = 0
    for cells in rows:
        text = " ".join(f"{c:.2f}" if isinstance(c, float) else str(c) for c in cells)
        ntext = norm(text)
        m = _DATE_RANGE.search(text)
        if m:
            try:
                rng = (_date(*m.group(1, 2, 3)), _date(*m.group(4, 5, 6)))
            except ValueError:
                rng = None
            if rng and "acc period" in ntext:
                acc_period = acc_period or rng
            elif rng and "budget" not in ntext and "period" in ntext:
                period = period or rng
            continue
        # كود الحساب: أول خلية رقمية صحيحة 4-8 أرقام (Excel قد يحفظه 31110.0)
        code, words, amts, flip_next = None, [], [], False
        for c in cells:
            if code is None and not words and not amts:
                if isinstance(c, float) and c.is_integer() and _CODE.match(str(int(c))):
                    code = str(int(c))
                    continue
                if isinstance(c, str) and _CODE.match(c.strip()):
                    code = c.strip()
                    continue
            a = _amount(c)
            if a is not None:
                if flip_next and a > 0 and isinstance(c, str) and c.strip()[:1] not in "-−–(":
                    a = -a   # PDF من اليمين لليسار: علامة السالب التصقت بآخر كلمة في الاسم («مجمدات- 1,921,225.56»)
                flip_next = False
                amts.append(a)
                continue
            if amts:   # كلمة بعد الأرقام (تعليق/عمود إضافي): لا تُعد من الاسم
                continue
            w = str(c).strip()
            if len(w) > 1 and w[-1] in "-−–" and not w[-2].isdigit():
                w, flip_next = w[:-1].strip(), True
            elif w in ("-", "−", "–"):
                flip_next = True
                words.append(w)
                continue
            else:
                flip_next = False
            if w:
                words.append(w)
        name = " ".join(x for x in words).strip(" -")
        nname = norm(name)
        if code is None and any(n in ntext for n in _NOISE):
            ignored.append(text)
            continue
        if len(amts) > 2:
            extra_cols += 1
        p_amt = amts[0] if amts else None
        a_amt = amts[1] if len(amts) > 1 else None
        if code is None:
            total_key = _match(nname, _TOTAL_WORDS)
            if total_key and amts:
                lines.append(dict(kind="total", section=None, total_key=total_key, code=None, name=name,
                                  period=p_amt, accum=a_amt))
                continue
            if nname.startswith("total ") or nname.startswith("اجمالي ") or nname.startswith("مجموع "):
                sec = _match(re.sub(r"^(total|اجمالي|مجموع) ", "", nname), _SECTION_WORDS) or section
                if amts:
                    lines.append(dict(kind="subtotal", section=sec, total_key=None, code=None, name=name,
                                      period=p_amt, accum=a_amt))
                else:
                    ignored.append(text)
                continue
            sec = _match(nname, _SECTION_WORDS)
            if sec and not amts:
                section = sec
                lines.append(dict(kind="section", section=sec, total_key=None, code=None, name=name,
                                  period=None, accum=None))
                continue
            code = chart_names.get(nname) if amts else None   # بند بلا كود: يُعرف باسمه في دليل الحسابات
            if code is None:
                ignored.append(text)
                continue
        if not amts:
            ignored.append(text)
            continue
        sec = section or _section_by_code(code, chart_types)
        lines.append(dict(kind="account", section=sec, total_key=None, code=code, name=name or code,
                          period=p_amt, accum=a_amt))
    if extra_cols:
        notes.append(f"{extra_cols} سطر فيه أرقام إضافية بعد عمودي Period / Accumulated (حسابات جانبية؟): تُجوهلت.")
    return dict(period=period, acc_period=acc_period, lines=lines, ignored=ignored, notes=notes)


# ---------------------------------------------------------------- الإشارة والمجاميع
def sign_mode(lines):
    """debit (تصدير Standard ERP: مدين موجب، الإيرادات سالبة) / credit (الإيرادات موجبة والمصروفات سالبة) /
    absolute (كل البنود موجبة). يُستنتج من بنود الإيرادات والمصروفات."""
    rev = sum((ln["period"] or 0) + (ln["accum"] or 0) for ln in lines
              if ln["kind"] == "account" and SECTION_NATURE.get(ln["section"]) == "cr")
    exp = sum((ln["period"] or 0) + (ln["accum"] or 0) for ln in lines
              if ln["kind"] == "account" and SECTION_NATURE.get(ln["section"]) == "dr")
    if rev < 0 or (rev == 0 and exp > 0):
        return "debit"
    return "credit" if exp < 0 else "absolute"


def display(amount, nature, mode):
    """مبلغ للعرض: الإيرادات والمصروفات موجبة بطبيعتها (عكس طبيعة الحساب = سالب)."""
    if amount is None:
        return None
    if mode == "debit":
        return -amount if nature == "cr" else amount
    if mode == "credit":
        return amount if nature == "cr" else -amount
    return amount


def summarize(lines, mode, col):
    """مجاميع الأقسام للعرض (موجبة) والأرباح: dict(sections, gross, gross_other, net_before, net_after)."""
    sec = {k: 0.0 for k, _, _ in SECTIONS}
    for ln in lines:
        if ln["kind"] == "account" and ln[col] is not None:
            sec[ln["section"]] += display(ln[col], SECTION_NATURE[ln["section"]], mode)
    sec = {k: round(v, 2) for k, v in sec.items()}
    gross = round(sec["revenue"] - sec["cogs"], 2)
    gross_other = round(gross + sec["other_rev"], 2)
    net_before = round(gross_other - sec["opex"] - sec["admin"] - sec["other_exp"], 2)
    return dict(sections=sec, gross=gross, gross_other=gross_other, net_before=net_before,
                net_after=round(net_before - sec["zakat"], 2))


def check_reported(lines, mode, col):
    """يقارن الإجماليات المصدَّرة بمجموع البنود. الربح يُقرأ بقيمته المطلقة وإشارته من الحساب (لا يُقرأ ربح كخسارة
    لأن التصدير يكتبه سالباً). يرجع [(الوصف، المصدَّر بعد ضبط الإشارة، المحسوب، الحالة)]."""
    s = summarize(lines, mode, col)
    out = []
    for ln in lines:
        v = ln[col]
        if v is None:
            continue
        if ln["kind"] == "subtotal" and ln["section"] in SECTION_NATURE:
            calc = s["sections"][ln["section"]]
            rep = display(v, SECTION_NATURE[ln["section"]], mode)
            out.append((ln["name"], rep, calc, "✓" if abs(rep - calc) <= TOL else "فرق داخل التقرير"))
        elif ln["kind"] == "total":
            key = ln["total_key"]
            cands = [s[k] for k in ("gross", "gross_other", "net_before", "net_after")]
            calc = s[key]
            if abs(abs(v) - abs(calc)) <= TOL:
                rep, st = calc, "✓"   # نفس القيمة؛ الإشارة من الحساب (ربح موجب = ربح)
            elif any(abs(abs(v) - abs(c)) <= TOL for c in cands):
                rep = next(c for c in cands if abs(abs(v) - abs(c)) <= TOL)
                st = "✓ (التقرير يعرض هذا الإجمالي بمستوى مختلف)"
            else:
                rep = -v if mode == "debit" else v
                st = "فرق داخل التقرير"
            out.append((ln["name"], rep, calc, st))
    return out


# ---------------------------------------------------------------- الاستيراد
def setup_pl_compare(conn):
    conn.executescript(PL_COMPARE_SQL)


E.INIT_HOOKS.append(setup_pl_compare)


def _chart(conn):
    try:
        types = dict(conn.execute("SELECT account_code, account_type FROM chart_of_accounts").fetchall())
    except sqlite3.Error:
        types = {}
    return _chart_names(conn), types


def preview_pl_reference(src, name=None, period_from=None, period_to=None, acc_from=None, acc_to=None):
    """قراءة وتحليل بدون حفظ. يرجع dict(period, acc_period, mode, lines, checks, ignored, notes, exists)."""
    rows = read_rows(src, name)
    with db() as conn:
        names, types = _chart(conn)
    pl = parse_report(rows, names, types)
    accounts = [ln for ln in pl["lines"] if ln["kind"] == "account"]
    if not accounts:
        raise UserError("لم أجد بنود حسابات في الملف (سطر فيه كود حساب أو اسم حساب من الدليل ومبلغ).")
    f = E.parse_date(period_from) if period_from else (pl["period"][0] if pl["period"] else None)
    t = E.parse_date(period_to) if period_to else (pl["period"][1] if pl["period"] else None)
    if not f or not t:
        raise UserError("لم أجد فترة التقرير في الملف (Period dd/mm/yyyy : dd/mm/yyyy): أدخل التاريخين.")
    if f > t:
        raise UserError("بداية فترة التقرير بعد نهايتها.")
    af = E.parse_date(acc_from) if acc_from else (pl["acc_period"][0] if pl["acc_period"] else None)
    at = E.parse_date(acc_to) if acc_to else (pl["acc_period"][1] if pl["acc_period"] else None)
    notes = list(pl["notes"])
    has_acc = any(ln["accum"] is not None for ln in accounts)
    if has_acc and not af and all(abs((ln["accum"] or 0.0) - (ln["period"] or 0.0)) <= 0.005 for ln in accounts):
        af, at = f, t   # العمودان متطابقان في كل البنود: نفس الفترة (مثل تصدير تراكمي منذ بداية النشاط)
        notes.append(f"عمود Accumulated يساوي عمود Period في كل البنود: يُقارن بنفس الفترة {af} → {at}.")
    elif has_acc and not af:
        af, at = f"{t[:4]}-01-01", t
        notes.append(f"لم أجد Acc Period في الملف: عمود Accumulated يُقارن بالفترة {af} → {at} (أول السنة حتى نهاية الفترة).")
    if not has_acc:
        af = at = None
    mode = sign_mode(pl["lines"])
    checks = check_reported(pl["lines"], mode, "period") + (check_reported(pl["lines"], mode, "accum") if has_acc else [])
    with db() as conn:
        setup_pl_compare(conn)
        exists = conn.execute("SELECT ref_id FROM pl_compare_refs WHERE period_from=? AND period_to=?", (f, t)).fetchone()
    return dict(period=(f, t), acc_period=(af, at) if af else None, mode=mode, lines=pl["lines"], checks=checks,
                ignored=pl["ignored"], notes=notes, exists=bool(exists), accounts=len(accounts))


def import_pl_reference_compare(src, name=None, period_from=None, period_to=None, acc_from=None, acc_to=None,
                                replace=False):
    """حفظ مرجع P&L للمقارنة فقط (لا قيود ولا حركات). نفس الفترة موجودة: تُرفض إلا باستبدال صريح (replace=True)،
    والاستبدال داخل معاملة واحدة بعد نسخة احتياطية. يرجع dict(ref_id, replaced, ...معاينة)."""
    E.require_perm("import", "استيراد مرجع قائمة الدخل للمقارنة")
    pv = preview_pl_reference(src, name, period_from, period_to, acc_from, acc_to)
    f, t = pv["period"]
    if pv["exists"] and not replace:
        raise UserError(f"يوجد مرجع P&L مستورد للفترة {f} → {t}. حدّد «استبدال المرجع الموجود» لتحديثه.")
    E.backup_database("before_pl_compare")
    af, at = pv["acc_period"] or (None, None)
    with db() as conn:
        setup_pl_compare(conn)
        old = conn.execute("SELECT ref_id FROM pl_compare_refs WHERE period_from=? AND period_to=?", (f, t)).fetchone()
        if old:
            conn.execute("DELETE FROM pl_compare_lines WHERE ref_id=?", (old[0],))
            conn.execute("DELETE FROM pl_compare_refs WHERE ref_id=?", (old[0],))
        cur = conn.execute("INSERT INTO pl_compare_refs (period_from, period_to, acc_from, acc_to, currency, sign_mode, "
                           "source_name, imported_by) VALUES (?,?,?,?,?,?,?,?)",
                           (f, t, af, at, CURRENCY, pv["mode"], str(name or getattr(src, "name", "") or ""),
                            E.current_user_name()))
        rid = cur.lastrowid
        conn.executemany("INSERT INTO pl_compare_lines (ref_id, seq, kind, section, total_key, account_code, account_name, "
                         "period_amount, accum_amount) VALUES (?,?,?,?,?,?,?,?,?)",
                         [(rid, i, ln["kind"], ln["section"], ln["total_key"], ln["code"], ln["name"], ln["period"],
                           ln["accum"]) for i, ln in enumerate(pv["lines"])])
    pv.update(ref_id=rid, replaced=bool(old))
    return pv


def list_pl_compare_refs():
    """[(ref_id، من، إلى، تراكمي من، تراكمي إلى، عدد البنود، الملف، استورده، وقت الاستيراد)] الأحدث أولاً."""
    with db() as conn:
        try:
            return conn.execute("SELECT r.ref_id, r.period_from, r.period_to, r.acc_from, r.acc_to, "
                                "(SELECT COUNT(*) FROM pl_compare_lines l WHERE l.ref_id=r.ref_id AND l.kind='account'), "
                                "r.source_name, r.imported_by, r.imported_at FROM pl_compare_refs r "
                                "ORDER BY r.period_to DESC, r.period_from DESC").fetchall()
        except sqlite3.OperationalError:
            return []


def remove_pl_compare_ref(ref_id):
    """حذف مرجع واحد (صلاحية الاستيراد + نسخة احتياطية). لا يمس أي بيانات أخرى."""
    E.require_perm("import", "حذف مرجع قائمة الدخل للمقارنة")
    E.backup_database("before_pl_compare_remove")
    with db() as conn:
        conn.execute("DELETE FROM pl_compare_lines WHERE ref_id=?", (int(ref_id),))
        return conn.execute("DELETE FROM pl_compare_refs WHERE ref_id=?", (int(ref_id),)).rowcount


# ---------------------------------------------------------------- المقارنة
def system_pl(conn, d_from, d_to):
    """الفعلي بالنظام من الدفتر العام الكامل لكل حساب إيرادات/مصروفات: {الكود: (الاسم، النوع، المبلغ للعرض موجب بطبيعته)}.
    يشمل الترحيل الآلي للمستندات (gl_lines) والقيود اليومية (journal_lines): سندات القيد اليدوية، وقيود مصروفات ميزان
    HansaWorld وتسوية التكلفة، والخصومات والإشعارات — نفس مصدر ميزان المراجعة وقائمة الدخل."""
    from . import ledger
    ledger.process_gl_queue(conn)
    out = {}
    for code, name, typ, d, c in conn.execute(
            f"SELECT u.acc, MAX(a.account_name), MAX(a.account_type), SUM(u.dr), SUM(u.cr) "
            f"FROM ({ledger._GL_UNION}) u JOIN chart_of_accounts a ON a.account_code=u.acc "
            "WHERE u.d BETWEEN ? AND ? AND a.account_type IN (?,?) GROUP BY u.acc",
            (d_from, d_to, E.TYPE_REV, E.TYPE_EXP)):
        amt = ((c or 0) - (d or 0)) if typ == E.TYPE_REV else ((d or 0) - (c or 0))
        if abs(amt) > 0.005:
            out[code] = (name, typ, round(amt, 2))
    return out


def _var(a, b):
    if a is None and b is None:
        return None, None, ""
    a, b = a or 0.0, b or 0.0
    v = round(b - a, 2)
    pct = round(v / abs(a) * 100, 2) if abs(a) > 0.005 else None
    return v, pct, ("✓ مطابق" if abs(v) <= TOL else "فرق")


def compare_report(ref_id=None):
    """تقرير المقارنة (SAR): كل بند HansaWorld مقابل النظام (الفترة والتراكمي)، إجمالي كل قسم، مجمل وصافي الربح،
    وبنود موجودة في النظام فقط. موجب = إيراد/مصروف بطبيعته، وصافي الربح الموجب = ربح."""
    with db() as conn:
        try:
            if ref_id is None:
                row = conn.execute("SELECT ref_id FROM pl_compare_refs ORDER BY period_to DESC, period_from DESC "
                                   "LIMIT 1").fetchone()
                ref_id = row[0] if row else None
            hdr = conn.execute("SELECT period_from, period_to, acc_from, acc_to, sign_mode, source_name FROM "
                               "pl_compare_refs WHERE ref_id=?", (ref_id,)).fetchone() if ref_id else None
        except sqlite3.OperationalError:
            hdr = None
        if not hdr:
            raise UserError("لم يُستورد مرجع P&L للمقارنة بعد.")
        f, t, af, at, mode, src = hdr
        lines = [dict(kind=k, section=s, total_key=tk, code=c, name=n, period=p, accum=a) for k, s, tk, c, n, p, a in
                 conn.execute("SELECT kind, section, total_key, account_code, account_name, period_amount, accum_amount "
                              "FROM pl_compare_lines WHERE ref_id=? ORDER BY seq", (ref_id,))]
        same_note = None
        accs = [ln for ln in lines if ln["kind"] == "account" and ln["accum"] is not None]
        if af and (af, at) != (f, t) and accs and all(abs(ln["accum"] - (ln["period"] or 0.0)) <= 0.005 for ln in accs):
            same_note = (f"عمود Accumulated في الملف يساوي عمود Period في كل البنود، فهو لنفس الفترة {f} → {t} "
                         f"(لا {af} → {at}) ويُقارن بها.")
            af, at = f, t
        sys_p = system_pl(conn, f, t)
        sys_a = system_pl(conn, af, at) if af else {}
    has_acc = bool(af)
    cols = [("القسم", "t"), ("الحساب", "t"), ("الاسم", "t"), (f"HansaWorld الفترة ({CURRENCY})", "m"),
            (f"النظام الفترة ({CURRENCY})", "m"), ("الفرق الفترة (النظام − HansaWorld)", "m"), ("الفرق %", "p"),
            ("الحالة", "t")]
    if has_acc:
        cols += [(f"HansaWorld التراكمي ({CURRENCY})", "m"), (f"النظام التراكمي ({CURRENCY})", "m"),
                 ("الفرق التراكمي", "m"), ("الحالة التراكمي", "t")]
    rows, styles = [], {}
    acc = [ln for ln in lines if ln["kind"] == "account"]
    seen = {ln["code"] for ln in acc}
    sys_sec = {"p": {k: 0.0 for k, _, _ in SECTIONS}, "a": {k: 0.0 for k, _, _ in SECTIONS}}

    def add(sec_label, code, name, hp, sp, ha=None, sa=None, style=None):
        v, pct, stt = _var(hp, sp)
        r = [sec_label, code or "", name, hp, sp, v, pct, stt]
        if has_acc:
            va, _, sta = _var(ha, sa)
            r += [ha, sa, va, sta]
        if style:
            styles[len(rows)] = style
        rows.append(tuple(r))

    for key, label, nature in SECTIONS:
        items = [ln for ln in acc if ln["section"] == key]
        extra = sorted(c for c in set(sys_p) | set(sys_a) if c not in seen
                       and _section_by_code(c, {c: (sys_p.get(c) or sys_a.get(c))[1]}) == key)
        if not items and not extra:
            continue
        add(label, "", "", None, None, style="group")
        for ln in items:
            sp = sys_p.get(ln["code"], (None, None, 0.0))[2]
            sa = sys_a.get(ln["code"], (None, None, 0.0))[2] if has_acc else None
            sys_sec["p"][key] += sp
            sys_sec["a"][key] += sa or 0.0
            add(label, ln["code"], ln["name"], display(ln["period"], nature, mode), sp,
                display(ln["accum"], nature, mode), sa)
        for c in extra:   # في النظام فقط (ليس في تقرير HansaWorld)
            sp = sys_p.get(c, (None, None, 0.0))[2]
            sa = sys_a.get(c, (None, None, 0.0))[2] if has_acc else None
            sys_sec["p"][key] += sp
            sys_sec["a"][key] += sa or 0.0
            add(label, c, (sys_p.get(c) or sys_a.get(c))[0] + " (في النظام فقط)", 0.0, sp, 0.0 if has_acc else None, sa)
    hw_p, hw_a = summarize(lines, mode, "period"), (summarize(lines, mode, "accum") if has_acc else None)

    def sys_totals(sec):
        gross = sec["revenue"] - sec["cogs"]
        gross_o = gross + sec["other_rev"]
        nb = gross_o - sec["opex"] - sec["admin"] - sec["other_exp"]
        return dict(sections=sec, gross=round(gross, 2), gross_other=round(gross_o, 2), net_before=round(nb, 2),
                    net_after=round(nb - sec["zakat"], 2))

    st_p, st_a = sys_totals(sys_sec["p"]), sys_totals(sys_sec["a"])
    add("الإجماليات", "", "", None, None, style="group")
    for key, label, _ in SECTIONS:
        if hw_p["sections"][key] or st_p["sections"][key] or (hw_a and hw_a["sections"][key]):
            add("الإجماليات", "", f"إجمالي {label}", hw_p["sections"][key], round(st_p["sections"][key], 2),
                hw_a["sections"][key] if hw_a else None, round(st_a["sections"][key], 2) if hw_a else None, "sub")
    for key, label in (("gross", "مجمل الربح (الإيرادات − تكلفة المبيعات)"),
                       ("gross_other", "مجمل الربح بعد الإيرادات الأخرى"),
                       ("net_before", "صافي الربح قبل الزكاة"), ("net_after", "صافي الربح بعد الزكاة")):
        add("الأرباح", "", label, hw_p[key], st_p[key], hw_a[key] if hw_a else None, st_a[key] if hw_a else None, "net")
    notes = [f"مرجع للمقارنة فقط ({src or 'ملف'}) — لا يُرحَّل ولا يُحتسب في حسابات النظام. العملة: {CURRENCY}.",
             "الإيرادات والمصروفات موجبة بطبيعتها؛ صافي الربح الموجب = ربح والسالب = خسارة "
             f"(تصدير Standard ERP يكتب الإيرادات والربح بالسالب — نمط الإشارة المكتشف: {mode}).",
             "النظام = الدفتر العام لنفس الفترة. «في النظام فقط» = حساب له حركة في النظام وليس في تقرير HansaWorld."]
    if same_note:
        notes.append(same_note)
    net = hw_p["net_after"]
    notes.append(f"صافي {'الربح' if net >= 0 else 'الخسارة'} حسب HansaWorld للفترة {f} → {t}: {fmt(abs(net))} {CURRENCY}"
                 + (f" • التراكمي {af} → {at}: {'ربح' if hw_a['net_after'] >= 0 else 'خسارة'} {fmt(abs(hw_a['net_after']))} "
                    f"{CURRENCY}" if hw_a else ""))
    for name_, rep, calc, stt in check_reported(lines, mode, "period") + (check_reported(lines, mode, "accum") if has_acc else []):
        if not stt.startswith("✓"):
            notes.append(f"تنبيه داخل تقرير HansaWorld: «{name_}» = {fmt(rep)} بينما مجموع بنوده {fmt(calc)}.")
    rep = Report("مقارنة قائمة الدخل مع مرجع HansaWorld (P&L)", cols, rows, None, notes,
                 f"الفترة {f} → {t}" + (f" • التراكمي {af} → {at}" if has_acc else "") + f" • {CURRENCY}")
    rep.row_styles = styles
    return rep


def dashboard_bridge():
    """ربط لوحة المؤشرات بآخر مرجع P&L (للعرض فقط): نفس فترة المرجع من الدفتر العام مقابل p&l.xlsx.
    «قبل التصحيح» = المعادلة السابقة (41201 كما في دفتر HansaWorld، بلا تصحيح إشعارات المردود المسجلة على 22380).
    يرجع dict(period, source, rows=[(البند، p&l.xlsx، قبل التصحيح، النظام، الفرق، السبب)]) أو None بلا مرجع."""
    with db() as conn:
        try:
            hdr = conn.execute("SELECT ref_id, period_from, period_to, sign_mode, source_name FROM pl_compare_refs "
                               "ORDER BY period_to DESC, period_from DESC LIMIT 1").fetchone()
        except sqlite3.OperationalError:
            hdr = None
        if not hdr:
            return None
        rid, f, t, mode, src = hdr
        ref = {"sales": 0.0, "other_rev": 0.0, "main": 0.0, "returns": 0.0, "selling": 0.0, "admin": 0.0, "other": 0.0}
        sysv = dict(ref)

        def bucket(code, typ_rev):
            c = str(code)
            if typ_rev:
                return "sales" if c.startswith(E.HW_SALES_PREFIX) else "other_rev"
            if c == "41125":
                return "other"
            if c.startswith("412"):
                return "returns"
            return {"41": "main", "43": "selling"}.get(c[:2]) or ("other" if c[:1] == "4" else "admin")

        ref_codes = set()
        for code, sec, amt in conn.execute("SELECT account_code, section, period_amount FROM pl_compare_lines "
                                           "WHERE ref_id=? AND kind='account'", (rid,)):
            nature = SECTION_NATURE.get(sec, "dr")
            ref[bucket(code, nature == "cr")] += display(amt or 0.0, nature, mode)
            ref_codes.add(str(code))
        for code, (_n, typ, amt) in system_pl(conn, f, t).items():
            sysv[bucket(code, typ == E.TYPE_REV)] += amt
        fix = sum(x["amount"] for x in E.hw_returns_fix(conn) if f <= x["date"] <= t)
    before = dict(sysv, returns=sysv["returns"] + fix)
    for d in (ref, before, sysv):
        d["cogs"] = d["main"] + d["returns"]
        d["gross"] = d["sales"] - d["cogs"]
        d["opex"] = d["selling"] + d["admin"]
        d["net"] = d["gross"] + d["other_rev"] - d["opex"] - d["other"]
    miss = 0.0 if any(c.startswith("412") for c in ref_codes) else round(sysv["returns"], 2)
    out = []
    for key, label in (("sales", "صافي المبيعات"), ("main", "تكلفة المبيعات 41110"), ("returns", "مردود مشتريات 41201"),
                       ("cogs", "إجمالي تكلفة المبيعات"), ("gross", "مجمل الربح"),
                       ("other_rev", "إيرادات أخرى"), ("selling", "مصروفات بيعية وتسويقية (43)"),
                       ("admin", "مصروفات إدارية وعمومية (5)"), ("opex", "المصروفات التشغيلية (بيعية + إدارية)"),
                       ("other", "مصروفات أخرى (41125…)"), ("net", "صافي الربح")):
        diff = round(sysv[key] - ref[key], 2)
        if abs(diff) <= TOL:
            why = "مطابق"
        elif key in ("returns", "cogs", "gross") and abs(miss) > 0.005 and abs(abs(diff) - abs(miss)) <= 1:
            why = "حساب 41201 غير موجود في p&l.xlsx"
        elif key == "other" and "41125" not in ref_codes:
            why = "حساب 41125 غير موجود في p&l.xlsx"
        elif key == "net" and abs(miss) > 0.005 and abs(diff + miss + sysv["other"] - ref["other"]) <= 1:
            why = "مجموع 41201 و41125"
        elif abs(diff) <= 1:
            why = "فرق بسيط حتى ريال واحد"
        else:
            why = "فرق للمراجعة"
        out.append((label, round(ref[key], 2), round(before[key], 2), round(sysv[key], 2), diff, why))
    return dict(period=(f, t), source=src or "P&L", rows=out)


def rep_pl_compare(p):
    """من قائمة التقارير: آخر مرجع (أو المحدد). بلا مرجع: تقرير فارغ بإرشاد بدل خطأ."""
    try:
        return compare_report((p or {}).get("ref_id"))
    except UserError as e:
        return Report("مقارنة قائمة الدخل مع مرجع HansaWorld (P&L)", [("البند", "t"), ("القيمة", "m")], [], None,
                      [str(e), "استورده من: مركز استيراد البيانات ← «📑 مرجع P&L — قائمة الدخل للمقارنة والفروقات فقط (SAR)»."], CURRENCY)


def _register_report():
    group = next((items for title, items in E.REPORT_CATALOG if "الملخص التنفيذي" in title), None)
    if group is None or "pl_ref_compare" in E.REPORT_INDEX:
        return
    item = ("pl_ref_compare", "مقارنة قائمة الدخل مع مرجع P&L المستورد", rep_pl_compare,
            "آخر مرجع P&L مستورد من HansaWorld (للمقارنة فقط) مقابل الدفتر العام للنظام: لكل حساب وقسم ومجمل وصافي الربح، "
            "بالفترة والتراكمي، والفرق بالريال وبالنسبة.")
    group.append(item)
    E.REPORT_INDEX[item[0]] = item[1:]
    E.REPORT_GROUP_OF[item[0]] = E.REPORT_GROUP_OF.get("kpi", "reports.exec")


_register_report()
