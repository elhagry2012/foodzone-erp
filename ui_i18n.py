# -*- coding: utf-8 -*-
"""لغة واجهة الويب (العربية / English) — طبقة عرض فقط: لا تمس أي منطق محاسبي أو بيانات أو قيم الحقول.

- النصوص العربية في الواجهة تُترجم عند العرض من قاموس ui_i18n_en.json (عربي ← إنجليزي) بمطابقة النص كاملاً،
  مع الإبقاء على الرموز والعلامات حوله (🧾، ###، **، :) كما هي. ما ليس في القاموس (أسماء العملاء والأصناف، الأرقام،
  البيانات المستوردة) يظهر كما هو.
- الترجمة تجري على الوسوم فقط (عناوين الحقول والأزرار والتبويبات والعناوين والرسائل وأعمدة الجداول وطريقة عرض
  الخيارات)، أما القيم التي ترجعها الحقول فتبقى كما هي، فلا يتغير أي منطق يعتمد عليها.
- اتجاه الصفحة: RTL للعربية و LTR للإنجليزية (طبقة CSS تُحمَّل بعد الثيم).
"""
import functools
import json
import os
import re

LANGS = ("ar", "en")
DEFAULT_LANG = "ar"
LANG_LABELS = {"ar": "AR", "en": "EN"}
DICT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_i18n_en.json")

_AR = re.compile(r"[؀-ۿ]")
_PRE = re.compile(r"^[^\w]*")
_SUF = re.compile(r"[^\w)\]]*$")
_SEP = re.compile(r"(\s+\|\s+|\s+•\s+|\s+—\s+)")
_TEXT_NODE = re.compile(r">([^<>]+)<")
_PUNCT = str.maketrans({"؟": "?", "،": ",", "؛": ";", "«": '"', "»": '"'})

# نصوص بصيغ متغيرة (f-strings) شائعة في الواجهة: (نمط عربي، قالب إنجليزي)
_PATTERNS = [
    (re.compile(r"^([^\w]*)سند #(\d+)$"), r"\1Voucher #\2"),
    (re.compile(r"^([^\w]*)قيد #(\d+)$"), r"\1Entry #\2"),
    (re.compile(r"^([^\w]*)فاتورة مورد (\S+)$"), r"\1Supplier invoice \2"),
    (re.compile(r"^([^\w]*)فاتورة ضريبية (\S+)$"), r"\1Tax invoice \2"),
    (re.compile(r"^([^\w]*)إذن تسليم #(\d+)$"), r"\1Delivery note #\2"),
    (re.compile(r"^([^\w]*)إذن استلام #(\d+)$"), r"\1Goods receipt #\2"),
    (re.compile(r"^([^\w]*)إشعار خصم #(\d+)$"), r"\1Discount note #\2"),
    (re.compile(r"^([^\w]*)مرتجع #(\d+)$"), r"\1Return #\2"),
    (re.compile(r"^([^\w]*)المتبقي ([0-9.,]+)$"), r"\1Remaining \2"),
    (re.compile(r"^من ([0-9-]+) إلى ([0-9-]+)$"), r"\1 to \2"),
    (re.compile(r"^(.*?)أصل #(\d+)$"), r"\1Asset #\2"),
    (re.compile(r"^([\d,.\-]+) مدين$"), r"\1 Dr"),
    (re.compile(r"^([\d,.\-]+) دائن$"), r"\1 Cr"),
    (re.compile(r"^(.*?)رصيد لحظي تراكمي من بداية العمل حتى الآن \((.*)\)$"), r"\1Cumulative balance from the start until now (\2)"),
    (re.compile(r"^(.*?)استئناف المعاينة: (.*)$"), r"\1Resume preview: \2"),
    (re.compile(r"^(.*?)سداد \(([\d,.]+) SAR\)$"), r"\1Pay (\2 SAR)"),
    (re.compile(r"^(.*?)مسدد جزئي \(متبقي (.+)\)$"), r"\1Partly paid (\2 left)"),
    (re.compile(r"^(.*?)مربوطة جزئياً \((\S+) تحت الحساب\)$"), r"\1Partly linked (\2 on account)"),
    (re.compile(r"^(.*?)المتبقي على الفاتورة بعد المسدد والخصومات والمرتجعات: (.*)$"), r"\1Remaining after payments, discounts and returns: \2"),
    (re.compile(r"^(.*?)تم تعديل السند رقم (\S+) وإعادة ترحيل أثره\.(?: تحت الحساب: (.*))?$"), r"\1Voucher \2 updated and re-posted. \3"),
    (re.compile(r"^(.*?)تم تعديل القيد رقم (\S+) (.*)$"), r"\1Entry \2 updated and re-posted."),
    (re.compile(r"^(.*?)تم تعديل الفاتورة (\S+)\. الإجمالي الجديد: (.*)$"), r"\1Invoice \2 updated. New total: \3"),
    (re.compile(r"^(.*?)تم تعديل الأمر رقم (\S+)\.$"), r"\1Order \2 updated."),
    (re.compile(r"^(.*?)تم تعديل الإذن رقم (\S+) (.*)$"), r"\1Note \2 and stock updated."),
    (re.compile(r"^(.*?)تم حفظ المرتجع رقم (\S+) بإجمالي (\S+) SAR(?: — تحول (\S+) (.*))?$"), r"\1Return \2 saved, total \3 SAR"),
    (re.compile(r"^(.*?)تم حذف المرتجع رقم (\S+)\.$"), r"\1Return \2 deleted."),
    (re.compile(r"^(.*?)تم إلغاء الإشعار (.+) بإجمالي (.*)$"), r"\1Note \2 cancelled, total \3"),
    (re.compile(r"^(.*?)تم اعتماد التسوية (\S+): عجز (\S+) وزيادة (.*)$"), r"\1Stock count \2 approved: shortage \3, surplus \4"),
    (re.compile(r"^(.*?)تم إلغاء التسوية (\S+)\.$"), r"\1Stock count \2 cancelled."),
    (re.compile(r"^(.*?)تم إغلاق خزينة يوم (\S+) برصيد (\S+) SAR\. يوم العمل الآن (\S+)$"), r"\1Cash closed for \2 with balance \3 SAR. Working day is now \4"),
    (re.compile(r"^(.*?)تمت إعادة فتح يوم (\S+)\.$"), r"\1Day \2 reopened."),
    (re.compile(r"^(.*?)تم حفظ بيانات (\S+)\.$"), r"\1Details of \2 saved."),
    (re.compile(r"^عُدّل بعد الإغلاق \((.+)\)$"), r"Changed after closing (\1)"),
    (re.compile(r"^(.*?)تم حفظ السند رقم (\S+)(.*)$"), r"\1Voucher saved, no. \2\3"),
    (re.compile(r"^(.*?)تم حفظ الأمر رقم (\S+)(.*)$"), r"\1Order saved, no. \2\3"),
    (re.compile(r"^(.*?)تم إصدار الفاتورة رقم (\S+)(.*)$"), r"\1Invoice issued, no. \2\3"),
]


@functools.lru_cache(maxsize=1)
def _dict():
    try:
        with open(DICT_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _one(s):
    """ترجمة مقطع واحد: النص كاملاً، أو جوهره بعد فصل الرموز والعلامات حوله."""
    d = _dict()
    hit = d.get(s.strip())
    if hit:
        return s.replace(s.strip(), hit)
    a = _PRE.match(s).end()
    b = _SUF.search(s, a).start()
    hit = d.get(s[a:b])
    if hit:
        return s[:a] + hit + s[b:].translate(_PUNCT)
    for pat, rep in _PATTERNS:
        if pat.match(s):
            return pat.sub(rep, s)
    return None


def tr(text, lang):
    """النص بلغة الواجهة. العربية (أو نص بلا حروف عربية) يرجع كما هو؛ ما لا ترجمة له يبقى عربياً."""
    if lang != "en" or not isinstance(text, str) or not _AR.search(text):
        return text
    text = text.replace("ر.س", "SAR")   # العملة: ريال سعودي SAR في الواجهة الإنجليزية (القيم كما هي)
    if not _AR.search(text):
        return text
    hit = _one(text)
    if hit is not None:
        return hit
    if "\n" in text:
        return "\n".join(tr(ln, lang) for ln in text.split("\n"))
    if "<" in text and ">" in text:   # HTML: النصوص بين الوسوم فقط
        return _TEXT_NODE.sub(lambda m: ">" + tr(m.group(1), lang) + "<", text)
    parts = _SEP.split(text)
    if len(parts) > 1:                # «أ   |   ب   |   ج» أو «أ • ب»: كل مقطع على حدة
        return "".join(p if _SEP.fullmatch(p) else tr(p, lang) for p in parts)
    return text


def direction_css(lang):
    """طبقة الاتجاه: لا شيء للعربية (التصميم الأصلي RTL)، و LTR كاملة للإنجليزية دون كسر البطاقات والجداول."""
    if lang != "en":
        return ""
    return """<style>
.stApp, [data-testid="stSidebar"] > div, [role="dialog"] { direction:ltr !important; }
h1, h2, h3, h4, h5, h6, p, label, li, .stMarkdown, .stCaption, [data-testid="stMetricLabel"],
[data-testid="stSidebar"] > div { text-align:left !important; }
input, textarea { direction:ltr !important; text-align:left !important; }
input[type="number"] { text-align:right !important; }
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button { justify-content:flex-start !important; }
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button p { text-align:left !important; }
[data-testid="stSidebar"] { border-left:none !important; }
.fz-income, table.fz-fs { direction:ltr !important; }
.fz-income td.v, table.fz-fs td.v { text-align:right !important; }
.fz-kv, .fz-card, .fz-fact, .fz-step, .fz-best, .fz-policy, .fz-chip { direction:ltr; text-align:left; }
.fz-header { direction:ltr; }
@media (max-width: 760px) { .fz-header { align-items:flex-start !important; } }
</style>"""


# ------------------------------------------------------------------ ربط Streamlit
_LABEL_FIRST = ("button", "download_button", "form_submit_button", "link_button", "checkbox", "toggle", "text_input",
                "number_input", "date_input", "time_input", "text_area", "file_uploader", "color_picker", "slider",
                "select_slider", "selectbox", "multiselect", "radio", "segmented_control", "pills", "expander",
                "popover", "metric", "camera_input", "menu_button", "markdown", "caption", "info", "success",
                "warning", "error", "header", "subheader", "title", "toast", "write")
_OPTIONS = ("selectbox", "multiselect", "radio", "segmented_control", "pills", "select_slider")
_KW_TEXT = ("help", "placeholder", "label", "body", "title")


def _wrap(name, orig, get_lang):
    with_options = name in _OPTIONS

    @functools.wraps(orig)
    def call(self, *args, **kwargs):
        lang = get_lang()
        if lang == "en":
            if args and isinstance(args[0], str):
                args = (tr(args[0], lang),) + args[1:]
            if name == "metric" and len(args) > 1 and isinstance(args[1], str):   # «1,234.00 ر.س» ← SAR
                args = args[:1] + (tr(args[1], lang),) + args[2:]
            for k in _KW_TEXT:
                if isinstance(kwargs.get(k), str):
                    kwargs[k] = tr(kwargs[k], lang)
            if with_options:   # الخيارات تُعرض مترجمة وتُرجع قيمها الأصلية كما هي
                fmt = kwargs.get("format_func")
                kwargs["format_func"] = (lambda o, f=fmt: tr(str(f(o) if f else o), lang))
        return orig(self, *args, **kwargs)

    call._fz_i18n = True
    return call


def _wrap_tabs(orig, get_lang):
    @functools.wraps(orig)
    def call(self, tabs, *args, **kwargs):
        lang = get_lang()
        if lang == "en":
            tabs = [tr(t, lang) for t in tabs]
        return orig(self, tabs, *args, **kwargs)

    call._fz_i18n = True
    return call


def install(st, get_lang):
    """يربط الترجمة بعناصر Streamlit مرة واحدة لكل عملية (كل جلسة تقرأ لغتها عبر get_lang)."""
    from streamlit.delta_generator import DeltaGenerator as DG
    if getattr(DG.button, "_fz_i18n", False):
        return
    for name in _LABEL_FIRST:
        orig = getattr(DG, name, None)
        if orig is not None:
            setattr(DG, name, _wrap(name, orig, get_lang))
    DG.tabs = _wrap_tabs(DG.tabs, get_lang)
    main = getattr(st, "_main", None)
    if main is not None:   # st.button وأخواتها مربوطة بالحاوية الرئيسية وقت الاستيراد: تُعاد لتمر بالترجمة
        for name in _LABEL_FIRST + ("tabs",):
            if hasattr(st, name) and hasattr(DG, name):
                setattr(st, name, getattr(main, name))
