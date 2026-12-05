"""The display window (viewer_core/display_window.py): the real samples behind a short view are made once for a wider span and kept. What the person sees must keep its
guarantees: the same processed samples (the filter with at least the old real context), every column containing the exact min/max of its samples and reaching at most one
block beyond, every sample when zoomed in; panning inside the window makes nothing again; a big window is made by the worker; two records never share one."""
import numpy as np
import pytest

from eegstudio.viewer_core import display_window as dw
from eegstudio.viewer_core.display import DisplayFilter
from eegstudio.viewer_core.envelope import MinMaxPyramid
from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.viewmodel import ViewModel

FS = 500.0
NAMES = [f"B'{i + 1}" for i in range(24)]
FILT = DisplayFilter(highpass=0.5, lowpass=40.0, notch=50.0, harmonics=True)


def signal(seed=0, seconds=300, n=len(NAMES)):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    x = np.array([40 * np.sin(2 * np.pi * (4 + 0.7 * i) * t) + 15 * np.sin(2 * np.pi * 50 * t) for i in range(n)]) + rng.normal(0, 5, (n, t.size)) + 80.0
    for k in range(0, t.size, 7919):  # sharp spikes all over: an envelope that misses one is wrong
        x[k % n, k] += 700.0
    return x.astype(np.float32)


def old_samples(src, filt, t0, t1):
    """The view model's samples of a view before the display window: [t0 - margin, t1 + margin) filtered, cropped to the view."""
    m = min(10.0, t1 - t0) if filt.active else 0.0
    x = src.window(t0 - m, t1 + m)
    x = filt.apply(x, src.fs) if filt.active else x
    i0 = int(round(m * src.fs))
    return x[:, i0:i0 + int(round((t1 - t0) * src.fs))]


def exact_columns(x, t0_x, fs, t0, t1, px, reach=0):
    """Exact min/max of the samples of every column of [t0, t1) (``x`` starts at ``t0_x``), the column widened by ``reach`` samples on each side."""
    edges = (t0 - t0_x) * fs + (t1 - t0) * fs / px * np.arange(px + 1)
    lo, hi = np.full((x.shape[0], px), np.nan, np.float32), np.full((x.shape[0], px), np.nan, np.float32)
    for c in range(px):
        a, b = int(np.ceil(edges[c] - reach)), int(np.floor(edges[c + 1] - 1e-9 + reach))
        a, b = max(a, 0), min(b, x.shape[1] - 1)
        if b >= a:
            lo[:, c], hi[:, c] = x[:, a:b + 1].min(axis=1), x[:, a:b + 1].max(axis=1)
    return lo, hi


@pytest.mark.parametrize("span,px", [(30.0, 700), (120.0, 900), (240.0, 400)])
def test_processed_samples_and_columns_keep_their_guarantees(span, px):
    src = ArraySource("S0", "原始", NAMES, FS, signal())
    t0 = 150.0 - span / 2
    a, b, fm, block = dw.plan(src, t0, t0 + span, px, True)
    assert a < t0 and b > t0 + span and fm == min(10.0, span)
    win = dw.build(src, list(range(len(NAMES))), FILT, None, a, b, fm, block, ("t",))
    full = dw.samples_of(src, list(range(len(NAMES))), FILT, None, a, b, fm)
    for shift in (0.0, -0.3 * min(span, 60), 0.37 * min(span, 60)):  # the view, and the view panned inside the window
        v0, v1 = t0 + shift, t0 + span + shift
        assert win.covers(v0, v1, span * FS / px)
        # the processed samples are the old ones (only more real context for the filter: far below a microvolt)
        old = old_samples(src, FILT, v0, v1)
        i = int(round((v0 - win.t0) * FS))
        np.testing.assert_allclose(full[:, i:i + old.shape[1]], old, atol=2e-3)
        lo, hi = win.envelope(v0, v1, px)
        ex_lo, ex_hi = exact_columns(full, win.t0, FS, v0, v1, px)
        ok = np.isfinite(ex_lo)
        assert (lo[ok] <= ex_lo[ok] + 1e-4).all() and (hi[ok] >= ex_hi[ok] - 1e-4).all()  # contains the exact min/max
        lev = max(b for b, _, _ in win.pyr.levels if b <= max(span * FS / px / 2, 1))
        w_lo, w_hi = exact_columns(full, win.t0, FS, v0, v1, px, reach=lev)
        assert (lo[ok] >= w_lo[ok] - 1e-4).all() and (hi[ok] <= w_hi[ok] + 1e-4).all()  # and reaches at most one block (<= half a column) beyond
        assert lev <= span * FS / px / 2


def test_zoomed_in_to_the_samples_every_sample_is_kept_with_enough_context_for_the_filter():
    src = ArraySource("S0", "原始", NAMES, FS, signal())
    t0, t1, px = 100.0, 102.0, 900  # ~1 sample per column: the samples joined by lines
    a, b, fm, block = dw.plan(src, t0, t1, px, True)
    assert block == 1 and fm == 10.0
    win = dw.build(src, list(range(len(NAMES))), FILT, None, a, b, fm, block, ("t",))
    truth = FILT.apply(src.window(40.0, 160.0), FS)[:, int(60 * FS):int(62 * FS)]  # a whole minute of context on each side
    want = MinMaxPyramid(truth, FS).window(0.0, truth.shape[1] / FS, px)
    got = win.envelope(t0, t1, px)
    for g, w in zip(got, want):  # (the last column: a crop at the view's end cannot reach the sample after it, the window can; it joins the line to it as the stored envelopes do)
        np.testing.assert_allclose(g[:, :-1], w[:, :-1], atol=2e-3)
    # the old way (a margin as long as the view) was off by microvolts here: the window is closer to the truth, never further
    old = old_samples(src, FILT, t0, t1)
    old_env = MinMaxPyramid(old, FS).window(0.0, old.shape[1] / FS, px)
    err_old = max(np.nanmax(np.abs(o - w)[:, :-1]) for o, w in zip(old_env, want))
    err_new = max(np.nanmax(np.abs(g - w)[:, :-1]) for g, w in zip(got, want))
    assert err_new < 2e-3 < 0.1 < err_old


def model(data, **kw):
    src = ArraySource("S0", "原始", NAMES, FS, data)
    m = ViewModel({"S0": src}, NAMES, data.shape[1] / FS, **kw)
    m.gain_mode = "fixed"
    m.set_filter(highpass=0.5, lowpass=40.0)
    return m


def test_panning_inside_the_window_makes_nothing_and_the_next_window_comes_in_time(monkeypatch):
    m = model(signal())
    made = []
    real = dw.build
    monkeypatch.setattr(dw, "build", lambda *a, **k: made.append(a[4:6]) or real(*a, **k))
    m.jump_to(150.0, 20.0)
    pk = m.render(600, 400)
    assert pk.panes[0].layers and pk.jobs == [] and len(made) == 1  # small: made at once, in the frame (as before)
    for _ in range(3):
        m.split.pan("left", 2.0)
        pk = m.render(600, 400)
        assert pk.panes[0].layers and pk.jobs == []
    assert len(made) == 1  # panned 6 s inside the window: nothing made again
    m.split.pan("left", 9.0)  # near the window's edge: the next window is asked for, the present one still drawn
    pk = m.render(600, 400)
    assert pk.panes[0].layers and pk.panes[0].notice == "" and len(pk.jobs) == 1
    pk.jobs[0][1]()
    assert len(made) == 2 and m.render(600, 400).jobs == []


def test_a_big_window_is_made_by_the_worker_and_then_drawn(monkeypatch):
    monkeypatch.setattr(dw, "SYNC_SAMPLES", 10_000)
    m = model(signal())
    m.jump_to(150.0, 20.0)
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "正在计算…" and pk.panes[0].layers == [] and len(pk.jobs) == 1
    assert m.render(600, 400).jobs[0][0] == pk.jobs[0][0]  # the same work, the same tag: the backend does not start it twice
    pk.jobs[0][1]()
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.panes[0].layers and pk.jobs == []


def test_two_records_of_the_same_shape_never_share_a_window():
    a, b = signal(1), signal(2)
    m = model(a)
    m.jump_to(150.0, 20.0)
    va = m.render(600, 400).panes[0].layers[0]["vertices"]
    m2 = model(b)
    m2.__dict__["_windows"] = m.__dict__["_windows"]  # even with one store of windows
    m2.jump_to(150.0, 20.0)
    vb = m2.render(600, 400).panes[0].layers[0]["vertices"]
    assert not np.array_equal(va, vb) and len(m.__dict__["_windows"]) == 2


def test_a_stage_with_a_window_limit_gets_a_smaller_margin_never_a_refusal():
    class Capped(ArraySource):
        max_window_s = 330.0
    src = Capped("S3", "x", NAMES, FS, signal(seconds=400))
    a, b, fm, _ = dw.plan(src, 0.0 + 10, 300.0 + 10, 800, True)
    assert b - a + 2 * fm <= 330.0 + 1e-9 and a <= 10.0 and b >= 310.0


def test_while_the_next_window_is_made_the_part_the_last_one_has_is_drawn(monkeypatch):
    monkeypatch.setattr(dw, "SYNC_SAMPLES", 10_000)
    m = model(signal())
    m.jump_to(150.0, 20.0)
    m.render(600, 400).jobs[0][1]()
    m.split.pan("left", 35.0)  # out of the window (it reaches 20 s beyond the view): the next one is made by the worker
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "正在计算…" and len(pk.jobs) == 1 and pk.panes[0].layers  # the part that the last window has is still drawn
    y = pk.panes[0].layers[0]["vertices"][0][1:-1:2, 1]
    assert np.isfinite(y).all()
    pk.jobs[0][1]()
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.jobs == []
    m.set_filter(highpass=1.0, lowpass=30.0)  # another filter: another window; nothing of the old one is shown as if it were this one
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "正在计算…" and pk.panes[0].layers == []
