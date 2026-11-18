import numpy as np
import pytest

from eegstudio.pipeline import ablation as ab
from eegstudio.pipeline.config import make_config

FS = 500
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4"]


def synthetic(seconds=420):
    t = np.arange(FS * seconds) / FS
    rng = np.random.default_rng(5)
    x = np.array([10 * np.sin(2 * np.pi * (9 + .3 * i) * t) + rng.normal(0, 2.0, t.size) for i in range(6)])
    burst = (t > 200) & (t < 230)
    x[:, burst] += 60 * np.sin(2 * np.pi * 6 * t[burst])[None] * np.array([1, .9, .8, .7, .6, .5])[:, None]  # a "seizure": large rhythmic activity on every channel
    return x


@pytest.fixture(scope="module")
def bench():
    x = synthetic()
    seg = ab.Segment("synthetic", lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, [(200.0, 230.0)])
    base = make_config(NAMES, repair=dict(asr_calibration_seconds=30, asr_cutoff=5.0))
    variants = [ab.Variant("plain", {}), ab.Variant("interp", {"repair.interpolate": True}), ab.Variant("hp1", {"processing.highpass_hz": 1.0}),
                ab.Variant("asr", {"repair.asr": True}),
                ab.Variant("avg", {"processing.reference": "average"}),
                ab.Variant("avg:hp→repair", {"processing.reference": "average", "processing.order": ["hp_notch", "repair", "asr", "reref"]}, against="avg")]
    old = ab.WARMUP_S
    ab.WARMUP_S = 40.0
    try:
        yield ab.run_bench([seg], variants, base)
    finally:
        ab.WARMUP_S = old


def row(bench, name):
    return next(r for r in bench.rows if r["variant"] == name)


def test_plain_is_the_reference_and_has_no_ratios(bench):
    plain = row(bench, "plain")
    assert "event_ratio" not in plain and plain["causal"] is True and plain["event_rms"] > plain["control_rms"] * 2  # the burst is clearly larger than the background


def test_a_variant_that_changes_nothing_scores_one(bench):
    r = row(bench, "interp")  # no channel is bad in this clean recording, so interpolation has nothing to do
    assert r["event_ratio"] == pytest.approx(1.0, abs=0.02) and r["control_ratio"] == pytest.approx(1.0, abs=0.02) and r["retention_index"] == pytest.approx(1.0, abs=0.02)


def test_a_highpass_change_hits_slow_content_but_not_the_rhythm(bench):
    r = row(bench, "hp1")
    assert 0.9 < r["event_ratio"] <= 1.01 and r["diff_rel"] < 0.2


def test_asr_and_reference_variants_have_their_own_numbers(bench):
    asr, avg = row(bench, "asr"), row(bench, "avg")
    assert np.isfinite(asr["retention_index"]) and asr["asr_reconstructed_s"] >= 0.0
    assert avg["diff_rel"] > 0.1  # a different reference is a different signal


def test_order_variant_is_compared_with_its_own_reference_and_is_close_without_bad_channels(bench):
    r = row(bench, "avg:hp→repair")
    assert r["against"] == "avg" and r["diff_rel"] < 0.01  # nothing is repaired in this recording: repair and high-pass commute


def test_bad_references_and_circles_are_refused():
    x = synthetic(5)
    seg = ab.Segment("s", lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, [])
    with pytest.raises(ValueError):
        ab.run_bench([seg], [ab.Variant("a", {}, against="missing")])
    with pytest.raises(ValueError):
        ab.run_bench([seg], [ab.Variant("a", {}, against="b"), ab.Variant("b", {}, against="a")])
    with pytest.raises(KeyError):
        ab.build_config(NAMES, None, {"repair.nonsense": 1})


def test_markdown_and_json(bench, tmp_path):
    md = ab.markdown(bench, "测试")
    assert "# 测试" in md and "| interp |" in md and "保留指数" in md and "synthetic" in md
    bench.save(tmp_path / "bench.json")
    assert (tmp_path / "bench.json").stat().st_size > 100
