# -*- coding: utf-8 -*-
"""حاوية جديدة بلا مجلد الشركة (Streamlit Cloud): يُنشأ المجلد مع Turso أو ELHAGRY_INIT_CLIENT=1 فقط، وإلا يبقى الإيقاف.
كل حالة في عملية بايثون مستقلة (المسار يُحسب عند استيراد المحرك) على نسخة مؤقتة من البرنامج: لا تُمس clients/ الحقيقية."""
import os
import shutil
import subprocess
import sys

import pytest

from conftest import ROOT

CLIENT = "ztest_bootstrap"


@pytest.fixture
def app_copy(tmp_path):
    dst = tmp_path / "app"
    shutil.copytree(os.path.join(ROOT, "elhagry_core"), dst / "elhagry_core",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def _start(app, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("ELHAGRY_")}
    e.update(ELHAGRY_NO_DOTENV="1", ELHAGRY_CLIENT=CLIENT, PYTHONUTF8="1", **env)
    code = "import elhagry_core.engine as E; print(E.DATA_DIR); print(E.DB_FILE)"
    return subprocess.run([sys.executable, "-c", code], cwd=str(app), env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def test_missing_client_dir_still_stops_without_turso(app_copy):
    r = _start(app_copy)
    assert r.returncode != 0 and "RuntimeError" in r.stderr
    assert not (app_copy / "clients" / CLIENT).exists()


@pytest.mark.parametrize("env", [dict(ELHAGRY_TURSO_URL="libsql://example.invalid"), dict(ELHAGRY_INIT_CLIENT="1")])
def test_missing_client_dir_is_created_with_turso_or_explicit_init(app_copy, env):
    r = _start(app_copy, **env)
    assert r.returncode == 0, r.stderr
    data_dir, db_file = r.stdout.split()
    assert os.path.isdir(data_dir) and data_dir.endswith(os.path.join("clients", CLIENT))
    replica = "accounting.turso.db" if "ELHAGRY_TURSO_URL" in env else "accounting.db"   # نسخة Turso ملف مستقل
    assert db_file == os.path.join(data_dir, replica) and os.listdir(data_dir) == []   # مجلد فارغ: لا بيانات


def test_existing_client_dir_is_left_untouched(app_copy):
    d = app_copy / "clients" / CLIENT
    d.mkdir(parents=True)
    (d / "accounting.db").write_bytes(b"keep")
    r = _start(app_copy, ELHAGRY_INIT_CLIENT="1")
    assert r.returncode == 0, r.stderr
    assert (d / "accounting.db").read_bytes() == b"keep"
