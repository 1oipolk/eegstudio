"""Where do the low-pass and the decimation sit relative to the repair / ASR? A real record, a 30 minute slice (read-only).

    .venv/Scripts/python.exe -X utf8 spikes/order_experiment.py <record folder> <start hour>

A: our order (high-pass+notch -> ASR -> low-pass+decimate)   B: low-pass FIRST (the same causal filter on the input), then the chain   C: decimate first (chain at 250 Hz)"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from scipy import signal

from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.engine.signal import split_design
from eegstudio.pipeline.runner import adc_limits, fit_qc, run_record

rec = ScalpRecord(Path(sys.argv[1]))
names = [n for n in CORE_19 if n in rec.names]
fs = int(rec.fs)
a = int(float(sys.argv[2]) * 3600 * fs)
b = a + 30 * 60 * fs
x = rec.read_uv(a, b, names).astype(np.float64)
gains = [next((c["uv_per_count"] for c in rec.channels if c["name"] == n), None) for n in names]
lim = adc_limits(gains) if all(gains) else None
rep = dict(interpolate=True, asr=True)


QC = fit_qc(lambda s, e: x[:, s:e], x.shape[1], fs, names, make_config(names, repair=rep), lim)  # the first-round quality masks, from the RAW signal, shared by all three
print(f"first-round masks from the raw signal: {len(QC.masks)}", flush=True)


def go(label, data, rate, **proc):
    cfg = make_config(names, repair=rep, processing=proc)
    t = time.time()
    res = run_record(lambda s, e: data[:, s:e], data.shape[1], rate, names, cfg, limits=lim, qc=QC, taps=("S4",))
    sec = res.report["seconds"]
    print(f"{label}: {time.time() - t:4.1f} s | ASR reconstructed {sec.get('asr_reconstructed', 0):6.1f} s, excess-masked {sec.get('asr_excess', 0):5.1f} s | masks {len(res.fitted.masks)} | final {res.signal.shape}", flush=True)
    return res


A = go("A  HP+notch -> ASR -> LP+decimate (ours)   ", x, fs)
post = split_design(fs, A.fitted.config["processing"])[1]
xl = signal.sosfilt(post, x, axis=1)  # the S6 low-pass, applied to the input instead
B = go("B  LP first -> HP+notch -> ASR -> decimate   ", xl, fs, lowpass_enabled=False)
x250 = xl[:, ::2]
C = go("C  decimate first -> chain at 250 Hz         ", x250, fs // 2, lowpass_enabled=False, resample_enabled=False, output_hz=250)
n = min(A.signal.shape[1], B.signal.shape[1], C.signal.shape[1])
skip = 250 * 60  # the first minute (warm-up transients differ)


def rel(p, q):
    d = p[:, skip:n] - q[:, skip:n]
    return float(np.sqrt((d ** 2).mean()) / np.sqrt((p[:, skip:n] ** 2).mean()))


print(f"relative RMS difference of the final signals (after the first minute): A vs B {rel(A.signal, B.signal):.4f} | A vs C {rel(A.signal, C.signal):.4f}")
f, pa = signal.welch(A.signal[:, skip:n], 250, nperseg=1024)
f, pb = signal.welch(B.signal[:, skip:n], 250, nperseg=1024)
for lo, hi in ((0.5, 4), (4, 13), (13, 30), (30, 40)):
    s = (f >= lo) & (f < hi)
    print(f"  band {lo:>4}-{hi:<3} Hz: B/A power {10 * np.log10(pb[:, s].sum() / pa[:, s].sum()):+.2f} dB")
# what ASR sees: the share of the S4 variance that lies above 40 Hz in the chain of A (it is cut by the low-pass later, but ASR already judged on it)
s4 = A.taps["S4"]
f2, p4 = signal.welch(s4[:, 60 * fs:], fs, nperseg=2048)
hi = f2 >= 40
print(f"in A, the signal ASR works on: {100 * p4[:, hi].sum() / p4.sum():.1f} % of its power is above 40 Hz (removed later by the low-pass)")
