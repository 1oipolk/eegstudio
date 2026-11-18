"""Freeze the legacy (eegprep 1.6.2) Stage 2/3 numerical output on a fixed synthetic case.

Run with the OLD environment (read-only use of prep/src and prep/tests):
    prep/.venv/Scripts/python.exe -I spikes/freeze_golden.py tests/golden

The new pipeline (P2) must reproduce these arrays. Variants with ASR are stored too. The 2 legacy prefix-invariance tests that fail with ASR were diagnosed:
only a 1e-13 relative float difference in a diagnostic metric (docs/p0_findings.md section 14).
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import scipy

sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/src")
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/tests/edf")

from eegprep.channel_quality import ResidualChannelHandler, classify_rows, intervals, raw_detector  # noqa: E402
from eegprep.quality import initial_rows  # noqa: E402
from eegprep.two_round import diagnostic_detector, processing_state, residual_detector  # noqa: E402
from test_two_round import case  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/golden")
out.mkdir(parents=True, exist_ok=True)


def run(source, c, chunk):
    raw = classify_rows(initial_rows(source.names, 2) + raw_detector(source.fs, source.names, c).feed(source.x), hard=True)
    pre = classify_rows(initial_rows(source.names, 2) + diagnostic_detector(source.fs, source.names, c).feed(source.x))
    masks, calibration = intervals(raw), intervals(pre, ("invalid", "unknown", "suspect"))
    state = processing_state(source.fs, source.names, c, masks, calibration_intervals=calibration)
    detector = residual_detector(c, source.names)
    handler = ResidualChannelHandler(source.names, c["processing"]["output_hz"], c["repair"])
    outputs, rows = [], []
    for a in range(0, source.samples, chunk):
        y = state.apply(source.x[:, a:a + chunk])
        r = detector.feed(y)
        outputs.append(handler.apply(y, r))
        rows.extend(r)
    return np.concatenate(outputs, axis=1), rows, handler.actions, state.report(), masks, calibration


arrays, manifest = {}, dict(source="eegprep 1.6.2 (prep/src)", numpy=np.__version__, scipy=scipy.__version__, variants={})
for reference in ("preserve", "average"):
    for interpolate in (False, True):
        for asr in (False, True):
            key = f"ref_{reference}__interp_{int(interpolate)}__asr_{int(asr)}"
            c, source = case()
            c["processing"]["reference"] = reference
            c["repair"].update(interpolate=interpolate, asr=asr)
            y, rows, actions, report, masks, calibration = run(source, c, source.samples)
            y2 = run(source, c, 137)[0]
            arrays[key + "__output"] = y
            digest = hashlib.sha256(np.ascontiguousarray(y).tobytes()).hexdigest()
            manifest["variants"][key] = dict(
                shape=list(y.shape), sha256=digest, residual_rows=len(rows), repair_actions=len(actions),
                masks=len(masks), calibration_masks=len(calibration),
                chunk_137_max_abs_diff=float(np.abs(y - y2).max()),
                asr_note=('legacy prefix-invariance test fails only on a 1e-13 relative difference of the diagnostic line_ratio; '
                          'outputs, masks and row counts are identical (spikes/diag_asr_prefix.py)') if asr else '')
            print(key, y.shape, digest[:12], "chunk-invariance max diff %.2e" % manifest["variants"][key]["chunk_137_max_abs_diff"])
np.savez_compressed(out / "legacy_stage23_output.npz", **arrays)
(out / "legacy_stage23_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
print("wrote", out.resolve())
