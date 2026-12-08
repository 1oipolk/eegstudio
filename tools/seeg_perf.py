"""How fast the sEEG branch answers, measured on REAL records through the application's window (offscreen platform + software scene graph: no window appears).

    .venv/Scripts/python.exe -X utf8 tools/seeg_perf.py <records_seeg folder> <record id> [--eeg <the EEG branch's records folder>] [--aids <folder of <id>/ aids>]
                                                       [--out <json>] [--fresh] [--only viewer,switch,prep] [--branch eeg]

Every record of the patient of ``<record id>`` is hard-linked into ``<records_seeg>/../perf_scratch`` (read only on the records; the work folder there is the tool's own and is kept
between runs, so a second run measures with the viewer's caches built; ``--fresh`` starts it again). ``--eeg``: the EEG branch's records of the same ids are linked too (switching
branches, the aligned view). ``--aids``: aids computed before (``<aids>/<id>/`` = a quality folder) are linked instead of computed.

What is measured (milliseconds, median / 90th percentile / max over the events of a scenario):
* viewer: for stages × spans, panning (a drag of a tenth of the width), zooming in and out (Ctrl+wheel), scrolling the rows (wheel): from the event to the window being idle
  again (every frame drawn, every computation the frame asked for done), and the frame's own parts (``ViewerBackend.perf``: view model / drawing / QML);
* switch: opening another record, EEG -> sEEG -> EEG, the aligned view on and off, a working preview;
* prep: switching the focus contact (to its pictures), ticking a contact, choosing a step card, dragging the detail picture, drawing the overview.
The result is one JSON file (default ``out/perf/seeg_perf.json``) and a table on stdout; ``seeg_perf.py --compare <before.json> <after.json>`` prints the two runs side by
side (markdown). (Not part of the test suite: it needs the data.)
"""
import json
import os
import shutil
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import seeg_ui_check as u  # noqa: E402  (sets the offscreen platform and the paths)
from PyQt6.QtGui import QGuiApplication  # noqa: E402

ROWS: list[dict] = []


def link_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_dir():
            link_tree(f, dst / f.name)
        elif f.is_file() and not (dst / f.name).exists():
            try:
                os.link(f, dst / f.name)  # (no copy of the signal: a hard link on the same volume)
            except OSError:
                shutil.copy2(f, dst / f.name)


def stats(xs):
    xs = sorted(xs)
    if not xs:
        return dict(n=0)
    p90 = xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]
    return dict(n=len(xs), median=round(statistics.median(xs), 1), p90=round(p90, 1), max=round(xs[-1], 1))


def record(group, name, times, extra=None):
    row = dict(group=group, name=name, **stats(times), **(extra or {}))
    ROWS.append(row)
    more = "  " + " ".join(f"{k}={v}" for k, v in (extra or {}).items()) if extra else ""
    print(f"  {group:7s} {name:44s} n={row['n']:3d} median={row.get('median', '-'):>8} p90={row.get('p90', '-'):>8} max={row.get('max', '-'):>8}{more}", flush=True)


def main(argv):
    from eegstudio.seeg.record import SeegRecord, list_records
    from eegstudio.seeg.session import SeegSession
    recs_dir, rid = Path(argv[0]), argv[1]
    eeg_dir = Path(argv[argv.index("--eeg") + 1]) if "--eeg" in argv else None
    aids = Path(argv[argv.index("--aids") + 1]) if "--aids" in argv else None
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else Path(__file__).resolve().parents[1] / "out" / "perf" / "seeg_perf.json"
    only = set(argv[argv.index("--only") + 1].split(",")) if "--only" in argv else {"viewer", "switch", "prep"}
    branch = argv[argv.index("--branch") + 1] if "--branch" in argv else "seeg"  # eeg: the viewer scenarios on the EEG branch of the same recordings (needs --eeg)
    pk = SeegRecord(recs_dir / rid).meta.get("patient_key", "")
    same = [d for d in list_records(recs_dir) if SeegRecord(d).meta.get("patient_key", "") == pk]
    scratch = recs_dir.parent / "perf_scratch"
    if "--fresh" in argv and scratch.exists():
        shutil.rmtree(scratch, ignore_errors=True)
    work = scratch / "work"
    for d in same:
        link_tree(d, work / "records_seeg" / d.name)
        if eeg_dir is not None and (eeg_dir / d.name / "done.json").exists():
            link_tree(eeg_dir / d.name, work / "records" / d.name)
    (work / "records").mkdir(parents=True, exist_ok=True)
    if aids is not None:
        for d in same:
            a = aids / d.name / "quality"
            a = a if a.exists() else aids / d.name
            if (a / "done.json").exists():
                s = SeegSession(SeegRecord(work / "records_seeg" / d.name), work / "seeg" / d.name)
                if s.quality_state() == "fresh":
                    continue
                link_tree(a, s.quality_dir)
                q = s.quality_dir / "quality.json"
                info = json.loads(q.read_text(encoding="utf-8"))
                q.unlink()  # (a copy with this work folder's key, not the linked file)
                q.write_text(json.dumps(dict(info, key=s.quality_key()), ensure_ascii=False), encoding="utf-8")
    sizes = {d.name: SeegRecord(d) for d in same}
    print(f"{len(same)} records of the patient: " + ", ".join(f"{k} ({r.samples / r.fs / 3600:.2f} h, {len(r.names)} ch)" for k, r in sizes.items()), flush=True)

    app = QGuiApplication(sys.argv)
    t = time.perf_counter()
    parts = u.build_app(str(work / "records"), str(work), operator="perf", branch="seeg")
    from eegstudio.ui import gpu as gpu_mod
    view = u.make_app_view(parts, (1500, 900), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.show()
    ui = u.Ui(app, view, parts)
    sh, be, tl, seeg, sp = parts["shell"], parts["backend"], parts["timeline"], parts["seeg"], parts["seeg_prep"]

    def idle():
        busy = be.busy() if hasattr(be, "busy") else (be._pool.activeThreadCount() > 0 or bool(be._pending))  # (the views' work: computations and pieces)
        return (not be._scheduled and not busy and not tl.busy and not seeg.tfBusy
                and not getattr(sp, "previewing", False) and not getattr(sp, "running", False))

    def stages_done():
        pool = getattr(getattr(sh, "binding", None), "_stage_pool", None)
        return pool is None or pool.activeThreadCount() == 0

    def settle(limit=600.0):
        t0 = time.perf_counter()
        app.processEvents()
        while time.perf_counter() - t0 < limit:
            app.processEvents()
            if idle():
                app.processEvents()
                if idle():
                    break
            time.sleep(0.001)
        return (time.perf_counter() - t0) * 1000

    settle()
    print(f"window built and idle after {time.perf_counter() - t:.1f} s", flush=True)
    t = time.perf_counter()
    sh.openRecording(rid)
    settle()
    record("switch", f"open {rid} (first time in this run)", [(time.perf_counter() - t) * 1000])
    if branch == "eeg":
        sh.setBranch("eeg")
        settle()
        only &= {"viewer"}

    # ------------------------------------------------------------------ viewer
    if "viewer" in only:
        ui.click("pageView")
        settle()
        t0 = time.perf_counter()
        while not stages_done() and time.perf_counter() - t0 < 1800:  # (the final step's whole-record envelope, made in the background: not an interaction)
            app.processEvents()
            time.sleep(0.05)
        record("switch", "final step's background envelope (all records)", [(time.perf_counter() - t0) * 1000])
        settle()
        w = be._size()[0]
        stages = [s["key"] for s in be.steps if s["key"] not in be._locked]
        print(f"viewer: {len(be.vm.names)} rows, plot {be._size()}, stages {stages}, locked {be._locked}", flush=True)
        seg = next((sg for sg in be.vm.timeline.segments if getattr(sg, "rid", getattr(sg, "id", None)) == rid), be.vm.timeline.segments[0])
        mid = seg.offset + (seg.end - seg.offset) / 2

        def until_complete(t0):
            """ms from ``t0`` until the pane no longer says it is computing (the whole view is there; -1: it never said so)."""
            app.processEvents()
            if "正在计算" not in (be.panes[0].get("notice") or ""):
                return -1.0
            while "正在计算" in (be.panes[0].get("notice") or "") and time.perf_counter() - t0 < 600:
                app.processEvents()
                time.sleep(0.002)
            return round((time.perf_counter() - t0) * 1000, 1)

        def frames(action, n):
            """Per event: the time to idle (every frame drawn, every piece the frames asked for made, also those ahead of the view), the frame's own parts, and
            whether the first frame after the event said it was computing (part of the view not there yet: what the person would see as blank)."""
            ts, parts_, waiting = [], dict(render=[], draw=[], qml=[], total=[]), 0
            for i in range(n):
                before = be.refreshes
                t0 = time.perf_counter()
                action(i)
                app.processEvents()  # (the frame of this event)
                first = dict(be.perf)
                waiting += "正在计算" in ((be.panes[0].get("notice") or "") if be.panes else "")
                settle()
                ts.append((time.perf_counter() - t0) * 1000)  # (from the event to idle)
                if be.refreshes > before:
                    for k in parts_:
                        parts_[k].append(first.get(k, 0.0))
            ex = {f"{k}_med": round(statistics.median(v), 1) for k, v in parts_.items() if v}
            ex["rows"] = be.perf.get("rows")
            ex["computing"] = f"{waiting}/{n}"
            return ts, ex

        for key in stages:
            spans = [10.0, 60.0, 300.0] + ([1800.0, None] if key in ("S0", "S5", "S6") or (branch == "eeg" and key in (stages[0], stages[-1])) else [])
            be.setStep(0, key)
            settle()
            for span in spans:
                whole = span is None
                t0 = time.perf_counter()
                if whole:
                    be.fitAll()
                else:
                    be.vm.jump_to(mid, span)
                    be.refresh()
                shown = until_complete(t0)
                settle()
                first = (time.perf_counter() - t0) * 1000
                label = "whole timeline" if whole else f"{span:g} s"
                record("viewer", f"{key} {label}: first frame", [first], dict(computing_ms=shown, notice=(be.panes[0].get("notice") or "")[:40]))
                ts, ex = frames(lambda i: be.drag(0, -w / 10.0, float(w)), 12)
                record("viewer", f"{key} {label}: pan", ts, ex)
                ts, ex = frames(lambda i: be.wheel(0, 120.0 if i % 2 else -120.0, 0.0, 0.0, 0.0, True, False, False, 0.5), 6)
                record("viewer", f"{key} {label}: zoom", ts, ex)
                ts, ex = frames(lambda i: be.wheel(0, -120.0 if i < 4 else 120.0, 0.0, 0.0, 0.0, False, False, False, 0.5), 8)
                record("viewer", f"{key} {label}: scroll rows", ts, ex)
        be.setStep(0, "S0")
        be.vm.jump_to(mid, 60.0)
        be.refresh()
        settle()
        for label in ("0.5–40 Hz", "1–70 Hz"):
            t0 = time.perf_counter()
            be.setFilterPreset(label)
            shown = until_complete(t0)
            settle()
            first = (time.perf_counter() - t0) * 1000
            record("viewer", f"S0 60 s display filter {label}: first frame", [first], dict(computing_ms=shown))
            ts, ex = frames(lambda i: be.drag(0, -w / 10.0, float(w)), 12)
            record("viewer", f"S0 60 s display filter {label}: pan", ts, ex)
        be.setFilterPreset("无")
        settle()
        t0 = time.perf_counter()
        view.resize(1400, 860)
        settle()
        view.resize(1500, 900)
        settle()
        record("viewer", "window resized twice", [(time.perf_counter() - t0) * 1000], dict(refreshes=be.refreshes))

    # ------------------------------------------------------------------ switching
    if "switch" in only:
        others = [d.name for d in same if d.name != rid]
        if others:
            ts = []
            for o in others[:2] + [rid]:
                t0 = time.perf_counter()
                sh.openRecording(o)
                settle()
                ts.append((time.perf_counter() - t0) * 1000)
            record("switch", "open another record of the patient", ts)
        pairable = next((r for r in sh.recordings if r["id"] == rid and r.get("pairable")), None)
        if any(r["hasEeg"] for r in sh.recordings):
            ts_e, ts_s = [], []
            for _ in range(2):
                t0 = time.perf_counter()
                sh.setBranch("eeg")
                settle()
                ts_e.append((time.perf_counter() - t0) * 1000)
                t0 = time.perf_counter()
                sh.setBranch("seeg")
                settle()
                ts_s.append((time.perf_counter() - t0) * 1000)
            record("switch", "sEEG -> EEG", ts_e)
            record("switch", "EEG -> sEEG", ts_s)
        if pairable is not None:
            ui.click("pageView")
            settle()
            ts_on, ts_off = [], []
            for _ in range(2):
                t0 = time.perf_counter()
                sh.setAligned(True)
                settle()
                ts_on.append((time.perf_counter() - t0) * 1000)
                t0 = time.perf_counter()
                sh.setAligned(False)
                settle()
                ts_off.append((time.perf_counter() - t0) * 1000)
            record("switch", "aligned view on", ts_on)
            record("switch", "aligned view off", ts_off)
        ui.click("pagePrep")
        settle()
        cards = [c["name"] for c in sp.cards]
        prev = next((c for c in cards if c in ("s_lowpass", "s_highpass")), cards[min(3, len(cards) - 1)])
        ts = []
        for _ in range(2):
            t0 = time.perf_counter()
            sp.preview(prev)
            settle()
            ts.append((time.perf_counter() - t0) * 1000)
        record("switch", f"working preview of {prev}", ts)

    # ------------------------------------------------------------------ the step page
    if "prep" in only:
        ui.click("pagePrep")
        settle()
        seeg.ensureFocus()
        settle()
        ts = []
        for _ in range(6):
            t0 = time.perf_counter()
            seeg.stepFocus(1)
            settle()
            ts.append((time.perf_counter() - t0) * 1000)
        record("prep", "focus: next contact (to its pictures)", ts)
        sync = []
        for _ in range(6):
            t0 = time.perf_counter()
            seeg.stepFocus(1)
            sync.append((time.perf_counter() - t0) * 1000)
            settle()
        record("prep", "focus: next contact (the call itself)", sync)
        names = [c["name"] for c in seeg.contacts[:4]]
        ts = []
        for n in names + names:
            t0 = time.perf_counter()
            seeg.toggleSelect(n)
            settle()
            ts.append((time.perf_counter() - t0) * 1000)
        record("prep", "tick a contact and untick it", ts)
        ts = []
        for c in [c["name"] for c in sp.cards]:
            t0 = time.perf_counter()
            sp.select(c)
            settle()
            ts.append((time.perf_counter() - t0) * 1000)
        record("prep", "choose a step card", ts)
        t0 = time.perf_counter()
        for i in range(10):
            seeg.setDetailCentre(0.3 + 0.02 * i)
            app.processEvents()
        calls = (time.perf_counter() - t0) * 1000
        settle()
        record("prep", "drag the detail picture (10 moves, to idle)", [(time.perf_counter() - t0) * 1000], dict(calls_ms=round(calls, 1)))
        if hasattr(seeg, "_put_overview"):
            ts = []
            for _ in range(3):
                t0 = time.perf_counter()
                seeg._put_overview()
                ts.append((time.perf_counter() - t0) * 1000)
                settle()
            record("prep", "draw the overview (GUI thread)", ts)
        if hasattr(seeg, "_put_timeline"):  # (2026-12-08: step ①'s picture of one contact / one shaft over every record)
            names = [c["name"] for c in seeg.contacts[:12]]
            seeg.selectTimeline("contact", names[0])
            seeg._put_timeline()  # (the first: maps the spectrograms, finds the colour range)
            ts = []
            for n in names[1:]:
                t0 = time.perf_counter()
                seeg.selectTimeline("contact", n)
                seeg._put_timeline()
                ts.append((time.perf_counter() - t0) * 1000)
                settle()
            record("prep", "step 1: choose a contact, its picture over every record (GUI thread)", ts)
            sh = seeg.shafts[0] if seeg.shafts else ""
            ts = []
            for _ in range(3):
                t0 = time.perf_counter()
                seeg.selectTimeline("shaft", sh)
                seeg._put_timeline()
                ts.append((time.perf_counter() - t0) * 1000)
                settle()
            record("prep", "step 1: choose a shaft, its contacts stacked (GUI thread)", ts)
    parts["seeg"].wait_idle(60000) if hasattr(parts["seeg"], "wait_idle") else None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dict(record=rid, records={k: dict(hours=round(r.samples / r.fs / 3600, 2), channels=len(r.names)) for k, r in sizes.items()},
                                   at=time.strftime("%Y-%m-%d %H:%M"), rows=ROWS), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"written {out}", flush=True)
    view.close()
    os._exit(0)  # (the worker pools hold the interpreter otherwise)


def compare(before: str, after: str) -> None:
    """A markdown table of two runs (median ms of every scenario both have): ``seeg_perf.py --compare before.json after.json``."""
    a = {(r["group"], r["name"]): r for r in json.loads(Path(before).read_text(encoding="utf-8"))["rows"]}
    b = {(r["group"], r["name"]): r for r in json.loads(Path(after).read_text(encoding="utf-8"))["rows"]}
    print("| 场景 | 之前 中位 / p90 (ms) | 之后 中位 / p90 (ms) | 倍数 |")
    print("|---|---|---|---|")
    for k, r in a.items():
        if k in b and r.get("n") and b[k].get("n"):
            x, y = r["median"], b[k]["median"]
            ratio = f"{x / y:.0f}×" if y > 0 and x / y >= 1.5 else ("≈" if y > 0 and x / y > 0.67 else f"{x / y:.2f}×" if y > 0 else "-")
            print(f"| {k[0]} · {k[1]} | {x:g} / {r['p90']:g} | {y:g} / {b[k]['p90']:g} | {ratio} |")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--compare"]:
        compare(sys.argv[2], sys.argv[3])
    else:
        main(sys.argv[1:])
