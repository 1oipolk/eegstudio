"""The application's ONE window (EEG and sEEG side by side) driven like a person would (mouse clicks, key presses, a drag) on Qt's offscreen platform with the software scene graph:
no window appears. The scenario is ``tools/seeg_ui_check.py --unified`` (a process of its own): the sEEG steps of the two-branch window, and the table of recordings with both
branches, the branch switch of pages 2-4, the label set shared by both branches (an event for EEG, sEEG or both) and a recording left out of one branch."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtQuick")
pytest.importorskip("PyQt6.QtTest")
ROOT = Path(__file__).resolve().parents[1]


def test_the_one_window_works_with_both_branches_when_driven_by_mouse_and_keys():
    got = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "seeg_ui_check.py"), "--unified"], capture_output=True, text=True, encoding="utf-8", timeout=900, cwd=ROOT)
    lines = [ln for ln in got.stdout.splitlines() if ln.startswith("{")]
    assert lines, got.stdout[-2000:] + got.stderr[-2000:]
    res = json.loads(lines[-1])
    failed = [f"{s['name']}\n{s['detail']}" for s in res["steps"] if not s["ok"]]
    assert not failed, "\n\n".join(failed)
    assert len(res["steps"]) >= 41
