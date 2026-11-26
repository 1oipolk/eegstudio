"""How much channel time each kind of bad-channel diagnosis takes, on the six cases (read only on the cases; results in ``out/qc_census``).

    .venv/Scripts/python.exe -X utf8 -u spikes/qc_census.py run [<workers>]      the first quality round and the average-reference check of every record (resumable)
    .venv/Scripts/python.exe -X utf8 spikes/qc_census.py report                  the tables -> out/qc_census/report.md

Per record, with the default configuration (``make_config``), 19 scalp channels (the 10-20 set):
  flat            masks with the reason ``flat`` (the first round's evidence, from where the flat stretch began)
  clip            (a) clipped plateaus of single channels that last >= 0.5 s (masks), (b) shorter clipped pieces of one channel (flags), (c) whole-head clipping episodes
                  (flags on every channel), (d) the samples that sit at the clip level at all (counted on the signal)
  common swing    the flag ``common_mode``: the median over the channels swings by more than 2 mV peak to peak in a 2 s window (every channel)
  large after the average reference: the signal is high-passed at 0.5 Hz and the mean of the channels that are not masked (the anti-phase channel left out) is taken
                  away; a channel in a 2 s window whose |amplitude| exceeds 500 / 1000 / 2000 uV. Windows of masked channels are not counted. Also: how much of it lies inside
                  the whole-head episodes and how much outside them.
Shares are of the channel time (channels x seconds), and for what is the same in every channel also of the record time.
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

OUT = ROOT / "out" / "qc_census"
THRESHOLDS = (500.0, 1000.0, 2000.0)
SKIP = ("quality_warmup", "notch_warmup", "filter_warmup", "filter_recovery")


def union_seconds(items, t_end):
    """The time covered by the (start, end) pairs (each moment once), clipped to the record."""
    last, total = 0.0, 0.0
    for a, b in sorted((max(0.0, a), min(t_end, b)) for a, b in items):
        a = max(a, last)
        if b > a:
            total, last = total + b - a, b
    return total


def per_channel(items, names, t_end, pick):
    """Seconds per channel of the items ``pick`` accepts (the same stretch in several items counts once)."""
    by = {n: [] for n in names}
    for m in items:
        if m.get("channel") in by and pick(m):
            by[m["channel"]].append((m["start"], m["end"]))
    return {n: union_seconds(v, t_end) for n, v in by.items()}


def bad_grid(masks, names, n_sec, t_end):
    """bool (channels, seconds): a channel that is masked (invalid) in that second, for the average reference and for what is not assessed."""
    grid = np.zeros((len(names), n_sec), bool)
    for m in masks:
        if m.get("status") == "invalid" and m.get("channel") in names and not any(k in m.get("reason", "") for k in SKIP):
            a, b = int(max(0.0, m["start"])), int(np.ceil(min(t_end, m["end"])))
            grid[names.index(m["channel"]), a:b] = True
    return grid


def one_record(case: str, rid: str, path: str) -> dict:
    from eegstudio.ingest.channels import CORE_19
    from eegstudio.ingest.scalp_record import ScalpRecord
    from eegstudio.pipeline.config import make_config
    from eegstudio.pipeline.masks import annotated
    from eegstudio.pipeline.runner import adc_limits, fit_qc

    t0 = time.time()
    rec = ScalpRecord(path)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    n = rec.samples
    t_end = n / fs
    gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == k) for k in names]
    cfg = make_config(names)
    read = lambda a, b: rec.read_uv(a, b, names).astype(np.float64)
    fit = fit_qc(read, n, fs, names, cfg, adc_limits(gains))
    masks = annotated(fit.masks)
    flags = annotated(fit.flags)
    out = dict(case=case, id=rid, channels=len(names), seconds=t_end, clip_level=None if not fit.clip else fit.clip.get("level_counts"))
    # ---- the intervals of the diagnoses
    inv = [m for m in masks if m.get("status") == "invalid" and not any(k in m["reason"] for k in SKIP)]
    out["flat"] = per_channel(inv, names, t_end, lambda m: "flat" in m["reason"])
    out["recovery_hold_only"] = per_channel(inv, names, t_end, lambda m: m["reason"] == "recovery_hold")
    out["stuck"] = per_channel(inv, names, t_end, lambda m: "saturation" in m["reason"])  # single channel, >= 0.5 s
    out["any_mask"] = per_channel(inv, names, t_end, lambda m: True)
    out["clip_blips"] = per_channel(flags, names, t_end, lambda m: m["reason"] == "saturation")
    ep = sorted({(f["start"], f["end"]) for f in flags if "clip_episode" in f["reason"]})
    cm = sorted({(f["start"], f["end"]) for f in flags if "common_mode" in f["reason"]})
    out["clip_episode_s"] = union_seconds(ep, t_end)
    out["clip_episodes"] = len(ep)
    out["common_swing_s"] = union_seconds(cm, t_end)
    out["swing_windows"] = len(cm)
    out["either_event_s"] = union_seconds(ep + cm, t_end)
    out["high_amplitude_flag"] = per_channel(flags, names, t_end, lambda m: "high_amplitude" in m["reason"])  # the detection copy (common signal removed per channel)
    anti = sorted({m["channel"] for m in fit.calibration if "anti_phase" in m.get("reason", "")})
    out["anti_phase"] = anti
    # ---- the signal itself: clipped samples, and what is large after the average reference
    n_sec = int(t_end)
    bad = bad_grid(masks, names, n_sec, t_end)
    noref = np.zeros(len(names), bool)
    for c in fit.calibration:
        if "anti_phase" in c.get("reason", "") and c["channel"] in names:
            noref[names.index(c["channel"])] = True
    ep_grid = np.zeros(n_sec, bool)
    for a, b in ep + cm:
        ep_grid[int(max(0.0, a)):int(np.ceil(min(t_end, b)))] = True
    level = (fit.clip or {}).get("level_counts") or 32767
    g = np.array(gains)[:, None]
    sos = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
    zi = np.zeros((sos.shape[0], len(names), 2))
    chunk = 60
    clipped = np.zeros(len(names))
    large = {t: np.zeros(len(names)) for t in THRESHOLDS}
    large_in = {t: np.zeros(len(names)) for t in THRESHOLDS}  # of which inside a whole-head episode or swing window
    assessed = np.zeros(len(names))
    w = 2 * fs
    for s0 in range(0, n_sec - n_sec % chunk, chunk):  # whole minutes (the last part of a record is not enough to matter)
        x = read(s0 * fs, (s0 + chunk) * fs)
        clipped += (np.abs(np.rint(x / g)) >= level - 3).sum(axis=1)
        y, zi = signal.sosfilt(sos, x, axis=1, zi=zi)
        sec_bad = bad[:, s0:s0 + chunk]
        healthy = ~sec_bad & ~noref[:, None]
        cnt = healthy.sum(axis=0)
        ok = cnt >= 2
        h = np.repeat(healthy, fs, axis=1).astype(float)
        mean = (y * h).sum(axis=0) / np.maximum(h.sum(axis=0), 1.0)
        y = y - mean
        nw = chunk // 2
        win = np.abs(y[:, :nw * w]).reshape(len(names), nw, w).max(axis=2)
        wbad = sec_bad[:, :nw * 2].reshape(len(names), nw, 2).any(axis=2) | ~ok[:nw * 2].reshape(nw, 2).all(axis=1)[None, :]
        inep = ep_grid[s0:s0 + nw * 2].reshape(nw, 2).any(axis=1)[None, :]
        assessed += (~wbad).sum(axis=1) * 2.0
        for t in THRESHOLDS:
            hit = (win > t) & ~wbad
            large[t] += hit.sum(axis=1) * 2.0
            large_in[t] += (hit & inep).sum(axis=1) * 2.0
    out["clipped_sample_s"] = (clipped / fs).tolist()
    out["assessed_s"] = assessed.tolist()
    out["large_avg_ref_s"] = {str(int(t)): large[t].tolist() for t in THRESHOLDS}
    out["large_avg_ref_in_events_s"] = {str(int(t)): large_in[t].tolist() for t in THRESHOLDS}
    out["names"] = names
    out["took_s"] = time.time() - t0
    return out


def records():
    from mvd_doctor_marks import CASES
    for case, d in CASES.items():
        for r in sorted((d / "records").iterdir()):
            if r.is_dir():
                yield case, r.name, str(r)


def run(workers: int):
    OUT.mkdir(parents=True, exist_ok=True)
    todo = [(c, r, p) for c, r, p in records() if not (OUT / f"{c}_{r}.json").exists()]
    print(f"{len(todo)} records to do ({workers} workers)", flush=True)
    t = time.time()
    with ProcessPoolExecutor(workers) as pool:
        futs = {pool.submit(one_record, c, r, p): (c, r) for c, r, p in todo}
        for i, f in enumerate(as_completed(futs), 1):
            c, r = futs[f]
            try:
                res = f.result()
                (OUT / f"{c}_{r}.json").write_text(json.dumps(res), encoding="utf-8")
                print(f"  {i}/{len(todo)} {c} {r} {res['took_s']:.0f} s  ({time.time() - t:.0f} s)", flush=True)
            except Exception as e:
                print(f"  FAILED {c} {r}: {type(e).__name__}: {e}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]:
        run(int(sys.argv[2]) if len(sys.argv) > 2 else 6)
    else:
        import qc_census_report

        qc_census_report.main()
