# -*- coding: utf-8 -*-
"""
القوائم المالية الخمس وفق المعايير الدولية للتقرير المالي (IFRS) كما اعتمدتها الهيئة السعودية للمراجعين والمحاسبين (SOCPA).

كل القوائم مبنية من الدفتر العام الكامل (القيود اليدوية + الترحيل الآلي لكل المستندات) عبر ledger.gl_balances،
فلا يوجد مصدر أرقام ثانٍ يمكن أن يختلف:
    1. قائمة المركز المالي                 IAS 1 (المخزون IAS 2، الممتلكات والمعدات IAS 16)
    2. قائمة الربح أو الخسارة والدخل الشامل  IAS 1 و IFRS 15 (العرض حسب الوظيفة، الزكاة وضريبة الدخل IAS 12)
    3. قائمة التدفقات النقدية               IAS 7 (الطريقة غير المباشرة)
    4. قائمة التغيرات في حقوق الملكية       IAS 1
    5. الإيضاحات والسياسات المحاسبية         IAS 1 و IAS 8

تصنيف الحسابات إلى بنود القوائم يتم ببادئة كود الحساب (دليل الحسابات الافتراضي للمنتج)، وحقوق الملكية والزكاة
بأسماء الحسابات. يمكن تعديل البادئات لشركة بدليل مختلف من الإعداد ifrs_map (JSON) دون تعديل الكود.
كل حساب غير نقدي في الميزانية يُسند لبند واحد بالضبط في قائمة التدفقات، فصافي التغير في النقد يطابق الدفتر دائماً.
"""
import json
from collections import defaultdict
from datetime import date, timedelta

from . import engine as E
from . import ledger as L
from .engine import Report, TYPE_ASSET, TYPE_EQUITY, TYPE_EXP, TYPE_REV

IFRS_MAP_SETTING = "ifrs_map"
IFRS_MAP_DEFAULT = {
    "cash": ["111"], "receivables": ["112"], "inventory": ["113"], "other_current_assets": ["114", "115", "116"],
    "ppe": ["121", "122"], "acc_dep": ["222", "223"], "intangible": ["1215"], "acc_amort": ["2225"],
    "payables": ["221"], "gov_payables": ["225"], "other_payables": ["224"],
    "borrowings": ["226"], "employee_benefits": ["227"],
    "revenue": ["31"], "other_income": ["32", "33"],
    "cost_of_sales": ["41"], "depreciation": ["42"], "selling": ["43"], "finance_costs": ["57"],
    "other_expenses": ["56", "41125"],   # إيجار السيارات 41125 مصروف تشغيلي (أطول بادئة تغلب «41» تكلفة المبيعات)
}
ZAKAT_WORDS = ("زكا", "ضريبة الدخل", "ضريبه الدخل", "ض الدخل")

# فئات الربح أو الخسارة (قيمها موجبة = ربح، سالبة = مصروف)
PL_CATS = ("revenue", "cost_of_sales", "other_income", "selling", "admin", "depreciation", "other_expenses",
           "finance_costs", "zakat")
ASSET_CATS = ("ppe", "acc_dep", "intangible", "acc_amort", "other_nc_assets", "inventory", "receivables", "other_current_assets", "clearing", "cash")
LIAB_CATS = ("borrowings", "employee_benefits", "payables", "gov_payables", "zakat_payable", "other_payables")
EQUITY_CATS = ("capital", "reserves", "retained", "drawings", "other_equity")

CAT_LABEL = {
    "cash": "النقد وما في حكمه", "receivables": "الذمم المدينة التجارية", "inventory": "المخزون",
    "other_current_assets": "مصروفات مدفوعة مقدماً وأرصدة مدينة أخرى",
    "clearing": "حسابات وسيطة تحت التسوية (وسيط ترحيل HansaWorld)", "ppe": "الممتلكات والآلات والمعدات (التكلفة)",
    "acc_dep": "مجمع الاستهلاك", "intangible": "الأصول غير الملموسة (التكلفة)",
    "acc_amort": "مجمع إطفاء الأصول غير الملموسة", "other_nc_assets": "أصول غير متداولة أخرى",
    "payables": "الذمم الدائنة التجارية", "gov_payables": "ضريبة القيمة المضافة والمستحقات الحكومية",
    "zakat_payable": "مخصص الزكاة وضريبة الدخل", "other_payables": "أرصدة دائنة أخرى ومستحقات",
    "borrowings": "القروض والتمويلات", "employee_benefits": "مخصص مكافأة نهاية الخدمة",
    "capital": "رأس المال", "reserves": "الاحتياطيات", "retained": "الأرباح المبقاة", "drawings": "جاري الشركاء والمسحوبات",
    "other_equity": "أرصدة افتتاحية وحقوق ملكية أخرى",
    "revenue": "الإيرادات", "cost_of_sales": "تكلفة الإيرادات", "other_income": "إيرادات أخرى",
    "selling": "مصروفات بيع وتوزيع", "admin": "مصروفات عمومية وإدارية", "depreciation": "الاستهلاك والإهلاك",
    "other_expenses": "مصروفات أخرى", "finance_costs": "تكاليف التمويل", "zakat": "الزكاة وضريبة الدخل",
}

# بطاقات القوائم: (المفتاح، الاسم العربي، الاسم الإنجليزي، المعيار، وصف المعيار)
STATEMENTS = [
    ("sfp", "قائمة المركز المالي", "Statement of Financial Position", "IAS 1",
     "المعيار IAS 1: عرض القوائم المالية — مع قياس المخزون وفق IAS 2 والممتلكات والآلات والمعدات وفق IAS 16"),
    ("pl", "قائمة الربح أو الخسارة والدخل الشامل الآخر", "Statement of Profit or Loss & OCI", "IAS 1 & IFRS 15",
     "المعياران IAS 1 و IFRS 15: الإيرادات من العقود مع العملاء — عرض حسب الوظيفة، والزكاة وضريبة الدخل وفق IAS 12"),
    ("cf", "قائمة التدفقات النقدية", "Statement of Cash Flows", "IAS 7",
     "المعيار IAS 7: قائمة التدفقات النقدية — الأنشطة التشغيلية (الطريقة غير المباشرة) والاستثمارية والتمويلية"),
    ("soce", "قائمة التغيرات في حقوق الملكية", "Statement of Changes in Equity", "IAS 1",
     "المعيار IAS 1: عرض القوائم المالية — رأس المال والاحتياطيات والأرباح المبقاة وصافي ربح الفترة والمسحوبات والتوزيعات"),
    ("notes", "الإيضاحات المتممة والسياسات المحاسبية", "Notes & Accounting Policies", "IAS 1 & IAS 8",
     "المعياران IAS 1 و IAS 8: السياسات المحاسبية والتغيرات في التقديرات المحاسبية والأخطاء"),
]
STATEMENT_INFO = {s[0]: s for s in STATEMENTS}


def ifrs_map():
    """بادئات تصنيف الحسابات: الافتراضي + أي تعديل محفوظ في الإعداد ifrs_map (JSON: {"الفئة": ["بادئة", ...]})."""
    m = {k: list(v) for k, v in IFRS_MAP_DEFAULT.items()}
    raw = E.get_setting(IFRS_MAP_SETTING, "")
    if raw:
        try:
            for k, v in json.loads(raw).items():
                if k in m and isinstance(v, list):
                    m[k] = [str(x) for x in v]
        except (ValueError, AttributeError):
            pass
    return m


def _names_up(acc, info):
    """اسم الحساب ثم أسماء آبائه (للتصنيف بالاسم عند غياب بادئة)."""
    out, seen, cur = [], set(), acc
    while cur and cur in info and cur not in seen:
        seen.add(cur)
        out.append(info[cur].get("name") or "")
        cur = info[cur].get("parent")
    return out


def _equity_cat(names):
    for n in names:
        n = n.replace("أ", "ا").replace("ى", "ي")
        if "احتياط" in n:
            return "reserves"
        if "مرحل" in n or "مبقا" in n or "مبقي" in n or "الارباح والخسائر" in n:
            return "retained"
        if "راس مال" in n or "راس المال" in n:
            return "capital"
        if "جار" in n or "مسحوب" in n or "توزيع" in n:
            return "drawings"
    return "other_equity"


def expense_cat(acc, m=None):
    """فئة حساب المصروف بأطول بادئة مطابقة (41 تكلفة مبيعات، 41125 مصروفات أخرى، 43 بيعية …) وإلا إدارية."""
    m = m or ifrs_map()
    acc = str(acc or "")
    best = max(((len(p), k) for k in ("cost_of_sales", "depreciation", "selling", "finance_costs", "other_expenses")
                for p in m.get(k, ()) if acc.startswith(p)), default=None)
    return best[1] if best else "admin"


def classify(acc, info, m=None):
    """فئة الحساب في القوائم المالية (انظر CAT_LABEL)."""
    m = m or ifrs_map()
    d = info.get(acc) or {}
    typ, name = d.get("type"), d.get("name") or ""

    def pref(key):
        return any(acc.startswith(p) for p in m.get(key, ()))

    if name == E.HW_CLEARING_NAME:
        return "clearing"   # وسيط ترحيل/تسوية HansaWorld: بند مستقل للمراجعة (ليس نقدية ولا أرصدة مدينة)
    if pref("acc_dep") and ("هلاك" in name or "استهلاك" in name or "مجمع" in name):
        return "acc_amort" if pref("acc_amort") else "acc_dep"   # مجمعات الإهلاك فقط (حساب آخر تحت نفس البادئة مثل «مشتريات مستحقة» يبقى التزاماً)
    if typ == TYPE_ASSET:
        for k in ("cash", "receivables", "inventory", "other_current_assets", "intangible", "ppe"):
            if pref(k):
                return k
        return "other_current_assets" if any("متداول" in n for n in _names_up(acc, info)[1:]) else "other_nc_assets"
    if typ == TYPE_EQUITY:
        return _equity_cat(_names_up(acc, info))
    if typ == TYPE_REV:
        return "revenue" if pref("revenue") else "other_income"
    if typ == TYPE_EXP:
        if any(w in name for w in ZAKAT_WORDS):
            return "zakat"
        return expense_cat(acc, m)
    # خصوم (والحسابات غير الموجودة بالدليل تُعامل كخصوم كما في الميزانية العمومية)
    if any(w in name for w in ZAKAT_WORDS):
        return "zakat_payable"
    for k in ("borrowings", "employee_benefits", "payables", "gov_payables", "other_payables"):
        if pref(k):
            return k
    return "other_payables"


def _minus_year(d):
    try:
        return d.replace(year=d.year - 1)
    except ValueError:   # 29 فبراير
        return d.replace(year=d.year - 1, day=28)


def _parse(d):
    return date.fromisoformat(d) if isinstance(d, str) else d


class _Bucket:
    """مجاميع الفئات + تفاصيل الحسابات لكل فئة {الفئة: {الكود: (الاسم، القيمة)}}."""

    def __init__(self):
        self.tot = defaultdict(float)
        self.acc = defaultdict(dict)

    def add(self, cat, code, name, v):
        if abs(v) < 0.005:
            return
        self.tot[cat] += v
        n, old = self.acc[cat].get(code, (name, 0.0))
        self.acc[cat][code] = (n, old + v)

    def get(self, *cats):
        return sum(self.tot.get(c, 0.0) for c in cats)


def _position(info, bal, m):
    """المركز المالي من أرصدة {الكود: رصيد مدين موجب}. الأصول بإشارتها، الخصوم وحقوق الملكية دائن موجب."""
    b = _Bucket()
    for acc, v in bal.items():
        if abs(v) < 0.005:
            continue
        cat = classify(acc, info, m)
        name = (info.get(acc) or {}).get("name") or f"{acc} (غير موجود بالدليل)"
        if cat in PL_CATS:   # أرباح وخسائر لم تُقفل بعد ← الأرباح المبقاة
            b.add("retained", acc, name, -v)
        elif cat in ASSET_CATS:
            b.add(cat, acc, name, v)
        else:
            b.add(cat, acc, name, -v)
    return b


def _pl(info, move, m):
    """الربح أو الخسارة من حركة الفترة {الكود: مدين - دائن}. القيمة الموجبة ربح."""
    b = _Bucket()
    for acc, v in move.items():
        cat = classify(acc, info, m)
        if cat in PL_CATS:
            b.add(cat, acc, (info.get(acc) or {}).get("name") or acc, -v)
    return b


def _line(label, en, cur, pri=None, style="item", cats=(), note=None):
    return dict(label=label, en=en, cur=cur, pri=pri, style=style, cats=tuple(cats), note=note)


def _sfp_lines(b, pb):
    """أسطر قائمة المركز المالي (الحالية b والمقارنة pb)."""
    def it(label, en, *cats):
        return _line(label, en, b.get(*cats), pb.get(*cats), "item", cats)

    def tot(label, en, cats, style="sub"):
        return _line(label, en, b.get(*cats), pb.get(*cats), style, ())

    nca = ("ppe", "acc_dep", "intangible", "acc_amort", "other_nc_assets")
    ca = ("inventory", "receivables", "other_current_assets", "clearing", "cash")
    eq = EQUITY_CATS
    ncl = ("borrowings", "employee_benefits")
    cl = ("payables", "gov_payables", "zakat_payable", "other_payables")
    return [
        _line("الأصول", "Assets", None, None, "head"),
        _line("الأصول غير المتداولة", "Non-current assets", None, None, "subhead"),
        it("الممتلكات والآلات والمعدات - التكلفة", "Property, plant & equipment, at cost", "ppe"),
        it("(−) مجمع استهلاك الممتلكات والآلات والمعدات", "Accumulated depreciation", "acc_dep"),
        tot("الممتلكات والآلات والمعدات بالصافي (IAS 16)", "Property, plant & equipment, net", ("ppe", "acc_dep")),
        it("الأصول غير الملموسة - التكلفة", "Intangible assets, at cost", "intangible"),
        it("(−) مجمع إطفاء الأصول غير الملموسة", "Accumulated amortisation", "acc_amort"),
        tot("الأصول غير الملموسة بالصافي (IAS 38)", "Intangible assets, net", ("intangible", "acc_amort")),
        it("أصول غير متداولة أخرى", "Other non-current assets", "other_nc_assets"),
        tot("مجموع الأصول غير المتداولة", "Total non-current assets", nca),
        _line("الأصول المتداولة", "Current assets", None, None, "subhead"),
        it("المخزون (IAS 2)", "Inventories", "inventory"),
        it("الذمم المدينة التجارية (IFRS 9)", "Trade receivables", "receivables"),
        it("مصروفات مدفوعة مقدماً وأرصدة مدينة أخرى", "Prepayments & other receivables", "other_current_assets"),
        it("حسابات وسيطة تحت التسوية (وسيط ترحيل HansaWorld)", "Clearing accounts under reconciliation", "clearing"),
        it("النقد وما في حكمه (IAS 7)", "Cash & cash equivalents", "cash"),
        tot("مجموع الأصول المتداولة", "Total current assets", ca),
        tot("مجموع الأصول", "Total assets", nca + ca, "grand"),
        _line("حقوق الملكية والمطلوبات", "Equity & liabilities", None, None, "head"),
        _line("حقوق الملكية", "Equity", None, None, "subhead"),
        it("رأس المال", "Share capital", "capital"),
        it("الاحتياطي النظامي والاحتياطيات الأخرى", "Statutory & other reserves", "reserves"),
        it("الأرباح المبقاة (شاملة ربح الفترة)", "Retained earnings", "retained"),
        it("جاري الشركاء والمسحوبات", "Partners' current accounts", "drawings"),
        it("أرصدة افتتاحية وحقوق ملكية أخرى", "Other equity", "other_equity"),
        tot("مجموع حقوق الملكية", "Total equity", eq),
        _line("المطلوبات غير المتداولة", "Non-current liabilities", None, None, "subhead"),
        it("القروض والتمويلات طويلة الأجل", "Borrowings", "borrowings"),
        it("مخصص مكافأة نهاية الخدمة (IAS 19)", "Employee end-of-service benefits", "employee_benefits"),
        tot("مجموع المطلوبات غير المتداولة", "Total non-current liabilities", ncl),
        _line("المطلوبات المتداولة", "Current liabilities", None, None, "subhead"),
        it("الذمم الدائنة التجارية", "Trade payables", "payables"),
        it("ضريبة القيمة المضافة والمستحقات الحكومية", "VAT & government payables", "gov_payables"),
        it("مخصص الزكاة وضريبة الدخل (IAS 12)", "Zakat & income tax payable", "zakat_payable"),
        it("أرصدة دائنة أخرى ومستحقات", "Accruals & other payables", "other_payables"),
        tot("مجموع المطلوبات المتداولة", "Total current liabilities", cl),
        tot("مجموع المطلوبات", "Total liabilities", ncl + cl),
        tot("مجموع حقوق الملكية والمطلوبات", "Total equity & liabilities", eq + ncl + cl, "grand"),
    ]


def _pl_lines(b, pb):
    def it(label, en, *cats):
        return _line(label, en, b.get(*cats), pb.get(*cats), "item", cats)

    def tot(label, en, cats, style="sub"):
        return _line(label, en, b.get(*cats), pb.get(*cats), style, ())

    op = ("revenue", "cost_of_sales", "other_income", "selling", "admin", "depreciation", "other_expenses")
    pbt = op + ("finance_costs",)
    return [
        it("الإيرادات من العقود مع العملاء (IFRS 15)", "Revenue from contracts with customers", "revenue"),
        it("تكلفة الإيرادات", "Cost of revenue", "cost_of_sales"),
        tot("مجمل الربح", "Gross profit", ("revenue", "cost_of_sales")),
        it("إيرادات أخرى", "Other income", "other_income"),
        it("مصروفات بيع وتوزيع", "Selling & distribution expenses", "selling"),
        it("مصروفات عمومية وإدارية", "General & administrative expenses", "admin"),
        it("الاستهلاك والإطفاء (IAS 16 / IAS 38)", "Depreciation & amortisation", "depreciation"),
        it("مصروفات أخرى", "Other expenses", "other_expenses"),
        tot("الربح التشغيلي", "Operating profit", op),
        it("تكاليف التمويل", "Finance costs", "finance_costs"),
        tot("صافي الربح قبل الزكاة وضريبة الدخل", "Profit before zakat & income tax", pbt),
        it("مخصص الزكاة وضريبة الدخل (IAS 12)", "Zakat & income tax", "zakat"),
        tot("صافي الربح / (الخسارة) للفترة", "Profit / (loss) for the period", pbt + ("zakat",), "grand"),
        _line("الدخل الشامل الآخر", "Other comprehensive income (OCI)", None, None, "subhead"),
        _line("بنود لن يُعاد تصنيفها إلى الربح أو الخسارة (مثل إعادة قياس مكافأة نهاية الخدمة — IAS 19)",
              "Items that will not be reclassified to profit or loss", 0.0, 0.0),
        _line("بنود قد يُعاد تصنيفها لاحقاً إلى الربح أو الخسارة", "Items that may be reclassified to profit or loss", 0.0, 0.0),
        tot("إجمالي الدخل الشامل للفترة", "Total comprehensive income for the period", pbt + ("zakat",), "grand"),
    ]


def _cash_flow(info, period, m):
    """قائمة التدفقات النقدية بالطريقة غير المباشرة لحركة الفترة {الكود: (أول المدة، مدين، دائن)}."""
    mv = _Bucket()     # تأثير نقدي = -(مدين - دائن) لكل حساب غير نقدي، مجمّع بالفئة
    pl = _Bucket()
    dr_draw = cr_draw = 0.0
    cash_open = cash_mv = 0.0
    for acc, (o, dr, cr) in period.items():
        cat = classify(acc, info, m)
        name = (info.get(acc) or {}).get("name") or acc
        if cat == "cash":
            cash_open += o
            cash_mv += dr - cr
        elif cat in PL_CATS:
            pl.add(cat, acc, name, cr - dr)
        elif cat == "drawings":
            dr_draw += dr
            cr_draw += cr
        else:
            mv.add(cat, acc, name, cr - dr)
    pbt = pl.get(*[c for c in PL_CATS if c != "zakat"])
    zakat_paid = pl.get("zakat") + mv.get("zakat_payable")
    rows = [
        ("head", "التدفقات النقدية من الأنشطة التشغيلية", "Cash flows from operating activities", None),
        ("item", "صافي الربح قبل الزكاة وضريبة الدخل", "Profit before zakat & income tax", pbt),
        ("subhead", "تسويات لبنود غير نقدية", "Adjustments for non-cash items", None),
        ("item", "الاستهلاك والإطفاء (IAS 16 / IAS 38)", "Depreciation & amortisation", mv.get("acc_dep", "acc_amort")),
        ("item", "مخصص مكافأة نهاية الخدمة (صافي)", "End-of-service benefits, net", mv.get("employee_benefits")),
        ("item", "أرباح مقفلة إلى الأرباح المبقاة والاحتياطيات خلال الفترة", "Profit closed to retained earnings",
         mv.get("retained", "reserves")),
        ("subhead", "التغيرات في رأس المال العامل", "Working capital changes", None),
        ("item", "(الزيادة) / النقص في الذمم المدينة التجارية", "Trade receivables", mv.get("receivables")),
        ("item", "(الزيادة) / النقص في المخزون", "Inventories", mv.get("inventory")),
        ("item", "(الزيادة) / النقص في المصروفات المدفوعة مقدماً والأرصدة المدينة الأخرى", "Prepayments & other receivables",
         mv.get("other_current_assets")),
        ("item", "الزيادة / (النقص) في الذمم الدائنة التجارية", "Trade payables", mv.get("payables")),
        ("item", "الزيادة / (النقص) في ضريبة القيمة المضافة والمستحقات الحكومية", "VAT & government payables",
         mv.get("gov_payables")),
        ("item", "الزيادة / (النقص) في الأرصدة الدائنة الأخرى", "Accruals & other payables", mv.get("other_payables")),
        ("item", "(الزيادة) / النقص في الحسابات الوسيطة تحت التسوية (HansaWorld)", "Clearing accounts under reconciliation",
         mv.get("clearing")),
        ("item", "الزكاة وضريبة الدخل المدفوعة", "Zakat & income tax paid", zakat_paid),
    ]
    op = sum(r[3] for r in rows if r[0] == "item")
    rows.append(("sub", "صافي النقد من الأنشطة التشغيلية", "Net cash from operating activities", op))
    inv = [("item", "مدفوعات لشراء ممتلكات وآلات ومعدات (بالصافي بعد الاستبعادات)", "Purchase of PP&E, net", mv.get("ppe")),
           ("item", "مدفوعات لشراء أصول غير ملموسة", "Purchase of intangible assets", mv.get("intangible")),
           ("item", "أصول غير متداولة أخرى", "Other non-current assets", mv.get("other_nc_assets"))]
    inv_t = sum(r[3] for r in inv)
    fin = [("item", "القروض والتمويلات (صافي)", "Borrowings, net", mv.get("borrowings")),
           ("item", "رأس المال المدفوع", "Capital contributed", mv.get("capital")),
           ("item", "المسحوبات والتوزيعات على الشركاء", "Drawings & distributions", -dr_draw),
           ("item", "إيداعات الشركاء", "Partners' contributions", cr_draw)]
    fin_t = sum(r[3] for r in fin)
    other = mv.get("other_equity")
    rows += [("head", "التدفقات النقدية من الأنشطة الاستثمارية", "Cash flows from investing activities", None), *inv,
             ("sub", "صافي النقد من الأنشطة الاستثمارية", "Net cash from investing activities", inv_t),
             ("head", "التدفقات النقدية من الأنشطة التمويلية", "Cash flows from financing activities", None), *fin,
             ("sub", "صافي النقد من الأنشطة التمويلية", "Net cash from financing activities", fin_t)]
    if abs(other) > 0.005:
        rows += [("item", "أرصدة افتتاحية مرحّلة خلال الفترة (غير نقدية)", "Opening balances posted in the period", other)]
    net = op + inv_t + fin_t + other
    rows += [("grand", "صافي التغير في النقد وما في حكمه", "Net change in cash & cash equivalents", net),
             ("item", "النقد وما في حكمه في بداية الفترة", "Cash at beginning of period", cash_open),
             ("grand", "النقد وما في حكمه في نهاية الفترة", "Cash at end of period", cash_open + net)]
    lines = [_line(lab, en, v, None, style) for style, lab, en, v in rows]
    return lines, dict(net=net, cash_open=cash_open, cash_close=cash_open + cash_mv,
                       reconciled=abs(net - cash_mv) < 0.01, operating=op, investing=inv_t, financing=fin_t)


SOCE_COLS = [("capital", "رأس المال"), ("reserves", "الاحتياطيات"), ("retained", "الأرباح المبقاة"),
             ("drawings", "جاري الشركاء"), ("other_equity", "حقوق ملكية أخرى")]


def _soce(info, period, m, profit):
    opening = defaultdict(float)
    cr_dr = defaultdict(float)
    dr_draw = cr_draw = 0.0
    for acc, (o, dr, cr) in period.items():
        cat = classify(acc, info, m)
        if cat in PL_CATS:
            opening["retained"] += -o
        elif cat in EQUITY_CATS:
            opening[cat] += -o
            if cat == "drawings":
                dr_draw += dr
                cr_draw += cr
            else:
                cr_dr[cat] += cr - dr
    keys = [k for k, _ in SOCE_COLS]

    def row(label, en, vals, style="item"):
        v = [vals.get(k, 0.0) for k in keys]
        return dict(label=label, en=en, vals=v + [sum(v)], style=style)

    rows = [row("الرصيد في بداية الفترة", "Balance at beginning of period", opening, "sub"),
            row("صافي ربح / (خسارة) الفترة", "Profit / (loss) for the period", {"retained": profit}),
            row("الدخل الشامل الآخر", "Other comprehensive income", {}),
            row("إجمالي الدخل الشامل للفترة", "Total comprehensive income", {"retained": profit}, "sub"),
            row("زيادة / (تخفيض) رأس المال", "Capital increase / (decrease)", {"capital": cr_dr["capital"]}),
            row("المحوَّل إلى الاحتياطيات وقيود الإقفال", "Transfers to reserves & closing entries",
                {"reserves": cr_dr["reserves"], "retained": cr_dr["retained"]}),
            row("المسحوبات والتوزيعات على الشركاء", "Drawings & distributions", {"drawings": -dr_draw}),
            row("إيداعات الشركاء", "Partners' contributions", {"drawings": cr_draw}),
            row("أرصدة افتتاحية وحركات أخرى", "Opening balances & other movements", {"other_equity": cr_dr["other_equity"]})]
    closing = [sum(r["vals"][i] for r in rows if r["label"] not in ("إجمالي الدخل الشامل للفترة",)) for i in range(len(keys) + 1)]
    rows.append(dict(label="الرصيد في نهاية الفترة", en="Balance at end of period", vals=closing, style="grand"))
    return rows


def _policies(comp):
    name = comp.get("company_name") or "المنشأة"
    vat = comp.get("vat_number") or ""
    return [
        ("معلومات عامة وأساس الإعداد", "IAS 1",
         [f"{name}" + (f" (الرقم الضريبي {vat})" if vat else "") + ". أُعدّت هذه القوائم وفق المعايير الدولية للتقرير المالي (IFRS) المعتمدة في المملكة "
          "العربية السعودية والمعايير والإصدارات الأخرى المعتمدة من الهيئة السعودية للمراجعين والمحاسبين (SOCPA).",
          "أساس القياس: التكلفة التاريخية، وعلى أساس الاستمرارية ومبدأ الاستحقاق.",
          "عملة العرض والعملة الوظيفية: الريال السعودي (SAR)، مقربة لأقرب هللة.",
          "مصدر الأرقام: الدفتر العام الكامل للنظام (القيود اليدوية + الترحيل الآلي لكل المستندات)، "
          "والمقارنات للفترة المماثلة من السنة السابقة (وللمركز المالي: نهاية اليوم السابق لبداية الفترة)."]),
        ("الإيرادات من العقود مع العملاء", "IFRS 15",
         ["تُثبت الإيرادات عند انتقال السيطرة على البضاعة للعميل (عند التسليم/إصدار الفاتورة) بالمبلغ المتوقع استحقاقه "
          "وفق نموذج الخطوات الخمس.",
          "تُعرض بالصافي بعد المرتجعات والخصومات اللاحقة (الإشعارات الدائنة) وبعد استبعاد ضريبة القيمة المضافة."]),
        ("المخزون", "IAS 2",
         ["يُقاس المخزون بالتكلفة أو صافي القيمة القابلة للتحقق أيهما أقل، وتُحدد التكلفة بطريقة المتوسط المرجح.",
          "تتضمن التكلفة سعر الشراء وكل التكاليف المباشرة اللازمة لوصول المخزون إلى موقعه وحالته الحالية."]),
        ("الممتلكات والآلات والمعدات", "IAS 16",
         ["تُقاس بالتكلفة ناقصاً مجمع الاستهلاك وأي خسائر هبوط في القيمة.",
          "يُحتسب الاستهلاك بطريقة القسط الثابت على العمر الإنتاجي المقدر، بدءاً من تاريخ توفر الأصل للاستخدام "
          "(الشهر الأول بنسبة أيامه)، بعد خصم القيمة المتبقية، ويُثبت في نهاية كل شهر."]),
        ("الأصول غير الملموسة", "IAS 38",
         ["تُقاس البرامج والتطبيقات بالتكلفة ناقصاً مجمع الإطفاء، وتُطفأ بالقسط الثابت على عمرها الإنتاجي المقدر."]),
        ("الأدوات المالية والذمم المدينة", "IFRS 9",
         ["تُقاس الذمم المدينة التجارية بالتكلفة المطفأة. يُقدَّر مخصص الخسائر الائتمانية المتوقعة إدارياً "
          "(يُسجَّل بقيد يومية) استناداً إلى تقرير أعمار الديون وحدود الائتمان."]),
        ("الزكاة وضريبة الدخل", "IAS 12",
         ["تخضع المنشأة للزكاة وفق لوائح هيئة الزكاة والضريبة والجمارك (ZATCA)، ويُحمَّل مخصص الزكاة على قائمة الربح "
          "أو الخسارة بعد «صافي الربح قبل الزكاة وضريبة الدخل».",
          "تُثبت ضريبة الدخل (إن وجدت لحصص غير السعوديين) وفق IAS 12، وتُعرض الزكاة بالطريقة نفسها."]),
        ("ضريبة القيمة المضافة", "نظام ضريبة القيمة المضافة",
         ["تُثبت الإيرادات والمصروفات والأصول بالصافي بعد ضريبة القيمة المضافة (15%)، ويُعرض صافي المستحق للهيئة "
          "ضمن المطلوبات المتداولة."]),
        ("مكافأة نهاية الخدمة", "IAS 19",
         ["يُكوَّن مخصص مكافأة نهاية الخدمة وفق نظام العمل السعودي ويُعرض ضمن المطلوبات غير المتداولة."]),
        ("النقد وما في حكمه وقائمة التدفقات النقدية", "IAS 7",
         ["يشمل النقد بالصندوق والحسابات الجارية لدى البنوك (حسابات فرع النقدية بالدليل).",
          "تُعد التدفقات التشغيلية بالطريقة غير المباشرة، وتُصنَّف تكاليف التمويل ضمن الأنشطة التشغيلية."]),
        ("السياسات المحاسبية والتغيرات في التقديرات والأخطاء", "IAS 8",
         ["تُطبَّق السياسات المحاسبية بثبات من فترة لأخرى. يُطبَّق أي تغيير في السياسات بأثر رجعي، والتغير في "
          "التقديرات المحاسبية بأثر مستقبلي، وتُصحح أخطاء الفترات السابقة بأثر رجعي بتعديل أرقام المقارنة.",
          "التقديرات والأحكام الهامة: الأعمار الإنتاجية للأصول، صافي القيمة القابلة للتحقق للمخزون، الخسائر الائتمانية "
          "المتوقعة، ومخصصات الزكاة ونهاية الخدمة."]),
    ]


def ifrs_statements(d_from, d_to):
    """القوائم المالية الخمس للفترة [d_from, d_to] مع أرقام المقارنة. كل القيم من الدفتر العام."""
    a, b = _parse(d_from), _parse(d_to)
    if a > b:
        raise E.UserError("تاريخ البداية بعد تاريخ النهاية.")
    pa, pb = _minus_year(a), _minus_year(b)
    m = ifrs_map()
    info, data = L.gl_balances(a.isoformat(), b.isoformat())
    period = {acc: tuple(v) for acc, v in data.items()}
    close = {acc: o + dr - cr for acc, (o, dr, cr) in period.items()}
    open_ = {acc: o for acc, (o, dr, cr) in period.items()}
    pinfo, pdata = L.gl_balances(pa.isoformat(), pb.isoformat())
    pos_c, pos_p = _position(info, close, m), _position(info, open_, m)
    pl_c = _pl(info, {k: dr - cr for k, (o, dr, cr) in period.items()}, m)
    pl_p = _pl(pinfo, {k: dr - cr for k, (o, dr, cr) in pdata.items()}, m)
    sfp = _sfp_lines(pos_c, pos_p)
    pl = _pl_lines(pl_c, pl_p)
    profit = pl_c.get(*PL_CATS)
    cf, cf_chk = _cash_flow(info, period, m)
    soce = _soce(info, period, m, profit)

    # الإيضاحات: رقم لكل بند له حسابات، بالترتيب: المركز المالي ثم الربح أو الخسارة
    comp = E.company_info()
    policies = _policies(comp)
    notes, n = [], len(policies) + 1
    for stmt, lines, cur_b, pri_b in (("sfp", sfp, pos_c, pos_p), ("pl", pl, pl_c, pl_p)):
        for ln in lines:
            if ln["style"] != "item" or not ln["cats"]:
                continue
            codes = {}
            for bucket, idx in ((cur_b, 0), (pri_b, 1)):
                for c in ln["cats"]:
                    for code, (name, v) in bucket.acc.get(c, {}).items():
                        codes.setdefault(code, [name, 0.0, 0.0])[idx + 1] += v
            if not codes:
                continue
            ln["note"] = n
            notes.append(dict(no=n, stmt=stmt, title=ln["label"], en=ln["en"],
                              rows=[(code, nm, c1, c2) for code, (nm, c1, c2) in sorted(codes.items())],
                              cur=ln["cur"], pri=ln["pri"]))
            n += 1
    eq_close = pos_c.get(*EQUITY_CATS)
    checks = dict(
        balanced=abs(pos_c.get(*ASSET_CATS) - pos_c.get(*EQUITY_CATS, *LIAB_CATS)) < 0.01,
        cash_reconciled=cf_chk["reconciled"],
        equity_reconciled=abs(soce[-1]["vals"][-1] - eq_close) < 0.01,
        profit=profit, total_assets=pos_c.get(*ASSET_CATS), equity=eq_close, cash=cf_chk,
    )
    mapping = sorted({(acc, (info.get(acc) or {}).get("name") or acc, CAT_LABEL[classify(acc, info, m)])
                      for acc in period})
    return dict(period=(a.isoformat(), b.isoformat()), prior=(pa.isoformat(), pb.isoformat()),
                prior_position=(a - timedelta(days=1)).isoformat(), company=comp,
                sfp=sfp, pl=pl, cf=cf, soce=soce, soce_cols=[lbl for _, lbl in SOCE_COLS] + ["الإجمالي"],
                policies=policies, notes=notes, checks=checks, mapping=mapping)


def statement_report(fs, key):
    """القائمة كتقرير قابل للتصدير Excel / PDF (نفس أدوات التصدير الموحدة)."""
    _, ar, en, std, desc = STATEMENT_INFO[key]
    a, b = fs["period"]
    sub = f"{en} — {std} | من {a} إلى {b}"
    notes = [desc, f"{fs['company'].get('company_name', '')} — المبالغ بالريال السعودي"]
    if key in ("sfp", "pl", "cf"):
        lines = fs[key]
        cur_h = f"في {b}" if key == "sfp" else f"من {a} إلى {b}"
        pri_h = f"في {fs['prior_position']}" if key == "sfp" else f"من {fs['prior'][0]} إلى {fs['prior'][1]}"
        cols = [("البند", "t"), ("Line item", "t"), ("إيضاح", "t"), (cur_h, "m")] + ([] if key == "cf" else [(pri_h, "m")])
        rows = []
        for ln in lines:
            label = ("▸ " if ln["style"] in ("head", "subhead") else "    " if ln["style"] == "item" else "") + ln["label"]
            r = [label, ln["en"], str(ln["note"] or ""), ln["cur"]]
            if key != "cf":
                r.append(ln["pri"])
            rows.append(tuple(r))
        rep = Report(f"{ar}", cols, rows, None, notes, sub)
    elif key == "soce":
        cols = [("البيان", "t")] + [(c, "m") for c in fs["soce_cols"]]
        rows = [tuple([r["label"]] + r["vals"]) for r in fs["soce"]]
        rep = Report(ar, cols, rows, None, notes, sub)
    else:
        rows = []
        for i, (title, std_, paras) in enumerate(fs["policies"], 1):
            rows.append((f"{i}. {title}", std_, "", None, None))
            rows += [("    " + p, "", "", None, None) for p in paras]
        for nt in fs["notes"]:
            rows.append((f"{nt['no']}. {nt['title']}", nt["en"], "", nt["cur"], nt["pri"]))
            rows += [(f"    {c} - {nm}", "", c, v1, v2) for c, nm, v1, v2 in nt["rows"]]
        rep = Report(ar, [("الإيضاح / البند", "t"), ("المعيار / Line item", "t"), ("الحساب", "t"), ("الفترة الحالية", "m"),
                          ("المقارنة", "m")], rows, None, notes, sub)
    return rep


# ============================================================
# مخصص الزكاة وضريبة الدخل (IAS 12) + تسجيل القوائم كمجموعة تقارير مستقلة
# ============================================================
ZAKAT_RATE = 0.025   # 2.5% من الوعاء الزكوي لسنة هجرية (354 يوماً)
ZAKAT_HIJRI_DAYS = 354   # لائحة هيئة الزكاة: النسبة × (أيام الفترة ÷ 354) — السنة الميلادية الكاملة = 2.5777%


def zakat_effective_rate(d_from, d_to):
    """النسبة الفعلية للفترة: 2.5% × عدد أيامها ÷ 354 (سنة ميلادية كاملة 365 يوماً ≈ 2.5777%، والفترة الجزئية بنسبتها)."""
    days = (_parse(d_to) - _parse(d_from)).days + 1
    return ZAKAT_RATE * max(days, 0) / ZAKAT_HIJRI_DAYS


def zakat_provision(d_from, d_to):
    """حركة مخصص الزكاة وضريبة الدخل للفترة من الدفتر العام + وعاء زكوي تقديري (إرشادي فقط)."""
    a, b = _parse(d_from), _parse(d_to)
    m = ifrs_map()
    info, data = L.gl_balances(a.isoformat(), b.isoformat())
    opening = charge = paid = expense = 0.0
    accounts = []
    for acc, (o, dr, cr) in data.items():
        cat = classify(acc, info, m)
        name = (info.get(acc) or {}).get("name") or acc
        if cat == "zakat_payable":
            opening += -o
            charge += cr
            paid += dr
            accounts.append((acc, name, "مخصص (مطلوبات)", -o, cr, dr, -(o + dr - cr)))
        elif cat == "zakat":
            expense += dr - cr
            accounts.append((acc, name, "مصروف (ربح أو خسارة)", 0.0, dr, cr, dr - cr))
    close = {acc: o + dr - cr for acc, (o, dr, cr) in data.items()}
    pos = _position(info, close, m)
    equity = pos.get(*EQUITY_CATS)
    ncl = pos.get("borrowings", "employee_benefits")
    nca = pos.get("ppe", "acc_dep", "intangible", "acc_amort", "other_nc_assets")
    base = round(equity + ncl - nca, 2)
    rate = zakat_effective_rate(a.isoformat(), b.isoformat())
    est = round(max(base, 0.0) * rate, 2)
    return dict(opening=round(opening, 2), charge=round(charge, 2), paid=round(paid, 2),
                closing=round(opening + charge - paid, 2), expense=round(expense, 2), accounts=sorted(accounts),
                equity=round(equity, 2), ncl=round(ncl, 2), nca=round(nca, 2), base=base, estimate=est, rate=rate,
                gap=round(est - (opening + charge - paid), 2))


def rep_zakat(p):
    a, b = p.get("d_from") or f"{date.today().year}-01-01", p.get("d_to") or date.today().isoformat()
    z = zakat_provision(a, b)
    rows = [("▸ حركة مخصص الزكاة وضريبة الدخل (IAS 12)", None),
            ("    رصيد المخصص في بداية الفترة", z["opening"]),
            ("    (+) المكوَّن خلال الفترة (المحمَّل على الربح أو الخسارة)", z["charge"]),
            ("    (−) المسدَّد للهيئة خلال الفترة", -z["paid"]),
            ("رصيد المخصص في نهاية الفترة (المطلوبات المتداولة)", z["closing"]),
            ("مصروف الزكاة وضريبة الدخل في قائمة الدخل للفترة", z["expense"]),
            ("▸ الوعاء الزكوي التقديري (إرشادي — طريقة صافي الأصول المبسطة)", None),
            ("    (+) حقوق الملكية في نهاية الفترة (شاملة ربح الفترة)", z["equity"]),
            ("    (+) المطلوبات غير المتداولة (قروض ونهاية خدمة)", z["ncl"]),
            ("    (−) صافي الأصول غير المتداولة (ممتلكات ومعدات وأخرى)", -z["nca"]),
            ("الوعاء الزكوي التقديري", z["base"]),
            (f"الزكاة التقديرية بنسبة {z['rate']:.4%} (2.5% × أيام الفترة ÷ 354)", z["estimate"]),
            ("الفرق: التقديري − رصيد المخصص (قيد استكمال مقترح إن كان موجباً)", z["gap"])]
    rows += [("▸ حسابات الزكاة وضريبة الدخل في الدليل", None)]
    rows += [(f"    {c} - {n} ({t}): أول {o:,.2f} | مدين {dr:,.2f} | دائن {cr:,.2f}", bal)
             for c, n, t, o, dr, cr, bal in z["accounts"]]
    notes = ["المعيار IAS 12 (ضرائب الدخل)، وتُعرض الزكاة بالطريقة نفسها وفق إرشادات SOCPA ولائحة هيئة الزكاة والضريبة "
             "والجمارك (ZATCA): يُحمَّل المخصص بعد «صافي الربح قبل الزكاة وضريبة الدخل».",
             "النسبة وفق اللائحة: 2.5% للسنة الهجرية (354 يوماً)؛ للسنة الميلادية الكاملة 2.5% × 365 ÷ 354 ≈ 2.5777%، "
             "وللفترة الجزئية أو الأطول من سنة بنسبة عدد أيامها (استحقاق مرحلي).",
             "الوعاء الزكوي هنا تقدير إرشادي مبسط من القوائم المالية؛ الإقرار الرسمي يحتسب الوعاء وفق اللائحة "
             "(إضافات وحسميات وتعديلات صافي الربح) ويعتمده المحاسب القانوني.",
             "لتسجيل المخصص: قيد يومية من ح/ مصاريف الزكاة إلى ح/ الزكاة والضريبة المستحقة."]
    return Report("مخصص الزكاة وضريبة الدخل (IAS 12)", [("البند", "t"), ("المبلغ (SAR)", "m")], rows, None, notes,
                  f"من {a} إلى {b}")


def _rep_statement(key):
    def run(p):
        a = p.get("d_from") or f"{date.today().year}-01-01"
        b = p.get("d_to") or date.today().isoformat()
        return statement_report(ifrs_statements(a, b), key)
    return run


E.register_report_group("ifrs", "📑 القوائم المالية (IFRS / IAS) والزكاة", [
    ("ifrs_sfp", "قائمة المركز المالي — IAS 1", _rep_statement("sfp"), STATEMENT_INFO["sfp"][4]),
    ("ifrs_pl", "قائمة الربح أو الخسارة والدخل الشامل — IAS 1 & IFRS 15", _rep_statement("pl"), STATEMENT_INFO["pl"][4]),
    ("ifrs_cf", "قائمة التدفقات النقدية — IAS 7", _rep_statement("cf"), STATEMENT_INFO["cf"][4]),
    ("ifrs_soce", "قائمة التغيرات في حقوق الملكية — IAS 1", _rep_statement("soce"), STATEMENT_INFO["soce"][4]),
    ("ifrs_notes", "الإيضاحات والسياسات المحاسبية — IAS 1 & IAS 8", _rep_statement("notes"), STATEMENT_INFO["notes"][4]),
    ("zakat", "مخصص الزكاة وضريبة الدخل — IAS 12", rep_zakat,
     "حركة المخصص (أول المدة، المكوَّن، المسدَّد، آخر المدة) ومصروف الفترة، مع وعاء زكوي تقديري إرشادي "
     "(2.5% × أيام الفترة ÷ 354؛ السنة الميلادية ≈ 2.5777%)."),
])
