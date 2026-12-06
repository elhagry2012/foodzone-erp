# -*- coding: utf-8 -*-
"""الإعدادات ← قاعدة البيانات: حفظ النسخة الاحتياطية واستعادتها بلا أعطال خام، وبرسائل بلغة الواجهة."""
import os
import re
import sqlite3
import time

import pytest

from elhagry_core import engine as E

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "streamlit_app.py")
ARABIC = re.compile(r"[؀-ۿ]")


def _names(F):
    with F.db() as conn:
        return [r[0] for r in conn.execute("SELECT name FROM business_partners ORDER BY partner_code")]


def _rename(F, name):
    with F.db() as conn:
        conn.execute("UPDATE business_partners SET name=?", (name,))


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _settings(F, tmp_path, monkeypatch, local, lang="ar"):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(E, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(E, "LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ELHAGRY_OPEN_LOCAL", "1" if local else "0")
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["user"] = F.authenticate(F.main_admin_user(), os.environ["ELHAGRY_ADMIN_PASSWORD"])
    at.session_state["last_seen"] = time.time()
    at.session_state["nav"] = "company"
    at.run()
    assert not at.exception
    if lang == "en":
        at.segmented_control(key="ui_lang_pick").set_value("en").run()
        assert not at.exception
    return at


def _log(tmp_path):
    return (tmp_path / "logs" / "app_errors.log").read_text(encoding="utf-8")


def test_restore_roundtrip(world):
    F = world["F"]
    before, old = _names(F), _bytes(F.backup_database("t"))
    _rename(F, "changed")
    F.restore_database(old)
    assert _names(F) == before


def test_bad_files_are_refused_and_data_kept(world, tmp_path, monkeypatch):
    F = world["F"]
    monkeypatch.setattr(E, "LOG_DIR", str(tmp_path / "logs"))
    before, good = _names(F), _bytes(F.backup_database("t"))
    other = str(tmp_path / "other.db")
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE x (a)")
    c.commit()
    c.close()
    newer = F.backup_database("newer")
    c = sqlite3.connect(newer)
    c.execute(f"PRAGMA user_version = {E.SCHEMA_VERSION + 1}")
    c.close()
    for data in (b"", b"hello", b"SQLite format 3\x00" + b"junk" * 500, good[:len(good) // 2], _bytes(other), _bytes(newer)):
        with pytest.raises(F.UserError):
            F.restore_database(data)
        assert _names(F) == before


def test_failed_upgrade_puts_previous_data_back(world, monkeypatch):
    F = world["F"]
    old = _bytes(F.backup_database("t"))
    _rename(F, "current")

    def boom():
        raise RuntimeError("upgrade failed")

    monkeypatch.setattr(E, "init_db", boom)
    with pytest.raises(RuntimeError):
        F.restore_database(old)
    assert set(_names(F)) == {"current"}


def test_locked_database_fails_in_time_and_keeps_data(world, monkeypatch):
    F = world["F"]
    before, old = _names(F), _bytes(F.backup_database("t"))
    monkeypatch.setattr(E, "DB_TIMEOUT", 0.3)
    lock = sqlite3.connect(E.DB_FILE)
    lock.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            F.restore_database(old)
    finally:
        lock.rollback()
        lock.close()
    assert _names(F) == before


def test_failed_copy_leaves_no_partial_backup(world, monkeypatch):
    def boom(src, dst):
        dst.execute("CREATE TABLE half (a)")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(E, "_copy_pages", boom)
    with pytest.raises(sqlite3.OperationalError):
        world["F"].backup_database("partial")
    assert not [f for f in os.listdir(E.BACKUP_DIR) if "partial" in f]


@pytest.mark.skipif(not hasattr(os, "startfile"), reason="ويندوز فقط")
def test_local_button_opens_folder_not_db_file(world, tmp_path, monkeypatch):
    """العطل الأصلي: WinError 1155 عند فتح ملف ‎.db. الآن يُفتح المجلد، وفشل فتحه لا يُفشل النسخة."""
    opened = []

    def startfile(path):
        opened.append(path)
        raise OSError(22, "No application is associated", path, 1155)

    at = _settings(world["F"], tmp_path, monkeypatch, local=True)
    monkeypatch.delenv("ELHAGRY_NO_AUTO_OPEN")
    monkeypatch.setattr(os, "startfile", startfile)
    at.button(key="prep_dbbackup").click().run()
    assert not at.exception and not at.error
    assert len(opened) == 1 and os.path.isdir(opened[0])
    saved = [f for f in os.listdir(E.BACKUP_DIR) if f.startswith("accounting_manual_")]
    assert len(saved) == 1 and any(saved[0] in c.value for c in at.code)
    assert "Traceback" in _log(tmp_path)


def test_remote_button_prepares_download(world, tmp_path, monkeypatch):
    at = _settings(world["F"], tmp_path, monkeypatch, local=False)
    at.button(key="prep_dbbackup").click().run()
    assert not at.exception and not at.error
    assert at.session_state["_db_backup"]["data"].startswith(b"SQLite format 3\x00")
    assert not at.session_state["_db_backup"]["path"]


@pytest.mark.parametrize("lang", ["ar", "en"])
def test_failure_message_matches_language_and_is_logged(world, tmp_path, monkeypatch, lang):
    at = _settings(world["F"], tmp_path, monkeypatch, local=False, lang=lang)

    def boom(path):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(world["F"], "copy_database", boom)
    at.button(key="prep_dbbackup").click().run()
    assert not at.exception and len(at.error) == 1
    msg = at.error[0].value
    assert bool(ARABIC.search(msg)) == (lang == "ar"), msg
    ref = re.search(r"[0-9A-F]{8}$", msg).group(0)
    log = _log(tmp_path)
    assert ref in log and "Traceback" in log and "PermissionError" in log
