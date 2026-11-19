"""Real-window check of the project page and the doctor's marks on REAL extracted records (EEG and sEEG-file scalp records in one project; small window, D3D11).

    .venv/Scripts/python.exe -X utf8 -u spikes/doctor9_check.py
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QMouseEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_app  # noqa: E402

RECORDS = ROOT / "out/ingest/records"
WORK = ROOT / "out/project_ui"
OUT = ROOT / "out"
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}", flush=True)


def pump_until(app, cond, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def pump(app, s):
    pump_until(app, lambda: False, s)


def grab(view):
    img = view.grabWindow().convertToFormat(view.grabWindow().Format.Format_RGBA8888)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].copy(), img


def find(root, name):
    stack = [root]
    while stack:
        it = stack.pop()
        if it.objectName() == name:
            return it
        stack.extend(it.childItems())
    return None


def click_at(view, p):
    for kind, down in ((QEvent.Type.MouseButtonPress, True), (QEvent.Type.MouseButtonRelease, False)):
        QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def click(view, item):
    click_at(view, item.mapToScene(QPointF(item.width() / 2, item.height() / 2)))


def colour_count(arr, rect, hex_color, tol=30):
    x, y, w, h = rect
    c = QColor(hex_color)
    return int((np.abs(arr[y:y + h, x:x + w].astype(int) - np.array([c.red(), c.green(), c.blue()])).max(axis=2) <= tol).sum())


def reveal(root, flick_name, item):
    fl = find(root, flick_name)
    fl.setProperty("contentY", max(0.0, item.mapToItem(fl.property("contentItem"), QPointF(0, 0)).y() - 40))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    app, view, be, prep, analysis = open_app(str(RECORDS), str(WORK), size=(1100, 680))
    projects = view._keep[5]
    labels = view._keep[4]
    pump(app, 2.0)
    root = view.rootObject()
    dpr = view.devicePixelRatio()
    pages = find(root, "pages")

    # A. the project page lists both kinds of record together
    rows = projects.rows
    types = {r["type"] for r in rows}
    check("the record table lists EEG records and sEEG-file scalp records together", types == {"eeg_only", "seeg_with_scalp"} and len(rows) >= 5, f"{[(r['id'], r['typeName'], r['fsText']) for r in rows]}")
    check("the project page is the first page and shows the summary", pages.property("currentIndex") == 0 and "EEG" in projects.summary and find(root, "recordTable") is not None, projects.summary)
    arr, img = grab(view)
    img.save(str(OUT / "doctor9_1_records.png"))
    projects.setTypeFilter("sEEG文件·头皮导联")
    pump(app, 0.3)
    check("the type filter shows only one type", {r["type"] for r in projects.rows} == {"seeg_with_scalp"})
    projects.setTypeFilter("全部")
    pump(app, 0.3)

    # B. open an EEG record with a seizure: the doctor list and the marks on the waveform
    projects.openRecord("DC0382JG")
    timeline = view._keep[7]
    pump_until(app, lambda: not timeline.busy and "DC0382JG" in labels.store.records(), 900)  # (another patient: that patient's timeline is built)
    pump(app, 1.0)
    check("opening a record moves to the preprocessing page and hands the record to every page", pages.property("currentIndex") == 1 and projects.current == "DC0382JG" and "DC0382JG" in labels.store.records(), f"{labels.store.records()}")
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    click(view, find(root, "doctorTab"))
    pump(app, 0.6)
    lines = labels.doctorLines
    texts = [r["text"] for r in lines]
    check("the doctor list has the visible marks of this record (system lines are hidden)", len(lines) >= 6 and "Sezure--on" in texts and "RESET ON" not in texts and "REC START" not in " ".join(texts), f"{[(r['timeText'], r['text'], r['categoryName']) for r in lines]}")
    cats = {r["category"] for r in lines}
    check("marks carry categories (onset word, end word, ...)", {"onset", "end"} <= cats, f"{sorted(cats)}")
    onset = next(r for r in lines if r["text"] == "Sezure--on")

    # C. list -> waveform
    from PyQt6.QtCore import Q_ARG, QMetaObject
    lv = find(root, "lineView")  # (the list holds every record's marks now: bring the row into view first)
    QMetaObject.invokeMethod(lv, "positionViewAtIndex", Q_ARG(int, lines.index(onset)), Q_ARG(int, 2))
    pump(app, 0.4)
    row_item = find(root, "line_" + onset["id"])
    click(view, row_item)
    pump(app, 0.8)
    vp = be.vm.vp(0)
    check("clicking a list row centres the waveform on the mark and places the cursor", abs((vp.t0 + vp.t1) / 2 - onset["time"]) < 1.0 and abs(be.vm.cursor - onset["time"]) < 0.01, f"view {vp.t0:.0f}-{vp.t1:.0f}, cursor {be.vm.cursor}")
    w0 = find(root, "wave_0_0")
    p0 = w0.mapToScene(QPointF(0, 0))
    x_mark = p0.x() + (onset["time"] - vp.t0) / vp.span * w0.width()
    arr, img = grab(view)
    lane = (int((x_mark - 6) * dpr), int((p0.y() - 56) * dpr), int(12 * dpr), int(56 * dpr))
    check("the onset mark is drawn as a thick red line in the doctor lane", colour_count(arr, lane, "#d0364a", 60) > 20)
    plot = (int((x_mark - 3) * dpr), int((p0.y() + 20) * dpr), int(6 * dpr), int((w0.height() - 40) * dpr))
    check("and as a vertical line through the waveform", colour_count(arr, plot, "#d0364a", 70) > 100)
    img.save(str(OUT / "doctor9_2_list_to_wave.png"))

    # D. waveform -> list: a click on another mark selects its row
    other = next(r for r in lines if r["category"] == "end")
    be.vm.jump_to(other["time"], span=120.0)
    be.refresh()
    pump(app, 0.5)
    vp = be.vm.vp(0)
    tick = find(root, "lab_" + other["id"])
    check("the end mark has a tick in the lane", tick is not None and tick.isVisible())
    click(view, tick)
    pump(app, 0.5)
    check("clicking the tick in the lane selects the row in the list (and the inspector)", labels.doctorLineIndex >= 0 and labels.doctorLines[labels.doctorLineIndex]["id"] == other["id"])
    check("the selected list row is the visible one", find(root, "line_" + other["id"]) is not None)

    # E. next / previous mark, only the current view, categories, search
    start_idx = labels.doctorLineIndex
    click(view, find(root, "prevLine"))
    pump(app, 0.5)
    check("◀ goes to the previous mark and follows it with the view", labels.doctorLineIndex == start_idx - 1 and abs((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 - labels.doctorLines[start_idx - 1]["time"]) < 1.0)
    click(view, find(root, "onlyView"))
    pump(app, 0.5)
    inview = len(labels.doctorLines)
    check("'only the current view' shortens the list", labels.doctorOnlyView and 1 <= inview < len(lines), f"{inview} of {len(lines)}")
    click(view, find(root, "onlyView"))
    pump(app, 0.3)
    click(view, find(root, "catMenuButton"))  # (the categories of the list are in a menu)
    pump(app, 0.4)
    cat_end = find(view.contentItem(), "cat_end")  # (the menu is in the window's overlay, not under the page)
    click(view, cat_end)
    pump(app, 0.5)
    check("unticking a category hides those marks in the list (the waveform keeps every seizure end)", not any(r["category"] == "end" for r in labels.doctorLines) and any(l.category == "end" for l in be.vm.labels))
    click(view, find(view.contentItem(), "cat_end"))  # (the delegates were rebuilt by the change: look the item up again)
    pump(app, 0.3)
    check("and ticking it again brings them back", any(r["category"] == "end" for r in labels.doctorLines))
    from PyQt6.QtCore import QObject
    root.findChild(QObject, "catMenu").close()
    pump(app, 0.2)
    search = find(root, "lineSearch")
    search.setProperty("text", "sezure")
    labels.setDoctorSearch("sezure")
    pump(app, 0.3)
    check("search by text", all("sezure" in r["text"].lower() for r in labels.doctorLines) and labels.doctorLines)
    labels.setDoctorSearch("")
    arr, img = grab(view)
    img.save(str(OUT / "doctor9_3_doctor_tab.png"))

    # F. the onset candidate is judgeable from here, an interictal mark is not
    judge = find(root, "judgeTab")
    click(view, judge)
    pump(app, 0.4)
    labels.select(onset["id"])
    pump(app, 0.3)
    check("an onset mark is also a candidate that can be judged", labels.selected["judgeable"] is True and labels.selected["id"] == onset["id"])

    # G. another type: sEEG-file scalp record with many marks
    pages.setProperty("currentIndex", 0)
    pump(app, 0.5)
    projects.openRecord("DT0306AQ")
    pump(app, 2.5)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    click(view, find(root, "doctorTab"))
    pump(app, 0.5)
    cats2 = {c["id"]: c["count"] for c in labels.doctorCategories if c["count"]}
    check("the sEEG-file record has its own marks (including interictal discharges / starts / onset words)", cats2.get("onset", 0) >= 3 and len(labels.doctorLines) >= 10, f"{cats2}")
    check("system lines are counted but hidden by default", any(c["id"] == "device" and c["count"] > 0 and not c["shown"] for c in labels.doctorCategories))
    be.vm.jump_to(labels.doctorLines[0]["time"], span=3600.0)
    be.refresh()
    pump(app, 0.8)
    arr, img = grab(view)
    img.save(str(OUT / "doctor9_4_seeg_scalp.png"))
    check("opening another record keeps the viewer working (waveform drawn)", int((arr[200:900, 100:1200] < 200).any(axis=2).sum()) > 5000)

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
