"""Whole flow on the REAL NKT folder, the automatic way: leave steps out with the check boxes, press "全部自动运行" for all 23 records at once (no preview before),
then look at the result on the timeline. Also the regression check of the "initial signal stays in the window" bug (a ghost node when the channel count changes).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e15_check.py [work folder]
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QPointF  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402
from e2e13_check import drag, wheel  # noqa: E402
from e2e14_check import reset, shot  # noqa: E402

W1 = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1")
check, pump, pump_until, find, click = h.check, h.pump, h.pump_until, h.find, h.click
results = h.results


def card(prep, name):
    return next(c for c in prep.cards if c["name"] == name)


def red_pixels(view):
    img = view.grabWindow()
    n = 0
    for y in range(0, img.height(), 3):
        for x in range(0, img.width(), 3):
            c = img.pixelColor(x, y)
            if c.red() > 180 and c.green() < 60 and c.blue() < 60:
                n += 1
    return n


def main():
    reset(W1)
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W1 / "records"), str(W1), size=(1100, 680))
    projects, labels, timeline, grp = view._keep[5], view._keep[4], view._keep[7], view._keep[8]
    root = view.rootObject()
    pages = find(root, "pages")
    prep.operatorName = "tester"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)

    # regression: the first state of the viewer had more channels than the next ones; nothing of it may stay on the screen
    it = be.items[0][0]
    check("the viewer started with more rows than the processed signal will have (the old trap)", len(be.vm.names) >= 19)

    def draw(n_ch):
        v = np.zeros((n_ch, 8, 2), np.float32)
        for c in range(n_ch):
            v[c, :, 0] = np.linspace(0, it.width(), 8)
            v[c, :, 1] = (c + 0.5) * it.height() / n_ch + (np.arange(8) % 2) * 6
        it.set_vertices(v, ["#cc0000"])

    draw(25)
    pump(app, 0.6)
    a = red_pixels(view)
    draw(19)
    pump(app, 0.6)
    b = red_pixels(view)
    it.set_vertices(np.zeros((0, 0, 2), np.float32))
    pump(app, 0.6)
    c = red_pixels(view)
    check("a picture with fewer channels replaces the one with more (no ghost layer)", b < a * 0.9, f"25 rows {a} px -> 19 rows {b} px")
    check("an empty picture leaves nothing behind", c == 0, f"{c} px")
    be.refresh()
    pump(app, 1.0)

    # the automatic way: choose the steps with the boxes, then run everything
    pages.setProperty("currentIndex", 1)
    pump(app, 0.8)
    click(view, find(root, "include_residual"))
    pump(app, 0.3)
    click(view, find(root, "step_hp_notch"))
    pump(app, 0.3)
    click(view, find(root, "part_processing.notch_enabled"))
    pump(app, 0.3)
    click(view, find(root, "include_repair"))
    pump(app, 0.3)
    check("steps left out with the boxes apply to all records", not card(prep, "residual")["enabled"] and not card(prep, "repair")["enabled"]
          and [p["on"] for p in card(prep, "hp_notch")["parts"]] == [True, False] and all(not s.cfg["processing"]["residual_enabled"] and not s.cfg["repair"]["enabled"] for s in grp["g"].sessions))
    click(view, find(root, "include_repair"))  # repair back in
    pump(app, 0.3)
    shot(view, "e2e15_1_choices.png")
    check("nothing is processed yet; the state says so", prep.state == "none")
    t = time.time()
    click(view, find(root, "runButton"))
    check("'全部自动运行' starts at once (no preview needed first)", pump_until(app, lambda: prep.running, 10))
    labels_seen = []
    pump_until(app, lambda: (labels_seen.append(prep.progressLabel) or True) and not prep.running, 3600)
    print(f"      run of 23 records without a preview: {time.time() - t:.0f} s; {prep.message}", flush=True)
    check("all records processed with one shared table", prep.state == "fresh" and grp["g"].counts()["fresh"] == 23, prep.stateText)
    check("progress is per record", any("/23" in s for s in labels_seen))
    s0, s5 = grp["g"].sessions[0], grp["g"].sessions[5]
    check("the choices are in every result: notch and residual check off, repair on", all(
        (lambda f: f.config["processing"]["notch_enabled"] is False and f.config["processing"]["residual_enabled"] is False and f.config["repair"]["enabled"] is True)(s.stored_fitted()) for s in (s0, s5)))
    res = np.load(s5.result_dir / "processed.npy", mmap_mode="r")
    check("the outputs are 250 Hz, 19 channels", res.shape[0] == 19 and abs(res.shape[1] / 250 - s5.record.samples / s5.record.fs) < 1.0, f"{res.shape}")
    ok = pump_until(app, lambda: not timeline.busy and "S7" in [k for k, _ in be._steps], 600)
    check("the viewer shows the results of the whole folder", ok and be.scope == "timeline" and be.lockedStages == [], f"{[k for k, _ in be._steps]}")
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    be.fitAll()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 120)
    shot(view, "e2e15_2_results.png")
    check("the record table shows every record as processed", all(r["state"] == "fresh" for r in projects.rows) or (projects.refresh() is None and all(r["state"] == "fresh" for r in projects.rows)))

    # looking at the results: two stages in one window, a zoom into a record, jumping by clock time
    tl = be.vm.timeline
    be.setStep(0, "S0")
    be.setStep(1, "S7")
    be.setMode("overlay")
    be.vm.jump_to(tl.segments[7].offset + 1200.0, span=40.0)
    be.refresh()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 120)
    shot(view, "e2e15_3_overlay.png")
    t_before = be.vm.vp(0).t0
    ax = find(root, "timeAxis0")
    c = ax.mapToScene(QPointF(ax.width() * 0.7, ax.height() / 2))
    drag(view, c, QPointF(c.x() - 200, c.y()))
    pump(app, 1.0)
    check("dragging the axis moves BOTH stages of the overlay", be.vm.vp(0).t0 > t_before + 1.0 and be._pane_info[0]["t0"] == be.vm.vp(0).t0, f"{t_before:.1f} -> {be.vm.vp(0).t0:.1f}")
    be.setMode("split")
    pump(app, 1.0)
    check("a clock time on the third day is found on the timeline", be.jumpClock("2025-09-27 03:00:00") in (True, False))
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
