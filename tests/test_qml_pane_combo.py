"""The pickers in a pane's title bar (montage, display filter): the drop-down list shows the text of every item. Run off screen in a process of its own
(tools/qml_combo_check.py): a list of our own items that forgot to say its text was blank on the screen and nothing else noticed."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtQml")
ROOT = Path(__file__).resolve().parents[1]


def test_the_drop_down_of_a_pane_picker_lists_its_items_with_their_text():
    got = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "qml_combo_check.py")], capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=ROOT)
    assert got.returncode == 0, got.stderr[-800:]
    d = json.loads(got.stdout.strip().splitlines()[-1])
    assert [i["text"] for i in d["items"]] == ["原样", "平均参考", "双极（双香蕉）"], d
    assert d["display"] == "双极（双香蕉）" and d["boxHeight"] == 22
    assert all(i["height"] == 22 and i["width"] == d["boxWidth"] for i in d["items"])  # as tall as the box, as wide as the box: nothing cut off
