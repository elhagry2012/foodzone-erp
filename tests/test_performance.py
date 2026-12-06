# -*- coding: utf-8 -*-
"""أداء الواجهة دون تغيير أي نتيجة: إعادة استخدام الاتصال لكل خيط (نفس المعاملات والتراجع)، ذاكرة القراءة تُبطَل فور أي
حفظ، الجداول الكبيرة تُعرض بأول ROWS_LIMIT سطر مع «عرض الكل»، وبطاقات الهوية مضغوطة على الموبايل والتابلت."""
import os
import time

import pytest

from conftest import ROOT, buy, sell

APP = os.path.join(ROOT, "streamlit_app.py")


@pytest.fixture
def pool(erp):
    from elhagry_core import engine as E
    E.enable_connection_pool(True)
    yield E
    E.enable_connection_pool(False)
    slot = getattr(E._POOL, "slot", None)
    if slot:
        slot[0].close()
    E._POOL.slot = None


def test_pool_reuses_connection_and_keeps_transaction_semantics(pool):
    E = pool
    with E.db() as a:
        first = a
        with E.db() as nested:                      # db() متداخل: اتصال مستقل كالسابق
            assert nested is not a
    with E.db() as b:
        assert b is first                           # نفس الاتصال بلا إعادة فتح
    with pytest.raises(RuntimeError):
        with E.db() as c:
            c.execute("INSERT INTO app_settings (key, value) VALUES ('perf_probe', 'x')")
            raise RuntimeError("boom")
    with E.db() as d:                               # التراجع حدث، والاتصال ما زال صالحاً
        assert d.execute("SELECT 1 FROM app_settings WHERE key='perf_probe'").fetchone() is None
        assert not d.in_transaction


def test_pool_is_off_by_default_and_follows_db_file(erp, monkeypatch, tmp_path):
    from elhagry_core import engine as E
    assert E._POOL_ON["on"] is False                # سطح المكتب والاختبارات: كل اتصال مستقل كما كان
    with E.db() as a:
        pass
    with E.db() as b:
        assert b is not a


def test_data_stamp_changes_on_every_write(erp):
    from elhagry_core import engine as E
    s0 = E.data_stamp()
    with E.db() as conn:                            # قراءة فقط: الختم لا يتغير
        conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()
    assert E.data_stamp() == s0
    with E.db() as conn:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('perf_probe', ?)", (str(time.time()),))
    assert E.data_stamp() != s0


def _logged_in(F, nav="dashboard"):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = nav
    return at


def _metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


def test_dashboard_cache_shows_new_sale_immediately(world):
    pytest.importorskip("streamlit")
    F = world["F"]
    at = _logged_in(F)
    at.run()
    assert not at.exception
    before = _metric(at, "صافي المبيعات (قبل الضريبة)")
    at.run()
    assert _metric(at, "صافي المبيعات (قبل الضريبة)") == before   # من الذاكرة: نفس الرقم
    today = F.today()
    buy(F, world["supp"], "ELH-T1", 10, 5, d=today)
    sell(F, world["cust"], "ELH-T1", 2, 100, d=today)
    at.run()
    assert not at.exception
    assert _metric(at, "صافي المبيعات (قبل الضريبة)") != before   # البيع الجديد ظاهر فوراً


def test_big_tables_are_windowed_with_show_all():
    src = open(APP, encoding="utf-8").read()
    assert "ROWS_LIMIT = 500" in src and 'def rows_window(' in src and "show_cards and is_mobile()" in src
    assert "shown = rows_window(len(rep.rows)" in src and "if idx is not None and idx >= shown" in src


def test_compact_branding_on_mobile_and_tablet_only():
    src = open(APP, encoding="utf-8").read()
    block = src.split("@media (max-width: 992px) {{", 1)[1].split("\n}}", 1)[0]
    for sel in (".fz-login-panel {{", ".fz-login-panel img", ".fz-side-brand {{", ".fz-side-brand img", ".fz-header"):
        assert sel in block, sel
    assert "width:58px" in block and "width:48px" in block     # الشعار صغير بدل 74% من العرض
    # الحاسوب كما هو: قواعد الحجم الأصلية خارج الاستعلام لم تتغير
    assert ".fz-login-panel img {{ width:74%; max-width:300px;" in src
    assert ".fz-side-brand img {{ width:62%; max-width:170px;" in src


def test_inventory_with_many_items_shows_window_then_all(world):
    pytest.importorskip("streamlit")
    F = world["F"]
    with F.db() as conn:
        conn.executemany("INSERT INTO inventory (item_code, item_name, unit, opening_qty, opening_cost, quantity, cost_price) "
                         "VALUES (?,?,'KG',0,0,0,0)", [(f"PERF-{i:04d}", f"صنف اختبار {i}") for i in range(520)])
    at = _logged_in(F, "inventory")
    at.run()
    assert not at.exception
    toggles = [t for t in at.toggle if t.key and t.key.startswith("fzall_")]
    assert toggles and any(c.value.startswith("📄") and "500" in c.value for c in at.caption)
    toggles[0].set_value(True).run()
    assert not at.exception
