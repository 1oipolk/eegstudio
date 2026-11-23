"""Candidate rules against the common-mode swings, on real records (read only).
 S0  our saturation rule: counts at the digital rails (+-32768, 1 count of tolerance), >= 1 % of a 2 s window
 S1  the same with the clip level taken from the data (the most frequent extreme value), tolerance 3 counts
 C1  window rule across channels: >= 50 % of the channels with |x| > 1000 uV (after a 0.5 Hz high-pass) in the window
 C2  window rule across channels on the peak-to-peak range: >= 50 % of the channels with p-p > 3.3 mV (raw)

    .venv/Scripts/python.exe -X utf8 spikes/qc_rules.py DA0422J7 DA0422JE
Read only; prints counts per record (never a source folder name).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from scipy import signal

from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord

REC = Path("D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1/records")
for rid in sys.argv[1:]:
    rec = ScalpRecord(REC / rid)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    g = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
    cnt = rec.read_digital(0, rec.samples, names).astype(np.int32)
    x = cnt * g[:, None]
    w = 2 * fs
    n = cnt.shape[1] // w
    C = cnt[:, : n * w].reshape(len(names), n, w)
    X = x[:, : n * w].reshape(len(names), n, w)
    rng = X.max(axis=2) - X.min(axis=2)
    common = (rng >= 3276).sum(axis=0) >= 15  # the windows we are after
    # S0
    s0 = ((C <= -32768 + 1) | (C >= 32767 - 1)).mean(axis=2) >= 0.01
    # S1: the clip level from the data: the most frequent value among the largest |counts|
    big = np.abs(cnt[:, ::7])
    v, k = np.unique(big[big >= 30000], return_counts=True)
    level = int(v[np.argmax(k)])
    s1 = (np.abs(C) >= level - 3).mean(axis=2) >= 0.01
    # C1
    hp = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
    Y = signal.sosfilt(hp, x, axis=1)[:, : n * w].reshape(len(names), n, w)
    c1 = ((np.abs(Y).max(axis=2) > 1000).mean(axis=0) >= 0.5)
    c2 = ((rng > 3276).mean(axis=0) >= 0.5)
    print(f"=== {rid}: common-mode windows {int(common.sum())} of {n} ({100 * common.mean():.1f} %); clip level from the data: {level} counts = {level * g[0]:.0f} uV")
    for label, flag, per_channel in (("S0 digital rails      ", s0, True), ("S1 data clip level     ", s1, True), ("C1 |x|>1 mV, >=50 % ch ", c1, False), ("C2 p-p>3.3 mV, >=50 % ch", c2, False)):
        if per_channel:
            anych = flag.any(axis=0)
            many = flag.sum(axis=0) >= 10
            print(f"  {label}: flags {100 * flag.mean():5.2f} % of channel time | covers the common-mode windows: any channel {100 * (anych & common).sum() / common.sum():5.1f} %, >=10 channels {100 * (many & common).sum() / common.sum():5.1f} % | any-channel flags outside them {100 * (anych & ~common).sum() / max((~common).sum(), 1):4.1f} % of those windows")
        else:
            print(f"  {label}: flags {100 * flag.mean():5.2f} % of the time (all channels) | covers {100 * (flag & common).sum() / common.sum():5.1f} % of the common-mode windows | flags outside them {100 * (flag & ~common).sum() / max((~common).sum(), 1):4.1f} % of the other windows")
    # how long before a window rule could decide: episode onset vs the first flagged window of C1
    idx = np.flatnonzero(common)
    starts = [i for j, i in enumerate(idx) if j == 0 or i - idx[j - 1] > 3]
    print(f"  episodes {len(starts)}; of those, C1 flags the first common-mode window itself in {100 * np.mean([c1[i] for i in starts]):.0f} %")
