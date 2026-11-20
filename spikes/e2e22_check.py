"""P18 on the person's test project, through the window: decisions that point at nothing are cleaned when the labels are opened (the records page then says
what is really there); S8 on the preprocessing page (model, input signal, after-run switch, run now) in step with the judging page; a scan of every record on
the final signal S7, then back to the raw input (the default) so that what the person sees is as before.

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e22_check.py [work folder]
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402

W = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/test")
check, pump, pump_until, find, click = h.check, h.pump, h.pump_until, h.find, h.click
results = h.results
OUT = ROOT / "out"
OP = "e2e-check"


def main():
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W / "records"), str(W), size=(1100, 680))
    keep = view._keep
    labels, projects, timeline = keep[4], keep[5], keep[7]
    root = view.rootObject()
    pages = find(root, "pages")
    for o in (prep, be, labels):
        o.operatorName = OP
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)
    pump(app, 0.5)

    # ---------------------------------------------------------------- what the records page says about the labels
    projects.refresh()
    pump(app, 0.3)
    rows = {r["id"]: r for r in projects.rows}
    orphan_free = all(not json.loads((W / rid / "labels" / "labels.json").read_text(encoding="utf-8"))["decisions"] or
                      json.loads((W / rid / "labels" / "labels.json").read_text(encoding="utf-8"))["finals"] for rid in rows if (W / rid / "labels" / "labels.json").exists())
    check("no decision is left that points at nothing (cleaned when the labels are opened, and written to the audit log)", orphan_free)
    jc = rows.get("DA0422JC")
    check("the records page says what is there: no person's segment anywhere -> no '有判读'", all("有判读" not in r["labelText"] for r in rows.values())
          and (jc is None or jc["labelText"] in ("—", "有未完成的人工段")), f"JC: {jc and jc['labelText']}; {sorted({r['labelText'] for r in rows.values()})}")
    rep = [json.loads(l) for l in (W / "DA0422JC" / "labels" / "audit.jsonl").read_text(encoding="utf-8").splitlines() if '"repair"' in l]
    check("(the clean-up of DA0422JC is in its audit log)", bool(rep), rep[-1]["summary"] if rep else "")

    # ---------------------------------------------------------------- S8
    pages.setProperty("currentIndex", 1)
    pump(app, 0.5)
    d0 = prep.detect_settings()
    check("S8 is on the preprocessing page with its default: EventNet on the raw signal", find(root, "s8Card").isVisible() and d0["detector"] == "EventNet" and d0["source"] == "raw"
          and labels.source == "raw" and labels.detector == "EventNet", f"{d0}")
    prep.setDetectOption("source", "final")
    pump(app, 0.3)
    check("choosing the final signal S7 there is what the judging page uses", labels.source == "final" and find(root, "sourceBox").property("currentIndex") == 1)
    view.grabWindow().save(str(OUT / "e2e22_1_s8.png"))
    t = time.time()
    click(view, find(root, "scanNowButton"))
    pump_until(app, lambda: labels.scanning, 10)
    pump_until(app, lambda: not labels.scanning, 1800)
    secs = time.time() - t
    n = len(be.vm.timeline.segments)
    check("'运行 S8' scans every record on S7", labels.scannedRecords == n and "最终信号 S7" in labels.scanInfo and "失败" not in labels.message, f"{secs:.0f} s; {labels.scanInfo}")
    final_events = len(labels.store.model_candidates)
    # back to the default input (cached): what the person sees is as before
    labels.setSource("raw")
    pump(app, 0.3)
    check("the judging page's choice goes back to S8 on the preprocessing page", prep.detect_settings()["source"] == "raw" and find(root, "s8Source").property("currentIndex") == 0)
    t = time.time()
    labels.startScan("all")
    pump_until(app, lambda: labels.scanning, 10)
    pump_until(app, lambda: not labels.scanning, 1800)
    check("(and the raw-input scan is back, from the cache)", labels.scannedRecords == n and "原始" in labels.scanInfo, f"{time.time() - t:.0f} s; S7 {final_events} events, raw {len(labels.store.model_candidates)} events")
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
