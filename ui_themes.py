# -*- coding: utf-8 -*-
"""ثيمات واجهة الويب لنظام الحاجري المالي (عرض فقط: لا تمس أي منطق محاسبي أو بيانات أو صلاحيات).

كل ثيم = لوحة ألوان تُحوَّل إلى طبقة CSS تُحمَّل بعد التنسيق الأساسي وطبقة 3D فتتقدّم عليهما.
- «الافتراضي» لا يضيف أي طبقة: التصميم الأصلي كما هو تماماً.
- الثيمات الداكنة بمبدأ «مكتب داكن وورق فاتح»: الخلفية والقائمة الجانبية والترويسة والعناصر النشطة بألوان الثيم،
  وأسطح المحتوى (البطاقات، النماذج، الحقول، النوافذ، الجداول) فاتحة بنص داكن — تباين عالٍ دائماً، والجداول (ترسمها
  Streamlit بنفسها ولا تتأثر بـ CSS) تبقى متسقة مع ما حولها، مع عمق ثلاثي الأبعاد للبطاقات فوق الخلفية الداكنة.
- الاختيار يُحفظ لكل مستخدم في ui_prefs.json داخل مجلد بيانات الشركة (خارج git وخارج قاعدة البيانات).
"""
import json
import os
import tempfile

DEFAULT_THEME = "default"
PREFS_FILE = "ui_prefs.json"

# key: (الاسم المعروض، اللوحة). اللوحة None = التصميم الأصلي بلا تعديل.
THEMES = {
    "default": ("🔵🟡 الافتراضي (الكحلي الملكي)", None),
    "charcoal_gold": ("⚫🟡 الفحمي والذهبي", dict(
        dark=True,
        page="radial-gradient(1100px 560px at 108% -10%, rgba(212,175,55,.16) 0%, transparent 60%), "
             "radial-gradient(900px 520px at -10% 110%, rgba(212,175,55,.10) 0%, transparent 58%), "
             "linear-gradient(160deg, #23211d 0%, #17161a 48%, #0e0e10 100%)",
        page_ink="#f3ede0", page_muted="#bfb6a3", heading="#f0cf7a",
        side="linear-gradient(185deg, #26231e 0%, #141316 55%, #09090a 100%)", side_ink="#ece4d2", side_muted="#a8996f",
        head="linear-gradient(120deg, #0e0d0f 0%, #1f1d1a 40%, #3a3122 82%, #6b5626 100%)", head_solid="#1f1d1a",
        primary="linear-gradient(180deg, #f6dc8e 0%, #d9ab45 52%, #a87a22 100%)", primary_solid="#c99a3a",
        on_primary="#1d1606", shadow="rgba(201,154,58,.55)",
        accent="#d4a64a", accent_lt="#f3d78b", paper_ink="#2b2416", paper_head="#5a4415",
        paper="linear-gradient(160deg, #fffdf8 0%, #f8f3e8 55%, #f1e9d8 100%)", paper_solid="#fbf7ee",
        edge="#cdbb92", tint="#fbf3df")),
    "midnight": ("🔵⚪ الأزرق الليلي", dict(
        dark=True,
        page="radial-gradient(1100px 560px at 108% -10%, rgba(59,130,246,.22) 0%, transparent 60%), "
             "radial-gradient(900px 520px at -10% 110%, rgba(56,189,248,.10) 0%, transparent 58%), "
             "linear-gradient(160deg, #0f1a3a 0%, #0a1230 50%, #060b1f 100%)",
        page_ink="#e6edfb", page_muted="#a7b6d6", heading="#9cc3ff",
        side="linear-gradient(185deg, #12204a 0%, #0a1330 55%, #050a1c 100%)", side_ink="#dfe7f8", side_muted="#8ea3c4",
        head="linear-gradient(120deg, #050a1c 0%, #0f1f4d 40%, #1d3f99 82%, #3b6fe0 100%)", head_solid="#0f1f4d",
        primary="linear-gradient(180deg, #5b8ff5 0%, #2563eb 52%, #1a47b8 100%)", primary_solid="#2563eb",
        on_primary="#ffffff", shadow="rgba(37,99,235,.6)",
        accent="#7dd3fc", accent_lt="#bae6fd", paper_ink="#0f172a", paper_head="#1e3a8a",
        paper="linear-gradient(160deg, #ffffff 0%, #f4f7fd 55%, #e9eef9 100%)", paper_solid="#f7f9fe",
        edge="#aebddb", tint="#eef4ff")),
    "emerald_copper": ("🟢🟠 الزمردي والنحاسي", dict(
        dark=True,
        page="radial-gradient(1100px 560px at 108% -10%, rgba(200,121,65,.18) 0%, transparent 60%), "
             "radial-gradient(900px 520px at -10% 110%, rgba(16,185,129,.12) 0%, transparent 58%), "
             "linear-gradient(160deg, #0f2f27 0%, #0a231d 50%, #051410 100%)",
        page_ink="#e7f5ef", page_muted="#a5c7b9", heading="#f0b27a",
        side="linear-gradient(185deg, #123a30 0%, #0a241e 55%, #041210 100%)", side_ink="#ddf1e8", side_muted="#8fb8a6",
        head="linear-gradient(120deg, #041210 0%, #0d3b30 42%, #136b52 80%, #b8692f 100%)", head_solid="#0d3b30",
        primary="linear-gradient(180deg, #2fc497 0%, #059669 52%, #04694b 100%)", primary_solid="#059669",
        on_primary="#ffffff", shadow="rgba(5,150,105,.55)",
        accent="#d08752", accent_lt="#f0b27a", paper_ink="#10231c", paper_head="#065f46",
        paper="linear-gradient(160deg, #ffffff 0%, #f3f9f6 55%, #e6f1ec 100%)", paper_solid="#f5faf7",
        edge="#a9c9bb", tint="#eaf6f0")),
    "graphite_burgundy": ("⚫🔴 الجرافيت والعنابي", dict(
        dark=True,
        page="radial-gradient(1100px 560px at 108% -10%, rgba(159,29,58,.20) 0%, transparent 60%), "
             "radial-gradient(900px 520px at -10% 110%, rgba(212,163,115,.08) 0%, transparent 58%), "
             "linear-gradient(160deg, #2a2b30 0%, #1d1e22 50%, #121316 100%)",
        page_ink="#f1ecec", page_muted="#bdb2b4", heading="#e8a0ae",
        side="linear-gradient(185deg, #2c2d32 0%, #1a1b1f 55%, #0d0d10 100%)", side_ink="#ebe4e5", side_muted="#a5969a",
        head="linear-gradient(120deg, #0d0d10 0%, #26272c 40%, #5c1428 82%, #8f1d3a 100%)", head_solid="#26272c",
        primary="linear-gradient(180deg, #b8324f 0%, #8f1d3a 52%, #66122a 100%)", primary_solid="#8f1d3a",
        on_primary="#ffffff", shadow="rgba(143,29,58,.55)",
        accent="#d4a373", accent_lt="#ecc9a5", paper_ink="#231a1c", paper_head="#7a1932",
        paper="linear-gradient(160deg, #ffffff 0%, #f8f5f5 55%, #efe9ea 100%)", paper_solid="#faf7f7",
        edge="#c9b8bc", tint="#f8eef0")),
    "daylight": ("⚪🔵 النهاري الفاتح", dict(
        dark=False,
        page="radial-gradient(1100px 520px at 105% -8%, rgba(37,99,235,.07) 0%, transparent 60%), "
             "radial-gradient(900px 480px at -8% 108%, rgba(14,165,233,.06) 0%, transparent 58%), #fbfcfe",
        page_ink="#0f172a", page_muted="#475569", heading="#1d4ed8",
        side="linear-gradient(185deg, #ffffff 0%, #f4f7fb 60%, #eaf0f8 100%)", side_ink="#1e293b", side_muted="#64748b",
        head="linear-gradient(120deg, #1e3a8a 0%, #1d4ed8 55%, #3b82f6 100%)", head_solid="#1d4ed8",
        primary="linear-gradient(180deg, #4f8df7 0%, #2563eb 52%, #1d4fc4 100%)", primary_solid="#2563eb",
        on_primary="#ffffff", shadow="rgba(37,99,235,.45)",
        accent="#0ea5e9", accent_lt="#7dd3fc", paper_ink="#0f172a", paper_head="#1e40af",
        paper="linear-gradient(160deg, #ffffff 0%, #fbfcfe 60%, #f3f6fb 100%)", paper_solid="#ffffff",
        edge="#c8d3e6", tint="#eff5ff")),
}

# أسطح «الورق» الفاتحة: ما بداخلها يعود للنص الداكن
_PAPER = ('[data-testid="stForm"]', '[data-testid="stExpander"]', '[data-testid="stMetric"]', '[data-testid="stAlert"]',
          '.fz-card', '.fz-step', '.fz-fact', '.fz-best', '.fz-policy', '.fz-fs-card', '.fz-card-row', '.fz-client',
          '[data-testid="stRadioOption"]', '[data-testid="stTabs"] [role="tablist"]', '[data-testid="stDataFrame"]',
          '[data-testid="stFileUploaderDropzone"]', '[data-testid="stButtonGroup"]', '.fz-income', 'table.fz-fs')


def theme_names():
    return {k: v[0] for k, v in THEMES.items()}


def theme_css(key):
    """طبقة CSS للثيم (نص فارغ للافتراضي أو لمفتاح غير معروف)."""
    pal = THEMES.get(key, THEMES[DEFAULT_THEME])[1]
    if not pal:
        return ""
    p = pal
    paper = ", ".join(f'[data-testid="stMain"] {s}' for s in _PAPER) + ', [role="dialog"]'
    css = f"""
:root {{
  --red:{p['primary_solid']}; --red-dk:{p['paper_head']}; --gold:{p['accent']}; --gold-lt:{p['accent_lt']};
  --espresso:{p['head_solid']}; --espresso2:{p['head_solid']};
  --ink:{p['paper_ink']}; --grad:{p['primary']};
  --grad-gold:linear-gradient(135deg, {p['accent_lt']} 0%, {p['accent']} 60%, {p['primary_solid']} 100%);
  --sh-red:0 1px 0 rgba(255,255,255,.28) inset, 0 -2px 0 rgba(0,0,0,.20) inset, 0 6px 12px -4px rgba(0,0,0,.35),
           0 16px 28px -14px {p['shadow']};
  --e3-primary:{p['primary']}; --e3-gold:{p['accent']}; --e3-gold-lt:{p['accent_lt']}; --e3-card:{p['paper']};
  --e3-navy:{p['head_solid']}; --e3-navy-2:{p['head_solid']}; --e3-royal:{p['primary_solid']};
  --e3-royal-2:{p['primary_solid']}; --e3-edge:{p['edge']};
  --th-page-ink:{p['page_ink']}; --th-page-muted:{p['page_muted']}; --th-heading:{p['heading']};
  --th-on-primary:{p['on_primary']};
}}
.stApp {{ background:{p['page']} !important; background-attachment:fixed !important; }}
[data-testid="stHeader"] {{ background:transparent !important; }}
[data-testid="stHeader"] button, [data-testid="stHeader"] svg {{ color:var(--th-page-ink) !important; }}

/* النص المباشر على الخلفية: لون الثيم، وداخل أسطح الورق: النص الداكن */
[data-testid="stMain"] {{ color:var(--th-page-ink); }}
[data-testid="stMain"] :is(p, li, h5, h6, .stMarkdown, [data-testid="stMarkdownContainer"]) {{ color:inherit; }}
[data-testid="stMain"] [data-testid="stCaptionContainer"],
[data-testid="stMain"] [data-testid="stCaptionContainer"] p {{ color:var(--th-page-muted) !important; }}
[data-testid="stMain"] :is(h1, h2, h3, h4) {{ color:var(--th-heading) !important; }}
{paper} {{ color:var(--ink); }}
:is({paper}) [data-testid="stCaptionContainer"],
:is({paper}) [data-testid="stCaptionContainer"] p {{ color:var(--muted) !important; }}
:is({paper}) :is(h1, h2, h3, h4) {{ color:var(--red-dk) !important; }}
[data-testid="stMain"] [data-testid="stWidgetLabel"] p {{ color:var(--th-page-ink) !important; }}
:is({paper}) [data-testid="stWidgetLabel"] p {{ color:var(--red-dk) !important; }}
[data-testid="stMain"] [data-testid="stAlert"] {{ background:{p['paper_solid']}; border-radius:.6rem; }}

/* أسطح الورق بلون الثيم الفاتح */
[data-testid="stMain"] :is([data-testid="stMetric"], [data-testid="stForm"], [data-testid="stExpander"], .fz-card,
  .fz-fact, .fz-best, .fz-policy, .fz-fs-card, .fz-step, .fz-card-row) {{ background:{p['paper']} !important; }}
[data-testid="stMain"] [data-testid="stExpander"] summary {{ background:{p['paper']} !important; }}
[data-testid="stMain"] [data-testid="stTabs"] [role="tablist"] {{ background:{p['paper_solid']} !important; }}
[data-testid="stMain"] [data-testid="stTab"]:hover {{ background:{p['tint']} !important; }}
[data-testid="stMain"] [data-testid="stDataFrame"] {{ border-color:{p['edge']} !important; }}
.fz-chip, .fz-income tr.h td, table.fz-fs tr.sub td {{ background:{p['tint']} !important; }}
[data-testid="stDialog"] [role="dialog"] {{ background:{p['paper']} !important; }}

/* الترويسات واللوحات الداكنة بلون الثيم */
.fz-header, [data-testid="stMain"] .fz-header, .fz-qv-head, .fz-fs-head, .fz-login-panel, .fz-side-brand {{
  background:{p['head']} !important; border-color:{p['accent']}66 !important; }}
table.fz-fs th {{ background:{p['head']} !important; }}
table.fz-fs tr.head td {{ background:{p['primary']} !important; color:var(--th-on-primary) !important; }}
.fz-login-title {{ color:var(--th-heading) !important; }}
.fz-login-sub {{ color:var(--th-page-muted) !important; }}

/* العناصر النشطة: لون الثيم مع نص متباين عليه */
.stButton > button[kind="primary"], .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"],
[data-testid="stMain"] [data-testid="stTab"][aria-selected="true"], [role="dialog"] [data-testid="stTab"][aria-selected="true"],
[data-testid="stMain"] [data-testid="stRadioOption"]:has(input:checked),
[data-testid="stMain"] [data-testid="stButtonGroup"] button[kind*="Active"],
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button[data-testid="stBaseButton-primary"] {{
  background:var(--grad) !important; color:var(--th-on-primary) !important; border-color:{p['primary_solid']} !important;
  border-bottom-color:{p['accent']} !important; }}
.stButton > button[kind="primary"] p, .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"] p,
[data-testid="stMain"] [data-testid="stTab"][aria-selected="true"] p, [role="dialog"] [data-testid="stTab"][aria-selected="true"] p,
[data-testid="stMain"] [data-testid="stRadioOption"]:has(input:checked) p,
[data-testid="stMain"] [data-testid="stButtonGroup"] button[kind*="Active"] p,
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button[data-testid="stBaseButton-primary"] p {{
  color:var(--th-on-primary) !important; }}
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover {{
  border-color:{p['accent']} !important; }}

/* القائمة الجانبية */
[data-testid="stSidebar"] {{ background:{p['side']} !important; border-left:1px solid {p['accent']}33; }}
[data-testid="stSidebar"] * {{ color:{p['side_ink']}; }}
[data-testid="stSidebar"] .fz-nav-h {{ color:{p['side_muted']} !important; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button p {{ color:{p['side_ink']} !important; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button:hover {{ background:{p['accent']}1f !important;
  border-color:{p['accent']}55 !important; }}
[data-testid="stSidebar"] .stButton > button {{ border-color:{p['accent']}33; }}
"""
    if not p["dark"]:   # ثيم فاتح: قائمة جانبية فاتحة؛ بطاقات المستخدم والشركة تبقى داكنة لنصها الأبيض
        css += f"""
[data-testid="stSidebar"] .fz-user-chip, [data-testid="stSidebar"] .fz-client {{ background:{p['head']} !important; }}
[data-testid="stSidebar"] .fz-user-chip *, [data-testid="stSidebar"] .fz-client * {{ color:#ffffff !important; }}
[data-testid="stSidebar"] .fz-side-brand * {{ color:#ffffff; }}
[data-testid="stSidebar"] .stButton > button {{ background:#ffffff; box-shadow:0 1px 2px rgba(15,23,42,.08); }}
"""
    return "<style>" + css + "</style>"


# ------------------------------------------------------------------ حفظ الاختيار
def _prefs_path(data_dir):
    return os.path.join(data_dir, PREFS_FILE)


def load_prefs(data_dir):
    try:
        with open(_prefs_path(data_dir), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def saved_theme(data_dir, username=None):
    """ثيم المستخدم المحفوظ، وإلا آخر ثيم اختير على هذا الجهاز (لشاشة الدخول)، وإلا الافتراضي."""
    d = load_prefs(data_dir)
    key = (d.get("users") or {}).get(username) if username else None
    key = key or d.get("last")
    return key if key in THEMES else DEFAULT_THEME


def save_theme(data_dir, username, key):
    """يحفظ الاختيار (كتابة ذرية: لا يتلف الملف لو انقطع التشغيل أثناء الحفظ)."""
    if key not in THEMES:
        raise ValueError(key)
    d = load_prefs(data_dir)
    users = d.get("users") if isinstance(d.get("users"), dict) else {}
    if username:
        users[username] = key
    d.update(users=users, last=key)
    os.makedirs(data_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data_dir, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _prefs_path(data_dir))
