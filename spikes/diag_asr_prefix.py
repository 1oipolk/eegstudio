"""Diagnose the legacy ASR prefix-invariance failure: is it numerical noise, thread dependence, or real prefix dependence?
Run with OLD env: prep/.venv/Scripts/python.exe -I spikes/diag_asr_prefix.py"""
import os, sys
import numpy as np
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/src"); sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/tests/edf")
from eegprep.channel_quality import ResidualChannelHandler, classify_rows, intervals, raw_detector
from eegprep.quality import initial_rows
from eegprep.two_round import diagnostic_detector, processing_state, residual_detector
from test_two_round import ArraySource, case

def run(src, c, chunk):
    raw = classify_rows(initial_rows(src.names, 2) + raw_detector(src.fs, src.names, c).feed(src.x), hard=True)
    pre = classify_rows(initial_rows(src.names, 2) + diagnostic_detector(src.fs, src.names, c).feed(src.x))
    masks, cal = intervals(raw), intervals(pre, ("invalid", "unknown", "suspect"))
    st = processing_state(src.fs, src.names, c, masks, calibration_intervals=cal)
    det = residual_detector(c, src.names); h = ResidualChannelHandler(src.names, c["processing"]["output_hz"], c["repair"])
    outs, rows = [], []
    for a in range(0, src.samples, chunk):
        y = st.apply(src.x[:, a:a + chunk]); r = det.feed(y); outs.append(h.apply(y, r)); rows.extend(r)
    return np.concatenate(outs, axis=1), rows, masks, cal

c, src = case(); c["repair"].update(interpolate=False, asr=True)
full = run(src, c, src.samples); full2 = run(src, c, src.samples)
print("same inputs run twice -> rows identical:", full[1] == full2[1], "| output identical:", np.array_equal(full[0], full2[0]))
pre = ArraySource(src.x[:, :30000], src.names)
early = run(pre, c, 211)
exp = [r for r in full[1] if r["start"] <= 60]
print("rows early/expected:", len(early[1]), len(exp), "| outputs equal on prefix:", np.array_equal(full[0][:, :early[0].shape[1]], early[0]))
diff = [(i, a, b) for i, (a, b) in enumerate(zip(early[1], exp)) if a != b]
print("first differing row index:", diff[0][0] if diff else None, "of", len(exp))
if diff:
    i, a, b = diff[0]
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k): print(f"   {k}: early={a.get(k)!r}  full={b.get(k)!r}")
    print("channel/time:", a["channel"], a["start"], "| differing rows total:", len(diff))
# are the masks used by the ASR path the same for the prefix and the full signal (the test recomputes masks from the prefix only)?
mf = [m for m in full[2] if m["start"] < 60]; me = early[2]
print("hard masks full(<60 s) vs prefix-only:", len(mf), len(me), "| equal:", mf == me)
cf = [m for m in full[3] if m["start"] < 60]; ce = early[3]
print("calibration masks full(<60 s) vs prefix-only:", len(cf), len(ce), "| equal:", cf == ce)
