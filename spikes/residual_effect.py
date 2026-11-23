"""What does S7 (the residual check) do to the final signal? Real records, a slice of one hour each, residual on against off (everything else equal).

    .venv/Scripts/python.exe -X utf8 spikes/residual_effect.py <records folder> <start hour> <id> [<id> ...]

Read only. Prints, per record: how much of the output the residual stage zeroed, why (the reasons of its invalid rows), how much of that the first round had
already masked, and how the final signals differ.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import adc_limits, fit_qc, run_record

REC = Path(sys.argv[1])
start_h = float(sys.argv[2])
for rid in sys.argv[3:]:
    rec = ScalpRecord(REC / rid)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    a = int(start_h * 3600 * fs)
    b = min(rec.samples, a + 3600 * fs)
    x = rec.read_uv(a, b, names).astype(np.float64)
    gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names]
    lim = adc_limits(gains)
    cfg_on = make_config(names, repair=dict(interpolate=False), processing=dict(residual_apply=True))  # (the legacy behaviour: what S7 zeroes; by default it only marks)
    cfg_off = make_config(names, repair=dict(interpolate=False), processing=dict(residual_enabled=False))
    qc = fit_qc(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg_on, lim)
    on = run_record(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg_on, limits=lim, qc=qc)
    off = run_record(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg_off, limits=lim, qc=qc)
    out_fs = on.signal.shape[1] / (x.shape[1] / fs)
    chan_s = len(names) * x.shape[1] / fs
    acts = [r for r in on.report["residual_handler_actions"] if r["reason"] in ("output_masked_placeholder", "output_spatial_idw")]
    zeroed = sum((r["end"] - r["start"]) * len(r["channels"]) for r in acts)
    diff = (on.signal != off.signal)
    reasons = {}
    for r in on.residual_rows:
        if r.get("severity") == "invalid":
            for k in (r.get("invalid_reasons") or r["reasons"]).split(";"):
                reasons[k] = reasons.get(k, 0) + 1
    # how much of the residual zeroing lies where the first round had already masked the channel
    first = {}
    for m in qc.masks:
        first.setdefault(m["channel"], []).append((m["start"], m["end"]))
    inside = 0.0
    for r in acts:
        for ch in r["channels"]:
            for s, e in first.get(ch, []):
                inside += max(0.0, min(e, r["end"]) - max(s, r["start"]))
    print(f"=== {rid}, {(b - a) / fs / 60:.0f} min from {start_h:g} h")
    print(f"  the residual stage zeroed {zeroed:.0f} channel-s ({100 * zeroed / chan_s:.2f} % of the channel time); {100 * inside / max(zeroed, 1e-9):.0f} % of that was already masked by the first round")
    print(f"  samples that differ between residual on and off: {100 * diff.mean():.2f} % (a channel at most {100 * diff.mean(axis=1).max():.2f} %); residual rows judged invalid by reason (1 s rows): {dict(sorted(reasons.items(), key=lambda kv: -kv[1]))}")
    print(f"  final masks: on {len(on.quality_masks)} / off {len(off.quality_masks)}; flags: on {len(on.quality_flags)} / off {len(off.quality_flags)}")
