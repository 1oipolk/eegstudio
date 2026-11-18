import numpy as np
import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.plan import confirm_all_defaults, survey
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.runner import run_record
from eegstudio.viewer_core.source import ArraySource, NotAvailable, ReaderSource, StepSource
from nkfile import EEG_LAYOUT, write_recording
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal


@pytest.fixture(scope="module")
def record(tmp_path_factory):
    d = tmp_path_factory.mktemp("rec")
    write_recording(d / "src", "R1", EEG_LAYOUT, seed=5, fs=500, samples=500 * 90)
    plan = survey(d / "src")
    confirm_all_defaults(plan, by="tester")
    out = ex.extract_record(plan.records[0], plan, d / "out", verify=False)
    return ScalpRecord(out), d


def test_reader_source_envelope_matches_the_samples_and_pyramid_is_cached(record):
    rec, d = record
    cache = d / "cache"
    cache.mkdir(exist_ok=True)
    s1 = ReaderSource(rec, rec.names, cache_dir=cache)
    assert len(list(cache.glob("pyramid_*.npz"))) == 1
    s2 = ReaderSource(rec, rec.names, cache_dir=cache)  # second time: loaded, not rebuilt
    assert len(list(cache.glob("pyramid_*.npz"))) == 1
    lo1, hi1 = s1.envelope(0, 90, 800)
    lo2, hi2 = s2.envelope(0, 90, 800)
    np.testing.assert_array_equal(lo1, lo2)
    np.testing.assert_array_equal(hi1, hi2)
    # whole-record extremes equal the extremes of the real samples (in uV)
    x = rec.read_uv(0, rec.samples)
    np.testing.assert_allclose(lo1.min(axis=1), x.min(axis=1), rtol=1e-6)
    np.testing.assert_allclose(hi1.max(axis=1), x.max(axis=1), rtol=1e-6)
    assert s1.duration == pytest.approx(90.0) and s1.fs == 500.0 and s1.names == rec.names


def test_reader_source_window_and_nan_padding(record):
    rec, d = record
    s = ReaderSource(rec, rec.names, cache_dir=d / "cache")
    w = s.window(10.0, 11.0)
    np.testing.assert_array_equal(w, rec.read_uv(5000, 5500))
    edge = s.window(89.0, 91.0)  # one second past the end
    assert edge.shape[1] == 1000 and np.isfinite(edge[:, :500]).all() and np.isnan(edge[:, 500:]).all()
    start = s.window(-1.0, 1.0)
    assert np.isnan(start[:, :500]).all() and np.isfinite(start[:, 500:]).all()


def test_channel_subset_needs_a_cache_folder_and_matches(record):
    rec, d = record
    subset = rec.names[:5]
    with pytest.raises(NotAvailable):
        ReaderSource(rec, subset)  # no cache folder: refuse rather than copy silently into memory
    s = ReaderSource(rec, subset, cache_dir=d / "cache2")
    full = ReaderSource(rec, rec.names, cache_dir=d / "cache")
    np.testing.assert_array_equal(s.envelope(0, 90, 500)[0], full.envelope(0, 90, 500)[0][:5])


def test_array_source_and_amplitude_reference():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 20, (3, 25000)).astype(np.float32)
    s = ArraySource("S7", "最终", ["a", "b", "c"], 250.0, x)
    lo, hi = s.envelope(0, 100, 400)
    assert lo.shape == (3, 400) and np.nanmin(lo) <= x.min() + 1e-6
    np.testing.assert_array_equal(s.window(1.0, 2.0), x[:, 250:500])
    amp = s.robust_amplitude()
    assert amp.shape == (3,) and (amp > 20).all() and (amp < 200).all()


@pytest.fixture(scope="module")
def stepped():
    x = legacy_case_signal()
    cfg = config_for("average", False, True)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, protect_residual=False, taps=("S3", "S6"))
    return x, res


def test_step_source_computes_on_demand_and_equals_the_full_pass(stepped):
    x, res = stepped
    src = StepSource("S3", lambda a, b: x[:, a:b], x.shape[1], res.fitted)
    assert src.uses_pyramid is False and src.fs == 500.0 and "高通" in src.label
    assert not src.ready(60.0, 70.0)
    src.prepare(60.0, 70.0)
    assert src.ready(60.0, 70.0) and src.ready(55.0, 65.0)  # the margin makes nearby spans free
    w = src.window(60.0, 70.0)
    ref = res.taps["S3"][:, 60 * 500:70 * 500]
    assert np.abs(w - ref).max() / np.abs(ref).max() < 1e-6
    lo, hi = src.envelope(60.0, 70.0, 300)
    assert lo.shape == (6, 300) and np.nanmin(lo) >= ref.min() - 1e-3
    s6 = StepSource("S6", lambda a, b: x[:, a:b], x.shape[1], res.fitted)
    assert s6.fs == 250.0
    w6 = s6.window(40.0, 50.0)
    assert np.abs(w6 - res.taps["S6"][:, 40 * 250:50 * 250]).max() / np.abs(res.taps["S6"]).max() < 1e-6


def test_step_source_refuses_long_spans_and_non_steps(stepped):
    x, res = stepped
    src = StepSource("S4", lambda a, b: x[:, a:b], x.shape[1], res.fitted, max_window_s=30.0)
    with pytest.raises(NotAvailable, match="分钟"):
        src.window(0.0, 60.0)
    assert src.ready(0.0, 60.0)  # nothing to wait for; it will refuse
    with pytest.raises(ValueError):
        StepSource("S7", lambda a, b: x[:, a:b], x.shape[1], res.fitted)
