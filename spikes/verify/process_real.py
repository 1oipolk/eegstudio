"""P2 on real data: run the step-wise pipeline on an extracted scalp record and check on-demand previews against the full pass.

    .venv/Scripts/python.exe -I spikes/verify/process_real.py full      # whole record: timing, masks, repairs, causal flag
    .venv/Scripts/python.exe -I spikes/verify/process_real.py preview   # 20-min excerpt: every snapshot S1-S6 vs previews (with / without ASR)
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import numpy as np  # noqa: E402

from eegstudio.ingest.channels import CORE_19  # noqa: E402
from eegstudio.ingest.scalp_record import ScalpRecord  # noqa: E402
from eegstudio.pipeline.config import make_config  # noqa: E402
from eegstudio.pipeline.runner import adc_limits, preview, run_record, save_result  # noqa: E402

REC = Path(__file__).resolve().parents[2] / "out" / "ingest" / "records" / "DC0382IU"
OUT = Path(__file__).resolve().parents[2] / "out" / "process"
mode = sys.argv[1] if len(sys.argv) > 1 else "full"

with ScalpRecord(REC) as rec:
    names = list(CORE_19)
    gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names]
    fs = int(rec.fs)
    limits = adc_limits(gains)
    if mode == "full":
        cfg = make_config(names, processing=dict(reference="preserve"))
        t = time.time()
        last = [0]

        def prog(f):
            if f - last[0] >= 0.1:
                last[0] = f
                print(f"  {f*100:3.0f}% ({time.time()-t:.0f}s)", flush=True)

        res = run_record(lambda a, b: rec.read_uv(a, b, names).astype(np.float64), rec.samples, fs, names, cfg, limits=limits, progress=prog)
        print(f"processed {rec.duration/3600:.2f} h x {len(names)} ch at {fs} Hz in {time.time()-t:.0f}s; output {res.signal.shape}, finite={bool(np.isfinite(res.signal).all())}")
        print("causal:", res.report["causal"], "| steps:", [(s['name'], s['enabled']) for s in res.report['steps']])
        print("seconds repaired:", {k: round(v, 1) for k, v in res.report["seconds"].items()}, "| QC masks:", len(res.fitted.masks), "| calibration masks:", len(res.fitted.calibration))
        per = {}
        for m in res.quality_masks:
            per.setdefault(m["channel"], 0.0)
            per[m["channel"]] += m["end"] - m["start"]
        print("final masked seconds per channel (top 5):", sorted(((round(v), k) for k, v in per.items()), reverse=True)[:5])
        print("rms of the output (uV) per channel (median over channels):", round(float(np.median(np.sqrt((res.signal.astype(np.float64) ** 2).mean(axis=1)))), 1))
        save_result(res, OUT / REC.name)
        print("saved to", OUT / REC.name)
    else:
        a, b = 3600 * fs, 4800 * fs
        read = lambda s, e: rec.read_uv(a + s, a + e, names).astype(np.float64)
        n = b - a
        for asr in (False, True):
            cfg = make_config(names, processing=dict(reference="average"), repair=dict(asr=asr, interpolate=True))
            t = time.time()
            res = run_record(read, n, fs, names, cfg, limits=limits, taps=("S1", "S2", "S3", "S4", "S5", "S6"))
            print(f"\nASR={asr}: full run of the 20-min excerpt in {time.time()-t:.0f}s; masks {len(res.fitted.masks)}, repaired {res.report['seconds']}, "
                  f"ASR state stored: {res.fitted.asr is not None}")
            worst = {}
            for t0, t1 in ((300.0, 330.0), (600.0, 660.0), (900.0, 915.0)):
                t = time.time()
                got = preview(read, n, res.fitted, t0, t1, warmup=20.0)
                dt = time.time() - t
                lo, hi = int(t0 * fs), int(t1 * fs)
                for k, arr in got.items():
                    ref = res.taps[k][:, lo // 2: hi // 2] if k == "S6" else res.taps[k][:, lo:hi]
                    err = float(np.abs(arr - ref).max() / max(np.abs(ref).max(), 1.0))
                    worst[k] = max(worst.get(k, 0.0), err)
                print(f"  window {t0:.0f}-{t1:.0f} s: preview took {dt:.2f}s")
            print("  worst relative error per snapshot over the 3 windows:", {k: f"{v:.1e}" for k, v in worst.items()})
