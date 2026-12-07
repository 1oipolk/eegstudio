"""A SHORT check in a small REAL window (900x560, Direct3D 11 on the system's default graphics adapter: no adapter index is forced, no OpenGL, one window, it closes
itself): the sEEG viewer panned smoothly (about 60 drag events a second, one view length per second) on real records, for a few views; counts the frames the window
presented (``frameSwapped``) and the frames that said "computing", and saves a picture of each view (grabbed from the real renderer, so the waveforms are in it).

    .venv/Scripts/python.exe -X utf8 tools/seeg_realwin_check.py <work folder> <record id> [--out <folder>]

Use the work folder of ``tools/seeg_perf.py`` (``<records_seeg>/../perf_scratch/work``: hard links of the records, its caches). Only with the person's consent: it opens
a window on their screen. (Not part of the test suite.)
"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.pop("QT_D3D_ADAPTER_INDEX", None)  # (the system's default adapter: never forced)
os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QTimer  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402

from eegstudio.ui import gpu as gpu_mod  # noqa: E402
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import build_app, make_app_view  # noqa: E402

LIMIT_S = 120.0  # the window closes after this whatever happens


def main(argv):
    work, rid = Path(argv[0]), argv[1]
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "out" / "realwin"
    out.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication(sys.argv)
    t_start = time.time()
    QTimer.singleShot(int(LIMIT_S * 1000), app.quit)
    parts = build_app(str(work / "records"), str(work), "realwin-check", branch="seeg")
    view = make_app_view(parts, (900, 560), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.setTitle("EEGStudio 检查（自动关闭）")
    swaps: list[float] = []
    view.frameSwapped.connect(lambda: swaps.append(time.perf_counter()))
    view.show()
    sh, be, tl = parts["shell"], parts["backend"], parts["timeline"]

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.002)

    def settle(limit=60.0):
        end = time.time() + limit
        while time.time() < end:
            app.processEvents()
            if not be._scheduled and not be.busy() and not tl.busy:
                break
            time.sleep(0.005)
        pump(0.3)

    pump(1.0)
    sh.openRecording(rid)
    settle()
    root = view.rootObject()
    pages = next(c for c in _walk(root) if c.objectName() == "pages")
    pages.setProperty("currentIndex", 2)  # ③ 检查（波形）
    settle()
    seg = be.vm.timeline.segment(rid) or be.vm.timeline.segments[0]
    mid = seg.offset + seg.duration / 2
    results = []

    def scenario(name, stage, span, filt="无", seconds=2.5):
        be.setFilterPreset(filt)
        be.setStep(0, stage)
        be.vm.jump_to(mid - 120.0, span)
        be.refresh()
        settle()
        w = be._size()[0]
        frames0, waiting, events = len(swaps), 0, 0
        ms: list[float] = []
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < seconds:
            tick = time.perf_counter()
            be.drag(0, -w / 60.0, float(w))  # (one view length per second)
            events += 1
            app.processEvents()
            ms.append(be.perf.get("total", 0.0))
            waiting += "正在计算" in (be.panes[0].get("notice") or "")
            rest = 1 / 60 - (time.perf_counter() - tick)
            if rest > 0:
                pump(rest)
        dt = time.perf_counter() - t0
        got = swaps[frames0:]
        gaps = [b - a for a, b in zip(got, got[1:])]
        settle()
        pic = out / f"{name}.png"
        view.grabWindow().save(str(pic))
        r = dict(name=name, stage=stage, span=span, filter=filt, events=events, presented=len(got), fps=round(len(got) / dt, 1),
                 frame_ms_median=round(statistics.median(gaps) * 1000, 1) if gaps else None, frame_ms_max=round(max(gaps) * 1000, 1) if gaps else None,
                 python_ms_median=round(statistics.median(ms), 1) if ms else None, computing_frames=waiting, picture=str(pic))
        results.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)

    scenario("raw_60s", "S0", 60.0)
    scenario("raw_300s", "S0", 300.0)
    scenario("final_300s", "S5", 300.0)
    scenario("final_60s", "S5", 60.0)
    scenario("raw_60s_filter", "S0", 60.0, "0.5–40 Hz")
    be.setFilterPreset("无")
    (out / "realwin.json").write_text(json.dumps(dict(record=rid, seconds=round(time.time() - t_start, 1), results=results), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done in {time.time() - t_start:.0f} s; pictures in {out}", flush=True)
    view.close()
    sys.stdout.flush()
    os._exit(0)


def _walk(item):
    yield item
    for c in item.childItems():
        yield from _walk(c)


if __name__ == "__main__":
    main(sys.argv[1:])
