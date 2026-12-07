# -*- coding: utf-8 -*-
"""إشعارات مردود المشتريات المسجلة في HansaWorld على 22380 بدل 41201: تخفض التكلفة مرة واحدة، ويُلغى التصحيح وحده بعد
تصحيحها في HansaWorld، وتكلفة كل شهر من دفتر الأستاذ — وسجل أخطاء البرنامج وصفحة App Error."""
import os
import shutil

import pytest
from openpyxl import load_workbook

from conftest import ROOT
from elhagry_core import engine as E
from elhagry_core import hansa_import as H
from elhagry_core import ledger as L
from test_hansa_8files import _gl, hw_folder  # noqa: F401


def _line(t, d, acc, dr=0.0, cr=0.0):
    return dict(trans=t, date=d, acc=acc, debit=dr, credit=cr, text="")


def test_detection_needs_an_open_return():
    led = dict(lines=[
        _line("RETPU.26000001", "2026-01-05", "41201", 100), _line("RETPU.26000001", "2026-01-05", "11310", cr=100),
        _line("P/INV.26000001", "2026-01-06", "22101", 115), _line("P/INV.26000001", "2026-01-06", "41201", cr=100),
        # نفس المبلغ بلا مردود مفتوح (فرق سعر): لا يُصحَّح
        _line("P/INV.26000002", "2026-01-07", "22101", 115), _line("P/INV.26000002", "2026-01-07", "22380", cr=100),
        _line("RETPU.26000003", "2026-02-01", "41201", 40),
        _line("P/INV.26000003", "2026-02-01", "22101", 46), _line("P/INV.26000003", "2026-02-01", "22380", cr=40),
        _line("2026.26000009", "2026-03-01", "22380", 40), _line("2026.26000009", "2026-03-01", "41201", cr=40)])
    fixes, corrections, review = H.returns_misposted(led, "2026-12-31")
    assert [(f[0], f[2]) for f in fixes] == [("P/INV.26000003", 40)]
    assert [(c[0], c[2]) for c in corrections] == [("2026.26000009", 40)]
    assert review == [("P/INV.26000002", 100)]
    assert H.returns_misposted(led, "2026-02-28")[1] == []


def _add(files, folder, rows, tb):
    """rows: (الحساب، الحركة، التاريخ، مدين، دائن). tb: {الحساب: (مدين تراكمي، دائن تراكمي)} لحسابات جديدة في الميزان."""
    out = dict(files)
    for k in ("ledger", "balance"):
        out[k] = os.path.join(folder, os.path.basename(files[k]))
        if out[k] != files[k]:
            shutil.copy(files[k], out[k])
    wb = load_workbook(out["ledger"])
    ws = wb.worksheets[0]
    for acc, t, d, dr, cr in rows:
        ws.append([f"ACCOUNT {acc}  حساب {acc}"])
        ws.append([t, d, "TESTER", "", dr or None, cr or None, 0])
    wb.save(out["ledger"])
    wb = load_workbook(out["balance"])
    ws = wb.worksheets[0]
    last = ws.max_row
    for acc, (dr, cr) in tb.items():
        ws.insert_rows(last)
        bal = dr - cr
        for c, x in enumerate((int(acc), f"حساب {acc}", None, None, dr, cr, dr, cr, max(bal, 0) or None, max(-bal, 0) or None), 1):
            ws.cell(last, c).value = x
    wb.save(out["balance"])
    return out


RETURN = [("41201", "RETPU.25000001", "20/08/2025", 400, 0), ("11310", "RETPU.25000001", "20/08/2025", 0, 400),
          ("22101", "P/INV.25000009", "21/08/2025", 400, 0), ("22380", "P/INV.25000009", "21/08/2025", 0, 400)]


def test_credit_note_reduces_cost_once_until_fixed_in_hansaworld(erp, hw_folder, tmp_path):  # noqa: F811
    F = erp
    _folder, f = hw_folder
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    bad = _add(f, str(tmp_path / "a"), RETURN, {"41201": (400, 0), "22380": (0, 400)})
    for _ in range(2):      # إعادة الرفع لا تكرر التصحيح
        H.run_hansa_import(**bad, tb_as_of="2025-09-30")
        g = F.income_figures(F.DASH_FROM, "2025-12-31")
        assert g["hw"]["returns_fix"] == 400 and g["cogs"] == pytest.approx(2000)
        assert _gl(F, "41201") == 0 and _gl(F, "22380") == 0
        m, bs = F.fetch_dashboard_metrics(), L.balance_sheet(F.today())
        assert m["cogs_41201"] == 0 and bs["balanced"] and bs["profit"] == pytest.approx(m["profit"])
    # كل شهر بتكلفته من الدفتر: أغسطس صفر (المردود وتصحيحه)، وسبتمبر 2000
    rep = F.rep_monthly_pnl(dict(d_from="2025-08-01", d_to="2025-09-30"))
    assert {r[0]: round(r[2], 2) for r in rep.rows} == {"2025-08": 0, "2025-09": 2000}
    assert rep.total[9] == pytest.approx(m["profit"])
    # المحاسب صحّحه في HansaWorld (من ح/ 22380 إلى ح/ 41201) في ميزان لاحق: التكلفة لا تنخفض مرتين
    good = _add(f, str(tmp_path / "b"), RETURN + [("22380", "2025.25000007", "05/10/2025", 400, 0),
                                                  ("41201", "2025.25000007", "05/10/2025", 0, 400)],
                {"41201": (400, 400), "22380": (400, 400)})
    H.run_hansa_import(**good, tb_as_of="2025-10-31")
    g = F.income_figures(F.DASH_FROM, "2025-12-31")
    assert g["hw"]["returns_fix"] == 0 and g["cogs"] == pytest.approx(2000)
    assert F.income_figures(F.DASH_FROM, "2025-09-30")["cogs"] == pytest.approx(2000)      # الفترة السابقة ثابتة
    assert _gl(F, "41201") == 0 and _gl(F, "22380") == 0 and L.balance_sheet(F.today())["balanced"]


@pytest.fixture
def log_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "LOG_DIR", str(tmp_path / "logs"))


def _boom(msg):
    try:
        raise ValueError(msg)
    except ValueError as e:
        return E.log_error(e, "page:test")


def test_error_log_read_trim_and_clear(erp, log_dir, monkeypatch):
    F = erp
    assert F.read_error_log() == []
    refs = [_boom("one"), _boom("two\nlines")]
    rows = F.read_error_log()
    assert [r["ref"] for r in rows] == refs[::-1] and rows[1]["error"] == "ValueError: one"
    assert rows[0]["where"] == "page:test" and rows[0]["user"] == "tester" and "Traceback" in rows[0]["trace"]
    monkeypatch.setattr(E, "ERROR_LOG_MAX", 2000)
    for i in range(30):
        _boom(f"n{i}")
    assert os.path.getsize(E.error_log_path()) < 3000 and F.read_error_log()[0]["error"] == "ValueError: n29"
    E.set_current_user("clerk", "test", dict(username="clerk", is_admin=False, perms=["audit"]))
    with pytest.raises(F.UserError):
        F.clear_error_log()
    E.set_current_user("tester", "test")
    assert F.clear_error_log() > 0 and F.read_error_log() == []


def _open(user, page):
    import time
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
    at.session_state["user"] = user
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = page
    return at.run()


def test_page_crash_is_logged_and_shown_in_app_error(erp, log_dir, monkeypatch):
    F = erp
    user = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at = _open(user, "dashboard")
    keys = [b.key for b in at.sidebar.button]
    assert keys.index("nav_btn_app_errors") == keys.index("nav_btn_audit") + 1       # بجوار سجل التدقيق مباشرة
    assert not at.error and not any("تم تحديث البرنامج" in w.value for w in at.warning)
    # محرك أقدم من الواجهة (سبب الرسالة الحمراء السابقة): تنبيه واضح بدل الانهيار
    monkeypatch.setattr(E, "LOADED_AT", 1.0)
    monkeypatch.setattr(F, "LOADED_AT", 1.0)
    real = F.fetch_dashboard_metrics()
    old = {k: v for k, v in real.items() if k not in ("cogs_41201", "returns_fix", "hw_cogs", "cogs_lines")}
    monkeypatch.setattr(F, "fetch_dashboard_metrics", lambda: old)
    at = _open(user, "dashboard")
    assert not at.exception and not at.error and any("تم تحديث البرنامج" in w.value for w in at.warning)

    def broken():
        return {"sales": 1}
    monkeypatch.setattr(F, "fetch_dashboard_metrics", broken)
    at = _open(user, "dashboard")
    assert not at.exception and "App Error" in at.error[0].value       # لا رسالة Streamlit المحجوبة
    ref = F.read_error_log()[0]["ref"]
    assert ref in at.error[0].value
    at = _open(user, "app_errors")
    assert not at.exception and any("KeyError" in e.label for e in at.expander) and "KeyError" in at.code[0].value
    at.button(key="err_clear").click().run()
    assert not at.exception and F.read_error_log() == []
