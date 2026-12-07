"""The views that need real samples are made in pieces (viewer_core/display_window.py) and kept. What the person sees must keep its guarantees: the same processed samples
(the filter with 10 s of real context), every column containing the exact min/max of its samples and reaching at most one block beyond, also where two pieces meet;
every sample when zoomed in; panning makes only the pieces that come into view; while a piece is made, the same span is drawn from what is there (a piece at another zoom,
the stage's stored envelope), and only when nothing is there does the pane say it is computing; two records never share a piece; the worker makes the most wanted first."""
import threading
import time

import numpy as np
import pytest

from eegstudio.viewer_core import display_window as dw
from eegstudio.viewer_core.display import DisplayFilter
from eegstudio.viewer_core.envelope import MinMaxPyramid
from eegstudio.viewer_core.source import ArraySource, ComputedSource
from eegstudio.viewer_core.viewmodel import ViewModel

FS = 500.0
NAMES = [f"B'{i + 1}" for i in range(24)]
FILT = DisplayFilter(highpass=0.5, lowpass=40.0, notch=50.0, harmonics=True)


def signal(seed=0, seconds=400, n=len(NAMES)):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    x = np.array([40 * np.sin(2 * np.pi * (4 + 0.7 * i) * t) + 15 * np.sin(2 * np.pi * 50 * t) for i in range(n)]) + rng.normal(0, 5, (n, t.size)) + 80.0
    for k in range(0, t.size, 7919):  # sharp spikes all over (also right at piece edges): an envelope that misses one is wrong
        x[k % n, k] += 700.0
    x[3, int(60 * FS) - 1] += 900.0  # (the last sample of a piece)
    x[5, int(60 * FS)] -= 900.0  # (the first sample of the next)
    return x.astype(np.float32)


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


def pieces_of(src, idx, filt, t0, t1, px, rows=None):
    block, length, view, _ = dw.plan(src, t0, t1, px)
    ps = [dw.build(src, idx, filt, None, k, block, ("t",)) for k in sorted(view)]
    rows = list(range(len(idx))) if rows is None else rows
    return dw.compose(t0, t1, px, len(rows), [(p.a, p.b, (lambda a, b, n, p=p: p.envelope(a, b, n, rows))) for p in ps]), ps


@pytest.mark.parametrize("t0,span,px", [(30.0, 60.0, 700), (100.0, 150.0, 900), (20.0, 240.0, 401), (58.0, 4.0, 900)])
def test_pieces_keep_every_column_guarantee_also_where_they_meet(t0, span, px):
    src = ArraySource("S0", "原始", NAMES, FS, signal())
    idx = list(range(len(NAMES)))
    (lo, hi), ps = pieces_of(src, idx, FILT, t0, t0 + span, px)
    assert len(ps) >= 2  # (the view crosses at least one boundary between pieces)
    # the processed samples: the whole stretch and 20 s on each side, with 40 s more of context (what the pieces are made of, up to the filter's edge effects 10 s away)
    x0 = max(0.0, t0 - 20)
    full = FILT.apply(src.window(x0 - 40, t0 + span + 60), FS)[:, int(40 * FS):int((40 + t0 + span + 20 - x0) * FS)]
    for p in ps:  # each piece's samples are the long-context ones (more than 10 s of real context: far below a microvolt)
        a, b = max(p.a, t0), min(p.b, t0 + span)
        got = dw.samples_of(src, idx, FILT, None, p.a, p.b, dw.FILTER_MARGIN_S)[:, int(round((a - p.a) * FS)):int(round((b - p.a) * FS))]
        np.testing.assert_allclose(got, full[:, int(round((a - x0) * FS)):int(round((b - x0) * FS))], atol=2e-3)
    ex_lo, ex_hi = exact_columns(full, x0, FS, t0, t0 + span, px)
    ok = np.isfinite(ex_lo)
    assert np.isfinite(lo[ok]).all()
    assert (lo[ok] <= ex_lo[ok] + 2e-3).all() and (hi[ok] >= ex_hi[ok] - 2e-3).all()  # contains the exact min/max
    lev = max(b for b, _, _ in ps[0].pyr.levels if b <= max(span * FS / px / 2, 1))
    w_lo, w_hi = exact_columns(full, x0, FS, t0, t0 + span, px, reach=lev + 1)  # (one block, and the one sample a piece keeps of the next)
    assert (lo[ok] >= w_lo[ok] - 2e-3).all() and (hi[ok] <= w_hi[ok] + 2e-3).all()  # and reaches at most one block (<= half a column) beyond
    assert lev <= max(span * FS / px / 2, 1)


def test_zoomed_in_to_the_samples_every_sample_is_kept_with_enough_context_for_the_filter():
    src = ArraySource("S0", "原始", NAMES, FS, signal())
    t0, t1, px = 59.0, 61.0, 900  # ~1 sample per column, across a boundary between two pieces
    (got_lo, got_hi), ps = pieces_of(src, list(range(len(NAMES))), FILT, t0, t1, px)
    assert all(p.block == 1 for p in ps) and len(ps) == 2
    truth = FILT.apply(src.window(0.0, 120.0), FS)[:, int(t0 * FS):int(t1 * FS) + 1]  # a minute of context
    want = MinMaxPyramid(truth, FS).window(0.0, (t1 - t0), px)
    np.testing.assert_allclose(got_lo, want[0], atol=2e-3)
    np.testing.assert_allclose(got_hi, want[1], atol=2e-3)
    # the old way (a margin as long as the view) was off by microvolts here: the pieces are closer to the truth
    m = min(10.0, t1 - t0)
    old = FILT.apply(src.window(t0 - m, t1 + m), FS)[:, int(m * FS):int((m + t1 - t0) * FS) + 1]
    old_env = MinMaxPyramid(old, FS).window(0.0, (t1 - t0), px)
    err_old = max(np.nanmax(np.abs(o - w)[:, :-1]) for o, w in zip(old_env, want))
    err_new = max(np.nanmax(np.abs(g - w)[:, :-1]) for g, w in zip((got_lo, got_hi), want))
    assert err_new < 2e-3 < 0.1 < err_old


def model(data, **kw):
    src = ArraySource("S0", "原始", NAMES, FS, data)
    m = ViewModel({"S0": src}, NAMES, data.shape[1] / FS, **kw)
    m.gain_mode = "fixed"
    m.set_filter(highpass=0.5, lowpass=40.0)
    return m


def counting(monkeypatch):
    made = []
    real = dw.build
    monkeypatch.setattr(dw, "build", lambda src, idx, filt, matrix, k, block, spec: made.append((k, block)) or real(src, idx, filt, matrix, k, block, spec))
    return made


def test_panning_makes_only_the_pieces_that_come_into_view_and_they_are_made_ahead(monkeypatch):
    made = counting(monkeypatch)
    m = model(signal())
    m.jump_to(150.0, 30.0)
    block, length, view, around = dw.plan(m.sources["S0"], 135.0, 165.0, 600)
    pk = m.render(600, 400)
    assert pk.panes[0].layers and pk.panes[0].notice == "" and sorted(made) == sorted((k, block) for k in view)  # small: made at once, in the frame (as before)
    assert [tag[2] for tag, _ in pk.jobs] == around and around  # the pieces around it, for the worker, nearest first
    for _, fn in pk.jobs:
        fn()
    made.clear()
    for _ in range(6):  # 30 s of panning: inside pieces already made
        m.split.pan("left", 5.0)
        pk = m.render(600, 400)
        assert pk.panes[0].layers and pk.panes[0].notice == ""
    assert made == []
    store = m.__dict__["_store"]
    assert pk.jobs and all(store.get(tag) is None for tag, _ in pk.jobs) and min(tag[2] for tag, _ in pk.jobs) * length >= 165.0  # ahead of the view, before needed


def test_a_view_of_a_computed_stage_is_made_by_the_worker_drawn_meanwhile_from_what_is_there(monkeypatch):
    data = signal()
    calls = []

    def compute(a, b):
        calls.append((a, b))
        i0, i1 = int(round(a * FS)), int(round(b * FS))
        return data[:, i0:i1] * 0.5, i0 / FS

    src = ComputedSource("S5", "预览", NAMES, FS, data.shape[1] / FS, compute)
    m = ViewModel({"S5": src}, NAMES, data.shape[1] / FS)
    m.gain_mode = "fixed"
    m.jump_to(150.0, 100.0)
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "正在计算…" and pk.panes[0].layers == [] and calls == []  # nothing there yet: never in the frame (computed)
    _, _, view, _ = dw.plan(src, 100.0, 200.0, 600)
    view_jobs = [fn for tag, fn in pk.jobs if tag[2] in view]
    assert len(view_jobs) == len(view) and [tag[2] for tag, _ in pk.jobs][:len(view)] == view  # (the view's own pieces first)
    view_jobs[0]()  # one piece of the view made: it is drawn, the rest still says computing
    pk = m.render(600, 400)
    assert pk.panes[0].layers and pk.panes[0].notice == "正在计算…"
    for _, fn in pk.jobs:
        fn()
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.jobs == []
    # zoomed in four times: other pieces (finer) are needed; meanwhile the coarser ones stand in: drawn, no notice
    m.jump_to(150.0, 20.0)
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.panes[0].layers and pk.jobs
    y = pk.panes[0].layers[0]["vertices"][0][1:-1:2, 1]
    assert np.isfinite(y).all()
    # the stage's stored envelope stands in where no piece is: drawn, no notice
    from eegstudio.viewer_core.envelope import StreamingEnvelope
    env = StreamingEnvelope(len(NAMES), block=64)
    env.feed(data * 0.5)
    src.attach_stage(env.levels(), data.shape[1], "t")
    m.jump_to(330.0, 60.0)
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.panes[0].layers and pk.jobs  # (the pieces are still asked for: they are sharper)
    m.jump_to(200.0, 390.0)  # a long span: the stored envelope itself (the stage), nothing to compute
    pk = m.render(600, 400)
    assert pk.panes[0].notice == "" and pk.jobs == []


def test_two_records_of_the_same_shape_never_share_a_piece():
    a, b = signal(1), signal(2)
    m = model(a)
    m.jump_to(150.0, 20.0)
    va = m.render(600, 400).panes[0].layers[0]["vertices"]
    m2 = model(b)
    m2.__dict__["_store"] = m.__dict__["_store"]  # even with one store of pieces
    m2.jump_to(150.0, 20.0)
    vb = m2.render(600, 400).panes[0].layers[0]["vertices"]
    assert not np.array_equal(va, vb)


def test_a_stage_with_a_window_limit_is_drawn_in_pieces_never_refused():
    class Capped(ArraySource):
        max_window_s = 30.0
        cheap = False
    src = Capped("S3", "x", NAMES, FS, signal())
    m = ViewModel({"S3": src}, NAMES, 400.0)
    m.jump_to(200.0, 300.0)
    for _ in range(2):
        for _, fn in m.render(600, 400).jobs:
            fn()
    assert m.render(600, 400).panes[0].notice == ""


def test_the_store_keeps_what_was_used_last_within_its_budget():
    src = ArraySource("S0", "原始", NAMES, FS, signal())
    st = dw.Store(budget=1)
    for k in range(3):
        st.put(dw.build(src, list(range(len(NAMES))), FILT, None, k, 16, ("t",)))
    assert len(st) == 1 and st.get((("t",), 16, 2)) is not None  # (always keeps the newest)
    big = dw.Store()
    p = dw.build(src, list(range(len(NAMES))), FILT, None, 0, 16, ("t",))
    big.budget = p.nbytes * 2 + 1
    for k in range(3):
        big.put(dw.build(src, list(range(len(NAMES))), FILT, None, k, 16, ("t",)))
        big.get((("t",), 16, 0))  # piece 0 is used all the time: it stays
    assert big.get((("t",), 16, 0)) is not None and big.get((("t",), 16, 1)) is None and big.get((("t",), 16, 2)) is not None


def test_the_worker_makes_the_most_wanted_first_and_drops_what_nobody_wants():
    from eegstudio.ui.viewer_backend import Pieces
    done, order, gate = [], [], threading.Event()

    def job(name, wait=False):
        def fn():
            if wait:
                gate.wait(5)
            order.append(name)
        return fn

    pc = Pieces(1, lambda tag: done.append(tag), lambda tag, msg: done.append(("failed", tag, msg)))
    pc.want([("a", job("a", wait=True)), ("b", job("b")), ("c", job("c"))])
    time.sleep(0.2)  # "a" is being made
    pc.want([("d", job("d")), ("c", job("c"))])  # the view moved: "b" is no longer wanted, "d" first
    gate.set()
    assert pc.pool.waitForDone(5000)
    assert order == ["a", "d", "c"] and done == ["a", "d", "c"] and not pc.busy()
