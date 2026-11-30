"""The bad-channel study, step 1: per record, the compact quantities every question of the study can be answered from afterwards (read only on the cases;
results in ``out/bc_scan/<case>_<record>.npz``; resumable).

    .venv/Scripts/python.exe -X utf8 -u spikes/bc_scan.py run [<workers>]

Per record (19 scalp channels, the default configuration):
  1 s resolution   medmin / medmax   min and max of the median over the channels of the RAW signal in each second (the common signal; the p-p of a 2 s window is derived)
                   clipn / flatn     per channel: samples at the clip level (level - tolerance) / samples with |difference| <= 0.05 uV, per second
  2 s windows      beta              per channel: the gain on the common signal of the 0.5 Hz high-passed signal (least squares over the window)
  (not overlapping, resid_amax / resid_ptp   max |x| and p-p of the copy without the common signal (x - beta * common), the detection copy of the first round
   even seconds)   avgref_amax                max |x| after the average reference (mean of the channels that are not anti-phase in that record), the literal reading
                   cptp_hp                    p-p of the median of the high-passed signal
  the first round  masks / flags / anti      the intervals ``fit_qc`` made (default rules), as JSON; for case T also the intervals of the OLD clip rule (the 2 s window rule)
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
OUT = ROOT / "out" / "bc_scan"


def pack(items, names):
    return [[names.index(i["channel"]), round(float(i["start"]), 3), round(float(i["end"]), 3), i.get("reason", ""), i.get("status", ""), round(float(i.get("lead", 0.0) or 0.0), 3)]
            for i in items if i.get("channel") in names]  # (start is the gate start; start - lead is where the picture starts)


def one(case: str, rid: str, path: str):
    from eegstudio.ingest.channels import CORE_19
    from eegstudio.ingest.scalp_record import ScalpRecord
    from eegstudio.pipeline.config import make_config
    from eegstudio.pipeline.runner import adc_limits, fit_qc

    t0 = time.time()
    rec = ScalpRecord(path)
    names = [n for n in CORE_19 if n in rec.names]
    fs, n = int(rec.fs), rec.samples
    gains = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == k) for k in names])
    read = lambda a, b: rec.read_uv(a, b, names).astype(np.float64)
    lim = adc_limits(list(gains))
    fit = fit_qc(read, n, fs, names, make_config(names), lim)
    old = None
    if case == "T":  # the rules before the clipping was judged sample by sample and before the whole-head events: a 2 s window with >= 1 % of its samples at the level
        old = fit_qc(read, n, fs, names, make_config(names, quality=dict(clip_per_sample=False, common_mode_enabled=False)), lim)
    anti = sorted({m["channel"] for m in fit.calibration if "anti_phase" in m.get("reason", "")})
    keep = np.array([k not in anti for k in names])
    level = (fit.clip or {}).get("level_counts") or 32767
    T = n // fs
    T -= T % 2
    T2 = T // 2
    medmin, medmax = np.zeros(T, np.float32), np.zeros(T, np.float32)
    clipn, flatn = np.zeros((T, len(names)), np.uint16), np.zeros((T, len(names)), np.uint16)
    beta, ramax, rptp, aamax = (np.zeros((T2, len(names)), np.float16) for _ in range(4))
    cptp_hp = np.zeros(T2, np.float32)
    sos = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
    zi = np.zeros((sos.shape[0], len(names), 2))
    prev = None
    g = gains[:, None]
    for s0 in range(0, T, 60):
        s1 = min(T, s0 + 60)
        if (s1 - s0) % 2:
            s1 -= 1
        if s1 <= s0:
            break
        x = read(s0 * fs, s1 * fs)
        sec = s1 - s0
        med = np.median(x, axis=0).reshape(sec, fs)
        medmin[s0:s1], medmax[s0:s1] = med.min(axis=1), med.max(axis=1)
        clipn[s0:s1] = (np.abs(np.rint(x / g)) >= level - 3).reshape(len(names), sec, fs).sum(axis=2).T
        dx = np.abs(np.diff(x, axis=1, prepend=(prev if prev is not None else x[:, :1])))
        flatn[s0:s1] = (dx <= 0.05).reshape(len(names), sec, fs).sum(axis=2).T
        prev = x[:, -1:].copy()
        y, zi = signal.sosfilt(sos, x, axis=1, zi=zi)
        nw = sec // 2
        Y = y.reshape(len(names), nw, 2 * fs)
        C = np.median(Y, axis=0)  # (nw, 2fs) the common signal of each window
        Cc = C - C.mean(axis=1, keepdims=True)
        Yc = Y - Y.mean(axis=2, keepdims=True)
        den = np.maximum((Cc ** 2).sum(axis=1), 1e-9)
        b = (Yc * Cc[None]).sum(axis=2) / den[None]
        R = Yc - b[:, :, None] * Cc[None]
        w0 = s0 // 2
        beta[w0:w0 + nw] = b.T
        ramax[w0:w0 + nw] = np.abs(R).max(axis=2).T
        rptp[w0:w0 + nw] = (R.max(axis=2) - R.min(axis=2)).T
        cptp_hp[w0:w0 + nw] = C.max(axis=1) - C.min(axis=1)
        mean = Y[keep].mean(axis=0) if keep.any() else Y.mean(axis=0)
        aamax[w0:w0 + nw] = np.abs(Y - mean[None]).max(axis=2).T
    meta = dict(names=names, fs=fs, level=int(level), anti=anti, seconds=T, gain=float(gains[0]), gains_equal=bool(np.allclose(gains, gains[0])), took=round(time.time() - t0),
                masks=pack(fit.masks, names), flags=pack(fit.flags, names), calibration=pack([m for m in fit.calibration if "anti_phase" in m.get("reason", "")], names),
                old_masks=None if old is None else pack(old.masks, names))
    np.savez_compressed(OUT / f"{case}_{rid}.npz", medmin=medmin, medmax=medmax, clipn=clipn, flatn=flatn, beta=beta, resid_amax=ramax, resid_ptp=rptp, avgref_amax=aamax, cptp_hp=cptp_hp,
                        meta=np.array(json.dumps(meta)))
    return rid, meta["took"]


def run(workers: int):
    from mvd_doctor_marks import CASES
    OUT.mkdir(parents=True, exist_ok=True)
    todo = [(c, r.name, str(r)) for c, d in CASES.items() for r in sorted((d / "records").iterdir()) if r.is_dir() and not (OUT / f"{c}_{r.name}.npz").exists()]
    print(f"{len(todo)} records ({workers} workers)", flush=True)
    t = time.time()
    with ProcessPoolExecutor(workers) as pool:
        futs = {pool.submit(one, c, r, p): (c, r) for c, r, p in todo}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                rid, took = f.result()
                print(f"  {i}/{len(todo)} {futs[f][0]} {rid} {took} s ({time.time() - t:.0f} s)", flush=True)
            except Exception as e:
                print(f"  FAILED {futs[f]}: {type(e).__name__}: {e}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]:
        run(int(sys.argv[2]) if len(sys.argv) > 2 else 12)
