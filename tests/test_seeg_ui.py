"""The sEEG window driven like a person would (mouse clicks, key presses, a drag across the waveform) on Qt's offscreen platform with the software scene graph: no window appears.

The scenario is ``tools/seeg_ui_check.py`` (run in a process of its own: it needs its own Qt application and the offscreen platform): it opens records, switches the contact whose
time-frequency picture is shown (buttons, keys, the table, the wall), removes and restores contacts (with the name box flashing when no name is given), sets the S2 handling and the
filter, processes, looks at the marks in the viewer (dismisses one, marks a span by dragging), changes the reference by ticking contacts, turns on HFO while the viewer holds the
old result, and exports. Every step is checked against what the backends hold and what the QML items show.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtQuick")
pytest.importorskip("PyQt6.QtTest")
ROOT = Path(__file__).resolve().parents[1]


def test_the_seeg_window_works_when_driven_by_mouse_and_keys():
    got = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "seeg_ui_check.py")], capture_output=True, text=True, encoding="utf-8", timeout=600, cwd=ROOT)
    lines = [ln for ln in got.stdout.splitlines() if ln.startswith("{")]
    assert lines, got.stdout[-2000:] + got.stderr[-2000:]
    res = json.loads(lines[-1])
    failed = [f"{s['name']}\n{s['detail']}" for s in res["steps"] if not s["ok"]]
    assert not failed, "\n\n".join(failed)
    assert len(res["steps"]) >= 25
