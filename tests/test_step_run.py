"""Running a record up to one step and keeping only the envelope of every stage on the way: the streamed pyramid equals the pyramid of the stage's whole signal."""
import numpy as np
import pytest

from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import QcFit, run_record, run_to_step
from eegstudio.viewer_core.envelope import MinMaxPyramid, StreamingEnvelope
from test_pipeline_golden import FS, NAMES, legacy_case_signal


def test_a_streamed_pyramid_equals_the_pyramid_of_the_whole_signal_whatever_the_chunking():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 10, (4, 10_000 + 37)).astype(np.float32)
    st = StreamingEnvelope(4, 128)
    for a, b in ((0, 1000), (1000, 1001), (1001, 4096), (4096, 9000), (9000, x.shape[1])):  # chunks of any length, one even a single sample
        st.feed(x[:, a:b])
    ref = MinMaxPyramid(x, 250.0, first_block=128)
    mine = st.levels()
    assert [b for b, _, _ in mine] == [b for b, _, _ in ref.levels_state()]
    for (b1, lo1, hi1), (b2, lo2, hi2) in zip(mine, ref.levels_state()):
        assert lo1.shape == lo2.shape and np.array_equal(lo1, lo2) and np.array_equal(hi1, hi2)
    assert st.samples == x.shape[1]


@pytest.fixture(scope="module")
def case():
    x = legacy_case_signal()
    cfg = make_config(NAMES, repair=dict(interpolate=True, asr_calibration_seconds=10, asr_cutoff=3.0))
    masks = [dict(channel="F3", start=20.0, end=30.0, reason="test", status="invalid")]
    return x, cfg, QcFit(masks, masks)


def stream(x, cfg, qc, upto, keys):
    sinks, got = {}, {}
    for k in keys:
        got[k] = StreamingEnvelope(len(NAMES), 64)
        sinks[k] = got[k].feed
    run_to_step(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc, upto, sinks, chunk_seconds=7.0)
    return got


def test_running_up_to_a_step_gives_the_same_stage_as_the_full_run_and_runs_nothing_after_it(case):
    x, cfg, qc = case
    full = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc=qc, protect_residual=False, taps=("S2", "S3", "S5", "S6"))
    got = stream(x, cfg, qc, "S3", ["S2", "S3", "S5", "S6"])
    assert got["S2"].samples == x.shape[1] and got["S3"].samples == x.shape[1]
    assert got["S5"].samples == 0 and got["S6"].samples == 0  # the steps after the one asked for are not run
    for key in ("S2", "S3"):
        ref = MinMaxPyramid(full.taps[key].astype(np.float32), FS, first_block=64)
        for (_, lo1, hi1), (_, lo2, hi2) in zip(got[key].levels(), ref.levels_state()):
            assert np.allclose(lo1, lo2, atol=1e-3) and np.allclose(hi1, hi2, atol=1e-3)


def test_running_to_the_last_step_includes_the_decimated_stage(case):
    x, cfg, qc = case
    got = stream(x, cfg, qc, "S6", ["S2", "S3", "S6"])
    assert got["S3"].samples == x.shape[1] and got["S6"].samples == (x.shape[1] + 1) // 2  # 250 Hz output of a 500 Hz record
    full = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc=qc, protect_residual=False, taps=("S6",))
    ref = MinMaxPyramid(full.taps["S6"].astype(np.float32), FS / 2, first_block=64)
    (_, lo1, hi1), (_, lo2, hi2) = got["S6"].levels()[0], ref.levels_state()[0]
    assert np.allclose(lo1, lo2, atol=1e-3) and np.allclose(hi1, hi2, atol=1e-3)


def test_asr_calibrates_on_the_way_as_in_the_full_run(case):
    x, cfg, qc = case
    cfg = make_config(NAMES, repair=dict(asr=True, asr_calibration_seconds=10, asr_cutoff=3.0))
    full = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc=qc, protect_residual=False, taps=("S4",))
    got = stream(x, cfg, qc, "S4", ["S4"])
    ref = MinMaxPyramid(full.taps["S4"].astype(np.float32), FS, first_block=64)
    (_, lo1, hi1), (_, lo2, hi2) = got["S4"].levels()[0], ref.levels_state()[0]
    assert np.allclose(lo1, lo2, atol=1e-2) and np.allclose(hi1, hi2, atol=1e-2)  # what is seen after "run this step" is what the final run will make


def test_cancelling_stops_between_chunks(case):
    x, cfg, qc = case
    with pytest.raises(InterruptedError):
        run_to_step(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc, "S3", {}, chunk_seconds=5.0, cancelled=lambda: True)
