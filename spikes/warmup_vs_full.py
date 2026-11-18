"""How much warm-up does an on-demand window need to equal the full streaming pass? (legacy filter chain, no masks/ASR)

Run with the OLD env:  prep/.venv/Scripts/python.exe -I spikes/warmup_vs_full.py
"""
import sys
import numpy as np
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/src")
from eegprep.config import defaults
from eegprep.signal import split_design
from eegprep.two_round import processing_state

c = defaults(); p = c["processing"]
for fs in (500, 2000):
    names = ["Fp1", "Fp2", "F3", "F4", "C3", "C4"]; c["processing"]["channels"] = names
    c["repair"].update(asr=False, interpolate=False)
    pre, sos, factor, settling = split_design(fs, p)
    rng = np.random.default_rng(5); n = int(fs * 20 * 60); t = np.arange(n) / fs
    # 1/f-like background + alpha + 50 Hz line + slow drift + a loud burst (seizure-like) in the middle
    x = np.cumsum(rng.normal(0, 1, (6, n)), axis=1)
    x -= np.array([np.convolve(r, np.ones(fs * 2) / (fs * 2), mode="same") for r in x])
    x = 8 * x / x.std() + 15 * np.sin(2 * np.pi * 10 * t) + 5 * np.sin(2 * np.pi * 50 * t) + 300 * np.sin(2 * np.pi * 0.05 * t)
    x[:, int(fs * 600):int(fs * 660)] *= 5

    def chain(sig):
        return processing_state(fs, names, c, []).apply(sig)

    full = chain(x)
    out_fs = fs // factor
    print(f"\nfs={fs} Hz, decimation x{factor} -> {out_fs} Hz, legacy settling estimate = {settling:.1f} s")
    print(f"{'warm-up s':>10}{'max |err| / RMS':>18}{'max |err| uV':>14}   (10 s windows at 700 s and at 605 s inside the loud burst)")
    for W in (1, 2, 5, 10, 20, 30, 60, 120):
        errs = []
        for t0 in (700, 605):
            s0 = int(t0 * fs); s0 -= s0 % factor
            a = s0 - int(W * fs); a -= a % factor; b = s0 + int(10 * fs)
            part = chain(x[:, a:b])
            k = (s0 - a) // factor
            ref = full[:, s0 // factor: s0 // factor + 10 * out_fs]
            got = part[:, k:k + 10 * out_fs]
            errs.append((np.abs(got - ref).max(), np.abs(got - ref).max() / ref.std()))
        print(f"{W:>10}{max(e[1] for e in errs):>18.2e}{max(e[0] for e in errs):>14.3e}")
