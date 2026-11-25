# -*- coding: utf-8 -*-
"""فصل المنتج (الحاجري) عن الشركة العميلة: ELHAGRY_CLIENT يختار مجلد بيانات مستقلاً به قاعدة بياناتها و.env وشعارها،
والكود لا يحمل بيانات أي شركة عميلة."""
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT

PROBE = ("import json, elhagry_core.engine as E; "
         "print(json.dumps(dict(data=E.DATA_DIR, db=E.DB_FILE, backups=E.BACKUP_DIR, att=E.ATTACH_DIR, client=E.CLIENT, "
         "admin=__import__('os').environ.get('ELHAGRY_ADMIN_USER'), company=E.COMPANY_DEFAULTS['company_name'], "
         "vat=E.COMPANY_DEFAULTS['vat_number'], logo=E.find_company_logo())))")


def _probe(env_extra, app_env=None, tmp=None):
    """يشغّل المحرك في عملية منفصلة بمجلد برنامج مؤقت (نسخة رابطة) حتى لا تُمس بيئة الاختبارات ولا البيانات الحقيقية."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ELHAGRY_")}
    env.update(env_extra)
    env["PYTHONPATH"] = ROOT
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", PROBE], env=env, capture_output=True, text=True,
                         encoding="utf-8", cwd=tmp or ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_client_selects_separate_data_dir(tmp_path):
    client_dir = tmp_path / "acme"
    client_dir.mkdir()
    (client_dir / ".env").write_text("ELHAGRY_ADMIN_USER=acme.admin\nELHAGRY_COMPANY_NAME=شركة أكمي\n"
                                     "ELHAGRY_COMPANY_VAT_NUMBER=300000000000003\n", encoding="utf-8")
    (client_dir / "company_logo.jpeg").write_bytes(b"x")
    r = _probe({"ELHAGRY_DATA_DIR": str(client_dir)})
    assert os.path.normcase(r["db"]) == os.path.normcase(str(client_dir / "accounting.db"))
    assert os.path.normcase(r["backups"]) == os.path.normcase(str(client_dir / "backups"))
    assert os.path.normcase(r["att"]) == os.path.normcase(str(client_dir / "attachments"))
    # .env الخاص بالشركة يُحمَّل من مجلد بياناتها، وبيانات المنشأة المبدئية منه
    assert r["admin"] == "acme.admin" and r["company"] == "شركة أكمي" and r["vat"] == "300000000000003"
    assert os.path.normcase(r["logo"]) == os.path.normcase(str(client_dir / "company_logo.jpeg"))


def test_client_name_maps_to_clients_folder():
    from elhagry_core import engine as E
    assert E.client_data_dir("foodzone") == os.path.join(E.APP_DIR, "clients", "foodzone")
    for bad in ("../x", "a b", "", "x/y"):
        with pytest.raises(ValueError):
            E.client_data_dir(bad)


def test_product_defaults_carry_no_client_data(tmp_path):
    r = _probe({"ELHAGRY_DATA_DIR": str(tmp_path), "ELHAGRY_NO_DOTENV": "1"})
    assert r["vat"] == "" and r["company"].startswith("اسم المنشأة")


def test_product_code_has_no_client_identity():
    """هوية المنتج «الحاجري» فقط؛ لا بيانات قانونية لأي شركة عميلة داخل الكود (رقم ضريبي سعودي أو آيبان)."""
    import re
    for rel in ("elhagry_core/engine.py", "elhagry_desktop/app.py", "elhagry_desktop/phase2.py", "streamlit_app.py"):
        src = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        real_vat = [v for v in re.findall(r"(?<!\d)3\d{13}3(?!\d)", src) if v.count("0") < 10]   # أمثلة القوالب أصفار
        assert not real_vat, (rel, real_vat)
        assert not re.search(r"SA\d{22}", src), (rel, "IBAN")
    from elhagry_core import engine as E
    assert E.BRAND_AR == "نظام الحاجري المالي" and E.BRAND_EN == "ELHAGRY Financial Systems"


def test_client_env_overrides_root_env(tmp_path):
    """.env مجلد البرنامج لا يغلب .env الشركة (مثل مسار قاعدة البيانات أو المدير)، والبيئة الفعلية تبقى الأعلى."""
    from elhagry_core import engine as E
    root_env, client_env = tmp_path / "root.env", tmp_path / "client.env"
    root_env.write_text("ELHAGRY_T_KEY=root\nELHAGRY_T_ONLYROOT=r\n", encoding="utf-8")
    client_env.write_text("ELHAGRY_T_KEY=client\nELHAGRY_T_REAL=client\n", encoding="utf-8")
    saved = {k: os.environ.get(k) for k in ("ELHAGRY_NO_DOTENV", "ELHAGRY_T_KEY", "ELHAGRY_T_ONLYROOT", "ELHAGRY_T_REAL")}
    try:
        os.environ.pop("ELHAGRY_NO_DOTENV", None)
        for k in ("ELHAGRY_T_KEY", "ELHAGRY_T_ONLYROOT"):
            os.environ.pop(k, None)
        os.environ["ELHAGRY_T_REAL"] = "real"
        keys = E.load_env_file(str(root_env))
        E.load_env_file(str(client_env), override=keys)
        assert os.environ["ELHAGRY_T_KEY"] == "client"
        assert os.environ["ELHAGRY_T_ONLYROOT"] == "r"
        assert os.environ["ELHAGRY_T_REAL"] == "real"
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_missing_client_folder_gives_clear_error():
    env = {k: v for k, v in os.environ.items() if not k.startswith("ELHAGRY_")}
    env.update({"ELHAGRY_CLIENT": "no_such_client_zz", "ELHAGRY_NO_DOTENV": "1", "PYTHONPATH": ROOT})
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", "import elhagry_core.engine"], env=env, capture_output=True,
                         text=True, encoding="utf-8", cwd=ROOT)
    assert out.returncode != 0
    assert "مجلد الشركة العميلة غير موجود" in out.stderr and "no_such_client_zz" in out.stderr


def test_company_rep_name_saved_from_settings(erp):
    F = erp
    info = F.company_info()
    info["company_name"] = info["company_name"] or "منشأة اختبار"
    with F.db() as conn:
        conn.execute("INSERT INTO sales_reps (name, active) VALUES (?, 1)", ("مندوب الشركة",))
    F.save_company_info(dict(info, rep_name="مندوب الشركة"))
    assert F.company_info()["rep_name"] == "مندوب الشركة"
    with pytest.raises(F.UserError):
        F.save_company_info(dict(info, rep_name="اسم غير مسجل"))
    F.save_company_info(dict(info, rep_name=""))
    assert F.company_info()["rep_name"] == ""
