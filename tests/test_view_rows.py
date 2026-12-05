"""Only the rows on screen are computed (162-198 sEEG contacts, 40-50 of them on screen): every row that is drawn must be EXACTLY what drawing all rows gave, in every
path (stored envelope, real samples with a display filter, a montage, the difference of two stages, a timeline of records that lack a row, the bad-stretch display)."""
import numpy as np
import pytest

from eegstudio.viewer_core import viewmodel as vmod
from eegstudio.viewer_core.envelope import MinMaxPyramid
from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.timeline import Timeline, TimelineSource
from eegstudio.viewer_core.viewmodel import ViewModel

FS = 500.0
N_CH = 60


def signal(n_ch=N_CH, seconds=120, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    x = np.array([30 * np.sin(2 * np.pi * (3 + 0.3 * i) * t + i) for i in range(n_ch)]) + rng.normal(0, 4, (n_ch, t.size)) + 50.0
    x[7, 20000:20040] += 900.0  # a spike: the envelope must keep it exactly
    return x.astype(np.float32)


NAMES = [f"A'{i + 1}" for i in range(N_CH)]


def model(names=NAMES, **kw):
    a, b = signal(), signal(seed=1) * 0.5
    srcs = {"S0": ArraySource("S0", "原始", names, FS, a, first_block=16), "S5": ArraySource("S5", "结果", names, FS, b, first_block=16)}
    m = ViewModel(srcs, names, 120.0, masks_raw=[dict(channel=names[25], start=30.0, end=50.0, reason="flat", status="invalid")],
                  masks_final=[dict(channel=names[25], start=30.0, end=50.0, reason="flat", status="invalid")], **kw)
    m.gain_mode = "fixed"
    return m


def full_and_culled(m, width=640, height=300):
    """The packet with every row computed (the old way) and the packet with the rows on screen only."""
    saved = vmod.ROW_MARGIN
    try:
        vmod.ROW_MARGIN = 10 ** 6
        full = m.render(width, height)
    finally:
        vmod.ROW_MARGIN = saved
    return full, m.render(width, height)


def check_same(full, culled, expect_fewer=True):
    for pf, pc in zip(full.panes, culled.panes):
        assert pf.rows == pc.rows and pf.centres == pc.centres and pf.notice == pc.notice
        assert len(pf.layers) == len(pc.layers) and pc.layers
        for lf, lc in zip(pf.layers, pc.layers):
            assert lf["rows"] == list(range(len(pf.rows)))
            if expect_fewer:
                assert 0 < len(lc["rows"]) < len(pf.rows)
            np.testing.assert_array_equal(lc["vertices"], lf["vertices"][lc["rows"]])  # bit for bit
            # every row that reaches into the plot is drawn
            row_h = pc.row_h
            on = [k for k, c in enumerate(pc.centres) if c + row_h / 2 > 0 and c - row_h / 2 < pc.v_height]
            assert set(on) <= set(lc["rows"])


@pytest.mark.parametrize("scroll", [0.0, 400.0, 10_000.0])
def test_stored_envelope_rows_on_screen_only(scroll):
    m = model()
    m.set_row_height(24)
    m.jump_to(60.0, 100.0)
    m.scroll_rows(scroll)
    check_same(*full_and_culled(m))


def test_real_samples_with_a_display_filter_and_the_bad_display():
    m = model()
    m.set_row_height(24)
    m.jump_to(40.0, 30.0)
    m.scroll_rows(24 * 20)
    m.set_filter(highpass=1.0, lowpass=40.0, notch=50.0, harmonics=True)
    for how in ("as_is", "zero", "hide"):
        m.set_bad_display(how)
        check_same(*full_and_culled(m))


def test_montage_difference_and_overlay():
    m = model(names=["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"] + NAMES[:41])
    m.set_row_height(24)
    m.jump_to(40.0, 20.0)
    m.scroll_rows(24 * 10)
    m.set_montage("average")
    check_same(*full_and_culled(m))
    m.set_montage("as_recorded")
    for mode in ("overlay", "diff"):
        m.set_mode(mode)
        check_same(*full_and_culled(m))


def test_all_rows_fit_draws_all_rows():
    m = model()
    full, culled = full_and_culled(m, height=60 * 18 + 5)
    check_same(full, culled, expect_fewer=False)
    assert culled.panes[0].layers[0]["rows"] == list(range(N_CH))


def test_timeline_of_records_that_lack_a_row():
    a, b = signal(seconds=60), signal(seconds=60, seed=2)
    names_b = [n for n in NAMES if n != "A'30"]
    tl = Timeline.build([("r1", "2026-01-01T10:00:00", 60.0), ("r2", "2026-01-01T10:01:10", 60.0)])
    parts = [(tl.segments[0], ArraySource("S0", "原始", NAMES, FS, a, first_block=16)),
             (tl.segments[1], ArraySource("S0", "原始", names_b, FS, b[[NAMES.index(n) for n in names_b]], first_block=16))]
    src = TimelineSource("S0", "原始", NAMES, tl, parts, union=True)
    rows = [3, 29, 30, 59, 0]
    for t0, t1, px in ((0.0, tl.total, 500), (50.0, 80.0, 400), (65.0, 66.0, 900)):
        lo, hi = src.envelope(t0, t1, px)
        lo_r, hi_r = src.envelope(t0, t1, px, rows)
        np.testing.assert_array_equal(lo_r, lo[rows])
        np.testing.assert_array_equal(hi_r, hi[rows])
    w = src.window(55.0, 75.0)
    np.testing.assert_array_equal(src.window(55.0, 75.0, rows), w[rows])
    m = ViewModel({"S0": src}, NAMES, tl.total, timeline=tl)
    m.gain_mode = "fixed"
    m.set_row_height(24)
    m.jump_to(60.0, 30.0)
    m.scroll_rows(24 * 22)
    check_same(*full_and_culled(m))


@pytest.mark.parametrize("dtype", [np.float32, np.int16])
def test_pyramid_rows_are_the_rows_of_the_whole(dtype):
    x = (signal() * 10).astype(dtype)
    scale = np.linspace(0.1, 0.4, N_CH) if dtype == np.int16 else None
    pyr = MinMaxPyramid(x, FS, first_block=16, scale=scale)
    rows = [40, 2, 2, 59, 17]
    for t0, t1, px in ((0.0, 120.0, 700), (10.0, 12.0, 1200), (10.0, 10.5, 900), (-5.0, 3.0, 300), (100.0, 130.0, 333)):
        lo, hi = pyr.window(t0, t1, px)
        lo_r, hi_r = pyr.window(t0, t1, px, rows)
        np.testing.assert_array_equal(lo_r, lo[rows])
        np.testing.assert_array_equal(hi_r, hi[rows])
    lo_r, hi_r = pyr.window(0.0, 1.0, 50, [])
    assert lo_r.shape == (0, 50) and hi_r.shape == (0, 50)
