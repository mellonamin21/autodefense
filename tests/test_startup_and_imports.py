"""test_startup_and_imports.py - Başlatıcı betik ve harici dizinden import güvenliği testleri."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_package_init_files_exist_and_engine_is_ui_free():
    engine_init = ROOT / "engine" / "__init__.py"
    ui_init = ROOT / "ui" / "__init__.py"
    assert engine_init.is_file(), "engine/__init__.py eksik"
    assert ui_init.is_file(), "ui/__init__.py eksik"
    assert "streamlit" not in engine_init.read_text(encoding="utf-8").lower()


def test_app_and_summary_guard_sys_path_before_engine_import():
    for filename in ("app.py", "summary.py"):
        source = (ROOT / filename).read_text(encoding="utf-8")
        sys_path_idx = source.find("sys.path.insert")
        engine_import_idx = source.find("from engine.")
        assert sys_path_idx != -1, f"{filename} içinde sys.path koruması yok"
        assert engine_import_idx != -1, f"{filename} içinde engine import bulunamadı"
        assert sys_path_idx < engine_import_idx, (
            f"{filename} içinde sys.path.insert, engine import'undan önce gelmelidir"
        )


def test_summary_runs_from_external_cwd_with_safe_path(tmp_path: Path):
    env = os.environ.copy()
    env["PYTHONSAFEPATH"] = "1"
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "summary.py")],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"summary.py harici dizinden başarısız: {proc.stderr}"
    assert "BASLANGIC" in proc.stdout


def test_app_import_works_from_external_cwd_with_safe_path(tmp_path: Path):
    env = os.environ.copy()
    env["PYTHONSAFEPATH"] = "1"
    env.pop("PYTHONPATH", None)
    code = (
        "from streamlit.testing.v1 import AppTest; "
        f"at = AppTest.from_file(r'{ROOT / 'app.py'}', default_timeout=30); "
        "at.run(); "
        "assert len(at.exception) == 0, str(at.exception)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"app.py harici dizinden başarısız: {proc.stderr}"


def test_baslat_bat_avoids_percent_errorlevel_and_uses_errorlevel_checks():
    bat_text = (ROOT / "baslat.bat").read_text(encoding="utf-8")
    assert "%errorlevel%" not in bat_text.lower(), (
        "baslat.bat parantez içinde genişleyen %errorlevel% kullanmamalıdır"
    )
    assert "if not errorlevel 1" in bat_text.lower()
    assert "if errorlevel 1" in bat_text.lower()
    assert '--python ".venv\\Scripts\\python.exe"' in bat_text
