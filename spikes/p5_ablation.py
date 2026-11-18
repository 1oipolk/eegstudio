"""P5 ablation bench on reviewed seizures of d-example P1/P3 (read-only): 10-minute segments with the event 5 minutes in.

    .venv/Scripts/python.exe -I spikes/p5_ablation.py [events_per_package]    -> out/ablation/bench.json + report.md
"""
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.compat.legacy_package import LegacyPackage  # noqa: E402
from eegstudio.ingest.channels import CORE_19  # noqa: E402
from eegstudio.pipeline import ablation as ab  # noqa: E402

D_EXAMPLE = ROOT.parent / "d-example" / "NPZ"
OUT = ROOT / "out" / "ablation"
PER_PACKAGE = int(sys.argv[1]) if len(sys.argv) > 1 else 2
PRE, TOTAL = 300.0, 600.0


def segments():
    out = []
    for pkg_name in ("P1", "P3"):
        pkg = LegacyPackage(D_EXAMPLE / pkg_name)
        picked = 0
        for ev in pkg.events:
            if ev.status != "accept" or ev.offset is None or picked >= PER_PACKAGE:
                continue
            rec, onset = pkg.to_record_time(ev.onset)
            offset = ev.offset - rec.start
            raw = rec.open()
            fs = float(raw.fs)
            a = int(max(0.0, onset - PRE) * fs)
            b = int(min(rec.duration, onset - PRE + TOTAL) * fs) if onset - PRE >= 0 else int(min(rec.duration, TOTAL) * fs)
            t0 = a / fs
            names = [n for n in CORE_19 if n in raw.names]
            if len(names) != 19:
                print(f"{pkg_name} {ev.id}: only {len(names)} of the 19 channels, skipped")
                continue
            cache = raw.read_uv(a, b, names).astype(np.float64)  # 10 min x 19 ch: small enough to keep in memory
            seg = ab.Segment(f"{pkg_name} {ev.id[:8]} @{onset:.0f}s", (lambda c: lambda s, e: c[:, s:e])(cache), cache.shape[1], fs, names,
                             [(onset - t0, min(offset - t0, (b - a) / fs))])
            out.append(seg)
            picked += 1
            print(f"segment {seg.name}: {cache.shape[1] / fs / 60:.1f} min, {fs:g} Hz, event {seg.events[0][0]:.0f}-{seg.events[0][1]:.0f} s", flush=True)
    return out


def bad_rich_segments():
    """The 10-minute window with the most masked channel-seconds of each extracted record (no event windows: these test the repair and the step order)."""
    import json

    from eegstudio.ingest.scalp_record import ScalpRecord
    out = []
    for name in ("DC0382IU", "DT0306AL"):
        rec_dir, proc_dir = ROOT / "out/ingest/records" / name, ROOT / "out/process" / name
        if not (rec_dir / "done.json").exists() or not (proc_dir / "fitted.json").exists():
            continue
        rec = ScalpRecord(rec_dir)
        masks = json.loads((proc_dir / "fitted.json").read_text(encoding="utf-8"))["masks"]
        best, best_t = -1.0, 0.0
        for t in np.arange(0, rec.duration - TOTAL, 300.0):
            sec = sum(max(0.0, min(m["end"], t + TOTAL) - max(m["start"], t)) for m in masks if m.get("status", "invalid") == "invalid")
            if sec > best:
                best, best_t = sec, float(t)
        names = [n for n in CORE_19 if n in rec.names]
        a, b = int(best_t * rec.fs), int((best_t + TOTAL) * rec.fs)
        cache = rec.read_uv(a, b, names).astype(np.float64)
        out.append(ab.Segment(f"{name} bad-rich @{best_t:.0f}s ({best:.0f} masked ch-s)", (lambda c: lambda s, e: c[:, s:e])(cache), cache.shape[1], float(rec.fs), names, []))
        print(f"segment {out[-1].name}: {cache.shape[1] / rec.fs / 60:.1f} min, {rec.fs:g} Hz", flush=True)
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    segs = segments() + bad_rich_segments()
    t = time.time()
    res = ab.run_bench(segs, progress=lambda f, label: print(f"\r{f * 100:5.1f}%  {label:<40}", end="", flush=True))
    print(f"\nbench finished in {time.time() - t:.0f} s")
    res.save(OUT / "bench.json")
    (OUT / "report.md").write_text(ab.markdown(res, "消融实验报告（P1/P3 已审核发作）"), encoding="utf-8")
    print((OUT / "report.md").read_text(encoding="utf-8")[:3000])


if __name__ == "__main__":
    main()
