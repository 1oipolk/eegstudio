"""Robust reference, causality of the whole pipeline, and the saved result."""
import numpy as np
import pytest

from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import Fitted, Pipeline, preview, run_record, save_result
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal


def eight_channels(seconds=60, bad_noise=300.0, seed=3):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    x = np.array([10 * np.sin(2 * np.pi * (6 + i) * t) + rng.normal(0, .3, t.size) for i in range(8)])
    x[0] = rng.normal(0, bad_noise, t.size)  # one very noisy channel, not masked by any QC mask here
    return x


def run_pipe(x, names, **processing):
    cfg = make_config(names, processing=processing)
    pipe = Pipeline(FS, names, cfg, [], [])
    return pipe.process(x), pipe


def test_robust_reference_leaves_a_noisy_channel_out_while_average_is_contaminated():
    x = eight_channels()
    names8 = [f"c{i}" for i in range(8)]
    avg, _ = run_pipe(x, names8, reference="average")
    rob, pipe = run_pipe(x, names8, reference="robust")
    ref7, _ = run_pipe(x[1:], names8[1:], reference="average")  # the answer if the noisy channel were never there
    late = slice(20 * 250, None)  # after the 10 s history has been judged
    err_rob = np.abs(rob[1:, late] - ref7[:, late]).max()
    err_avg = np.abs(avg[1:, late] - ref7[:, late]).max()
    assert err_rob < 1e-6, err_rob
    assert err_avg > 20 * max(err_rob, 1e-3) and err_avg > 20  # the plain average leaks tens of uV of the noisy channel into every other channel
    ex = pipe.report()["robust_reference_excluded_seconds"]
    assert ex["c0"] > 30 and max(v for k, v in ex.items() if k != "c0") < 12  # c0 left out almost all of the time, the others only during start-up
    assert pipe.causal


def test_robust_reference_does_nothing_harmful_on_clean_data():
    x = eight_channels(bad_noise=.3)
    names8 = [f"c{i}" for i in range(8)]
    avg, _ = run_pipe(x, names8, reference="average")
    rob, pipe = run_pipe(x, names8, reference="robust")
    assert np.abs(rob[:, 20 * 250:] - avg[:, 20 * 250:]).max() < 0.5 * max(np.abs(avg).max(), 1.0)  # same order of magnitude, nothing exploded
    assert max(pipe.report()["robust_reference_excluded_seconds"].values()) < 15


def test_robust_reference_preview_equals_the_full_pass():
    x = legacy_case_signal()
    cfg = config_for("robust", False, False)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, protect_residual=False, taps=("S5", "S6"))
    for t0, t1 in ((40.0, 52.0), (70.0, 85.0)):
        got = preview(lambda a, b: x[:, a:b], x.shape[1], res.fitted, t0, t1, keys=("S5", "S6"), warmup=20.0)
        lo, hi = int(t0 * FS), int(t1 * FS)
        assert np.abs(got["S5"] - res.taps["S5"][:, lo:hi]).max() / max(np.abs(res.taps["S5"][:, lo:hi]).max(), 1) < 1e-9
        assert np.abs(got["S6"] - res.taps["S6"][:, lo // 2: hi // 2]).max() / max(np.abs(res.taps["S6"][:, lo // 2: hi // 2]).max(), 1) < 1e-9


@pytest.mark.parametrize("ref,interp,asr", [("average", True, True), ("robust", False, True), ("preserve", False, False)])
def test_the_whole_pipeline_is_causal(ref, interp, asr):
    """Changing the signal after T must not change a single output sample before T (quality fit, steps and residual stage included)."""
    x = legacy_case_signal()
    T = 60 * FS
    y = x.copy()
    rng = np.random.default_rng(0)
    y[:, T:] = rng.normal(0, 50, y[:, T:].shape)  # different future, wild enough to trigger masks, ASR and the residual check
    cfg = config_for(ref, interp, asr)
    a = run_record(lambda s, e: x[:, s:e], x.shape[1], FS, NAMES, cfg, protect_residual=False, out=np.empty((6, 25000)))
    b = run_record(lambda s, e: y[:, s:e], y.shape[1], FS, NAMES, cfg, protect_residual=False, out=np.empty((6, 25000)))
    before = slice(0, 60 * 250 - 250)  # one second of margin for the 2 s quality observation windows
    assert np.array_equal(a.signal[:, before], b.signal[:, before]), "output before T changed when only the future changed"
    assert not np.array_equal(a.signal[:, 60 * 250:], b.signal[:, 60 * 250:])  # sanity: the future itself does differ


def test_saved_result_round_trips(tmp_path):
    x = legacy_case_signal()
    cfg = config_for("average", True, True)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, protect_residual=False)
    save_result(res, tmp_path / "r")
    import json
    fitted = Fitted.from_json(json.loads((tmp_path / "r" / "fitted.json").read_text(encoding="utf-8")))
    assert fitted.names == NAMES and fitted.asr is not None and len(fitted.masks) == len(res.fitted.masks)
    np.testing.assert_array_equal(np.load(tmp_path / "r" / "processed.npy"), res.signal)
    q = json.loads((tmp_path / "r" / "quality.json").read_text(encoding="utf-8"))
    assert {"masks", "flags"} == set(q) and all({"channel", "start", "end", "status"} <= set(m) for m in q["masks"])
    rep = json.loads((tmp_path / "r" / "report.json").read_text(encoding="utf-8"))
    assert rep["causal"] is True and [s["name"] for s in rep["steps"]][:3] == ["qc_mask", "repair", "hp_notch"]
