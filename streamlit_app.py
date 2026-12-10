# -*- coding: utf-8 -*-
"""
واجهة الويب لنظام الحاجري المالي | ELHAGRY Financial Systems (Streamlit) - تعمل محلياً وعلى Streamlit Cloud.

التشغيل محلياً:
    pip install -r requirements.txt
    streamlit run streamlit_app.py

تستخدم نفس المحرك المحاسبي (الحزمة elhagry_core) وقاعدة البيانات والصلاحيات التي تستخدمها واجهة سطح المكتب
(python foodzone_erp.py). التصميم متجاوب بالكامل: موبايل، تابلت، لابتوب.
"""
import base64
import errno
import functools
import html
import io
import os
import re
import sqlite3
import logging
import tempfile
import time
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st
from PIL import Image
from streamlit.logger import get_logger


def _secrets_to_env():
    """Streamlit Secrets ← متغيرات البيئة قبل تحميل المحرك (ELHAGRY_DB، ELHAGRY_ADMIN_USER، كلمات المرور…)."""
    try:
        for k, v in st.secrets.items():
            if str(k).startswith("ELHAGRY_") and isinstance(v, (str, int, float)):
                os.environ.setdefault(str(k), str(v))
    except Exception:  # noqa: BLE001  لا يوجد secrets.toml
        pass


_secrets_to_env()
import elhagry_core as F  # noqa: E402
import ui_themes as T  # noqa: E402   (ثيمات العرض فقط)
import ui_i18n as I  # noqa: E402   (لغة الواجهة AR / EN: عرض فقط)


def LANG():
    """لغة واجهة هذه الجلسة (تُحدَّد مرة لكل تشغيل في apply_theme من تفضيلات المستخدم)."""
    try:
        lang = st.session_state.get("_ui_lang")
    except Exception:  # noqa: BLE001  خارج جلسة Streamlit
        return I.DEFAULT_LANG
    return lang if lang in I.LANGS else I.DEFAULT_LANG


def L(text):
    """ترجمة نص للغة الواجهة (للنصوص المركبة يدوياً في HTML)."""
    return I.tr(text, LANG())


class _AppErrorHandler(logging.Handler):
    """أعطال خارج main() (أزرار on_click، النوافذ، الأجزاء المستقلة) يلتقطها Streamlit ويخفي تفاصيلها: تُنسخ لسجل الأخطاء."""

    def emit(self, record):
        if record.exc_info and record.exc_info[1] is not None:
            F.log_error(record.exc_info[1], "streamlit")


_st_log = get_logger("streamlit.error_util")
for _h in [h for h in _st_log.handlers if type(h).__name__ == "_AppErrorHandler"]:
    _st_log.removeHandler(_h)
_st_log.addHandler(_AppErrorHandler(logging.ERROR))


def core_outdated():
    """ملفات المحرك تغيّرت بعد تشغيل البرنامج: الواجهة الجديدة تعمل مع محرك قديم في الذاكرة حتى يُعاد التشغيل."""
    loaded = getattr(F, "LOADED_AT", None)
    if loaded is None:
        return True
    folder = os.path.dirname(F.__file__)
    try:
        return any(e.stat().st_mtime > loaded for e in os.scandir(folder) if e.name.endswith(".py"))
    except OSError:
        return False


I.install(st, LANG)
F.enable_connection_pool()   # اتصال واحد لكل خيط بدل عشرات الاتصالات لكل صفحة (نفس المعاملات والحفظ)

# ذاكرة القراءات الثقيلة (المؤشرات، التقارير، القوائم المالية): المفتاح يشمل ختم البيانات F.data_stamp() الذي يتغير مع
# أي حفظ أو استيراد — من هذا البرنامج أو من سطح المكتب — فتظهر البيانات الجديدة فوراً، ومع المستخدم وصلاحياته فلا
# يرى أحد نتيجة محسوبة لصلاحيات غيره. مدة قصوى احتياطية CACHE_TTL.
CACHE_TTL = 300


@st.cache_data(ttl=CACHE_TTL, max_entries=256, show_spinner=False)
def _cached_call(_fn, fn_key, stamp, who, args, kwargs):
    return _fn(*args, **kwargs)


def cached(fn, *args, **kwargs):
    u = U() or {}
    who = (u.get("username") or "", ",".join(sorted(u.get("perms") or ())), bool(u.get("is_admin")))
    return _cached_call(fn, f"{fn.__module__}.{getattr(fn, '__qualname__', fn.__name__)}", F.data_stamp(), who,
                        args, kwargs)


def run_cached(fn, *args, **kwargs):
    """مثل run_safe لكن بنتيجة محفوظة حتى يتغير شيء في البيانات (قراءة فقط: لا تُستخدم لأي عملية تكتب)."""
    return run_safe(cached, fn, *args, **kwargs)

APP_TITLE = F.BRAND_FULL
SESSION_TIMEOUT_MIN = 30
# هوية منتج الحاجري (من الشعار elhagry.png): كحلي عميق + أزرق ملكي + ذهبي
NAVY, NAVY2, ROYAL, GOLD, GOLD_LT = "#0b1e3f", "#13306b", "#1e40af", "#e2b85c", "#f3d78b"
# أسماء ألوان الرسوم البيانية
RED, RED_DK = ROYAL, NAVY
ON_STREAMLIT_CLOUD = os.path.isdir("/mount/src") or bool(os.environ.get("STREAMLIT_SHARING_MODE"))


# ============================================================
# التهيئة والشعار
# ============================================================
@st.cache_resource(show_spinner="جاري تجهيز قاعدة البيانات...")
def boot():
    F.init_db()
    return True


@st.cache_resource(show_spinner=False)
def daily_backup(day):
    """النسخة الاحتياطية اليومية مرة لكل يوم (لا لكل تشغيل للخادم فقط): الخادم قد يبقى يعمل عدة أيام."""
    try:
        F.auto_backup_daily()
    except Exception:  # noqa: BLE001
        pass
    return day


@st.cache_resource
def logo_image():
    """شعار منتج الحاجري (elhagry.png) مقتطعاً من تصميمه، مع لون خلفيته."""
    path = F.find_logo_file()
    if not path:
        return None, NAVY
    try:
        return F.extract_logo_image(Image.open(path))
    except Exception:  # noqa: BLE001
        return None, NAVY


@st.cache_resource
def logo_data_uri(max_w=360):
    im, bg = logo_image()
    if im is None:
        return None
    im = im.copy().convert("RGBA")
    im.thumbnail((max_w, max_w))
    try:  # إزالة لون خلفية الشعار (يصبح شفافاً بحواف ناعمة)
        br, bgg, bb = (int(bg[i:i + 2], 16) for i in (1, 3, 5))
        px = im.load()
        for y in range(im.height):
            for x in range(im.width):
                r, g, b, a = px[x, y]
                d = max(abs(r - br), abs(g - bgg), abs(b - bb))
                if d < 60:
                    px[x, y] = (r, g, b, int(a * max(0, d - 14) / 46))
    except (ValueError, TypeError):
        pass
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


@st.cache_resource
def client_logo_uri(path, mtime, max_w=200):
    """شعار الشركة العميلة (من مجلد بياناتها) لبطاقة «الشركة» — مستقل عن هوية المنتج."""
    try:
        im = Image.open(path).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    im.thumbnail((max_w * 2, max_w * 2))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def client_card_html():
    """بطاقة الشركة العاملة على النظام: اسمها من «بيانات الشركة» وشعارها من مجلد بياناتها."""
    try:
        name = F.company_info().get("company_name") or ""
    except Exception:  # noqa: BLE001
        name = ""
    path = F.find_company_logo()
    uri = client_logo_uri(path, os.path.getmtime(path)) if path else None
    if not (name or uri):
        return ""
    img = f'<img src="{uri}" alt="{html.escape(name)}"/>' if uri else ""
    return (f'<div class="fz-client">{img}<div><div class="k">الشركة</div>'
            f'<div class="n">{html.escape(name)}</div></div></div>')


def page_icon():
    im, _ = logo_image()
    return im if im is not None else "📊"


st.set_page_config(page_title=APP_TITLE, page_icon=page_icon(), layout="wide", initial_sidebar_state="auto")

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Cairo:wght@600;700;800&family=IBM+Plex+Sans+Arabic:wght@400;500;600;700&family=Inter:wght@500;600;700&display=swap');
:root {{
  /* هوية منتج الحاجري: كحلي عميق + أزرق ملكي + ذهبي (من الشعار) */
  --red:{ROYAL}; --red-dk:{NAVY}; --gold:{GOLD}; --gold-lt:{GOLD_LT}; --espresso:{NAVY}; --espresso2:{NAVY2};
  --ink:#0f172a; --ink-2:#1e293b; --muted:#5b6b82; --line:rgba(51,65,85,.16); --line-strong:rgba(51,65,85,.28);
  --surface:#ffffff; --surface-2:#f8fafc; --page:#f1f4f9;
  --ok:#15803d; --ok-bg:#dcfce7; --bad:#b91c1c; --bad-bg:#fee2e2; --warn:#a16207; --warn-bg:#fef3c7; --info:#1e3a8a; --info-bg:#eef3ff;
  /* ظلال متدرجة متعددة الطبقات (إحساس 3D) */
  --sh-1:0 1px 0 rgba(255,255,255,.9) inset, 0 1px 2px rgba(15,23,42,.06), 0 3px 6px -2px rgba(15,23,42,.08),
         0 10px 20px -8px rgba(15,23,42,.14), 0 22px 40px -22px rgba(15,23,42,.30);
  --sh-2:0 1px 0 rgba(255,255,255,.9) inset, 0 2px 4px rgba(15,23,42,.07), 0 8px 16px -4px rgba(15,23,42,.12),
         0 22px 38px -12px rgba(15,23,42,.24), 0 40px 70px -30px rgba(11,30,63,.35);
  --sh-red:0 1px 0 rgba(255,255,255,.28) inset, 0 -2px 0 rgba(0,0,0,.18) inset, 0 6px 12px -4px rgba(11,30,63,.45),
           0 16px 28px -14px rgba(30,64,175,.65);
  --grad:linear-gradient(135deg, #2f5fd0 0%, {ROYAL} 45%, {NAVY} 100%);
  --grad-gold:linear-gradient(135deg, #f8e3ae 0%, {GOLD} 55%, #9a7428 100%);
  --font:'IBM Plex Sans Arabic','Cairo','Segoe UI',Tahoma,sans-serif;
  --font-head:'Cairo','IBM Plex Sans Arabic','Segoe UI',Tahoma,sans-serif;
  --font-num:'Inter','IBM Plex Sans Arabic','Segoe UI',sans-serif;
}}
html, body, .stApp, [data-testid="stSidebar"], button, input, textarea, select, label, p, li, td, th {{
  font-family:var(--font);
}}
.stApp {{
  direction:rtl; color:var(--ink);
  background:
    radial-gradient(1100px 520px at 105% -8%, rgba(30,64,175,.10) 0%, transparent 60%),
    radial-gradient(900px 480px at -8% 108%, rgba(226,184,92,.13) 0%, transparent 58%),
    var(--page);
}}
p, li, label, .stMarkdown {{ color:var(--ink); line-height:1.65; }}
.block-container {{ padding-top:1.1rem; max-width:1440px; }}
h1, h2, h3, h4, h5, h6, p, label, li, .stMarkdown, .stCaption, [data-testid="stMetricLabel"] {{ text-align:right; }}
h1, h2, h3, h4, h5, h6 {{ font-family:var(--font-head); }}
h3, h4 {{ color:var(--red-dk); font-weight:800; letter-spacing:0; }}
[data-testid="stCaptionContainer"], .stCaption {{ color:var(--muted) !important; }}
strong, b {{ font-weight:700; color:var(--ink); }}
input, textarea {{ text-align:right; direction:rtl; }}
input[type="number"] {{ direction:ltr; text-align:right; font-family:var(--font-num); font-weight:600; }}
[data-testid="stDataFrame"], [data-testid="stTable"] {{ direction:ltr; }}

/* ---------- الشريط الجانبي */
[data-testid="stSidebar"] {{
  background:linear-gradient(185deg, #13306b 0%, {NAVY} 50%, #060f22 100%);
  box-shadow:-12px 0 38px rgba(8,15,35,.45), inset 1px 0 0 rgba(243,215,139,.08); border-left:1px solid rgba(243,215,139,.10);
}}
[data-testid="stSidebar"] > div {{ direction:rtl; text-align:right; }}
[data-testid="stSidebar"] * {{ color:#e3e9f3; }}
[data-testid="stSidebar"] .stButton > button {{
  background:rgba(255,255,255,.05); border:1px solid rgba(243,215,139,.16); color:#e3e9f3 !important;
}}
[data-testid="stSidebar"] .stButton > button:hover {{ background:rgba(239,68,68,.18); border-color:rgba(239,68,68,.5); }}
.fz-side-brand {{
  text-align:center; border-radius:18px; padding:10px 10px 12px; margin:4px 0 12px;
  background:linear-gradient(160deg, #13306b 0%, #0b1e3f 100%);
  box-shadow:0 18px 34px -18px rgba(0,0,0,.85), inset 0 0 0 1px rgba(243,215,139,.22), inset 0 1px 0 rgba(255,255,255,.08);
}}
.fz-side-brand img {{ width:62%; max-width:170px; filter:drop-shadow(0 10px 18px rgba(226,184,92,.25)); }}
.fz-side-brand .ar {{ color:#fff !important; font-family:var(--font-head); font-weight:800; font-size:1.05rem; margin-top:8px; }}
.fz-side-brand .en {{ color:{GOLD_LT} !important; letter-spacing:3px; font-size:.68rem; font-weight:700; font-family:var(--font-num); }}
.fz-user-chip {{
  display:flex; align-items:center; gap:10px; background:rgba(255,255,255,.05); border:1px solid rgba(243,215,139,.14);
  border-radius:14px; padding:8px 12px; margin:6px 0 10px; box-shadow:inset 0 1px 0 rgba(255,255,255,.06);
}}
.fz-user-chip .av {{
  width:34px; height:34px; border-radius:50%; background:var(--grad); display:flex; align-items:center;
  justify-content:center; color:#fff !important; font-weight:800; flex:none; box-shadow:var(--sh-red);
}}
.fz-user-chip .n {{ font-weight:700; color:#fff !important; line-height:1.1; }}
.fz-user-chip .r {{ font-size:.75rem; color:{GOLD_LT} !important; }}

/* ---------- بطاقة الشركة العميلة (بيانات الشركة + شعارها من مجلد بياناتها) */
.fz-client {{ display:flex; align-items:center; gap:10px; border-radius:14px; padding:8px 10px; margin:0 0 10px;
  background:rgba(255,255,255,.06); border:1px solid rgba(243,215,139,.22); box-shadow:inset 0 1px 0 rgba(255,255,255,.06); }}
.fz-client img {{ width:64px; height:40px; object-fit:cover; border-radius:8px; flex:none;
  box-shadow:0 6px 14px -8px rgba(0,0,0,.8); }}
.fz-client .k {{ font-size:.7rem; color:{GOLD_LT} !important; font-weight:700; }}
.fz-client .n {{ font-weight:700; color:#fff !important; line-height:1.25; }}
[data-testid="stMain"] .fz-client {{ background:#fff; border-color:var(--line); box-shadow:var(--sh-1); margin-top:12px; }}
[data-testid="stMain"] .fz-client .k {{ color:var(--muted) !important; }}
[data-testid="stMain"] .fz-client .n {{ color:var(--ink) !important; }}

/* ---------- رأس الصفحة */
.fz-header {{
  position:relative; overflow:hidden; display:flex; align-items:center; justify-content:space-between; gap:14px;
  background:linear-gradient(120deg, #081530 0%, {NAVY} 38%, {ROYAL} 78%, #2f5fd0 100%);
  color:#fff; border-radius:20px; padding:18px 26px; margin-bottom:16px; border:1px solid rgba(243,215,139,.25);
  box-shadow:0 1px 0 rgba(255,255,255,.25) inset, 0 -3px 0 rgba(0,0,0,.18) inset, 0 10px 18px -8px rgba(11,30,63,.45),
             0 26px 48px -24px rgba(11,30,63,.75);
}}
.fz-header::before, .fz-header::after {{
  content:""; position:absolute; border-radius:50%; background:rgba(243,215,139,.12); pointer-events:none;
}}
.fz-header::before {{ width:240px; height:240px; left:-60px; top:-120px; }}
.fz-header::after {{ width:160px; height:160px; left:140px; bottom:-110px; background:rgba(255,255,255,.07); }}
.fz-header .t {{ font-family:var(--font-head); font-size:1.5rem; font-weight:800; text-shadow:0 2px 10px rgba(0,0,0,.25); }}
.fz-header .b {{ font-size:.8rem; opacity:.92; letter-spacing:.5px; color:{GOLD_LT}; font-weight:600; }}
.fz-header .u {{
  background:rgba(255,255,255,.14); border:1px solid rgba(243,215,139,.35); backdrop-filter:blur(6px);
  border-radius:999px; padding:6px 14px; font-size:.85rem; font-weight:700; white-space:nowrap; z-index:1;
}}

/* ---------- البطاقات والأقسام (عمق ثلاثي الأبعاد) */
[data-testid="stMetric"], .fz-card, [data-testid="stExpander"], [data-testid="stForm"] {{
  background:linear-gradient(180deg, #ffffff 0%, var(--surface-2) 100%); border:1px solid var(--line); border-radius:18px;
  box-shadow:var(--sh-1); transition:transform .2s cubic-bezier(.2,.8,.2,1), box-shadow .2s ease, border-color .2s ease;
}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {{ border-radius:16px; }}
[data-testid="stMain"] [data-testid="stVerticalBlock"] [data-testid="stVerticalBlockBorderWrapper"][class*="st-key-"],
[data-testid="stMain"] div[data-testid="stVerticalBlockBorderWrapper"] {{ border-color:var(--line) !important; }}
[data-testid="stMetric"] {{ position:relative; overflow:hidden; padding:14px 18px 12px; }}
[data-testid="stMetric"]::before {{
  content:""; position:absolute; inset:0 0 auto 0; height:4px; background:var(--grad);
}}
[data-testid="stMetric"]::after {{
  content:""; position:absolute; inset:4px 0 auto 0; height:1px; background:var(--grad-gold); opacity:.6;
}}
[data-testid="stMetric"]:hover, .fz-card:hover {{ transform:translateY(-4px); box-shadow:var(--sh-2); border-color:var(--line-strong); }}
[data-testid="stMetricLabel"] p {{ color:var(--muted); font-weight:600; font-size:.86rem; }}
[data-testid="stMetricValue"] {{
  font-family:var(--font-num); font-size:1.45rem; font-weight:700; color:var(--ink); direction:ltr; text-align:right;
  font-variant-numeric:tabular-nums; letter-spacing:-.2px;
}}
[data-testid="stMetricDelta"] {{ font-weight:700; }}
.fz-card {{ padding:16px 20px; margin-bottom:12px; }}
.fz-card h4 {{ margin:0 0 6px; }}
.fz-chip {{
  display:inline-block; background:linear-gradient(135deg,#eef3ff,#fef3c7); color:var(--red-dk);
  border:1px solid #e9d29a; border-radius:999px; padding:2px 10px; margin:2px; font-size:.78rem; font-weight:700;
}}
.fz-steps {{ display:flex; gap:10px; flex-wrap:wrap; }}
.fz-step {{
  flex:1 1 200px; background:#fff; border:1px solid var(--line); border-radius:16px; padding:12px 14px;
  box-shadow:var(--sh-1); transition:transform .18s ease, box-shadow .18s ease;
}}
.fz-step:hover {{ transform:translateY(-3px); box-shadow:var(--sh-2); }}
.fz-step b {{
  display:inline-flex; width:26px; height:26px; border-radius:50%; background:var(--grad); color:#fff;
  align-items:center; justify-content:center; margin-left:6px; box-shadow:var(--sh-red);
}}
[data-testid="stDataFrame"] {{
  background:#fff; border-radius:16px; overflow:hidden; border:1px solid var(--line); box-shadow:var(--sh-1);
  transition:box-shadow .2s ease;
}}
[data-testid="stDataFrame"]:hover {{ box-shadow:var(--sh-2); }}
[data-testid="stForm"] {{ padding:18px 20px; }}
[data-testid="stAlert"] {{ border-radius:14px; box-shadow:0 8px 20px -14px rgba(15,23,42,.40); font-weight:600; }}
[data-testid="stExpander"] summary {{ font-weight:700; }}

/* ---------- التبويبات */
[data-testid="stTabs"] [role="tablist"] {{
  gap:6px; background:rgba(255,255,255,.8); padding:6px; border-radius:16px; border:1px solid var(--line);
  box-shadow:inset 0 1px 2px rgba(15,23,42,.06), 0 10px 22px -18px rgba(15,23,42,.45); flex-wrap:wrap;
}}
[data-testid="stTab"] {{ border-radius:12px; padding:8px 16px !important; font-weight:700; height:auto; transition:all .16s; }}
[data-testid="stTab"]:hover {{ background:#eef3ff; }}
[data-testid="stTab"][aria-selected="true"] {{ background:var(--grad); box-shadow:var(--sh-red); }}
[data-testid="stTab"][aria-selected="true"] p {{ color:#fff !important; }}

/* ---------- الأزرار والحقول */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{
  border-radius:12px; font-weight:700; background:linear-gradient(180deg,#fff 0%,#f6f8fc 100%); color:var(--red-dk);
  border:1px solid rgba(11,30,63,.22);
  box-shadow:0 1px 0 #fff inset, 0 -2px 0 rgba(51,65,85,.06) inset, 0 2px 0 rgba(15,23,42,.05), 0 10px 20px -14px rgba(15,23,42,.5);
  transition:transform .16s ease, box-shadow .16s ease, border-color .16s ease;
}}
.stButton > button p, .stDownloadButton > button p, .stFormSubmitButton > button p {{ font-weight:700; }}
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover {{
  transform:translateY(-2px); border-color:var(--red); color:var(--red);
  box-shadow:0 1px 0 #fff inset, 0 16px 26px -14px rgba(30,64,175,.55);
}}
.stButton > button:active {{ transform:translateY(0); }}
.stButton > button[data-testid="stBaseButton-primary"],
.stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"],
.stButton > button[kind="primary"] {{
  background:var(--grad) !important; color:#fff !important; border:1px solid rgba(11,30,63,.6) !important;
  box-shadow:var(--sh-red);
}}
.stButton > button[data-testid="stBaseButton-primary"]:hover,
.stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"]:hover {{
  filter:brightness(1.07); color:#fff !important; transform:translateY(-2px);
}}
.stButton > button[data-testid="stBaseButton-primary"] p,
.stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"] p {{ color:#fff !important; }}
.stButton > button[data-testid="stBaseButton-tertiary"] {{ background:transparent; box-shadow:none; border-color:transparent; }}
.stButton > button:disabled {{ opacity:.55; transform:none; }}
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stDateInputField"],
[data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"], [data-testid="stTextArea"] textarea {{
  border-radius:12px !important; background:#fbfcfe !important; border:1px solid #c7d2e3 !important;
  box-shadow:inset 0 1px 2px rgba(15,23,42,.06); transition:border-color .15s, box-shadow .15s;
}}
[data-testid="stTextInputRootElement"] input, [data-testid="stNumberInputContainer"] input {{ background:transparent !important; }}
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stDateInputField"]:focus-within, [data-testid="stSelectbox"] [role="group"]:focus-within {{
  border-color:var(--gold) !important; box-shadow:0 0 0 3px rgba(226,184,92,.25); background:#fff !important;
}}
[data-testid="stWidgetLabel"] p {{ font-weight:600; color:var(--ink-2); }}
[data-testid="stFileUploaderDropzone"] {{
  border:2px dashed #a9bce0; border-radius:18px; background:linear-gradient(135deg,#eef3ff 0%,#fbf6e9 100%);
  transition:all .18s ease;
}}
[data-testid="stFileUploaderDropzone"]:hover {{ border-color:var(--gold); box-shadow:var(--sh-2); }}

/* ---------- النافذة المنبثقة (المعاينة السريعة): خلفية معتمة ومموّهة + بطاقة عائمة ثلاثية الأبعاد */
[data-testid="stDialog"] {{
  background:rgba(8,15,35,.46) !important; backdrop-filter:blur(7px) saturate(115%);
  -webkit-backdrop-filter:blur(7px) saturate(115%);
}}
[data-testid="stDialog"] [role="dialog"] {{
  direction:rtl; border-radius:24px !important; border:1px solid rgba(226,184,92,.35);
  background:linear-gradient(180deg,#ffffff 0%,#fbf7f2 100%);
  box-shadow:0 1px 0 #fff inset, 0 2px 6px rgba(8,15,35,.10), 0 18px 36px -10px rgba(8,15,35,.35),
             0 50px 90px -30px rgba(11,30,63,.55);
  animation:fzPop .22s cubic-bezier(.2,.9,.25,1.15);
}}
[data-testid="stDialog"] [role="dialog"] > div:first-child {{ border-bottom:1px solid var(--line); }}
@keyframes fzPop {{ from {{ opacity:0; transform:translateY(14px) scale(.975); }} to {{ opacity:1; transform:none; }} }}
.st-key-fz_crumbs {{ flex-wrap:wrap; align-items:center; row-gap:4px; padding:6px 8px; border-radius:14px;
  background:linear-gradient(135deg,#eef3ff,#fbf6e9); border:1px solid #dbe3f0; box-shadow:inset 0 1px 0 #fff; }}
.st-key-fz_crumbs .stButton > button {{ min-height:32px; padding:2px 10px; font-size:.85rem; }}
.st-key-fz_crumbs .stButton > button:disabled {{ opacity:1; }}
.fz-crumb-sep {{ color:var(--gold); font-weight:800; font-size:1.2rem; }}
.st-key-fz_chain_nav {{ justify-content:space-between; }}
.st-key-fz_resume_bar {{ margin:-8px 0 8px; }}
.st-key-fz_resume_bar .stButton > button {{ color:var(--red) !important; }}
.fz-qv-head {{
  position:relative; overflow:hidden; border-radius:18px; padding:14px 18px; margin:6px 0 10px; color:#fff;
  background:linear-gradient(120deg,#081530 0%,{NAVY} 45%,{ROYAL} 100%); border:1px solid rgba(243,215,139,.3);
  box-shadow:0 1px 0 rgba(255,255,255,.22) inset, 0 14px 28px -16px rgba(11,30,63,.8);
}}
.fz-qv-head .fz-qv-t {{ font-family:var(--font-head); font-size:1.3rem; font-weight:800; color:#fff; }}
.fz-qv-head .fz-qv-s {{ color:{GOLD_LT}; font-weight:600; margin-top:2px; }}
.fz-qv-chips {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }}
.fz-badge {{ display:inline-block; border-radius:999px; padding:2px 10px; font-size:.78rem; font-weight:700;
  border:1px solid transparent; background:#fff; color:var(--ink); box-shadow:0 2px 6px -2px rgba(0,0,0,.25); }}
.fz-badge.ok {{ background:var(--ok-bg); color:var(--ok); border-color:#86efac; }}
.fz-badge.bad {{ background:var(--bad-bg); color:var(--bad); border-color:#fca5a5; }}
.fz-badge.warn {{ background:var(--warn-bg); color:var(--warn); border-color:#fcd34d; }}
.fz-badge.info {{ background:var(--info-bg); color:var(--info); border-color:#c7d5f0; }}
.fz-facts {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(190px,1fr)); gap:8px; margin:4px 0 12px; }}
.fz-fact {{ background:#fff; border:1px solid var(--line); border-radius:12px; padding:8px 12px; box-shadow:var(--sh-1); }}
.fz-fact .k {{ display:block; color:var(--muted); font-size:.76rem; font-weight:600; }}
.fz-fact .v {{ display:block; color:var(--ink); font-weight:700; word-break:break-word; }}

/* ---------- شاشة الدخول */
.fz-login-panel {{
  border-radius:26px; padding:26px 22px 22px; text-align:center; color:#fff; position:relative; overflow:hidden;
  background:linear-gradient(160deg,#13306b 0%,#0b1e3f 100%); border:1px solid rgba(243,215,139,.28);
  box-shadow:0 1px 0 rgba(255,255,255,.08) inset, 0 20px 40px -18px rgba(8,15,35,.85), 0 50px 80px -40px rgba(11,30,63,.6);
}}
.fz-login-panel img {{ width:74%; max-width:300px; filter:drop-shadow(0 18px 28px rgba(226,184,92,.25)); }}
.fz-login-panel .en {{ color:{GOLD_LT}; letter-spacing:4px; font-size:.78rem; font-weight:700; margin-top:12px; font-family:var(--font-num); }}
.fz-login-panel .ar {{ color:#fff; font-family:var(--font-head); font-size:1.3rem; font-weight:800; margin-top:10px; }}
.fz-login-title {{ font-family:var(--font-head); font-size:2.1rem; font-weight:800; color:var(--ink); margin-bottom:0; }}
.fz-login-sub {{ color:var(--muted); margin-bottom:10px; font-weight:500; }}

/* ---------- قائمة الدخل */
.fz-income {{ width:100%; border-collapse:separate; border-spacing:0; direction:rtl; font-size:.95rem; background:#fff;
  border-radius:18px; overflow:hidden; box-shadow:var(--sh-1); border:1px solid var(--line); }}
.fz-income td {{ padding:7px 14px; border-bottom:1px solid #e8edf5; }}
.fz-income td.v {{ text-align:left; direction:ltr; font-family:var(--font-num); font-variant-numeric:tabular-nums;
  white-space:nowrap; font-weight:600; }}
.fz-income tr:hover td {{ background:#f5f8ff; }}
.fz-income tr.h td {{ font-weight:800; background:linear-gradient(90deg,#eef3ff,#fbf6e9); color:var(--red-dk); }}
.fz-income tr.sec td {{ font-weight:800; color:var(--red); padding-top:14px; }}
/* ---------- قائمة التنقل المجمعة */
.fz-nav-h {{ color:#8ea3c4 !important; font-size:.72rem; font-weight:800; letter-spacing:.5px; margin:12px 6px 4px; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button {{
  justify-content:flex-start; text-align:right; background:transparent !important; border:1px solid transparent !important;
  box-shadow:none !important; color:#e3e9f3 !important; padding:6px 12px; min-height:38px; border-radius:12px;
}}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button p {{ color:#e3e9f3 !important; font-weight:600; text-align:right; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button > div {{ width:100%; justify-content:flex-start !important; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] {{ margin-top:-12px; }}
[data-testid="stSidebar"] .fz-nav-h {{ margin-bottom:12px; }}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button:hover {{
  background:rgba(243,215,139,.08) !important; border-color:rgba(243,215,139,.25) !important; transform:translateX(-3px);
}}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button[data-testid="stBaseButton-primary"] {{
  background:var(--grad) !important; box-shadow:var(--sh-red) !important; border-color:rgba(243,215,139,.35) !important;
}}
[data-testid="stSidebar"] [class*="st-key-nav_btn_"] button[data-testid="stBaseButton-primary"] p {{ color:#fff !important; font-weight:800; }}
[data-testid="stSidebar"] .st-key-nav_btn_import button {{ border:1px solid rgba(243,215,139,.45) !important; }}
[data-testid="stSidebar"] .st-key-nav_btn_import button p {{ color:{GOLD_LT} !important; }}
[data-testid="stSidebar"] .st-key-nav_btn_import button::after {{
  content:"Excel / CSV"; margin-right:auto; font-size:.62rem; font-weight:800; color:#0b1e3f; background:{GOLD_LT};
  border-radius:999px; padding:1px 8px; white-space:nowrap;
}}
[data-testid="stSidebar"] .st-key-nav_btn_discounts button p {{ color:#f3d78b !important; }}
[data-testid="stSidebar"] .st-key-ui_theme_pick [data-baseweb="select"] > div {{
  background:#ffffff !important; border:1px solid rgba(243,215,139,.55) !important; border-radius:12px !important; }}
[data-testid="stSidebar"] .st-key-ui_theme_pick :is(input, svg, [data-baseweb="select"] *) {{ color:#0f172a !important;
  -webkit-text-fill-color:#0f172a !important; opacity:1 !important; }}
[data-testid="stSidebar"] .st-key-ui_theme_pick {{ margin-bottom:6px; }}
/* مبدّلا اللغة (AR / EN) والوضع (فاتح / داكن): غير المختار أبيض بنص داكن، والمختار بلون الثيم بنص أبيض — بكل الثيمات */
:is([data-testid="stSidebar"], [data-testid="stMain"]) :is(.st-key-ui_lang_pick, .st-key-ui_mode_pick, .st-key-ui_lang_login) button[data-variant] {{
  background:#ffffff !important; border:1px solid rgba(243,215,139,.55) !important; min-height:2.1rem; }}
:is([data-testid="stSidebar"], [data-testid="stMain"]) :is(.st-key-ui_lang_pick, .st-key-ui_mode_pick, .st-key-ui_lang_login) button[data-variant] :is(p, span, div) {{
  color:#0f172a !important; font-weight:800 !important; }}
:is([data-testid="stSidebar"], [data-testid="stMain"]) :is(.st-key-ui_lang_pick, .st-key-ui_mode_pick, .st-key-ui_lang_login) button[aria-checked="true"] {{
  background:var(--grad) !important; border-color:{GOLD} !important; }}
:is([data-testid="stSidebar"], [data-testid="stMain"]) :is(.st-key-ui_lang_pick, .st-key-ui_mode_pick, .st-key-ui_lang_login) button[aria-checked="true"] :is(p, span, div) {{
  color:var(--th-on-primary, #ffffff) !important; }}
[data-testid="stSidebar"] .st-key-ui_lang_pick [data-testid="stWidgetLabel"] p {{ color:inherit !important;
  font-weight:800 !important; opacity:.95; }}
[data-testid="stSidebar"] .st-key-logout_btn button:hover {{ background:rgba(239,68,68,.18) !important; border-color:rgba(239,68,68,.5) !important; }}

/* ---------- محدد الأقسام داخل الصفحات (أزرار حبوب) */
[data-testid="stMain"] [data-testid="stRadio"] [role="radiogroup"] {{ gap:8px; flex-wrap:wrap; }}
[data-testid="stMain"] [data-testid="stRadioOption"] {{
  background:#fff; border:1px solid var(--line); border-radius:12px; padding:7px 16px; box-shadow:var(--sh-1);
  transition:all .16s ease; cursor:pointer;
}}
[data-testid="stMain"] [data-testid="stRadioOption"]:hover {{ transform:translateY(-2px); border-color:var(--red); }}
[data-testid="stMain"] [data-testid="stRadioOption"] > div > div:first-child:not([data-testid]) {{ display:none; }}
[data-testid="stMain"] [data-testid="stRadioOption"]:has(input:checked) {{
  background:var(--grad); border-color:transparent; box-shadow:var(--sh-red);
}}
[data-testid="stMain"] [data-testid="stRadioOption"]:has(input:checked) p {{ color:#fff !important; font-weight:800; }}
/* ============================================================
   التصميم المتجاوب: لابتوب (> 1024px) / تابلت (641–1024px) / موبايل (≤ 640px)
   ============================================================ */
html, body {{ overflow-x:hidden; }}
[data-testid="stSidebar"][data-collapsed="true"], [data-testid="stSidebar"][aria-expanded="false"] {{
  visibility:hidden; min-width:0 !important; width:0 !important; overflow:hidden;
}}
[data-testid="stMain"] {{ overflow-x:hidden; }}
.block-container {{ padding-left:1.4rem; padding-right:1.4rem; }}
[data-testid="stDataFrame"], [data-testid="stTable"], [data-testid="stDataFrameResizable"] {{
  max-width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; overscroll-behavior-x:contain;
}}
[data-testid="stTable"] table {{ min-width:560px; }}
.fz-scroll {{ width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; border-radius:18px; }}
.fz-scroll > table {{ min-width:520px; }}
.fz-income td:first-child {{ white-space:normal; word-break:break-word; }}
[data-testid="stMain"] [data-testid="stHorizontalBlock"] {{ flex-wrap:wrap; row-gap:.6rem; }}
[data-testid="stMain"] [data-testid="stColumn"], [data-testid="stMain"] [data-testid="column"] {{ min-width:0; }}
[data-testid="stMetricValue"] > div {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
[data-testid="stMetricLabel"] p {{ white-space:normal; line-height:1.3; }}
.fz-step {{ min-width:0; }}
img, svg, canvas {{ max-width:100%; }}
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{ min-height:42px; }}

/* ---------- بطاقات الجداول: مخفية على الشاشات الواسعة، وتحل محل الجدول على الموبايل */
.fz-cards {{ display:none; }}
.fz-card-row {{ background:#fff; border:1px solid var(--line); border-radius:14px; padding:10px 12px; margin-bottom:8px;
  box-shadow:var(--sh-1); }}
.fz-card-row .t {{ font-weight:800; color:var(--red-dk); margin-bottom:6px; white-space:normal; word-break:break-word; }}
.fz-kv {{ display:flex; justify-content:space-between; gap:10px; padding:3px 0; border-top:1px dashed #e8edf5; }}
.fz-kv .k {{ color:var(--muted); font-size:.82rem; flex:0 0 auto; max-width:48%; }}
.fz-kv .v {{ font-weight:700; text-align:left; white-space:normal; word-break:break-word; }}
.fz-kv .v.n {{ direction:ltr; font-family:var(--font-num); font-variant-numeric:tabular-nums; }}
.fz-kv.hl {{ background:#fef08a; border-radius:8px; padding:3px 6px; }}
.fz-cards-more {{ color:var(--muted); font-size:.8rem; text-align:center; padding:6px; }}

/* ---------- مساحة العمل: تبويبات متجاورة (تقرير | كشف | فاتورة | سداد) */
.st-key-ws_bar {{ justify-content:space-between; flex-wrap:wrap; row-gap:2px; }}
.st-key-ws_tab [data-testid="stTab"] p {{ max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.st-key-cv_pay_summary [data-testid="stMetric"] {{ min-width:150px; }}
.st-key-cv_pay_summary > div {{ flex:1 1 150px; min-width:0; }}

/* ---------- تابلت */
@media (max-width: 1024px) {{
  .st-key-ws_tab [data-testid="stTab"] p {{ max-width:210px; font-size:.88rem; }}
  .block-container {{ padding:.9rem 1rem 3rem; max-width:100%; }}
  [data-testid="stMain"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
  [data-testid="stMain"] [data-testid="stHorizontalBlock"] > [data-testid="column"] {{
    flex:1 1 calc(50% - 1rem) !important; min-width:calc(50% - 1rem) !important; width:auto !important;
  }}
  [data-testid="stMetricValue"] {{ font-size:1.22rem; }}
  .fz-header {{ padding:16px 18px; border-radius:18px; }}
  .fz-header .t {{ font-size:1.25rem; }}
  [data-testid="stTab"] {{ padding:7px 12px !important; }}
  .fz-login-panel {{ padding:20px 16px 18px; }}
}}

/* ---------- موبايل */
@media (max-width: 640px) {{
  .block-container {{ padding:3.75rem .7rem 3rem; }}   /* تحت شريط Streamlit العلوي (60px) لا خلفه */
  [data-testid="stMain"] [data-testid="stHorizontalBlock"] {{ flex-direction:column; gap:.5rem; }}
  [data-testid="stMain"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
  [data-testid="stMain"] [data-testid="stHorizontalBlock"] > [data-testid="column"] {{
    flex:1 1 100% !important; min-width:100% !important; width:100% !important;
  }}
  .stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{ width:100%; }}
  .fz-header {{ flex-direction:column; align-items:flex-end; padding:14px 16px; gap:8px; }}
  .fz-header .t {{ font-size:1.1rem; }}
  .fz-header .u {{ white-space:normal; font-size:.78rem; }}
  .fz-header::before, .fz-header::after {{ display:none; }}
  [data-testid="stMetric"] {{ padding:10px 14px 8px; }}
  [data-testid="stMetricValue"] {{ font-size:1.1rem; }}
  [data-testid="stMetric"]:hover, .fz-card:hover, .fz-step:hover {{ transform:none; }}
  [data-testid="stTabs"] [role="tablist"] {{ flex-wrap:nowrap; overflow-x:auto; -webkit-overflow-scrolling:touch; }}
  [data-testid="stTab"] {{ flex:none; white-space:nowrap; padding:6px 10px !important; }}
  [data-testid="stForm"] {{ padding:12px 12px; }}
  .st-key-ws_tab [role="tablist"] {{ flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none; }}
  .st-key-ws_tab [role="tablist"]::-webkit-scrollbar {{ display:none; }}
  .st-key-ws_tab [data-testid="stTab"] {{ min-height:42px; }}
  .st-key-ws_tab [data-testid="stTab"] p {{ max-width:170px; font-size:.82rem; }}
  .st-key-ws_bar .stButton > button, [class*="st-key-ws_x_"] .stButton > button,
  [class*="st-key-inv_inline_x_"] .stButton > button {{ width:auto; min-height:40px; }}
  .st-key-cv_pay_summary {{ flex-direction:column !important; }}
  .st-key-cv_pay_summary > div {{ width:100% !important; }}
  .fz-card {{ padding:12px 14px; }}
  .fz-step {{ flex:1 1 100%; }}
  .fz-income {{ font-size:.86rem; }}
  .fz-income td {{ padding:6px 8px; }}
  input, textarea, select {{ font-size:16px !important; }}   /* يمنع التكبير التلقائي في iOS */
  [class*="st-key-fzt_c_"] [data-testid="stDataFrame"],
  [class*="st-key-fzt_c_"] [data-testid="stElementContainer"]:has([data-testid="stDataFrame"]) {{ display:none; }}
  [class*="st-key-fzt_c_"] .fz-cards {{ display:block; }}
  .stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{ min-height:46px; }}
  [data-testid="stDataEditor"], [data-testid="stDataFrame"] {{ font-size:.9rem; }}
  .fz-login-panel {{ padding:16px 12px 14px; border-radius:20px; }}
  .fz-login-title {{ font-size:1.5rem; }}
  [data-testid="stMain"] [data-testid="stRadioOption"] {{ padding:6px 12px; }}
  h3 {{ font-size:1.15rem; }} h4 {{ font-size:1.02rem; }}
  .fz-facts {{ grid-template-columns:1fr 1fr; }}
  .st-key-fz_crumbs .stButton > button, .st-key-fz_chain_nav .stButton > button {{ width:auto; }}
}}

/* ---------- موبايل وتابلت (≤ 992px): بطاقات الهوية والترويسة مضغوطة (شريط أفقي صغير بدل لوحة تملأ الشاشة) لتبقى
   المساحة للوحدات ومساحة العمل. الحاسوب (> 992px) بلا أي تغيير. */
@media (max-width: 992px) {{
  .fz-login-panel {{ display:flex; align-items:center; gap:14px; text-align:start; padding:10px 14px !important;
    border-radius:16px !important; min-height:0 !important; }}
  .fz-login-panel img {{ width:58px !important; max-width:58px !important; flex:none; filter:none; }}
  .fz-login-panel .ar {{ font-size:1.02rem !important; margin-top:0 !important; line-height:1.3; }}
  .fz-login-panel .en {{ font-size:.6rem !important; letter-spacing:2px !important; margin-top:2px !important; }}
  .fz-login-panel::before, .fz-login-panel::after {{ display:none; }}
  .fz-login-title {{ font-size:1.45rem; margin-top:6px; }}
  [data-testid="stMain"] .fz-client {{ margin-top:8px; padding:6px 10px; }}
  .fz-client img {{ width:44px; height:28px; }}
  .fz-side-brand {{ display:flex; align-items:center; gap:10px; text-align:start; padding:8px 10px !important;
    margin:0 0 8px !important; border-radius:14px !important; }}
  .fz-side-brand img {{ width:48px !important; max-width:48px !important; flex:none; filter:none; }}
  .fz-side-brand .ar {{ font-size:.95rem !important; margin-top:0 !important; }}
  .fz-side-brand .en {{ font-size:.55rem !important; letter-spacing:1.5px !important; }}
  .fz-header, [data-testid="stMain"] .fz-header {{ padding:10px 14px !important; border-radius:14px !important;
    margin-bottom:10px !important; min-height:0 !important; gap:6px !important; }}
  .fz-header .t {{ font-size:1.08rem !important; line-height:1.3; }}
  .fz-header .b {{ font-size:.68rem !important; }}
  .fz-header .u {{ font-size:.74rem !important; padding:3px 10px !important; }}
  .fz-header::before, .fz-header::after {{ display:none !important; }}
  /* أخف على أجهزة الجوال: بلا تحريك ولا ظلال متعددة الطبقات مكلفة الرسم أثناء التمرير */
  [data-testid="stMetric"], .fz-card, .fz-step, .fz-best, .fz-card-row {{ transition:none !important; }}
  [data-testid="stMain"] [data-testid="stDataFrame"] {{ max-width:100%; overflow-x:auto; }}
  [data-testid="stMain"] .block-container {{ overflow-x:hidden; }}
}}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

# طبقة التصميم ثلاثي الأبعاد (ملف مستقل يُحمَّل بعد التنسيق الأساسي فيتقدّم عليه). تُقرأ من جديد عند تغيّر الملف.
UI_CSS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "elhagry_3d.css")
UI_VERSION = "واجهة 3D v2"


@functools.lru_cache(maxsize=4)
def _ui_css(mtime):
    with open(UI_CSS_FILE, encoding="utf-8") as fh:
        return fh.read()


try:
    st.html(f"<style>{_ui_css(os.path.getmtime(UI_CSS_FILE))}</style>")
except OSError:
    pass


# ============================================================
# أدوات مساعدة
# ============================================================
def U():
    return st.session_state.get("user")


def can(key):
    u = U()
    return bool(u) and F.user_can(u, key)


def can_fin(role):
    u = U()
    return bool(u) and F.user_can_fin(u, role)


def flash(msg, kind="success"):
    st.session_state.setdefault("_flash", []).append((kind, msg))


def show_flash():
    for kind, msg in st.session_state.pop("_flash", []):
        getattr(st, kind)(msg)
        if _chain().get("open"):   # الرسالة خلف النافذة العائمة: تظهر أيضاً كإشعار فوقها
            st.toast(msg)


def run_safe(fn, *args, **kwargs):
    """ينفذ عملية ويعرض أخطاء المستخدم كتنبيه مفهوم، وأي عطل غير متوقع كرسالة عامة دون كشف التفاصيل."""
    u = U()
    if u:   # النافذة العائمة تُحدَّث وحدها بلا main(): المستخدم وصلاحياته تُثبَّت قبل كل عملية
        F.set_current_user(u["username"], "web", u)
    try:
        return True, fn(*args, **kwargs)
    except F.UserError as e:
        st.error(str(e))
    except sqlite3.OperationalError as e:
        if "locked" in str(e):
            st.error("قاعدة البيانات مشغولة أو مقفلة مؤقتاً، أعد المحاولة بعد لحظات.")
        else:   # التفاصيل (أسماء الجداول/الأعمدة) في سجل الأخطاء المحلي فقط
            st.error(f"{L('تعذّر تنفيذ العملية على قاعدة البيانات. رقم مرجعي للدعم')}: "
                     f"{F.log_error(e, getattr(fn, '__name__', ''))}")
    except Exception as e:  # noqa: BLE001
        st.error(f"{L('حدث خطأ غير متوقع. رقم مرجعي للدعم')}: {F.log_error(e, getattr(fn, '__name__', ''))} "
                 f"({L('التفاصيل في سجل الأخطاء المحلي')}).")
    return False, None


def money(v):
    return f"{(v or 0):,.2f}"


NAME_HINTS = ("الصنف", "الاسم", "اسم", "البيان", "الطرف", "العميل", "المورد", "الحساب", "الحركة", "البند", "الملاحظات",
              "ملاحظات", "الوصف", "المندوب", "التقرير", "الحقول", "القيمة",
              # نفس الأعمدة بعد ترجمتها (واجهة EN)
              "Item", "Name", "Description", "Party", "Customer", "Supplier", "Account", "Movement", "Notes",
              "Sales rep", "Report", "Fields")
WRAP_AT = 34          # نص أطول من هذا = تفعيل التفاف النص داخل الخلية (صفوف أعلى)
CARD_ROWS_MAX = 300   # أقصى صفوف تُعرض كبطاقات على الموبايل
CARD_ROWS_MOBILE = 120   # على الموبايل/التابلت: بطاقات أقل = صفحة أخف على شبكات الجوال (والباقي بـ «عرض الكل» أو Excel)
ROWS_LIMIT = 500      # الجداول والتقارير الكبيرة: أول 500 سطر مبدئياً مع زر «عرض كل الصفوف» (سرعة الرسم والتنقل)
_MOBILE_UA = ("mobi", "android", "iphone", "ipad", "ipod", "tablet", "silk", "kindle", "opera mini")


def is_mobile():
    """متصفح جوال/تابلت (من User-Agent): بطاقات الجداول تُرسل له فقط؛ الحاسوب لا يحمّلها أصلاً (كانت مخفية بالـ CSS)."""
    try:
        ua = (st.context.headers.get("User-Agent") or "").lower()
    except Exception:  # noqa: BLE001  خارج جلسة متصفح (الاختبارات)
        return False
    return any(k in ua for k in _MOBILE_UA)


def rows_window(n, key, limit=ROWS_LIMIT):
    """كم سطراً يُعرض من n: الكل لو n ≤ limit أو اختار المستخدم «عرض كل الصفوف»، وإلا أول limit مع شرح وزر."""
    if not limit or n <= limit:
        return n
    c1, c2 = st.columns([3, 1], vertical_alignment="center")
    show_all = c2.toggle("عرض كل الصفوف", key=key)
    if LANG() == "en":
        msg = f"Showing all {n:,} rows." if show_all else f"Showing the first {limit:,} of {n:,} rows for speed."
    else:
        msg = f"معروض كل الصفوف ({n:,})." if show_all else f"يُعرض أول {limit:,} سطر من {n:,} لسرعة الصفحة."
    c1.caption("📄 " + msg)
    return n if show_all else limit


def _is_num_col(df, c, numeric):
    return c in numeric or pd.api.types.is_numeric_dtype(df[c])


def _cell_text(v, c, money_cols, qty_cols, pct_cols):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if c in pct_cols:
            return f"{v:,.1f}%"
        if c in qty_cols:
            return f"{v:,.3f}".rstrip("0").rstrip(".")
        if c in money_cols:
            return f"{v:,.2f}"
    return str(v)


def _cards_html(df, money_cols, qty_cols, pct_cols, numeric, highlight=frozenset(), max_rows=CARD_ROWS_MAX):
    """نفس بيانات الجدول كبطاقات (تظهر على الموبايل فقط بدلاً من الجدول العريض): لا تمرير أفقي ولا قص للنص."""
    cols = list(df.columns)
    title_col = next((c for c in cols if any(h in str(c) for h in NAME_HINTS)), cols[0])
    # خصائص كل عمود تُحسب مرة واحدة (لا لكل خلية): نوع الرقم، الإبراز، والعنوان المهرَّب
    meta = [(c, "n" if _is_num_col(df, c, numeric) else "", " hl" if c in highlight else "", html.escape(str(c)))
            for c in cols if c != title_col]
    out = ['<div class="fz-cards">']
    for _, row in df.head(max_rows).iterrows():
        title = html.escape(_cell_text(row[title_col], title_col, money_cols, qty_cols, pct_cols))
        items = []
        for c, cls, hl, k in meta:
            v = _cell_text(row[c], c, money_cols, qty_cols, pct_cols)
            if v == "":
                continue
            items.append(f'<div class="fz-kv{hl}"><span class="k">{k}</span>'
                         f'<span class="v {cls}">{html.escape(v)}</span></div>')
        out.append(f'<div class="fz-card-row"><div class="t">{title or "—"}</div>{"".join(items)}</div>')
    if len(df) > max_rows:
        out.append(f'<div class="fz-cards-more">يُعرض أول {max_rows} سطراً من {len(df):,}. '
                   'لعرض الكل افتح الصفحة على شاشة أعرض أو نزّل Excel.</div>')
    out.append("</div>")
    return "".join(out)


def table(df, money_cols=(), qty_cols=(), pct_cols=(), height=None, reverse=True, select_key=None, multi=False,
          cards=None, highlight=(), quick_view=None, qv_key=None, limit=ROWS_LIMIT, col_px=None):
    """جدول تفاعلي موحد لكل البرنامج:
    - المحاذاة: العنوان والبيانات بنفس المحاذاة (يمين للعربي) فتقع القيم تحت عناوينها مباشرة.
    - النصوص الطويلة (البند، اسم الحساب، الملاحظات...): أعمدة عريضة + التفاف النص داخل الخلية بدون قص.
    - الترتيب بالنقر على العنوان، وأول عمود منطقي يظهر يميناً.
    - على الموبايل: الجداول للعرض فقط تتحول تلقائياً إلى بطاقات (بدون تمرير أفقي).
    select_key: تفعيل اختيار صف (يرجع أرقام الصفوف المختارة).
    quick_view: قائمة «خطوة معاينة» لكل صف (نفس ترتيب df) ← عمود 👁️ أول الجدول؛ النقر على العين يفتح المعاينة
    السريعة العائمة لهذا الصف دون مغادرة الصفحة (qv_key مفتاح ثابت للجدول عند عدم وجود select_key)."""
    col_px = {L(k): v for k, v in (col_px or {}).items()}   # عرض ثابت (بكسل) لأعمدة محددة حتى يظهر الجدول كله بلا تثبيت
    if df is None or df.empty:
        _drop_stale_selection(select_key or (qv_key if quick_view is not None else None), 0)
        st.caption("لا توجد بيانات.")
        return [] if select_key else None
    if LANG() == "en":   # عرض فقط: عناوين الأعمدة والقيم النصية المعروفة بالإنجليزية (ترتيب الصفوف وفهارسها كما هي)
        names = {c: L(c) if isinstance(c, str) else c for c in df.columns}
        df = df.rename(columns=names)
        money_cols, qty_cols, pct_cols, highlight = ([names.get(c, c) for c in grp]
                                                     for grp in (money_cols, qty_cols, pct_cols, highlight))
        numeric_en = set(money_cols) | set(qty_cols) | set(pct_cols)
        for c in df.columns:
            if c not in numeric_en and (df[c].dtype == object or pd.api.types.is_string_dtype(df[c])):   # pandas 3: النص str
                df[c] = df[c].map(lambda v: L(v) if isinstance(v, str) else v)
    # جدول كبير: أول limit سطر مبدئياً (الفهارس المختارة كما هي لأن العرض من البداية) مع زر «عرض كل الصفوف»
    win_key = select_key or qv_key or f"t{st.session_state.get('_tbl_seq', 0) + 1}"
    n_show = rows_window(len(df), f"fzall_{win_key}", limit)
    if n_show < len(df):
        df = df.head(n_show)
        if quick_view is not None:
            quick_view = list(quick_view)[:n_show]
    seen = {}
    cols = []
    for c in df.columns:  # أسماء أعمدة مكررة تكسر التنسيق: نميزها بمسافة غير مرئية
        seen[c] = seen.get(c, 0) + 1
        cols.append(c if seen[c] == 1 else f"{c}{chr(0x200f) * (seen[c] - 1)}")
    df = df.copy()
    df.columns = cols
    eye_key = (select_key or qv_key) if quick_view is not None else None
    numeric = set(money_cols) | set(qty_cols) | set(pct_cols)
    for c in df.columns:   # أعمدة الأرقام رقمية فعلاً (الفراغ يظهر فارغاً لا «None»)، والنصوص بلا «None»
        if c in numeric:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        elif df[c].dtype == object or pd.api.types.is_string_dtype(df[c]):
            df[c] = df[c].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else v)
    raw = df
    if reverse and LANG() != "en":   # RTL: أول عمود منطقي يميناً؛ في الإنجليزية يبقى يساراً كترتيبه الطبيعي
        df = df[list(reversed(df.columns))]
    if eye_key:   # العين دائماً أول عمود (بجوار مربع اختيار الصف) مهما كانت الأعمدة المثبتة الأخرى
        df = df.copy()
        df.insert(0, EYE_COL, "👁️")

    def _f(pattern):
        return lambda v: "" if v is None or pd.isna(v) else pattern.format(v)

    fmt = {c: _f("{:,.2f}") for c in money_cols if c in df.columns}
    fmt.update({c: _f("{:,.3f}") for c in qty_cols if c in df.columns})
    fmt.update({c: _f("{:,.1f}%") for c in pct_cols if c in df.columns})
    styler = df.style.format(fmt, na_rep="")
    hl = [c for c in highlight if c in df.columns]
    if hl:   # أعمدة مميزة بالأصفر (مثل Sales Amount و GP)
        styler = styler.set_properties(subset=hl, **{"background-color": "#fef08a", "color": "#111827",
                                                     "font-weight": "bold"})
    config, wrap = {}, False
    text_cols = [c for c in raw.columns if not _is_num_col(raw, c, numeric)]
    main = next((c for c in text_cols if any(h in str(c) for h in NAME_HINTS)), None)
    widths = {}
    for c in df.columns:
        if _is_num_col(df, c, numeric):
            longest = max(len(_cell_text(v, c, set(money_cols), set(qty_cols), set(pct_cols))) for v in df[c].tolist())
            widths[c] = None
        else:
            longest = int(df[c].astype(str).str.len().max() or 0)
            if longest > 30 or (c == main and longest > 16):
                widths[c] = "large"
            elif longest > 20:
                widths[c] = "medium"
            else:
                widths[c] = None
            wrap = wrap or longest > WRAP_AT
        est = {"large": 400, "medium": 200}.get(widths[c]) or (max(longest, len(str(c))) * 8 + 26)
        widths[c] = (col_px[c], col_px[c]) if c in col_px else (widths[c], est)
    # تثبيت عمودي الكود والاسم فقط عندما لا يتسع الجدول للشاشة (حتى يبقيا ظاهرين أثناء التمرير بين الأرقام)
    pin = set()
    if not col_px and main is not None and sum(e for _, e in widths.values()) > 980:
        pin.add(main)
        first = raw.columns[0]
        if first in text_cols and first != main and int(raw[first].astype(str).str.len().max() or 0) <= 14:
            pin.add(first)
    for c in df.columns:
        align = "left" if LANG() == "en" and not _is_num_col(df, c, numeric) else "right"
        if align == "left" and df[c].astype(str).str.contains("[؀-ۿ]", regex=True).any():
            align = None   # نص عربي داخل الواجهة الإنجليزية: المحاذاة اليسرى الصريحة تقص بدايته
        config[c] = st.column_config.Column(width=widths[c][0], alignment=align, pinned=True if c in pin else None)
    if eye_key:
        config[EYE_COL] = st.column_config.TextColumn(EYE_COL, width=48, pinned=True, alignment="center",
                                                      help="معاينة سريعة: انقر العين لعرض كل التفاصيل في نافذة عائمة")
    kwargs = dict(width="stretch", hide_index=True, column_config=config, placeholder="")
    if wrap:
        kwargs["row_height"] = 72   # > 4rem = التفاف النص داخل الخلية (حتى 3 أسطر)
    if height:
        kwargs["height"] = height
    show_cards = (not select_key and not eye_key) if cards is None else cards
    show_cards = show_cards and is_mobile()   # الحاسوب لا يحتاج البطاقات (كانت تُرسل وتُخفى): DOM أخف وتنقل أسرع
    _drop_stale_selection(eye_key or select_key, len(df))
    st.session_state["_tbl_seq"] = st.session_state.get("_tbl_seq", 0) + 1
    box = st.container(key=f"fzt_{'c' if show_cards else 'n'}_{st.session_state['_tbl_seq']}")
    with box:
        if eye_key:
            st.session_state.setdefault("_qv_map", {})[eye_key] = list(quick_view)
            modes = (["multi-row" if multi else "single-row"] if select_key else []) + ["single-cell"]
            event = st.dataframe(styler, key=eye_key, on_select=functools.partial(_qv_on_select, eye_key),
                                 selection_mode=modes, **kwargs)
            rows = list(event.selection.rows) if select_key else None
        elif select_key:
            event = st.dataframe(styler, key=select_key, on_select="rerun",
                                 selection_mode="multi-row" if multi else "single-row", **kwargs)
            rows = list(event.selection.rows)
        else:
            st.dataframe(styler, **kwargs)
            rows = None
        if show_cards:
            st.markdown(_cards_html(raw, set(money_cols), set(qty_cols), set(pct_cols), numeric, set(highlight),
                                    CARD_ROWS_MOBILE),
                        unsafe_allow_html=True)
    if rows is not None:   # فهارس صالحة فقط (0 <= i < عدد الصفوف) — كل من يستخدم rows[sel[0]] آمن
        rows = [i for i in rows if isinstance(i, int) and 0 <= i < len(df)]
    return rows



def _picked(rows, sel):
    """الصف المختار من جدول، أو None لو لا تحديد أو الفهرس خارج حدود rows (تحديد قديم بعد تصفير أو فلترة)."""
    i = sel[0] if sel else None
    return rows[i] if isinstance(i, int) and 0 <= i < len(rows) else None


def _drop_stale_selection(key, n_rows):
    """تحديد صف قديم محفوظ (قبل تصفير البيانات أو فلترة/بحث قلّل الصفوف) قد يشير لصف لم يعد موجوداً:
    يُعاد ضبطه بأمان قبل رسم الجدول (الصفوف/الخلايا الصالحة فقط) بدل إيقاف الصفحة."""
    if not key:
        return
    state = st.session_state.get(key)
    try:
        sel = state["selection"]
        rows = list(sel.get("rows", []) if isinstance(sel, dict) else getattr(sel, "rows", []))
        cells = list(sel.get("cells", []) if isinstance(sel, dict) else getattr(sel, "cells", []))
    except (KeyError, TypeError, AttributeError):
        return
    ok_rows = [i for i in rows if isinstance(i, int) and 0 <= i < n_rows]
    ok_cells = [c for c in cells if c and isinstance(c[0], int) and 0 <= c[0] < n_rows]
    if ok_rows != rows or ok_cells != cells:
        try:
            st.session_state[key] = {"selection": {"rows": ok_rows, "columns": [], "cells": ok_cells}}
        except Exception:  # noqa: BLE001  نسخة لا تسمح بضبط التحديد برمجياً: يكفي تنقية الفهارس بعد الرسم
            pass


def open_once(key, value):
    """يفتح نافذة التفاصيل مرة واحدة لكل اختيار جديد (حتى لا تُعاد فتحها مع كل تحديث للصفحة)."""
    if value is None:
        st.session_state.pop(f"_opened_{key}", None)
        return False
    if st.session_state.get(f"_opened_{key}") == value:
        return False
    st.session_state[f"_opened_{key}"] = value
    return True


def build_file(builder, suffix, *args):
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        builder(path, *args)
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_KEEP_DAYS = 7   # نسخ «فتح مباشر» في مجلد exports للشركة تُحذف تلقائياً بعد أسبوع


def can_open_locally():
    """المتصفح على نفس جهاز الخادم (localhost) في ويندوز: يمكن فتح الملف مباشرة ببرنامجه (Excel / قارئ PDF).
    من جهاز آخر على الشبكة يبقى التنزيل من المتصفح (الفتح هنا كان سيظهر على جهاز الخادم لا جهاز المستخدم)."""
    if ON_STREAMLIT_CLOUD or not hasattr(os, "startfile"):
        return False
    force = os.environ.get("ELHAGRY_OPEN_LOCAL", "").strip()   # 1 = فتح مباشر دائماً، 0 = تنزيل من المتصفح دائماً
    if force in ("0", "1"):
        return force == "1"
    try:
        return st.context.ip_address is None
    except Exception:  # noqa: BLE001
        return False


def export_dir():
    d = os.path.join(F.DATA_DIR, "exports")   # داخل مجلد بيانات الشركة (خارج git)
    os.makedirs(d, exist_ok=True)
    return d


def open_locally(data, filename):
    """يحفظ نسخة باسم فريد (لا تتعارض مع ملف مفتوح في Excel) في مجلد exports ثم يفتحها ببرنامجها الافتراضي."""
    d = export_dir()
    cutoff = time.time() - EXPORT_KEEP_DAYS * 86400
    for f in os.listdir(d):
        p = os.path.join(d, f)
        try:
            if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                os.remove(p)
        except OSError:   # ملف قديم ما زال مفتوحاً: يُحذف لاحقاً
            pass
    stem, ext = os.path.splitext(os.path.basename(filename))
    stem = re.sub(r'[\\/:*?"<>|\s]+', "_", stem).strip("_.") or "export"
    path = os.path.join(d, f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}{ext}")
    with open(path, "wb") as fh:
        fh.write(data)
    if not os.environ.get("ELHAGRY_NO_AUTO_OPEN"):   # الاختبارات لا تفتح برامج
        try:
            os.startfile(path)  # noqa: S606  مسار داخل مجلد exports فقط وباسم منقّى
        except OSError as e:   # لا برنامج مرتبط بنوع الملف (WinError 1155) أو تعذّر تشغيله: زر الحفظ يبقى متاحاً
            F.log_error(e, "open_locally")
            raise F.UserError("الملف جاهز لكن تعذّر فتحه: لا يوجد على هذا الجهاز برنامج مناسب لهذا النوع من الملفات. "
                              "احفظه من زر «حفظ باسم».") from e
    return path


def file_actions(label, key, filename, mime, make_bytes):
    """أزرار الملف الموحدة: «📂 فتح» يفتحه مباشرة في Excel / قارئ PDF على هذا الجهاز بلا الذهاب لمجلد التنزيلات،
    و«💾 حفظ باسم» لحفظه أين يريد المستخدم. من جهاز آخر: تجهيز ثم تنزيل/فتح من المتصفح.
    make_bytes تُستدعى عند الطلب فقط (لا يُبنى PDF مع كل تحديث للصفحة)."""
    store = st.session_state.setdefault("_files", {})
    local = can_open_locally()
    c1, c2 = st.columns([1, 1])
    with c1:
        if st.button(f"📂 فتح {label}" if local else f"⚙️ تجهيز {label}", key=f"prep_{key}", width="stretch",
                     help="يفتح الملف مباشرة في برنامجه (Excel / PDF) على هذا الجهاز" if local else None):
            ok, data = run_safe(make_bytes)
            if ok:
                store[key] = data
                if local:
                    opened, path = run_safe(open_locally, data, filename)
                    if opened:
                        st.toast(f"📂 تم فتح {label}: {os.path.basename(path)}")
    with c2:
        if key in store:
            st.download_button(f"💾 حفظ {label} باسم…" if local else f"⬇️ تنزيل / فتح {label}", store[key],
                               file_name=filename, mime=mime, key=f"dl_{key}", width="stretch",
                               help="يحفظ نسخة في المكان الذي تختاره (حسب إعداد «السؤال عن مكان الحفظ» في المتصفح)")


def download_on_demand(label, key, builder, suffix, mime, filename, *args):
    """ملف يُبنى عند الطلب ثم يُفتح مباشرة أو يُحفظ (انظر file_actions)."""
    file_actions(label, key, filename, mime, lambda: build_file(builder, suffix, *args))


def partners(role):
    col = "is_customer" if role == "customer" else "is_supplier"
    with F.db() as conn:
        return conn.execute(f"SELECT partner_code, name FROM business_partners WHERE {col}=1 AND {F.ACTIVE_PARTNER_SQL} "
                            "ORDER BY name").fetchall()


def items():
    with F.db() as conn:
        return conn.execute("SELECT item_code, item_name FROM inventory ORDER BY item_name").fetchall()


def date_range(key, default_days=None, start=None):
    t = date.today()
    d1 = start or (t - timedelta(days=default_days) if default_days else t.replace(month=1, day=1))
    c1, c2 = st.columns(2)
    # القيمة الافتراضية تُمرر فقط إن لم تكن القيمة مستعادة من مسار العمل (منعاً لتحذير تكرار القيمة)
    ka, kb = f"{key}_from", f"{key}_to"
    with c1:
        a = st.date_input("من تاريخ", key=ka, format="YYYY-MM-DD", **({} if ka in st.session_state else {"value": d1}))
    with c2:
        b = st.date_input("إلى تاريخ", key=kb, format="YYYY-MM-DD", **({} if kb in st.session_state else {"value": t}))
    if a > b:
        st.warning("تاريخ البداية بعد تاريخ النهاية.")
    return a.isoformat(), b.isoformat()


# ============================================================
# تسجيل الدخول والجلسة
# ============================================================
LOGIN_CSS = """<style>
/* شاشة الدخول فقط: مسافة علوية تُظهر العنوان كاملاً أسفل شريط Streamlit العلوي */
.block-container { padding-top:4.75rem !important; }
.fz-login-title { padding-top:.35rem; line-height:1.35; }
/* إخفاء تلميح «Press Enter to submit form» داخل الخانات أثناء الكتابة */
[data-testid="InputInstructions"] { display:none !important; }
@media (max-width: 640px) { .block-container { padding-top:4.25rem !important; } }
</style>"""


def login_page():
    show_flash()
    st.markdown(LOGIN_CSS, unsafe_allow_html=True)
    right, left = st.columns([5, 6], gap="large")
    with right:
        uri = logo_data_uri(420)
        img = f'<img src="{uri}" alt="ELHAGRY"/>' if uri else f'<div class="ar" style="font-size:2.4rem">{F.BRAND_AR}</div>'
        st.markdown(f'<div class="fz-login-panel">{img}<div class="txt"><div class="ar">{F.BRAND_AR}</div>'
                    f'<div class="en">{F.BRAND_EN.upper()}</div></div></div>', unsafe_allow_html=True)
        st.markdown(client_card_html(), unsafe_allow_html=True)
    with left:
        lang_switcher("ui_lang_login")
        st.markdown(f'<div class="fz-login-title">تسجيل الدخول</div>'
                    f'<div class="fz-login-sub">أهلاً بك في {F.BRAND_AR}</div>', unsafe_allow_html=True)
        with st.form("login", clear_on_submit=False):
            # بلا اقتراحات تلقائية من المتصفح: «off» لاسم المستخدم، و«one-time-code» لكلمة المرور حتى لا يعرض
            # مدير كلمات المرور القوائم المحفوظة أو يقترح كلمة جديدة (القيمة المكتوبة تُرسل كما هي).
            username = st.text_input("اسم المستخدم", autocomplete="off")
            password = st.text_input("كلمة المرور", type="password", autocomplete="one-time-code")
            ok = st.form_submit_button("دخول", width="stretch", type="primary")
        with st.expander("🔑 نسيت كلمة المرور؟"):
            st.caption("يُرسل طلب لمدير النظام للمراجعة. كلمة المرور الحالية لا تتغير إلا بعد موافقته.")
            with st.form("forgot_pw", clear_on_submit=True):
                f_user = st.text_input("اسم المستخدم", key="forgot_user")
                f_note = st.text_area("ملاحظة للمدير (اختياري)", max_chars=F.PW_REQ_NOTE_MAX, key="forgot_note")
                sent = st.form_submit_button("إرسال الطلب", width="stretch")
            if sent:
                ok_r, msg = run_safe(F.request_password_reset, f_user, f_note, "web")
                if ok_r:
                    st.success(msg)
        if ok:
            try:
                user = F.authenticate(username, password)
            except F.UserError as e:
                st.error(str(e))
                return
            st.session_state.user = user
            st.session_state.last_seen = time.time()
            st.rerun()


def check_session():
    if not U():
        return False
    now = time.time()
    if now - st.session_state.get("last_seen", now) > SESSION_TIMEOUT_MIN * 60:
        st.session_state.clear()
        flash(f"انتهت الجلسة بعد {SESSION_TIMEOUT_MIN} دقيقة من عدم النشاط. سجّل الدخول مرة أخرى.", "info")
        return False
    st.session_state.last_seen = now
    return True


def header(title):
    u = U()
    st.markdown(f'<div class="fz-header"><div><div class="t">{html.escape(title)}</div>'
                f'<div class="b">{F.BRAND_FULL}</div></div>'
                f'<div class="u">👤 {html.escape(u["full_name"])} • {html.escape(u["username"])}</div></div>',
                unsafe_allow_html=True)
    show_flash()
    chain_resume_bar()


# ============================================================
# لوحة المؤشرات
# ============================================================
BEST_CARDS = [("customer", "🏆", "أفضل عميل", "أعلى صافي مبيعات قبل الضريبة"),
              ("supplier", "🤝", "أفضل مورد", "أعلى مشتريات بضاعة قبل الضريبة"),
              ("item", "⭐", "أفضل صنف", "الأكثر مبيعاً / صرفاً للعملاء")]


def dashboard_bests_cards():
    ok, b = run_cached(F.insights.dashboard_bests)
    if not ok:
        return
    cards = []
    for key, icon, title, sub in BEST_CARDS:
        v = b.get(key)
        if key in ("customer", "supplier") and not can_fin(key):
            v = dict(name=v["name"], value=None, extra=v["extra"], code=v["code"]) if v else None
        name = html.escape(v["name"]) if v else "—"
        val = (f"{v['value']:,.2f} <small>ر.س</small>" if v and v.get("value") is not None else "") if v else ""
        extra = html.escape(f"{v.get('code') or ''} • {v.get('extra') or ''}") if v else "لا توجد بيانات بعد"
        cards.append(f'<div class="fz-best {key}"><div class="ic">{icon}</div><div class="b"><div class="t">{title}</div>'
                     f'<div class="n">{name}</div><div class="v">{val}</div><div class="x">{extra}</div>'
                     f'<div class="s">{sub}</div></div></div>')
    st.markdown(f'<div class="fz-best-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


EXPENSE_CARDS = (("admin", "عمومية وإدارية"), ("selling", "بيعية وتسويقية"), ("other", "مصروفات أخرى"),
                 ("depreciation", "مصروف الإهلاك"), ("finance_costs", "تكاليف تمويل"), ("zakat", "زكاة وضريبة دخل"))


def expense_cards(groups):
    """صف واحد ثابت الترتيب بتصنيف قائمة الدخل IFRS: الإجمالي ثم عمومية وإدارية، بيعية وتسويقية، أخرى، الإهلاك
    (وتكاليف التمويل والزكاة إن وُجدت). الإجمالي = مجموع البطاقات نفسها فلا يختلف عنها."""
    cards = [(label, groups.get(k, 0.0)) for k, label in EXPENSE_CARDS
             if k in ("admin", "selling", "other", "depreciation") or abs(groups.get(k, 0.0)) > 0.005]
    total = round(sum(v for _, v in cards), 2)
    for col, (label, v) in zip(st.columns(len(cards) + 1), [("إجمالي المصروفات (كل المجموعات)", total)] + cards):
        col.metric(label, money(v))


def expense_details_box(d1, d2, key, cards=True):
    ok, res = run_cached(F.insights.expense_details, d1, d2)
    if not ok:
        return
    rows, total = res
    if not rows:
        st.caption("لا توجد مصروفات تشغيلية مسجلة في الفترة.")
        return
    if cards:
        cat = {v: k for k, v in F.insights.OPEX_LABEL.items()}
        alias = {"other_expenses": "other"}
        by = {}
        for r in rows:
            k = alias.get(cat.get(r[2]), cat.get(r[2]))
            by[k] = by.get(k, 0.0) + r[3]
        expense_cards(by)
    table(pd.DataFrame(rows, columns=["الحساب", "اسم الحساب", "المجموعة", "المبلغ (SAR)", "عدد الحركات"]),
          money_cols=["المبلغ (SAR)"], height=min(420, 60 + 35 * len(rows)),
          quick_view=[{"t": "account", "code": r[0], "a": d1, "b": d2} for r in rows], qv_key=f"exp_det_{key}")
    st.caption("من الدفتر العام (سندات صرف، قيود، فواتير خدمات، ودفتر أستاذ HansaWorld بتاريخ كل حركة) — نفس تصنيف قائمة الدخل IFRS. "
               "👁️ يفتح الحركات التفصيلية للحساب. والحركات على الخزائن والبنوك في التقارير ← «حركات السدادات والمقبوضات».")


def stagnant_section():
    """🧊 الأصناف الراكدة: لم يحدث لها صرف/بيع/خروج خلال 30 / 60 / 90 يوماً (أو عدد مخصص)."""
    st.markdown("#### 🧊 الأصناف الراكدة (بلا صرف أو بيع أو خروج)")
    c1, c2 = st.columns([2, 1])
    choice = c1.segmented_control("فترة الركود", ["30", "60", "90", "مخصص"], default="30", required=True,
                                  key="stale_choice", format_func=lambda x: f"{x} يوماً" if x.isdigit() else "عدد مخصص")
    days = int(choice) if choice and choice.isdigit() else int(c2.number_input("عدد الأيام", 1, 3650, 120, key="stale_days"))
    ok, res = run_cached(F.insights.stagnant_out_items, days)
    if not ok:
        return
    rows, value = res
    with F.db() as conn:
        (stock,) = conn.execute("SELECT COALESCE(SUM(quantity*cost_price),0) FROM inventory WHERE quantity>0").fetchone()
    pct = (value / stock * 100) if stock else 0.0
    st.markdown(f'<div class="fz-best-grid stale"><div class="fz-best stale"><div class="ic">🧊</div><div class="b">'
                f'<div class="t">عدد الأصناف الراكدة</div><div class="n">{len(rows):,} صنف</div>'
                f'<div class="x">بلا خروج منذ أكثر من {days} يوماً</div></div></div>'
                f'<div class="fz-best stale"><div class="ic">💰</div><div class="b"><div class="t">قيمة المخزون الراكد</div>'
                f'<div class="v">{value:,.2f} <small>ر.س</small></div><div class="x">{pct:,.1f}% من قيمة المخزون</div></div></div>'
                f'</div>', unsafe_allow_html=True)
    if rows:
        with st.expander(f"📋 تفاصيل الأصناف الراكدة ({len(rows)}) وتاريخ آخر حركة خروج"):
            table(pd.DataFrame(rows, columns=["الكود", "الصنف", "الوحدة", "الرصيد", "متوسط التكلفة", "القيمة (SAR)",
                                              "آخر حركة خروج", "نوع آخر حركة", "أيام بلا خروج"]),
                  money_cols=["متوسط التكلفة", "القيمة (SAR)"], qty_cols=["الرصيد"], height=min(460, 60 + 35 * len(rows)),
                  quick_view=[{"t": "item", "code": r[0]} for r in rows], qv_key=f"stale_{days}")


def dashboard_equations(m):
    """معادلات اللوحة بأرقامها (ر.س) بلغة الواجهة: كل بطاقة تُحسب من البطاقات الأخرى."""
    en = LANG() == "en"
    n = {k: f"{v:,.2f}" for k, v in m.items() if isinstance(v, (int, float))}
    hw = m.get("hw_cogs") or {}
    cogs = []   # تفصيل التكلفة: صافي المشتريات ± المخزون ± فروق الدفتر (بعد تصحيح المردودات)
    if abs(hw.get("cogs", 0.0)) > 0.005:
        adj = hw["ref_adj"] - hw["returns_fix"]
        cogs = [("purchases", "المشتريات", hw["purchases"], ""), ("purchase returns and supplier credit notes",
                "مردودات المشتريات وإشعارات الموردين", hw["credits"], " − ")]
        cogs += [("opening stock", "مخزون أول المدة", hw["opening"], " + ")] if hw["opening"] > 0.005 else []
        cogs += [("closing stock", "المخزون الختامي", hw["closing"], " − "),
                 ("HansaWorld ledger differences", "فروق دفتر HansaWorld", abs(adj), " + " if adj >= 0 else " − ")]
        if abs(m["cogs_lines"]) > 0.005:
            cogs.append(("new invoices at average cost", "فواتير جديدة بالمتوسط المرجح", m["cogs_lines"], " + "))
    if cogs and abs(m.get("cos_exp", 0.0)) > 0.005:
        cogs.append(("expenses on cost-of-sales accounts (41123 …)", "مصروفات على حسابات تكلفة المبيعات (41123 …)",
                     m["cos_exp"], " + "))
    cogs = "".join(f"{sign}{e if en else a} {v:,.2f}" for e, a, v, sign in cogs)
    fix = abs(m.get("returns_fix", 0.0)) > 0.005
    if en:
        lines = [f"Gross profit = net sales {n['sales']} − cost of sales {n['cogs']} = {n['gross']}",
                 f"Operating expenses = selling (43) {n['opex_selling']} + administrative (5) {n['opex_admin']} = {n['expenses']}",
                 f"Net profit = gross profit {n['gross']} + other income {n['other_income']} − operating expenses "
                 f"{n['expenses']} − other expenses {n['opex_other']} − depreciation {n['depreciation']} = {n['profit']}"]
        if cogs:
            lines.insert(0, f"Cost of sales = {cogs} = {n['cogs']}")
        if fix:
            lines.insert(1, f"Purchase returns: supplier credit notes of {n['returns_fix']} that HansaWorld posted to 22380 "
                            f"instead of 41201 reduce the cost; 41201 after correction = {n['cogs_41201']}")
        cash = f"Total cash = cash boxes {n['cash_box']} + banks {n['banks']} = {n['cash_total']}"
        pos = (f"Net position = total cash {n['cash_total']} + receivables {n['recv']} − payables {n['payb']} = "
               f"{n['net_position']} (excludes stock and fixed assets)")
    else:
        lines = [f"مجمل الربح = صافي المبيعات {n['sales']} − تكلفة المبيعات {n['cogs']} = {n['gross']}",
                 f"المصروفات التشغيلية = بيعية (43) {n['opex_selling']} + إدارية (5) {n['opex_admin']} = {n['expenses']}",
                 f"صافي الربح = مجمل الربح {n['gross']} + إيرادات أخرى {n['other_income']} − المصروفات التشغيلية "
                 f"{n['expenses']} − مصروفات أخرى {n['opex_other']} − الإهلاك {n['depreciation']} = {n['profit']}"]
        if cogs:
            lines.insert(0, f"تكلفة المبيعات = {cogs} = {n['cogs']}")
        if fix:
            lines.insert(1, f"مردود المشتريات: إشعارات موردين بمبلغ {n['returns_fix']} سجّلها HansaWorld على 22380 بدل 41201 "
                            f"خُصمت من التكلفة؛ رصيد 41201 بعد التصحيح = {n['cogs_41201']}")
        cash = f"إجمالي النقدية = الصناديق {n['cash_box']} + البنوك {n['banks']} = {n['cash_total']}"
        pos = (f"صافي المركز = إجمالي النقدية {n['cash_total']} + الذمم المدينة {n['recv']} − الذمم الدائنة {n['payb']} = "
               f"{n['net_position']} (لا يشمل المخزون والأصول الثابتة)")
    if not dash_card("sales", "gross", "expenses", "profit"):
        lines = []
    if dash_card("cash"):
        lines.append(cash)
    if dash_card("cash", "receivables", "payables") and can_fin("customer") and can_fin("supplier"):
        lines.append(pos)
    st.caption("  \n".join(lines))


def dashboard_pl_bridge():
    """مطابقة أرقام النظام مع آخر مرجع P&L (للمقارنة فقط) لنفس فترته، مع سبب كل فرق."""
    ok, br = run_cached(F.pl_compare.dashboard_bridge)
    if not ok or not br:
        st.caption("لم يُستورد مرجع P&L للمقارنة بعد.")
        return
    st.caption(f"{br['source']} • {br['period'][0]} → {br['period'][1]} • SAR")
    esc = __import__("html").escape
    head = "".join(f'<th style="text-align:start">{esc(L(h))}</th>' for h in ("البند", "مرجع P&L (SAR)", "قبل التصحيح (SAR)",
                                                                              "بعد التصحيح (SAR)", "الفرق عن المرجع", "السبب"))
    body = "".join(f"<tr><td>{esc(L(r[0]))}</td>" + "".join(f'<td class="v">{v:,.2f}</td>' for v in r[1:5]) +
                   f"<td>{esc(L(r[5]))}</td></tr>" for r in br["rows"])
    st.markdown(f'<div class="fz-fs-wrap"><table class="fz-fs"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>',
                unsafe_allow_html=True)


def dash_card(*cards):
    """كل البطاقات المذكورة مسموحة لهذا المستخدم في لوحة المؤشرات؟"""
    return all(can(f"dashboard.{c}") for c in cards)


def _dash_row(title, cards):
    """قسم في اللوحة: عنوان واحد وبطاقات متساوية. cards = [(مسموح، العنوان، القيمة، شرح)]."""
    cards = [c[1:] for c in cards if c[0]]
    if not cards:
        return
    st.markdown(f"#### {title}")
    for col, (label, v, tip) in zip(st.columns(4), cards):   # عرض ثابت حتى لو أُخفيت بطاقات
        col.metric(label, money(v), help=tip)


def page_dashboard():
    header("🏠 لوحة المؤشرات")
    quick = [(k, t) for k, t in (("import", "🔁 رفع ملفات HansaWorld الثمانية"), ("purchase.discount", "🏷️ خصم لاحق من مورد"),
                                  ("sales.discount", "🏷️ إشعار دائن لعميل"), ("discounts", "📒 سجل الخصومات اللاحقة"))
             if can(k)]
    ok, m = run_cached(F.fetch_dashboard_metrics)
    if not ok:
        return
    n = {k: f"{v:,.2f}" for k, v in m.items() if isinstance(v, (int, float))}
    total_exp = round(m["expenses"] + m["opex_other"] + m["depreciation"], 2)
    profit_all = dash_card("sales", "gross", "expenses", "profit")
    _dash_row("💹 الأرباح (ر.س)", [
        (dash_card("sales"), "صافي المبيعات (قبل الضريبة)", m["sales"], "بعد المرتجعات والإشعارات الدائنة."),
        (dash_card("gross"), "مجمل الربح", m["gross"], "صافي المبيعات − تكلفة المبيعات."),
        (dash_card("expenses"), "إجمالي المصروفات", total_exp, "كل المصروفات في رقم واحد: بيعية وإدارية وأخرى والإهلاك."),
        (dash_card("profit"), "صافي الربح", m["profit"], "نفس رقم قائمة الدخل للفترة نفسها.")])
    if profit_all:
        st.caption(f"{L('صافي الربح')} {n['profit']} = {L('مجمل الربح')} {n['gross']} + {L('إيرادات أخرى')} {n['other_income']} − "
                   f"{L('إجمالي المصروفات')} {total_exp:,.2f}")
        for w in m.get("warnings") or []:
            st.warning(w)
    _dash_row("💧 السيولة والمستحقات (ر.س)", [
        (dash_card("cash"), "الصناديق", m["cash_box"], "النقدية في الصناديق الآن."),
        (dash_card("cash"), "البنوك", m["banks"], "مجموع أرصدة البنوك الآن."),
        (dash_card("receivables") and can_fin("customer"), "لنا عند العملاء", m["recv"], "الذمم المدينة."),
        (dash_card("payables") and can_fin("supplier"), "علينا للموردين", m["payb"], "الذمم الدائنة.")])
    _dash_row("📦 المخزون والمشتريات (ر.س)", [
        (dash_card("stock"), "قيمة المخزون", m["stock"], "الرصيد الحالي × متوسط التكلفة."),
        (dash_card("stock"), "صافي المشتريات", m["purchases"], "بعد المرتجعات وخصومات الموردين، قبل الضريبة.")])
    if dash_card("bests"):
        dashboard_bests_cards()
    if not any(can(k) for k, _ in F.DASH_CARDS):
        st.info("لم تُحدد لك بطاقات في لوحة المؤشرات. راجع مدير النظام.")
    if quick:
        with st.expander("⚡ إجراءات سريعة"):
            for c, (k, t) in zip(st.columns(len(quick)), quick):
                if k.endswith(".discount"):
                    c.button(t, key=f"quick_{k}", width="stretch", on_click=go_discount, args=(k.split(".")[0],))
                else:
                    c.button(t, key=f"quick_{k}", width="stretch", on_click=go_to, args=(k,))
    # التفاصيل داخل مطويات تُحسب عند فتحها فقط
    if dash_card("expenses"):
        box = lazy_expander("💸 تفصيل المصروفات بالحساب", "dash_exp_box")
        if box.open:
            with box:
                # صف واحد بتصنيف قائمة الدخل IFRS: الإجمالي = عمومية + بيعية + أخرى + الإهلاك (نفس بطاقة «إجمالي المصروفات»)
                expense_cards({"admin": m["opex_admin"], "selling": m["opex_selling"],
                               "other": m["opex_other"], "depreciation": m["depreciation"]})
                expense_details_box(F.DASH_FROM, date.today().isoformat(), "dash", cards=False)
    if dash_card("stock"):
        box = lazy_expander("🧊 الأصناف الراكدة", "dash_stale_box")
        if box.open:
            with box:
                stagnant_section()
    if dash_card("charts"):
        box = lazy_expander("📈 الرسوم البيانية", "dash_charts_box")
        if box.open:
            with box:
                dashboard_charts()
    if profit_all or dash_card("cash"):
        box = lazy_expander("🧮 كيف حُسبت الأرقام؟", "dash_eq_box")
        if box.open:
            with box:
                dashboard_equations(m)
    if profit_all:
        box = lazy_expander("⚖️ مطابقة لوحة المؤشرات مع مرجع P&L", "dash_bridge_box")
        if box.open:
            with box:
                dashboard_pl_bridge()
    if all(can(k) for k, _ in F.DASH_CARDS) and can_fin("customer") and can_fin("supplier"):
        box = lazy_expander("ℹ️ مصادر الأرقام ومطابقة قائمة الدخل مع HansaWorld", "dash_src_box")
        for key in (("dash_src", "hw_pl") if box.open else ()):
            with box:
                if key not in F.REPORT_INDEX:
                    continue
                ok_r, rep = run_cached(F.REPORT_INDEX[key][1], {})
                if not ok_r:
                    continue
                st.markdown(f"#### {rep.title}")
                df = pd.DataFrame(rep.rows, columns=[c for c, _ in rep.columns])
                table(df, money_cols=[c for c, k in rep.columns if k == "m"], reverse=False)
                for note in rep.notes:
                    st.caption(note)
    if can("expiry") and dash_card("stock"):
        ok, ex = run_safe(F.fetch_expiry_summary)
        if ok and (ex["expired"] or ex["near"]):
            st.warning(f"⏳ تنبيه الصلاحية: {len(ex['expired'])} دفعة منتهية (قيمة {money(ex['expired_value'])}) "
                       f"و {len(ex['near'])} دفعة تنتهي خلال {ex['alert_days']} يوماً (قيمة {money(ex['near_value'])}).")


def dashboard_charts():
    ok, ch = run_cached(F.fetch_dashboard_charts, 6)
    if not ok:
        return
    keys, sales, purch = ch["flow"]
    c1, c2 = st.columns(2)
    if dash_card("sales"):
        with c1:
            st.markdown("#### المبيعات مقابل المشتريات (آخر 6 أشهر)")
            df = pd.DataFrame({"الشهر": [F.AR_MONTHS[int(k[5:7]) - 1] + " " + k[:4] for k in keys],
                               "المبيعات": sales, "المشتريات": purch}).set_index("الشهر")
            st.bar_chart(df, color=[RED, GOLD], stack=False, alt=L("المبيعات مقابل المشتريات (آخر 6 أشهر)"))
    if dash_card("expenses"):
        with c2:
            st.markdown("#### المصروفات بالبند: تشغيلية وأخرى (السنة الحالية)")
            if ch["exp"]:
                df = pd.DataFrame([(x or "بنود أخرى", v) for x, v in ch["exp"]], columns=["البند", "المبلغ"]).set_index("البند")
                st.bar_chart(df, color=RED_DK, horizontal=True, alt=L("المصروفات بالبند: تشغيلية وأخرى (السنة الحالية)"))
            else:
                st.caption("لا توجد مصروفات مسجلة هذه السنة.")
    if ch["cash"] and dash_card("cash"):
        st.markdown("#### أرصدة الخزينة والبنوك")
        table(pd.DataFrame(ch["cash"], columns=["الحساب", "الرصيد"]), money_cols=["الرصيد"])


# ============================================================
# المبيعات والمشتريات + الخصم اللاحق
# ============================================================
def invoices_table(kind):
    c = F.FLOW[kind]
    sales = kind == "sales"
    d1, d2 = date_range(f"inv_{kind}", default_days=90)
    with F.db() as conn:
        rows = conn.execute(
            f"SELECT h.{c['iid']}, COALESCE(h.invoice_no, h.{c['iid']}), h.{c['idate']}, h.{c['pcode']}, h.{c['pname']}, "
            f"h.subtotal, h.vat_amount, h.total_amount, h.paid_amount, "
            f"COALESCE((SELECT SUM(total_amount) FROM v_invoice_credits d WHERE d.kind=? AND d.invoice_id=h.{c['iid']}),0), "
            f"h.status, COALESCE(h.source_type,'مباشر'), h.created_by FROM {c['inv']} h WHERE h.{c['idate']} BETWEEN ? AND ? "
            f"ORDER BY h.{c['idate']} DESC, h.{c['iid']} DESC", (kind, d1, d2)).fetchall()
    att = F.attachment_counts(kind)
    data = [(r[1], r[2], f"{r[3]} - {r[4]}", r[5], r[6], r[7], r[8], r[9], max(r[7] - r[8] - r[9], 0), r[10], r[11],
             F.created_by_label(r[12]), f"📎 {att[r[0]]}" if att.get(r[0]) else "-") for r in rows]
    cols = ["رقم الفاتورة", "التاريخ", "العميل" if sales else "المورد", "قبل الضريبة", "الضريبة", "الإجمالي", "المسدد",
            "خصومات ومرتجعات", "المتبقي", "الحالة", "المصدر", "أنشأها", "المرفقات"]
    df = pd.DataFrame(data, columns=cols)
    if not can_fin("customer" if sales else "supplier") and not df.empty:
        df = df.drop(columns=["المسدد", "خصومات ومرتجعات", "المتبقي"])
    st.caption("🖱️ اختر أي فاتورة من الجدول لعرض تفاصيلها وبنودها أسفل الجدول مباشرة (والنقر على عنوان العمود يرتّب الجدول).")
    st.caption("👁️ انقر العين بجانب أي فاتورة للمعاينة السريعة (البنود، الأذون والأمر المرتبط، السداد والطباعة).")
    sel = table(df, money_cols=["قبل الضريبة", "الضريبة", "الإجمالي", "المسدد", "خصومات ومرتجعات", "المتبقي"],
                select_key=f"inv_tbl_{kind}", quick_view=[{"t": "invoice", "k": kind, "id": r[0]} for r in rows])
    if rows:
        st.caption(f"عدد الفواتير: {len(rows)}   |   الإجمالي: {money(sum(r[7] for r in rows))} ر.س")
    picked = rows[sel[0]][0] if sel else None
    if open_once(f"inv_{kind}", picked):
        st.session_state[f"inv_inline_{kind}"] = picked
    inline_invoice(kind)


def inline_invoice(kind):
    """تفاصيل الفاتورة المختارة داخل الصفحة نفسها (بدون نوافذ منبثقة): تبقى ظاهرة حتى يغلقها المستخدم."""
    inv_id = st.session_state.get(f"inv_inline_{kind}")
    if not inv_id:
        return
    with st.container(border=True, key=f"inv_inline_box_{kind}"):
        st.button("✖ إغلاق تفاصيل الفاتورة", key=f"inv_inline_x_{kind}", type="tertiary",
                  on_click=set_state, kwargs={f"inv_inline_{kind}": None})
        invoice_body(kind, inv_id)


def invoice_body(kind, inv_id, on_pay=None):
    """تفاصيل الفاتورة (البنود والضريبة والمتبقي) + السداد. on_pay: ماذا يفعل زر «سداد هذه الفاتورة»
    (داخل مساحة العمل يفتح تبويب السداد المجاور، وخارجها ينقل لشاشة الخزينة مع زر رجوع للفاتورة)."""
    c = F.FLOW[kind]
    sales = kind == "sales"
    with F.db() as conn:
        h = conn.execute(f"SELECT COALESCE(invoice_no, {c['iid']}), {c['idate']}, {c['pcode']}, {c['pname']}, subtotal, "
                         f"vat_amount, total_amount, paid_amount, status, COALESCE(notes,''), created_by, created_at "
                         f"FROM {c['inv']} WHERE {c['iid']}=?", (inv_id,)).fetchone()
    if not h:
        st.error("الفاتورة غير موجودة.")
        return
    st.markdown(f"### {'فاتورة ضريبية' if sales else 'فاتورة مشتريات'} {h[0]}")
    st.caption(f"{h[1]}   |   {h[2]} - {h[3]}   |   الحالة: {h[8]}" + (f"   |   {h[9]}" if h[9] else "")
               + f"   |   👤 أنشأها: {F.created_by_label(h[10])}" + (f" ({h[11]})" if h[10] and h[11] else ""))
    m = st.columns(4)
    m[0].metric("قبل الضريبة", money(h[4]))
    m[1].metric("الضريبة 15%", money(h[5]))
    m[2].metric("الإجمالي", money(h[6]))
    fin = can_fin("customer" if sales else "supplier")
    if fin:
        m[3].metric("المسدد", money(h[7]))
    show_invoice_lines(kind, inv_id)
    pre = F.invoice_payment_prefill(kind, inv_id)
    if pre["remaining"] > 0.005:
        if fin:
            st.info(f"المتبقي على الفاتورة بعد المسدد والخصومات والمرتجعات: {money(pre['remaining'])} ر.س")
        if can("cash") and can("cash.receipt" if sales else "cash.payment"):
            st.button(f"💳 سداد هذه الفاتورة ({money(pre['remaining'])} ر.س)", type="primary", width="stretch",
                      key=f"dlg_pay_{kind}_{inv_id}", on_click=on_pay or go_pay_invoice, args=(kind, inv_id))
    elif fin:
        st.success("✅ الفاتورة مسددة بالكامل.")
    b1, b2 = st.columns(2)
    if can(f"{kind}.discount"):
        b1.button("🏷️ تسجيل خصم لاحق / إشعار دائن", type="primary", key=f"dlg_disc_{kind}_{inv_id}",
                  on_click=go_discount, args=(kind, inv_id))
    with b2:
        download_on_demand("PDF", f"inv_{kind}_{inv_id}", F.build_invoice_pdf, ".pdf", "application/pdf",
                           f"invoice_{h[0]}.pdf", kind, inv_id)
    invoice_actions(kind, inv_id, "ws" if on_pay else "pg")
    attachments_box(kind, inv_id, "ws" if on_pay else "pg")


# ============================================================
# ✏️ التعديل المباشر بنفس رقم المستند (حساب المدير الرئيسي فقط) والمرتجعات وإلغاء الإشعارات
# ctx يميز مكان العرض (الصفحة / النافذة) حتى لا تتكرر مفاتيح العناصر
# ============================================================
def is_editor():
    """لا تظهر أدوات التعديل المباشر إلا لحساب المدير الرئيسي، والمحرك يرفضها لغيره أيضاً."""
    u = U()
    return bool(u) and F.is_direct_editor(u)


def _nz(v, default=None):
    """خلية جدول قابل للتعديل: None و NaN و NaT = القيمة الافتراضية."""
    return default if v is None or pd.isna(v) else v


def _iso_cell(v):
    v = _nz(v)
    return None if v is None else pd.Timestamp(v).date().isoformat()


def _done(msg, *keys):
    """رسالة نجاح ثم تحديث الشاشة كاملة (الأرصدة والجداول خلف النافذة أيضاً)."""
    for k in keys:
        st.session_state.pop(k, None)
    flash(msg)
    st.rerun()


def lazy_expander(label, key):
    """مطوية يُحسب محتواها عند فتحها فقط."""
    return st.expander(label, key=key, on_change="rerun")


def grid_editor(df, column_config, **kw):
    """جدول إدخال موحد: أول عمود يميناً في العربية، والخلايا الفارغة بلا كلمة None."""
    order = [c for c in df.columns if column_config.get(c, "") is not None]
    return st.data_editor(df, column_config=column_config, hide_index=True, width="stretch", placeholder="",
                          column_order=order if LANG() == "en" else order[::-1], **kw)


def lines_editor(lines, key, price_label, discount=False, dates=False, fixed_items=False):
    """محرر بنود مستند: يرجع [dict(line_id, code, name, unit, qty, price, discount, production, expiry)]."""
    cat = _items_catalog()
    opts = {f"{c} - {v[0]}": c for c, v in cat.items()}
    for x in lines:
        opts.setdefault(f"{x['code']} - {x['name']}", x["code"])
    labels = {c: t for t, c in opts.items()}
    df = pd.DataFrame([dict(line_id=x["line_id"], item=labels[x["code"]], qty=float(x["qty"]), price=float(x["price"]),
                            discount=float(x.get("discount") or 0.0),
                            production=pd.to_datetime(x.get("production") or None, errors="coerce"),
                            expiry=pd.to_datetime(x.get("expiry") or None, errors="coerce")) for x in lines])
    for c in ("production", "expiry"):
        df[c] = pd.to_datetime(df[c])
    cfg = {"line_id": None,
           "item": st.column_config.SelectboxColumn(L("الصنف"), options=list(opts), required=True, width="large",
                                                    disabled=fixed_items),
           "qty": st.column_config.NumberColumn(L("الكمية"), min_value=0.0, format="%.3f", required=True),
           "price": st.column_config.NumberColumn(L(price_label), min_value=0.0, format="%.4f", required=True),
           "discount": st.column_config.NumberColumn(L("الخصم"), min_value=0.0, format="%.2f") if discount else None,
           "production": st.column_config.DateColumn(L("تاريخ الإنتاج"), format="YYYY-MM-DD") if dates else None,
           "expiry": st.column_config.DateColumn(L("تاريخ الانتهاء"), format="YYYY-MM-DD") if dates else None}
    ed = grid_editor(df, key=key, num_rows="delete" if fixed_items else "dynamic",
                        column_config=cfg, alt=L("بنود المستند"))
    out = []
    for r in ed.to_dict("records"):
        code = opts.get(_nz(r["item"], ""))
        if not code:
            continue
        lid = _nz(r["line_id"])
        src = next((x for x in lines if lid is not None and x["line_id"] == int(lid)), None)
        same = src if src and src["code"] == code else None
        out.append(dict(line_id=int(lid) if lid is not None else None, code=code,
                        name=same["name"] if same else cat[code][0], unit=same["unit"] if same else cat[code][1],
                        qty=float(_nz(r["qty"], 0.0)), price=float(_nz(r["price"], 0.0)),
                        discount=float(_nz(r["discount"], 0.0)), production=_iso_cell(r["production"]),
                        expiry=_iso_cell(r["expiry"])))
    sub = round(sum(round(x["qty"] * x["price"], 2) - x["discount"] for x in out), 2)
    st.caption(f"{L('قبل الضريبة')}: {money(sub)} {L('ر.س')}")
    return out


def _party_picker(kind, cur, key):
    """اختيار الطرف مع إبقاء الطرف الحالي في القائمة حتى لو أُوقف."""
    parts = dict(partners("customer" if kind == "sales" else "supplier"))
    parts.setdefault(cur[0], cur[1])
    codes = list(parts)
    code = st.selectbox("العميل" if kind == "sales" else "المورد", codes, index=codes.index(cur[0]), key=key,
                        format_func=lambda c: f"{c} - {parts[c]}")
    return (code, cur[1] if code == cur[0] else parts[code])


def voucher_edit_form(tid, ctx):
    with F.db() as conn:
        v = conn.execute("SELECT trans_type, trans_date, account_bank, category, party_code, party_name, amount, "
                         "COALESCE(description,''), COALESCE(alloc_type,''), alloc_id FROM cash_transactions WHERE trans_id=?",
                         (tid,)).fetchone()
        banks = F.cash_account_names(conn)
        n_links = conn.execute("SELECT COUNT(*) FROM advance_allocations WHERE trans_id=?", (tid,)).fetchone()[0]
    if not v:
        return
    k = f"{ctx}_ve_{tid}"
    c1, c2, c3 = st.columns(3)
    types = ["قبض", "صرف"]
    t_type = c1.selectbox("نوع السند", types, index=types.index(v[0]) if v[0] in types else 0, key=f"{k}_t")
    banks = banks if v[2] in banks else [v[2], *banks]
    bank = c2.selectbox("الخزينة / البنك", banks, index=banks.index(v[2]), key=f"{k}_b")
    work = date.fromisoformat(F.cash_work_date())
    cur_d = date.fromisoformat(v[1])
    d = c3.date_input("التاريخ", cur_d, key=f"{k}_d", format="YYYY-MM-DD", max_value=max(work, cur_d))
    c1, c2 = st.columns(2)
    cats = list(dict.fromkeys([F.CAT_PARTNER, F.CAT_EXPENSE, F.CAT_ASSET, F.CAT_EMPLOYEE, v[3]]))
    cat = c1.selectbox("التصنيف", cats, index=cats.index(v[3]), key=f"{k}_c")
    parties = dict(_voucher_parties(cat))
    cur = (v[4], v[5])
    if cat == v[3] and _match_party(parties, cur) is None:
        parties = {cur: f"{v[4] or ''} {v[5] or ''}".strip() or "-", **parties}
    plist = list(parties)
    hit = _match_party(parties, cur) if cat == v[3] else None
    party = c2.selectbox("الطرف / الحساب", plist, index=plist.index(hit) if hit in plist else None, key=f"{k}_p_{cat}",
                         format_func=parties.get, placeholder="ابحث بالاسم أو الكود")
    alloc = "keep"
    if cat == F.CAT_PARTNER and party and party[0]:
        invs = _open_invoices("sales" if t_type == "قبض" else "purchase", party[0])
        linked = n_links or v[8]
        choices = ["keep", None, *invs]
        alloc = st.selectbox("ربط السند بالفواتير", choices, key=f"{k}_a_{t_type}_{party[0]}",
                             format_func=lambda o: ("إبقاء الربط الحالي" if linked else "بدون ربط (كما هو)") if o == "keep" else
                             "بدون فاتورة محددة (دفعة على الحساب)" if o is None else invs[o][0])
    c1, c2 = st.columns([1, 2])
    amount = c1.number_input("المبلغ", min_value=0.0, value=float(v[6]), step=100.0, format="%.2f", key=f"{k}_m")
    desc = c2.text_input("البيان", v[7], key=f"{k}_n")
    if st.button("💾 حفظ التعديل بنفس رقم السند", type="primary", key=f"{k}_go", disabled=not party):
        ok, left = run_safe(F.edit_voucher, tid, t_type, d.isoformat(), bank, cat, party, amount, desc, alloc)
        if ok:
            _done(f"تم تعديل السند رقم {tid} وإعادة ترحيل أثره." + (f" تحت الحساب: {money(left)} ر.س" if left > 0.005 else ""))


def journal_edit_form(eid, ctx):
    with F.db() as conn:
        h = conn.execute("SELECT entry_date, COALESCE(description,'') FROM journal_entries WHERE entry_id=?", (eid,)).fetchone()
        rows = conn.execute("SELECT account_code, account_name, debit, credit, COALESCE(memo,'') FROM journal_lines "
                            "WHERE entry_id=? ORDER BY line_id", (eid,)).fetchall()
        accs = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                            "ORDER BY account_code").fetchall()
    k = f"{ctx}_je_{eid}"
    names = dict(accs)
    for r in rows:
        names.setdefault(r[0], r[1])
    opts = {f"{c} - {n}": c for c, n in names.items()}
    c1, c2 = st.columns([1, 2])
    d = c1.date_input("التاريخ", date.fromisoformat(h[0]), key=f"{k}_d", format="YYYY-MM-DD")
    desc = c2.text_input("البيان", h[1], key=f"{k}_n")
    df = pd.DataFrame([dict(acc=f"{r[0]} - {names[r[0]]}", debit=float(r[2] or 0), credit=float(r[3] or 0), memo=r[4])
                       for r in rows])
    ed = grid_editor(df, key=f"{k}_ed", num_rows="dynamic", alt=L("بنود القيد"),
                        column_config={
                            "acc": st.column_config.SelectboxColumn(L("الحساب"), options=list(opts), required=True, width="large"),
                            "debit": st.column_config.NumberColumn(L("مدين"), min_value=0.0, format="%.2f"),
                            "credit": st.column_config.NumberColumn(L("دائن"), min_value=0.0, format="%.2f"),
                            "memo": st.column_config.TextColumn(L("البيان"))})
    lines = []
    for r in ed.to_dict("records"):
        code = opts.get(_nz(r["acc"], ""))
        if code:
            lines.append((code, names[code], round(float(_nz(r["debit"], 0.0)), 2), round(float(_nz(r["credit"], 0.0)), 2),
                          _nz(r["memo"], "")))
    diff = round(sum(x[2] for x in lines) - sum(x[3] for x in lines), 2)
    st.caption(f"{L('إجمالي المدين')}: {money(sum(x[2] for x in lines))}   |   {L('الفرق')}: {money(diff)}")
    if st.button("💾 حفظ التعديل بنفس رقم القيد", type="primary", key=f"{k}_go", disabled=abs(diff) > 0.005):
        ok, _ = run_safe(F.save_journal, d.isoformat(), desc, lines, eid)
        if ok:
            _done(f"تم تعديل القيد رقم {eid} وإعادة ترحيل أثره.", f"{k}_ed")


def invoice_edit_form(kind, inv_id, ctx):
    ok, res = run_safe(F.load_invoice, kind, inv_id)
    if not ok:
        return
    sales, lines = kind == "sales", res[1]
    c = F.FLOW[kind]
    with F.db() as conn:
        ref_col = "''" if sales else "COALESCE(supplier_ref,'')"
        h = conn.execute(f"SELECT {c['idate']}, {c['pcode']}, {c['pname']}, COALESCE(notes,''), {ref_col}, subtotal, vat_amount "
                         f"FROM {c['inv']} WHERE {c['iid']}=?", (inv_id,)).fetchone()
    k = f"{ctx}_ie_{kind}_{inv_id}"
    c1, c2 = st.columns([1, 2])
    d = c1.date_input("تاريخ الفاتورة", date.fromisoformat(h[0]), key=f"{k}_d", format="YYYY-MM-DD")
    with c2:
        party = _party_picker(kind, (h[1], h[2]), f"{k}_p")
    c1, c2 = st.columns(2)
    notes = c1.text_input("ملاحظات", h[3], key=f"{k}_n")
    head = dict(date=d.isoformat(), party=party, notes=notes)
    if not sales:
        head["supplier_ref"] = c2.text_input("رقم فاتورة المورد", h[4], key=f"{k}_r")
    svc = [] if sales or lines else F.service_lines(purchase_id=inv_id)
    if lines:
        new = lines_editor(lines, f"{k}_ed", "السعر" if sales else "التكلفة", discount=sales, dates=not sales)
        call = (F.update_invoice, kind, inv_id, head, new)
    elif svc:
        new = _service_lines_editor(f"{k}_svc", svc)
        call = (F.update_service_invoice, inv_id, head, new)
    else:
        st.caption("فاتورة مستوردة بالإجمالي (بلا بنود أصناف في النظام): تُعدَّل قيمتها وضريبتها.")
        c1, c2 = st.columns(2)
        sub = c1.number_input("قبل الضريبة", min_value=0.0, value=float(h[5]), format="%.2f", key=f"{k}_s")
        vat = c2.number_input("الضريبة", min_value=0.0, value=float(h[6]), format="%.2f", key=f"{k}_v")
        call = (F.edit_invoice_totals, kind, inv_id, head, sub, vat)
    if st.button("💾 حفظ التعديل بنفس رقم الفاتورة", type="primary", key=f"{k}_go"):
        ok, total = run_safe(*call)
        if ok:
            _done(f"تم تعديل الفاتورة {F.invoice_number(kind, inv_id)}. الإجمالي الجديد: {money(total)} ر.س", f"{k}_ed", f"{k}_svc")


def order_edit_form(kind, oid, ctx):
    ok, res = run_safe(F.load_order, kind, oid)
    if not ok:
        return
    h, lines = res
    if not lines:
        st.caption("أمر خدمة: يُعدَّل من فاتورة الخدمة.")
        return
    k = f"{ctx}_oe_{kind}_{oid}"
    c1, c2, c3 = st.columns([1, 1, 2])
    d = c1.date_input("تاريخ الأمر", date.fromisoformat(h["date"]), key=f"{k}_d", format="YYYY-MM-DD")
    exp = c2.date_input("موعد التنفيذ المتوقع", date.fromisoformat(h["expected"]) if h["expected"] else None, key=f"{k}_x",
                        format="YYYY-MM-DD")
    with c3:
        party = _party_picker(kind, h["party"], f"{k}_p")
    c1, c2 = st.columns(2)
    reps = [""] + F.rep_names(include=h["rep"] or None)
    rep = c1.selectbox("المندوب" if kind == "sales" else "المسؤول", reps, index=reps.index(h["rep"]) if h["rep"] in reps else 0,
                       key=f"{k}_rep", format_func=lambda x: x or "—")
    notes = c2.text_input("ملاحظات", h["notes"], key=f"{k}_n")
    new = lines_editor(lines, f"{k}_ed", "السعر" if kind == "sales" else "التكلفة", discount=kind == "sales")
    if st.button("💾 حفظ التعديل بنفس رقم الأمر", type="primary", key=f"{k}_go"):
        ok, _ = run_safe(F.update_order, kind, oid, dict(date=d.isoformat(), expected=exp.isoformat() if exp else None,
                                                         party=party, rep=rep, notes=notes), new)
        if ok:
            _done(f"تم تعديل الأمر رقم {oid}.", f"{k}_ed")


def fulfil_edit_form(kind, fid, ctx):
    ok, res = run_safe(F.load_fulfilment, kind, fid)
    if not ok:
        return
    h, lines = res
    if h["invoice_id"]:
        st.caption("الإذن مفوتر: عدّل الفاتورة ويتعدل الإذن معها.")
        return
    k = f"{ctx}_fe_{kind}_{fid}"
    c1, c2 = st.columns(2)
    d = c1.date_input("التاريخ", date.fromisoformat(h["date"]), key=f"{k}_d", format="YYYY-MM-DD")
    notes = c2.text_input("ملاحظات", h["notes"], key=f"{k}_n")
    new = lines_editor(lines, f"{k}_ed", "السعر" if kind == "sales" else "التكلفة", discount=kind == "sales",
                       dates=kind != "sales", fixed_items=True)
    if st.button("💾 حفظ التعديل بنفس رقم الإذن", type="primary", key=f"{k}_go"):
        ok, _ = run_safe(F.update_fulfilment, kind, fid, d.isoformat(), notes, new)
        if ok:
            _done(f"تم تعديل الإذن رقم {fid} وتحديث المخزن.", f"{k}_ed")


def return_form(kind, inv_id, ctx, return_no=None):
    """مرتجع من فاتورة: كاملة أو جزء أو بند/كمية محددة. return_no: تعديل سند قائم بنفس رقمه."""
    ok, data = run_safe(F.returnable_lines, kind, inv_id, return_no)
    if not ok:
        return
    rows = data["rows"]
    if not rows:
        st.info("لا توجد بنود أصناف مسجلة لهذه الفاتورة، فلا يمكن عمل مرتجع أصناف منها. للتخفيض المالي استخدم إشعار الخصم.")
        return
    if not any(r["remaining"] > 0.0005 for r in rows):
        st.success("تم إرجاع كل أصناف هذه الفاتورة.")
        return
    cur = F.load_return_group(return_no) if return_no else None
    k = f"{ctx}_rt_{kind}_{inv_id}_{return_no or 'new'}"
    state = f"{k}_plan"
    plan, ver = st.session_state.get(state) or ({r[7]: r[3] for r in cur["rows"]} if cur else {}, 0)
    if data["source"]:
        st.caption(f"{L('بنود الفاتورة من')}: {data['source']}")
    with st.container(horizontal=True):
        if st.button("↩️ إرجاع الفاتورة كاملة", key=f"{k}_all"):
            plan, ver = {r["key"]: r["remaining"] for r in rows if r["ok"]}, ver + 1
        if st.button("مسح الكميات", key=f"{k}_none", type="tertiary"):
            plan, ver = {}, ver + 1
    st.session_state[state] = (plan, ver)
    df = pd.DataFrame([dict(key=r["key"], code=r["sku"], name=r["name"], unit=r["unit"], qty=r["qty"], returned=r["returned"],
                            remaining=r["remaining"], value=r["value"], back=float(plan.get(r["key"], 0.0))) for r in rows])
    num = st.column_config.NumberColumn
    ed = grid_editor(df, key=f"{k}_ed_{ver}", alt=L("بنود المرتجع"),
                        disabled=["code", "name", "unit", "qty", "returned", "remaining", "value"],
                        column_config={"key": None, "code": L("الكود"), "name": L("الصنف"), "unit": L("الوحدة"),
                                       "qty": num(L("كمية الفاتورة"), format="%.3f"),
                                       "returned": num(L("سبق إرجاعه"), format="%.3f"),
                                       "remaining": num(L("المتاح للإرجاع"), format="%.3f"),
                                       "value": num(L("قيمته قبل الضريبة"), format="%.2f"),
                                       "back": num(L("الكمية المرتجعة"), min_value=0.0, format="%.3f")})
    picked, sub, vat = {}, 0.0, 0.0
    by = {r["key"]: r for r in rows}
    for r in ed.to_dict("records"):
        q, x = float(_nz(r["back"], 0.0)), by[r["key"]]
        if q > 0:
            picked[r["key"]] = q
            share = min(q / x["remaining"], 1.0) if x["remaining"] > 0 else 0.0
            sub, vat = sub + x["value"] * share, vat + x["vat"] * share
    c1, c2 = st.columns([1, 2])
    d = c1.date_input("تاريخ المرتجع", date.fromisoformat(cur["date"]) if cur else date.today(), key=f"{k}_d",
                      format="YYYY-MM-DD", max_value=date.today())
    notes = c2.text_input("ملاحظات", cur["notes"] if cur else "", key=f"{k}_n")
    st.caption(f"{L('قبل الضريبة')}: {money(sub)}   |   {L('الضريبة')}: {money(vat)}   |   {L('الإجمالي')}: "
               f"{money(sub + vat)} {L('ر.س')}")
    if st.button("💾 حفظ المرتجع وترحيله", type="primary", key=f"{k}_go", disabled=not picked):
        ok, res = run_safe(F.save_invoice_return, kind, inv_id, d.isoformat(), picked, notes, return_no)
        if ok:
            _done(f"تم حفظ المرتجع رقم {res[0]} بإجمالي {money(res[1])} ر.س" +
                  (f" — تحول {money(res[2])} من المسدد إلى دفعة تحت الحساب." if res[2] > 0.005 else ""), state, f"ret_inv_{kind}")


def return_delete_box(return_no, ctx):
    if not can("modify"):
        return
    with st.popover("🗑️ حذف المرتجع"):
        st.caption("يعود المخزون ورصيد الطرف والفاتورة كما كانت قبل المرتجع.")
        if st.button("تأكيد الحذف", type="primary", key=f"{ctx}_rdel_{return_no}"):
            ok, _ = run_safe(F.delete_return_group, return_no)
            if ok:
                _done(f"تم حذف المرتجع رقم {return_no}.")


def discount_cancel_box(did, kind, ctx):
    """إلغاء إشعار خصم مع السبب (المدير أو من مُنح صلاحية الإلغاء صراحة)."""
    if not F.can_cancel_discount(kind, U()):
        st.caption("إلغاء الإشعار متاح للمدير ولمن لديه صلاحية «إلغاء إشعار».")
        return
    with st.popover("🚫 إلغاء الإشعار"):
        st.caption("يُزال أثره من رصيد الطرف وكشف الحساب والفاتورة والضريبة والقيد، ويُحفظ في سجل الإشعارات الملغاة.")
        reason = st.text_input("سبب الإلغاء", key=f"{ctx}_dcr_{did}", placeholder="مثال: مرفوض من المدير")
        if st.button("تأكيد إلغاء الإشعار", type="primary", key=f"{ctx}_dcx_{did}"):
            ok, res = run_safe(F.cancel_post_discount, did, reason)
            if ok:
                _done(f"تم إلغاء الإشعار {'، '.join(str(x) for x in res[0])} بإجمالي {money(res[1])} ر.س", f"disc_mode_{kind}",
                      "dr_pick", f"disc_print_{kind}")


def cancelled_discounts_box(kind, key):
    rows = F.list_cancelled_discounts(kind)
    if rows:
        with st.expander(f"🚫 {L('سجل الإشعارات الملغاة')} ({len(rows)})", key=key):
            table(pd.DataFrame([(r[0], "عميل" if r[1] == "sales" else "مورد", r[2], f"{r[3]} - {r[4]}", r[5] or "-", *r[6:])
                                for r in rows],
                               columns=["رقم الإشعار", "النوع", "التاريخ", "الطرف", "الفاتورة", "الإجمالي", "سبب الإلغاء",
                                        "ألغاه", "وقت الإلغاء"]), money_cols=["الإجمالي"])


def invoice_actions(kind, inv_id, ctx):
    """أسفل تفاصيل الفاتورة: إشعاراتها ومرتجعاتها، مرتجع جديد، والتعديل المباشر."""
    with F.db() as conn:
        discs = conn.execute("SELECT discount_id, discount_no, discount_date, total_amount FROM post_discounts WHERE kind=? AND "
                             "invoice_id=? ORDER BY discount_id", (kind, inv_id)).fetchall()
        rets = {}
        for r in F.invoice_returns(conn, kind, inv_id):
            x = rets.setdefault(r[1], [r[2], 0.0, 0.0])
            x[1], x[2] = x[1] + r[5], x[2] + r[8]
    for did, no, d, total in discs:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"🏷️ {L('إشعار خصم')} **{no}** • {d} • {money(total)} {L('ر.س')}")
            discount_cancel_box(did, kind, ctx)
    for no, (d, q, total) in rets.items():
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"↩️ {L('مرتجع')} **{no}** • {d} • {q:g} • {money(total)} {L('ر.س')}")
            return_delete_box(no, ctx)
        if is_editor():
            box = lazy_expander(f"✏️ {L('تعديل المرتجع')} {no}", f"{ctx}_x_re_{no}")
            if box.open:
                with box:
                    return_form(kind, inv_id, ctx, no)
    svc = kind == "purchase" and bool(F.service_lines(purchase_id=inv_id))
    if can("returns") and not svc:
        box = lazy_expander("↩️ مرتجع من هذه الفاتورة (كاملة / جزء / بند محدد)", f"{ctx}_x_rt_{kind}_{inv_id}")
        if box.open:
            with box:
                return_form(kind, inv_id, ctx)
    if is_editor():
        box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"{ctx}_x_ie_{kind}_{inv_id}")
        if box.open:
            with box:
                invoice_edit_form(kind, inv_id, ctx)


def returns_section(kind):
    """↩️ المرتجعات: اختيار فاتورة ثم بنودها، وسجل المرتجعات."""
    sales, c = kind == "sales", F.FLOW[kind]
    with F.db() as conn:
        svc = "" if sales else "WHERE COALESCE(invoice_kind,'')<>'service' "
        invs = {r[0]: r for r in conn.execute(f"SELECT {c['iid']}, COALESCE(invoice_no, {c['iid']}), {c['idate']}, {c['pcode']}, "
                                              f"{c['pname']}, total_amount FROM {c['inv']} {svc}ORDER BY {c['idate']} DESC, "
                                              f"{c['iid']} DESC")}
        rows = conn.execute("SELECT MIN(return_id), COALESCE(return_no, 'قديم-' || return_id), return_date, party_code, party_name, "
                            "COUNT(*), SUM(quantity), SUM(subtotal), SUM(vat_amount), SUM(total_amount), MAX(invoice_id) "
                            "FROM returns_invoices WHERE return_type=? GROUP BY COALESCE(return_no, 'قديم-' || return_id) "
                            "ORDER BY return_date DESC, MIN(return_id) DESC",
                            (F.SALES_RETURN if sales else F.PURCHASE_RETURN,)).fetchall()
    st.markdown("#### ↩️ مرتجع جديد من فاتورة")
    pick = st.selectbox("الفاتورة", list(invs), index=None, key=f"ret_inv_{kind}",
                        placeholder="ابحث برقم الفاتورة أو اسم الطرف",
                        format_func=lambda i: f"{invs[i][1]} • {invs[i][2]} • {invs[i][3]} {invs[i][4]} • {money(invs[i][5])}")
    if pick:
        return_form(kind, pick, "sec")
    st.markdown("#### 📋 سجل المرتجعات")
    table(pd.DataFrame([(r[1], r[2], f"{r[3]} - {r[4]}", str(invs[r[10]][1]) if r[10] in invs else "-", *r[5:10]) for r in rows],
                       columns=["رقم المرتجع", "التاريخ", "العميل" if sales else "المورد", "الفاتورة", "البنود", "الكمية",
                                "قبل الضريبة", "الضريبة", "الإجمالي"]),
          money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"], qty_cols=["الكمية"],
          quick_view=[{"t": "return", "id": r[0]} for r in rows], qv_key=f"ret_tbl_{kind}")


STMT_PX = {"البيان": 190, "حالة السداد": 150}


def statement_steps(keys):
    """خطوة المعاينة السريعة لكل سطر في كشف الحساب."""
    out = []
    for k in keys:
        t = k[0] if k else None
        out.append({"t": "invoice", "k": t, "id": k[1]} if t in ("sales", "purchase") else
                   {"t": {"cash": "voucher"}.get(t, t), "id": k[1]} if t in ("cash", "discount", "return") else None)
    return out


# أنواع المستند المرفق بالسند (تُحفظ مع المرفق وتظهر في قائمته)
ATTACH_KINDS = ["سند قبض", "سند صرف", "تحويل بنكي", "فاتورة", "مستند داعم آخر"]


DOC_TYPES = [t.lstrip(".") for t in F.ATTACH_EXTS]


def _doc_step(doc_type, doc_id):
    """خطوة المعاينة السريعة لمستند عليه مرفقات."""
    inv, ful = {"purchase": "purchase", "sales": "sales"}, {"receipt": "purchase", "delivery": "sales"}
    if doc_type in inv:
        return {"t": "invoice", "k": inv[doc_type], "id": doc_id}
    if doc_type in ful:
        return {"t": "ful", "k": ful[doc_type], "id": doc_id}
    return {"t": doc_type, "id": doc_id}


def gl_doc_step(doc):
    """خطوة المعاينة لمستند سطر في الدفتر العام («نوع المصدر:رقمه»)، أو None لو بلا مستند."""
    src, _, i = str(doc or "").partition(":")
    t = {"journal": "journal", "voucher": "voucher", "return": "return", "asset": "asset", "sales_invoice": "sales",
         "purchase_invoice": "purchase", "delivery": "delivery", "receipt": "receipt"}.get(src)
    return _doc_step(t, int(i)) if t and i.isdigit() else None


def save_uploads(doc_type, doc_id, files, kind=""):
    """يحفظ الملفات المرفوعة على المستند. يرجع نص الأخطاء (فارغ = كلها حُفظت) دون التأثير على المستند المحفوظ."""
    bad = []
    for f_ in files or []:
        try:
            F.add_attachment(doc_type, doc_id, f_.name, f_.getvalue(), U()["username"], kind)
        except (F.UserError, OSError) as e:
            bad.append(f"{f_.name}: {e}")
    return " | ".join(bad)


def attachment_row(a, ctx, source=""):
    """سطر مرفق واحد: الاسم، التنزيل، والمعاينة (الصورة داخل الصفحة، وغيرها في برنامجه على نفس الجهاز)."""
    key = f"{ctx}_{a['id']}"
    c1, c2, c3 = st.columns([4, 1, 1], vertical_alignment="center")
    c1.caption((f"**{L(a['notes'])}** • " if a["notes"] else "") + (f"{L(source)} • " if source else "")
               + f"{a['name']} • {a['size'] / 1024:,.1f} KB • {a['by'] or '-'} • {a['at']}")
    c2.download_button("⬇️ تنزيل", lambda: F.get_attachment(a["id"])[2], file_name=a["name"],
                       mime=a["mime"] or "application/octet-stream", key=f"att_dl_{key}", width="stretch", on_click="ignore")
    image = a["mime"] in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")
    if image:
        if c3.toggle("👁️ معاينة", key=f"att_pv_{key}"):
            ok, res = run_safe(F.get_attachment, a["id"])
            if ok:
                st.image(res[2], width=640, alt=a["name"])
    elif can_open_locally() and c3.button("📂 فتح", key=f"att_open_{key}", width="stretch",   # المتصفح يحجب PDF داخل الصفحة
                                          help="يفتح الملف مباشرة في برنامجه (Excel / PDF) على هذا الجهاز"):
        ok, res = run_safe(F.get_attachment, a["id"])
        if ok:
            run_safe(open_locally, res[2], a["name"])


def attachments_box(doc_type, doc_id, ctx="pg"):
    """مرفقات المستند والمستندات المرتبطة به (الفاتورة وأذونها وسداداتها، السند وفواتيره، القيد ومصدره) + رفع ملفات.
    ctx يميز مكان العرض (الصفحة / النافذة) حتى لا تتكرر مفاتيح العناصر."""
    st.markdown("#### 📎 المرفقات (المستند الأصلي / المستندات المؤيدة)")
    if doc_type == "return":
        with F.db() as conn:
            doc_id = F.return_attach_id(conn, doc_id)
    docs = F.linked_documents(doc_type, doc_id)
    near = ("receipt", "delivery") if doc_type in ("purchase", "sales") else ()
    files = F.attachments_of([d for d in docs if d == (doc_type, doc_id) or d[0] in near or _step_allowed(_doc_step(*d))])
    ctx = f"{ctx}_{doc_type}_{doc_id}"
    if not files:
        st.caption("لا توجد ملفات مرفقة.")
    for a_ in files:
        own = a_["doc"] == (doc_type, doc_id)
        attachment_row(a_, ctx, "" if own else _step_label(_doc_step(*a_["doc"])))
    kind = st.selectbox("نوع المستند المرفق", ATTACH_KINDS, index=None, key=f"att_kind_{ctx}",
                        placeholder="اختياري") if doc_type == "voucher" else None
    up = st.file_uploader("رفع صورة أو PDF", type=DOC_TYPES, key=f"att_up_{ctx}", accept_multiple_files=True)
    if up and st.button("📤 حفظ المرفقات", key=f"att_save_{ctx}", type="primary"):
        if U():
            F.set_current_user(U()["username"], "web", U())
        bad = save_uploads(doc_type, doc_id, up, kind or "")
        if bad:
            st.error(bad)
        else:
            st.session_state.pop(f"att_up_{ctx}", None)
            st.rerun()


def attachments_archive():
    """البحث عن أي مستند بكوده وعرض ملفاته. بلا كود: كل المستندات التي عليها مرفقات."""
    q = st.text_input("كود القيد أو المستند", key="arc_q", placeholder="قيد-401 / سند-55 / 26000492 / AST-001",
                      help="رقم القيد أو السند أو الفاتورة أو فاتورة المورد أو الإذن أو الإشعار أو المرتجع أو الأصل")
    ok, docs = run_safe(F.find_documents, q)
    if not ok:
        return
    docs = [d for d in docs if _step_allowed(_doc_step(d["type"], d["id"]))]
    if not docs:
        st.info("لا يوجد مستند بهذا الكود." if q.strip() else "لا توجد مستندات عليها مرفقات بعد.")
        return
    st.caption("👁️ العين تفتح المستند. اختر الصف لعرض ملفاته وملفات المستندات المرتبطة به.")
    sel = table(pd.DataFrame([(d["no"], F.ATTACH_DOCS[d["type"]][2], d["date"], d["text"], d["files"] or "-") for d in docs],
                             columns=["الكود", "النوع", "التاريخ", "البيان", "المرفقات"]),
                select_key="arc_tbl", height=min(360, 60 + 35 * len(docs)),
                quick_view=[_doc_step(d["type"], d["id"]) for d in docs])
    d = docs[0] if len(docs) == 1 else _picked(docs, sel)
    if d:
        st.markdown(f"##### {d['no']} — {L(F.ATTACH_DOCS[d['type']][2])}")
        attachments_box(d["type"], d["id"], "arc")

def show_invoice_lines(kind, inv_id):
    with F.db() as conn:
        if kind == "sales":
            rows = conn.execute("SELECT item_code, item_name, quantity, unit, unit_price, COALESCE(discount_amount,0), "
                                "subtotal, vat_amount, total_amount FROM sales_invoice_lines WHERE invoice_id=? "
                                "ORDER BY line_id", (inv_id,)).fetchall()
            cols = ["الكود", "الصنف", "الكمية", "الوحدة", "السعر", "الخصم الخاص", "الخاضع للضريبة", "الضريبة", "الإجمالي"]
        else:
            rows = conn.execute("SELECT item_code, item_name, quantity, unit, unit_cost, subtotal, vat_amount, total_amount, "
                                "COALESCE(production_date,''), COALESCE(expiry_date,'') FROM purchase_invoice_lines "
                                "WHERE purchase_id=? ORDER BY line_id", (inv_id,)).fetchall()
            cols = ["الكود", "الصنف", "الكمية", "الوحدة", "التكلفة", "قبل الضريبة", "الضريبة", "الإجمالي", "الإنتاج", "الانتهاء"]
            if not rows:   # فاتورة خدمة: حسابات المصروفات (لا أصناف ولا مخزن)
                svc = F.service_lines(purchase_id=inv_id)
                if svc:
                    st.caption("🧰 فاتورة خدمة: بنود مصروفات مرحّلة لحساباتها مباشرة (بدون أصناف ولا حركة مخزنية).")
                    table(pd.DataFrame(svc, columns=["حساب المصروف", "اسم الحساب", "البيان", "قبل الضريبة", "الضريبة",
                                                     "الإجمالي"]), money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"])
                    return
    if not rows:   # فاتورة مستوردة بالإجمالي: بنودها من حركات الأصناف / مرجع Sales Report بنفس رقم الفاتورة والطرف
        hw = F.invoice_item_lines(kind, inv_id)
        if hw and hw["rows"]:
            st.caption(f"📦 بنود الفاتورة (ريال سعودي SAR) من: {hw['source']}. عرض فقط — لا يغيّر الفاتورة ولا سدادها.")
            table(pd.DataFrame([(r["sku"], r["name"], r["qty"], r["unit"], r["price"], r["subtotal"], r["vat"], r["total"])
                                for r in hw["rows"]],
                               columns=["الكود", "الصنف", "الكمية", "الوحدة", "السعر", "قبل الضريبة", "الضريبة", "الإجمالي"]),
                  money_cols=["السعر", "قبل الضريبة", "الضريبة", "الإجمالي"], qty_cols=["الكمية"])
            return
    table(pd.DataFrame(rows, columns=cols), money_cols=["السعر", "الخصم الخاص", "الخاضع للضريبة", "الضريبة", "الإجمالي",
                                                         "التكلفة", "قبل الضريبة"], qty_cols=["الكمية"])


def unbilled_section(kind):
    """كل الأذون غير المفوترة (مبيعات + مشتريات) في جدول واحد، الأقدم أولاً، مع بحث وتصفية وإصدار الفاتورة."""
    c1, c2 = st.columns([2, 1])
    q = c1.text_input("🔎 بحث (الطرف / رقم الإذن / رقم الأمر)", key=f"ub_q_{kind}")
    typ = c2.selectbox("النوع", ["الكل", "المبيعات", "المشتريات"], key=f"ub_t_{kind}")
    rows = F.all_unbilled({"المبيعات": "sales", "المشتريات": "purchase"}.get(typ), q)
    df = pd.DataFrame([("مبيعات (تسليم)" if r["kind"] == "sales" else "مشتريات (استلام)", r["id"], r["date"], r["age"],
                        r["order"], f"{r['party_code']} - {r['party']}", r["lines"], r["subtotal"], r["vat"], r["total"])
                       for r in rows],
                      columns=["النوع", "رقم الإذن", "التاريخ", "منذ (يوم)", "رقم الأمر", "الطرف", "البنود", "قبل الضريبة",
                               "الضريبة", "الإجمالي"])
    st.caption(f"عدد الأذون غير المفوترة: {len(rows)}   |   الإجمالي شامل الضريبة: {money(sum(r['total'] for r in rows))} ر.س"
               "   |   الأقدم أولاً حتى لا يُنسى شيء.")
    sel = table(df, money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"], select_key=f"ub_tbl_{kind}", multi=True,
                quick_view=[{"t": "ful", "k": r["kind"], "id": r["id"]} for r in rows])
    picked = [rows[i] for i in sel]
    if picked and (can("sales.invoices") or can("purchase.invoices")):
        kinds = {r["kind"] for r in picked}
        parties = {r["party_code"] for r in picked}
        if len(kinds) > 1 or len(parties) > 1:
            st.warning("الفاتورة الواحدة تكون من نوع واحد ولطرف واحد. عدّل التحديد.")
            return
        k = kinds.pop()
        if not can(f"{k}.invoices"):
            st.warning("ليس لديك صلاحية إصدار هذا النوع من الفواتير.")
            return
        c1, c2, c3 = st.columns(3)
        d = c1.date_input("تاريخ الفاتورة", date.today(), key=f"ub_d_{kind}", format="YYYY-MM-DD")
        notes = c2.text_input("ملاحظات", key=f"ub_n_{kind}")
        ref = c3.text_input("رقم فاتورة المورد", key=f"ub_r_{kind}") if k == "purchase" else ""
        total = sum(r["total"] for r in picked)
        if k == "sales":
            cst = F.credit_status(picked[0]["party_code"], 0.0, "invoice")
            if cst["exceeded"]:
                st.warning("⚠ " + cst["message"].replace("\n", "  \n") + "  \n(الفوترة من أذون التسليم لا تُمنع؛ "
                           "البضاعة خرجت والفاتورة الضريبية إلزامية.)")
        if st.button(f"🧾 إصدار فاتورة {'ضريبية' if k == 'sales' else 'مورد'} من {len(picked)} إذن ({money(total)} ر.س)",
                     type="primary", key=f"ub_go_{kind}"):
            ok, res = run_safe(F.invoice_unbilled_selection, k, [r["id"] for r in picked], d.isoformat(), notes, ref,
                               allow_closed=U()["is_admin"])
            if ok:
                flash(f"تم إصدار الفاتورة رقم {F.invoice_number(k, res[0])} بإجمالي {money(res[1])} ر.س")
                st.rerun()


def discount_section(kind):
    """الخصم اللاحق: إشعار دائن للعميل / إشعار خصم من المورد (نفس منطق واجهة سطح المكتب)."""
    sales = kind == F.DISC_SALES
    role = "customer" if sales else "supplier"
    who = "العميل" if sales else "المورد"
    st.info("إشعار دائن للعميل: خصم أو تسوية بعد إصدار الفاتورة وتسليم البضاعة. يخفض ما على العميل وصافي المبيعات "
            "وضريبة المخرجات، ولا يغير المخزون." if sales else
            "إشعار خصم من المورد بعد دخول البضاعة المخزن: يخفض ما للمورد علينا وضريبة المدخلات. «تخفيض تكلفة المخزون» "
            "يوزع الخصم على أصناف الفاتورة ويخفض متوسط تكلفتها (وما يخص بضاعة سبق بيعها يظهر خصماً مكتسباً)، "
            "و«خصم مباشر» يُسجَّل خصماً مكتسباً بقائمة الدخل.")
    records = F.list_post_discounts(kind)
    can_mod = is_editor()   # تعديل إشعار بنفس رقمه: المدير الرئيسي فقط
    want = st.session_state.pop(f"_disc_edit_{kind}", None)
    if can_mod and any(r[0] == want for r in records):
        st.session_state[f"disc_mode_{kind}"] = want
    labels = {r[0]: f"{r[1]} | {r[3]} | {r[5]} | {money(r[10])}" for r in records}
    edit_id = None
    if can_mod and records:
        edit_id = st.selectbox("الإشعار", [None] + [r[0] for r in records],
                               format_func=lambda v: "➕ إشعار جديد" if v is None else f"✏️ تعديل {labels[v]}",
                               key=f"disc_mode_{kind}")
    rec, rec_lines = (F.load_post_discount(edit_id) if edit_id else (None, []))
    sfx = f"{kind}_{edit_id or 'new'}"

    plist = partners(role)
    if not plist:
        st.warning(f"لا يوجد {who} مسجل.")
        return
    names = dict(plist)
    codes = [c for c, _ in plist]
    idx = codes.index(rec["party_code"]) if rec and rec["party_code"] in codes else None
    c1, c2 = st.columns(2)
    with c1:
        party = st.selectbox(who, codes, index=idx, format_func=lambda c: f"{c} - {names[c]}",
                             placeholder=f"اختر {who}...", key=f"disc_party_{sfx}")
    invs = F.discount_invoice_choices(kind, party) if party else []
    inv_map = {r[0]: r for r in invs}
    with c2:
        inv_opts = [None] + [r[0] for r in invs]
        inv_idx = inv_opts.index(rec["invoice_id"]) if rec and rec["invoice_id"] in inv_opts else 0
        invoice = st.selectbox("الفاتورة المرتبطة (اختياري)", inv_opts, index=inv_idx, key=f"disc_inv_{sfx}",
                               format_func=lambda v: "بدون فاتورة محددة (على الحساب)" if v is None else
                               f"{inv_map[v][1]} ({inv_map[v][2]}) - قبل الضريبة {money(inv_map[v][3])} - "
                               f"خصومات سابقة {money(inv_map[v][5])}")
    c1, c2, c3 = st.columns(3)
    with c1:
        d = st.date_input("التاريخ", date.fromisoformat(rec["discount_date"]) if rec else date.today(),
                          key=f"disc_date_{sfx}", format="YYYY-MM-DD")
    with c2:
        amount = st.number_input("قيمة الخصم (قبل الضريبة)", min_value=0.0, step=10.0, format="%.2f",
                                 value=float(rec["subtotal"]) if rec else 0.0, key=f"disc_amt_{sfx}")
    with c3:
        apply_vat = st.checkbox("تسوية ضريبة القيمة المضافة 15%", value=(rec["vat_amount"] > 0.005) if rec else True,
                                key=f"disc_vat_{sfx}")
    method, item = F.DISC_PL, None
    if not sales:
        c1, c2 = st.columns(2)
        with c1:
            m_opts = [F.DISC_STOCK, F.DISC_PL]
            method = st.radio("طريقة المعالجة", m_opts, index=m_opts.index(rec["method"]) if rec else 0,
                              format_func=lambda v: F.DISC_METHOD_LABEL[v], key=f"disc_method_{sfx}", horizontal=True)
        with c2:
            if method == F.DISC_STOCK:
                if invoice:
                    with F.db() as conn:
                        ilist = conn.execute("SELECT DISTINCT item_code, item_name FROM purchase_invoice_lines "
                                             "WHERE purchase_id=?", (invoice,)).fetchall()
                else:
                    ilist = items()
                inames = dict(ilist)
                i_opts = [None] + [c for c, _ in ilist]
                pre = rec_lines[0][0] if rec and rec["method"] == F.DISC_STOCK and len(rec_lines) == 1 else None
                item_code = st.selectbox("على صنف محدد" + (" (اختياري: الافتراضي توزيع على كل أصناف الفاتورة)" if invoice
                                                            else " (مطلوب بدون فاتورة)"),
                                         i_opts, index=i_opts.index(pre) if pre in i_opts else 0, key=f"disc_item_{sfx}",
                                         format_func=lambda v: "كل أصناف الفاتورة" if v is None else f"{v} - {inames[v]}")
                item = (item_code, inames[item_code]) if item_code else None
    c1, c2 = st.columns(2)
    with c1:
        reason = st.text_input("سبب الخصم", value=rec["reason"] if rec else "", key=f"disc_reason_{sfx}")
    with c2:
        notes = st.text_input("ملاحظات", value=rec["notes"] if rec else "", key=f"disc_notes_{sfx}")

    vat = round(amount * F.VAT_RATE, 2) if apply_vat else 0.0
    if invoice and (inv_map[invoice][4] - inv_map[invoice][3]) <= 0.005:
        vat = 0.0
    total = round(amount + vat, 2)
    if party and can_fin(role):
        ok, stmt = run_safe(F.fetch_partner_statement, party)
        if ok:
            bal = stmt[4]
            if rec and rec["party_code"] == party:
                bal += rec["total_amount"] if kind == F.DISC_PURCHASE else -rec["total_amount"]
            new_bal = bal + total if kind == F.DISC_PURCHASE else bal - total
            side = lambda b: "مدين (عليه)" if b > 0.005 else ("دائن (له)" if b < -0.005 else "")
            st.caption(f"الضريبة: {money(vat)}   |   إجمالي الإشعار: {money(total)} ر.س   |   "
                       f"رصيد {who} الحالي: {money(abs(bal))} {side(bal)}   ←   بعد الإشعار: {money(abs(new_bal))} {side(new_bal)}")
    b1, b2 = st.columns([1, 1])
    with b1:
        if st.button("💾 حفظ الإشعار وترحيله", type="primary", key=f"disc_save_{sfx}", width="stretch"):
            if not party:
                st.error(f"اختر {who}.")
            else:
                ok, res = run_safe(F.save_post_discount, kind, d.isoformat(), (party, names[party]), amount,
                                   apply_vat=apply_vat, invoice_id=invoice, method=method, item=item, reason=reason.strip(),
                                   notes=notes.strip(), discount_id=edit_id, user=U()["username"],
                                   allow_closed=U()["is_admin"])
                if ok:
                    flash(f"تم {'تعديل' if edit_id else 'تسجيل'} الإشعار رقم {res[1]} بإجمالي {money(res[2])} ر.س "
                          f"وترحيل القيد اليومي الآلي.")
                    st.session_state.pop(f"disc_mode_{kind}", None)
                    st.rerun()
    with b2:
        if edit_id:
            discount_cancel_box(edit_id, kind, "ed")
    if rec and rec_lines:
        st.markdown("**توزيع الخصم على الأصناف**")
        table(pd.DataFrame([(c, n, a, ap, a - ap) for c, n, a, ap in rec_lines],
                           columns=["الكود", "الصنف", "الخصم الموزع", "خُفّض من تكلفة المخزون", "خصم مكتسب (بضاعة مباعة)"]),
              money_cols=["الخصم الموزع", "خُفّض من تكلفة المخزون", "خصم مكتسب (بضاعة مباعة)"])

    st.markdown("#### سجل الإشعارات")
    df = pd.DataFrame([(r[1], r[3], f"{r[4]} - {r[5]}", r[6] or "-",
                        ("تخفيض التكلفة" if r[7] == F.DISC_STOCK else "خصم مباشر") if not sales else "إشعار دائن",
                        r[8], r[9], r[10], r[11] if r[7] == F.DISC_STOCK else 0.0, r[12] or "-") for r in records],
                      columns=["رقم الإشعار", "التاريخ", who, "الفاتورة", "المعالجة", "قبل الضريبة", "الضريبة", "الإجمالي",
                               "خُفّض من المخزون", "السبب"])
    if sales and not df.empty:
        df = df.drop(columns=["خُفّض من المخزون"])
    table(df, money_cols=["قبل الضريبة", "الضريبة", "الإجمالي", "خُفّض من المخزون"])
    if records:
        st.caption(f"عدد الإشعارات: {len(records)}   |   الإجمالي شامل الضريبة: {money(sum(r[10] for r in records))} ر.س")
        pr = st.selectbox("🖨️ طباعة أو إلغاء إشعار", [r[0] for r in records], format_func=lambda v: labels[v],
                          key=f"disc_print_{kind}")
        if pr:
            download_on_demand("الإشعار الدائن PDF" if sales else "إشعار خصم المورد PDF", f"dn_{pr}",
                               F.build_post_discount_pdf, ".pdf", "application/pdf", f"credit_note_{pr}.pdf", pr)
            discount_cancel_box(pr, kind, "sec")
    cancelled_discounts_box(kind, f"disc_cancelled_{kind}")


def go_to(page, **state):
    """الانتقال لصفحة أخرى مع ضبط حالة اختيارية. تُستدعى كـ on_click (قبل رسم الصفحة) حتى يُسمح بضبط حالة العناصر."""
    st.session_state["nav"] = page
    for k, v in state.items():
        if v is None:
            st.session_state.pop(k, None)
        else:
            st.session_state[k] = v


def set_state(**state):
    """ضبط حالة بدون تغيير الصفحة (callback)."""
    for k, v in state.items():
        if v is None:
            st.session_state.pop(k, None)
        else:
            st.session_state[k] = v


# ============================================================
# 🗂️ مساحة العمل: تبويبات متجاورة حقيقية (st.tabs) داخل الشاشة الرئيسية — بدون أي نوافذ منبثقة
# التقرير | كشف حساب الطرف | تفاصيل الفاتورة | سند السداد: كلها ظاهرة في نفس الشاشة ويُرسم محتواها في كل تحديث،
# فلا تُحذف حالة أي عنصر (الفلاتر، الطرف، الفاتورة، بيانات السند) عند التنقل بين التبويبات.
# ============================================================
WS_KINDS = ("report", "statement", "invoice", "pay")
WS_HOME = {"reports": "report", "statement": "statement"}

# مفاتيح تبقى محفوظة حتى لو لم تُرسم عناصرها في هذا التحديث (Streamlit يحذف حالة العنصر غير المرسوم افتراضياً)
PERSIST_KEYS = ("rep_group", "rep_key", "rep_from", "rep_to", "rep_grp", "smr_rep", "smr_cust",
                "stmt_party", "stmt_scope", "stmt_from", "stmt_to", "stmt_q", "stmt_hide0",
                "flow_view_sales", "flow_view_purchase",
                "cv_type", "cv_bank", "cv_cat", "cv_party", "cv_inv", "cv_amount", "cv_desc")


def keep_state_alive():
    for k in PERSIST_KEYS:
        if k in st.session_state:
            st.session_state[k] = st.session_state[k]


def _party_name(code):
    with F.db() as conn:
        r = conn.execute("SELECT name FROM business_partners WHERE partner_code=?", (code,)).fetchone()
    return r[0] if r else str(code)


def _ws_available(kind):
    if kind == "report":
        return can("reports")
    if kind == "statement":
        return can("statement")
    if kind == "invoice":
        v = st.session_state.get("inv_view")
        return bool(v) and (can(v[0]) or can("statement") or can("reports"))
    if kind == "pay":
        v = st.session_state.get("cash_pay")
        return bool(v) and can("cash") and can("cash.receipt" if v[0] == "sales" else "cash.payment")
    return False


def _ws_label(kind):
    try:
        if kind == "report":
            k = st.session_state.get("rep_key")
            return "📊 " + (F.REPORT_INDEX[k][0] if k in F.REPORT_INDEX else "التقرير")
        if kind == "statement":
            p = st.session_state.get("stmt_party")
            return "📜 كشف " + (_party_name(p) if p else "الحساب")
        if kind == "invoice":
            k, i = st.session_state["inv_view"]
            return f"🧾 فاتورة {'مبيعات' if k == 'sales' else 'مشتريات'} {F.invoice_number(k, i)}"
        if kind == "pay":
            k, i = st.session_state["cash_pay"]
            return f"💳 سداد {F.invoice_number(k, i)}"
    except Exception:  # noqa: BLE001  (عنوان التبويب لا يكسر الصفحة)
        pass
    return {"report": "📊 التقرير", "statement": "📜 كشف الحساب", "invoice": "🧾 الفاتورة", "pay": "💳 السداد"}[kind]


def ws_open_tab(kind, **state):
    """فتح (أو تحديث) تبويب مجاور في مساحة العمل وتفعيله، مع بقاء كل التبويبات الأخرى كما هي.
    يعمل كـ callback أو داخل الرسم (يتبعه st.rerun)."""
    set_state(**state)
    opened = list(st.session_state.get("ws_open") or [])
    home = WS_HOME.get(st.session_state.get("nav"))
    for k in (home, kind):
        if k and k not in opened:
            opened.append(k)
    st.session_state["ws_open"] = opened
    st.session_state["ws_active"] = kind


def ws_close(kind):
    st.session_state["ws_open"] = [k for k in (st.session_state.get("ws_open") or []) if k != kind]
    st.session_state["ws_active"] = WS_HOME.get(st.session_state.get("nav"))
    if kind == "pay":
        for k in ("cash_pay", "cash_pay_info"):
            st.session_state.pop(k, None)


def ws_close_all():
    for k in ("ws_open", "ws_active", "cash_pay", "cash_pay_info", "inv_view"):
        st.session_state.pop(k, None)


def _ws_on_tab():
    st.session_state["ws_active"] = (st.session_state.get("_ws_labels") or {}).get(st.session_state.get("ws_tab"))


def ws_pay(kind, inv_id):
    """«سداد هذه الفاتورة» داخل مساحة العمل: تجهيز السند كاملاً في الحالة ثم فتح تبويب السداد المجاور."""
    st.session_state["cash_prefill"] = F.invoice_payment_prefill(kind, inv_id)
    ws_open_tab("pay", cash_pay=(kind, inv_id))


def workspace(home):
    """يرسم الصفحة كتبويبات متجاورة: تبويب الصفحة الأساسي + ما فتحه المستخدم بالتعمق (كشف/فاتورة/سداد)."""
    opened = set(st.session_state.get("ws_open") or []) | {home}
    kinds = [k for k in WS_KINDS if k in opened and (k == home or _ws_available(k))]
    if len(kinds) == 1:
        _ws_body(home)
        return
    labels = {k: _ws_label(k) for k in kinds}
    active = st.session_state.get("ws_active")
    if active not in kinds:
        active = home
    st.session_state["ws_active"] = active
    st.session_state["_ws_labels"] = {v: k for k, v in labels.items()}
    st.session_state["ws_tab"] = labels[active]
    with st.container(horizontal=True, key="ws_bar", vertical_alignment="center"):
        st.caption("🗂️ مساحة العمل: كل خطوة في تبويب مستقل — تنقّل بينها بحرية دون فقد أي بيانات.")
        st.button("🧹 إغلاق التبويبات", key="ws_close_all", type="tertiary", on_click=ws_close_all)
    tabs = st.tabs([labels[k] for k in kinds], key="ws_tab", on_change=_ws_on_tab)
    for k, tab in zip(kinds, tabs):
        with tab:
            if k != home:
                st.button("✖ إغلاق هذا التبويب", key=f"ws_x_{k}", type="tertiary", on_click=ws_close, args=(k,))
            _ws_body(k)


def _ws_body(kind):
    if kind == "report":
        reports_body()
    elif kind == "statement":
        statement_body()
    elif kind == "invoice":
        invoice_body(*st.session_state["inv_view"], on_pay=ws_pay)
    elif kind == "pay":
        voucher_form(in_workspace=True)


def go_discount(kind, inv_id=None):
    """فتح «تسجيل خصم لاحق / إشعار دائن» داخل المبيعات/المشتريات مع اختيار الطرف والفاتورة تلقائياً."""
    party = None
    if inv_id:
        c = F.FLOW[kind]
        with F.db() as conn:
            r = conn.execute(f"SELECT {c['pcode']} FROM {c['inv']} WHERE {c['iid']}=?", (inv_id,)).fetchone()
        party = r[0] if r else None
    for k in (f"disc_mode_{kind}", f"disc_party_{kind}_new", f"disc_inv_{kind}_new"):
        st.session_state.pop(k, None)
    go_to(kind, **{f"flow_view_{kind}": "disc", f"disc_party_{kind}_new": party, f"disc_inv_{kind}_new": inv_id})


def page_flow(kind):
    sales = kind == "sales"
    header("🛒 المبيعات" if sales else "📦 المشتريات")
    views = []
    if can(f"{kind}.orders"):
        views.append(("ord", "📝 1) الأوامر"))
    if can(f"{kind}.{'delivery' if sales else 'receipt'}"):
        views.append(("ful", "🚚 2) أذون التسليم" if sales else "📥 2) أذون الاستلام"))
    if can(f"{kind}.invoices"):
        views.append(("review", "✅ 3) مراجعة واعتماد الفاتورة"))
    if can(f"{kind}.invoices") or can(f"{kind}.direct"):
        views.append(("inv", "🧾 الفواتير"))
    if can(f"{kind}.invoices"):
        views.append(("unbilled", "📋 غير المفوتر (مبيعات + مشتريات)"))
    if can(f"{kind}.discount"):
        views.append(("disc", "🏷️ تسجيل خصم لاحق / إشعار دائن"))
    if can("returns"):
        views.append(("ret", "↩️ المرتجعات"))
    if not sales and (can("purchase.invoices") or can("purchase.orders_create")):
        views.append(("svc", "🧰 فواتير الخدمات (مصروفات)"))
    if not views:
        st.warning("لا توجد صلاحيات تفصيلية متاحة لك في هذه الصفحة.")
        return
    labels = dict(views)
    key = f"flow_view_{kind}"
    pending = st.session_state.pop(f"_flow_goto_{kind}", None)
    if pending in labels:
        st.session_state[key] = pending
    if st.session_state.get(key) not in labels:
        st.session_state.pop(key, None)
    view = st.radio("القسم", list(labels), format_func=labels.get, horizontal=True, key=key,
                    label_visibility="collapsed")
    if view == "ord":
        orders_section(kind)
    elif view == "ful":
        fulfil_section(kind)
    elif view == "review":
        invoice_review_section(kind)
    elif view == "inv":
        st.caption("الدورة المستندية إجبارية: أمر ← تسليم/استلام ← فاتورة ضريبية (لا توجد فواتير مباشرة بدون أمر).")
        opened = st.session_state.pop(f"inv_open_{kind}", None)
        if opened:
            st.session_state[f"inv_inline_{kind}"] = opened
        invoices_table(kind)
    elif view == "unbilled":
        unbilled_section(kind)
    elif view == "svc":
        services_section()
    elif view == "ret":
        returns_section(kind)
    else:
        discount_section(kind)


# ---------- 🧰 فواتير الخدمات من الموردين (بدون أصناف ولا مخزن)
def _service_lines_editor(key, existing=()):
    """محرر بنود الخدمة: حساب المصروف (من الدليل) + البيان + القيمة قبل الضريبة + خاضع للضريبة. يرجع (البنود، الإجماليات)."""
    accs = F.service_accounts()
    labels = [f"{c} - {n}" for c, n in accs]
    for c, n, *_ in existing:
        if f"{c} - {n}" not in labels and not any(t.startswith(f"{c} - ") for t in labels):
            labels.append(f"{c} - {n}")
    base = pd.DataFrame([dict(حساب_المصروف=next(t for t in labels if t.startswith(f"{r[0]} - ")), البيان=r[2],
                              القيمة=float(r[3]), ضريبة=r[4] > 0.005) for r in existing]
                        or [dict(حساب_المصروف="", البيان="", القيمة=0.0, ضريبة=True)])
    ed = st.data_editor(base, key=key, num_rows="dynamic", hide_index=True, width="stretch",
                        column_config={
                            "حساب_المصروف": st.column_config.SelectboxColumn(
                                "نوع الخدمة / حساب المصروف", options=labels, required=True, width="large",
                                help="كل حسابات المصروفات في الدليل، وحسابات الأصول الثابتة (12xxx) فيُضاف الأصل لسجل الأصول تلقائياً"),
                            "البيان": st.column_config.TextColumn("البيان", width="medium"),
                            "القيمة": st.column_config.NumberColumn("القيمة قبل الضريبة (SAR)", min_value=0.0, format="%.2f"),
                            "ضريبة": st.column_config.CheckboxColumn("خاضع لضريبة 15%")})
    lines = []
    for r in ed.itertuples():   # الخلايا الفارغة قد تكون None أو NaN
        acc, amt = _nz(r.حساب_المصروف, "").split(" - ")[0].strip(), float(_nz(r.القيمة, 0.0))
        if acc or amt > 0:
            lines.append(dict(account=acc, description=_nz(r.البيان, ""), amount=amt, vat=bool(_nz(r.ضريبة, False))))
    sub = round(sum(l["amount"] for l in lines), 2)
    vat = round(sum(round(l["amount"] * F.VAT_RATE, 2) for l in lines if l["vat"]), 2)
    m = st.columns(3)
    m[0].metric("قبل الضريبة", money(sub))
    m[1].metric("ضريبة المدخلات", money(vat))
    m[2].metric("الإجمالي المستحق للمورد", money(sub + vat))
    return lines


def services_section():
    st.caption("🧰 الخدمة تُرحَّل مباشرة لحساب المصروف المختار (من ح/ المصروف + ضريبة المدخلات إلى ح/ المورد) وتظهر في "
               "المصروفات وقائمة الدخل وكشف حساب المورد والفواتير المفتوحة وقت السداد — بدون أصناف ولا مخزن ولا كارت صنف.")
    sups = dict(partners("supplier"))
    tabs = []
    if can("purchase.invoices"):
        tabs.append(("inv", "🧾 فاتورة خدمة مباشرة"))
    if can("purchase.orders_create"):
        tabs.append(("ord", "📝 أمر توريد «خدمة» (يتخطى الاستلام)"))
    tabs.append(("log", "📋 سجل فواتير الخدمات"))
    parts = dict(zip([k for k, _ in tabs], st.tabs([t for _, t in tabs])))
    if "inv" in parts:
        with parts["inv"]:
            c1, c2, c3 = st.columns([2, 1, 1])
            sup = c1.selectbox("المورد", list(sups), format_func=lambda c: f"{c} - {sups[c]}", index=None,
                               key="svc_sup", placeholder="ابحث بالاسم أو الكود")
            d = c2.date_input("تاريخ الفاتورة", date.today(), key="svc_date", format="YYYY-MM-DD")
            ref = c3.text_input("رقم فاتورة المورد", key="svc_ref")
            lines = _service_lines_editor("svc_lines")
            notes = st.text_input("ملاحظات", key="svc_notes")
            up = st.file_uploader("📎 فاتورة المورد (صورة أو PDF)", type=DOC_TYPES, accept_multiple_files=True, key="svc_files",
                                  help="تُربط بالفاتورة وقيدها المحاسبي وتظهر معهما في كل الشاشات")
            if st.button("💾 حفظ فاتورة الخدمة", type="primary", key="svc_save", disabled=not sup):
                ok, res = run_safe(F.save_service_invoice, d.isoformat(), (sup, sups[sup]), lines, notes, ref)
                if ok:
                    bad = save_uploads("purchase", res[0], up)
                    if bad:
                        flash(bad, "warning")
                    for k in ("svc_lines", "svc_notes", "svc_ref", "svc_files"):
                        st.session_state.pop(k, None)
                    flash(f"تم حفظ فاتورة الخدمة {F.invoice_number('purchase', res[0])} بإجمالي {money(res[1])} ر.س "
                          "وترحيلها للمصروفات وحساب المورد.")
                    chain_open({"t": "invoice", "k": "purchase", "id": res[0]})
                    st.rerun()
    if "ord" in parts:
        with parts["ord"]:
            c1, c2 = st.columns([2, 1])
            sup = c1.selectbox("المورد", list(sups), format_func=lambda c: f"{c} - {sups[c]}", index=None,
                               key="svco_sup", placeholder="ابحث بالاسم أو الكود")
            d = c2.date_input("تاريخ الأمر", date.today(), key="svco_date", format="YYYY-MM-DD")
            lines = _service_lines_editor("svco_lines")
            notes = st.text_input("ملاحظات الأمر", key="svco_notes")
            if st.button("💾 حفظ أمر الخدمة", type="primary", key="svco_save", disabled=not sup):
                ok, oid = run_safe(F.create_service_order, d.isoformat(), (sup, sups[sup]), lines, notes)
                if ok:
                    for k in ("svco_lines", "svco_notes"):
                        st.session_state.pop(k, None)
                    flash(f"تم حفظ أمر الخدمة رقم {oid}. أصدر فاتورته من القائمة أدناه (بدون استلام مخزني).")
                    st.rerun()
            st.markdown("##### أوامر الخدمة المفتوحة ← فاتورة مباشرة")
            orders = F.service_orders()
            if not orders:
                st.caption("لا توجد أوامر خدمة مفتوحة.")
            else:
                opts = {o["order_id"]: f"أمر {o['order_id']} — {o['name']} ({o['date']}) — {money(o['total'])}" for o in orders}
                c1, c2, c3 = st.columns([2, 1, 1])
                oid = c1.selectbox("أمر الخدمة", list(opts), format_func=opts.get, key="svco_pick")
                d2 = c2.date_input("تاريخ الفاتورة", date.today(), key="svco_inv_date", format="YYYY-MM-DD")
                ref2 = c3.text_input("رقم فاتورة المورد", key="svco_ref")
                if oid:
                    table(pd.DataFrame(F.service_lines(order_id=oid), columns=["حساب المصروف", "اسم الحساب", "البيان",
                                                                              "قبل الضريبة", "الضريبة", "الإجمالي"]),
                          money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"], height=180)
                up2 = st.file_uploader("📎 فاتورة المورد (صورة أو PDF)", type=DOC_TYPES, accept_multiple_files=True,
                                       key="svco_files")
                if st.button("🧾 إصدار فاتورة الخدمة من الأمر", type="primary", key="svco_inv", disabled=not oid):
                    ok, res = run_safe(F.save_service_invoice, d2.isoformat(), None, None, "", ref2, oid)
                    if ok:
                        bad = save_uploads("purchase", res[0], up2)
                        if bad:
                            flash(bad, "warning")
                        st.session_state.pop("svco_files", None)
                        flash(f"تم إصدار فاتورة الخدمة {F.invoice_number('purchase', res[0])} من الأمر {oid}.")
                        chain_open({"t": "invoice", "k": "purchase", "id": res[0]})
                        st.rerun()
    with parts["log"]:
        with F.db() as conn:
            rows = conn.execute("SELECT purchase_id, COALESCE(invoice_no, purchase_id), purchase_date, supplier_code || ' - ' || "
                                "supplier_name, COALESCE(order_id,''), subtotal, vat_amount, total_amount, status "
                                "FROM purchase_invoices WHERE invoice_kind='service' ORDER BY purchase_id DESC LIMIT 300").fetchall()
        att = F.attachment_counts("purchase")
        df = pd.DataFrame([tuple(r[1:]) + (f"📎 {att[r[0]]}" if att.get(r[0]) else "-",) for r in rows],
                          columns=["رقم الفاتورة", "التاريخ", "المورد", "من أمر", "قبل الضريبة", "الضريبة", "الإجمالي", "الحالة",
                                   "المرفقات"])
        st.caption("👁️ العين تفتح الفاتورة ومرفقاتها.")
        table(df, money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"], height=360,
              quick_view=[{"t": "invoice", "k": "purchase", "id": r[0]} for r in rows], qv_key="svc_log")


# ============================================================
# المخزون وكارت الصنف
# ============================================================
def stock_count_tab():
    """📋 التسوية الجردية: إدخال الجرد الفعلي (يدوياً أو من ملف) ← معاينة الفروق ← اعتماد الكميات والقيد."""
    if not can("modify"):
        st.info("اعتماد التسوية الجردية يحتاج صلاحية التعديل. يمكنك عرض التسويات السابقة.")
    else:
        _stock_count_entry()
    counts = F.list_stock_counts()
    st.markdown("#### 🗃️ التسويات السابقة")
    if not counts:
        st.caption("لا توجد تسويات جردية بعد.")
        return
    sel = table(pd.DataFrame([(c["no"], c["date"], c["items"], c["diffs"], c["shortage"], c["surplus"], c["entry_id"] or "-",
                               c["user"], c["notes"]) for c in counts],
                             columns=["رقم التسوية", "التاريخ", "أصناف مجرودة", "أصناف بفروق", "عجز جردي", "زيادة جردية",
                                      "القيد", "المستخدم", "ملاحظات"]),
                money_cols=["عجز جردي", "زيادة جردية"], select_key="sc_tbl")
    c = _picked(counts, sel)
    if not c:
        st.caption("اختر تسوية لعرض بنودها.")
        return
    table(pd.DataFrame(F.stock_count_lines(c["id"]), columns=["الكود", "الصنف", "الوحدة", "الرصيد الدفتري", "الكمية الفعلية",
                                                              "الفرق", "التكلفة", "قيمة الفرق"]),
          qty_cols=["الرصيد الدفتري", "الكمية الفعلية", "الفرق"], money_cols=["التكلفة", "قيمة الفرق"])
    with st.container(horizontal=True):
        if c["entry_id"] and can("journal") and st.button("👁️ عرض القيد", key="sc_jv"):
            chain_open({"t": "journal", "id": c["entry_id"]})
        if is_editor():
            with st.popover("🗑️ إلغاء التسوية"):
                st.caption("تعود الكميات للرصيد الدفتري ويُحذف قيد التسوية.")
                if st.button("تأكيد الإلغاء", type="primary", key=f"sc_del_{c['id']}"):
                    ok, _ = run_safe(F.delete_stock_count, c["id"])
                    if ok:
                        _done(f"تم إلغاء التسوية {c['no']}.", "sc_tbl")


def _stock_count_entry():
    st.caption("أدخل الكمية الفعلية للأصناف التي جردتها فقط؛ الخانة الفارغة = لم يُجرد ولا يتغير. اكتب 0 لو الصنف غير موجود فعلياً.")
    c1, c2, c3 = st.columns([1, 1, 2], vertical_alignment="bottom")
    d = c1.date_input("تاريخ الجرد", date.today(), key="sc_date", format="YYYY-MM-DD", max_value=date.today()).isoformat()
    hide0 = c2.toggle("إخفاء الرصيد الصفري", key="sc_hide0", value=True)
    up = c3.file_uploader("رفع قائمة الجرد Excel بعد تعبئتها (اختياري)", type=["xlsx"], key="sc_up")
    book = F.stock_on_date(d)
    with F.db() as conn:
        info = {r[0]: r[1:] for r in conn.execute("SELECT item_code, item_name, COALESCE(unit,''), COALESCE(NULLIF(cost_price,0), "
                                                  "last_purchase_price, 0) FROM inventory ORDER BY item_name, item_code")}
    cur = st.session_state.setdefault("sc_cur", {})
    unknown = []
    if up is not None and st.session_state.get("sc_up_id") != up.file_id:
        ok, vals = run_safe(F.read_stocktake_xlsx, up.getvalue())
        if ok:
            unknown = [c for c in vals if c not in info]
            cur.update({c: v for c, v in vals.items() if c in info})
            st.session_state["sc_up_id"] = up.file_id
            st.session_state["sc_sig"] = None
            st.success(f"{L('أصناف مقروءة من الملف')}: {len(vals) - len(unknown)}")
    if unknown:
        st.warning(f"{L('أكواد غير معرّفة بالمخزن تم تجاهلها')}: {'، '.join(unknown[:20])}")
    # الكميات المدخلة تبقى عند تغيير التاريخ أو الإخفاء أو تغيّر الرصيد: تُبنى القائمة من جديد بها
    sig = (d, hide0, hash(tuple(sorted(book.items()))))
    if st.session_state.get("sc_sig") != sig:
        st.session_state.update(sc_sig=sig, sc_plan=dict(cur), sc_ver=st.session_state.get("sc_ver", 0) + 1)
    plan = st.session_state["sc_plan"]
    codes = [c for c in info if not hide0 or abs(book.get(c, 0)) >= 0.0005 or c in plan]
    if not codes:
        st.caption("لا توجد أصناف.")
        return
    df = pd.DataFrame([dict(code=c, name=info[c][0], unit=info[c][1], book=book.get(c, 0.0), actual=plan.get(c)) for c in codes])
    df["actual"] = pd.to_numeric(df["actual"])
    num = st.column_config.NumberColumn
    ed = grid_editor(df, key=f"sc_ed_{st.session_state['sc_ver']}", height=420,
                        disabled=["code", "name", "unit", "book"], alt=L("التسوية الجردية"),
                        column_config={"code": L("الكود"), "name": st.column_config.TextColumn(L("الصنف"), width="large"),
                                       "unit": L("الوحدة"), "book": num(L("الرصيد الدفتري"), format="%.3f"),
                                       "actual": num(L("الكمية الفعلية"), min_value=0.0, format="%.3f")})
    shown = set(codes)
    cur = {c: v for c, v in cur.items() if c not in shown}
    cur.update({r["code"]: round(float(r["actual"]), 3) for r in ed.to_dict("records") if _nz(r["actual"]) is not None})
    st.session_state["sc_cur"] = cur
    if not cur:
        return
    diffs = [(c, info[c][0], book.get(c, 0.0), v, round(v - book.get(c, 0.0), 3)) for c, v in cur.items()]
    diffs = [x for x in diffs if abs(x[4]) > 0.0005]
    costs = {}
    for c, name, _b, _v, diff in diffs:
        if diff > 0 and not info[c][2]:
            costs[c] = st.number_input(f"{L('تكلفة الوحدة')}: {c} - {name}", min_value=0.0, format="%.4f", key=f"sc_cost_{c}")
    rows = [(c, n, b, v, x, round(x * (info[c][2] or costs.get(c) or 0.0), 2)) for c, n, b, v, x in diffs]
    m = st.columns(4)
    m[0].metric("أصناف مجرودة", len(cur))
    m[1].metric("أصناف بفروق", len(rows))
    m[2].metric("عجز جردي", money(-sum(r[5] for r in rows if r[5] < 0)))
    m[3].metric("زيادة جردية", money(sum(r[5] for r in rows if r[5] > 0)))
    if rows:
        table(pd.DataFrame(rows, columns=["الكود", "الصنف", "الرصيد الدفتري", "الكمية الفعلية", "الفرق", "قيمة الفرق"]),
              qty_cols=["الرصيد الدفتري", "الكمية الفعلية", "الفرق"], money_cols=["قيمة الفرق"])
    st.caption("العجز: من ح/ عجز او زيادة المخزون إلى ح/ المخزون. الزيادة: بالعكس. الحسابان يُضبطان من الإعدادات ← حسابات الدفتر العام.")
    notes = st.text_input("ملاحظات", key="sc_notes")
    c1, c2 = st.columns(2)
    sure = c1.checkbox("راجعت الفروق وأعتمد التسوية", key="sc_sure")
    if c1.button("✅ اعتماد التسوية وترحيل القيد", type="primary", key="sc_go", disabled=not sure):
        ok, res = run_safe(F.save_stock_count, d, cur, notes, costs)
        if ok:
            _done(f"تم اعتماد التسوية {res['no']}: عجز {money(res['shortage'])} وزيادة {money(res['surplus'])} ر.س",
                  "sc_cur", "sc_sig", "sc_sure", "sc_notes")
    if c2.button("مسح المدخلات", key="sc_clear", type="tertiary"):
        st.session_state.update(sc_cur={}, sc_sig=None)
        st.rerun()


def page_inventory():
    header("🏭 المخزون وكارت الصنف")
    t1, t2, t3 = st.tabs(["📦 أرصدة الأصناف", "🗂️ كارت الصنف", "📋 التسوية الجردية"])
    with t1:
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        q = c1.text_input("بحث بالكود أو الاسم أو الباركود", key="inv_q")
        hide0 = c2.toggle("إخفاء الرصيد الصفري", key="inv_hide0")
        with F.db() as conn:
            rows = conn.execute("SELECT item_code, item_name, unit, quantity, cost_price, quantity*cost_price, "
                                "COALESCE(selling_price,0), COALESCE(barcode,''), COALESCE(legacy_code,'') "
                                "FROM inventory ORDER BY item_name").fetchall()
        if q:
            nq = F.search_norm(q)
            rows = [r for r in rows if nq in F.search_norm(f"{r[0]} {r[1]} {r[7]} {r[8]}")]
        if hide0:
            rows = [r for r in rows if abs(r[3] or 0) >= 0.0005]
        df = pd.DataFrame([r[:7] for r in rows], columns=["الكود", "الصنف", "الوحدة", "الرصيد", "متوسط التكلفة", "القيمة",
                                                          "سعر البيع"])
        st.caption("👁️ انقر العين (أو اختر الصف) لفتح كارت الصنف ورصيده وحركاته في نافذة عائمة.")
        sel = table(df, money_cols=["متوسط التكلفة", "القيمة", "سعر البيع"], qty_cols=["الرصيد"], height=480,
                    select_key="inv_tbl", quick_view=[{"t": "item", "code": r[0]} for r in rows])
        st.caption(f"عدد الأصناف: {len(rows)}   |   قيمة المخزون: {money(sum(r[5] or 0 for r in rows))} ر.س")
        if rows:
            day = date.today().isoformat()
            download_on_demand("قائمة الجرد Excel", f"stk_xlsx_{day}_{hide0}_{q}", F.build_stocktake_xlsx, ".xlsx", XLSX_MIME,
                               f"stocktake_{day}.xlsx", hide0, day, [r[0] for r in rows])
            st.caption("نفس الأصناف المعروضة أعلاه، جاهزة للطباعة A4 بخانة «الكمية الفعلية»؛ املأها ثم ارفعها في تبويب التسوية الجردية.")
        code = rows[sel[0]][0] if sel else None
        if open_once("item", code):
            chain_open({"t": "item", "code": code})
        elif code and st.button("🔎 عرض تفاصيل الصنف المحدد", key="item_reopen"):
            chain_open({"t": "item", "code": code})
    with t3:
        stock_count_tab()
    with t2:
        ilist = items()
        names = dict(ilist)
        code = st.selectbox("الصنف", [c for c, _ in ilist], index=None, placeholder="اختر الصنف...",
                            format_func=lambda c: f"{c} - {names[c]}", key="card_item")
        d1, d2 = date_range("card", start=date(date.today().year, 1, 1))
        if code:
            ok, res = run_safe(F.fetch_item_card, code, d1, d2)
            if ok:
                rows, final = res
                df = pd.DataFrame(rows, columns=["التاريخ", "الحركة", "الطرف", "الكمية", "الرصيد", "التكلفة", "القيمة بالتكلفة", "المرجع / ملاحظات"])
                table(df, height=420)
                final_text = f"الرصيد في نهاية الفترة: {final:,.3f}"
                st.success(final_text)
                download_on_demand("كارت الصنف PDF", f"card_{code}_{d1}_{d2}", F.build_item_card_pdf, ".pdf",
                                   "application/pdf", f"item_card_{code}.pdf", code, names[code], rows, final_text)


# ============================================================
# كشوف الحساب
# ============================================================
def xlsx_bytes(df, sheet="Sheet1"):
    buf = io.BytesIO()
    df.to_excel(buf, index=False, sheet_name=sheet[:31])
    return buf.getvalue()


def page_statement():
    header("📜 كشف الحساب الموحد")
    workspace("statement")


def statement_body():
    cust_ok, supp_ok = can_fin("customer"), can_fin("supplier")
    with F.db() as conn:
        rows = conn.execute("SELECT partner_code, name, is_customer, is_supplier FROM business_partners "
                            f"WHERE {F.ACTIVE_PARTNER_SQL} ORDER BY name").fetchall()
    allowed = [(c, n) for c, n, ic, is_ in rows if (ic and cust_ok) or (is_ and supp_ok)]
    if not allowed:
        st.warning("لا توجد صلاحية لعرض البيانات المالية للعملاء أو الموردين.")
        return
    scopes = [k for k in ("both", "customer", "supplier")
              if (k == "both" and cust_ok and supp_ok) or (k == "customer" and cust_ok) or (k == "supplier" and supp_ok)]
    if st.session_state.get("stmt_scope") not in scopes:
        st.session_state["stmt_scope"] = scopes[0]
    names = dict(allowed)
    if st.session_state.get("stmt_party") not in names:
        st.session_state.pop("stmt_party", None)
    c1, c2 = st.columns([2, 1])
    code = c1.selectbox("العميل / المورد (اختياري)", list(names), index=None,
                        placeholder="بدون اختيار ← ملخص أرصدة الفئة (سطر لكل طرف)",
                        format_func=lambda c: f"{c} - {names[c]}", key="stmt_party")
    scope = c2.selectbox("الفئة", scopes, format_func=F.SUMMARY_SCOPES.get, key="stmt_scope")
    c1, c2, c3 = st.columns([1, 1, 1])
    d_from = c1.date_input("من تاريخ", value=None, key="stmt_from", format="YYYY-MM-DD")
    d_to = c2.date_input("إلى تاريخ", value=None, key="stmt_to", format="YYYY-MM-DD")
    c3.caption("اترك التاريخين فارغين لعرض الرصيد اللحظي التراكمي من بداية العمل حتى الآن.")
    d_from = d_from.isoformat() if d_from else None
    d_to = d_to.isoformat() if d_to else None
    if d_from and d_to and d_from > d_to:
        st.error("تاريخ البداية بعد تاريخ النهاية.")
        return
    st.caption("📅 " + F.period_label(d_from, d_to))

    if not code:  # ------------------------------ العرض الإجمالي
        c1, c2 = st.columns([2, 1])
        q = c1.text_input("بحث في الملخص (الاسم / الكود / الهاتف)", key="stmt_q")
        hide_zero = c2.checkbox("إخفاء الأرصدة الصفرية", key="stmt_hide0")
        ok, res = run_safe(F.partners_balance_summary, scope, d_from, d_to, q, hide_zero)
        if not ok:
            return
        t = res["totals"]
        m = st.columns(4)
        m[0].metric("عدد الأطراف", len(res["rows"]))
        m[1].metric("مدين (لنا)", money(t["receivable"]))
        m[2].metric("دائن (علينا)", money(t["payable"]))
        m[3].metric("الصافي", money(abs(t["net"])), "مدين" if t["net"] > 0.005 else ("دائن" if t["net"] < -0.005 else "متوازن"),
                    delta_color="off")
        df = pd.DataFrame(F.summary_table_rows(res, bool(d_from)), columns=F.SUMMARY_HEADERS)
        if not d_from:
            df = df.drop(columns=["رصيد سابق"])
        sel = table(df, height=460, select_key="stmt_sum_tbl")
        if sel:
            r = res["rows"][sel[0]]
            st.button(f"📜 عرض كشف «{r['name']}» التفصيلي", type="primary", key="stmt_open_row",
                      on_click=set_state, kwargs={"stmt_party": r["code"], "stmt_sum_tbl": None})
        else:
            st.caption("💡 اختر سطراً لعرض الكشف التفصيلي للطرف.")
        c1, c2 = st.columns(2)
        with c1:
            download_on_demand("ملخص الأرصدة PDF", f"stmt_sum_{scope}_{d_from}_{d_to}_{q}_{hide_zero}",
                               F.build_balances_summary_pdf, ".pdf", "application/pdf", f"balances_{scope}.pdf",
                               scope, d_from, d_to, q, hide_zero)
        with c2:
            file_actions("Excel", f"stmt_sum_xlsx_{scope}_{d_from}_{d_to}_{q}_{hide_zero}", f"balances_{scope}.xlsx",
                         XLSX_MIME, lambda: xlsx_bytes(df, "ملخص الأرصدة"))
        return

    # ------------------------------ الكشف التفصيلي لطرف محدد
    parties = F.statement_parties(code)
    if len(parties) > 1:
        st.info("🔗 كيان مزدوج مرتبط تلقائياً (بالاسم أو الرقم الضريبي) لإجراء المقاصة: " +
                "  +  ".join(f"{c} {n} ({r})" for c, n, r in parties))
    ok, res = run_safe(F.fetch_partner_statement, code, True, scope, True, d_from, d_to)
    if not ok:
        return
    info, srows, td, tc, bal, skeys = res
    c1, c2, c3 = st.columns(3)
    c1.metric("إجمالي المدين", f"{td:,.2f}")
    c2.metric("إجمالي الدائن", f"{tc:,.2f}")
    side = "مدين (عليه)" if bal > 0.005 else ("دائن (له)" if bal < -0.005 else "متوازن")
    c3.metric("الرصيد" + (" الصافي" if scope == "both" and len(parties) > 1 else ""), f"{abs(bal):,.2f}", side,
              delta_color="off")
    st.caption(f"الهاتف: {info[1] or '-'}   |   السجل التجاري: {info[2] or '-'}   |   الرقم الضريبي: {info[3] or '-'}")
    status = F.statement_statuses(skeys)
    df = pd.DataFrame([r + (x,) for r, x in zip(srows, status)],
                      columns=["المرجع", "التاريخ", "النوع", "البيان", "مدين", "دائن", "الرصيد", "حالة السداد"])
    st.caption("حالة السداد: مسددة بالكامل • مسدد جزئي • مفتوحة • دفعة مقدمة / تحت الحساب (غير مربوطة بفاتورة). 👁️ العين تفتح "
               "الفاتورة أو السند أو الإشعار، ومنها المرتجع والإلغاء.")
    st.caption("🖱️ اضغط على أي فاتورة في الكشف لفتح تفاصيلها (الأصناف والكميات والضريبة) في تبويب مجاور "
               "وسدادها مباشرة، مع بقاء هذا الكشف مفتوحاً في تبويبه.")
    sel = table(df, height=460, select_key=f"stmt_det_{code}", cards=True, quick_view=statement_steps(skeys), col_px=STMT_PX)
    inv_rows = [i for i, k in enumerate(skeys) if k and k[0] in ("sales", "purchase")]
    pick = sel[0] if sel else None
    if open_once(f"stmt_det_{code}", pick) and pick is not None and skeys[pick] and skeys[pick][0] in ("sales", "purchase"):
        ws_open_tab("invoice", inv_view=tuple(skeys[pick][:2]))
        st.rerun()
    if inv_rows:
        c1, c2 = st.columns([3, 1])
        k_pick = c1.selectbox("فتح فاتورة من الكشف", inv_rows, index=None, key=f"stmt_inv_pick_{code}",
                              format_func=lambda i: f"{srows[i][2]} {srows[i][0]} ({srows[i][1]}) — {srows[i][4]} / {srows[i][5]}",
                              placeholder="اختر فاتورة لعرض تفاصيلها وسدادها", label_visibility="collapsed")
        if c2.button("عرض ↗", key=f"stmt_inv_go_{code}", disabled=k_pick is None, width="stretch"):
            ws_open_tab("invoice", inv_view=tuple(skeys[k_pick][:2]))
            st.rerun()
    c1, c2 = st.columns(2)
    with c1:
        download_on_demand("كشف الحساب PDF", f"stmt_{code}_{scope}_{d_from}_{d_to}", F.build_statement_pdf, ".pdf",
                           "application/pdf", f"statement_{code}.pdf", code, scope, d_from, d_to)
    with c2:
        file_actions("Excel", f"stmt_xlsx_{code}_{scope}_{d_from}_{d_to}", f"statement_{code}.xlsx", XLSX_MIME,
                     lambda: xlsx_bytes(df, "كشف حساب"))
    st.button("↩️ العودة لملخص الأرصدة", key="stmt_back", on_click=set_state, kwargs={"stmt_party": None})


# ============================================================
# سجل المناديب
# ============================================================
def page_reps():
    header("🧑‍💼 سجل المناديب")
    st.caption("المناديب النشطون يظهرون كقائمة منسدلة في بطاقات العملاء والموردين وفي بيانات الشركة (المندوب الافتراضي).")
    q = st.text_input("بحث (الاسم / الهاتف / المنطقة / الكود)", key="reps_q")
    rows = F.list_reps(q=q)
    df = pd.DataFrame([(r[1], r[2], r[3] or "-", r[4] or "-", r[6] or "-", r[7] or "-", r[9], r[12], r[8] or "-",
                        "نشط" if r[10] else "موقوف") for r in rows],
                      columns=["الكود", "اسم المندوب", "الهاتف", "البريد", "المنطقة / خط السير", "المسمى", "العمولة %",
                               "عدد العملاء/الموردين", "تاريخ التعيين", "الحالة"])
    sel = table(df, height=320, select_key="reps_tbl")
    rec = _picked(rows, sel)
    st.markdown(f"#### {'✏️ تعديل المندوب ' + rec[1] if rec else '➕ مندوب جديد (الكود يُعطى تلقائياً)'}")
    with st.form(f"rep_form_{rec[0] if rec else 'new'}"):
        c1, c2, c3 = st.columns(3)
        name = c1.text_input("اسم المندوب *", rec[2] if rec else "")
        phone = c2.text_input("رقم الهاتف", rec[3] if rec else "")
        email = c3.text_input("البريد الإلكتروني", rec[4] if rec else "")
        c1, c2, c3 = st.columns(3)
        nid = c1.text_input("رقم الهوية / الإقامة", rec[5] if rec else "")
        region = c2.text_input("المنطقة / خط السير", rec[6] if rec else "")
        job = c3.text_input("المسمى الوظيفي", rec[7] if rec else "مندوب مبيعات")
        c1, c2, c3 = st.columns(3)
        hire = c1.date_input("تاريخ التعيين", date.fromisoformat(rec[8]) if rec and rec[8] else None, format="YYYY-MM-DD")
        comm = c2.number_input("نسبة العمولة %", 0.0, 100.0, float(rec[9]) if rec else 0.0, step=0.5)
        active = c3.checkbox("نشط (يظهر في القوائم)", bool(rec[10]) if rec else True)
        notes = st.text_input("ملاحظات", rec[11] if rec else "")
        if rec:
            st.caption("تغيير الاسم ينتقل تلقائياً لكل الفواتير والأوامر وبطاقات الأطراف وسجل الفترات المرتبطة بالمندوب.")
        if st.form_submit_button("💾 حفظ", type="primary"):
            data = dict(name=name, phone=phone, email=email, national_id=nid, region=region, job_title=job,
                        hire_date=hire.isoformat() if hire else "", commission_pct=comm, active=active, notes=notes)
            ok, _ = run_safe(F.save_rep, rec[0] if rec else None, data, U()["username"])
            if ok:
                flash("تم حفظ بيانات المندوب.")
                st.session_state.pop("reps_tbl", None)
                st.rerun()
    if rec:
        c1, c2 = st.columns(2)
        if c1.button("🗑️ حذف / إيقاف المندوب", key=f"rep_del_{rec[0]}"):
            ok, res = run_safe(F.delete_rep, rec[0])
            if ok:
                flash("تم حذف المندوب." if res == "deleted" else
                      "المندوب مرتبط بمستندات سابقة، لذلك تم إيقافه بدلاً من حذفه.", "success" if res == "deleted" else "info")
                st.session_state.pop("reps_tbl", None)
                st.rerun()
        with F.db() as conn:
            ps = conn.execute("SELECT partner_code, name, is_customer, is_supplier, COALESCE(phone,'') FROM business_partners "
                              "WHERE rep_name=? ORDER BY name", (rec[2],)).fetchall()
        with c2.expander(f"👥 العملاء والموردون المسندون ({len(ps)})"):
            table(pd.DataFrame([(c, n, " و".join(x for x, f_ in (("عميل", ic), ("مورد", is_)) if f_) or "-", ph or "-")
                                for c, n, ic, is_, ph in ps], columns=["الكود", "الاسم", "الصفة", "الهاتف"]))


# ============================================================
# قائمة الدخل
# ============================================================
_INCOME_LINE = re.compile(r"^\s*(.*?)\s+(-?[\d,]+\.\d{2}) ر\.س\s*$")


def page_income():
    header("📈 قائمة الدخل وإقرار الضريبة")
    d1, d2 = date_range("income", start=date(date.today().year, 1, 1))
    ok, text = run_safe(F.build_income_report, d1, d2)
    if not ok:
        return
    _esc = __import__("html").escape  # أسماء الحسابات يكتبها المستخدم: تُهرَّب قبل عرضها كـ HTML
    html = ['<div class="fz-scroll"><table class="fz-income">']
    for line in text.splitlines():
        if not line.strip() or set(line.strip()) <= set("=-"):
            continue
        m = _INCOME_LINE.match(line)
        if m:
            label = m.group(1).strip()
            strong = any(w in label for w in ("صافي الربح", "مجمل الربح", "صافي المبيعات", "إجمالي المصروفات", "صافي الضريبة"))
            html.append(f'<tr class="{"h" if strong else ""}"><td>{_esc(label)}</td><td class="v">{m.group(2)} ر.س</td></tr>')
        else:
            html.append(f'<tr class="sec"><td colspan="2">{_esc(line.strip())}</td></tr>')
    html.append("</table></div>")
    st.markdown("".join(html), unsafe_allow_html=True)
    with st.expander("💸 تفصيل المصروفات التشغيلية والأخرى بالحساب (👁️ للحركات)"):
        expense_details_box(d1, d2, "income")


# ============================================================
# التقارير
# ============================================================
def can_report(key):
    if not can(F.REPORT_GROUP_OF.get(key, "reports")):
        return False
    return all(can_fin(role) for role in F.report_fin_needs(key))


def page_reports():
    header("📊 التقارير وتحليل القرار")
    workspace("report")


REPORT_SECTIONS = [   # كل مجموعة تقارير في قسم واحد فقط (لا يدخل تقرير في آخر)
    ("📑 القوائم المالية (IFRS / IAS) والزكاة", ("ifrs", "ledger")),
    ("💳 المديونيات والأرصدة", ("debts",)),
    ("🏭 المخزون والحركة", ("stock", "expiry")),
    ("📈 المبيعات والمشتريات والأوامر", ("salesmgr", "sales", "purch", "orders")),
    ("💰 الخزينة والضريبة والملخص", ("exec", "cash", "tax", "plan")),
]


def _report_sections():
    """[(القسم، [(المجموعة، [(المفتاح، العنوان، الوصف)])])] حسب صلاحيات المستخدم. أي مجموعة جديدة غير مصنفة تذهب لقسم «أخرى»."""
    by_key = {g: (title, [(k, t, d) for k, t, _, d in its if can_report(k)])
              for g, (title, its) in zip(F.REPORT_GROUP_KEYS, F.REPORT_CATALOG)}
    placed = {g for _, gs in REPORT_SECTIONS for g in gs}
    sections = list(REPORT_SECTIONS) + [("🗂️ تقارير أخرى", tuple(g for g in by_key if g not in placed))]
    out = []
    for name, gs in sections:
        groups = [by_key[g] for g in gs if g in by_key and by_key[g][1]]
        if groups:
            out.append((name, groups))
    return out


def reports_body():
    sections = _report_sections()
    if not sections:
        st.warning("لا توجد تقارير مسموح بها.")
        return
    names = [n for n, _ in sections]
    if st.session_state.get("rep_section") not in names:
        cur_group = st.session_state.get("rep_group") or F.REPORT_CATALOG[0][0]   # الافتراضي: تقرير مدير المبيعات
        st.session_state["rep_section"] = next((n for n, gs in sections if any(g == cur_group for g, _ in gs)), names[0])
    sec = st.segmented_control("القسم", names, key="rep_section", required=True, label_visibility="collapsed")
    sec = sec or names[0]
    catalog = dict(sections)[sec]
    groups = [g for g, _ in catalog]
    # عنصر «المجموعة» بمفتاح مستقل لكل قسم (حتى لا يبقى معروضاً اسم مجموعة من قسم آخر)، و rep_group هو القيمة المحفوظة
    gkey = f"rep_group_w{names.index(sec)}"
    want = st.session_state.get("rep_group")
    if want in groups and st.session_state.get(gkey) != want:
        st.session_state[gkey] = want
    c1, c2 = st.columns(2)
    with c1:
        group = st.selectbox("المجموعة", groups, key=gkey,
                             on_change=lambda: st.session_state.__setitem__("rep_group", st.session_state[gkey]))
    st.session_state["rep_group"] = group
    its = dict(catalog)[group]
    with c2:
        key = st.selectbox("التقرير", [k for k, _, _ in its], format_func=lambda k: F.REPORT_INDEX[k][0], key="rep_key")
    st.caption(F.REPORT_INDEX[key][2])
    d1, d2 = date_range("rep", start=date(date.today().year, 1, 1))
    with st.expander("خيارات إضافية"):
        c1, c2, c3, c4 = st.columns(4)
        grp = c1.selectbox("التجميع", ["شهري", "يومي"], key="rep_grp")
        stale = c2.number_input("أيام الركود", 0, 3650, F.STALE_DAYS_DEFAULT, key="rep_stale")
        late = c3.number_input("مهلة التأخر (يوم)", 0, 3650, 7, key="rep_late")
        expd = c4.number_input("تنبيه الصلاحية (يوم)", 0, 3650, 30, key="rep_exp")
    params = dict(d_from=d1, d_to=d2, group="month" if grp == "شهري" else "day", stale_days=int(stale),
                  late_days=int(late), expiry_days=int(expd))
    if key in F.PARTY_REPORTS:
        c1, c2, c3 = st.columns([2, 1.3, 1.6])
        params["mode"] = c1.radio("العرض", list(F.PT_MODES), format_func=F.PT_MODES.get, horizontal=True,
                                  key=f"pt_mode_{key}")
        params["nonzero"] = c2.checkbox("الأرصدة غير الصفرية فقط", key=f"pt_nz_{key}")
        params["shared_only"] = c3.checkbox("الأطراف المشتركة (عميل ومورد) فقط", key=f"pt_sh_{key}")
    if key == "party_debts":
        c1, c2, c3 = st.columns([1.2, 2, 1.3])
        params["ptype"] = c1.selectbox("نوع الطرف", list(F.PTYPES), format_func=F.PTYPES.get, key="pd_type")
        params["q"] = c2.text_input("🔎 بحث (الاسم / الكود / الهاتف / الرقم الضريبي)", key="pd_q")
        c3.selectbox("الفرع", ["كل الفروع"], key="pd_branch", disabled=True,
                     help="لا توجد فروع معرّفة في النظام بعد؛ الفلتر يُفعَّل عند إضافة حقل الفرع للأطراف.")
        c1, c2 = st.columns(2)
        params["merge_shared"] = c1.toggle("👥 المشتركين: دمج العميل والمورد نفسه في سطر واحد", value=True, key="pd_merge",
                                           help="يبقي كل العملاء والموردين ظاهرين، ويجمع الكيان المشترك في سطر واحد: "
                                                "رصيد العميل / رصيد المورد / الصافي بعد المقاصة.")
        params["nonzero"] = c2.checkbox("الأرصدة غير الصفرية فقط", value=True, key="pd_nz")
    if key == "sales_mgr":
        c1, c2 = st.columns(2)
        ok_s, sm = run_safe(F.sales_ref_salesmen) or (False, [])
        ref_reps = [c for _, _, c in (sm or [])] if ok_s else []   # أسماء مرجع غير مربوطة بمندوب نظام
        reps = [""] + list(dict.fromkeys(F.rep_names() + [r for r in ref_reps if r])) + [F.NO_REP]
        params["rep"] = c1.selectbox("المندوب", reps, key="smr_rep", format_func=lambda x: x or "كل المناديب")
        custs = dict(partners("customer"))
        params["customer"] = c2.selectbox("العميل", [""] + list(custs), key="smr_cust",
                                          format_func=lambda c: f"{c} - {custs[c]}" if c else "كل العملاء")
    if d1 > d2:
        return
    ok, rep = run_cached(F.run_report, key, params)
    if not ok:
        return
    extra = f"_{params['mode']}{int(params['nonzero'])}{int(params['shared_only'])}" if key in F.PARTY_REPORTS else ""
    if key == "party_debts":
        extra = f"_{params['ptype']}{int(params['merge_shared'])}{int(params['nonzero'])}_{abs(hash(params['q'])) % 10**6}"
        steps = []
        for r in rep.rows:
            c_code = str(r[0]).split(" ، ")[0] if r[0] not in ("", "-") else None
            s_code = str(r[1]).split(" ، ")[0] if r[1] not in ("", "-") else None
            role = "both" if (c_code and s_code) else ("customer" if c_code else "supplier")
            steps.append({"t": "partner", "role": role, "code": c_code or s_code})
        st.caption("👁️ العين تفتح كشف الطرف في نافذة عائمة (للمشترك: كشف المقاصة الموحد عميلاً ومورداً).")
        render_report(rep, f"{key}_{d1}_{d2}{extra}", key=key, quick_view=steps)
        return
    render_report(rep, f"{key}_{d1}_{d2}{extra}", key=key)


OPEN_INV_KEYS = ("open_inv_c", "open_inv_s", "open_all")
DRILL_STATEMENT = {"rec": "customer", "age_c": "customer", "credit": "customer", "pay": "supplier", "age_s": "supplier"}


def _open_statement(code, scope):
    scopes_ok = {"customer": can_fin("customer"), "supplier": can_fin("supplier")}
    ws_open_tab("statement", stmt_party=code, stmt_scope=scope if scopes_ok.get(scope) else None,
                stmt_from=None, stmt_to=None, stmt_q=None, stmt_hide0=None)


def _drill(key, rep, idx):
    """تنفيذ الانتقال التفاعلي لسطر تقرير."""
    if idx is None or idx >= len(rep.rows):
        return
    row = rep.rows[idx]
    if key in F.PARTY_REPORTS:
        code = next((str(v).split(" ، ")[0] for v in row[:2 if key == "pt_net" else 1]
                     if str(v or "").strip() and str(v) != "-"), None)
        if code:
            _open_statement(code, {"pt_cust": "customer", "pt_supp": "supplier"}.get(key, "both"))
            st.rerun()
    elif key in DRILL_STATEMENT and row[0]:
        _open_statement(row[0], DRILL_STATEMENT[key])
        st.rerun()
    elif key in OPEN_INV_KEYS:
        ref = F.open_invoice_drill(key, row)
        if ref and ref[0] == "cash":   # دفعة مقدمة: السند نفسه
            chain_open({"t": "voucher", "id": ref[1]})
        elif ref:
            ws_open_tab("invoice", inv_view=ref)
            st.rerun()
    elif key == "due_inv":
        kind = "sales" if str(row[0]).startswith("تحصيل") else "purchase"
        inv_id = F.find_invoice_id(kind, row[1])
        if inv_id:
            ws_open_tab("invoice", inv_view=(kind, inv_id))
            st.rerun()


def render_report(rep, dl_key, height=None, key=None, quick_view=None):
    """عرض تقرير (جدول قابل للتمرير + رسم + ملاحظات + تصدير Excel/PDF عند الطلب). مشترك بين الصفحات."""
    st.markdown(f"### {rep.title}")
    if rep.subtitle:
        st.caption(rep.subtitle)
    for alert in getattr(rep, "alerts", None) or ():   # سطور معزولة غير مكتملة البيانات (مثل فواتير بلا أصناف)
        st.warning(alert)
    cols = [h for h, _ in rep.columns]
    shown = rows_window(len(rep.rows), f"fzall_rep_{dl_key}")   # التقارير الكبيرة: أول ROWS_LIMIT سطر + الإجمالي دائماً
    rows = list(rep.rows[:shown]) + ([rep.total] if rep.total else [])
    if quick_view is not None:
        quick_view = list(quick_view)[:shown]
    df = pd.DataFrame([[F.fmt_cell(v, k) if k in ("t",) or isinstance(v, str) else v
                        for v, (_, k) in zip(r, rep.columns)] for r in rows], columns=cols)
    kinds = dict(rep.columns)
    for c, k in kinds.items():
        if k != "t":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    drill = key in DRILL_STATEMENT or key == "due_inv" or key in OPEN_INV_KEYS or key in F.PARTY_REPORTS
    sel_key = f"drill_{dl_key}" if drill else None
    if drill:
        st.caption("🖱️ اضغط على أي سطر لفتحه في تبويب مجاور: " + ("كشف حساب الطرف التفصيلي (ومنه الفواتير والسداد)."
                                               if key != "due_inv" else "تفاصيل الفاتورة وسدادها."))
    sel = table(df, money_cols=[c for c, k in kinds.items() if k == "m"], qty_cols=[c for c, k in kinds.items() if k == "q"],
                pct_cols=[c for c, k in kinds.items() if k == "p"], height=height or min(560, 60 + 35 * len(df)),
                select_key=sel_key, cards=True if drill else None, reverse=not getattr(rep, "ltr", False), limit=None,
                highlight=[cols[i] for i in getattr(rep, "highlight", ())],
                quick_view=(quick_view + [None] * (len(df) - len(quick_view))) if quick_view is not None else None,
                qv_key=f"qv_{dl_key}" if quick_view is not None else None)
    if drill:
        idx = sel[0] if sel else None
        if idx is not None and idx >= shown:   # سطر الإجمالي (بعد الصفوف المعروضة) لا يُفتح
            idx = None
        if open_once(sel_key, idx):
            _drill(key, rep, idx)
        # بديل مريح للمس (يظهر على كل الشاشات، وأساسي على الموبايل حيث يُعرض التقرير كبطاقات)
        opts = [i for i, r in enumerate(rep.rows) if r[0]]
        if key in F.PARTY_REPORTS:   # سطر لكل طرف فقط (بدون الإجماليات الفرعية وسطور الحركات)
            styles = getattr(rep, "row_styles", {}) or {}
            opts = [i for i, r in enumerate(rep.rows) if (str(r[0]).strip() not in ("", "-") or
                                                          (key == "pt_net" and str(r[1]).strip() not in ("", "-")))
                    and styles.get(i) not in ("sub", "net")]
            def label(i):
                r = rep.rows[i]
                return f"{r[0]} — {r[2] if key == 'pt_net' and r[2] else r[1]}"
        elif key in DRILL_STATEMENT:
            label = lambda i: f"{rep.rows[i][1]} — {rep.rows[i][0]}"  # noqa: E731
        elif key in OPEN_INV_KEYS:
            label = lambda i: f"{rep.rows[i][0]} — {rep.rows[i][3]} (متبقي {money(rep.rows[i][8])})"  # noqa: E731
        else:
            label = lambda i: f"{rep.rows[i][0]} {rep.rows[i][1]} — {rep.rows[i][5]} ({money(rep.rows[i][6])})"  # noqa: E731
        c1, c2 = st.columns([3, 1])
        pick = c1.selectbox("فتح سريع", opts, index=None, format_func=label, key=f"drill_pick_{dl_key}",
                            placeholder="اختر طرفاً لفتح كشفه" if key != "due_inv" else "اختر فاتورة لعرضها وسدادها",
                            label_visibility="collapsed")
        if c2.button("فتح في تبويب ↗", key=f"drill_go_{dl_key}", disabled=pick is None, width="stretch"):
            _drill(key, rep, pick)
    if rep.chart and rep.rows:
        li, vi = rep.chart
        cdf = pd.DataFrame([(str(r[li]), r[vi]) for r in rep.rows[:15] if isinstance(r[vi], (int, float))],
                           columns=[cols[li], cols[vi]])
        if not cdf.empty:
            st.bar_chart(cdf.set_index(cols[li]), color=RED)
    for n in rep.notes:
        st.caption("• " + n)
    c1, c2 = st.columns(2)
    name = dl_key.split("_")[0]
    with c1:
        download_on_demand("Excel", f"rx_{dl_key}", F.export_report_xlsx, ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"report_{name}.xlsx", rep)
    with c2:
        download_on_demand("PDF", f"rp_{dl_key}", F.build_report_pdf, ".pdf", "application/pdf",
                           f"report_{name}.pdf", rep)


# ============================================================
# الحسابات: سجل الخصومات اللاحقة وأثرها
# ============================================================
def page_discounts():
    header("🏷️ الخصومات اللاحقة والإشعارات الدائنة")
    b1, b2, _ = st.columns([1, 1, 2])
    if can("purchase.discount"):
        b1.button("➕ تسجيل خصم لاحق من مورد", type="primary", width="stretch", key="dr_new_p",
                  on_click=go_discount, args=("purchase",))
    if can("sales.discount"):
        b2.button("➕ تسجيل إشعار دائن لعميل", type="primary", width="stretch", key="dr_new_s",
                  on_click=go_discount, args=("sales",))
    c1, c2 = st.columns([1, 2])
    with c1:
        typ = st.selectbox("النوع", ["الكل", "خصومات الموردين", "إشعارات العملاء"], key="dr_type")
    with c2:
        d1, d2 = date_range("dr", start=date(date.today().year, 1, 1))
    kind = {"خصومات الموردين": F.DISC_PURCHASE, "إشعارات العملاء": F.DISC_SALES}.get(typ)
    ok, data = run_safe(F.post_discount_register, kind, d1, d2)
    if not ok:
        return
    sup = [r for r in data if r["kind"] == F.DISC_PURCHASE]
    cus = [r for r in data if r["kind"] == F.DISC_SALES]
    m = [*st.columns(3), *st.columns(3)]
    m[0].metric("عدد الإشعارات", f"{len(data)}")
    m[1].metric("خصومات الموردين", f"{money(sum(r['total'] for r in sup))}")
    m[2].metric("إشعارات العملاء", f"{money(sum(r['total'] for r in cus))}")
    m[3].metric("خفض المخزون", f"{money(sum(r['stock'] for r in data))}")
    m[4].metric("أثر الأرباح", f"{money(sum(r['pl'] for r in data))}")
    m[5].metric("أثر الضريبة", f"{money(sum(r['vat'] for r in sup) - sum(r['vat'] for r in cus))}")
    df = pd.DataFrame([(r["no"], r["date"], "مورد" if r["kind"] == F.DISC_PURCHASE else "عميل",
                        f"{r['party_code']} - {r['party']}", r["invoice"] or "-", r["method"], r["subtotal"], r["vat"],
                        r["total"], r["stock"], r["pl"], r["journal"] or "-") for r in data],
                      columns=["رقم الإشعار", "التاريخ", "النوع", "الطرف", "الفاتورة", "المعالجة", "قبل الضريبة", "الضريبة",
                               "الإجمالي", "خفض المخزون", "أثر الأرباح", "القيد"])
    table(df, money_cols=["قبل الضريبة", "الضريبة", "الإجمالي", "خفض المخزون", "أثر الأرباح"], height=min(460, 60 + 35 * len(df)),
          quick_view=[{"t": "discount", "id": r["id"]} for r in data], qv_key="dr_tbl")
    st.caption("أثر الأرباح: خصم المورد المباشر وما يخص بضاعة مباعة (+ خصم مكتسب)، والإشعار الدائن للعميل (- يخفض صافي "
               "المبيعات). خفض المخزون: الجزء الذي خفّض متوسط تكلفة الرصيد المتبقي ويظهر لاحقاً في تكلفة المبيعات.")
    cancelled_discounts_box(kind, "dr_cancelled")
    if data:
        ids = {r["id"]: r for r in data}
        pick = st.selectbox("تفاصيل إشعار", list(ids), format_func=lambda v: f"{ids[v]['no']} - {ids[v]['party']} "
                            f"({money(ids[v]['total'])})", key="dr_pick")
        if pick:
            r = ids[pick]
            d, lines = F.load_post_discount(pick)
            st.markdown(f'<div class="fz-card"><h4>{r["no"]} • {html.escape(r["party"])}</h4>'
                        f'<span class="fz-chip">{r["balance_effect"]}: {money(r["total"])}</span>'
                        f'<span class="fz-chip">{r["vat_effect"]}: {money(r["vat"])}</span>'
                        f'<span class="fz-chip">خفض المخزون: {money(r["stock"])}</span>'
                        f'<span class="fz-chip">أثر الأرباح: {money(r["pl"])}</span>'
                        f'<span class="fz-chip">القيد الآلي: {r["journal"] or "غير مرحّل"}</span></div>',
                        unsafe_allow_html=True)
            if lines:
                table(pd.DataFrame([(c, n, a, ap, a - ap) for c, n, a, ap in lines],
                                   columns=["الكود", "الصنف", "الخصم الموزع", "خُفّض من المخزون", "خصم مكتسب (بضاعة مباعة)"]),
                      money_cols=["الخصم الموزع", "خُفّض من المخزون", "خصم مكتسب (بضاعة مباعة)"])
            discount_cancel_box(pick, r["kind"], "dr")
            if r["journal"]:
                with F.db() as conn:
                    jl = conn.execute("SELECT account_code, account_name, debit, credit, COALESCE(memo,'') FROM journal_lines "
                                      "WHERE entry_id=? ORDER BY line_id", (r["journal"],)).fetchall()
                st.markdown("**القيد اليومي الآلي**")
                table(pd.DataFrame(jl, columns=["الحساب", "اسم الحساب", "مدين", "دائن", "البيان"]), money_cols=["مدين", "دائن"])
            download_on_demand("الإشعار PDF", f"drp_{pick}", F.build_post_discount_pdf, ".pdf", "application/pdf",
                               f"credit_note_{r['no']}.pdf", pick)
        rep = F.run_report("pdisc", dict(d_from=d1, d_to=d2))
        if kind:
            rep.rows = [x for x in rep.rows if x[2] == ("مورد" if kind == F.DISC_PURCHASE else "عميل")]
        download_on_demand("السجل Excel", f"drx_{typ}_{d1}_{d2}", F.export_report_xlsx, ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"post_discounts_{d1}_{d2}.xlsx",
                           rep)


# ============================================================
# القيود اليومية ودليل الحسابات
# ============================================================
def page_journal():
    header("📓 القيود اليومية")
    views = {"jv": "📓 القيود", "arc": "📎 المرفقات بالكود"}
    if st.segmented_control("عرض", list(views), default="jv", format_func=views.get, key="jv_view", required=True,
                            label_visibility="collapsed") == "arc":
        attachments_archive()
        return
    d1, d2 = date_range("jv", default_days=90)
    att = F.attachment_counts("journal")
    with F.db() as conn:
        heads = conn.execute(
            "SELECT e.entry_id, e.entry_date, COALESCE(e.description,''), COALESCE(SUM(l.debit),0), "
            "CASE WHEN e.source_type IS NULL THEN 'يدوي' ELSE 'آلي' END, e.created_by FROM journal_entries e "
            "LEFT JOIN journal_lines l ON l.entry_id=e.entry_id WHERE e.entry_date BETWEEN ? AND ? "
            "GROUP BY e.entry_id ORDER BY e.entry_date DESC, e.entry_id DESC", (d1, d2)).fetchall()
    st.caption("👁️ انقر العين للمعاينة السريعة (السطور، الإجماليات والاتزان، المستخدم، قيد عكسي وطباعة)، "
               "أو اختر الصف لعرض بنوده ومرفقاته أسفل الجدول.")
    sel = table(pd.DataFrame([h[:5] + (F.created_by_label(h[5]), f"📎 {att[h[0]]}" if att.get(h[0]) else "-")
                              for h in heads],
                             columns=["رقم القيد", "التاريخ", "البيان", "الإجمالي", "النوع", "أنشأه", "المرفقات"]),
                money_cols=["الإجمالي"], select_key="jv_tbl", quick_view=[{"t": "journal", "id": h[0]} for h in heads])
    if sel:
        eid = heads[sel[0]][0]
        with F.db() as conn:
            lines = conn.execute("SELECT account_code, account_name, debit, credit, COALESCE(memo,'') FROM journal_lines "
                                 "WHERE entry_id=? ORDER BY line_id", (eid,)).fetchall()
        st.markdown(f"#### بنود القيد {eid}")
        table(pd.DataFrame(lines, columns=["الحساب", "اسم الحساب", "مدين", "دائن", "البيان"]), money_cols=["مدين", "دائن"])
        if is_editor() and heads[sel[0]][4] == "يدوي":
            box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"pg_x_je_{eid}")
            if box.open:
                with box:
                    journal_edit_form(eid, "pg")
        attachments_box("journal", eid)
    st.caption("القيود الآلية (مثل قيود الخصم اللاحق) تُعدَّل بتعديل مستندها. القيود اليدوية تُسجَّل من برنامج سطح المكتب.")


def page_coa():
    header("🗂️ دليل الحسابات (شجرة هرمية)")
    t1, t2, t3 = st.tabs(["🌳 الشجرة", "🌿 حساب فرعي جديد", "📒 كشف حساب تحليلي"])
    tree = F.account_tree_rows()
    with t1:
        q = st.text_input("بحث بالكود أو الاسم", key="coa_q")
        rows = [r for r in tree if not q or F.search_norm(q) in F.search_norm(f"{r[0]} {r[1]}")]
        table(pd.DataFrame([(c, ("\u2003" * lvl) + ("▸ " if g else "") + n, t, f"{'تجميعي' if g else 'فرعي'} ({lvl + 1})")
                            for c, n, t, lvl, g in rows], columns=["الكود", "الحساب", "النوع", "المستوى"]), height=560)
    names = {c: n for c, n, *_ in tree}
    with t2:
        if not (U()["is_admin"] or can("modify")):
            st.info("إنشاء الحسابات الفرعية متاح للمدير ولمن لديه صلاحية التعديل.")
        else:
            st.caption("أمثلة: «سلفة الموظف محمد» تحت 11410 ذمم العاملين، «خزينة فرع جدة» تحت 11110، «حساب جاري» تحت 11120.")
            parent = st.selectbox("الحساب الرئيسي", list(names), index=None, placeholder="اختر الحساب الأب...",
                                  format_func=lambda c: f"{c} - {names[c]}", key="sub_parent")
            if parent:
                with F.db() as conn:
                    st.caption(f"الكود التلقائي للحساب الجديد: {F.next_child_account_code(conn, parent)}")
            sub_name = st.text_input("اسم الحساب الفرعي", key="sub_name")
            is_group = st.checkbox("حساب تجميعي (ستُضاف تحته فروع أخرى)", key="sub_group")
            if st.button("💾 إنشاء الحساب الفرعي", type="primary", disabled=not parent, key="sub_go"):
                ok, code = run_safe(F.create_sub_account, parent, sub_name, None, is_group)
                if ok:
                    flash(f"تم إنشاء الحساب {code} - {sub_name}")
                    st.session_state.pop("sub_name", None)
                    st.rerun()
    with t3:
        acc = st.selectbox("الحساب (الرئيسي يجمع كل فروعه)", list(names), index=None, placeholder="اختر الحساب...",
                           format_func=lambda c: f"{c} - {names[c]}", key="acc_st")
        d1, d2 = date_range("acc_st", start=date(date.today().year, 1, 1))
        if acc:
            ok, s_ = run_safe(F.account_statement, acc, d1, d2)
            if ok:
                if s_["group"]:
                    st.caption(f"يشمل {s_['accounts'] - 1} حساباً فرعياً تحت {s_['code']} - {s_['name']}")
                m = st.columns(4)
                m[0].metric("رصيد أول المدة", money(s_["opening"]))
                m[1].metric("المسحوب / مدين", money(s_["debit"]))
                m[2].metric("المسدد / دائن", money(s_["credit"]))
                m[3].metric("المتبقي (الرصيد)", money(s_["closing"]))
                df = pd.DataFrame(s_["rows"], columns=["التاريخ", "المرجع", "الحساب", "البيان", "مدين", "دائن", "الرصيد"])
                table(df, money_cols=["مدين", "دائن", "الرصيد"], height=420)
                rep = F.Report(f"كشف حساب تحليلي: {s_['code']} - {s_['name']}",
                               [("التاريخ", "t"), ("المرجع", "t"), ("الحساب", "t"), ("البيان", "t"), ("مدين", "m"),
                                ("دائن", "m"), ("الرصيد", "m")], s_["rows"],
                               ("", "", "", "الإجمالي", s_["debit"], s_["credit"], s_["closing"]),
                               [f"رصيد أول المدة: {money(s_['opening'])}"], f"من {d1} إلى {d2}")
                c1, c2 = st.columns(2)
                with c1:
                    download_on_demand("Excel", f"accx_{acc}_{d1}_{d2}", F.export_report_xlsx, ".xlsx",
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                       f"account_{acc}.xlsx", rep)
                with c2:
                    download_on_demand("PDF", f"accp_{acc}_{d1}_{d2}", F.build_report_pdf, ".pdf", "application/pdf",
                                       f"account_{acc}.pdf", rep)


# ============================================================
# الشركاء والرفع الجماعي (Excel / CSV)
# ============================================================
def _read_upload(up):
    suffix = os.path.splitext(up.name)[1].lower()
    if suffix not in (".xlsx", ".xls", ".csv"):
        raise F.UserError("الملف يجب أن يكون Excel (xlsx) أو CSV.")
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        with open(path, "wb") as f:
            f.write(up.getvalue())
        return F.read_table_file(path)
    finally:
        os.remove(path)


def partner_balance_split(code):
    """رصيد الكود وحده مقابل الرصيد المجمع بعد المقاصة مع الأكواد المرتبطة به (نفس الكيان)."""
    ok, own = run_safe(F.fetch_partner_statement, code, linked=False)
    ok2, grp = run_safe(F.fetch_partner_statement, code, linked=True)
    if not (ok and ok2):
        return
    codes = F.linked_partner_codes(code)
    fmt_b = lambda v: f"{abs(v):,.2f} {'مدين' if v > 0.005 else 'دائن' if v < -0.005 else ''}".strip()  # noqa: E731
    m = st.columns(2 if len(codes) > 1 else 1)
    m[0].metric(f"رصيد {code} وحده", fmt_b(own[4]))
    if len(codes) > 1:
        m[1].metric(f"الرصيد المجمع بعد المقاصة ({len(codes)} أكواد)", fmt_b(grp[4]),
                    help="، ".join(codes) + " — نفس الكيان كعميل ومورد؛ الموجب = مدين لنا")


def link_exclusions_box(role):
    """ما استبعده الربط التلقائي (للمراجعة): سجلات بأسماء عامة، وأرقام ضريبية مشتركة بين أسماء مختلفة."""
    ok, ex = run_safe(F.partner_link_exclusions)
    if not ok or not (ex["placeholders"] or ex["ambiguous_vat"]):
        return
    with st.expander(f"🔍 روابط مستبعدة من الربط التلقائي ({len(ex['placeholders'])} اسم عام، "
                     f"{len(ex['ambiguous_vat'])} رقم ضريبي مشترك بين أسماء مختلفة)"):
        st.caption("هذه السجلات لا تُجمع مع غيرها في المقاصة. صحّح الاسم أو الرقم الضريبي من نموذج التعديل إن كانت فعلاً "
                   "نفس المنشأة، فيُعاد الربط تلقائياً.")
        names = {}
        with F.db() as conn:
            for c_, n_ in conn.execute("SELECT partner_code, name FROM business_partners"):
                names[c_] = n_
        if ex["ambiguous_vat"]:
            table(pd.DataFrame([(v, " ، ".join(f"{c} {names.get(c, '')}" for c in cs)) for v, cs in ex["ambiguous_vat"]],
                               columns=["الرقم الضريبي", "أكواد بأسماء مختلفة (غير مربوطة)"]), height=240)
        if ex["placeholders"]:
            st.caption("أسماء عامة/مؤقتة (لا تُربط): " + "، ".join(f"{c} ({names.get(c, '')})" for c in ex["placeholders"]))


def page_partners(role):
    sales = role == "customer"
    header("👥 العملاء" if sales else "🏭 الموردون")
    who = "العميل" if sales else "المورد"
    q = st.text_input("بحث (الاسم / الكود / الهاتف / الرقم الضريبي / المندوب)", key=f"pp_q_{role}")
    rows = F.list_partners(role, q)
    fin = can_fin(role)
    df = pd.DataFrame([(r[0], r[1], r[2] or "-", r[3] or "-", r[4] or "-",
                        (f"{abs(r[5]):,.2f} {'مدين' if r[5] > 0 else 'دائن'}" if abs(r[5]) > 0.005 else "-") if fin else "🔒",
                        r[-1] or "-") for r in rows],
                      columns=["الكود", "الاسم", "الهاتف", "الرقم الضريبي", "المندوب", "الرصيد الافتتاحي", "مرتبط بـ"])
    st.caption(f"العدد: {len(rows)}   |   «مرتبط بـ» = نفس الكيان (يُربط تلقائياً بنفس الاسم، أو بنفس الرقم الضريبي مع "
               "تشابه الاسم) لإجراء المقاصة في الكشف الموحد؛ الأسماء العامة مثل «مكرر» لا تُربط.   🖱️ اختر صفاً للتعديل   •   "
               "👁️ العين = كشف الحساب السريع.")
    link_exclusions_box(role)
    sel = table(df, height=380, select_key=f"pp_tbl_{role}",
                quick_view=[{"t": "partner", "role": role, "code": r[0]} for r in rows])
    rec = _picked(rows, sel)
    code = rec[0] if rec else None
    st.markdown(f"#### {'✏️ تعديل ' + code if code else '➕ ' + who + ' جديد (الكود يُولَّد تلقائياً)'}")
    if code and fin:
        partner_balance_split(code)
    if not code:
        with F.db() as conn:
            st.caption(f"الكود التالي: {F.peek_serial(conn, role)[0]}")
    sfx = f"{role}_{code or 'new'}"
    with st.form(f"pp_form_{sfx}"):
        c1, c2, c3 = st.columns(3)
        name = c1.text_input(f"اسم {who}", rec[1] if rec else "")
        phone = c2.text_input("الهاتف", rec[2] if rec else "")
        email = c3.text_input("البريد", rec[9] if rec else "")
        c1, c2, c3 = st.columns(3)
        address = c1.text_input("العنوان", rec[7] if rec else "")
        cr = c2.text_input("السجل التجاري", rec[8] if rec else "")
        vat = c3.text_input("الرقم الضريبي", rec[3] if rec else "")
        c1, c2 = st.columns(2)
        rep_opts = [""] + F.rep_names(include=(rec[4] if rec and rec[4] else None))
        rep = c1.selectbox("المندوب (افتراضي) — من سجل المناديب", rep_opts,
                           index=rep_opts.index(rec[4]) if rec and rec[4] in rep_opts else 0,
                           format_func=lambda x: x or "— بدون مندوب —",
                           help="تغيير المندوب يسري من التاريخ المحدد ولا يغيّر حركات الفترات السابقة "
                                "(سجل تاريخي لمنع تداخل العمولات). لإضافة مندوب جديد: صفحة «سجل المناديب».")
        rep_date = c2.date_input("تاريخ سريان المندوب", date.today(), format="YYYY-MM-DD")
        opening = None
        if U()["is_admin"] or can("modify"):
            with F.db() as conn:
                ob = conn.execute("SELECT COALESCE(opening_debit,0), COALESCE(opening_credit,0), COALESCE(opening_date,'') "
                                  "FROM business_partners WHERE partner_code=?", (code,)).fetchone() if code else (0, 0, "")
            c1, c2, c3 = st.columns(3)
            od = c1.number_input("رصيد افتتاحي مدين (عليه)", min_value=0.0, value=float(ob[0]), format="%.2f")
            oc = c2.number_input("رصيد افتتاحي دائن (له)", min_value=0.0, value=float(ob[1]), format="%.2f")
            odate = c3.text_input("تاريخ الرصيد (YYYY-MM-DD)", ob[2] or "")
            opening = (od, oc, odate)
        with F.db() as conn:
            terms = conn.execute("SELECT COALESCE(credit_limit,0), credit_days, COALESCE(credit_policy,'') "
                                 "FROM business_partners WHERE partner_code=?", (code,)).fetchone() if code else (0, None, "")
        st.markdown("**💳 الائتمان وشروط السداد**")
        c1, c2, c3 = st.columns(3)
        days = c2.number_input("مدة السداد بالأيام (0 = الافتراضية)", min_value=0, max_value=3650,
                               value=int(terms[1] or 0), help=f"الافتراضية {F.default_credit_days()} يوماً. "
                               "تحدد تاريخ استحقاق الفواتير في توقع التدفق النقدي.")
        credit = (None, int(days) if days else "", None)
        if sales:
            limit = c1.number_input("الحد الائتماني (0 = بدون حد)", min_value=0.0, value=float(terms[0]), step=1000.0,
                                    format="%.2f")
            pol_opts = [""] + list(F.CREDIT_POLICIES)
            pol = c3.selectbox("سياسة التجاوز", pol_opts, index=pol_opts.index(terms[2]) if terms[2] in pol_opts else 0,
                               format_func=lambda k: F.CREDIT_POLICIES.get(k, f"الافتراضية ({F.CREDIT_POLICIES[F.default_policy()]})"))
            credit = (limit, credit[1], pol)
        if st.form_submit_button("💾 حفظ", type="primary"):
            ok, new_code = run_safe(F.save_partner_record, role, code, name, phone, email, address, cr, vat, rep,
                                    rep_date.isoformat(), opening, U()["username"], credit)
            if ok:
                links = [c for c in F.linked_partner_codes(new_code) if c != new_code]
                flash(f"تم الحفظ بالكود {new_code}" + (f" — مرتبط تلقائياً بـ {' ، '.join(links)}" if links else ""))
                st.session_state.pop(f"pp_tbl_{role}", None)
                st.rerun()
    if code and sales and can_fin("customer"):
        cst = F.credit_status(code, 0.0, "order")
        if cst["limit"] > 0.005:
            m = st.columns(4)
            m[0].metric("الحد الائتماني", money(cst["limit"]))
            m[1].metric("إجمالي التعرض", money(cst["exposure"]))
            m[2].metric("المتاح", money(cst["available"]))
            m[3].metric("نسبة الاستخدام", f"{cst['usage']:,.1f}%")
            if cst["exceeded"]:
                st.error("⛔ العميل متجاوز لحده الائتماني.")
    if code:
        c1, c2, c3 = st.columns(3)
        c1.button("📜 الكشف الموحد", key=f"pp_st_{code}", on_click=go_to, args=("statement",),
                  kwargs={"stmt_party": code, "stmt_scope": "both"})
        hist = F.partner_rep_history(code)
        with st.expander(f"🕘 سجل المناديب ({len(hist)})"):
            table(pd.DataFrame([(r, s_, e_ or "حتى الآن", by or "-") for r, s_, e_, by, _at in hist],
                               columns=["المندوب", "من", "إلى", "بواسطة"]))
        if U()["is_admin"] or can("modify"):
            if c3.checkbox("تأكيد الحذف", key=f"pp_delc_{code}") and c3.button("🗑️ حذف", key=f"pp_del_{code}"):
                ok, _ = run_safe(F.delete_partner, code)
                if ok:
                    flash(f"تم حذف {code}.")
                    st.session_state.pop(f"pp_tbl_{role}", None)
                    st.rerun()


# ============================================================
# مركز استيراد البيانات (Excel / CSV)
# ============================================================
IMPORT_ICONS = {"items": "📦", "customers": "👥", "suppliers": "🏭", "cash": "🏦"}


def page_import():
    header("📥 مركز استيراد البيانات والترحيل")
    st.markdown(
        '<div class="fz-steps">'
        '<div class="fz-step"><b>1</b>نزّل النموذج (Excel أو CSV) واملأ بياناتك.</div>'
        '<div class="fz-step"><b>2</b>ارفع الملف لمعاينة النتيجة كاملة <u>بدون حفظ</u>.</div>'
        '<div class="fz-step"><b>3</b>نفّذ الاستيراد؛ تُحفظ نسخة احتياطية تلقائياً قبل التنفيذ.</div>'
        '</div><div style="margin:10px 0 4px">'
        '<span class="fz-chip">الأصناف: ELH-0001</span><span class="fz-chip">العملاء: C0001</span>'
        '<span class="fz-chip">الموردون: S0001</span><span class="fz-chip">الكود القديم يُحفظ كمرجع</span></div>',
        unsafe_allow_html=True)
    kinds = ["items", "customers", "suppliers", "cash"]
    tabs = st.tabs(["🔁 رفع ملفات HansaWorld الثمانية", "📋 مرجع Sales Report", "📑 مرجع P&L — قائمة الدخل للمقارنة والفروقات فقط (SAR)"]
                   + [f"{IMPORT_ICONS[k]} {F.IMPORT_KINDS[k]['title']}" for k in kinds])
    with tabs[0]:
        hansa_import_tab()
    with tabs[1]:
        sales_ref_tab()
    with tabs[2]:
        pl_compare_tab()
    for tab, kind in zip(tabs[3:], kinds):
        with tab:
            if kind == "cash":
                cash_quick_form()
            import_kind_ui(kind)


HW_FOLDER_SETTING = "hw_import_folder"


def sales_ref_tab():
    """رفع مرجع Sales Report (manage sales.xlsx) لاستكمال تقرير مدير المبيعات — مرجع تحليلي لا يغيّر أي مستند."""
    st.markdown("#### 📋 مرجع Sales Report لتقرير مدير المبيعات")
    st.caption("يُكمل أصناف وكميات وNet Cost فواتير HansaWorld التي لا حركات أصناف لها (بنفس رقم الفاتورة ونفس العميل "
               "وإجمالي مطابق)، وتكلفة الأصناف التي لا مصدر آخر لتكلفتها. مرجع تحليلي فقط: لا يغيّر الفواتير ولا القيود "
               "ولا المخزون. تدريجي: الفواتير المستوردة سابقاً تبقى كما هي وتُضاف الجديدة فقط.")
    if not can("import"):
        st.info("الاستيراد يحتاج صلاحية «مركز استيراد البيانات».")
        return
    stt = F.sales_ref_status()
    if stt["invoices"]:
        st.info(f"📅 المرجع الحالي: **{stt['invoices']:,}** فاتورة ({stt['lines']:,} سطر) من {stt['first']} إلى "
                f"**{stt['last']}** — الملفات: {'، '.join(stt['files'])}")
    else:
        st.warning("لم يُستورد مرجع Sales Report بعد.")
    up = st.file_uploader("ملف Sales Report (مثل manage sales.xlsx) — كما هو بدون تعديل", type=["xlsx"], key="sref_up")
    replace = st.checkbox("استبدال سطور الفواتير الموجودة سابقاً بنسخة هذا الملف (للتصحيح فقط)", key="sref_replace",
                          help="بدون تحديد: تُضاف الفواتير الجديدة فقط ولا تُمس المستوردة سابقاً.")
    if up and st.button("📥 استيراد المرجع", type="primary", key="sref_go"):
        with st.spinner("جاري قراءة المرجع…"):
            F.backup_database("before_sales_ref")
            ok, res = run_safe(F.import_sales_report_reference, io.BytesIO(up.getvalue()), up.name, replace)
        if ok:
            st.success(f"✅ قُرئ {res['read']:,} سطر لـ {res['invoices']:,} فاتورة: أُضيفت {res['added']:,} فاتورة "
                       f"({res['lines']:,} سطر)، تُخطّيت {res['skipped']:,} موجودة"
                       + (f"، استُبدلت {res['replaced']:,}" if res["replaced"] else "")
                       + f". استُكمل Channel لـ {res['customers']} عميل وتصنيفات {res['items']} صنف"
                       + (f"، واستُكمل المندوب/القناة لـ {res['enriched']:,} سطر سابق" if res.get("enriched") else "")
                       + ".")
            if res.get("reps_created") or res.get("reps_linked") or res.get("channels_linked"):
                st.info("🧑‍💼 ربط تلقائي: " + "، ".join(x for x in (
                    f"مناديب جدد في السجل: {'، '.join(res['reps_created'])}" if res.get("reps_created") else "",
                    f"فواتير رُبطت بمندوبها: {res['reps_linked']:,}" if res.get("reps_linked") else "",
                    f"عملاء استُكملت قناتهم: {res['channels_linked']:,}" if res.get("channels_linked") else "") if x)
                        + ". يمكن مراجعة الربط أو تعديله من الجدول أدناه.")
    ref_salesmen_mapping()


def ref_salesmen_mapping():
    """ربط أسماء مناديب مرجع Sales Manager (Salesman Name) بمناديب النظام، فيظهر المندوب الواحد باسم واحد في تقرير مدير
    المبيعات عبر كل الفترات. إعداد تحليلي فقط: لا يغيّر الفواتير ولا العمولات ولا القيود."""
    ok, sm = run_safe(F.sales_ref_salesmen) or (False, [])
    if not ok or not sm:
        return
    st.markdown("##### 🧑‍💼 ربط مناديب المرجع بمناديب النظام")
    st.caption("اختر لكل اسم في المرجع مندوبه في النظام (فارغ = يبقى اسم المرجع كما هو في التقرير).")
    system = [""] + F.rep_names()
    df = pd.DataFrame([(n, k, c if c in system else "") for n, k, c in sm],
                      columns=["اسم المندوب في المرجع", "عدد السطور", "مندوب النظام"])
    ed = st.data_editor(df, key="sref_rep_map", hide_index=True, width="stretch", disabled=["اسم المندوب في المرجع", "عدد السطور"],
                        column_config={"مندوب النظام": st.column_config.SelectboxColumn(options=system, required=False)})
    if st.button("💾 حفظ ربط المناديب", key="sref_rep_save"):
        mapping = {r["اسم المندوب في المرجع"]: (r["مندوب النظام"] or "") for _, r in ed.iterrows()}
        ok, saved = run_safe(F.save_sales_ref_rep_aliases, mapping)
        if ok:
            st.success(f"✅ حُفظ ربط {len(saved)} اسم.")


def _iso(d):
    return d.isoformat() if d else None


def pl_compare_tab():
    """مرجع قائمة الدخل (P&L) من HansaWorld Standard ERP للمقارنة فقط: معاينة قبل الحفظ، استبدال صريح لنفس الفترة،
    وتقرير الفروقات بالريال. لا يُرحَّل ولا يُحتسب في حسابات النظام."""
    st.markdown("#### 📑 مرجع قائمة الدخل (P&L) — للمقارنة والمطابقة فقط")
    st.caption("ارفع تقرير Profit & Loss من HansaWorld Standard ERP (Excel أو PDF) كما هو. يُحفظ في مسار مستقل للمقارنة "
               "فقط: لا قيود ولا حركات ولا مبيعات ولا مصروفات تُضاف لحسابات النظام. العملة: SAR. "
               "إشارة التصدير (الإيرادات والربح بالسالب) تُضبط تلقائياً: الربح يظهر ربحاً.")
    refs = F.list_pl_compare_refs()
    if refs:
        st.dataframe(pd.DataFrame([(f"{a} → {b}", f"{c} → {d}" if c else "—", n, src, by, at)
                                   for _, a, b, c, d, n, src, by, at in refs],
                                  columns=["الفترة", "التراكمي", "عدد البنود", "الملف", "استورده", "وقت الاستيراد"]),
                     hide_index=True, width="stretch")
    if can("import"):
        up = st.file_uploader("تقرير P&L (p&l.xlsx / p&l.pdf / CSV / نص منسوخ)", type=["xlsx", "xls", "csv", "pdf", "txt"],
                              key="plc_up")
        with st.expander("تحديد الفترة يدوياً (عند غياب Period / Acc Period في الملف، مثل تصدير Excel)"):
            c1, c2, c3, c4 = st.columns(4)
            pf = c1.date_input("الفترة من", value=None, key="plc_pf")
            pt = c2.date_input("الفترة إلى", value=None, key="plc_pt")
            af = c3.date_input("التراكمي من", value=None, key="plc_af")
            at_ = c4.date_input("التراكمي إلى", value=None, key="plc_at")
        if up:
            ok, pv = run_safe(F.preview_pl_reference, io.BytesIO(up.getvalue()), up.name, _iso(pf), _iso(pt),
                              _iso(af), _iso(at_))
            if ok:
                f, t = pv["period"]
                acc = pv["acc_period"]
                st.info(f"🔎 معاينة بدون حفظ: الفترة **{f} → {t}**" + (f" • التراكمي {acc[0]} → {acc[1]}" if acc else "")
                        + f" • {pv['accounts']} بند • {len(pv['ignored'])} سطر ترويسة/تذييل متجاهل • نمط الإشارة: {pv['mode']}")
                for n in pv["notes"]:
                    st.caption("ℹ️ " + n)
                st.dataframe(pd.DataFrame([(a, b, c, s) for a, b, c, s in pv["checks"]],
                                          columns=["الإجمالي في التقرير", "قيمته (SAR، الربح موجب)", "مجموع البنود",
                                                   "التحقق"]), hide_index=True, width="stretch")
                replace = False
                if pv["exists"]:
                    st.warning(f"يوجد مرجع مستورد لنفس الفترة {f} → {t}.")
                    replace = st.checkbox("استبدال المرجع الموجود بهذا الملف", key="plc_replace")
                if st.button("📥 حفظ المرجع للمقارنة", type="primary", key="plc_go",
                             disabled=pv["exists"] and not replace):
                    ok2, res = run_safe(F.import_pl_reference_compare, io.BytesIO(up.getvalue()), up.name, _iso(pf),
                                        _iso(pt), _iso(af), _iso(at_), replace)
                    if ok2:
                        st.success(f"✅ حُفظ مرجع {res['accounts']} بند للفترة {f} → {t}"
                                   + (" (استُبدل المرجع السابق)" if res["replaced"] else "") + ".")
                        refs = F.list_pl_compare_refs()
    else:
        st.info("استيراد المرجع يحتاج صلاحية «مركز استيراد البيانات».")
    if not refs:
        return
    labels = {r[0]: f"{r[1]} → {r[2]}" + (f" (تراكمي {r[3]} → {r[4]})" if r[3] else "") for r in refs}
    rid = st.selectbox("المرجع المعروض", list(labels), format_func=labels.get, key="plc_pick")
    ok, rep = run_safe(F.pl_compare_report, rid)
    if ok:
        render_report(rep, f"plc_{rid}")
    if can("import"):
        with st.expander("🗑️ حذف هذا المرجع"):
            st.caption("يحذف مرجع المقارنة المحدد فقط (بعد نسخة احتياطية). لا يمس أي قيود أو حسابات أو بيانات أخرى.")
            sure = st.checkbox(f"أؤكد حذف مرجع {labels[rid]}", key=f"plc_del_ok_{rid}")
            if st.button("حذف المرجع", key=f"plc_del_{rid}", disabled=not sure):
                ok3, n = run_safe(F.remove_pl_compare_ref, rid)
                if ok3 and n:
                    st.success("تم حذف المرجع.")
                    st.rerun()


def reset_panel(key):
    """🧹 لوحة التصفير الواضحة: «تصفير كامل» (كل شيء) أو «تصفير الحركات فقط» — للمدير، بكلمة مرور التصفير،
    وبعد نسخة احتياطية محلية تلقائية كاملة. key يميز مكان العرض (الإعدادات / تبويب HansaWorld)."""
    st.markdown(
        '<div class="fz-danger"><div class="t">🧹 تصفير بيانات الشركة</div>'
        '<div class="d">قبل أي حذف تُحفظ <b>نسخة احتياطية كاملة تلقائياً</b> في مجلد backups الخاص بالشركة على هذا الجهاز '
        '(يمكن استعادتها من «💾 قاعدة البيانات»). العملية محلية فقط ولا تُرسل أي بيانات.</div>'
        '<ul><li><b>تصفير كامل (بداية على نظيف):</b> كل الأرصدة والحركات والفواتير والسندات والقيود والمرتجعات والتسويات '
        'الجردية وإغلاقات الخزينة، الدفتر العام، الأصناف، العملاء والموردون والمناديب، الأصول، كل مراجع الاستيراد '
        '(HansaWorld وSales Report وP&amp;L)، المرفقات، ملفات التصدير وسجلات الأخطاء المؤقتة، <b>وسجل التدقيق</b>. الترقيم يبدأ من 1.</li>'
        '<li><b>يبقى دائماً:</b> المستخدمون وكلمات المرور (يستمر الدخول)، بيانات الشركة، هيكل دليل الحسابات، '
        'والنسخ الاحتياطية.</li><li><b>تصفير الحركات فقط:</b> المستندات والحركات (يبقى العملاء والموردون والأصناف).</li></ul></div>',
        unsafe_allow_html=True)
    if not U()["is_admin"]:
        st.info("التصفير متاح لمدير النظام فقط.")
        return
    with st.form(f"reset_form_{key}"):
        mode = st.segmented_control("نوع التصفير", ["full", "moves"], required=True, key=f"reset_mode_{key}",
                                    format_func={"full": "🧨 تصفير كامل (كل شيء)", "moves": "🧹 تصفير الحركات فقط"}.get,
                                    default="full")
        c1, c2 = st.columns(2)
        pwd = c1.text_input("كلمة مرور التصفير", type="password", key=f"reset_pwd_{key}")
        phrase = c2.text_input(f"اكتب «{F.FULL_RESET_PHRASE}» للتأكيد (للتصفير الكامل)", key=f"reset_phrase_{key}")
        clear_audit = st.checkbox("مسح سجل التدقيق (إجباري في التصفير الكامل)", key=f"reset_audit_{key}")
        sure = st.checkbox("أؤكد أنني أريد التصفير الآن، وأن النسخة الاحتياطية تكفيني للرجوع", key=f"reset_sure_{key}")
        go = st.form_submit_button("🧹 تصفير الآن (بعد نسخة احتياطية تلقائية)", type="primary", width="stretch")
    if go:
        if not sure:
            st.error("ضع علامة التأكيد أولاً. لم يُحذف شيء.")
            return
        full = mode == "full"
        ok, res = run_safe(F.reset_transactions, pwd, clear_audit or full, full, phrase)
        if ok:
            st.session_state.pop("hw_last", None)
            flash(f"✅ تم {'التصفير الكامل' if full else 'تصفير الحركات'} بعد حفظ النسخة الاحتياطية "
                  f"«{os.path.basename(res['backup'])}» ({sum(res['deleted'].values()):,} سطر محذوف"
                  + (f"، وسُجل التدقيق: {res['audit_cleared']:,} سطر" if res.get("audit_cleared") else "")
                  + (f"، وملفات مؤقتة: {res['temp_files']:,}" if res.get("temp_files") else "") + ").")
            for k in ("sc_cur", "sc_sig", "cv_date", "cv_party", "cv_inv", "stmt_party", "inv_view", "_files"):   # اختيارات قديمة
                st.session_state.pop(k, None)
            st.rerun()


def hansa_import_tab():
    st.markdown("#### 🔁 استيراد HansaWorld الكامل — الملفات الثمانية الخام (أول شيت، بدون أي تعديل يدوي)")
    st.caption("الترتيب: ميزان المراجعة ← العملاء ← الموردون ← حركات الأصناف ← تسعير الأصناف ← السدادات ← المقبوضات ← "
               "دفتر الأستاذ. كل سند قبض/صرف يُوجَّه لخزينته/بنكه الفعلي من دفتر الأستاذ، وفروق الميزان (مصروفات، "
               "تحويلات، عهد، أصول، ضريبة) تُرحَّل بنداً بنداً مقابل حساب «وسيط ترحيل HansaWorld» خارج النقدية للمراجعة.")
    st.caption("المصروفات البيعية (43) والإدارية (5) تُرحَّل من دفتر الأستاذ بتاريخ كل حركة الحقيقي، وإعادة الرفع لا تكررها")
    if not can("import"):
        st.info("الاستيراد يحتاج صلاحية «مركز استيراد البيانات».")
        return
    with F.db() as conn:
        have_until = conn.execute("SELECT MAX(doc_date) FROM hw_import_map WHERE role IN ('customer','supplier')"
                                  ).fetchone()[0]
    if have_until:
        st.info(f"📅 بيانات HansaWorld الموجودة حتى **{have_until}**. لإضافة فترة جديدة ارفع ملفاتها مباشرة **بدون تصفير**: "
                "المستندات وحركات الأصناف الموجودة تُتخطّى بلا تكرار، وتبقى توزيعات السندات وتقسيمات الإشعارات القديمة كما هي، "
                "وتُؤخذ نسخة احتياطية تلقائياً قبل الاستيراد. ارفع ملف تسعير الأصناف الحالي وميزان المراجعة التراكمي حتى "
                "آخر يوم في الفترة.")
    with st.expander("🧹 (اختياري) التصفير الكامل أو للحركات قبل استيراد من البداية — لا يلزم لإضافة فترة جديدة",
                     expanded=not have_until):
        reset_panel("hw")
    st.markdown("##### الخطوة 2: الملفات الثمانية")
    src_mode = st.segmented_control("مصدر الملفات", ["upload", "folder"], default="upload", required=True, key="hw_src",
                                    format_func={"upload": "⬆️ رفع الملفات من الجهاز", "folder": "📁 مجلد على هذا الجهاز"}.get)
    files, names, unknown, folder = {}, {}, [], ""
    if src_mode == "folder":
        folder = st.text_input("📁 مجلد ملفات HansaWorld على هذا الجهاز", value=F.get_setting(HW_FOLDER_SETTING, ""),
                               key="hw_folder", placeholder=r"مثال: H:\بيانات هانزا ورلد\2026-11-25")
        if folder:
            ok, files = run_safe(F.hansa_import.detect_hansa_files, folder.strip())
            files = files if ok else {}
            names = {k: os.path.basename(v) for k, v in files.items()}
    else:
        ups = st.file_uploader("ارفع الملفات الثمانية معاً (أو المتاح منها) — كما صدّرها HansaWorld بدون أي تعديل",
                               type=["xlsx"], accept_multiple_files=True, key="hw_uploads",
                               help="ميزان مراجعه، حركات العملاء بالتفصيل، حركات الموردين بالتفصيل، حركات الاصناف بالتفصيل، "
                                    "تسعير الاصناف، حركات السدادات بالتفصيل، حركات المقبوضات بالتفصيل، دفتر استاذ")
        if ups:
            files, names, unknown = F.hansa_import.match_hansa_sources([(u.name, io.BytesIO(u.getvalue())) for u in ups])
    rows = [(i, desc, names.get(k, "— لم يُرفع"), "✅ جاهز" if k in files else "❌ غير موجود")
            for i, (k, _w, _sh, desc) in enumerate(F.hansa_import.HANSA_FILES, 1)]
    table(pd.DataFrame(rows, columns=["#", "الملف المطلوب", "الملف المرفوع / الموجود", "الحالة"]), height=330)
    if unknown:
        st.warning("ملفات لم يُتعرف عليها (تم تجاهلها): " + "، ".join(unknown))
    missing = [desc for k, _w, _sh, desc in F.hansa_import.HANSA_FILES if k not in files]
    if files and missing:
        st.info("يمكن الاستيراد بالملفات المتاحة؛ الناقص: " + "، ".join(missing) +
                ". للمطابقة الكاملة للخزائن والبنوك يلزم ميزان المراجعة ودفتر الأستاذ.")
    st.markdown("##### الخطوة 3: المعاينة ثم الاستيراد")
    c1, c2, c3 = st.columns([1, 1, 1.2])
    sure = c3.checkbox("أؤكد الاستيراد والترحيل", key="hw_sure")
    run = None
    if c1.button("🔍 معاينة بدون حفظ", key="hw_dry", disabled=not files, width="stretch"):
        run = True
    if c2.button("📥 استيراد وترحيل", key="hw_go", type="primary", disabled=not (files and sure), width="stretch"):
        run = False
    if run is not None:
        if folder:
            F.set_setting(HW_FOLDER_SETTING, folder.strip())
        for f in files.values():   # الملفات المرفوعة تُقرأ من بدايتها في كل تشغيل
            if hasattr(f, "seek"):
                f.seek(0)
        with st.spinner("جارٍ قراءة الملفات الثمانية وترحيلها ومطابقتها... (قد يستغرق دقيقة)"):
            ok, out = run_safe(F.hansa_import.run_hansa_import, dry_run=run, **files)
        if ok:
            st.session_state["hw_last"] = out
            if not run:
                flash("تم استيراد HansaWorld وترحيله ومطابقته (نسخة احتياطية حُفظت قبل التنفيذ).")
    out = st.session_state.get("hw_last")
    if out:
        hansa_results(out)


def hansa_results(out):
    st.divider()
    st.markdown(f"#### {'🔍 نتيجة المعاينة (لم يُحفظ شيء)' if out.get('dry_run') else '✅ نتيجة الاستيراد'} — "
                f"تاريخ الميزان {out.get('as_of', '-')}")
    if out.get("summary"):
        until = out.get("existing_until")
        st.markdown("##### 📊 ملخص الإضافة" + (f" (فوق بيانات حتى {until} — بلا تصفير)" if until else ""))
        table(pd.DataFrame(out["summary"], columns=["البند", "أُضيف", "تُخطّي (موجود مسبقاً)"]),
              qty_cols=["أُضيف", "تُخطّي (موجود مسبقاً)"], height=min(400, 60 + 35 * len(out["summary"])))
        if out.get("backup"):
            st.caption(f"💾 نسخة احتياطية قبل الاستيراد: {out['backup']}")
    st.caption(F.hansa_import.stats_text(out["stats"]))
    if out["problems"]:
        with st.expander(f"⚠️ ملاحظات القراءة والترحيل ({len(out['problems'])})"):
            for p in out["problems"]:
                st.caption("• " + str(p))
    render_report(out["report"], f"hw_recon_{out.get('as_of')}_{int(bool(out.get('dry_run')))}")
    details = out.get("details", {})
    for title, df in details.items():
        with st.expander(f"📋 {title} ({len(df)})"):
            money_cols = [c for c in df.columns if df[c].map(lambda v: isinstance(v, float)).any()]
            table(df, money_cols=money_cols, height=min(460, 60 + 35 * len(df)))
    download_on_demand("تقرير المطابقة الكامل Excel", f"hw_recon_x_{out.get('as_of')}_{int(bool(out.get('dry_run')))}",
                       F.hansa_import.export_reconciliation_xlsx, ".xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       f"hansaworld_reconciliation_{out.get('as_of')}.xlsx", out["report"], details)
    if not out.get("dry_run"):
        code, rows, bal = F.hansa_import.clearing_statement()
        if code:
            with st.expander(f"📒 كشف «وسيط ترحيل HansaWorld» ({code}) — الرصيد {money(bal)} (يُسوّى حتى الصفر)"):
                table(pd.DataFrame(rows, columns=["التاريخ", "المصدر", "البيان", "مدين", "دائن", "الرصيد"]),
                      money_cols=["مدين", "دائن", "الرصيد"], height=420)


def cash_quick_form():
    st.markdown("#### ⚡ إعداد سريع لأرصدة الخزينة والبنوك")
    with F.db() as conn:
        names = F.cash_account_names(conn)
        codes = F.cash_accounts(conn)
    as_of, amounts = F.get_cash_opening()
    with st.form("cash_opening_form"):
        d = st.date_input("تاريخ الأرصدة", date.fromisoformat(as_of) if as_of else date.today(), format="YYYY-MM-DD")
        cols = st.columns(3)
        values = {}
        for i, name in enumerate(names):
            values[name] = cols[i % 3].number_input(f"{name} ({codes.get(name, '-')})", value=float(amounts.get(name, 0.0)),
                                                    step=100.0, format="%.2f", key=f"cash_open_{name}")
        st.caption(f"الإجمالي الحالي بالنموذج: {money(sum(values.values()))} ر.س — يستبدل قيد الأرصدة الافتتاحية السابق.")
        if st.form_submit_button("💾 حفظ أرصدة الخزينة والبنوك", type="primary"):
            ok, _ = run_safe(F.set_cash_opening, d.isoformat(), values)
            if ok:
                flash("تم حفظ الأرصدة الافتتاحية للخزينة والبنوك.")
                st.rerun()
    st.divider()


def import_kind_ui(kind):
    spec = F.IMPORT_KINDS[kind]
    chips = "".join(f'<span class="fz-chip">{html.escape(c)}</span>' for c in spec["columns"])
    st.markdown(f'<div class="fz-card"><h4>{IMPORT_ICONS[kind]} {spec["title"]} من ملف</h4>'
                f'<div style="color:#5b6b82">{html.escape(spec["help"])}</div><div style="margin-top:8px">{chips}</div></div>',
                unsafe_allow_html=True)
    c1, c2, _ = st.columns([1, 1, 2])
    c1.download_button("⬇️ نموذج Excel", build_file(F.write_import_template, ".xlsx", kind),
                       file_name=f"template_{kind}.xlsx", key=f"tplx_{kind}", width="stretch",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    c2.download_button("⬇️ نموذج CSV", build_file(F.write_import_template, ".csv", kind), file_name=f"template_{kind}.csv",
                       key=f"tplc_{kind}", width="stretch", mime="text/csv")
    opts = {}
    if kind == "items":
        a, b = st.columns(2)
        opts["update_existing"] = a.checkbox("تحديث بيانات الأصناف المطابقة (الوحدة، سعر البيع، الباركود، الرصيد الافتتاحي)",
                                             True, key="imp_upd")
        opts["recode_matched"] = b.checkbox("توحيد أكواد الأصناف المطابقة إلى ELH-XXXX (يُحفظ الكود القديم كمرجع)",
                                            False, key="imp_recode")
    else:
        opts["as_of"] = st.date_input("تاريخ الرصيد الافتتاحي", date.today(), key=f"imp_asof_{kind}",
                                      format="YYYY-MM-DD").isoformat()
    up = st.file_uploader("اسحب الملف هنا أو اختره (Excel / CSV)", type=["xlsx", "xls", "csv"], key=f"imp_up_{kind}")
    if not up:
        return
    ok, df = run_safe(_read_upload, up)
    if not ok:
        return
    ok, res = run_safe(F.run_import, kind, df, True, **opts)
    if not ok:
        return
    _import_result(kind, res, preview=True)
    if st.button("✅ تنفيذ الاستيراد والحفظ", type="primary", key=f"imp_go_{kind}"):
        F.backup_database("before_import")
        ok, res = run_safe(F.run_import, kind, df, False, **opts)
        if ok:
            flash("✅ تم الاستيراد: " + F.import_stats_text(res["stats"]))
            st.session_state.pop(f"imp_up_{kind}", None)
            st.rerun()


def _import_result(kind, res, preview):
    stx = res["stats"]
    st.markdown("#### " + ("🔎 معاينة (لم يُحفظ شيء بعد)" if preview else "✅ النتيجة"))
    keys = [k for k in ("rows", "added", "updated", "recoded", "opening_set", "accounts", "duplicates", "bad")
            if k in stx and (stx[k] or k in ("rows", "added"))]
    cols = st.columns(max(len(keys), 1))
    for c, k in zip(cols, keys):
        c.metric(F.IMPORT_STAT_LABELS[k], f"{stx[k]:,}")
    money_keys = [k for k in ("total_debit", "total_credit", "stock_value", "total") if k in stx]
    if money_keys:
        st.caption("   |   ".join(f"{F.IMPORT_STAT_LABELS[k]}: {money(stx[k])} ر.س" for k in money_keys))
    if res["problems"]:
        with st.expander(f"⚠️ ملاحظات ({len(res['problems'])})", expanded=True):
            for p in res["problems"][:200]:
                st.write("• " + p)
    if res["preview"]:
        cols_ = F.import_preview_columns(kind)
        dfp = pd.DataFrame(res["preview"], columns=[c or "-" for c in cols_])
        if "-" in dfp.columns:
            dfp = dfp.drop(columns=["-"])
        table(dfp, money_cols=["مدين (عليه)", "دائن (له)", "الرصيد"], height=min(420, 60 + 35 * len(dfp)))


# ============================================================
# المستخدمون والصلاحيات (للمدير فقط)
# ============================================================
def password_requests_section():
    """طلبات «نسيت كلمة المرور؟»: المدير يعيّن كلمة مرور جديدة مشفرة (مكتمل) أو يرفض (مرفوض)."""
    n = F.pending_password_request_count()
    with st.expander(f"🔑 طلبات إعادة تعيين كلمة المرور — {n} معلق" if n else "🔑 طلبات إعادة تعيين كلمة المرور",
                     expanded=bool(n)):
        only = st.checkbox("المعلقة فقط", True, key="pwreq_only")
        rows = F.list_password_requests(F.PW_REQ_PENDING if only else None)
        if not rows:
            st.caption("لا توجد طلبات.")
            return
        table(pd.DataFrame([(r[0], r[1], r[2], r[5], r[3], r[4], r[8], r[7], r[9]) for r in rows],
                           columns=["رقم", "المستخدم", "الاسم", "وقت الطلب", "ملاحظة المستخدم", "الحالة", "عالجه",
                                    "وقت المعالجة", "ملاحظة المدير"]), reverse=False)
        pend = {r[0]: r for r in rows if r[4] == F.PW_REQ_PENDING}
        if not pend:
            return
        rid = st.selectbox("الطلب", list(pend), format_func=lambda i: f"#{i} — {pend[i][1]} — {pend[i][5]}",
                           key="pwreq_pick")
        c1, c2 = st.columns(2)
        p1 = c1.text_input("كلمة المرور الجديدة", type="password", key=f"pwreq_p1_{rid}")
        p2 = c2.text_input("تأكيد كلمة المرور", type="password", key=f"pwreq_p2_{rid}")
        anote = st.text_input("ملاحظة المدير (اختياري)", key=f"pwreq_n_{rid}")
        b1, b2 = st.columns(2)
        if b1.button("✅ تعيين كلمة المرور وإكمال الطلب", type="primary", key=f"pwreq_ok_{rid}"):
            ok_r, msg = run_safe(F.resolve_password_request, rid, True, p1, p2, anote)
            if ok_r:
                flash(msg + " أبلغ المستخدم بكلمة المرور الجديدة بطريقة آمنة.")
                st.rerun()
        if b2.button("⛔ رفض الطلب", key=f"pwreq_no_{rid}"):
            ok_r, msg = run_safe(F.resolve_password_request, rid, False, "", "", anote)
            if ok_r:
                flash(msg)
                st.rerun()


def page_users():
    header("👤 المستخدمون والصلاحيات")
    if not U()["is_admin"]:
        st.error("هذه الصفحة لمدير النظام فقط.")
        return
    password_requests_section()
    users = F.list_users()
    df = pd.DataFrame([(u[1], u[2], "مدير" if u[3] else "مستخدم", "نشط" if u[4] else "موقوف", u[6] or "-",
                        "مقفل مؤقتاً" if u[8] else "") for u in users],
                      columns=["اسم المستخدم", "الاسم", "النوع", "الحالة", "آخر دخول", "قفل"])
    table(df)
    ids = {u[0]: u for u in users}
    uid = st.selectbox("المستخدم", [None] + list(ids), format_func=lambda v: "➕ مستخدم جديد" if v is None else
                       f"✏️ {ids[v][1]} - {ids[v][2]}", key="usr_pick")
    rec = ids.get(uid)
    sfx = uid or "new"
    perms_now = set((rec[5] or "").split(",")) if rec else set()
    c1, c2 = st.columns(2)
    uname = c1.text_input("اسم المستخدم (إنجليزي)", rec[1] if rec else "", key=f"usr_u_{sfx}")
    full = c2.text_input("الاسم الكامل", rec[2] if rec else "", key=f"usr_f_{sfx}")
    c1, c2 = st.columns(2)
    pw = c1.text_input("كلمة المرور" + (" (اتركها فارغة لعدم التغيير)" if rec else ""), type="password", key=f"usr_p_{sfx}")
    pw2 = c2.text_input("تأكيد كلمة المرور", type="password", key=f"usr_p2_{sfx}")
    c1, c2 = st.columns(2)
    is_admin = c1.checkbox("مدير النظام (كل الصلاحيات)", bool(rec[3]) if rec else False, key=f"usr_a_{sfx}")
    active = c2.checkbox("نشط", bool(rec[4]) if rec else True, key=f"usr_act_{sfx}")
    chosen = []
    if not is_admin:
        st.markdown("**الصلاحيات**")
        for key, label in F.PERMISSIONS:
            on = st.checkbox(label, key in perms_now, key=f"usr_perm_{sfx}_{key}")
            if on:
                chosen.append(key)
                if key in F.SUB_PERMISSIONS:
                    if key == "dashboard":
                        st.caption("البطاقات التي يراها هذا المستخدم في لوحة المؤشرات:")
                    cols = st.columns(3)
                    for i, (sk, sl) in enumerate(F.SUB_PERMISSIONS[key]):
                        default = sk in perms_now or (not any(s in perms_now for s, _ in F.SUB_PERMISSIONS[key])
                                                      and not sk.endswith(".discount_cancel"))   # الحساسة لا تُمنح تلقائياً
                        if cols[i % 3].checkbox(sl, default, key=f"usr_perm_{sfx}_{sk}"):
                            chosen.append(sk)
    b1, b2, b3 = st.columns(3)
    no_cards = not is_admin and "dashboard" in chosen and not any(k in chosen for k, _ in F.DASH_CARDS)
    if no_cards:
        st.warning("اختر بطاقة واحدة على الأقل للوحة المؤشرات، أو ألغِ صلاحية اللوحة نفسها.")
    if b1.button("💾 حفظ المستخدم", type="primary", key=f"usr_save_{sfx}", disabled=no_cards):
        ok, msg = run_safe(F.save_user_account, uid, uname, full, pw, pw2, is_admin, active, chosen, U()["user_id"])
        if ok:
            flash(msg + " تسري الصلاحيات من الدخول التالي للمستخدم.")
            st.rerun()
    if rec and rec[8] and b2.button("🔓 فك القفل", key=f"usr_unlock_{sfx}"):
        with F.db() as conn:
            conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE user_id=?", (uid,))
        flash("تم فك قفل المستخدم.")
        st.rerun()
    if rec and rec[1] != F.main_admin_user():
        confirm = b3.checkbox("تأكيد الحذف", key=f"usr_delc_{sfx}")
        if b3.button("🗑️ حذف المستخدم", disabled=not confirm, key=f"usr_del_{sfx}"):
            ok, name = run_safe(F.delete_user_account, uid, U()["user_id"])
            if ok:
                flash(f"تم حذف المستخدم {name}.")
                st.session_state.pop("usr_pick", None)
                st.rerun()


# ============================================================
# الإعدادات: الترقيم التسلسلي، حسابات قيد الخصم، النسخ الاحتياطي
# ============================================================
def _restore_db(data):
    F.restore_database(data)


def db_file_action(fn, failed):
    """ينفذ نسخاً/استعادة لقاعدة البيانات: أي عطل يُسجل بتتبعه الكامل في سجل الأخطاء المحلي، ويظهر للمستخدم السبب
    المفهوم بلغة الواجهة مع الرقم المرجعي. يرجع (نجح، النتيجة)."""
    try:
        return True, fn()
    except F.UserError as e:
        st.error(str(e))
        return False, None
    except Exception as e:  # noqa: BLE001
        ref = F.log_error(e, f"db_file_action: {getattr(fn, '__name__', '')}")
        if isinstance(e, F.TursoConnectError):
            why = "تعذّر الاتصال بقاعدة Turso. تحقق من الإنترنت وإعدادات Turso ثم أعد المحاولة."
        elif isinstance(e, sqlite3.OperationalError) and "locked" in str(e):
            why = "قاعدة البيانات مشغولة أو مقفلة مؤقتاً، أعد المحاولة بعد لحظات."
        elif isinstance(e, PermissionError):
            why = "لا توجد صلاحية للكتابة في مجلد بيانات الشركة، أو الملف مفتوح في برنامج آخر."
        elif getattr(e, "errno", None) == errno.ENOSPC or "disk is full" in str(e):
            why = "لا توجد مساحة كافية على القرص."
        else:
            why = "التفاصيل في سجل الأخطاء المحلي."
        st.error(f"{L(failed)} {L(why)} {L('رقم مرجعي للدعم')}: {ref}")
        return False, None


def _save_backup_here():
    """نسخة دائمة في مجلد backups للشركة (لا exports الذي يُنظَّف أسبوعياً) ثم فتح المجلد."""
    path = F.backup_database("manual")
    if not path:
        raise F.UserError("لا توجد قاعدة بيانات لنسخها بعد.")
    with open(path, "rb") as fh:
        data = fh.read()
    if not os.environ.get("ELHAGRY_NO_AUTO_OPEN"):
        try:   # المجلد لا ملف ‎.db نفسه: لا يوجد برنامج في ويندوز يفتح هذا النوع
            os.startfile(os.path.dirname(os.path.abspath(path)))  # noqa: S606
        except OSError as e:   # النسخة محفوظة فعلاً ومسارها معروض
            F.log_error(e, "open backups folder")
    return dict(data=data, path=os.path.abspath(path))


def _prepare_backup_download():
    return dict(data=build_file(_copy_db, ".db"), path=None)


def backup_panel():
    local = can_open_locally()
    c1, c2 = st.columns(2)
    if c1.button("💾 حفظ نسخة احتياطية وفتح مجلدها" if local else "⚙️ تجهيز نسخة احتياطية للتنزيل",
                 key="prep_dbbackup", width="stretch"):
        st.session_state.pop("_db_backup", None)
        ok, res = db_file_action(_save_backup_here if local else _prepare_backup_download,
                                 "تعذّر إنشاء النسخة الاحتياطية.")
        if ok:
            st.session_state["_db_backup"] = dict(res, name=f"elhagry_backup_{datetime.now():%Y%m%d_%H%M%S}.db")
    res = st.session_state.get("_db_backup")
    if not res:
        return
    c2.download_button("⬇️ تنزيل النسخة الاحتياطية", res["data"], file_name=res["name"],
                       mime="application/octet-stream", key="dl_dbbackup", width="stretch")
    if res["path"]:
        st.success("✅ تم حفظ النسخة الاحتياطية على هذا الجهاز. لاستعادتها ارفع الملف في الخانة بالأسفل.")
        st.code(res["path"], language=None)
    else:
        st.success("✅ النسخة الاحتياطية جاهزة. اضغط زر التنزيل لحفظها على جهازك.")


def company_form():
    st.caption("هذه البيانات القانونية تظهر على الفواتير الضريبية والإشعارات المطبوعة فقط؛ هوية البرنامج «نظام الحاجري المالي» منفصلة.")
    info = F.company_info()
    labels = dict(company_name="اسم المنشأة (عربي)", company_name_en="Company Name (EN)", vat_number="الرقم الضريبي",
                  cr_number="السجل التجاري", address="العنوان (عربي)", address_en="Address (EN)", bank_name="البنك",
                  iban="رقم الآيبان IBAN", phone="الهاتف", rep_name="اسم المندوب الافتراضي")
    with st.form("company_form"):
        vals = {}
        keys = list(labels)
        for i in range(0, len(keys), 2):
            cols = st.columns(2)
            for c, k in zip(cols, keys[i:i + 2]):
                if k == "rep_name":
                    opts = [""] + F.rep_names(include=info.get(k) or None)
                    vals[k] = c.selectbox(labels[k], opts, index=opts.index(info.get(k) or ""), key=f"comp_{k}",
                                          format_func=lambda x: x or "— بدون —")
                else:
                    vals[k] = c.text_input(labels[k], info.get(k) or "", key=f"comp_{k}")
        if st.form_submit_button("💾 حفظ بيانات المنشأة", type="primary"):
            ok, _ = run_safe(F.save_company_info, vals)
            if ok:
                flash("تم حفظ بيانات المنشأة المصدرة للفواتير.")
                st.rerun()


def page_settings():
    header("⚙️ بيانات الشركة والإعدادات")
    with F.db() as conn:
        comp = conn.execute("SELECT company_name, cr_number, vat_number, phone, address FROM company_profile WHERE id=1").fetchone()
        seqs = conn.execute("SELECT name, label, prefix, next_value, width FROM sequences ORDER BY rowid").fetchall()
    if comp:
        st.markdown(f"**{comp[0]}**  \nالسجل التجاري: {comp[1]}   |   الرقم الضريبي: {comp[2]}   |   الهاتف: {comp[3]}  \n{comp[4]}")
    if not U()["is_admin"]:
        return
    t0, t1, t2, t3, t4, t5 = st.tabs(["🏢 المنشأة المصدرة للفواتير", "🔢 الترقيم التسلسلي", "🏷️ حسابات قيد الخصم اللاحق",
                                      "💾 قاعدة البيانات", "🩺 فحص سلامة البيانات", "🧹 التصفير الكامل"])
    with t4:
        integrity_tab()
    with t5:
        reset_panel("settings")
    with t0:
        company_form()
    with t1:
        st.caption("كل تسلسل مستقل (فواتير المبيعات، المشتريات، إشعارات الخصم، العملاء، الموردين، الأصناف).")
        for name, label, prefix, nxt, width in seqs:
            c1, c2, c3, c4, c5 = st.columns([3, 2, 2, 2, 2])
            c1.markdown(f"**{label}**")
            p = c2.text_input("البادئة", prefix, key=f"seq_p_{name}")
            n = c3.number_input("الرقم التالي", 1, 10**9, int(nxt), key=f"seq_n_{name}")
            w = c4.number_input("عدد الأرقام", 1, 12, int(width), key=f"seq_w_{name}")
            if c5.button("حفظ", key=f"seq_s_{name}"):
                ok, _ = run_safe(F.update_sequence, name, p, int(n), int(w))
                if ok:
                    flash(f"تم تحديث تسلسل {label}.")
                    st.rerun()
    with t2:
        with F.db() as conn:
            cur = F.disc_accounts(conn)
            accs = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                "ORDER BY account_code").fetchall()
        anames = dict(accs)
        codes = list(anames)
        chosen = {}
        for key, (_, label) in F.DISC_ACCOUNT_DEFAULTS.items():
            chosen[key] = st.selectbox(label, codes, index=codes.index(cur[key]) if cur[key] in codes else None,
                                       format_func=lambda c: f"{c} - {anames[c]}", key=f"dacc_{key}")
        if st.button("💾 حفظ وإعادة ترحيل قيود الخصم", type="primary", key="dacc_save"):
            if any(v is None for v in chosen.values()):
                st.error("اختر كل الحسابات.")
            else:
                ok, _ = run_safe(F.set_disc_accounts, chosen)
                if ok:
                    flash("تم حفظ الحسابات وإعادة بناء القيود الآلية.")
                    st.rerun()
    with t3:
        if F.using_turso():
            st.success("🟢 البيانات محفوظة بشكل دائم على Turso (السحابة)، ونسخة طبق الأصل محلية للقراءة السريعة.")
        elif ON_STREAMLIT_CLOUD:
            st.warning("تنبيه: ملفات Streamlit Cloud مؤقتة؛ قد تُفقد البيانات عند إعادة تشغيل التطبيق أو تحديثه. "
                       "نزّل نسخة احتياطية بانتظام، واستعدها من هنا عند الحاجة.")
        st.caption(f"قاعدة البيانات النشطة: {os.path.basename(F.DB_FILE)}" + (" (Turso)" if F.using_turso() else ""))
        backup_panel()
        up = st.file_uploader("استعادة قاعدة بيانات (ملف ‎.db)", type=["db", "sqlite", "sqlite3"], key="db_restore")
        if up:
            confirm = st.checkbox("أؤكد استبدال البيانات الحالية بالملف المرفوع (تُحفظ نسخة من الحالية تلقائياً)",
                                  key="db_restore_c")
            if st.button("♻️ استعادة", disabled=not confirm, type="primary", key="db_restore_go"):
                ok, _ = db_file_action(lambda: _restore_db(up.getvalue()),
                                       "لم تتم الاستعادة وبقيت البيانات الحالية كما هي.")
                if ok:
                    st.session_state.clear()
                    flash("تمت الاستعادة. سجّل الدخول مرة أخرى.", "success")
                    st.rerun()


def integrity_tab():
    st.caption("مراجعة محاسبية ومخزنية شاملة (قراءة فقط): توازن القيود، الفواتير مقابل بنودها والضريبة، المسدد مقابل السندات، "
               "أرصدة المخزون مقابل الحركات، الأرقام المكررة والمراجع المفقودة.")
    if st.button("🩺 تشغيل الفحص", type="primary", key="integ_run"):
        ok, res = run_safe(F.integrity_check)
        if ok:
            st.session_state["_integ"] = res
    res = st.session_state.get("_integ")
    if not res:
        return
    errs = sum(1 for r in res if r[0] == "خطأ")
    warns = sum(1 for r in res if r[0] == "تنبيه")
    m = st.columns(3)
    m[0].metric("أخطاء", errs)
    m[1].metric("تنبيهات", warns)
    m[2].metric("فحوص سليمة", len(res) - errs - warns)
    icon = {"خطأ": "✖ خطأ", "تنبيه": "⚠ تنبيه", "سليم": "✔ سليم"}
    table(pd.DataFrame([(icon[a], b, c, d or "", e or "") for a, b, c, d, e in res],
                       columns=["النتيجة", "المجال", "الفحص", "العدد", "أمثلة"]), height=480)
    c1, c2 = st.columns(2)
    if c1.button("🛠️ إعادة احتساب أرصدة وتكلفة المخزون", key="integ_fix_inv"):
        if run_safe(F.repair_inventory)[0]:
            st.session_state["_integ"] = F.integrity_check()
            flash("تم إعادة احتساب المخزون (مع نسخة احتياطية قبلها).")
            st.rerun()
    if c2.button("🛠️ إعادة احتساب المسدد وحالة الفواتير", key="integ_fix_paid"):
        if run_safe(F.repair_invoice_paid)[0]:
            st.session_state["_integ"] = F.integrity_check()
            flash("تم إعادة احتساب المسدد وحالة الفواتير (مع نسخة احتياطية قبلها).")
            st.rerun()


def _copy_db(path):
    F.copy_database(path)


# ============================================================
# 📚 الدفتر العام (الترحيل الآلي) والقوائم المالية
# ============================================================
def page_ledger():
    header("📚 الدفتر العام والقوائم المالية")
    ok, _ = run_safe(F.sync_ledger)
    ok, stt = run_safe(F.ledger_status)
    if not ok:
        return
    m = st.columns(4)
    m[0].metric("قيود الترحيل الآلي", f"{stt['auto_entries']:,}")
    m[1].metric("قيود يومية (يدوي + خصم لاحق)", f"{stt['manual_entries']:,}")
    m[2].metric("إجمالي المدين = الدائن", money(stt["debit"]))
    m[3].metric("حالة الدفتر", "متوازن ✓" if stt["balanced"] else "غير متوازن ⚠")
    if stt["pending"]:
        st.info(f"{stt['pending']} مستند بانتظار الترحيل (يُرحَّل تلقائياً).")
    if stt["last_error"]:   # التفاصيل التقنية (قد تتضمن أسماء جداول/أعمدة) لمدير النظام فقط
        st.error(f"آخر خطأ ترحيل: {stt['last_error']}" if U()["is_admin"] else
                 "تعذّر ترحيل بعض المستندات للدفتر العام (يُعاد المحاولة تلقائياً). أبلغ مدير النظام.")
    if abs(stt["suspense_balance"]) > 0.005:
        st.warning(f"رصيد في الحساب المعلق {stt['suspense_code']}: {money(stt['suspense_balance'])} — سندات على خزينة/حساب "
                   "غير معرّف بالدليل. عرّف الحساب ثم أعد الترحيل.")
    with st.expander("📊 القيود الآلية حسب نوع المستند", expanded=False):
        table(pd.DataFrame(stt["by_source"], columns=["المصدر", "عدد القيود", "إجمالي المدين"]), money_cols=["إجمالي المدين"])
        st.caption(f"آخر إعادة ترحيل شاملة: {stt['rebuilt_at'] or '-'}. كل مستند يُرحَّل لحظة حفظه أو تعديله أو حذفه، "
                   "داخل نفس المعاملة.")
    if U()["is_admin"]:
        c1, c2 = st.columns(2)
        if c1.button("♻️ إعادة ترحيل كل المستندات", key="gl_rebuild", width="stretch"):
            if run_safe(F.rebuild_ledger)[0]:
                with F.db() as conn:
                    F.audit_event(conn, F.ACT_EVENT, "الدفتر العام", "إعادة ترحيل شاملة")
                flash("تمت إعادة ترحيل كل المستندات.")
                st.rerun()
        with c2.popover("⚙️ حسابات الترحيل الآلي", width="stretch"):
            with F.db() as conn:
                cur = F.gl_accounts(conn)
                accs = conn.execute("SELECT account_code, account_name FROM chart_of_accounts WHERE COALESCE(is_group,0)=0 "
                                    "ORDER BY account_code").fetchall()
            names = dict(accs)
            codes = list(names)
            chosen = {}
            for key, (_d, label, _t, _p) in F.GL_ACCOUNT_DEFAULTS.items():
                chosen[key] = st.selectbox(label, codes, index=codes.index(cur[key]) if cur.get(key) in codes else None,
                                           format_func=lambda c: f"{c} - {names[c]}", key=f"glacc_{key}")
            if st.button("💾 حفظ وإعادة الترحيل", type="primary", key="glacc_save"):
                if run_safe(F.set_gl_accounts, {k: v for k, v in chosen.items() if v})[0]:
                    flash("تم حفظ الحسابات وإعادة ترحيل كل المستندات.")
                    st.rerun()
    keys = [k for k in ("bs", "gl_tb", "gl_pl", "gl_recon", "gl_journal") if can_report(k)]
    if not keys:
        return
    st.divider()
    key = st.radio("القائمة", keys, format_func=lambda k: F.REPORT_INDEX[k][0], horizontal=True, key="gl_rep_key",
                   label_visibility="collapsed")
    d1, d2 = date_range("gl", start=date(date.today().year, 1, 1))
    if d1 > d2:
        return
    ok, rep = run_cached(F.run_report, key, dict(d_from=d1, d_to=d2))
    if ok:
        docs = getattr(rep, "docs", None)
        render_report(rep, f"{key}_{d1}_{d2}", quick_view=[gl_doc_step(x) for x in docs] if docs else None)


# ============================================================
# 📑 القوائم المالية الخمس وفق المعايير الدولية (IFRS / IAS)
# ============================================================
FS_ICONS = {"sfp": "🏛️", "pl": "📈", "cf": "💧", "soce": "🧾", "notes": "📝"}
FS_TABS = {"sfp": "🏛️ المركز المالي", "pl": "📈 الدخل والدخل الشامل", "cf": "💧 التدفقات النقدية",
           "soce": "🧾 التغيرات في حقوق الملكية", "notes": "📝 الإيضاحات والسياسات"}


def _fs_num(v):
    """رقم بأسلوب القوائم المالية: السالب بين قوسين."""
    if v is None:
        return ""
    if abs(v) < 0.005:
        return "-"
    return f"({abs(v):,.2f})" if v < 0 else f"{v:,.2f}"


def _fs_cell(v):
    return f'<td class="v{" neg" if v is not None and v < -0.004 else ""}">{_fs_num(v)}</td>'


def _fs_badge(ok, yes, no):
    return f'<span class="fz-badge {"ok" if ok else "bad"}">{html.escape(yes if ok else no)}</span>'


def _fs_head(key, checks_html=""):
    _, ar, en, std, desc = F.STATEMENT_INFO[key]
    st.markdown(f'<div class="fz-fs-head"><div class="ar">{FS_ICONS[key]} {html.escape(ar)}</div>'
                f'<div class="en">{html.escape(en)}</div><span class="std">{html.escape(std)}</span>'
                f'<div class="desc">{html.escape(desc)}</div>'
                + (f'<div class="chk">{checks_html}</div>' if checks_html else "") + "</div>", unsafe_allow_html=True)


def _fs_table(lines, cur_h, pri_h=None):
    """قائمة (المركز المالي / الدخل / التدفقات) كجدول HTML: البند بالعربي والإنجليزي، الإيضاح، الحالية، المقارنة."""
    th = (f'<tr><th>البند <span style="opacity:.75;font-weight:600">/ Line item</span></th><th>إيضاح</th>'
          f'<th class="v">{html.escape(cur_h)}</th>' + (f'<th class="v">{html.escape(pri_h)}</th>' if pri_h else "") + "</tr>")
    out = [f'<div class="fz-fs-wrap"><table class="fz-fs"><thead>{th}</thead><tbody>']
    for ln in lines:
        style = ln["style"]
        if style == "item" and ln.get("cats") is not None and abs(ln["cur"] or 0) < 0.005 and abs(ln.get("pri") or 0) < 0.005 \
                and ln.get("cats"):
            continue   # بند بلا رصيد في الفترتين
        label = f'{html.escape(ln["label"])}<span class="en">{html.escape(ln["en"])}</span>'
        note = f'<span>{ln["note"]}</span>' if ln.get("note") else ""
        if style in ("head", "subhead"):
            out.append(f'<tr class="{style}"><td colspan="{4 if pri_h else 3}">{label}</td></tr>')
            continue
        out.append(f'<tr class="{style}"><td>{label}</td><td class="n">{note}</td>{_fs_cell(ln["cur"])}'
                   + (_fs_cell(ln.get("pri")) if pri_h else "") + "</tr>")
    out.append("</tbody></table></div>")
    st.markdown("".join(out), unsafe_allow_html=True)


def _fs_accounts(fs, key, d1, d2):
    """تفاصيل حسابات بنود القائمة + 👁️ لفتح كشف الحساب في نافذة المعاينة دون مغادرة الصفحة."""
    notes = [n for n in fs["notes"] if n["stmt"] == key]
    rows, steps = [], []
    for nt in notes:
        for code, name, cur, pri in nt["rows"]:
            rows.append((nt["no"], nt["title"], code, name, cur, pri))
            steps.append({"t": "account", "code": code, "a": d1, "b": d2})
    if not rows:
        st.caption("لا توجد حسابات بأرصدة في هذه القائمة للفترة المختارة.")
        return
    df = pd.DataFrame(rows, columns=["إيضاح", "البند", "رقم الحساب", "اسم الحساب", "الفترة الحالية", "المقارنة"])
    table(df, money_cols=["الفترة الحالية", "المقارنة"], height=min(460, 60 + 35 * len(df)), quick_view=steps,
          qv_key=f"fs_acc_{key}")


def _fs_export(fs, key, d1, d2):
    rep = F.statement_report(fs, key)
    c1, c2 = st.columns(2)
    with c1:
        download_on_demand("Excel", f"fsx_{key}_{d1}_{d2}", F.export_report_xlsx, ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"ifrs_{key}_{d2}.xlsx", rep)
    with c2:
        download_on_demand("PDF", f"fsp_{key}_{d1}_{d2}", F.build_report_pdf, ".pdf", "application/pdf",
                           f"ifrs_{key}_{d2}.pdf", rep)


def _fs_overview(fs):
    ch = fs["checks"]
    kpi = {
        "sfp": ("إجمالي الأصول", money(ch["total_assets"]), "ok" if ch["balanced"] else "bad"),
        "pl": ("صافي ربح الفترة", _fs_num(ch["profit"]), "ok" if ch["profit"] >= 0 else "bad"),
        "cf": ("صافي التغير في النقد", _fs_num(ch["cash"]["net"]), "ok" if ch["cash_reconciled"] else "bad"),
        "soce": ("حقوق الملكية في النهاية", _fs_num(ch["equity"]), "ok" if ch["equity_reconciled"] else "bad"),
        "notes": ("عدد الإيضاحات", f"{len(fs['policies']) + len(fs['notes'])}", ""),
    }
    cards = []
    for key, ar, en, std, desc in F.STATEMENTS:
        k, v, tone = kpi[key]
        cards.append(f'<div class="fz-fs-card"><div class="ic">{FS_ICONS[key]}</div><div class="ar">{html.escape(ar)}</div>'
                     f'<div class="en">{html.escape(en)}</div><span class="std">{html.escape(std)}</span>'
                     f'<div class="desc">{html.escape(desc)}</div>'
                     f'<div class="kpi"><span class="k">{html.escape(k)}</span><span class="v {tone}">{html.escape(v)}</span>'
                     f'</div></div>')
    st.markdown(f'<div class="fz-fs-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def page_ifrs():
    header("📑 القوائم المالية الخمس (IFRS / IAS)")
    st.caption("قوائم مالية كاملة وفق المعايير الدولية للتقرير المالي المعتمدة في المملكة العربية السعودية (SOCPA)، "
               "محسوبة لحظياً من الدفتر العام (القيود اليدوية + الترحيل الآلي لكل المستندات). "
               "المقارنة: الفترة المماثلة من السنة السابقة، وللمركز المالي نهاية اليوم السابق لبداية الفترة.")
    d1, d2 = date_range("ifrs", start=date(date.today().year, 1, 1))
    if d1 > d2:
        return
    ok, fs = run_cached(F.ifrs_statements, d1, d2)
    if not ok:
        return
    ch = fs["checks"]
    _fs_overview(fs)
    tabs = st.tabs([FS_TABS[k] for k, *_ in F.STATEMENTS])
    pa, pb = fs["prior"]
    with tabs[0]:
        _fs_head("sfp", _fs_badge(ch["balanced"], "متوازنة ✓ الأصول = حقوق الملكية + المطلوبات",
                                  "غير متوازنة ⚠ راجع حالة الترحيل ومطابقة الدفتر العام"))
        _fs_table(fs["sfp"], f"في {d2}", f"في {fs['prior_position']}")
        with st.expander("👁️ حسابات بنود المركز المالي (انقر العين لكشف الحساب)"):
            _fs_accounts(fs, "sfp", "0000-01-01", d2)
        _fs_export(fs, "sfp", d1, d2)
    with tabs[1]:
        _fs_head("pl", _fs_badge(True, "العرض حسب الوظيفة (IAS 1.103)", ""))
        _fs_table(fs["pl"], f"من {d1} إلى {d2}", f"من {pa} إلى {pb}")
        with st.expander("👁️ حسابات بنود الربح أو الخسارة (انقر العين لكشف الحساب)"):
            _fs_accounts(fs, "pl", d1, d2)
        _fs_export(fs, "pl", d1, d2)
    with tabs[2]:
        _fs_head("cf", _fs_badge(ch["cash_reconciled"], "مطابقة ✓ صافي التغير = حركة حسابات النقدية في الدفتر",
                                 "غير مطابقة ⚠ راجع تصنيف الحسابات"))
        _fs_table(fs["cf"], f"من {d1} إلى {d2}")
        st.caption("الطريقة غير المباشرة (IAS 7.18b): يبدأ من الربح قبل الزكاة ويُسوّى بالبنود غير النقدية والتغير في "
                   "رأس المال العامل. النقد وما في حكمه = حسابات فرع النقدية بالصندوق والبنوك في الدليل.")
        _fs_export(fs, "cf", d1, d2)
    with tabs[3]:
        _fs_head("soce", _fs_badge(ch["equity_reconciled"], "مطابقة ✓ رصيد النهاية = حقوق الملكية في المركز المالي",
                                   "غير مطابقة ⚠"))
        heads = "".join(f'<th class="v">{html.escape(c)}</th>' for c in fs["soce_cols"])
        body = []
        for r in fs["soce"]:
            body.append(f'<tr class="{r["style"]}"><td>{html.escape(r["label"])}<span class="en">{html.escape(r["en"])}</span>'
                        f'</td>{"".join(_fs_cell(v) for v in r["vals"])}</tr>')
        st.markdown(f'<div class="fz-fs-wrap"><table class="fz-fs soce"><thead><tr><th>البيان / Description</th>{heads}'
                    f'</tr></thead><tbody>{"".join(body)}</tbody></table></div>', unsafe_allow_html=True)
        st.caption("الأرباح المبقاة في بداية الفترة تشمل أرباح الفترات السابقة غير المقفلة بعد في الدفتر العام.")
        _fs_export(fs, "soce", d1, d2)
    with tabs[4]:
        _fs_head("notes")
        n1, n2, n3, n4 = st.tabs(["📘 السياسات المحاسبية", "🔢 إيضاحات البنود", "⚖️ ميزان المراجعة", "📜 كشف حساب"])
        with n1:
            for i, (title, std_, paras) in enumerate(fs["policies"], 1):
                items = "".join(f"<li>{html.escape(p)}</li>" for p in paras)
                st.markdown(f'<div class="fz-policy"><span class="t">{i}. {html.escape(title)}</span>'
                            f'<span class="s">{html.escape(std_)}</span><ul>{items}</ul></div>', unsafe_allow_html=True)
        with n2:
            if not fs["notes"]:
                st.caption("لا توجد بنود بأرصدة للفترة المختارة.")
            for nt in fs["notes"]:
                with st.expander(f"إيضاح {nt['no']}: {nt['title']} — {_fs_num(nt['cur'])} ر.س"):
                    steps = [{"t": "account", "code": c, "a": "0000-01-01" if nt["stmt"] == "sfp" else d1, "b": d2}
                             for c, *_ in nt["rows"]]
                    table(pd.DataFrame(nt["rows"], columns=["رقم الحساب", "اسم الحساب", "الفترة الحالية", "المقارنة"]),
                          money_cols=["الفترة الحالية", "المقارنة"], height=min(380, 60 + 35 * len(nt["rows"])),
                          quick_view=steps, qv_key=f"fs_note_{nt['no']}")
            with st.expander("🗂️ ملحق: تصنيف كل حساب إلى بنود القوائم (للمراجعة)"):
                table(pd.DataFrame(fs["mapping"], columns=["رقم الحساب", "اسم الحساب", "البند في القوائم المالية"]),
                      height=380, quick_view=[{"t": "account", "code": c, "a": d1, "b": d2} for c, *_ in fs["mapping"]],
                      qv_key="fs_mapping")
                st.caption("التصنيف ببادئة كود الحساب في الدليل (وحقوق الملكية والزكاة بالاسم). لدليل مختلف يمكن تعديل "
                           f"البادئات من الإعداد «{F.IFRS_MAP_SETTING}».")
            _fs_export(fs, "notes", d1, d2)
        with n3:
            ok, rep = run_cached(F.run_report, "gl_tb", dict(d_from=d1, d_to=d2))
            if ok:
                render_report(rep, f"ifrs_tb_{d1}_{d2}")
        with n4:
            with F.db() as conn:
                accs = conn.execute("SELECT account_code, account_name FROM chart_of_accounts ORDER BY account_code").fetchall()
            names = dict(accs)
            code = st.selectbox("الحساب", list(names), index=None, format_func=lambda c: f"{c} - {names[c]}",
                                key="ifrs_stmt_acc", placeholder="اختر حساباً لعرض كشفه من الدفتر العام")
            if code:
                _account_statement_view(code, d1, d2, f"ifrs_{code}")


def _account_statement_view(code, d1, d2, key):
    """كشف حساب من الدفتر العام (يشمل فروع الحساب التجميعي) مع التصدير."""
    ok, s = run_safe(F.gl_account_statement, code, d1, d2)
    if not ok:
        return
    m = st.columns(4)
    m[0].metric("رصيد أول المدة", _fs_num(s["opening"]))
    m[1].metric("حركة مدين", money(s["debit"]))
    m[2].metric("حركة دائن", money(s["credit"]))
    m[3].metric("رصيد آخر المدة", _fs_num(s["closing"]))
    cols = ["التاريخ", "المرجع", "المصدر", "الحساب", "البيان", "مدين", "دائن", "الرصيد"]
    table(pd.DataFrame(s["rows"], columns=cols), money_cols=["مدين", "دائن", "الرصيد"], height=min(460, 60 + 35 * len(s["rows"])),
          quick_view=[gl_doc_step(x) for x in s["docs"]], qv_key=f"acst_{key}")
    rep = F.Report(f"كشف حساب {s['code']} - {s['name']}", [(c, "m" if c in ("مدين", "دائن", "الرصيد") else "t") for c in cols],
                   s["rows"], ("الإجمالي", "", "", "", "", s["debit"], s["credit"], s["closing"]),
                   [f"رصيد أول المدة: {_fs_num(s['opening'])}"], f"من {d1} إلى {d2}")
    c1, c2 = st.columns(2)
    with c1:
        download_on_demand("Excel", f"acx_{key}_{d1}_{d2}", F.export_report_xlsx, ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"account_{code}.xlsx", rep)
    with c2:
        download_on_demand("PDF", f"acp_{key}_{d1}_{d2}", F.build_report_pdf, ".pdf", "application/pdf",
                           f"account_{code}.pdf", rep)


# ============================================================
# 🧭 التخطيط المالي: التدفق النقدي، الموازنة، العمولات، الائتمان
# ============================================================
def page_planning():
    header("🧭 التخطيط المالي والائتمان")
    t1, t2, t3, t4 = st.tabs(["💧 توقع التدفق النقدي", "🎯 الموازنة التقديرية", "💼 عمولات المناديب", "🛡️ حدود الائتمان"])
    with t1:
        c1, c2, c3 = st.columns(3)
        to = c1.date_input("حتى تاريخ", date.today() + timedelta(days=90), key="cf_to", format="YYYY-MM-DD")
        gran = c2.selectbox("التجميع", ["شهري", "أسبوعي"], key="cf_gran")
        view = c3.selectbox("العرض", ["التوقع المجمع", "الفواتير المفتوحة بالاستحقاق"], key="cf_view")
        key = "cf_forecast" if view == "التوقع المجمع" else "due_inv"
        ok, rep = run_cached(F.run_report, key, dict(d_to=to.isoformat(), group="month" if gran == "شهري" else "day"))
        if ok:
            if key == "cf_forecast" and rep.rows:
                low = min(r[5] for r in rep.rows)
                m = st.columns(3)
                m[0].metric("تحصيلات متوقعة", money(sum(r[1] for r in rep.rows)))
                m[1].metric("مدفوعات متوقعة", money(sum(r[2] + r[3] for r in rep.rows)))
                m[2].metric("أدنى رصيد نقدي متوقع", money(low), delta="عجز" if low < 0 else None, delta_color="inverse")
            render_report(rep, f"{key}_{to}_{gran}", key=key)
    with t2:
        budget_editor()
        st.divider()
        d1, d2 = date_range("bva", start=date(date.today().year, 1, 1))
        if d1 <= d2:
            ok, rep = run_cached(F.run_report, "bva", dict(d_from=d1, d_to=d2))
            if ok:
                render_report(rep, f"bva_{d1}_{d2}")
    with t3:
        commissions_tab()
    with t4:
        if U()["is_admin"]:
            with st.form("credit_defaults"):
                c1, c2 = st.columns(2)
                pols = list(F.CREDIT_POLICIES)
                pol = c1.selectbox("السياسة الافتراضية عند التجاوز", pols, index=pols.index(F.default_policy()),
                                   format_func=F.CREDIT_POLICIES.get)
                days = c2.number_input("مدة السداد الافتراضية (يوم)", 0, 3650, F.default_credit_days())
                if st.form_submit_button("💾 حفظ الإعدادات", type="primary"):
                    if run_safe(F.set_credit_defaults, pol, int(days))[0]:
                        flash("تم حفظ إعدادات الائتمان.")
                        st.rerun()
        st.caption("الحد الائتماني ومدة السداد والسياسة لكل عميل من صفحة «العملاء». سياسة «المنع» تطبَّق في المحرك على أوامر "
                   "البيع وأذون التسليم في كل الواجهات، ويتجاوزها مدير النظام فقط.")
        if can_fin("customer"):
            ok, rep = run_cached(F.run_report, "credit", dict(d_from=F.today(), d_to=F.today()))
            if ok:
                render_report(rep, f"credit_{F.today()}", key="credit")


def budget_editor():
    st.markdown("#### ✏️ إدخال الموازنة الشهرية")
    choices = dict(F.budget_line_choices())
    c1, c2 = st.columns([1, 3])
    year = c1.number_input("السنة", 2000, 2100, date.today().year, key="bud_year")
    mat = F.budget_year_matrix(int(year))
    keys = list(dict.fromkeys([F.LINE_SALES, F.LINE_EXPENSES] + list(mat)))
    extra = c2.multiselect("إضافة بنود حسابات (إيرادات/مصروفات)", [k for k in choices if k not in keys],
                           format_func=choices.get, key="bud_extra")
    keys += extra
    months = [f"{m}" for m in F.AR_MONTHS]
    df = pd.DataFrame([[choices.get(k, k)] + [mat.get(k, [None] * 12)[i] for i in range(12)] for k in keys],
                      columns=["البند"] + months)
    edited = st.data_editor(df, key=f"bud_ed_{year}", hide_index=True, width="stretch", disabled=["البند"],
                            column_config={m: st.column_config.NumberColumn(m, min_value=0.0, format="%.2f") for m in months})
    if st.button("💾 حفظ الموازنة", type="primary", key="bud_save", disabled=not (U()["is_admin"] or can("planning"))):
        def save_all():
            for k, (_, row) in zip(keys, edited.iterrows()):
                vals = [None if pd.isna(row[m]) else float(row[m]) for m in months]
                old = mat.get(k, [None] * 12)
                for i, (v, o) in enumerate(zip(vals, old)):
                    per = f"{int(year):04d}-{i + 1:02d}"
                    if v is None and o is not None:
                        F.delete_budget(per, k)
                    elif v is not None and v != o:
                        F.save_budget(per, k, v, user=U()["username"])
        if run_safe(save_all)[0]:
            flash("تم حفظ الموازنة.")
            st.rerun()


# ============================================================
# 🛡️ سجل التدقيق والرقابة الداخلية
# ============================================================
def page_audit():
    header("🛡️ سجل التدقيق والرقابة الداخلية")
    ok, chain = run_safe(F.verify_audit_chain)
    if ok:
        good, n, bad = chain
        (st.success if good else st.error)(
            f"سلسلة البصمات سليمة ✓ — {n:,} سجل. السجل غير قابل للتعديل أو الحذف." if good else
            "⚠ تنبيه: تلاعب محتمل في السجل" + (f" عند السجل رقم {bad}" if bad else " (حماية السجل أُزيلت)") +
            ". راجع نسخ قاعدة البيانات الاحتياطية.")
    ok_m, missing = run_safe(F.missing_audit_triggers)
    if ok_m and missing:   # مشغّل لم يُنشأ (مثلاً عدم توافق في Turso): التشغيل مستمر لكن هذه الجداول بلا تسجيل تلقائي
        st.warning("⚠ مشغلات تدقيق غير مفعّلة على هذه القاعدة: " + "، ".join(n for n, _ in missing)
                   + ". التعديلات على هذه الجداول لا تُسجَّل تلقائياً حتى تُصلح (التفاصيل في سجل الأخطاء المحلي).")
    users, types = F.audit_filter_options()
    c1, c2 = st.columns(2)
    d1 = c1.date_input("من تاريخ", date.today() - timedelta(days=30), key="au_from", format="YYYY-MM-DD")
    d2 = c2.date_input("إلى تاريخ", date.today(), key="au_to", format="YYYY-MM-DD")
    c1, c2, c3, c4 = st.columns(4)
    user = c1.selectbox("المستخدم", [""] + users, format_func=lambda x: x or "الكل", key="au_user")
    dtype = c2.selectbox("نوع المستند", [""] + types, format_func=lambda x: x or "الكل", key="au_type")
    act = c3.selectbox("العملية", ["", F.ACT_UPDATE, F.ACT_DELETE, F.ACT_EVENT], format_func=lambda x: x or "الكل", key="au_act")
    q = c4.text_input("بحث (رقم المستند / قيمة)", key="au_q")
    ok, rep = run_safe(F.audit_report, d_from=d1.isoformat(), d_to=d2.isoformat(), user=user, doc_type=dtype, action=act, q=q)
    if not ok:
        return
    st.caption(f"عدد السجلات: {len(rep.rows):,} (الأحدث أولاً، حتى 2000 سجل).")
    render_report(rep, f"audit_{d1}_{d2}", height=520)


def _clear_errors():
    ok, n = run_safe(F.clear_error_log)
    if ok:
        flash(f"تم مسح سجل الأخطاء ({n}).")


def page_app_errors():
    """أعطال البرنامج من logs/app_errors.log داخل مجلد الشركة: عرض وتصفية ونسخ وتنزيل ومسح (المسح للمدير)."""
    header("🐞 App Error")
    ok, rows = run_safe(F.read_error_log)
    if not ok:
        return
    if not rows:
        st.success("لا توجد أخطاء مسجلة.")
        return
    c1, c2 = st.columns([1, 2])
    days = c1.segmented_control("الفترة", ["اليوم", "7 أيام", "الكل"], default="الكل", required=True, key="err_days")
    q = c2.text_input("بحث (الخطأ أو الصفحة أو المستخدم أو الرقم المرجعي)", key="err_q").strip().lower()
    since = {"اليوم": date.today(), "7 أيام": date.today() - timedelta(days=7)}.get(days)
    hits = [r for r in rows if (not since or r["time"][:10] >= since.isoformat())
            and (not q or q in " ".join(r.values()).lower())]
    st.caption(f"{len(hits):,} / {len(rows):,}")
    text = "\n\n".join(f"[{r['time']}] REF {r['ref']} {r['where']} user={r['user']}\n{r['trace']}" for r in hits)
    with st.container(horizontal=True):
        st.download_button("⬇️ تنزيل الأخطاء المعروضة", text, "app_errors.txt", "text/plain", key="err_dl", disabled=not hits)
        if U()["is_admin"]:
            with st.popover("🗑️ مسح السجل"):
                st.caption("يُمسح سجل الأخطاء كله، ولا تتأثر أي بيانات محاسبية.")
                st.button("تأكيد المسح", key="err_clear", type="primary", on_click=_clear_errors)
    for r in hits[:50]:
        with st.expander(f"{r['time']} | {r['where'] or '-'} | {r['error'][:140]}".replace("[", "(").replace("]", ")")):
            st.caption(f"REF {r['ref']} | {r['user']}")
            st.code(r["trace"], language="text")   # زر النسخ أعلى المربع
    if len(hits) > 50:
        st.caption("يُعرض أحدث 50 خطأ؛ الباقي في ملف التنزيل.")


# ============================================================
# 🏢 الأصول الثابتة والإهلاك
# ============================================================
def _pull_hw_assets():
    """أصول مجمّعة في قيد تسويات HansaWorld بلا تفاصيل: تُسحب تلقائياً من دفتر الأستاذ في مجلد الاستيراد المحفوظ (مرة لكل جلسة)،
    ولو الملف غير متاح يرفعه المستخدم."""
    with F.db() as conn:
        left = F.bridge_asset_balances(conn)
    if not left:
        return
    if can("import") and not st.session_state.get("_assets_pulled"):
        st.session_state["_assets_pulled"] = True
        path = F.find_ledger_file(F.get_setting(HW_FOLDER_SETTING, ""))
        if path:
            with st.spinner("سحب الأصول المسجلة من دفتر الأستاذ بتواريخها..."):
                ok, res = run_safe(F.pull_hw_assets, path)
            if ok and res["entries"]:
                for p in res["problems"]:
                    flash(p)
                st.rerun()
    st.warning(f"{L('أصول مسجلة في ميزان HansaWorld بلا تفاصيل')}: " + "، ".join(f"{a} = {money(v)}" for a, v in left.items()))
    if can("import"):
        up = st.file_uploader("ملف دفتر الأستاذ (Excel) لتفصيلها بتواريخها", type=["xlsx"], key="ast_led")
        if up and st.button("📥 سحب الأصول من الملف", type="primary", key="ast_led_go"):
            ok, res = run_safe(F.pull_hw_assets, up)
            if ok:
                _done(" ".join(res["problems"]) or "لا توجد حركات أصول جديدة في الملف.", "ast_led")


def page_assets():
    header("🏢 الأصول الثابتة والإهلاك")
    run_safe(F.sync_ledger)
    _pull_hw_assets()
    rows = F.list_assets()
    ok, year = run_safe(F.depreciation_schedule, f"{date.today().year}-01-01")
    m = st.columns(5)
    m[0].metric("عدد الأصول", len(rows))
    m[1].metric("إجمالي التكلفة", money(sum(a["cost"] for a in rows)))
    m[2].metric("إهلاك السنة", money(sum(r["amount"] for r in year or [])))
    m[3].metric("مجمع الإهلاك", money(sum(a["dep"] for a in rows)))
    m[4].metric("صافي القيمة الدفترية", money(sum(a["nbv"] for a in rows)))
    views = {"reg": "📋 سجل الأصول", "add": "➕ إضافة أصل", "dep": "📆 الإهلاك الشهري"}
    view = st.segmented_control("عرض", list(views), default="reg", format_func=views.get, key="ast_view", required=True,
                                label_visibility="collapsed")
    {"reg": _assets_register, "add": _asset_add, "dep": _assets_depreciation}[view]()


# عرض الأعمدة حتى يظهر السجل كله بلا تمرير أفقي
ASSET_PX = {"الكود": 72, "الأصل": 160, "التصنيف": 105, "تاريخ الاقتناء": 92, "بدء الاستخدام": 92, "التكلفة": 82, "العمر (سنة)": 72,
            "القيمة التخريدية": 72, "إهلاك شهري": 74, "مجمع الإهلاك": 82, "صافي القيمة الدفترية": 96, "الحالة": 60}


def _asset_threshold():
    """حد الرسملة (IAS 16 / الأهمية النسبية): يظهر للجميع، ويعدّله حساب المدير الرئيسي (momar) فقط."""
    thr = F.cap_threshold()
    st.caption(f"{L('حد الرسملة')}: {money(thr)} {L('ر.س')} — "
               f"{L('البند الأقل منه يُحمَّل مصروفاً مباشراً بتاريخ اقتنائه (بلا إهلاك ولا مجمع)، ويظهر مع «عرض المستبعد».')}")
    if is_editor():
        with st.popover("⚙️ تعديل حد الرسملة"):
            v = st.number_input("حد الرسملة (ر.س)", min_value=0.0, max_value=1_000_000.0, value=float(thr), step=100.0,
                                format="%.2f", key="ast_thr")
            st.caption("يُعاد تصنيف كل الأصول وقيودها تلقائياً بعد الحفظ.")
            if st.button("💾 حفظ الحد", type="primary", key="ast_thr_go", disabled=abs(v - thr) < 0.005):
                ok, res = run_safe(F.set_cap_threshold, v)
                if ok:
                    _done(f"{L('حد الرسملة')}: {money(res)} {L('ر.س')}")


def _assets_register():
    _asset_threshold()
    show_all = st.toggle("عرض المستبعد", key="ast_all")
    rows = F.list_assets(status=None if show_all else "نشط")
    st.caption("كل شراء يُسجل على حساب أصل (فاتورة خدمة، سند، قيد يومية، أو استيراد HansaWorld) يظهر هنا تلقائياً. "
               "👁️ العين تفتح الأصل: التعديل وخطة الإهلاك والمرفقات.")
    if show_all and any(a["expensed"] for a in rows):
        n = [a for a in rows if a["expensed"]]
        st.info(f"{L('مصروف مباشر (أقل من حد الرسملة)')}: {len(n)} — {money(sum(a['cost'] for a in n))} {L('ر.س')}")
    df = pd.DataFrame([(a["code"], a["name"], a["category"], a["date"], a["start"], a["cost"], a["life"], a["salvage"], a["monthly"],
                        a["dep"], a["nbv"], a["status"]) for a in rows],
                      columns=["الكود", "الأصل", "التصنيف", "تاريخ الاقتناء", "بدء الاستخدام", "التكلفة", "العمر (سنة)",
                               "القيمة التخريدية", "إهلاك شهري", "مجمع الإهلاك", "صافي القيمة الدفترية", "الحالة"])
    table(df if show_all else df.drop(columns="الحالة"), col_px=ASSET_PX,
          money_cols=["التكلفة", "القيمة التخريدية", "إهلاك شهري", "مجمع الإهلاك", "صافي القيمة الدفترية"],
          quick_view=[{"t": "asset", "id": a["id"]} for a in rows], qv_key="ast_tbl", height=min(520, 60 + 35 * len(rows)))
    if rows:
        c1, c2 = st.columns(2)
        p = dict(d_from=F.today(), d_to=F.today())
        with c1:
            download_on_demand("Excel", "ast_x", lambda path: F.export_report_xlsx(path, F.rep_assets(p)), ".xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "assets.xlsx")
        with c2:
            download_on_demand("PDF", "ast_p", lambda path: F.build_report_pdf(path, F.rep_assets(p)), ".pdf", "application/pdf",
                               "assets.pdf")
    ok, rec = run_safe(F.asset_reconciliation)
    if ok and rec:
        diff = any(abs(r[4]) > 0.005 for r in rec)
        with st.expander("⚠ السجل لا يطابق الدفتر العام" if diff else "✅ السجل مطابق للدفتر العام", expanded=diff):
            table(pd.DataFrame(rec, columns=["الحساب", "اسم الحساب", "تكلفة السجل", "رصيد الدفتر", "الفرق"]),
                  money_cols=["تكلفة السجل", "رصيد الدفتر", "الفرق"],
                  quick_view=[{"t": "account", "code": r[0]} for r in rec], qv_key="ast_rec")


def _asset_add():
    accs = dict(F.asset_accounts())
    buy = st.segmented_control("طريقة التسجيل", ["new", "old"], default="new", key="ast_mode", required=True,
                               format_func={"new": "شراء جديد (ينشئ القيد)", "old": "مسجل سابقاً (بدون قيد)"}.get)
    st.caption("من ح/ الأصل وضريبة المدخلات إلى ح/ السداد. الشراء الآجل من مورد: المشتريات ← فواتير الخدمات على حساب الأصل."
               if buy == "new" else "للأصول التي لم يُسجل شراؤها على حساب أصل في النظام. لا يُنشأ قيد شراء، ويُحتسب الإهلاك فقط.")
    c1, c2 = st.columns([2, 2])
    name = c1.text_input("اسم الأصل", key="ast_name")
    acc = c2.selectbox("التصنيف (حساب الأصل)", list(accs), index=None, format_func=lambda c: f"{c} - {accs[c]}", key="ast_acc",
                       placeholder="اختر الحساب...")
    c1, c2, c3, c4 = st.columns(4)
    d = c1.date_input("تاريخ الاقتناء", date.today(), key="ast_date", format="YYYY-MM-DD", max_value=date.today())
    start = c2.date_input("بدء الاستخدام", None, key="ast_start", format="YYYY-MM-DD", help="فارغ = تاريخ الاقتناء")
    life = c3.number_input("العمر الإنتاجي (سنة)", 1, 100, F.default_life(acc), key=f"ast_life_{acc}")
    salv = c4.number_input("القيمة التخريدية", min_value=0.0, format="%.2f", key="ast_salv")
    c1, c2, c3 = st.columns([1, 1, 2], vertical_alignment="bottom")
    cost = c1.number_input("التكلفة قبل الضريبة (SAR)", min_value=0.0, format="%.2f", key="ast_cost")
    vat, counter = 0.0, None
    if buy == "new":
        vat = round(cost * F.VAT_RATE, 2) if c2.checkbox("خاضع لضريبة 15%", value=True, key="ast_vat") else 0.0
        with F.db() as conn:
            pay = {c: n for c, n, t in conn.execute("SELECT account_code, account_name, account_type FROM chart_of_accounts WHERE "
                                                    "COALESCE(is_group,0)=0 ORDER BY account_code")
                   if t not in (F.TYPE_EXP, F.TYPE_REV) and not c.startswith(("12", "112", "113", "221", "222", "225"))}
        counter = c3.selectbox("السداد من حساب", list(pay), index=None, format_func=lambda c: f"{c} - {pay[c]}", key="ast_pay",
                               placeholder="الخزينة / البنك / جاري الشريك")
    if cost > salv:
        st.caption(f"{L('إهلاك شهري')}: {money((cost - salv) / (life * 12))}   |   {L('الإجمالي')}: {money(cost + vat)}")
    up = st.file_uploader("فاتورة الأصل (صورة أو PDF)", type=DOC_TYPES, accept_multiple_files=True, key="ast_files")
    if st.button("💾 حفظ الأصل", type="primary", key="ast_save", disabled=not (name and acc and cost and (buy == "old" or counter))):
        ok, res = run_safe(F.add_asset, name, acc, d.isoformat(), cost, salv, life, start.isoformat() if start else None, counter, vat)
        if ok:
            bad = save_uploads("asset", res[0], up)
            if bad:
                flash(bad, "warning")
            chain_open({"t": "asset", "id": res[0]})
            _done("تم حفظ الأصل وترحيل إهلاكه.", "ast_name", "ast_cost", "ast_salv", "ast_start", "ast_files")


def _assets_depreciation():
    c1, c2 = st.columns([3, 1], vertical_alignment="center")
    c1.caption(f"{L('قيد الإهلاك يُرحَّل تلقائياً في آخر يوم من كل شهر. آخر شهر مكتمل')}: {F.depreciation_period().isoformat()}")
    if c2.button("▶️ تشغيل الإهلاك", key="ast_run", width="stretch", help="يعيد احتساب وترحيل كل الأشهر المستحقة دون تكرار"):
        ok, res = run_safe(F.run_depreciation)
        if ok:
            _done(f"{L('الإهلاك مرحّل')}: {res[0]} | {money(res[1])} {L('ر.س')}")
    d1, d2 = date_range("ast_dep", start=date(date.today().year, 1, 1))
    ok, rows = run_safe(F.depreciation_schedule, d1, d2)
    if not ok or not rows:
        st.caption("لا توجد قيود إهلاك في الفترة.")
        return
    months = {}
    for r in rows:
        k = r["date"][:7]
        months[k] = (months.get(k, (0, 0.0))[0] + 1, round(months.get(k, (0, 0.0))[1] + r["amount"], 2))
    table(pd.DataFrame([(k, *v) for k, v in months.items()], columns=["الشهر", "عدد القيود", "مصروف الإهلاك"]),
          money_cols=["مصروف الإهلاك"])
    rep = F.Report("جدول الإهلاك الشهري", [("التاريخ", "t"), ("الكود", "t"), ("الأصل", "t"), ("من ح/ مصروف", "t"), ("إلى ح/ مجمع", "t"),
                                           ("القسط", "m")],
                   [(r["date"], r["code"], r["name"], r["exp"], r["acc"], r["amount"]) for r in rows],
                   ("الإجمالي", "", "", "", "", round(sum(r["amount"] for r in rows), 2)), [], f"من {d1} إلى {d2}")
    render_report(rep, f"dep_{d1}_{d2}", quick_view=[{"t": "asset", "id": r["asset_id"]} for r in rows])


def _qv_asset(step):
    a = F.get_asset(step["id"])
    if not a:
        st.info("الأصل غير موجود (ربما حُذف مستنده).")
        return
    i = a["id"]
    _qv_head(f"{a['code']} — {a['name']}", f"{a['account']} {a['category']}",
             [(a["status"], "ok" if a["status"] == "نشط" else "warn"), ("أصل غير ملموس" if a["intangible"] else "أصل ثابت", "info")])
    if a["expensed"]:
        st.info(f"{L('أقل من حد الرسملة')} ({money(F.cap_threshold())} {L('ر.س')}): "
                f"{L('حُمّلت تكلفته على المصروفات بتاريخ اقتنائه، ولا يُحتسب له إهلاك ولا مجمع إهلاك.')}")
    m = st.columns(4)
    m[0].metric("التكلفة", money(a["cost"]))
    m[1].metric("إهلاك شهري", money(a["monthly"]))
    m[2].metric("مجمع الإهلاك", money(a["dep"]))
    m[3].metric("صافي القيمة الدفترية", money(a["nbv"]))
    _qv_facts([("تاريخ الاقتناء", a["date"]), ("بدء الاستخدام", a["start"]), ("العمر (سنة)", a["life"]),
               ("القيمة التخريدية", money(a["salvage"]))])
    src = F.asset_source(a["key"])
    if src:
        step_ = _doc_step(*src)
        _go_btn(f"🧾 {L('مستند الشراء')}: {L(_step_label(step_))}", step_, f"qv_ast_src_{i}")
    if can("modify"):
        box = lazy_expander("✏️ تعديل بيانات الأصل", f"qv_x_ast_{i}")
        if box.open:
            with box:
                _asset_edit(a)
    box = lazy_expander("📆 خطة الإهلاك", f"qv_x_plan_{i}")
    if box.open:
        with box:
            table(pd.DataFrame([(d, x, acc, n, "مرحّل" if p and a["status"] == "نشط" else "قادم") for d, x, acc, n, p in F.asset_plan(a)],
                               columns=["التاريخ", "القسط", "مجمع الإهلاك", "صافي القيمة الدفترية", "الحالة"]),
                  money_cols=["القسط", "مجمع الإهلاك", "صافي القيمة الدفترية"], height=340)
    attachments_box("asset", i, "qv")


def _asset_edit(a):
    i = a["id"]
    with st.form(f"ast_edit_{i}"):
        name = st.text_input("اسم الأصل", a["name"])
        c = st.columns(3)
        start = c[0].date_input("بدء الاستخدام", date.fromisoformat(a["start"]), format="YYYY-MM-DD")
        life = c[1].number_input("العمر الإنتاجي (سنة)", 1, 100, int(a["life"]))
        salv = c[2].number_input("القيمة التخريدية", min_value=0.0, value=float(a["salvage"]), format="%.2f")
        acc, d, cost = a["account"], a["date"], a["cost"]
        if a["key"]:
            st.caption("التكلفة والتصنيف وتاريخ الاقتناء من مستند الشراء.")
        else:
            accs = dict(F.asset_accounts())
            c = st.columns(3)
            acc = c[0].selectbox("التصنيف (حساب الأصل)", list(accs), index=list(accs).index(acc) if acc in accs else None,
                                 format_func=lambda x: f"{x} - {accs[x]}")
            d = c[1].date_input("تاريخ الاقتناء", date.fromisoformat(d), format="YYYY-MM-DD").isoformat()
            cost = c[2].number_input("التكلفة", min_value=0.01, value=float(cost), format="%.2f")
        if st.form_submit_button("💾 حفظ التعديل", type="primary"):
            if run_safe(F.update_asset, i, name, salv, life, start.isoformat(), acc, d, cost)[0]:
                _done("تم تعديل الأصل وإعادة احتساب إهلاكه.")
    off = a["status"] == "نشط"
    if a["expensed"]:   # التصنيف يتبع حد الرسملة تلقائياً
        return
    if st.button("🚫 استبعاد من السجل والإهلاك" if off else "↩️ إعادة للسجل", key=f"ast_off_{i}",
                 help="لا يغيّر قيد الشراء. تُحذف أو تُعاد قيود إهلاكه فقط."):
        if run_safe(F.set_asset_status, i, off)[0]:
            _done("تم تحديث حالة الأصل.")


# ============================================================
# 💰 الخزينة والبنوك والسداد (مع «سداد هذه الفاتورة» الجاهز)
# ============================================================
def _voucher_parties(category):
    with F.db() as conn:
        if category == F.CAT_PARTNER:
            return [((c, n), f"{c} - {n}") for c, n in
                    conn.execute(f"SELECT partner_code, name FROM business_partners WHERE {F.ACTIVE_PARTNER_SQL} ORDER BY name")]
        if category == F.CAT_EXPENSE:
            pairs = [((c, n), f"{c} - {n}") for c, n in conn.execute(
                "SELECT account_code, account_name FROM chart_of_accounts WHERE account_type=? AND COALESCE(is_group,0)=0 "
                "ORDER BY account_code", (F.TYPE_EXP,)) if not c.startswith(F.NON_CASH_EXPENSE_PREFIXES)]
            return pairs or [((None, n), n) for n in F.DEFAULT_EXPENSES]
        if category == F.CAT_EMPLOYEE:
            return [((c, n), f"{c} - {n}") for c, n in F.employee_accounts(conn)]
        return [((c, n), f"{c} - {n}") for c, n in F.asset_accounts()]   # السند على حساب الأصل يضيفه لسجل الأصول تلقائياً


def _open_invoices(kind, code):
    c = F.FLOW[kind]
    with F.db() as conn:
        rows = conn.execute(f"SELECT {c['iid']}, COALESCE(invoice_no, {c['iid']}), {c['idate']}, total_amount, paid_amount "
                            f"FROM {c['inv']} WHERE {c['pcode']}=? AND status='مفتوحة' ORDER BY {c['iid']}", (code,)).fetchall()
        out = {}   # {(النوع، المعرّف): (العنوان، المتبقي بعد المسدد والخصومات اللاحقة)}
        for i, no, d, t, p in rows:
            rem = round(t - p - F.invoice_discount_total(conn, kind, i), 2)
            out[(kind, i)] = (f"{'مبيعات' if kind == 'sales' else 'مشتريات'} {no} ({d}) - متبقي: {rem:,.2f}", max(rem, 0.0))
        return out


def _apply_cash_prefill():
    """تعبئة نموذج السند من «سداد هذه الفاتورة» قبل رسم العناصر (مرة واحدة): النوع، الطرف، الفاتورة، المبلغ، البيان."""
    pre = st.session_state.pop("cash_prefill", None)
    if not pre:
        return None
    st.session_state["cv_type"] = pre["t_type"]
    st.session_state["cv_cat"] = F.CAT_PARTNER
    st.session_state["cv_party"] = tuple(pre["party"])
    st.session_state["cv_inv"] = tuple(pre["alloc"])
    st.session_state["cv_amount"] = float(pre["remaining"])
    st.session_state["cv_desc"] = pre["description"]
    st.session_state.pop("cv_date", None)   # التاريخ الافتراضي = اليوم (بدون تحذير تكرار قيمة العنصر)
    st.session_state["cash_pay_info"] = dict(no=pre["no"], party=tuple(pre["party"]), alloc=tuple(pre["alloc"]),
                                             t_type=pre["t_type"])
    return pre


def _match_party(parties, want):
    """اختيار الطرف تلقائياً بالكود حتى لو تغيّر اسمه بعد إصدار الفاتورة."""
    if want in parties:
        return want
    code = want[0] if isinstance(want, (tuple, list)) and want else None
    return next((k for k in parties if code and k[0] == code), None)


def _on_cv_inv_change():
    """اختيار فاتورة من القائمة يعبّئ المبلغ المتبقي والبيان تلقائياً."""
    k = st.session_state.get("cv_inv")
    if not k:
        return
    try:
        pre = F.invoice_payment_prefill(*k)
    except F.UserError:
        return
    st.session_state["cv_amount"] = float(pre["remaining"])
    st.session_state["cv_desc"] = pre["description"]


def page_cash():
    header("💰 الخزينة والبنوك والسداد")
    back = st.session_state.get("cash_return")
    if back:
        kind, inv_id = back
        st.button(f"↩️ العودة لتفاصيل الفاتورة {F.invoice_number(kind, inv_id)}", key="cash_back",
                  on_click=_cash_go_back)
    cash_top_bar()
    voucher_form()
    cash_close_box()
    cash_registers()
    if can("cash.register") or U()["is_admin"]:
        box = lazy_expander("🔎 الحركات التفصيلية للسدادات والمقبوضات (داخل/خارج، الخزينة/البنك، رمز الدفع، نوع المصروف)",
                            "cash_moves_box")
        if box.open:
            with box:
                cash_movements_box()


def cash_movements_box():
    d1, d2 = date_range("cmv", start=date(date.today().year, 1, 1))
    with F.db() as conn:
        accs = F.cash_accounts(conn)
    c1, c2 = st.columns(2)
    acc = c1.selectbox("الخزينة / البنك", [""] + list(accs.values()), key="cmv_acc",
                       format_func=lambda c: "الكل" if not c else f"{c} - {next(n for n, k in accs.items() if k == c)}")
    direction = c2.segmented_control("الاتجاه", ["", "داخل", "خارج"], default="", key="cmv_dir",
                                     format_func=lambda x: x or "الكل")
    if d1 > d2:
        return
    ok, rep = run_cached(F.run_report, "cash_moves", dict(d_from=d1, d_to=d2, account=acc, direction=direction or ""))
    if ok:
        render_report(rep, f"cmv_{d1}_{d2}_{acc}_{direction}")


def _cash_go_back():
    kind, inv_id = st.session_state.pop("cash_return")
    go_to(kind, **{f"flow_view_{kind}": "inv", f"inv_inline_{kind}": inv_id})


def voucher_form(in_workspace=False):
    """نموذج سند القبض/الصرف (مشترك بين شاشة الخزينة وتبويب «السداد» في مساحة العمل).
    بيانات «سداد هذه الفاتورة» المحفوظة في الحالة تُطبَّق قبل رسم العناصر: النوع، الطرف، الفاتورة، المبلغ، البيان."""
    pre = _apply_cash_prefill()
    if pre and pre["remaining"] <= 0.005:
        st.info(f"✅ الفاتورة {pre['no']} مسددة بالكامل، لا يوجد مبلغ متبقٍ.")
    types = [t for t, k in (("قبض", "cash.receipt"), ("صرف", "cash.payment")) if can(k)]
    if types:
        with F.db() as conn:
            banks = F.cash_account_names(conn)
        st.markdown("#### ✍️ سند قبض / صرف")
        c1, c2, c3 = st.columns(3)
        if st.session_state.get("cv_type") not in types:
            st.session_state["cv_type"] = types[0]
        t_type = c1.selectbox("نوع السند", types, key="cv_type", format_func=lambda t: f"{t} ({'وارد' if t == 'قبض' else 'منصرف'})")
        bank = c2.selectbox("الخزينة / البنك", banks, key="cv_bank")
        work = date.fromisoformat(F.cash_work_date())   # اليوم، أو اليوم التالي بعد الإغلاق اليومي
        if (st.session_state.get("cv_date") or work) > work:
            st.session_state.pop("cv_date")
        t_date = c3.date_input("التاريخ", work, key="cv_date", format="YYYY-MM-DD", max_value=work)
        c1, c2 = st.columns(2)
        cats = [F.CAT_PARTNER, F.CAT_EXPENSE, F.CAT_ASSET, F.CAT_EMPLOYEE]
        cat = c1.selectbox("التصنيف", cats, key="cv_cat")
        parties = dict(_voucher_parties(cat))
        if st.session_state.get("cv_party") is not None:
            m = _match_party(parties, st.session_state["cv_party"])
            if m is None:
                st.session_state.pop("cv_party", None)
            elif m != st.session_state["cv_party"]:
                st.session_state["cv_party"] = m
        party = c2.selectbox("الطرف / الحساب", list(parties), format_func=parties.get, index=None, key="cv_party",
                             placeholder="ابحث بالاسم أو الكود")
        alloc, invs = None, {}
        if cat == F.CAT_PARTNER and party and party[0]:
            invs = _open_invoices("sales" if t_type == "قبض" else "purchase", party[0])
            cur_inv = st.session_state.get("cv_inv")
            if cur_inv is not None and tuple(cur_inv) not in invs:
                st.session_state.pop("cv_inv", None)
            alloc = st.selectbox("الفاتورة للسداد (اختياري)", [None] + list(invs), key="cv_inv",
                                 on_change=_on_cv_inv_change,
                                 format_func=lambda k: "بدون فاتورة محددة (دفعة على الحساب)" if k is None else invs[k][0])
        if cat == F.CAT_PARTNER and party and party[0]:   # المندوب يُورَّث تلقائياً (لا يُختار يدوياً)
            with F.db() as conn:
                rep, src = F.voucher_rep_info(conn, party[0], t_date.isoformat(), *(tuple(alloc) if alloc else (None, None)))
            st.caption(f"👤 المندوب: **{rep}** ({src} — تلقائي)" if rep else "👤 المندوب: بدون مندوب (الطرف بلا مندوب مسجل)")
        info = st.session_state.get("cash_pay_info")
        if alloc and info and tuple(info["alloc"]) == tuple(alloc):
            st.success(f"💳 سند {info['t_type']} جاهز لسداد الفاتورة {info['no']} — {parties.get(party, info['party'][1])}. "
                       "كل البيانات معبأة تلقائياً: راجع الخزينة/البنك ثم اضغط «حفظ السند».")
        c1, c2 = st.columns([1, 2])
        amount = c1.number_input("المبلغ", min_value=0.0, step=100.0, format="%.2f", key="cv_amount")
        desc = c2.text_input("البيان", key="cv_desc")
        if alloc and tuple(alloc) in invs:
            rem = invs[tuple(alloc)][1]
            after = round(rem - (amount or 0), 2)
            with st.container(horizontal=True, key="cv_pay_summary"):
                st.metric("المتبقي على الفاتورة", money(rem), border=True)
                st.metric("مبلغ هذا السند", money(amount), border=True)
                st.metric("المتبقي بعد السداد", money(max(after, 0)),
                          "سداد كامل" if abs(after) < 0.005 else ("يتجاوز المتبقي!" if after < 0 else "سداد جزئي"),
                          delta_color="off", border=True)
        spread = _allocation_grid(t_type, party, amount) if cat == F.CAT_PARTNER and party and party[0] else {}
        av = st.session_state.get("cv_att_ver", 0)
        c1, c2 = st.columns([1, 2])
        att_kind = c1.selectbox("نوع المستند المرفق", ATTACH_KINDS, index=None, key=f"cv_att_kind_{av}", placeholder="اختياري")
        att_files = c2.file_uploader("📎 إرفاق مستند مع السند (صورة أو ملف)", type=[e.lstrip(".") for e in F.ATTACH_EXTS],
                                     key=f"cv_att_{av}", accept_multiple_files=True)

        def attach(vid):
            """يرفق الملفات بالسند المحفوظ. ملف مرفوض لا يلغي السند: تظهر رسالته بعد الحفظ."""
            for f_ in att_files or ():
                try:
                    F.add_attachment("voucher", vid, f_.name, f_.getvalue(), U()["username"], att_kind or "")
                except F.UserError as e:
                    flash(f"{f_.name}: {e}", "warning")
            st.session_state["cv_att_ver"] = av + 1
        if st.button("💾 حفظ السند", type="primary", key="cv_save"):
            if F.period_is_closed(t_date.isoformat()) and not U()["is_admin"]:
                st.error("هذا التاريخ مغلق بالإغلاق اليومي. التسجيل فيه للمدير فقط.")
            elif spread:
                ok, res = run_safe(F.save_allocated_voucher, t_type, t_date.isoformat(), bank, party, amount, spread, desc)
                if ok:
                    attach(res[0])
                    for k in ("cv_amount", "cv_desc", "cv_inv", "cash_pay_info", "cv_alloc_plan", "cv_spread"):
                        st.session_state.pop(k, None)
                    left = round((amount or 0) - res[1], 2)
                    flash(f"تم حفظ السند رقم {res[0]} على «{bank}»، ووُزّع {money(res[1])} على {len(spread)} فاتورة" +
                          (f"، والباقي {money(left)} تحت الحساب." if left > 0.005 else "."))
                    st.rerun()
            else:
                ok, vid = run_safe(F.save_voucher, t_type, t_date.isoformat(), bank, cat, party, amount, alloc, desc)
                if ok:
                    attach(vid)
                    for k in ("cv_amount", "cv_desc", "cv_inv", "cash_pay_info"):
                        st.session_state.pop(k, None)
                    flash(f"تم حفظ السند رقم {vid}" + (" وتسوية الفاتورة." if alloc else ".") +
                          (" تبويبات التقرير وكشف الحساب والفاتورة ما زالت مفتوحة أعلاه." if in_workspace else ""))
                    if in_workspace and "invoice" in (st.session_state.get("ws_open") or []):
                        st.session_state["ws_active"] = "invoice"   # عرض الفاتورة بعد السداد (حالتها المحدّثة)
                    st.rerun()


def _allocation_grid(t_type, party, amount):
    """توزيع مبلغ السند على الفواتير المفتوحة للطرف (تلقائي الأقدم فالأحدث + تعديل يدوي). يرجع {inv_id: مبلغ}."""
    kind = "sales" if t_type == "قبض" else "purchase"
    invs = F.party_open_invoices(kind, party[0])
    st.markdown(f"##### 📑 فواتير {'العميل' if kind == 'sales' else 'المورد'} المفتوحة والمسددة جزئياً (SAR)")
    if not invs:
        st.info("لا توجد فواتير مفتوحة أو مسددة جزئياً لهذا الطرف؛ سيُسجَّل السند دفعة تحت الحساب.")
        return {}
    n_part = sum(1 for r in invs if r["status"] != "مفتوحة")
    st.caption(f"{len(invs)} فاتورة ({len(invs) - n_part} مفتوحة • {n_part} مسددة جزئياً) — المتبقي المستحق "
               f"**{money(sum(r['remaining'] for r in invs))}**. أدخل «المخصص من السند» لكل فاتورة (جزئي أو كامل)، "
               "أو اضغط التوزيع التلقائي؛ بدون تخصيص يُسجَّل السند على الفاتورة المختارة أعلاه أو تحت الحساب.")
    sig = (kind, party[0])
    plan = st.session_state.get("cv_alloc_plan")
    if not plan or plan[0] != sig:
        plan = (sig, {}, 0)
    if st.button(":material/bolt: توزيع تلقائي (الأقدم فالأحدث)", key="cv_auto"):
        if not amount:
            st.warning("أدخل مبلغ السند أولاً.")
        else:
            plan = (sig, F.fifo_allocation(invs, amount), plan[2] + 1)
    st.session_state["cv_alloc_plan"] = plan
    df = pd.DataFrame([dict(inv_id=r["inv_id"], رقم=r["no"], التاريخ=r["date"], الحالة=r["status"], الإجمالي=r["total"],
                            المسدد_سابقاً=r["paid"], المتبقي=r["remaining"], المخصص=plan[1].get(r["inv_id"], 0.0))
                       for r in invs])
    ed = st.data_editor(df, key=f"cv_alloc_ed_{sig[1]}_{plan[2]}", hide_index=True, width="stretch",
                        disabled=["رقم", "التاريخ", "الحالة", "الإجمالي", "المسدد_سابقاً", "المتبقي"],
                        column_config={"inv_id": None,
                                       "المسدد_سابقاً": st.column_config.NumberColumn("المسدد سابقاً", format="%.2f"),
                                       "المخصص": st.column_config.NumberColumn("المخصص من السند", min_value=0.0,
                                                                              format="%.2f")})
    spread = {int(r.inv_id): round(float(r.المخصص or 0), 2) for r in ed.itertuples() if (r.المخصص or 0) > 0.005}
    over = [r.رقم for r in ed.itertuples() if (r.المخصص or 0) > r.المتبقي + 0.005]
    used = round(sum(spread.values()), 2)
    if over:
        st.error("المخصص أكبر من متبقي الفاتورة: " + "، ".join(over))
    elif used > (amount or 0) + 0.005:
        st.error(f"الموزع ({money(used)}) أكبر من مبلغ السند ({money(amount)}).")
    else:
        st.caption(f"الموزع: **{money(used)}** — غير موزع (تحت الحساب): **{money((amount or 0) - used)}**")
    return spread


def _sees_balances():
    return can("cash.register") or not any(k in U()["perms"] for k, _ in F.SUB_PERMISSIONS["cash"])


def cash_top_bar():
    """🏦 شريط الأرصدة اللحظية: إجمالي النقدية ثم كل صندوق وبنك على حدة."""
    if not _sees_balances():
        return
    with F.db() as conn:
        bal, codes = F.cash_balances(conn), F.cash_accounts(conn)
    accs = [(n, round(v, 2), F.is_cash_box(n, codes.get(n))) for n, v in bal.items() if abs(v) > 0.005 or n in codes]
    accs.sort(key=lambda a: (not a[2], -abs(a[1])))
    shown = [a for a in accs if abs(a[1]) > 0.005] or accs[:4]
    zero = [a[0] for a in accs if a not in shown]
    with st.container(border=True, key="cash_top_bar"):
        st.markdown("**🏦 الأرصدة الحالية للنقدية والبنوك (ر.س)**")
        cards = [("الإجمالي", sum(a[1] for a in accs))] + [(("💵 " if box else "🏛️ ") + n, v) for n, v, box in shown]
        for i in range(0, len(cards), 4):
            cols = st.columns(4)
            for col, (n, v) in zip(cols, cards[i:i + 4]):
                col.metric(n, money(v))
        if zero:
            st.caption(f"{L('حسابات رصيدها صفر')}: {'، '.join(zero)}")


def cash_close_box():
    """🔒 الإغلاق اليومي للخزينة: ملخص اليوم ثم الإقفال، وسجل الإغلاقات."""
    if not can("closure"):
        return
    box = lazy_expander("🔒 الإغلاق اليومي للخزينة", "cash_close_box")
    if not box.open:
        return
    with box:
        last = F.last_cash_closure()
        today_ = date.today()
        if last:
            st.caption(f"{L('آخر يوم مغلق')}: {last}   |   {L('يوم العمل الحالي')}: {F.cash_work_date()}")
        if last and last >= today_.isoformat():
            st.success("تم إغلاق اليوم. السندات الجديدة تُسجَّل بتاريخ اليوم التالي.")
        else:
            lo = date.fromisoformat(last) + timedelta(days=1) if last else None
            d = st.date_input("إغلاق الخزينة حتى نهاية يوم", today_, min_value=lo, max_value=today_, key="cc_date",
                              format="YYYY-MM-DD")
            with F.db() as conn:
                mv = F.cash_movements(conn, d.isoformat(), d.isoformat())
            rows = [(a, v[0], v[1], v[2], v[0] + v[1] - v[2]) for a, v in mv.items() if any(abs(x) > 0.005 for x in v[:3])]
            cols = ["رصيد أول اليوم", "مقبوضات", "مدفوعات", "رصيد آخر اليوم"]
            for col, n, i in zip(st.columns(4), cols, range(1, 5)):
                col.metric(n, money(sum(r[i] for r in rows)))
            table(pd.DataFrame(rows, columns=["الحساب", *cols]), money_cols=cols)
            notes = st.text_input("ملاحظات الإغلاق (مثل نتيجة عدّ النقدية)", key="cc_notes")
            sure = st.checkbox("راجعت حركة اليوم وأريد إغلاقه", key="cc_sure")
            if st.button("🔒 إغلاق يومي وبدء يوم جديد", type="primary", key="cc_go", disabled=not sure):
                ok, res = run_safe(F.close_cash_day, d.isoformat(), notes)
                if ok:
                    _done(f"تم إغلاق خزينة يوم {res['date']} برصيد {money(res['closing'])} ر.س. يوم العمل الآن {res['next_day']}",
                          "cv_date", "cc_sure", "cc_notes", "cc_date")
        hist = F.list_cash_closures()
        if hist:
            st.markdown("**سجل الإغلاقات**")
            table(pd.DataFrame([(h["date"], h["opening"], h["receipts"], h["payments"], h["closing"],
                                 "مطابق" if abs(h["now"] - h["closing"]) < 0.005 else f"عُدّل بعد الإغلاق ({money(h['now'])})",
                                 h["user"], h["notes"]) for h in hist],
                               columns=["اليوم", "رصيد أول اليوم", "مقبوضات", "مدفوعات", "رصيد آخر اليوم", "المطابقة",
                                        "أغلقه", "ملاحظات"]),
                  money_cols=["رصيد أول اليوم", "مقبوضات", "مدفوعات", "رصيد آخر اليوم"])
            if is_editor():
                with st.popover("🔓 إعادة فتح آخر يوم مغلق"):
                    if st.button("تأكيد إعادة الفتح", key="cc_reopen", type="primary"):
                        ok, d = run_safe(F.reopen_cash_day)
                        if ok:
                            _done(f"تمت إعادة فتح يوم {d}.", "cv_date", "cc_date")


def cash_registers():
    if not _sees_balances():
        return
    st.divider()
    work = F.cash_work_date()
    st.markdown("#### 📒 سندات الخزينة والبنوك")
    view = st.segmented_control("عرض السندات", ["today", "range"], default="today", required=True, key="cr_view",
                                format_func={"today": "سندات اليوم فقط", "range": "فترة محددة (السجل السابق)"}.get)
    d1, d2 = date_range("cr", default_days=30) if view == "range" else (work, work)
    with F.db() as conn:
        rows = conn.execute("SELECT trans_id, trans_date, trans_type, account_bank, category, party_name, amount, "
                            "COALESCE(description,''), created_by FROM cash_transactions WHERE trans_date BETWEEN ? AND ? "
                            "ORDER BY trans_date DESC, trans_id DESC", (d1, d2)).fetchall()
        last = conn.execute("SELECT MAX(trans_date) FROM cash_transactions").fetchone()[0]
    if not rows:
        st.info(f"{L('لا توجد سندات في')} {d1 if d1 == d2 else d1 + ' → ' + d2}"
                + (f" — {L('آخر سند مسجل بتاريخ')} {last}" if last else ""))
        return
    att = F.attachment_counts("voucher")
    st.caption("👁️ العين تفتح السند: تفاصيله ومرفقاته والفواتير المربوطة.")
    table(pd.DataFrame([r[:8] + (F.created_by_label(r[8]), f"📎{att[r[0]]}" if att.get(r[0]) else "") for r in rows],
                       columns=["رقم السند", "التاريخ", "النوع", "الحساب", "التصنيف", "الطرف", "المبلغ", "البيان",
                                "أنشأه", "📎"]),
          money_cols=["المبلغ"], height=min(420, 60 + 35 * len(rows)),
          quick_view=[{"t": "voucher", "id": r[0]} for r in rows], qv_key="cr_tbl")
    st.caption(f"{L('مقبوضات')}: {money(sum(r[6] for r in rows if r[2] == 'قبض'))}   |   "
               f"{L('مدفوعات')}: {money(sum(r[6] for r in rows if r[2] == 'صرف'))}")
    pick = st.selectbox("📎 مرفقات سند (رفع / معاينة / تحميل)", [r[0] for r in rows], index=None,
                        format_func=lambda t: next(f"سند {r[2]} رقم {r[0]} — {r[1]} — {r[5] or ''} — {money(r[6])}"
                                                   for r in rows if r[0] == t),
                        key="voucher_att_pick", placeholder="اختر السند")
    if pick:
        attachments_box("voucher", pick)


def go_pay_invoice(kind, inv_id):
    """زر «سداد هذه الفاتورة» خارج مساحة العمل: ينقل لشاشة الخزينة بكل البيانات جاهزة + زر رجوع للفاتورة."""
    pre = F.invoice_payment_prefill(kind, inv_id)
    back = (kind, inv_id) if st.session_state.get("nav") in ("sales", "purchase") else None
    go_to("cash", cash_prefill=pre, cash_pay=(kind, inv_id), cash_return=back)


# ============================================================
# الدورة المستندية المتصلة: أمر ← إذن ← فاتورة (للمراجعة والاعتماد)
# ============================================================
def _items_catalog():
    with F.db() as conn:
        return {c: (n, u or "", sp or 0.0, cp or 0.0, q or 0.0) for c, n, u, sp, cp, q in conn.execute(
            "SELECT item_code, item_name, unit, COALESCE(selling_price,0), COALESCE(cost_price,0), quantity "
            "FROM inventory ORDER BY item_name")}


def orders_section(kind):
    sales = kind == "sales"
    who = "العميل" if sales else "المورد"
    noun = "إذن تسليم" if sales else "إذن استلام"
    if can(f"{kind}.orders") and not can(f"{kind}.orders_create"):
        st.info("👁 عرض فقط: إنشاء الأوامر غير متاح لصلاحياتك.")
    if can(f"{kind}.orders_create"):
        cat = _items_catalog()
        parts = dict(partners("customer" if sales else "supplier"))
        st.markdown(f"#### 📝 {'أمر بيع' if sales else 'أمر شراء'} جديد")
        c1, c2, c3 = st.columns(3)
        party = c1.selectbox(who, list(parts), index=None, format_func=lambda c: f"{c} - {parts[c]}", key=f"ord_party_{kind}",
                             placeholder="اختر من القائمة")
        o_date = c2.date_input("تاريخ الأمر", date.today(), key=f"ord_date_{kind}", format="YYYY-MM-DD")
        exp = c3.date_input("موعد التنفيذ المتوقع", None, key=f"ord_exp_{kind}", format="YYYY-MM-DD")
        c1, c2 = st.columns(2)
        reps = [""] + F.rep_names()
        rep = c1.selectbox("المندوب" if sales else "المسؤول", reps, key=f"ord_rep_{kind}", format_func=lambda x: x or "—")
        notes = c2.text_input("ملاحظات", key=f"ord_notes_{kind}")
        cart_key = f"ord_cart_{kind}"
        cart = st.session_state.setdefault(cart_key, [])
        problems = []
        st.markdown("**➕ إضافة صنف**")
        c1, c2 = st.columns([3, 1])
        item = c1.selectbox("الصنف", list(cat), index=None, key=f"ord_item_{kind}", placeholder="ابحث بالاسم أو الكود",
                            format_func=lambda c: f"{c} - {cat[c][0]} (المتاح {cat[c][4]:g})")
        qty = c2.number_input("الكمية", min_value=0.0, step=1.0, format="%.3f", key=f"ord_qty_{kind}")
        pi = F.item_purchase_info(item) if item and not sales else None
        if pi:   # بطاقة مرجعية للصنف قبل إدخال السعر
            with st.container(border=True, key="ord_item_ref"):
                m = st.columns(3)
                m[0].metric("متوسط التكلفة الحالي", f"{money(pi['avg'])} ر.س" if pi["avg"] else "-")
                m[1].metric("الكمية المتواجدة في المخزن", f"{pi['qty']:,.3f} {pi['unit']}")
                m[2].metric("آخر سعر شراء", f"{money(pi['last'])} ر.س" if pi["last"] else "-")
                if pi["last"]:
                    st.caption(" • ".join(x for x in (
                        f"{L('آخر شراء')}: {pi['last_date']}" if pi["last_date"] else "", pi["last_party"] or "",
                        L("من بيانات مستوردة") if pi["last_src"] == "import" else "") if x))
        c1, c2, c3 = st.columns([1, 1, 1])
        default_price = (cat[item][2] if sales else cat[item][3]) if item else 0.0
        price = c1.number_input("السعر" if sales else "التكلفة", min_value=0.0, value=float(default_price), format="%.2f",
                                key=f"ord_price_{kind}_{item}")
        disc = c2.text_input("الخصم الخاص (مبلغ أو 10%)", key=f"ord_disc_{kind}") if sales else ""
        if c3.button("➕ إضافة للأمر", key=f"ord_add_{kind}", width="stretch", disabled=not item or qty <= 0):
            try:
                d = F.parse_discount(disc, round(qty * price, 2)) if sales else 0.0
                cart.append(F.make_line(item, cat[item][0], cat[item][1], qty, price, d))
                st.session_state.pop(f"ord_item_{kind}", None)
                st.session_state.pop(f"ord_disc_{kind}", None)
                st.rerun()
            except F.UserError as e:
                st.error(str(e))
        lines = list(cart)
        if lines:
            table(pd.DataFrame([(i + 1, L["code"], L["name"], L["qty"], L["price"], L["discount"], L["subtotal"], L["vat"],
                                 L["total"]) for i, L in enumerate(lines)],
                               columns=["#", "الكود", "الصنف", "الكمية", "السعر", "الخصم", "قبل الضريبة", "الضريبة", "الإجمالي"]),
                  money_cols=["السعر", "الخصم", "قبل الضريبة", "الضريبة", "الإجمالي"], qty_cols=["الكمية"])
            c1, c2 = st.columns([3, 1])
            rm = c1.selectbox("حذف سطر", list(range(len(lines))), index=None, key=f"ord_rm_{kind}",
                              format_func=lambda i: f"{i + 1}) {lines[i]['name']} × {lines[i]['qty']:g}",
                              placeholder="اختر سطراً لحذفه", label_visibility="collapsed")
            if c2.button("🗑️ حذف", key=f"ord_rm_go_{kind}", disabled=rm is None, width="stretch"):
                cart.pop(rm)
                st.session_state.pop(f"ord_rm_{kind}", None)
                st.rerun()
        else:
            st.caption("لم تُضف أصناف بعد. السعر الافتراضي من بطاقة الصنف ويمكن تعديله.")
        for p in problems:
            st.error(p)
        if lines:
            sub, vat = sum(l["subtotal"] for l in lines), sum(l["vat"] for l in lines)
            st.caption(f"عدد الأصناف: {len(lines)}   |   قبل الضريبة: {money(sub)}   |   الضريبة: {money(vat)}   |   "
                       f"الإجمالي: {money(sub + vat)} ر.س")
            if sales and party:
                cst = F.credit_status(party, round(sub + vat, 2), "order")
                if cst["exceeded"]:
                    (st.error if cst["policy"] == F.POLICY_BLOCK else st.warning)("⚠ " + cst["message"].replace("\n", "  \n"))
        override = False
        if sales and U()["is_admin"]:
            override = st.checkbox("موافقة المدير على تجاوز الحد الائتماني (عند سياسة المنع)", key=f"ord_over_{kind}")
        if st.button(f"💾 حفظ {'أمر البيع' if sales else 'أمر الشراء'}", type="primary", key=f"ord_save_{kind}",
                     disabled=not (party and lines) or bool(problems)):
            ok, oid = run_safe(F.create_order, kind, o_date.isoformat(), (party, parts[party]), notes, lines,
                               exp.isoformat() if exp else None, rep, override)
            if ok:
                st.session_state[f"ord_cart_{kind}"] = []
                st.session_state[f"ord_last_{kind}"] = oid
                flash(f"تم حفظ الأمر رقم {oid}. المخزن لم يتأثر بعد.")
                st.rerun()
        last = st.session_state.get(f"ord_last_{kind}")
        if last and can(f"{kind}.{'delivery' if sales else 'receipt'}"):
            st.button(f"➡️ ترحيل الأمر {last} إلى {noun} (كل الأصناف والكميات تلقائياً)", type="primary",
                      key=f"ord_go_last_{kind}", on_click=go_to, args=(kind,),
                      kwargs={f"flow_view_{kind}": "ful", f"ful_order_{kind}": last, f"ord_last_{kind}": None})
        st.divider()
    c = F.FLOW[kind]
    with F.db() as conn:
        rows = conn.execute(f"SELECT o.order_id, o.order_date, o.{c['pname']}, o.status, o.total_amount, "
                            f"COALESCE(SUM(l.quantity),0), COALESCE(SUM(l.{c['done']}),0) FROM {c['order']} o "
                            f"LEFT JOIN {c['olines']} l ON l.order_id=o.order_id "
                            + ("" if sales else "WHERE COALESCE(o.order_kind,'')<>'service' ")
                            + "GROUP BY o.order_id ORDER BY o.order_id DESC LIMIT 300").fetchall()
    st.markdown(f"#### 📋 {'أوامر البيع' if sales else 'أوامر الشراء'}")
    df = pd.DataFrame([(r[0], r[1], r[2], r[3], r[4], (r[6] / r[5] * 100) if r[5] else 0.0) for r in rows],
                      columns=["رقم الأمر", "التاريخ", who, "الحالة", "الإجمالي", "% المنفّذ"])
    st.caption("👁️ العين تفتح الأمر في نافذة عائمة: ومنها مباشرةً ← إذن التسليم/الاستلام ← الفاتورة النهائية.")
    sel = table(df, money_cols=["الإجمالي"], pct_cols=["% المنفّذ"], height=320, select_key=f"ord_tbl_{kind}",
                quick_view=[{"t": "order", "k": kind, "id": r[0]} for r in rows])
    if sel:
        oid, status = rows[sel[0]][0], rows[sel[0]][3]
        if status not in F.OPEN_BLOCKED and can(f"{kind}.{'delivery' if sales else 'receipt'}"):
            st.button(f"➡️ ترحيل الأمر {oid} إلى {noun}", type="primary", key=f"ord_go_{kind}", on_click=go_to,
                      args=(kind,), kwargs={f"flow_view_{kind}": "ful", f"ful_order_{kind}": oid, f"ord_tbl_{kind}": None})
        else:
            st.caption(f"الأمر {oid} حالته «{status}» ولا يمكن تنفيذه.")


def fulfil_section(kind):
    sales = kind == "sales"
    noun = "إذن التسليم" if sales else "إذن الاستلام"
    c = F.FLOW[kind]
    ph = ",".join("?" * len(F.OPEN_BLOCKED))
    with F.db() as conn:
        orders = conn.execute(f"SELECT order_id, order_date, {c['pname']}, status FROM {c['order']} WHERE status NOT IN ({ph}) "
                              + ("" if sales else "AND COALESCE(order_kind,'')<>'service' ")
                              + "ORDER BY order_id DESC", F.OPEN_BLOCKED).fetchall()
    opts = {o[0]: f"أمر {o[0]} — {o[2]} ({o[1]}) — {o[3]}" for o in orders}
    key = f"ful_order_{kind}"
    if st.session_state.get(key) not in opts:
        st.session_state.pop(key, None)
    st.markdown(f"#### {'🚚' if sales else '📥'} {noun} من أمر")
    oid = st.selectbox("الأمر", list(opts), format_func=opts.get, index=None, key=key,
                       placeholder="اختر أمراً مفتوحاً (أو استخدم «ترحيل إلى إذن» من شاشة الأوامر)")
    if oid:
        with F.db() as conn:
            rows = conn.execute(f"SELECT l.line_id, l.item_code, l.item_name, l.quantity, l.{c['done']}, l.{c['oprice']}, "
                                f"COALESCE(i.quantity,0) FROM {c['olines']} l LEFT JOIN inventory i ON i.item_code=l.item_code "
                                f"WHERE l.order_id=? ORDER BY l.line_id", (oid,)).fetchall()
        st.caption("الكميات معبأة تلقائياً بالمتبقي من الأمر" + (" (بحد أقصى المتاح بالمخزن)" if sales else
                   " (السعر مقفول على سعر أمر الشراء)") + ". عدّل «الكمية الآن» للتنفيذ الجزئي.")
        inputs = []
        for lid, code, name, q, done, price, stock in rows:
            rem = max(q - done, 0.0)
            now = min(rem, max(stock, 0.0)) if sales else rem
            with st.container(border=True):
                info = (f"**{code} - {name}**  \nالمطلوب {q:g}  •  المنفّذ {done:g}  •  المتبقي {rem:g}  •  "
                        + (f"المتاح بالمخزن {stock:g}" if sales else f"السعر {money(price)} 🔒"))
                if sales:
                    c1, c2 = st.columns([3, 1])
                    c1.markdown(info)
                    qv = c2.number_input("الكمية الآن", 0.0, float(rem), float(now), format="%.3f",
                                         key=f"ful_q_{kind}_{oid}_{lid}", disabled=rem <= 0)
                    inputs.append((lid, qv, None, None))
                else:
                    st.markdown(info)
                    c1, c2, c3 = st.columns(3)
                    qv = c1.number_input("الكمية الآن", 0.0, float(rem), float(now), format="%.3f",
                                         key=f"ful_q_{kind}_{oid}_{lid}", disabled=rem <= 0)
                    pd_ = c2.date_input("تاريخ الإنتاج", None, key=f"ful_p_{kind}_{oid}_{lid}", format="YYYY-MM-DD")
                    ed_ = c3.date_input("تاريخ الانتهاء", None, key=f"ful_e_{kind}_{oid}_{lid}", format="YYYY-MM-DD")
                    inputs.append((lid, qv, pd_.isoformat() if pd_ else None, ed_.isoformat() if ed_ else None))
        c1, c2 = st.columns(2)
        f_date = c1.date_input("تاريخ " + noun, date.today(), key=f"ful_date_{kind}", format="YYYY-MM-DD")
        notes = c2.text_input("ملاحظات", key=f"ful_notes_{kind}")
        ref = st.text_input("رقم مستند المورد", key=f"ful_ref_{kind}") if not sales else ""
        override = sales and U()["is_admin"] and st.checkbox("موافقة المدير على تجاوز الحد الائتماني (عند سياسة المنع)",
                                                              key=f"ful_over_{kind}")
        create_ok = can(f"{kind}.{'delivery' if sales else 'receipt'}_create")
        ups = None
        if not sales and create_ok:
            ups = st.file_uploader("📎 فاتورة المورد الورقية (صورة / PDF) — تُحفظ مع إذن الاستلام", accept_multiple_files=True,
                                   key=f"ful_files_{kind}",
                                   type=["pdf", "png", "jpg", "jpeg", "gif", "bmp", "webp", "tif", "tiff", "heic"])
        if not create_ok:
            st.info("👁 عرض فقط: التنفيذ والاعتماد غير متاحين لصلاحياتك.")
        elif st.button(f"💾 حفظ {noun}", type="primary", key=f"ful_save_{kind}"):
            entries = [(lid, float(qv or 0), None, pdv, edv) for lid, qv, pdv, edv in inputs]
            if F.period_is_closed(f_date.isoformat()) and not U()["is_admin"]:
                st.error("هذا التاريخ مغلق بالإغلاق اليومي.")
            else:
                ok, fid = run_safe(F.fulfil_order, kind, oid, f_date.isoformat(), notes, entries, ref, bool(override))
                if ok:
                    n_att = 0
                    for up in ups or []:
                        ok_a, _ = run_safe(F.add_receipt_attachment, fid, up.name, up.getvalue())
                        n_att += bool(ok_a)
                    st.session_state[f"ful_last_{kind}"] = fid
                    st.session_state.pop(key, None)
                    st.session_state.pop(f"ful_files_{kind}", None)
                    flash(f"تم حفظ {noun} رقم {fid} وتحديث المخزن." + (f" 📎 أُرفق {n_att} ملف لفاتورة المورد." if n_att else ""))
                    st.rerun()
    last = st.session_state.get(f"ful_last_{kind}")
    if last and can(f"{kind}.invoices"):
        st.button(f"🧾 إصدار فاتورة من {noun} رقم {last} (للمراجعة والاعتماد)", type="primary", key=f"ful_inv_last_{kind}",
                  on_click=go_to, args=(kind,), kwargs={f"flow_view_{kind}": "review", f"review_ful_{kind}": last,
                                                         f"ful_last_{kind}": None})
    st.divider()
    with F.db() as conn:
        regs = conn.execute(f"SELECT f.{c['fid']}, f.{c['fdate']}, f.order_id, f.{c['pname']}, COUNT(l.line_id), "
                            f"COALESCE(SUM({c['fval']}),0), f.invoice_id FROM {c['ful']} f LEFT JOIN {c['flines']} l "
                            f"ON l.{c['fid']}=f.{c['fid']} GROUP BY f.{c['fid']} ORDER BY f.{c['fid']} DESC LIMIT 300").fetchall()
    st.markdown(f"#### 📒 سجل {'أذون التسليم' if sales else 'أذون الاستلام'}")
    df = pd.DataFrame([(r[0], r[1], r[2], r[3], r[4], r[5], F.invoice_number(kind, r[6]) if r[6] else "غير مفوتر")
                       for r in regs], columns=["رقم الإذن", "التاريخ", "رقم الأمر", "الطرف", "البنود", "القيمة", "الفاتورة"])
    sel = table(df, money_cols=["القيمة"], height=320, select_key=f"ful_tbl_{kind}",
                quick_view=[{"t": "ful", "k": kind, "id": r[0]} for r in regs])
    if sel and not regs[sel[0]][6] and can(f"{kind}.invoices"):
        st.button(f"🧾 إصدار فاتورة من الإذن {regs[sel[0]][0]}", type="primary", key=f"ful_inv_{kind}", on_click=go_to,
                  args=(kind,), kwargs={f"flow_view_{kind}": "review", f"review_ful_{kind}": regs[sel[0]][0],
                                        f"ful_tbl_{kind}": None})
    if sel and not sales:   # مرفقات فاتورة المورد على الإذن المحدد
        with st.container(border=True):
            st.caption(f"إذن الاستلام رقم {regs[sel[0]][0]} — {regs[sel[0]][3]}")
            attachments_box("receipt", regs[sel[0]][0])


def invoice_review_section(kind):
    """مسودة الفاتورة من الإذن: البنود والضريبة والإجمالي جاهزة للمراجعة، ثم «اعتماد وإصدار»."""
    sales = kind == "sales"
    fid = st.session_state.get(f"review_ful_{kind}")
    c = F.FLOW[kind]
    with F.db() as conn:
        h = conn.execute(f"SELECT {c['pcode']}, {c['pname']}, invoice_id, {c['fdate']} FROM {c['ful']} WHERE {c['fid']}=?",
                         (fid,)).fetchone() if fid else None
        if h:
            raw = (conn.execute("SELECT item_code, item_name, unit, quantity, unit_price, COALESCE(discount_amount,0) "
                                "FROM sales_delivery_lines WHERE delivery_id=? ORDER BY line_id", (fid,)).fetchall() if sales else
                   conn.execute("SELECT item_code, item_name, unit, quantity, unit_cost, 0 FROM purchase_receipt_lines "
                                "WHERE receipt_id=? ORDER BY line_id", (fid,)).fetchall())
    if not h:
        st.info("اختر إذناً من «الأذون» ثم «إصدار فاتورة».")
        return
    if h[2]:
        st.success(f"الإذن {fid} مفوتر بالفعل (فاتورة {F.invoice_number(kind, h[2])}).")
        return
    lines = [F.make_line(*r) for r in raw]
    st.markdown(f"#### 🧾 مراجعة {'الفاتورة الضريبية' if sales else 'فاتورة المورد'} قبل الاعتماد")
    st.caption(f"من {'إذن التسليم' if sales else 'إذن الاستلام'} رقم {fid} ({h[3]})   |   {h[0]} - {h[1]}")
    table(pd.DataFrame([(L["code"], L["name"], L["qty"], L["price"], L["discount"], L["subtotal"], L["vat"], L["total"])
                        for L in lines], columns=["الكود", "الصنف", "الكمية", "السعر", "الخصم", "قبل الضريبة",
                                                  "الضريبة 15%", "الإجمالي"]),
          money_cols=["السعر", "الخصم", "قبل الضريبة", "الضريبة 15%", "الإجمالي"], qty_cols=["الكمية"])
    sub, vat = sum(L["subtotal"] for L in lines), sum(L["vat"] for L in lines)
    m = st.columns(3)
    m[0].metric("قبل الضريبة", money(sub))
    m[1].metric("الضريبة 15%", money(vat))
    m[2].metric("الإجمالي", money(sub + vat))
    if sales:
        cst = F.credit_status(h[0], 0.0, "invoice")
        if cst["exceeded"]:
            st.warning("⚠ " + cst["message"].replace("\n", "  \n"))
    c1, c2, c3 = st.columns(3)
    d = c1.date_input("تاريخ الفاتورة", date.today(), key=f"rv_date_{kind}", format="YYYY-MM-DD")
    notes = c2.text_input("ملاحظات", key=f"rv_notes_{kind}")
    ref = c3.text_input("رقم فاتورة المورد", key=f"rv_ref_{kind}") if not sales else ""
    if st.button("✅ اعتماد وإصدار الفاتورة", type="primary", key=f"rv_go_{kind}"):
        ok, res = run_safe(F.invoice_unbilled_selection, kind, [fid], d.isoformat(), notes, ref, allow_closed=U()["is_admin"])
        if ok:
            st.session_state.pop(f"review_ful_{kind}", None)
            st.session_state[f"inv_open_{kind}"] = res[0]
            flash(f"تم إصدار الفاتورة رقم {F.invoice_number(kind, res[0])} بإجمالي {money(res[1])} ر.س")
            st.session_state[f"_flow_goto_{kind}"] = "inv"   # يُطبق قبل رسم محدد الأقسام في التحديث التالي
            st.rerun()


# ============================================================
# 💼 عمولات المناديب التفاعلية (نسبة موحدة أو تعديل مباشر لكل مندوب)
# ============================================================
def commissions_tab():
    c1, c2 = st.columns(2)
    d1 = c1.date_input("من تاريخ", date.today().replace(day=1), key="com_from", format="YYYY-MM-DD")
    d2 = c2.date_input("إلى تاريخ", date.today(), key="com_to", format="YYYY-MM-DD")
    if d1 > d2:
        st.warning("تاريخ البداية بعد تاريخ النهاية.")
        return
    c1, c2, c3 = st.columns(3)
    bases = list(F.COMMISSION_BASES)
    base = c1.selectbox("أساس الاحتساب", bases, index=bases.index(F.commission_base()), format_func=F.COMMISSION_BASES.get,
                        key="com_base")
    use_uniform = c2.toggle("نسبة موحدة للكل", key="com_use_uni")
    uniform = c3.number_input("النسبة الموحدة %", 0.0, 100.0, 2.0, 0.25, key="com_uni", disabled=not use_uniform)
    uniform = float(uniform) if use_uniform else None
    rates = st.session_state.setdefault("com_rates", {})
    p = dict(d_from=d1.isoformat(), d_to=d2.isoformat())
    ok, res = run_safe(F.commission_rows, p, rates, uniform, base)
    if not ok:
        return
    rows, base = res
    rows = sorted(rows, key=lambda r: r[1])   # ترتيب ثابت بالاسم حتى تبقى التعديلات على نفس الصف
    df = pd.DataFrame([(r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows],
                      columns=["المندوب", "نسبة العمولة %", "صافي المبيعات", "التحصيلات", "أساس الاحتساب", "العمولة المستحقة",
                               "ملاحظات"])
    ed_key = f"com_ed_{d1}_{d2}_{base}_{uniform}"

    def on_edit():
        changes = st.session_state[ed_key].get("edited_rows", {})
        for idx, ch in changes.items():
            if "نسبة العمولة %" in ch and int(idx) < len(rows):
                v = ch["نسبة العمولة %"]
                rates[rows[int(idx)][1]] = None if v is None else float(v)

    def clear_edits():
        st.session_state["com_rates"] = {}
        st.session_state.pop(ed_key, None)

    def save_rates():
        ok, n = run_safe(F.save_commission_rates, {r[1]: r[2] for r in rows})
        if ok:
            if U()["is_admin"]:
                F.set_commission_base(base)
            clear_edits()
            flash(f"تم حفظ نسب {n} مندوب في سجل المناديب.")

    m = st.columns(3)
    m[0].metric("إجمالي العمولات المستحقة", money(df["العمولة المستحقة"].sum()))
    m[1].metric("إجمالي أساس الاحتساب", money(df["أساس الاحتساب"].sum()))
    m[2].metric("عدد المناديب", len(df))
    st.caption("✏️ عدّل «نسبة العمولة %» مباشرة أمام أي مندوب؛ العمولة والإجماليات تُحتسب فوراً. "
               "التعديل المباشر يتقدم على النسبة الموحدة.")
    edit_df = df[["المندوب", "نسبة العمولة %", "العمولة المستحقة"]]
    st.data_editor(edit_df, key=ed_key, hide_index=True, width="stretch", on_change=on_edit,
                   disabled=["المندوب", "العمولة المستحقة"],
                   column_config={"المندوب": st.column_config.Column(width="medium", alignment="right"),
                                  "نسبة العمولة %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, step=0.25,
                                                                                  format="%.2f", alignment="right"),
                                  "العمولة المستحقة": st.column_config.NumberColumn(format="%.2f", alignment="right")})
    with st.expander("📊 التفاصيل الكاملة (المبيعات، التحصيلات، أساس الاحتساب)", expanded=True):
        table(df, money_cols=["صافي المبيعات", "التحصيلات", "أساس الاحتساب", "العمولة المستحقة"],
              pct_cols=[], qty_cols=["نسبة العمولة %"])
    c1, c2 = st.columns(2)
    c1.button("↺ إلغاء التعديلات", key="com_reset", width="stretch", on_click=clear_edits)
    c2.button("💾 حفظ النسب في سجل المناديب", key="com_save", width="stretch", on_click=save_rates,
              disabled=not (U()["is_admin"] or can("reps")))
    rep = F.run_report("commissions", dict(p, rates=rates, uniform=uniform, base=base))
    c1, c2 = st.columns(2)
    with c1:
        download_on_demand("Excel", f"com_x_{d1}_{d2}_{base}_{uniform}_{sorted(rates.items())}", F.export_report_xlsx, ".xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "commissions.xlsx", rep)
    with c2:
        download_on_demand("PDF", f"com_p_{d1}_{d2}_{base}_{uniform}_{sorted(rates.items())}", F.build_report_pdf, ".pdf",
                           "application/pdf", "commissions.pdf", rep)


# ============================================================
# 👁️ المعاينة السريعة + السلاسل المنبثقة المتتابعة (Quick View / Chained Modals)
# نافذة منبثقة واحدة تعرض «مكدّس خطوات»: أمر بيع ← إذن تسليم ← فاتورة نهائية (أو قيد، طرف، صنف...).
# - الانتقال للخطوة التالية بزر مباشر بدون إغلاق النافذة والبحث من جديد.
# - شريط مسار (Breadcrumb) قابل للنقر + «رجوع للخطوة السابقة» + «إغلاق».
# - المدخلات (الكميات، التاريخ، الملاحظات...) محفوظة في السلسلة نفسها: لا تضيع بالرجوع أو الإغلاق، ويمكن استئنافها.
# ============================================================
CHAIN = "fz_chain"
CHAIN_PARKED = "fz_chain_parked"   # معاينة مغلقة بها مدخلات غير محفوظة: تبقى قابلة للاستئناف عند فتح معاينة أخرى
CHAIN_SEQ = "fz_chain_seq"         # عدّاد متزايد دائماً حتى لا تتشارك سلسلتان مفاتيح عناصر الإدخال
EYE_COL = "👁️"


def _chain():
    return st.session_state.get(CHAIN) or {}


def chain_open(step):
    """يبدأ سلسلة جديدة من خطوة واحدة ويفتح النافذة (يُستدعى من callback أو قبل نهاية التشغيل)."""
    cur = _chain()
    if cur and not cur.get("open") and cur.get("stack") and any(v not in (None, "", False, 0) for v in cur.get("inputs", {}).values()):
        st.session_state[CHAIN_PARKED] = cur
    seq = max(st.session_state.get(CHAIN_SEQ, 0), cur.get("seq", 0)) + 1
    st.session_state[CHAIN_SEQ] = seq
    st.session_state[CHAIN] = {"stack": [step], "open": True, "inputs": {}, "seq": seq}


def chain_push(step):
    ch = _chain()
    if ch:
        ch["stack"].append(step)


def chain_replace(step):
    """يستبدل الخطوة الحالية (مثلاً: بعد حفظ إذن التسليم تصبح الخطوة «عرض الإذن المحفوظ»)."""
    ch = _chain()
    if ch and ch["stack"]:
        ch["stack"][-1] = step


def chain_back():
    ch = _chain()
    if ch and len(ch["stack"]) > 1:
        ch["stack"].pop()


def chain_goto(i):
    ch = _chain()
    if ch:
        del ch["stack"][i + 1:]


def chain_close():
    """يغلق النافذة مع الإبقاء على الخطوات والمدخلات (زر «استئناف» في رأس الصفحة يعيد فتحها)."""
    ch = _chain()
    if ch:
        ch["open"] = False


def chain_resume():
    ch = _chain()
    if ch and ch.get("stack"):
        ch["open"] = True


def chain_discard():
    st.session_state.pop(CHAIN, None)


def chain_resume_parked():
    """يستأنف المعاينة السابقة المحفوظة بمدخلاتها (وتُركن الحالية المغلقة إن كان بها مدخلات)."""
    parked = st.session_state.pop(CHAIN_PARKED, None)
    if not parked:
        return
    cur = _chain()
    if cur and not cur.get("open") and cur.get("stack") and cur.get("inputs"):
        st.session_state[CHAIN_PARKED] = cur
    parked["open"] = True
    st.session_state[CHAIN] = parked


def chain_discard_parked():
    st.session_state.pop(CHAIN_PARKED, None)


def _ckey(name):
    return f"fzc_{_chain().get('seq', 0)}_{name}"


def chain_input(name, default):
    """مفتاح عنصر إدخال داخل السلسلة: قيمته تُستعاد من مدخلات السلسلة المحفوظة (لا تضيع بالرجوع/الإغلاق)."""
    wk = _ckey(name)
    if wk not in st.session_state:
        st.session_state[wk] = _chain().get("inputs", {}).get(name, default)
    return wk


def _chain_save_inputs():
    ch = _chain()
    if not ch:
        return
    prefix = _ckey("")
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and k.startswith(prefix):
            ch["inputs"][k[len(prefix):]] = st.session_state[k]


def _chain_forget(pattern):
    """ينسى مدخلات خطوة بعد حفظها (حتى لا تُعبَّأ بها الخطوة التالية من نفس المستند). pattern: تعبير منتظم للاسم."""
    ch = _chain()
    if not ch:
        return
    rx = re.compile(pattern)
    for name in [n for n in ch["inputs"] if rx.match(n)]:
        ch["inputs"].pop(name, None)
        st.session_state.pop(_ckey(name), None)


def _qv_on_select(key):
    """نقرة على خلية 👁️ في جدول ← فتح المعاينة السريعة لهذا الصف (ثم إلغاء تحديد الخلية لتعمل النقرة التالية)."""
    state = st.session_state.get(key)
    try:
        sel = state["selection"]
        cells = list(sel.get("cells", []) if isinstance(sel, dict) else getattr(sel, "cells", []))
        rows = list(sel.get("rows", []) if isinstance(sel, dict) else getattr(sel, "rows", []))
    except (KeyError, TypeError, AttributeError):
        return
    if not cells:
        return
    r, col = cells[0][0], cells[0][1]
    if col != EYE_COL:
        return
    steps = st.session_state.get("_qv_map", {}).get(key) or []
    if 0 <= r < len(steps) and steps[r]:
        (chain_push if _chain().get("open") else chain_open)(steps[r])   # من جدول داخل النافذة: خطوة تالية مع إمكانية الرجوع
    try:
        st.session_state[key] = {"selection": {"rows": rows, "columns": [], "cells": []}}
    except Exception:  # noqa: BLE001  نسخ أقدم لا تسمح بضبط التحديد برمجياً
        pass


# ---------- أدوات العرض داخل النافذة
def _qv_head(title, subtitle="", chips=()):
    """رأس المستند داخل النافذة: عنوان بارز + سطر فرعي + شارات الحالة (ok / warn / bad / info)."""
    chip_html = "".join(f'<span class="fz-badge {tone}">{html.escape(str(t))}</span>' for t, tone in chips if t)
    st.markdown(f'<div class="fz-qv-head"><div class="fz-qv-t">{html.escape(title)}</div>'
                + (f'<div class="fz-qv-s">{html.escape(subtitle)}</div>' if subtitle else "")
                + (f'<div class="fz-qv-chips">{chip_html}</div>' if chip_html else "") + '</div>',
                unsafe_allow_html=True)


def _qv_facts(pairs):
    """بطاقة حقائق (المفتاح ← القيمة) بخط واضح؛ الأرقام بخط أرقام ثابت العرض."""
    cells = "".join(f'<div class="fz-fact"><span class="k">{html.escape(str(k))}</span>'
                    f'<span class="v">{html.escape(str(v if v not in (None, "") else "-"))}</span></div>'
                    for k, v in pairs)
    st.markdown(f'<div class="fz-facts">{cells}</div>', unsafe_allow_html=True)


def _doc_user(table_name, ref):
    """منشئ المستند ووقته: عمود created_by للجداول المتتبَّعة، وإلا أول من عدّله في سجل التدقيق (إن وُجد)."""
    keys = {"journal_entries": "entry_id", "sales_invoices": "invoice_id", "purchase_invoices": "purchase_id",
            "cash_transactions": "trans_id"}
    try:
        with F.db() as conn:
            if table_name in keys:
                r = conn.execute(f"SELECT created_by, created_at FROM {table_name} WHERE {keys[table_name]}=?",
                                 (ref,)).fetchone()
                if r and r[0]:
                    return r
            r = conn.execute("SELECT username, logged_at FROM audit_log WHERE table_name=? AND doc_ref=? "
                             "ORDER BY log_id LIMIT 1", (table_name, str(ref))).fetchone()
        return r or (None, None)
    except sqlite3.Error:
        return None, None


def _kind_noun(kind):
    sales = kind == "sales"
    return dict(order="أمر بيع" if sales else "أمر شراء", ful="إذن تسليم" if sales else "إذن استلام",
                inv="فاتورة ضريبية" if sales else "فاتورة مورد", party="العميل" if sales else "المورد",
                ful_perm=f"{kind}.{'delivery' if sales else 'receipt'}")


def _step_label(step):
    t = step.get("t")
    try:
        if t == "journal":
            return f"قيد #{step['id']}"
        if t == "order":
            return f"{_kind_noun(step['k'])['order']} #{step['id']}"
        if t == "deliver":
            return f"{_kind_noun(step['k'])['ful']} جديد ← أمر #{step['order']}"
        if t == "ful":
            return f"{_kind_noun(step['k'])['ful']} #{step['id']}"
        if t == "review":
            return f"فاتورة نهائية (مسودة) ← إذن #{step['ful']}"
        if t == "invoice":
            return f"{_kind_noun(step['k'])['inv']} {F.invoice_number(step['k'], step['id'])}"
        if t == "partner":
            return f"{ {'customer': 'العميل', 'supplier': 'المورد'}.get(step['role'], 'العميل/المورد')} {step['code']}"
        if t in ("voucher", "discount", "return"):
            return f"{ {'voucher': 'سند', 'discount': 'إشعار خصم', 'return': 'مرتجع'}[t]} #{step['id']}"
        if t == "asset":
            return f"أصل #{step['id']}"
        if t == "item":
            return f"صنف {step['code']}"
        if t == "account":
            return f"حساب {step['code']}"
    except Exception:  # noqa: BLE001
        pass
    return "تفاصيل"


def _step_allowed(step):
    t = step.get("t")
    if t == "journal":
        return can("journal")
    if t in ("order", "deliver", "ful", "review", "invoice"):
        k = step["k"]
        need = {"order": f"{k}.orders", "deliver": _kind_noun(k)["ful_perm"], "ful": _kind_noun(k)["ful_perm"],
                "review": f"{k}.invoices", "invoice": f"{k}.invoices"}[t]
        return can(need) or (t == "invoice" and can(f"{k}.direct"))
    if t == "partner":
        if step["role"] == "both":
            return can_fin("customer") and can_fin("supplier")
        return can("customers" if step["role"] == "customer" else "suppliers") or can_fin(step["role"])
    if t == "voucher":
        return can("cash") or can("statement") or can("reports")
    if t == "discount":
        return can("discounts") or can("statement") or can("sales.discount") or can("purchase.discount")
    if t == "return":
        return can("returns") or can("statement")
    if t == "item":
        return can("inventory")
    if t == "account":
        return can("ledger")
    if t == "asset":
        return can("assets")
    return False


def _go_btn(label, step, key, primary=False):
    """زر انتقال لخطوة تالية داخل نفس النافذة (يظهر فقط لو الصلاحية تسمح)."""
    if _step_allowed(step):
        st.button(label, key=key, type="primary" if primary else "secondary", width="stretch",
                  on_click=chain_push, args=(step,))


def _leave_to(page, **state):
    """إغلاق النافذة والانتقال لصفحة في البرنامج (callback)."""
    chain_close()
    go_to(page, **state)


# ---------- 📓 القيد اليومي
def _qv_journal(step):
    eid = step["id"]
    with F.db() as conn:
        h = conn.execute("SELECT entry_id, entry_date, COALESCE(description,''), created_at, source_type, source_id "
                         "FROM journal_entries WHERE entry_id=?", (eid,)).fetchone()
        lines = conn.execute("SELECT account_code, account_name, debit, credit, COALESCE(memo,'') FROM journal_lines "
                             "WHERE entry_id=? ORDER BY line_id", (eid,)).fetchall() if h else []
    if not h:
        st.error("القيد غير موجود (ربما حُذف).")
        return
    td, tc = round(sum(l[2] or 0 for l in lines), 2), round(sum(l[3] or 0 for l in lines), 2)
    diff = round(td - tc, 2)
    balanced = abs(diff) <= 0.005
    user, at = _doc_user("journal_entries", eid)
    kind = "يدوي" if not h[4] else f"آلي ({h[4]}{' #' + str(h[5]) if h[5] else ''})"
    _qv_head(f"قيد يومية رقم {eid}", h[2],
             [("مرحّل", "ok"), ("متزن ✓" if balanced else f"غير متزن ✗ فرق {money(diff)}", "ok" if balanced else "bad"),
              (kind, "info")])
    _qv_facts([("رقم القيد", eid), ("التاريخ", h[1]), ("النوع", kind), ("العملة", "ريال سعودي (SAR)"),
               ("الحالة", "مرحّل"), ("عدد السطور", len(lines)), ("سُجّل بواسطة", user or "-"),
               ("وقت التسجيل", at or h[3] or "-")])
    m = st.columns(3)
    m[0].metric("إجمالي المدين", money(td))
    m[1].metric("إجمالي الدائن", money(tc))
    m[2].metric("الفرق", money(diff), "متزن" if balanced else "غير متزن", delta_color="off" if balanced else "inverse")
    table(pd.DataFrame(lines, columns=["الحساب", "اسم الحساب", "مدين", "دائن", "البيان"]), money_cols=["مدين", "دائن"],
          height=min(80 + 36 * len(lines), 380))
    rep = F.Report(f"قيد يومية رقم {eid}", [("الحساب", "t"), ("اسم الحساب", "t"), ("مدين", "m"), ("دائن", "m"), ("البيان", "t")],
                   lines, ("", "الإجمالي", td, tc, ""), [f"البيان: {h[2]}", f"الحالة: مرحّل — {'متزن' if balanced else 'غير متزن'}"],
                   f"التاريخ: {h[1]}")
    c1, c2 = st.columns(2)
    with c1:
        download_on_demand("طباعة القيد PDF", f"qv_jv_{eid}", F.build_report_pdf, ".pdf", "application/pdf",
                           f"journal_{eid}.pdf", rep)
    with c2:
        if h[4]:
            st.caption("🔒 قيد آلي: يُعكس أو يُعدَّل من مستنده الأصلي فقط.")
        elif (prev_rev := F.find_journal_reversal(eid)) is not None:
            st.caption(f"↩️ تم عكس هذا القيد بالقيد رقم {prev_rev}.")
            st.button(f"فتح القيد العكسي #{prev_rev}", key=f"qv_jv_revopen_{eid}", width="stretch",
                      on_click=chain_push, args=({"t": "journal", "id": prev_rev},))
        elif U()["is_admin"] or can("modify"):
            sure = st.checkbox("تأكيد إنشاء قيد عكسي بتاريخ اليوم", key=_ckey(f"jv_rev_ok_{eid}"))
            if st.button("↩️ قيد عكسي", key=f"qv_jv_rev_{eid}", disabled=not sure, width="stretch"):
                today = date.today().isoformat()
                if F.period_is_closed(today) and not U()["is_admin"]:
                    st.error("تاريخ اليوم مغلق بالإغلاق اليومي.")
                else:
                    ok, res = run_safe(F.reverse_journal, eid, today)
                    if ok:
                        _chain_forget(rf"^jv_rev_ok_{eid}$")
                        flash(f"تم إنشاء القيد العكسي رقم {res[0]}.")
                        chain_push({"t": "journal", "id": res[0]})
                        st.rerun()
        else:
            st.caption("القيد العكسي متاح للمدير ولمن لديه صلاحية التعديل.")
    if is_editor() and not h[4]:
        box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"qv_x_je_{eid}")
        if box.open:
            with box:
                journal_edit_form(eid, "qv")
    attachments_box("journal", eid, "qv")


# ---------- 📝 الأمر (بيع / شراء)
def _qv_order(step):
    kind, oid = step["k"], step["id"]
    c, n = F.FLOW[kind], _kind_noun(kind)
    sales = kind == "sales"
    disc = "COALESCE(discount_amount,0)" if sales else "0"
    with F.db() as conn:
        h = conn.execute(f"SELECT order_date, {c['pcode']}, {c['pname']}, COALESCE({c['rep']},''), status, subtotal, "
                         f"vat_amount, total_amount, COALESCE(notes,''), expected_date FROM {c['order']} WHERE order_id=?",
                         (oid,)).fetchone()
        lines = conn.execute(f"SELECT item_code, item_name, quantity, {c['done']}, {c['oprice']}, {disc}, total_amount "
                             f"FROM {c['olines']} WHERE order_id=? ORDER BY line_id", (oid,)).fetchall() if h else []
        fuls = conn.execute(f"SELECT {c['fid']}, {c['fdate']}, invoice_id FROM {c['ful']} WHERE order_id=? "
                            f"ORDER BY {c['fid']}", (oid,)).fetchall() if h else []
    if not h:
        st.error("الأمر غير موجود.")
        return
    q_all = sum(l[2] or 0 for l in lines)
    q_done = sum(l[3] or 0 for l in lines)
    pct = (q_done / q_all * 100) if q_all else 0.0
    is_open = h[4] not in F.OPEN_BLOCKED
    _qv_head(f"{n['order']} رقم {oid}", f"{h[1]} - {h[2]}",
             [(h[4], "info" if is_open else "warn"), (f"منفّذ {pct:,.0f}%", "ok" if pct >= 99.99 else "info")])
    _qv_facts([("التاريخ", h[0]), (n["party"], f"{h[1]} - {h[2]}"), ("المندوب" if sales else "المسؤول", h[3] or "-"),
               ("موعد التنفيذ", h[9] or "-"), ("الحالة", h[4]), ("ملاحظات", h[8] or "-")])
    m = st.columns(3)
    m[0].metric("قبل الضريبة", money(h[5]))
    m[1].metric("الضريبة", money(h[6]))
    m[2].metric("الإجمالي", money(h[7]))
    table(pd.DataFrame([(a, b, q, d, max(q - d, 0), p, ds, t) for a, b, q, d, p, ds, t in lines],
                       columns=["الكود", "الصنف", "المطلوب", "المنفّذ", "المتبقي", "السعر" if sales else "التكلفة",
                                "الخصم", "الإجمالي"]),
          money_cols=["السعر", "التكلفة", "الخصم", "الإجمالي"], qty_cols=["المطلوب", "المنفّذ", "المتبقي"],
          height=min(80 + 36 * len(lines), 340))
    if is_open and q_done < q_all - 1e-9:
        if can(f"{n['ful_perm']}_create"):
            _go_btn(f"{'🚚' if sales else '📥'} الخطوة التالية: {n['ful']} من هذا الأمر (كلي أو جزئي)",
                    {"t": "deliver", "k": kind, "order": oid}, f"qv_ord_next_{kind}_{oid}", primary=True)
        else:
            st.caption(f"إنشاء {n['ful']} غير متاح لصلاحياتك.")
    if fuls:
        st.markdown(f"**{'أذون التسليم' if sales else 'أذون الاستلام'} المرتبطة بالأمر**")
        cols = st.columns(min(len(fuls), 3))
        for i, (fid, fd, inv) in enumerate(fuls):
            with cols[i % len(cols)]:
                _go_btn(f"👁️ {n['ful']} #{fid} ({fd}){' • مفوتر' if inv else ''}", {"t": "ful", "k": kind, "id": fid},
                        f"qv_ord_ful_{kind}_{oid}_{fid}")
    if is_editor():
        box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"qv_x_oe_{kind}_{oid}")
        if box.open:
            with box:
                order_edit_form(kind, oid, "qv")
    download_on_demand(f"طباعة {n['order']}", f"qv_ord_pdf_{kind}_{oid}", F.build_order_pdf, ".pdf", "application/pdf",
                       f"order_{kind}_{oid}.pdf", kind, oid)


# ---------- 🚚 إذن تسليم / استلام جديد من الأمر (محمّل تلقائياً، تسليم كلي أو جزئي)
def _qv_deliver(step):
    kind, oid = step["k"], step["order"]
    c, n = F.FLOW[kind], _kind_noun(kind)
    sales = kind == "sales"
    if not can(f"{n['ful_perm']}_create"):
        st.warning(f"إنشاء {n['ful']} غير متاح لصلاحياتك.")
        return
    with F.db() as conn:
        h = conn.execute(f"SELECT {c['pcode']}, {c['pname']}, status FROM {c['order']} WHERE order_id=?", (oid,)).fetchone()
        rows = conn.execute(f"SELECT l.line_id, l.item_code, l.item_name, l.quantity, l.{c['done']}, l.{c['oprice']}, "
                            f"COALESCE(i.quantity,0), COALESCE(l.unit,'') FROM {c['olines']} l "
                            f"LEFT JOIN inventory i ON i.item_code=l.item_code WHERE l.order_id=? ORDER BY l.line_id",
                            (oid,)).fetchall() if h else []
    if not h:
        st.error("الأمر غير موجود.")
        return
    if h[2] in F.OPEN_BLOCKED:
        st.warning(f"الأمر حالته «{h[2]}» ولا يمكن تنفيذه.")
        return
    _qv_head(f"{n['ful']} جديد من {n['order']} رقم {oid}", f"{h[0]} - {h[1]}",
             [("محمّل تلقائياً من الأمر", "info"), ("المخزن يتأثر عند الحفظ" if sales else "يُضاف للمخزن عند الحفظ", "warn")])
    lines = []
    for lid, code, name, q, done, price, stock, unit in rows:
        rem = max((q or 0) - (done or 0), 0.0)
        full = min(rem, max(stock, 0.0)) if sales else rem
        lines.append((lid, code, name, q, done, rem, full, price, stock, unit))
    mode_k = chain_input(f"dl_mode_{kind}_{oid}", "full")
    mode = st.segmented_control("نوع التنفيذ", ["full", "partial"], key=mode_k, width="stretch",
                                format_func={"full": "✅ تسليم كلي (كل المتبقي)" if sales else "✅ استلام كلي (كل المتبقي)",
                                             "partial": "✂️ تسليم جزئي (تعديل الكميات)" if sales else
                                             "✂️ استلام جزئي (تعديل الكميات)"}.get)
    entries = []
    for lid, code, name, q, done, rem, full, price, stock, unit in lines:
        with st.container(border=True):
            info = (f"**{code} - {name}**  \nالمطلوب {q:g} • المنفّذ {done:g} • المتبقي **{rem:g}** {unit}"
                    + (f" • المتاح بالمخزن {stock:g}" if sales else f" • السعر {money(price)} 🔒"))
            if mode == "partial":
                c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
                c1.markdown(info)
                qk = chain_input(f"dl_q_{kind}_{oid}_{lid}", float(full))
                if st.session_state[qk] > rem:      # الكمية المحفوظة أكبر من المتبقي الجديد
                    st.session_state[qk] = float(rem)
                qv = c2.number_input("الكمية الآن", 0.0, float(rem), key=qk, format="%.3f", disabled=rem <= 0)
            else:
                st.markdown(info + f"  \n➜ الكمية الآن: **{full:g}**")
                qv = full
                if sales and full + 1e-9 < rem:
                    st.caption(f"⚠ المتاح بالمخزن أقل من المتبقي؛ سيُسلَّم {full:g} فقط ويبقى الباقي مفتوحاً على الأمر.")
            pdv = edv = None
            if not sales:
                c1, c2 = st.columns(2)
                pdv = c1.date_input("تاريخ الإنتاج", key=chain_input(f"dl_p_{kind}_{oid}_{lid}", None), format="YYYY-MM-DD")
                edv = c2.date_input("تاريخ الانتهاء", key=chain_input(f"dl_e_{kind}_{oid}_{lid}", None), format="YYYY-MM-DD")
            entries.append((lid, float(qv or 0), None, pdv.isoformat() if pdv else None, edv.isoformat() if edv else None))
    total_now = sum(e[1] for e in entries)
    total_rem = sum(l[5] for l in lines)
    st.caption(f"إجمالي الكميات الآن: {total_now:g} من المتبقي {total_rem:g}"
               + ("  •  تنفيذ كلي" if total_now >= total_rem - 1e-9 and total_rem > 0 else "  •  تنفيذ جزئي"))
    c1, c2 = st.columns(2)
    f_date = c1.date_input(f"تاريخ {n['ful']}", key=chain_input(f"dl_date_{kind}_{oid}", date.today()), format="YYYY-MM-DD")
    notes = c2.text_input("ملاحظات", key=chain_input(f"dl_notes_{kind}_{oid}", ""))
    ref = st.text_input("رقم مستند المورد", key=chain_input(f"dl_ref_{kind}_{oid}", "")) if not sales else ""
    override = bool(sales and U()["is_admin"] and st.checkbox(
        "موافقة المدير على تجاوز الحد الائتماني (عند سياسة المنع)", key=chain_input(f"dl_over_{kind}_{oid}", False)))
    if st.button(f"💾 حفظ {n['ful']} والانتقال للخطوة التالية", type="primary", width="stretch",
                 key=f"qv_dl_save_{kind}_{oid}", disabled=total_now <= 0):
        if F.period_is_closed(f_date.isoformat()) and not U()["is_admin"]:
            st.error("هذا التاريخ مغلق بالإغلاق اليومي.")
            return
        ok, fid = run_safe(F.fulfil_order, kind, oid, f_date.isoformat(), notes, entries, ref, override)
        if ok:
            flash(f"تم حفظ {n['ful']} رقم {fid} وتحديث المخزن.")
            _chain_forget(rf"^dl_[a-z]+_{kind}_{oid}(_|$)")
            chain_replace({"t": "ful", "k": kind, "id": fid})
            st.rerun()


# ---------- 📦 إذن تسليم / استلام محفوظ
def _qv_ful(step):
    kind, fid = step["k"], step["id"]
    c, n = F.FLOW[kind], _kind_noun(kind)
    sales = kind == "sales"
    extra = "COALESCE(supplier_ref,'')" if not sales else "''"
    with F.db() as conn:
        h = conn.execute(f"SELECT {c['fdate']}, order_id, {c['pcode']}, {c['pname']}, COALESCE(notes,''), invoice_id, "
                         f"{extra}, created_at FROM {c['ful']} WHERE {c['fid']}=?", (fid,)).fetchone()
        lines = conn.execute(f"SELECT l.item_code, l.item_name, l.quantity, COALESCE(l.unit,''), l.{c['fprice']}, "
                             f"{c['fval']} FROM {c['flines']} l WHERE l.{c['fid']}=? ORDER BY l.line_id",
                             (fid,)).fetchall() if h else []
    if not h:
        st.error(f"{n['ful']} غير موجود.")
        return
    value = sum(l[5] or 0 for l in lines)
    user, at = _doc_user(c["ful"], fid)
    _qv_head(f"{n['ful']} رقم {fid}", f"{h[2]} - {h[3]}",
             [("مفوتر ✓ " + F.invoice_number(kind, h[5]) if h[5] else "غير مفوتر", "ok" if h[5] else "warn"),
              (f"من أمر #{h[1]}" if h[1] else "", "info")])
    _qv_facts([("التاريخ", h[0]), ("رقم الأمر", h[1] or "-"), (n["party"], f"{h[2]} - {h[3]}"),
               ("القيمة قبل الضريبة", money(value)), ("ملاحظات", h[4] or "-")]
              + ([("رقم مستند المورد", h[6] or "-")] if not sales else [])
              + [("سُجّل بواسطة", user or "-"), ("وقت التسجيل", at or h[7] or "-")])
    table(pd.DataFrame(lines, columns=["الكود", "الصنف", "الكمية", "الوحدة", "السعر" if sales else "التكلفة", "القيمة"]),
          money_cols=["السعر", "التكلفة", "القيمة"], qty_cols=["الكمية"], height=min(80 + 36 * len(lines), 340))
    c1, c2 = st.columns(2)
    with c1:
        if h[5]:
            _go_btn(f"🧾 عرض {n['inv']} {F.invoice_number(kind, h[5])}", {"t": "invoice", "k": kind, "id": h[5]},
                    f"qv_ful_inv_{kind}_{fid}", primary=True)
        elif can(f"{kind}.invoices"):
            _go_btn("🧾 الخطوة التالية: فاتورة نهائية من هذا الإذن", {"t": "review", "k": kind, "ful": fid},
                    f"qv_ful_rev_{kind}_{fid}", primary=True)
    with c2:
        stack = _chain().get("stack", [])
        if h[1] and not any(s.get("t") == "order" and s.get("id") == h[1] for s in stack):
            _go_btn(f"📝 فتح {n['order']} #{h[1]}", {"t": "order", "k": kind, "id": h[1]}, f"qv_ful_ord_{kind}_{fid}")
    if is_editor():
        box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"qv_x_fe_{kind}_{fid}")
        if box.open:
            with box:
                fulfil_edit_form(kind, fid, "qv")
    download_on_demand(f"طباعة {n['ful']}", f"qv_ful_pdf_{kind}_{fid}", F.build_fulfilment_pdf, ".pdf", "application/pdf",
                       f"{'delivery' if sales else 'receipt'}_{fid}.pdf", kind, fid)
    attachments_box("delivery" if sales else "receipt", fid, "qv")


# ---------- 🧾 مسودة الفاتورة النهائية من الإذن ← اعتماد وإصدار
def _qv_review(step):
    kind, fid = step["k"], step["ful"]
    c, n = F.FLOW[kind], _kind_noun(kind)
    sales = kind == "sales"
    with F.db() as conn:
        h = conn.execute(f"SELECT {c['pcode']}, {c['pname']}, invoice_id, {c['fdate']}, order_id FROM {c['ful']} "
                         f"WHERE {c['fid']}=?", (fid,)).fetchone()
        raw = []
        if h:
            raw = (conn.execute("SELECT item_code, item_name, unit, quantity, unit_price, COALESCE(discount_amount,0) "
                                "FROM sales_delivery_lines WHERE delivery_id=? ORDER BY line_id", (fid,)).fetchall() if sales
                   else conn.execute("SELECT item_code, item_name, unit, quantity, unit_cost, 0 FROM purchase_receipt_lines "
                                     "WHERE receipt_id=? ORDER BY line_id", (fid,)).fetchall())
    if not h:
        st.error(f"{n['ful']} غير موجود.")
        return
    if h[2]:
        st.success(f"الإذن {fid} مفوتر بالفعل (فاتورة {F.invoice_number(kind, h[2])}).")
        _go_btn("🧾 عرض الفاتورة", {"t": "invoice", "k": kind, "id": h[2]}, f"qv_rev_inv_{kind}_{fid}", primary=True)
        return
    lines = [F.make_line(*r) for r in raw]
    sub, vat = sum(L["subtotal"] for L in lines), sum(L["vat"] for L in lines)
    _qv_head(f"{n['inv']} نهائية — مسودة للمراجعة", f"{h[0]} - {h[1]}",
             [(f"أمر #{h[4]}" if h[4] else "", "info"), (f"{n['ful']} #{fid}", "info"), ("لم تُعتمد بعد", "warn")])
    table(pd.DataFrame([(L["code"], L["name"], L["qty"], L["price"], L["discount"], L["subtotal"], L["vat"], L["total"])
                        for L in lines], columns=["الكود", "الصنف", "الكمية", "السعر", "الخصم", "قبل الضريبة", "الضريبة 15%",
                                                  "الإجمالي"]),
          money_cols=["السعر", "الخصم", "قبل الضريبة", "الضريبة 15%", "الإجمالي"], qty_cols=["الكمية"],
          height=min(80 + 36 * len(lines), 320))
    m = st.columns(3)
    m[0].metric("قبل الضريبة", money(sub))
    m[1].metric("الضريبة 15%", money(vat))
    m[2].metric("الإجمالي", money(sub + vat))
    if sales:
        cst = F.credit_status(h[0], 0.0, "invoice")
        if cst["exceeded"]:
            st.warning("⚠ " + cst["message"].replace("\n", "  \n"))
    c1, c2 = st.columns(2)
    d = c1.date_input("تاريخ الفاتورة", key=chain_input(f"rv_date_{kind}_{fid}", date.today()), format="YYYY-MM-DD")
    notes = c2.text_input("ملاحظات", key=chain_input(f"rv_notes_{kind}_{fid}", ""))
    ref = st.text_input("رقم فاتورة المورد", key=chain_input(f"rv_ref_{kind}_{fid}", "")) if not sales else ""
    if st.button("✅ اعتماد وإصدار الفاتورة", type="primary", width="stretch", key=f"qv_rv_go_{kind}_{fid}"):
        ok, res = run_safe(F.invoice_unbilled_selection, kind, [fid], d.isoformat(), notes, ref,
                           allow_closed=U()["is_admin"])
        if ok:
            flash(f"تم إصدار الفاتورة رقم {F.invoice_number(kind, res[0])} بإجمالي {money(res[1])} ر.س")
            chain_replace({"t": "invoice", "k": kind, "id": res[0]})
            st.rerun()


# ---------- 🧾 الفاتورة
def _qv_invoice(step):
    kind, inv_id = step["k"], step["id"]
    c, n = F.FLOW[kind], _kind_noun(kind)
    sales = kind == "sales"
    with F.db() as conn:
        h = conn.execute(f"SELECT COALESCE(invoice_no, {c['iid']}), {c['idate']}, {c['pcode']}, {c['pname']}, subtotal, "
                         f"vat_amount, total_amount, paid_amount, status, COALESCE(notes,''), COALESCE(source_type,'مباشر'), "
                         f"created_by, created_at FROM {c['inv']} WHERE {c['iid']}=?", (inv_id,)).fetchone()
        fuls = conn.execute(f"SELECT {c['fid']}, order_id FROM {c['ful']} WHERE invoice_id=? ORDER BY {c['fid']}",
                            (inv_id,)).fetchall() if h else []
    if not h:
        st.error("الفاتورة غير موجودة.")
        return
    pre = F.invoice_payment_prefill(kind, inv_id)
    paid_up = pre["remaining"] <= 0.005
    fin = can_fin("customer" if sales else "supplier")
    chips = [(h[8], "info")]
    if fin:   # المتبقي/السداد بيانات مالية: تظهر لمن لديه صلاحية العرض المالي فقط (مثل جدول الفواتير)
        chips.append(("مسددة بالكامل ✓" if paid_up else f"المتبقي {money(pre['remaining'])}", "ok" if paid_up else "warn"))
    chips.append((h[10], "info"))
    _qv_head(f"{n['inv']} {h[0]}", f"{h[2]} - {h[3]}", chips)
    _qv_facts([("التاريخ", h[1]), (n["party"], f"{h[2]} - {h[3]}"), ("العملة", "ريال سعودي (SAR)"), ("الحالة", h[8]),
               ("المصدر", h[10]), ("ملاحظات", h[9] or "-"), ("أنشأها", F.created_by_label(h[11])),
               ("وقت الإنشاء", h[12] or "-")])
    m = st.columns(4)
    m[0].metric("قبل الضريبة", money(h[4]))
    m[1].metric("الضريبة 15%", money(h[5]))
    m[2].metric("الإجمالي", money(h[6]))
    if fin:
        m[3].metric("المتبقي", money(pre["remaining"]))
    show_invoice_lines(kind, inv_id)
    if fuls:
        cols = st.columns(min(len(fuls) + 1, 3))
        for i, (fid, oid) in enumerate(fuls):
            with cols[i % len(cols)]:
                _go_btn(f"📦 {n['ful']} #{fid}", {"t": "ful", "k": kind, "id": fid}, f"qv_inv_ful_{kind}_{inv_id}_{fid}")
        oid = fuls[0][1]
        if oid:
            with cols[-1]:
                _go_btn(f"📝 {n['order']} #{oid}", {"t": "order", "k": kind, "id": oid}, f"qv_inv_ord_{kind}_{inv_id}")
    c1, c2 = st.columns(2)
    if not paid_up and can("cash") and can("cash.receipt" if sales else "cash.payment"):
        if c1.button(f"💳 سداد ({money(pre['remaining'])} ر.س)", type="primary", width="stretch",
                     key=f"qv_inv_pay_{kind}_{inv_id}"):
            chain_close()
            go_pay_invoice(kind, inv_id)
            st.rerun()
    if can(f"{kind}.discount"):
        if c2.button("🏷️ خصم لاحق / إشعار دائن", width="stretch", key=f"qv_inv_disc_{kind}_{inv_id}"):
            chain_close()
            go_discount(kind, inv_id)
            st.rerun()
    invoice_actions(kind, inv_id, "qv")
    download_on_demand("طباعة الفاتورة PDF", f"qv_inv_pdf_{kind}_{inv_id}", F.build_invoice_pdf, ".pdf", "application/pdf",
                       f"invoice_{h[0]}.pdf", kind, inv_id)
    attachments_box(kind, inv_id, "qv")


# ---------- 💵 سند القبض / الصرف
def _qv_voucher(step):
    tid = step["id"]
    with F.db() as conn:
        v = conn.execute("SELECT trans_type, trans_date, account_bank, category, party_code, party_name, amount, "
                         "COALESCE(description,''), COALESCE(alloc_type,''), alloc_id, COALESCE(rep_name,''), created_by, created_at "
                         "FROM cash_transactions WHERE trans_id=?", (tid,)).fetchone()
        links = conn.execute("SELECT kind, invoice_id, amount FROM advance_allocations WHERE trans_id=? ORDER BY alloc_id",
                             (tid,)).fetchall()
    if not v:
        st.error("السند غير موجود (ربما حُذف).")
        return
    if v[8] in F.FLOW and v[9]:
        links = [(v[8], v[9], v[6])] + links
    free = round(v[6] - sum(x[2] for x in links), 2)
    partner = v[3] == F.CAT_PARTNER
    _qv_head(f"سند {v[0]} رقم {tid}", f"{v[4] or ''} {v[5] or ''}".strip(),
             [(f"{money(v[6])} ر.س", "ok"), ("دفعة مقدمة / تحت الحساب" if partner and not links else "", "warn")])
    _qv_facts([("التاريخ", v[1]), ("الخزينة / البنك", v[2]), ("التصنيف", v[3]), ("البيان", v[7] or "-"),
               ("المندوب", v[10] or "-"), ("أنشأه", F.created_by_label(v[11])), ("وقت الإنشاء", v[12] or "-")])
    for k, i, a in links:
        _go_btn(f"🧾 {F.invoice_number(k, i)} — {money(a)}", {"t": "invoice", "k": k, "id": i}, f"qv_v_{tid}_{k}_{i}")
    if partner and links and free > 0.005:
        st.caption(f"{L('تحت الحساب')}: {money(free)} {L('ر.س')}")
    attachments_box("voucher", tid, "qv")
    if is_editor():
        box = lazy_expander("✏️ تعديل مباشر بنفس الرقم", f"qv_x_ve_{tid}")
        if box.open:
            with box:
                voucher_edit_form(tid, "qv")


# ---------- 🏷️ إشعار الخصم
def _qv_discount(step):
    ok, res = run_safe(F.load_post_discount, step["id"])
    if not ok or not res or not res[0]:
        st.info("الإشعار غير موجود (ربما أُلغي).")
        return
    d, lines = res
    sales = d["kind"] == F.DISC_SALES
    _qv_head(f"{'إشعار دائن لعميل' if sales else 'إشعار خصم من مورد'} {d['discount_no']}", f"{d['party_code']} - {d['party_name']}",
             [(f"{money(d['total_amount'])} ر.س", "ok")])
    _qv_facts([("التاريخ", d["discount_date"]), ("قبل الضريبة", money(d["subtotal"])), ("الضريبة", money(d["vat_amount"])),
               ("الفاتورة", F.invoice_number(d["kind"], d["invoice_id"]) if d["invoice_id"] else "-"),
               ("سبب الخصم", d["reason"] or "-"), ("ملاحظات", d["notes"] or "-")])
    if lines:
        table(pd.DataFrame([(c, n, a) for c, n, a, _ in lines], columns=["الكود", "الصنف", "الخصم الموزع"]),
              money_cols=["الخصم الموزع"])
    with st.container(horizontal=True):
        discount_cancel_box(step["id"], d["kind"], "qv")
        if is_editor() and st.button("✏️ تعديل الإشعار بنفس رقمه", key=f"qv_d_edit_{step['id']}"):
            chain_close()
            go_to(d["kind"], **{f"_flow_goto_{d['kind']}": "disc", f"_disc_edit_{d['kind']}": step["id"]})
            st.rerun()
    if d["invoice_id"]:
        _go_btn("🧾 عرض الفاتورة", {"t": "invoice", "k": d["kind"], "id": d["invoice_id"]}, f"qv_d_inv_{step['id']}")
    attachments_box("discount", step["id"], "qv")


# ---------- ↩️ المرتجع
def _qv_return(step):
    with F.db() as conn:
        r = conn.execute("SELECT return_no, return_type, return_date, party_code, party_name, invoice_id, COALESCE(notes,'') "
                         "FROM returns_invoices WHERE return_id=?", (step["id"],)).fetchone()
        rows = conn.execute("SELECT item_code, item_name, quantity, subtotal, vat_amount, total_amount FROM returns_invoices WHERE "
                            + ("return_no=?" if r and r[0] else "return_id=?") + " ORDER BY return_id",
                            (r[0] if r and r[0] else step["id"],)).fetchall()
    if not r:
        st.info("المرتجع غير موجود (ربما حُذف).")
        return
    kind = "sales" if r[1] == F.SALES_RETURN else "purchase"
    _qv_head(f"{r[1]} {r[0] or step['id']}", f"{r[3]} - {r[4]}", [(f"{money(sum(x[5] for x in rows))} ر.س", "ok")])
    _qv_facts([("التاريخ", r[2]), ("الفاتورة", F.invoice_number(kind, r[5]) if r[5] else "-"), ("ملاحظات", r[6] or "-")])
    table(pd.DataFrame(rows, columns=["الكود", "الصنف", "الكمية", "قبل الضريبة", "الضريبة", "الإجمالي"]), qty_cols=["الكمية"],
          money_cols=["قبل الضريبة", "الضريبة", "الإجمالي"])
    if r[0]:
        return_delete_box(r[0], "qv")
    if r[0] and r[5] and is_editor():
        box = lazy_expander(f"✏️ {L('تعديل المرتجع')} {r[0]}", f"qv_x_re2_{r[0]}")
        if box.open:
            with box:
                return_form(kind, r[5], "qvr", r[0])
    if r[5]:
        _go_btn("🧾 عرض الفاتورة", {"t": "invoice", "k": kind, "id": r[5]}, f"qv_r_inv_{step['id']}")
    attachments_box("return", step["id"], "qv")


# ---------- 👥 البيانات الأساسية للعميل / المورد وتعديلها
def partner_basics_box(code, role):
    ok, b = run_safe(F.partner_basics, code)
    if not ok:
        return None
    facts = [("الكود", code), ("الهاتف", b["phone"]), ("السجل التجاري", b["cr"]), ("الرقم الضريبي", b["vat"]),
             ("العنوان", b["address"]), ("البريد", b["email"]), ("المندوب", b["rep"] or "غير مربوط بمندوب")]
    _qv_facts(facts)
    if not any(can(p) for p, f in (("customers", "is_customer"), ("suppliers", "is_supplier")) if b[f]):
        return b
    flag = f"pt_edit_{code}"
    if not st.session_state.get(flag):
        st.button("✏️ تعديل البيانات", key=f"qv_pt_editbtn_{code}", type="primary", on_click=set_state, kwargs={flag: True})
        return b
    with st.form(f"qv_pt_form_{code}"):
        name = st.text_input("الاسم", b["name"])
        c1, c2 = st.columns(2)
        phone, email = c1.text_input("الهاتف", b["phone"]), c2.text_input("البريد", b["email"])
        cr, vat = c1.text_input("السجل التجاري", b["cr"]), c2.text_input("الرقم الضريبي", b["vat"])
        address = st.text_input("العنوان", b["address"])
        reps = [""] + F.rep_names(include=b["rep"] or None)
        c1, c2 = st.columns(2)
        rep = c1.selectbox("المندوب", reps, index=reps.index(b["rep"]) if b["rep"] in reps else 0,
                           format_func=lambda x: x or "— بدون مندوب —")
        rep_date = c2.date_input("تاريخ سريان المندوب", date.today(), format="YYYY-MM-DD")
        first = b["first_invoice"]
        whole = bool(first and not b["rep"]) and st.checkbox(
            "ربط المندوب بكل حركات الطرف السابقة (من أول فاتورة)", value=True,
            help="الطرف غير مربوط حالياً: يظهر المندوب فوراً في فواتيره وسنداته وتقاريره السابقة.")
        with st.container(horizontal=True):
            save = st.form_submit_button("💾 حفظ البيانات", type="primary")
            st.form_submit_button("إلغاء", on_click=set_state, kwargs={flag: None})
    if save:
        ok, _ = run_safe(F.update_partner_basics, code, name, phone, email, address, cr, vat, rep,
                         first if whole else rep_date.isoformat())
        if ok:
            _done(f"تم حفظ بيانات {code}.", flag)
    return b


# ---------- 👥 كشف حساب العميل / المورد
def _qv_partner(step):
    role, code = step["role"], step["code"]
    sales = role == "customer"
    both = role == "both"
    if not (can_fin("customer") and can_fin("supplier") if both else can_fin(role)):   # البيانات الأساسية تظهر بلا أرصدة
        partner_basics_box(code, role)
    if both and not (can_fin("customer") and can_fin("supplier")):
        st.info("🔒 عرض الأرصدة والحركات غير متاح لصلاحياتك.")
        return
    if not both and not can_fin(role):
        st.info("🔒 عرض الأرصدة والحركات غير متاح لصلاحياتك.")
        return
    ok, res = run_safe(F.fetch_partner_statement, code, True, role, True)
    if not ok:
        return
    info, rows, tot_d, tot_c, bal, keys = res
    side = "مدين (عليه)" if bal > 0.005 else ("دائن (له)" if bal < -0.005 else "متزن")
    _qv_head(f"{'العميل والمورد (مقاصة)' if both else ('العميل' if sales else 'المورد')}: {info[0]}", code,
             [(f"الرصيد {money(abs(bal))} {side}", "ok" if abs(bal) <= 0.005 else ("warn" if bal > 0 else "info")),
              (f"{len(rows)} حركة", "info")])
    partner_basics_box(code, role)
    m = st.columns(3)
    m[0].metric("إجمالي المدين", money(tot_d))
    m[1].metric("إجمالي الدائن", money(tot_c))
    m[2].metric("الرصيد", money(abs(bal)), side, delta_color="off")
    if sales:
        cst = F.credit_status(code, 0.0, "order")
        if cst["limit"] > 0.005:
            st.caption(f"💳 الحد الائتماني {money(cst['limit'])} • المتاح {money(cst['available'])} • "
                       f"الاستخدام {cst['usage']:,.1f}%" + (" • ⛔ متجاوز" if cst["exceeded"] else ""))
    st.markdown("**آخر الحركات**")
    last_keys = list(reversed(keys[-60:]))
    last = [r + (x,) for r, x in zip(reversed(rows[-60:]), F.statement_statuses(last_keys))]
    table(pd.DataFrame(last, columns=["المرجع", "التاريخ", "النوع", "البيان", "مدين", "دائن", "الرصيد", "حالة السداد"]), height=340,
          quick_view=statement_steps(last_keys), qv_key=f"qv_pt_rows_{role}_{code}", col_px=STMT_PX)
    c1, c2 = st.columns(2)
    if can("statement"):
        c1.button("📜 فتح الكشف الكامل", width="stretch", key=f"qv_pt_full_{code}", on_click=_leave_to,
                  args=("statement",), kwargs={"stmt_party": code, "stmt_scope": role})
    with c2:
        download_on_demand("كشف الحساب PDF", f"qv_pt_pdf_{code}", F.build_statement_pdf, ".pdf", "application/pdf",
                           f"statement_{code}.pdf", code, role)


# ---------- 📦 كارت الصنف
def _qv_item(step):
    code = step["code"]
    ok, d = run_safe(F.item_details, code)
    if not ok:
        return
    _qv_head(d["name"], f"الكود {d['code']} • الوحدة {d['unit'] or '-'} • الباركود {d['barcode'] or '-'}",
             [(f"الرصيد {d['qty']:,.3f}", "ok" if d["qty"] > 0 else "bad"),
              (f"هامش {d['margin']:.1f}%" if d["margin"] is not None else "", "info")])
    m = st.columns(4)
    m[0].metric("الرصيد الحالي", f"{d['qty']:,.3f}")
    m[1].metric("متوسط التكلفة", money(d["cost"]))
    m[2].metric("قيمة المخزون", money(d["value"]))
    m[3].metric("سعر البيع", money(d["price"]) if d["price"] else "-")
    m = st.columns(3)
    m[0].metric("آخر تكلفة شراء", money(d["last_cost"]) if d["last_cost"] is not None else "-")
    m[1].metric("إجمالي المبيعات (كمية)", f"{d['sold_qty']:,.3f}")
    m[2].metric("إجمالي المشتريات (كمية)", f"{d['bought_qty']:,.3f}")
    st.markdown("**آخر الحركات**")
    table(pd.DataFrame(list(reversed(d["moves"])), columns=["التاريخ", "الحركة", "الطرف", "الكمية", "الرصيد", "السعر",
                                                           "القيمة", "ملاحظات"]), height=320)
    d1, d2 = date(date.today().year, 1, 1).isoformat(), date.today().isoformat()
    ok, res = run_safe(F.fetch_item_card, code, d1, d2)
    if ok:
        rows, final = res
        download_on_demand(f"كارت الصنف PDF ({d1[:4]})", f"qv_item_pdf_{code}", F.build_item_card_pdf, ".pdf",
                           "application/pdf", f"item_card_{code}.pdf", code, d["name"], rows,
                           f"الرصيد في نهاية الفترة: {final:,.3f}")


def _qv_account(step):
    """👁️ كشف حساب من الدفتر العام داخل النافذة (من بنود القوائم المالية وإيضاحاتها)."""
    code, a, b = step["code"], step.get("a") or "0000-01-01", step.get("b") or date.today().isoformat()
    with F.db() as conn:
        r = conn.execute("SELECT account_name, account_type FROM chart_of_accounts WHERE account_code=?", (code,)).fetchone()
    name, typ = (r or (code, ""))
    _qv_head(f"حساب {code} — {name}", f"كشف حساب من الدفتر العام • من {a if a != '0000-01-01' else 'البداية'} إلى {b}",
             [(typ, "info")])
    _account_statement_view(code, a, b, f"qv_{code}")


QV_RENDER = {"account": _qv_account, "journal": _qv_journal, "order": _qv_order, "deliver": _qv_deliver, "ful": _qv_ful, "review": _qv_review,
             "invoice": _qv_invoice, "partner": _qv_partner, "item": _qv_item, "voucher": _qv_voucher,
             "discount": _qv_discount, "return": _qv_return, "asset": _qv_asset}


def _chain_dismiss():
    chain_close()


@st.dialog("👁️ المعاينة السريعة", width="large", on_dismiss=_chain_dismiss)
def quick_view_dialog():
    ch = _chain()
    if U():
        F.set_current_user(U()["username"], "web", U())
    if not ch.get("open"):
        # زر داخل النافذة أغلقها وانتقل لصفحة (callback مثل _leave_to): النافذة fragment، فنعيد تشغيل التطبيق كاملاً
        st.rerun()
    stack = ch.get("stack") or []
    if not stack:
        st.caption("لا توجد تفاصيل للعرض.")
        return
    _chain_save_inputs()
    # شريط المسار: كل خطوة سابقة زر يرجع إليها مباشرة
    with st.container(horizontal=True, key="fz_crumbs", gap="small"):
        for i, s in enumerate(stack):
            last = i == len(stack) - 1
            st.button(("📍 " if last else "") + _step_label(s), key=f"fzc_crumb_{ch['seq']}_{i}",
                      type="primary" if last else "tertiary", disabled=last, on_click=chain_goto, args=(i,))
            if not last:
                st.markdown('<span class="fz-crumb-sep">‹</span>', unsafe_allow_html=True)
    with st.container(horizontal=True, key="fz_chain_nav", gap="small"):
        st.button("→ رجوع للخطوة السابقة", key=f"fzc_back_{ch['seq']}", disabled=len(stack) < 2, on_click=chain_back)
        if st.button("✖ إغلاق", key=f"fzc_close_{ch['seq']}"):
            chain_close()
            st.rerun()
    step = stack[-1]
    if not _step_allowed(step):
        st.warning("لا توجد صلاحية لعرض هذا المستند.")
        return
    QV_RENDER.get(step.get("t"), lambda s: st.caption("نوع غير معروف."))(step)
    _chain_save_inputs()


def chain_resume_bar():
    """زر استئناف آخر معاينة مغلقة (المدخلات محفوظة) — يظهر أسفل رأس الصفحة."""
    ch = _chain()
    if ch and not ch.get("open") and ch.get("stack"):
        with st.container(horizontal=True, key="fz_resume_bar", gap="small"):
            st.button(f"↩️ استئناف المعاينة: {_step_label(ch['stack'][-1])}", key="fz_resume", type="tertiary",
                      on_click=chain_resume)
            st.button("✖", key="fz_resume_x", type="tertiary", on_click=chain_discard, help="تجاهل المعاينة المحفوظة")
    parked = st.session_state.get(CHAIN_PARKED)
    if parked and parked.get("stack") and not ch.get("open"):
        with st.container(horizontal=True, key="fz_resume_parked_bar", gap="small"):
            st.button(f"↩️ استئناف معاينة سابقة بمدخلات غير محفوظة: {_step_label(parked['stack'][-1])}",
                      key="fz_resume_parked", type="tertiary", on_click=chain_resume_parked)
            st.button("✖", key="fz_resume_parked_x", type="tertiary", on_click=chain_discard_parked,
                      help="تجاهل المعاينة السابقة ومدخلاتها")


# ============================================================
# التنقل الرئيسي
# ============================================================
PAGES = [
    ("dashboard", "🏠 لوحة المؤشرات", page_dashboard),
    ("customers", "👥 العملاء", lambda: page_partners("customer")),
    ("suppliers", "🏭 الموردون", lambda: page_partners("supplier")),
    ("reps", "🧑‍💼 سجل المناديب", page_reps),
    ("import", "📥 مركز استيراد البيانات", page_import),
    ("inventory", "🏭 المخزون وكارت الصنف", page_inventory),
    ("sales", "🛒 المبيعات والإشعارات الدائنة", lambda: page_flow("sales")),
    ("purchase", "📦 المشتريات وخصم الموردين", lambda: page_flow("purchase")),
    ("cash", "💰 الخزينة والبنوك والسداد", page_cash),
    ("statement", "📜 كشف الحساب الموحد", page_statement),
    ("discounts", "🏷️ الخصومات اللاحقة والإشعارات", page_discounts),
    ("income", "📈 قائمة الدخل", page_income),
    ("reports", "📊 التقارير", page_reports),
    ("journal", "📓 القيود اليومية", page_journal),
    ("ledger", "📚 الدفتر العام والقوائم المالية", page_ledger),
    ("ifrs", "📑 القوائم المالية (IFRS)", page_ifrs),
    ("assets", "🏢 الأصول الثابتة والإهلاك", page_assets),
    ("planning", "🧭 التخطيط المالي والائتمان", page_planning),
    ("coa", "🗂️ دليل الحسابات", page_coa),
    ("company", "⚙️ الإعدادات", page_settings),
    ("users", "👤 المستخدمون والصلاحيات", page_users),
    ("audit", "🛡️ سجل التدقيق والرقابة", page_audit),
    ("app_errors", "🐞 App Error", page_app_errors),
]
# صفحات تستخدم صلاحية صفحة أخرى (القوائم المالية = صلاحية الدفتر العام، وسجل الأخطاء = صلاحية سجل التدقيق)
PAGE_PERM = {"ifrs": "ledger", "app_errors": "audit"}
NAV_GROUPS = [("الرئيسية", ["dashboard"]), ("البيانات والمخزون", ["import", "customers", "suppliers", "reps", "inventory"]),
              ("العمليات", ["sales", "purchase", "cash"]),
              ("الحسابات", ["statement", "discounts", "income", "reports", "journal", "assets", "ledger", "ifrs", "coa"]),
              ("التخطيط", ["planning"]),
              ("الإدارة", ["company", "users", "audit", "app_errors"])]


def current_ui():
    """تفضيلات العرض للجلسة {theme, mode, lang}: المحفوظة للمستخدم (أو آخر اختيار على هذا الجهاز لشاشة الدخول)،
    مع أي اختيار لم يُحفظ لتعذّر الكتابة (مجلد للقراءة فقط). ملف عرض فقط: لا يمس قاعدة البيانات أو القيود."""
    u = U()
    ui = T.saved_ui(F.DATA_DIR, u["username"] if u else None)
    unsaved = st.session_state.get("_theme_unsaved")
    if unsaved in T.THEMES:
        ui["theme"] = unsaved
    ui.update({k: v for k, v in (st.session_state.get("_ui_unsaved") or {}).items() if v})
    return ui


def current_theme():
    return current_ui()["theme"]


def apply_theme():
    ui = current_ui()
    st.session_state["_ui_lang"] = ui["lang"]
    css = T.theme_css(ui["theme"], ui["mode"]) + I.direction_css(ui["lang"])
    if css:
        st.html(css)


def _save_ui(**change):
    u = U()
    try:
        T.save_ui(F.DATA_DIR, u["username"] if u else None, **change)
        if "theme" in change:
            st.session_state.pop("_theme_unsaved", None)
    except OSError:   # مجلد للقراءة فقط: يبقى الاختيار لهذه الجلسة
        change = dict(change)
        if "theme" in change:
            st.session_state["_theme_unsaved"] = change.pop("theme")
        st.session_state.setdefault("_ui_unsaved", {}).update(change)


def _on_theme_change():
    key = st.session_state.get("ui_theme_pick")
    if key in T.THEMES:   # الثيم الجديد يبدأ بوضعه الأصلي، ثم يقلبه المستخدم فاتح/داكن كما يشاء
        mode = T.native_mode(key)
        _save_ui(theme=key, mode=mode)
        st.session_state["ui_mode_pick"] = mode


def _on_mode_change():
    mode = st.session_state.get("ui_mode_pick")
    if mode in T.MODES:
        _save_ui(mode=mode)


def _on_lang_change():
    lang = st.session_state.get("ui_lang_pick")
    if lang in I.LANGS:
        _save_ui(lang=lang)
        st.session_state["_ui_lang"] = lang


def lang_switcher(key="ui_lang_pick"):
    """مبدّل اللغة AR / EN: واضح في أعلى القائمة الجانبية (وفي شاشة الدخول)، يُحفظ للمستخدم ويقلب اتجاه الصفحة."""
    cur = current_ui()["lang"]
    st.segmented_control("اللغة / Language", list(I.LANGS), default=cur, format_func=I.LANG_LABELS.get, key=key,
                         on_change=_on_lang_change if key == "ui_lang_pick" else _on_login_lang_change,
                         required=True, width="stretch",
                         help="العربية (من اليمين لليسار) / English (left to right)")


def _on_login_lang_change():
    lang = st.session_state.get("ui_lang_login")
    if lang in I.LANGS:
        _save_ui(lang=lang)
        st.session_state["_ui_lang"] = lang


def theme_switcher():
    """اختيار الثيم والوضع (فاتح / داكن) أسفل القائمة الجانبية: يتبدّلان فوراً ويُحفظان للمستخدم."""
    ui = current_ui()
    names = T.theme_names(ui["lang"])
    keys = list(names)
    st.markdown(f'<div class="fz-nav-h">🎨 {L("الثيم")}</div>', unsafe_allow_html=True)
    st.selectbox("الثيم", keys, index=keys.index(ui["theme"]), format_func=names.get, key="ui_theme_pick",
                 on_change=_on_theme_change, label_visibility="collapsed",
                 help="يُحفظ تلقائياً لحسابك. «الافتراضي» يعيد التصميم الأصلي في أي وقت.")
    modes = T.MODE_NAMES[ui["lang"]]
    st.segmented_control("الوضع", list(T.MODES), default=ui["mode"], format_func=modes.get, key="ui_mode_pick",
                         on_change=_on_mode_change, required=True, width="stretch", label_visibility="collapsed")


def sidebar_brand():
    uri = logo_data_uri(300)
    img = f'<img src="{uri}" alt="ELHAGRY"/>' if uri else ""
    st.markdown(f'<div class="fz-side-brand">{img}<div class="txt"><div class="ar">{F.BRAND_AR}</div>'
                f'<div class="en">{F.BRAND_EN.upper()}</div></div></div>' + client_card_html(), unsafe_allow_html=True)


def main():
    try:
        boot()
    except F.TursoConnectError as e:   # السبب واضح على الشاشة (Cloud يخفي تفاصيل الأخطاء)، والرسالة بلا الرمز السري
        st.error(f"تعذّر فتح قاعدة البيانات على Turso: {e}")
        st.caption("راجع ELHAGRY_TURSO_URL و ELHAGRY_TURSO_TOKEN في Secrets ثم أعد تشغيل التطبيق (Reboot).")
        st.stop()
    daily_backup(date.today().isoformat())
    apply_theme()
    if not check_session():
        login_page()
        return
    u = U()
    st.session_state["_tbl_seq"] = 0   # مفاتيح حاويات الجداول ثابتة بين التحديثات
    keep_state_alive()                 # الفلاتر والطرف وبيانات السند لا تضيع عند التنقل بين الشاشات
    F.set_current_user(u["username"], "web", u)   # اسم المستخدم في سجل التدقيق لكل عملية في هذه الجلسة
    allowed = {k: (t, fn) for k, t, fn in PAGES if can(PAGE_PERM.get(k, k))}
    current = st.session_state.get("nav")
    if current not in allowed:
        current = next(iter(allowed), None)
        st.session_state["nav"] = current
    with st.sidebar:
        sidebar_brand()
        lang_switcher()
        initial = html.escape((u["full_name"] or u["username"])[:1])
        st.markdown(f'<div class="fz-user-chip"><div class="av">{initial}</div><div><div class="n">'
                    f'{html.escape(u["full_name"])}</div><div class="r">{L("مدير النظام" if u["is_admin"] else "مستخدم")} • '
                    f'{html.escape(u["username"])}</div></div></div>', unsafe_allow_html=True)
        if not allowed:
            st.warning("لا توجد صلاحيات لهذا المستخدم.")
        for group, keys in NAV_GROUPS:
            keys = [k for k in keys if k in allowed]
            if not keys:
                continue
            st.markdown(f'<div class="fz-nav-h">{L(group)}</div>', unsafe_allow_html=True)
            for k in keys:
                st.button(allowed[k][0], key=f"nav_btn_{k}", width="stretch",
                          type="primary" if k == current else "secondary", on_click=go_to, args=(k,))
        st.divider()
        theme_switcher()
        if st.button("🚪 تسجيل الخروج", width="stretch", key="logout_btn"):
            st.session_state.clear()
            st.rerun()
        st.caption(f"© {F.BRAND_FULL} • {UI_VERSION}")
    if core_outdated():
        st.warning("تم تحديث البرنامج أثناء تشغيله. أغلق نافذة البرنامج السوداء ثم شغّل Elhagry System.bat من جديد، "
                   "ولا تحفظ أو تستورد بيانات قبل ذلك.")
    if current:
        allowed[current][1]()
    if _chain().get("open"):      # المعاينة السريعة تبقى مفتوحة عبر التحديثات حتى يغلقها المستخدم
        quick_view_dialog()


try:
    main()
except Exception as _e:   # عطل أثناء رسم صفحة: التتبع الكامل في logs/app_errors.log وصفحة App Error، ورسالة مفهومة هنا
    st.error(f"{L('تعذّر عرض جزء من هذه الصفحة. التفاصيل في صفحة App Error. الرقم المرجعي')}: "
             f"{F.log_error(_e, 'page:' + str(st.session_state.get('nav')))}")
