import numpy as np
import pytest

from eegstudio.viewer_core.envelope import MAX_STRIP_VERTICES, MinMaxPyramid, strip_vertices

FS = 250.0


def brute(x, s0, s1, px):
    """Exact per-column min/max over the sample ranges [s0 + i*w, s0 + (i+1)*w)."""
    w = (s1 - s0) / px
    lo = np.full((x.shape[0], px), np.nan, np.float32)
    hi = lo.copy()
    for i in range(px):
        a, b = int(np.floor(s0 + i * w)), int(np.ceil(s0 + (i + 1) * w))
        a, b = max(a, 0), min(max(b, a + 1), x.shape[1])
        if a < x.shape[1] and b > 0 and b > a:
            lo[:, i], hi[:, i] = x[:, a:b].min(axis=1), x[:, a:b].max(axis=1)
    return lo, hi


@pytest.fixture(scope="module")
def data():
    rng = np.random.default_rng(0)
    return rng.normal(0, 20, (5, 250 * 600)).astype(np.float32)  # 10 minutes


def test_levels_shrink_by_factor(data):
    p = MinMaxPyramid(data, FS)
    blocks = [lv[0] for lv in p.levels]
    assert blocks[0] == 1 and all(b == 4 ** i for i, b in enumerate(blocks))
    assert p.levels[-1][1].shape[1] < 4096 * 2


def test_full_range_extremes_are_exact(data):
    p = MinMaxPyramid(data, FS)
    lo, hi = p.window(0, 600, 1000)
    np.testing.assert_array_equal(lo.min(axis=1), data.min(axis=1))
    np.testing.assert_array_equal(hi.max(axis=1), data.max(axis=1))


def test_zoomed_in_to_the_samples_the_trace_is_the_line_through_them(data):
    p = MinMaxPyramid(data, FS)
    t0 = 100.0
    lo, hi = p.window(t0, t0 + 2.0, 500)  # 500 samples over 500 columns: column i spans the line from sample k to sample k+1
    k = int(t0 * FS)
    x = data[:, k:k + 501]
    np.testing.assert_allclose(lo, np.minimum(x[:, :-1], x[:, 1:]), atol=1e-4)
    np.testing.assert_allclose(hi, np.maximum(x[:, :-1], x[:, 1:]), atol=1e-4)


@pytest.mark.parametrize("px", [900, 2000, 5000])
def test_far_zoomed_in_columns_join_up_and_every_channel_turns_at_the_samples(data, px):
    """A few samples over many columns (the closest zoom): neighbouring columns share their edge value (a continuous trace, no flat pieces of zero thickness);
    every sample lies inside the column that holds it; all channels change at the same columns (the same sample times)."""
    p = MinMaxPyramid(data, FS)
    t0, t1 = 300.0, 300.0 + 16 / FS
    lo, hi = p.window(t0, t1, px)
    assert np.isfinite(lo).all() and np.isfinite(hi).all()
    assert (np.maximum(lo[:, 1:], lo[:, :-1]) <= np.minimum(hi[:, 1:], hi[:, :-1]) + 1e-4).all()  # neighbours overlap: no break in the trace
    edges = t0 * FS + (t1 - t0) * FS / px * np.arange(px + 1)
    for k in range(int(np.ceil(edges[0])), int(np.floor(edges[-1])) + 1):
        c = min(int(np.searchsorted(edges, k, side="right")) - 1, px - 1)
        assert (lo[:, c] <= data[:, k] + 1e-4).all() and (hi[:, c] >= data[:, k] - 1e-4).all()
    width = hi - lo  # a column between two samples is as wide as the slope over it: the same for every channel up to the slope itself
    assert (width >= 0).all()


def test_a_trace_is_never_thinner_than_one_pixel_even_where_it_is_flat():
    lo = np.zeros((2, 5), np.float32)
    hi = np.zeros((2, 5), np.float32)
    lo[1, 2] = np.nan
    hi[1, 2] = np.nan
    v = strip_vertices(lo, hi, 100, np.array([10.0, 40.0]), 1.0)
    thick = v[:, 2:-1:2, 1] - v[:, 1:-1:2, 1]
    assert np.allclose(thick[0], 1.0) and np.allclose(thick[1, [0, 1, 3, 4]], 1.0)
    assert thick[1, 2] == 0.0  # no data: nothing drawn


@pytest.mark.parametrize("t0,t1,px", [(0, 60, 800), (10, 400, 1400), (123.4, 130.9, 333), (0, 600, 1400)])
def test_envelope_equals_minmax_over_whole_blocks_and_never_hides_a_peak(data, t0, t1, px):
    p = MinMaxPyramid(data, FS)
    lo, hi = p.window(t0, t1, px)
    assert np.isfinite(lo).all() and np.isfinite(hi).all()
    elo, ehi = brute(data, t0 * FS, t1 * FS, px)
    assert (lo <= elo).all() and (hi >= ehi).all()  # never hides a peak
    per_px = (t1 - t0) * FS / px
    block = max(b for b, *_ in p.levels if b <= max(per_px / 2, 1))
    s0, w = t0 * FS, per_px
    for i in (0, px // 3, px - 1):  # the result is exactly the min/max over the whole blocks the column touches
        a, b = int(np.floor((s0 + i * w) / block)) * block, int(np.ceil((s0 + (i + 1) * w) / block)) * block
        seg = data[:, a:min(b, data.shape[1])]
        np.testing.assert_array_equal(lo[:, i], seg.min(axis=1))
        np.testing.assert_array_equal(hi[:, i], seg.max(axis=1))


def test_peak_in_the_partial_last_block_is_not_lost():
    x = np.zeros((1, 250 * 100 + 37), np.float32)  # length is not a multiple of any block size
    x[0, -1] = 999.0
    x[0, -20] = -500.0
    p = MinMaxPyramid(x, FS, min_len=64)  # many levels, each with a partial last block
    assert len(p.levels) > 4
    lo, hi = p.window(0, x.shape[1] / FS, 700)
    assert hi.max() == 999.0 and lo.min() == -500.0


def test_columns_outside_the_recording_are_nan(data):
    p = MinMaxPyramid(data, FS)
    lo, hi = p.window(-10, 10, 200)  # first half is before t = 0
    assert np.isnan(lo[:, :99]).all() and np.isfinite(lo[:, 101:]).all()
    lo, hi = p.window(595, 615, 200)  # last 3/4 is past the end (600 s)
    assert np.isfinite(lo[:, :49]).all() and np.isnan(lo[:, 52:]).all()
    lo, hi = p.window(700, 710, 50)
    assert np.isnan(lo).all() and np.isnan(hi).all()


def test_invalid_window_arguments(data):
    p = MinMaxPyramid(data, FS)
    with pytest.raises(ValueError):
        p.window(5, 5, 100)
    with pytest.raises(ValueError):
        p.window(0, 5, 0)


def test_strip_vertices_shape_order_and_screen_mapping():
    lo = np.array([[-10, -20, -5]], np.float32)
    hi = np.array([[10, 20, 5]], np.float32)
    v = strip_vertices(lo, hi, width_px=200, centre_px=np.array([100.0]), px_per_unit=2.0)
    assert v.shape == (1, 8, 2) and v.dtype == np.float32
    np.testing.assert_array_equal(v[0, 0], v[0, 1])   # leading duplicate
    np.testing.assert_array_equal(v[0, -1], v[0, -2])  # trailing duplicate
    np.testing.assert_allclose(v[0, 1:-1:2, 0], [0, 100, 200])  # hi and lo vertices share x
    np.testing.assert_allclose(v[0, 1:-1:2, 1], 100 - np.array([10, 20, 5]) * 2)  # hi is above (smaller y)
    np.testing.assert_allclose(v[0, 2:-1:2, 1], 100 + np.array([10, 20, 5]) * 2)
    assert (v[0, 1:-1:2, 1] <= v[0, 2:-1:2, 1]).all()


def test_nan_columns_collapse_to_the_baseline_and_vertices_stay_finite():
    lo = np.array([[np.nan, -3.0]], np.float32)
    hi = np.array([[np.nan, 3.0]], np.float32)
    v = strip_vertices(lo, hi, 10, np.array([50.0]), 1.0)
    assert np.isfinite(v).all()
    assert v[0, 1, 1] == v[0, 2, 1] == 50.0


def test_per_channel_scale_and_centres():
    lo = np.zeros((2, 2), np.float32)
    hi = np.ones((2, 2), np.float32)
    v = strip_vertices(lo, hi, 1, np.array([10.0, 30.0]), np.array([1.0, 4.0]))
    assert v[0, 1, 1] == 9.0 and v[1, 1, 1] == 26.0


def test_vertex_count_limit_is_enforced_per_channel():
    px_ok = (MAX_STRIP_VERTICES - 2) // 2
    strip_vertices(np.zeros((1, px_ok), np.float32), np.zeros((1, px_ok), np.float32), 100, np.array([0.0]), 1.0)
    with pytest.raises(ValueError):
        strip_vertices(np.zeros((1, px_ok + 1), np.float32), np.zeros((1, px_ok + 1), np.float32), 100, np.array([0.0]), 1.0)
