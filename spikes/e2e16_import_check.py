"""The import page on the REAL NKT folder (scan only: nothing is extracted, the source is only read): the channel table of the layout with the extra channels
(E, X1-X3, $A1, $A2 ...) must have evenly spaced, non-overlapping rows (the bug of the first hand test: a taller check box pushed rows into each other).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e16_import_check.py <NKT folder> [work folder]
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402

SOURCE = sys.argv[1]
WORK = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/w_import_test")
check, pump, pump_until, find = h.check, h.pump, h.pump_until, h.find


def rows_of(root):
    stack, hits = [root], []
    while stack:
        it = stack.pop()
        if it.objectName().startswith("chrow_") and it.isVisible():
            hits.append(it)
        stack.extend(it.childItems())
    return sorted(hits, key=lambda i: int(i.objectName().split("_")[1]))


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    app, view, be, prep, analysis = open_app(str(WORK / "records"), str(WORK), size=(1100, 680))
    importer = view._keep[6]
    root = view.rootObject()
    pump(app, 1.0)
    importer.setFolder(SOURCE)
    importer.scan()
    ok = pump_until(app, lambda: importer.busy == "" and importer.plan is not None, 120)
    pump(app, 1.0)
    check("the real folder is scanned (23 EEG files, one layout)", ok and len(importer.plan.records) == 23 and len(importer.layouts) == 1, importer.summary)
    kinds = {c["name"]: c["kind"] for c in importer.channels}
    check("the table has the scalp channels and the extra ones (E, X1.., $A1) by default", len(importer.channels) >= 28 and any(k == "aux" for k in kinds.values()), f"{len(importer.channels)} rows, kinds {sorted(set(kinds.values()))}")
    view.grabWindow().save(str(ROOT / "out/e2e16_1_import_table.png"))
    rows = rows_of(root)
    ys = [r.mapToScene(r.position()).y() if hasattr(r, "position") else r.mapToScene(__import__("PyQt6.QtCore", fromlist=["QPointF"]).QPointF(0, 0)).y() for r in rows]
    gaps = [round(b - a, 1) for a, b in zip(ys, ys[1:])]
    check("the visible rows are evenly spaced (30 px) and none overlaps its neighbour", rows and all(abs(g - 30.0) < 0.6 for g in gaps) and all(r.height() == 30 for r in rows), f"{len(rows)} rows, gaps {sorted(set(gaps))}")
    lv = find(root, "importChannels")
    lv.setProperty("contentY", max(0.0, lv.property("contentHeight") - lv.height()))  # the end of the table: the auxiliary channels (E, X1 ...)
    pump(app, 0.5)
    view.grabWindow().save(str(ROOT / "out/e2e16_2_import_table_end.png"))
    rows = rows_of(root)
    aux = [r for r in rows if find(r, "chaux_" + r.objectName().split("_")[1]) is not None and find(r, "chaux_" + r.objectName().split("_")[1]).isVisible()]
    check("rows of auxiliary channels carry their check box inside the row", aux and all(find(r, "chaux_" + r.objectName().split("_")[1]).height() <= r.height() for r in aux), f"{len(aux)} rows with a check box")
    print(f"\n{sum(r[1] for r in h.results)}/{len(h.results)} checks passed")
    view.close()
    shutil.rmtree(WORK, ignore_errors=True)
    return 0 if all(r[1] for r in h.results) else 1


if __name__ == "__main__":
    sys.exit(main())
