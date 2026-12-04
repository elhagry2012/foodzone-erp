# -*- coding: utf-8 -*-
"""الربط التلقائي للعملاء/الموردين (مرتبط بـ): لا يربط الأسماء العامة مثل «مكرر» ولا رقماً ضريبياً مشتركاً بين أسماء
مختلفة (كان يسلسل عشرات الكيانات في مجموعة واحدة)، ويُبقي الربط الصحيح: نفس الاسم، وفروع/تهجئة نفس المنشأة بنفس الرقم."""
import os
import time

import pytest

from conftest import ROOT

APP = os.path.join(ROOT, "streamlit_app.py")
VAT_A, VAT_B, VAT_C = "311000000000013", "312000000000023", "313000000000033"   # أرقام وهمية (أصفار)


def _p(conn, code, name, vat="", cust=1):
    conn.execute("INSERT INTO business_partners (partner_code, name, vat_number, is_customer, is_supplier) VALUES (?,?,?,?,?)",
                 (code, name, vat or None, cust, 1 - cust))


@pytest.fixture
def links(erp):
    F = erp
    with F.db() as conn:
        _p(conn, "C0901", "Store of the company")
        _p(conn, "S0901", "Store of the company", VAT_A, cust=0)
        _p(conn, "S0902", "شركه تضامن البركه للتجاره", VAT_A, cust=0)       # نفس الرقم واسم مختلف: لا ربط
        _p(conn, "C0902", "شركه تضامن البركه للتجاره")
        for i in range(3):                                                  # سجلات «مكرر» تحمل أرقام منشآت حقيقية
            _p(conn, f"C095{i}", "مكرر")
            _p(conn, f"S095{i}", "مكرر", VAT_A if i == 0 else VAT_B, cust=0)
        _p(conn, "S0903", "شركه جودة الخليج", VAT_B, cust=0)
        _p(conn, "C0903", "شركه جودة الخليج")
        _p(conn, "S0904", "شركة دار المصالح للمواد الغذائية ( الفوطة )", VAT_C, cust=0)   # فروع نفس المنشأة
        _p(conn, "S0905", "شركة دار المصالح للمواد الغذائية ( غبيرة )", VAT_C, cust=0)
        _p(conn, "S0906", "مطعم خالد كباب مشوي", "", cust=0)
        _p(conn, "C0907", "عميل نقدي")
        _p(conn, "S0907", "عميل نقدي", cust=0)
        _p(conn, "S0908", "شركه مختلفه", F.company_info().get("vat_number") or "", cust=0)
        return F, F.partner_link_map(conn)


def test_placeholder_and_shared_vat_do_not_chain_entities(links):
    F, m = links
    assert m["C0901"] == ["C0901", "S0901"]                 # المتجر مع نفسه كمورد فقط
    assert m["C0902"] == ["C0902", "S0902"]
    assert m["C0903"] == ["C0903", "S0903"]
    for code in ("C0950", "S0950", "S0951", "C0907", "S0907"):
        assert code not in m                                # الأسماء العامة لا تُربط بالاسم ولا بالرقم
    assert m["S0904"] == ["S0904", "S0905"]                 # فروع نفس المنشأة بنفس الرقم الضريبي تبقى مرتبطة
    ex = F.partner_link_exclusions()
    assert {"C0950", "S0950", "C0907"} <= set(ex["placeholders"])
    assert (VAT_A, ["S0901", "S0902"]) in ex["ambiguous_vat"]          # «مكرر» مستبعد قبل فحص الرقم


def test_name_rules():
    from elhagry_core import engine as E
    assert E.is_placeholder_partner_name("مكرر") and E.is_placeholder_partner_name(" مكرر ")
    assert E.is_placeholder_partner_name("") and E.is_placeholder_partner_name("123") and E.is_placeholder_partner_name("--")
    assert not E.is_placeholder_partner_name("Store of the company")
    n = E.norm_name
    assert E._names_alike(n("مطعم طاجن فلفلة لتقديم الوجبات"), n("مطعم فلفلة لتقديم الوجبات"))
    assert E._names_alike(n("شركه ام اتش بي العربيه السعوديه التجاريه MHP"), n("شركة إم إتش بي العربية السعودية التجارية"))
    assert not E._names_alike(n("مطعم هتش كباب لتقديم الوجبات"), n("مطعم خالد كباب مشوي"))
    assert not E._names_alike(n("مؤسسة عبدالمجيد محمد العزاز للحوم"), n("محمد بن سليمان الدحام للوجبات"))
    assert E.valid_partner_vat("311000000000013") and not E.valid_partner_vat("3103017017100000")
    assert not E.valid_partner_vat("300000000000003") and not E.valid_partner_vat("311000000000013", "311000000000013")


def test_customers_page_shows_own_vs_netted_balance_and_exclusions(links):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    F, _ = links
    with F.db() as conn:
        conn.execute("UPDATE business_partners SET opening_debit=1000 WHERE partner_code='C0901'")
        conn.execute("UPDATE business_partners SET opening_credit=1500 WHERE partner_code='S0901'")
    user = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["user"] = user
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "customers"
    at.run()
    assert not at.exception
    assert any("روابط مستبعدة" in e.label for e in at.expander)
    rows = F.list_partners("customer")
    idx = next(i for i, r in enumerate(rows) if r[0] == "C0901")
    assert rows[idx][-1] == "S0901"
    at.session_state["pp_tbl_customer"] = {"selection": {"rows": [len(rows) - 1 - idx], "columns": [], "cells": []}}
    at.run()
    vals = {m.label: m.value for m in at.metric}
    if "رصيد C0901 وحده" not in vals:   # ترتيب العرض معكوس أو لا: نجرب الفهرس المباشر
        at.session_state["pp_tbl_customer"] = {"selection": {"rows": [idx], "columns": [], "cells": []}}
        at.run()
        vals = {m.label: m.value for m in at.metric}
    assert vals["رصيد C0901 وحده"] == "1,000.00 مدين"
    assert vals["الرصيد المجمع بعد المقاصة (2 أكواد)"] == "500.00 دائن"
