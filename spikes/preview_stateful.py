"""On-demand preview vs full pass for the STATEFUL steps of the legacy engine (masks, average reference, ASR).

Run with the OLD env:  prep/.venv/Scripts/python.exe -I spikes/preview_stateful.py
A window [t0-W, t0+10 s) is processed from a fresh state (masks shifted/clipped to the window) and compared with the full pass on
[t0, t0+10 s). If the error does not vanish as W grows, the step needs its fitted state stored (Step.fit()), not re-derived.
"""
import sys
import numpy as np
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/src"); sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/tests/edf")
from eegprep.channel_quality import classify_rows, intervals, raw_detector
from eegprep.quality import initial_rows
from eegprep.two_round import diagnostic_detector, processing_state
from test_two_round import case


def masks_for(src, c):
    raw = classify_rows(initial_rows(src.names, 2) + raw_detector(src.fs, src.names, c).feed(src.x), hard=True)
    pre = classify_rows(initial_rows(src.names, 2) + diagnostic_detector(src.fs, src.names, c).feed(src.x))
    return intervals(raw), intervals(pre, ("invalid", "unknown", "suspect"))


def shift(rows, a, b):
    out = []
    for r in rows:
        if r["end"] <= a or r["start"] >= b:
            continue
        out.append(dict(r, start=max(r["start"], a) - a, end=min(r["end"], b) - a))
    return out


def run(c, src, x, masks, cal):
    return processing_state(src.fs, src.names, c, masks, calibration_intervals=cal).apply(x)


for label, ref, asr in [("masks only (reference preserve)", "preserve", False), ("masks + average reference", "average", False),
                        ("masks + ASR", "preserve", True), ("masks + average reference + ASR", "average", True)]:
    c, src = case(); c["processing"]["reference"] = ref; c["repair"].update(asr=asr, interpolate=False)
    masks, cal = masks_for(src, c)
    full = run(c, src, src.x, masks, cal)
    fs = int(src.fs); out_fs = fs // 2
    print(f"\n{label}")
    print(f"{'t0 s':>6}" + "".join(f"{'W=%ds' % w:>14}" for w in (2, 5, 10, 20, 40, 60)))
    for t0 in (30, 60, 85):
        row = f"{t0:>6}"
        for W in (2, 5, 10, 20, 40, 60):
            a = max(0, t0 - W); b = t0 + 10
            x = src.x[:, int(a * fs):int(b * fs)]
            part = run(c, src, x, shift(masks, a, b), shift(cal, a, b))
            got = part[:, int((t0 - a) * out_fs):int((t0 - a) * out_fs) + 10 * out_fs]
            ref_ = full[:, t0 * out_fs: t0 * out_fs + 10 * out_fs]
            err = np.abs(got - ref_).max() / max(ref_.std(), 1e-9)
            row += f"{err:>14.1e}"
        print(row)
