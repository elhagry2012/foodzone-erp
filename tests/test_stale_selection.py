# -*- coding: utf-8 -*-
"""تحديد صف قديم (بعد التصفير أو الفلترة) لا يوقف الصفحة: يُتجاهل الفهرس خارج حدود الصفوف ويُعاد ضبطه بأمان."""
import os
import time

import pytest

from conftest import ROOT

st_testing = pytest.importorskip("streamlit.testing.v1")


def _app(F, page, **state):
    at = st_testing.AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    return at


def _stale(i):
    return {"selection": {"rows": [i], "columns": [], "cells": []}}


def test_reps_page_ignores_out_of_range_selection(erp):
    F = erp
    with F.db() as conn:   # لا مناديب (مثل ما بعد التصفير) مع تحديد قديم للصف 7
        conn.execute("DELETE FROM sales_reps")
    at = _app(F, "reps", reps_tbl=_stale(7))
    assert not at.exception, [e.message for e in at.exception]
    assert any("مندوب جديد" in m.value for m in at.markdown)          # النموذج في وضع «جديد» لا «تعديل»
    assert at.session_state["reps_tbl"]["selection"]["rows"] == []     # أُعيد ضبط التحديد غير الصالح


def test_reps_page_after_search_narrows_rows(erp):
    F = erp
    F.save_rep(None, dict(name="مندوب أول", active=1))
    F.save_rep(None, dict(name="مندوب ثان", active=1))
    at = _app(F, "reps", reps_tbl=_stale(1), reps_q="أول")              # البحث أبقى صفاً واحداً فقط
    assert not at.exception, [e.message for e in at.exception]
    at = _app(F, "reps", reps_tbl=_stale(0))
    assert not at.exception
    assert any("تعديل المندوب" in m.value for m in at.markdown)        # التحديد الصالح يبقى كما هو


@pytest.mark.parametrize("role", ["customer", "supplier"])
def test_partners_page_ignores_out_of_range_selection(erp, role):
    F = erp
    at = _app(F, "customers" if role == "customer" else "suppliers", **{f"pp_tbl_{role}": _stale(99)})
    assert not at.exception, [e.message for e in at.exception]
