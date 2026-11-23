"""The new step-wise pipeline must reproduce the frozen output of the legacy engine (tests/golden, made by spikes/freeze_golden.py)."""
import json
from pathlib import Path

import numpy as np
import pytest

from eegstudio.pipeline.config import defaults, make_config
from eegstudio.pipeline.runner import Pipeline, fit_qc, preview, run_record

GOLDEN = Path(__file__).parent / "golden"
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4"]
FS = 500
VARIANTS = [(ref, interp, asr) for ref in ("preserve", "average") for interp in (False, True) for asr in (False, True)]


def legacy_case_signal():
    """The synthetic recording of the legacy tests (6 channels, 100 s, one burst, one amplitude excursion, one flat stretch)."""
    t = np.arange(500 * 100) / 500
    rng = np.random.default_rng(9)
    x = np.array([20 * np.sin(2 * np.pi * (8 + .3 * i) * t) + rng.normal(0, .2, len(t)) for i in range(6)])
    x[0, 22000:23500] *= 80
    x[1, 40000:41500] *= 4
    x[2, 46000:48000] = 0
    return x


def config_for(ref, interp, asr):
    return make_config(NAMES, repair=dict(asr_calibration_seconds=10, asr_cutoff=3., interpolate=interp, asr=asr), processing=dict(reference=ref, residual_enabled=True, residual_apply=True))  # (the legacy engine zeroed what its second round judged invalid)


def run(x, cfg, **kw):
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, protect_residual=False, **kw)


@pytest.fixture(scope="module")
def golden():
    return np.load(GOLDEN / "legacy_stage23_output.npz"), json.loads((GOLDEN / "legacy_stage23_manifest.json").read_text())


@pytest.fixture(scope="module")
def signal():
    return legacy_case_signal()


@pytest.mark.parametrize("ref,interp,asr", VARIANTS)
def test_reproduces_the_legacy_output_exactly(golden, signal, ref, interp, asr):
    arrays, manifest = golden
    key = f"ref_{ref}__interp_{int(interp)}__asr_{int(asr)}"
    out = np.empty((6, 25000), np.float64)
    res = run(signal, config_for(ref, interp, asr), out=out)
    expected = arrays[key + "__output"]
    assert out.shape == expected.shape
    assert np.abs(out - expected).max() == 0.0, f"{key}: max abs diff {np.abs(out - expected).max():.3e}"
    # the report numbers the legacy manifest recorded
    meta = manifest["variants"][key]
    assert len(res.fitted.masks) == meta["masks"] and len(res.fitted.calibration) == meta["calibration_masks"]
    assert len(res.residual_rows) - len(NAMES) >= 0
    assert res.report["causal"] is True


def test_result_does_not_depend_on_the_chunk_size(signal):
    cfg = config_for("average", True, True)
    a = run(signal, cfg, out=np.empty((6, 25000)))
    b_out = np.empty((6, 25000))
    run_record(lambda s, e: signal[:, s:e], signal.shape[1], FS, NAMES, dict(cfg, processing=dict(cfg["processing"], chunk_seconds=.274)),
               protect_residual=False, out=b_out)
    assert np.abs(a.signal - b_out).max() < 1e-12


def test_step_list_and_causal_flags():
    pipe = Pipeline(FS, NAMES, config_for("preserve", False, False), [], [])
    names = [s["name"] for s in pipe.describe()]
    assert names == ["qc_mask", "repair", "hp_notch", "reref", "lp_decimate"]  # ASR is absent when it is switched off
    assert next(s for s in pipe.describe() if s["name"] == "reref")["enabled"] is False  # preserve = no re-reference
    pipe2 = Pipeline(FS, NAMES, config_for("average", False, True), [], [])
    assert [s["name"] for s in pipe2.describe()] == ["qc_mask", "repair", "hp_notch", "asr", "reref", "lp_decimate"]
    assert pipe2.causal and all(s["causal"] for s in pipe2.describe())


def test_unsupported_reference_is_refused():
    with pytest.raises(ValueError, match="linked_ears"):
        make_config(NAMES, processing=dict(reference="linked_ears"))
    with pytest.raises(KeyError):
        make_config(NAMES, repair=dict(nonsense=1))


def test_bad_input_geometry_and_nonfinite_are_refused(signal):
    pipe = Pipeline(FS, NAMES, config_for("preserve", False, False), [], [])
    with pytest.raises(ValueError, match="geometry"):
        pipe.process(signal[:3, :1000])
    bad = signal[:, :1000].copy()
    bad[0, 5] = np.nan
    with pytest.raises(ValueError, match="non-finite"):
        pipe.process(bad)


@pytest.mark.parametrize("ref,asr", [("preserve", False), ("average", False), ("average", True)])
def test_on_demand_preview_equals_the_full_pass(signal, ref, asr):
    """Windows with 20 s warm-up reproduce every snapshot of the full run (S1-S6); ASR needs its stored calibration."""
    cfg = config_for(ref, False, asr)
    full = run(signal, cfg, taps=("S1", "S2", "S3", "S4", "S5", "S6"))
    read = lambda a, b: signal[:, a:b]
    for t0, t1 in ((40.0, 52.0), (60.0, 72.0), (75.0, 90.0)):
        got = preview(read, signal.shape[1], full.fitted, t0, t1, warmup=20.0)
        lo, hi = int(t0 * FS), int(t1 * FS)
        for k in ("S1", "S2", "S3", "S4", "S5"):
            ref_arr = full.taps[k][:, lo:hi]
            scale = max(float(np.abs(ref_arr).max()), 1.0)
            assert np.abs(got[k] - ref_arr).max() / scale < 1e-9, f"{k} window {t0}-{t1} (ref={ref}, asr={asr})"
        ref6 = full.taps["S6"][:, lo // 2: hi // 2]
        assert got["S6"].shape == ref6.shape
        assert np.abs(got["S6"] - ref6).max() / max(float(np.abs(ref6).max()), 1.0) < 1e-9, f"S6 window {t0}-{t1} (ref={ref}, asr={asr})"


def test_asr_preview_without_the_stored_calibration_is_wrong(signal):
    """Documents the P0 finding: a window re-calibrates on different data; the stored fitted state is what makes previews valid."""
    cfg = config_for("preserve", False, True)
    full = run(signal, cfg, taps=("S6",))
    assert full.fitted.asr is not None and full.fitted.asr["calibrated_at"] > 0
    import dataclasses
    forgot = dataclasses.replace(full.fitted, asr=None)
    read = lambda a, b: signal[:, a:b]
    got = preview(read, signal.shape[1], forgot, 60.0, 70.0, warmup=20.0, keys=("S6",))["S6"]
    ref = full.taps["S6"][:, 30000 // 2 * 2 // 2: 35000 // 2]
    ref = full.taps["S6"][:, 60 * 250: 70 * 250]
    assert np.abs(got - ref).max() / max(float(np.abs(ref).max()), 1.0) > 1e-3


def test_fit_qc_is_independent_of_the_read_chunking(signal):
    cfg = config_for("preserve", False, False)
    read = lambda a, b: signal[:, a:b]
    q1 = fit_qc(read, signal.shape[1], FS, NAMES, cfg, chunk_seconds=60)
    q2 = fit_qc(read, signal.shape[1], FS, NAMES, cfg, chunk_seconds=7)
    assert q1.masks == q2.masks and q1.calibration == q2.calibration
    assert any(m["channel"] == "F3" for m in q1.masks)  # the flat stretch on F3 is found
