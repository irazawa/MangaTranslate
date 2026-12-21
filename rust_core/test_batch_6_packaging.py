"""Batch 6 packaging tests: wheel discovery, bootstrap install, PE DLL audit, and EXE checks."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
import zipfile

import pytest

import launcher_app
from rust_core.build_package import audit_pyd_dlls, inspect_pe_imports
from src.ui.bootstrap_setup import BootstrapWorker, _find_matching_rust_wheel


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_find_matching_rust_wheel_selection(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    assert _find_matching_rust_wheel(str(tmp_path), "cp311") is None

    # Ignore wrong Python ABI and non-win_amd64 wheels
    (wheels / "mangatranslate_rs-0.4.0-cp312-cp312-win_amd64.whl").write_bytes(b"bad")
    (wheels / "mangatranslate_rs-0.4.0-cp311-cp311-manylinux_x86_64.whl").write_bytes(b"bad")
    assert _find_matching_rust_wheel(str(tmp_path), "cp311") is None

    # Match cp311 and prefer newer file
    older = wheels / "mangatranslate_rs-0.3.0-cp311-cp311-win_amd64.whl"
    newer = wheels / "mangatranslate_rs-0.4.0-cp311-cp311-win_amd64.whl"
    older.write_bytes(b"old")
    os.utime(older, (1_700_000_000, 1_700_000_000))
    newer.write_bytes(b"new")
    os.utime(newer, (1_700_000_100, 1_700_000_100))
    assert Path(_find_matching_rust_wheel(str(tmp_path), "cp311")) == newer

    # abi3 wheel is accepted if no cp311-specific wheel is newer
    abi3 = wheels / "mangatranslate_rs-0.5.0-cp39-abi3-win_amd64.whl"
    abi3.write_bytes(b"abi3")
    os.utime(abi3, (1_700_000_200, 1_700_000_200))
    assert Path(_find_matching_rust_wheel(str(tmp_path), "cp311")) == abi3


def test_bootstrap_install_bundled_rust_wheel_is_non_fatal(tmp_path, monkeypatch):
    worker = BootstrapWorker(str(tmp_path))
    logs = []
    worker.logLine.connect(logs.append)

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: Mock(returncode=0, stdout="cp311\n"),
    )
    # No wheel present -> cleanly returns False without calling pip
    called = []
    monkeypatch.setattr(worker, "_run_command", lambda cmd, label: called.append((cmd, label)))
    assert worker._install_bundled_rust_wheel("venv/Scripts/python.exe") is False
    assert called == []

    # Wheel present -> installs via pip --no-deps --force-reinstall
    wdir = tmp_path / "wheels"
    wdir.mkdir()
    whl = wdir / "mangatranslate_rs-0.4.0-cp311-cp311-win_amd64.whl"
    whl.write_bytes(b"stub")
    assert worker._install_bundled_rust_wheel("venv/Scripts/python.exe") is True
    assert len(called) == 1
    assert "--no-deps" in called[0][0] and "--force-reinstall" in called[0][0]
    assert called[0][0][-1] == str(whl)

    # Pip failure -> non-fatal warning, returns False
    def fail_cmd(*_a, **_kw):
        raise RuntimeError("pip boom")

    monkeypatch.setattr(worker, "_run_command", fail_cmd)
    assert worker._install_bundled_rust_wheel("venv/Scripts/python.exe") is False
    assert any("[WARN]" in line for line in logs)


def test_installed_pyd_has_no_non_os_dll_imports():
    import mangatranslate_rs

    pkg_dir = Path(mangatranslate_rs.__file__).parent
    pyds = list(pkg_dir.glob("*.pyd"))
    assert pyds, f"No .pyd found in {pkg_dir}"
    for pyd in pyds:
        dlls = inspect_pe_imports(pyd.read_bytes())
        assert dlls, f"No imports parsed from {pyd}"
        assert audit_pyd_dlls(dlls) == [], f"Unexpected DLLs in {pyd.name}: {audit_pyd_dlls(dlls)}"


def test_root_exe_and_launcher_helpers(tmp_path):
    exe = REPO_ROOT / "MangaTranslate.exe"
    assert exe.is_file()
    assert 5_000_000 < exe.stat().st_size < 65_000_000
    assert launcher_app._needs_first_run_setup(str(tmp_path)) is True
    assert launcher_app._should_start_external_inpainting(str(tmp_path)) is False


def test_portable_runtime_skips_venv_setup(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "python311._pth").write_text("python311.zip\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    python, pythonw = launcher_app._venv_python_paths(str(tmp_path))
    assert Path(python) == runtime / "python.exe"
    assert Path(pythonw) == runtime / "pythonw.exe"
    assert launcher_app._needs_first_run_setup(str(tmp_path)) is False
