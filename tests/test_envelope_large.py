"""MinMaxPyramid on integer (ADC count) memmaps with per-channel scale, a coarse first level, and cached levels."""
import numpy as np
import pytest

from eegstudio.viewer_core.envelope import MinMaxPyramid

FS = 500.0


@pytest.fixture(scope="module")
def counts(tmp_path_factory):
    rng = np.random.default_rng(4)
    arr = rng.integers(-3000, 3000, size=(4, 500 * 120 + 37), dtype=np.int16)  # odd length: partial last block everywhere
    path = tmp_path_factory.mktemp("m") / "x.npy"
    np.save(path, arr)
    return np.load(path, mmap_mode="r"), arr


SCALE = np.array([0.0976, 0.0976, 0.05, 0.2], np.float32)


def reference(arr, t0, t1, px, block):
    """Min/max over whole blocks touched by each pixel column, computed naively in float."""
    per = (t1 - t0) * FS / px
    lo = np.full((arr.shape[0], px), np.nan, np.float32)
    hi = lo.copy()
    for i in range(px):
        a = int(np.floor((t0 * FS + i * per) / block)) * block
        b = int(np.ceil((t0 * FS + (i + 1) * per) / block)) * block
        seg = arr[:, max(a, 0):min(b, arr.shape[1])]
        if seg.shape[1]:
            lo[:, i], hi[:, i] = seg.min(axis=1), seg.max(axis=1)
    return lo * SCALE[:, None], hi * SCALE[:, None]


def test_integer_memmap_is_not_copied_and_levels_stay_integer(counts):
    mm, _ = counts
    p = MinMaxPyramid(mm, FS, first_block=16, scale=SCALE)
    assert p.levels[0][1] is mm  # level 0 is the memmap itself
    assert all(lv[1].dtype == np.int16 for lv in p.levels)
    assert [lv[0] for lv in p.levels][:3] == [1, 16, 64]  # no 4x level: memory stays small for hour-long records


def test_zoomed_in_to_the_samples_the_scale_applies_as_for_float_data(counts):
    mm, arr = counts
    p = MinMaxPyramid(mm, FS, first_block=16, scale=SCALE)
    q = MinMaxPyramid(arr.astype(np.float32) * SCALE[:, None], FS)
    for t0, t1, px in ((30, 31, 300), (30, 30.05, 1000)):  # 1.7 and 0.025 samples per column: the samples joined by lines
        a, b = p.window(t0, t1, px), q.window(t0, t1, px)
        np.testing.assert_allclose(a[0], b[0], rtol=1e-5, atol=1e-4)
        np.testing.assert_allclose(a[1], b[1], rtol=1e-5, atol=1e-4)


@pytest.mark.parametrize("t0,t1,px", [(0, 120, 900), (10, 70, 1400), (30, 34, 300)])
def test_scaled_envelope_matches_a_naive_computation(counts, t0, t1, px):
    mm, arr = counts
    p = MinMaxPyramid(mm, FS, first_block=16, scale=SCALE)
    lo, hi = p.window(t0, t1, px)
    per = (t1 - t0) * FS / px
    block = max(b for b, *_ in p.levels if b <= max(per / 2, 1))
    elo, ehi = reference(arr, t0, t1, px, block)
    np.testing.assert_allclose(lo, elo, rtol=1e-6, atol=1e-6)
    np.testing.assert_allclose(hi, ehi, rtol=1e-6, atol=1e-6)
    assert lo.dtype == np.float32


def test_peak_in_the_partial_last_block_survives_the_coarse_first_level(counts):
    _, arr = counts
    a = arr.copy()
    a[1, -1] = 32000
    a[2, -3] = -32000
    p = MinMaxPyramid(a, FS, first_block=16, scale=SCALE)
    lo, hi = p.window(0, a.shape[1] / FS, 600)
    assert hi[1].max() == pytest.approx(32000 * SCALE[1]) and lo[2].min() == pytest.approx(-32000 * SCALE[2])


def test_cached_levels_give_identical_results_without_a_rebuild(counts):
    mm, _ = counts
    p = MinMaxPyramid(mm, FS, first_block=16, scale=SCALE)
    q = MinMaxPyramid(mm, FS, first_block=16, scale=SCALE, levels=p.levels_state())
    for t0, t1 in ((0, 120), (40, 52)):
        np.testing.assert_array_equal(p.window(t0, t1, 700)[0], q.window(t0, t1, 700)[0])
        np.testing.assert_array_equal(p.window(t0, t1, 700)[1], q.window(t0, t1, 700)[1])


def test_chunked_build_equals_single_pass_build(counts):
    mm, _ = counts
    one = MinMaxPyramid(mm, FS, first_block=16, chunk=1 << 30)
    many = MinMaxPyramid(mm, FS, first_block=16, chunk=1000)  # many small chunks, not a multiple of the block size
    assert len(one.levels) == len(many.levels)
    for (ba, la, ha), (bb, lb, hb) in zip(one.levels[1:], many.levels[1:]):
        assert ba == bb and np.array_equal(la, lb) and np.array_equal(ha, hb)


def test_scale_validation(counts):
    mm, _ = counts
    with pytest.raises(ValueError, match="scale"):
        MinMaxPyramid(mm, FS, scale=[1.0, 2.0])
    with pytest.raises(ValueError):
        MinMaxPyramid(mm, FS, first_block=0)
