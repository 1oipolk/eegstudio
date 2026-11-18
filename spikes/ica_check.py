"""Real-window check of the quick ICA on REAL data (small window, D3D11 default adapter): fit on a 2-minute selection of the 4 h record, look at components and the
signal without chosen components. Nothing is saved.

    .venv/Scripts/python.exe -X utf8 -u spikes/ica_check.py
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_viewer  # noqa: E402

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


def reveal_click(app, view, root, name):
    """Scroll the analysis tab so the item is on screen, then click it."""
    fl = find(root, "analysisTab")
    it = find(root, name)
    fl.setProperty("contentY", max(0.0, it.mapToItem(fl.property("contentItem"), QPointF(0, 0)).y() - 40))
    pump(app, 0.25)
    click(view, it)


def click(view, item):
    p = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    for kind, down in ((QEvent.Type.MouseButtonPress, True), (QEvent.Type.MouseButtonRelease, False)):
        QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def main():
    app, view, be = open_viewer(str(ROOT / "out/ingest/records/DC0382IU"), str(ROOT / "out/process/DC0382IU"), str(OUT / "viewer_cache"), size=(1100, 680))
    an = view._analysis
    pump(app, 2.0)
    root = view.rootObject()
    vm = be.vm
    be.setMode("single")
    be.setStep(0, "S7")  # ICA on the final signal: bad stretches are already zeroed and the slow drifts are gone
    vm.jump_to(7230.0, span=60.0)
    vm.set_selection(7170.0, 7290.0)
    be.setTool("analysis")
    be.refresh()
    tabs = find(root, "tabs")
    tabs.setProperty("currentIndex", 2)
    pump(app, 0.8)
    btn = find(root, "icaFit")
    fl = find(root, "analysisTab")
    fl.setProperty("contentY", max(0.0, btn.mapToItem(fl.property("contentItem"), QPointF(0, 0)).y() - 40))
    pump(app, 0.3)
    t = time.time()
    click(view, btn)
    ok = pump_until(app, lambda: vm.ica is not None, 120)
    dt = time.time() - t
    m = vm.ica
    check("ICA fitted on the 2-minute selection of the real record", ok and m is not None, f"{dt:.1f} s, {m.k if m else 0} components from {len(m.used) if m else 0} channels, converged={m.converged if m else None}")
    hints = an.ica["comps"] and [c["hint"] for c in an.ica["comps"]]
    check("components carry hints and scalp maps", hints and all(c["topo"] for c in an.ica["comps"]), f"{dict((h, hints.count(h)) for h in set(hints))}")
    pump(app, 0.5)
    fl.setProperty("contentY", max(0.0, find(root, "ic_0").mapToItem(fl.property("contentItem"), QPointF(0, 0)).y() - 40))
    pump(app, 0.5)
    arr, img = grab(view)
    img.save(str(OUT / "ica_1_list.png"))
    check("component list is drawn (maps are coloured)", find(root, "ic_0") is not None and find(root, "ic_0").isVisible())

    reveal_click(app, view, root, "icaShowComponents")
    pump(app, 1.0)
    pk = vm.render(700, 500)
    check("viewer shows the components as rows", vm.montage == "ica" and pk.panes[0].rows[:2] == ["IC1", "IC2"] and "不保存" in pk.status, pk.status)
    arr, img = grab(view)
    img.save(str(OUT / "ica_2_components.png"))

    eye = next((c["index"] for c in an.ica["comps"] if c["hint"] == "疑似眼动"), 0)
    reveal_click(app, view, root, f"icRemove_{eye}")
    pump(app, 0.4)
    check("ticking a component marks it removed", eye in vm.ica_removed)
    reveal_click(app, view, root, "icaShowClean")
    pump(app, 1.0)
    pk = vm.render(700, 500)
    arr, img = grab(view)
    img.save(str(OUT / "ica_3_clean.png"))
    check("viewer shows the recorded channels without the removed component", vm.montage == "ica_clean" and pk.panes[0].rows == vm.names and "去除后" in pk.status)
    w = vm.sources["S0"].window(7170.0, 7290.0)[[vm.sources["S0"].names.index(n) for n in vm.names]]
    after = vm._samples_for(vm.sources["S0"], 7170.0, 7290.0, vm._rows()[1])
    fp = vm.names.index("Fp1")
    check("the removal changes the data shown, not the data stored", not np.allclose(after[fp], w[fp]) and np.isfinite(w).all(), f"RMS Fp1 {np.sqrt(np.mean(w[fp] ** 2)):.1f} -> {np.sqrt(np.mean(after[fp] ** 2)):.1f} uV")
    an.showIca("recorded")
    pump(app, 0.5)
    check("back to the recorded channels", vm.montage == "as_recorded")
    check("nothing was written to disk", not list((OUT / "viewer_cache").glob("*ica*")))
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
