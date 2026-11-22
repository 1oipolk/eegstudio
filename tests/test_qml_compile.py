"""Every QML file compiles (syntax, unknown types): run in a process of its own on Qt's offscreen platform, so no window appears and no other test's Qt application is touched."""
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtQml")
ROOT = Path(__file__).resolve().parents[1]


def test_all_qml_files_compile():
    got = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "qml_check.py")], capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=ROOT)
    out = got.stdout + got.stderr
    assert got.returncode == 0 and "failed: 0" in out, out
    assert "OK   Viewer.qml" in out and "OK   Preprocess.qml" in out and "OK   ParamRow.qml" in out and "OK   KeepListView.qml" in out
