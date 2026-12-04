# -*- coding: utf-8 -*-
"""ثيمات الواجهة: الافتراضي بلا أي طبقة إضافية، الاختيار يُحفظ لكل مستخدم ويبقى بعد إعادة الفتح، وكل الصفحات تعمل
بكل الثيمات (عرض فقط: لا تمس البيانات)."""
import json
import os
import time

import pytest

import ui_themes as T
from conftest import ROOT

APP = os.path.join(ROOT, "streamlit_app.py")


@pytest.fixture
def prefs_dir(erp, tmp_path, monkeypatch):
    from elhagry_core import engine as E
    d = str(tmp_path / "data")
    os.makedirs(d)
    monkeypatch.setattr(E, "DATA_DIR", d)
    return d


def test_default_adds_nothing_and_every_theme_builds_css():
    assert T.theme_css("default") == "" and T.theme_css("no-such") == ""
    assert {"default", "charcoal_gold"} <= set(T.THEMES) and len(T.THEMES) >= 6
    for key in T.THEMES:
        if key == "default":
            continue
        css = T.theme_css(key)
        assert css.startswith("<style>") and "--e3-primary" in css and "--th-on-primary" in css
        assert "{{" not in css and "}}" not in css               # تنسيق f-string سليم
    assert "#1d1606" in T.theme_css("charcoal_gold")              # نص داكن على الأزرار الذهبية (تباين)


def test_prefs_persist_per_user_and_survive_bad_files(tmp_path):
    d = str(tmp_path)
    assert T.saved_theme(d, "a") == "default"
    T.save_theme(d, "a", "midnight")
    T.save_theme(d, "b", "charcoal_gold")
    assert T.saved_theme(d, "a") == "midnight" and T.saved_theme(d, "b") == "charcoal_gold"
    assert T.saved_theme(d, None) == "charcoal_gold"               # شاشة الدخول: آخر ثيم على الجهاز
    assert T.saved_theme(d, "new_user") == "charcoal_gold"
    with pytest.raises(ValueError):
        T.save_theme(d, "a", "bogus")
    open(os.path.join(d, T.PREFS_FILE), "w", encoding="utf-8").write("{broken")
    assert T.saved_theme(d, "a") == "default"                      # ملف تالف لا يوقف البرنامج
    json.dump({"users": {"a": "deleted_theme"}, "last": "x"}, open(os.path.join(d, T.PREFS_FILE), "w"))
    assert T.saved_theme(d, "a") == "default"


def _logged_in(F, nav="dashboard"):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = nav
    return at


def _theme_layer(at):
    return any("--th-on-primary" in getattr(h, "body", "") for h in at.get("html"))


def test_switcher_applies_instantly_and_saves(erp, prefs_dir):
    pytest.importorskip("streamlit")
    F = erp
    at = _logged_in(F)
    at.run()
    assert not at.exception
    pick = at.selectbox(key="ui_theme_pick")
    assert pick.value == "default" and not _theme_layer(at)        # الافتراضي كما هو
    pick.set_value("charcoal_gold").run()
    assert not at.exception and _theme_layer(at)
    assert T.saved_theme(prefs_dir, F.main_admin_user()) == "charcoal_gold"
    at2 = _logged_in(F)                                            # إعادة فتح البرنامج
    at2.run()
    assert at2.selectbox(key="ui_theme_pick").value == "charcoal_gold" and _theme_layer(at2)
    from streamlit.testing.v1 import AppTest
    login = AppTest.from_file(APP, default_timeout=120)
    login.run()
    assert not login.exception and _theme_layer(login)             # شاشة الدخول بآخر ثيم


@pytest.mark.parametrize("theme", [k for k in T.THEMES if k != "default"])
def test_main_pages_render_under_each_theme(erp, prefs_dir, theme):
    pytest.importorskip("streamlit")
    F = erp
    T.save_theme(prefs_dir, F.main_admin_user(), theme)
    for nav in ("dashboard", "customers", "reports", "statement"):
        at = _logged_in(F, nav)
        at.run()
        assert not at.exception, (theme, nav)
        assert _theme_layer(at)
