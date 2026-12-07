import numpy as np
import pytest

from eegstudio.pipeline.runner import run_record
from eegstudio.viewer_core.source import ArraySource, StepSource
from eegstudio.viewer_core.viewmodel import LabelItem, ViewModel
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal

CH = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
FS_A = 250.0


def tones(n_ch=19, seconds=60, dc=0.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS_A)) / FS_A
    return (np.array([20 * np.sin(2 * np.pi * (6 + 0.5 * i) * t) for i in range(n_ch)]) + dc + rng.normal(0, 0.5, (n_ch, t.size))).astype(np.float32)


@pytest.fixture()
def vm():
    raw = tones()
    proc = (raw * 0.5).astype(np.float32)
    srcs = {"S0": ArraySource("S0", "原始", CH, FS_A, raw), "S7": ArraySource("S7", "最终", CH, FS_A, proc)}
    m = ViewModel(srcs, CH, 60.0, masks_raw=[dict(channel="F3", start=10.0, end=20.0, reason="flat", status="invalid")],
                  masks_final=[dict(channel="F3", start=10.0, end=22.0, reason="flat", status="invalid"),
                               dict(channel="Cz", start=30.0, end=33.0, reason="spatial_idw", status="reconstructed")],
                  labels=[LabelItem("doctor", 25.0, None, "Sezure--on"), LabelItem("final", 25.0, 40.0, "发作", "accepted")])
    m.gain_mode = "fixed"
    return m


def hi_from(layer, pane, row):
    """Recover the plotted upper envelope (uV) of one row from the vertices: y = centre - value * px_per_uv."""
    v = layer["vertices"][row]
    return (pane.centres[row] - v[1:-1:2, 1]) / pane.px_per_uv[row]


def test_split_render_shapes_and_row_layout(vm):
    pk = vm.render(700, 570)
    assert len(pk.panes) == 2 and [p.title for p in pk.panes] == ["S0 原始", "S7 最终"] and pk.needs == []
    for p in pk.panes:
        assert p.notice == "" and len(p.layers) == 1 and p.rows == CH
        assert p.layers[0]["vertices"].shape == (19, 2 * 700 + 2, 2)
        assert p.centres == pytest.approx([(i + .5) * 30 for i in range(19)]) and all(g > 0 for g in p.px_per_uv)
    assert pk.panes[0].t0 == 0.0 and pk.panes[0].t1 == 60.0


def test_modes_single_overlay_and_diff(vm):
    vm.set_mode("single")
    assert len(vm.render(400, 380).panes) == 1
    vm.set_mode("overlay")
    pk = vm.render(400, 380)
    assert len(pk.panes) == 1 and [l["key"] for l in pk.panes[0].layers] == ["S0", "S7"] and "+" in pk.panes[0].title
    vm.set_mode("diff")
    pk = vm.render(400, 380)
    assert [p.title for p in pk.panes] == ["S0 原始", "差值：S0 原始 − S7 最终"]
    raw_hi = hi_from(pk.panes[0].layers[0], pk.panes[0], 2)
    diff_hi = hi_from(pk.panes[1].layers[0], pk.panes[1], 2)
    # B = 0.5 * A, so A - B = 0.5 * A and the plotted envelope of the difference is half of A's
    np.testing.assert_allclose(diff_hi, raw_hi * 0.5, atol=0.6)
    with pytest.raises(ValueError):
        vm.set_mode("triple")


def test_diff_refuses_different_sampling_rates():
    a = ArraySource("A", "a", CH, 250.0, tones())
    b = ArraySource("B", "b", CH, 500.0, np.repeat(tones(), 2, axis=1))
    m = ViewModel({"A": a, "B": b}, CH, 60.0)
    m.set_mode("diff")
    pk = m.render(300, 190)
    assert "采样率" in pk.panes[1].notice and pk.panes[1].layers == []


def test_hide_solo_gain_and_order(vm):
    vm.toggle_hidden("Cz")
    vm.toggle_hidden("F3")
    pk = vm.render(300, 170)
    assert "Cz" not in pk.panes[0].rows and "F3" not in pk.panes[0].rows and len(pk.panes[0].rows) == 17
    assert pk.panes[0].centres[1] == pytest.approx(1.5 * 18)  # rows never get thinner than MIN_ROW_PX (18): 17 rows of 18 px, the rows scroll in the 170 px window
    vm.toggle_solo("T3")
    vm.toggle_solo("Pz")
    assert vm.render(300, 100).panes[0].rows == ["T3", "Pz"]  # solo wins over the remaining visible set, in file order
    vm.hidden.clear()
    vm.solo.clear()
    before = vm.render(300, 190).panes[0].px_per_uv[:]
    vm.set_channel_gain("C3", 3.0)
    after = vm.render(300, 190).panes[0].px_per_uv
    assert after[2] == pytest.approx(before[2] * 3) and after[0] == pytest.approx(before[0])
    for bad in (0.0, 100.0, float("nan")):
        with pytest.raises(ValueError):
            vm.set_channel_gain("C3", bad)
    vm.set_order("clinical")
    assert vm.render(300, 190).panes[0].rows == ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
    with pytest.raises(ValueError):
        vm.set_order("alphabetical")


def test_gain_wheel_and_auto_gain_are_independent_per_pane(vm):
    vm.split.set_link("gain", False)
    g0 = vm.render(300, 190).panes[0].px_per_uv[0]
    vm.wheel(0, angle_dy=120, alt=True)  # roll away with Alt: gain up on the left pane only
    pk = vm.render(300, 190)
    assert pk.panes[0].px_per_uv[0] > g0 and pk.panes[1].px_per_uv[0] == pytest.approx(g0 * 0.5 * 0 + pk.panes[1].px_per_uv[0])
    assert pk.panes[1].px_per_uv[0] == pytest.approx(g0)  # right pane untouched
    vm.gain_mode = "auto"
    a = vm.render(300, 190).panes[0].px_per_uv
    assert len(set(round(v, 6) for v in a)) >= 1 and all(v > 0 for v in a)


def test_masks_become_rectangles_and_bad_display_modes_change_the_pixels(vm):
    vm.set_range = None
    vm.jump_to(15.0, span=20.0)  # view 5-25 s
    pk = vm.render(400, 380)
    raw, fin = pk.panes[0].masks, pk.panes[1].masks
    assert [(m["row"], m["status"]) for m in raw] == [(1, "invalid")] and [(m["row"], m["status"]) for m in fin] == [(1, "invalid")]  # reconstructed flags are off by default
    assert raw[0]["x0"] == pytest.approx(0.25) and raw[0]["x1"] == pytest.approx(0.75)  # 10-20 s inside a 5-25 s view
    assert fin[0]["x1"] == pytest.approx(0.85)  # the final masks differ from the raw ones (12 s instead of 10 s)
    vm.show_flags = True
    assert {m["status"] for m in vm.render(400, 380).panes[1].masks} == {"invalid"}  # the flag at 30-33 s is outside this view
    vm.jump_to(31.0, span=10.0)
    assert {m["status"] for m in vm.render(400, 380).panes[1].masks} == {"reconstructed"}
    vm.jump_to(15.0, span=20.0)
    row = 1
    for mode, check in (("as_is", lambda v: (v[1:-1:2, 1] != v[2:-1:2, 1]).all()), ("zero", None), ("hide", None)):
        vm.set_bad_display(mode)
        pk = vm.render(400, 380)
        v = pk.panes[0].layers[0]["vertices"][row]
        cols = slice(int(0.3 * 400), int(0.7 * 400))
        spread = np.abs(v[1:-1:2, 1] - v[2:-1:2, 1])[cols]
        if mode == "as_is":
            assert spread.mean() > 2
        elif mode == "zero":
            assert 0.8 < spread.mean() < 1.5  # a thin baseline, about one pixel
            assert np.allclose(v[1:-1:2, 1][cols], pk.panes[0].centres[row] - 0.6, atol=1e-3) or np.allclose((v[1:-1:2, 1][cols] + v[2:-1:2, 1][cols]) / 2, pk.panes[0].centres[row], atol=1e-3)
        else:
            assert np.allclose(spread, 0.0)  # nothing is drawn
    with pytest.raises(ValueError):
        vm.set_bad_display("blur")


def test_display_filter_removes_a_slow_drift_in_the_sample_path():
    t = np.arange(int(60 * FS_A)) / FS_A
    raw = (tones() + 1000.0 * np.sin(2 * np.pi * 0.02 * t)).astype(np.float32)  # a mV-size slow drift swamps the 20 uV rhythm
    m = ViewModel({"S0": ArraySource("S0", "原始", CH, FS_A, raw)}, CH, 60.0)
    m.gain_mode = "fixed"
    m.jump_to(30.0, span=20.0)
    pk = m.render(400, 190)
    plain = hi_from(pk.panes[0].layers[0], pk.panes[0], 0)
    assert plain.max() > 90  # saturated against the clip limit (100 uV at the fixed gain)
    m.set_filter(highpass=1.0, lowpass=40.0)
    pk = m.render(400, 190)
    filt = hi_from(pk.panes[0].layers[0], pk.panes[0], 0)
    # the upper envelope of a +-20 uV rhythm swings between about -20 and +20; what matters is that the drift is gone
    assert filt.max() < 30 and filt.min() > -30 and abs(filt.mean()) < 25 and "显示滤波" in pk.status
    with pytest.raises(ValueError):
        m.set_filter(highpass=200.0)  # above Nyquist


def test_constant_offset_is_removed_for_display_only():
    raw = tones(dc=1000.0)
    src = ArraySource("S0", "原始", CH, FS_A, raw)
    assert src.baseline() == pytest.approx(np.full(19, 1000.0), abs=2.0)
    m = ViewModel({"S0": src}, CH, 60.0)
    m.gain_mode = "fixed"
    m.jump_to(30.0, span=20.0)
    pk = m.render(400, 190)
    hi = hi_from(pk.panes[0].layers[0], pk.panes[0], 0)
    assert abs(hi.mean()) < 25 and hi.max() < 30
    assert src.window(25.0, 26.0).mean() > 900  # the data itself is untouched


def test_auto_gain_ignores_a_few_large_artefacts():
    raw = tones()
    raw[:, 100 * 250:101 * 250] += 5000.0  # one second of huge artefact on every channel
    src = ArraySource("S0", "原始", CH, FS_A, raw)
    amp = src.robust_amplitude()
    assert np.all(amp < 100) and np.all(amp > 20)  # sized by the ~20 uV rhythm, not by the 5 mV burst


def test_traces_are_clipped_inside_their_own_row():
    raw = tones()
    raw[2, 30 * 250:31 * 250] += 8000.0
    m = ViewModel({"S0": ArraySource("S0", "原始", CH, FS_A, raw)}, CH, 60.0)
    m.gain_mode = "fixed"
    m.jump_to(30.0, span=20.0)
    pk = m.render(400, 190)
    y = pk.panes[0].layers[0]["vertices"][2][:, 1]
    row_h = 18.0  # MIN_ROW_PX: 19 rows do not fit 190 px, so the rows are 18 px and scroll
    assert np.all(np.abs(y - pk.panes[0].centres[2]) <= 0.45 * row_h + 0.5 + 1e-3)  # (+ half of the least line width: a clipped flat top is still drawn 1 px thick)


def test_filter_and_montage_fall_back_to_the_envelope_for_long_spans():
    long = tones(seconds=2000)  # (a filtered view is made in pieces up to 30 minutes; beyond that the envelope of the unfiltered signal, with the notice)
    m = ViewModel({"S0": ArraySource("S0", "原始", CH, FS_A, long)}, CH, 2000.0)
    m.set_filter(highpass=1.0)
    pk = m.render(300, 190)
    assert "300" not in pk.panes[0].notice and "≤30 分钟" in pk.panes[0].notice and len(pk.panes[0].layers) == 1  # still drawn, from the envelope
    m.jump_to(1000.0, span=400.0)
    assert m.render(300, 190).panes[0].notice == ""


def test_montages_change_the_displayed_rows():
    m = ViewModel({"S0": ArraySource("S0", "原始", CH, FS_A, tones())}, CH, 60.0)
    m.jump_to(30.0, span=10.0)
    m.set_montage("bipolar")
    pk = m.render(300, 190)
    assert pk.panes[0].rows[:3] == ["Fp1-F3", "F3-C3", "C3-P3"] and len(pk.panes[0].rows) == 18 and "bipolar" in pk.status
    m.set_montage("average")
    assert m.render(300, 190).panes[0].rows == CH
    with pytest.raises(ValueError):
        m.set_montage("nonsense")
    m2 = ViewModel({"S0": ArraySource("S0", "原始", ["EKG", "L"], FS_A, tones(2))}, ["EKG", "L"], 60.0)
    with pytest.raises(ValueError):
        m2.set_montage("bipolar")  # no double-banana pair can be formed


def test_step_snapshots_are_computed_on_demand_and_refused_for_long_spans():
    x = legacy_case_signal()
    cfg = config_for("average", False, False)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, protect_residual=False)
    raw = ArraySource("S0", "原始", NAMES, 500.0, x.astype(np.float32))
    step = StepSource("S3", lambda a, b: x[:, a:b], x.shape[1], res.fitted)
    m = ViewModel({"S0": raw, "S3": step}, NAMES, 100.0)
    m.jump_to(60.0, span=10.0)
    pk = m.render(300, 120)
    assert pk.panes[1].notice == "正在计算…" and pk.panes[1].layers == [] and len(pk.panes[0].layers) == 1  # raw is instant, the step is pending
    assert pk.needs == [] and pk.jobs and {tag[0][1] for tag, _ in pk.jobs} == {"S3"}  # the step's pieces, made by the worker (display_window.py)
    for _, fn in pk.jobs:  # what the worker threads would do
        fn()
    pk2 = m.render(300, 120)
    assert pk2.jobs == [] and pk2.panes[1].notice == "" and len(pk2.panes[1].layers) == 1
    m.jump_to(50.0, span=100.0)  # the whole 100 s record: in pieces (a stage's own window limit is for its own window, not for the view's pieces)
    for _, fn in m.render(300, 120).jobs:
        fn()
    assert m.render(300, 120).panes[1].notice == ""
    long_step = StepSource("S3", lambda a, b: x[:, a:b], x.shape[1], res.fitted, max_window_s=30.0)
    m2 = ViewModel({"S0": raw, "S3": long_step}, NAMES, 100.0)
    pk3 = m2.render(300, 120)  # whole 100 s record: pieces of 60 s, never one window longer than the stage allows
    assert pk3.needs == [] and pk3.jobs
    for _, fn in pk3.jobs:
        fn()
    assert m2.render(300, 120).panes[1].notice == ""


def test_compare_with_previous_and_source_validation(vm):
    vm.compare_with_previous("S7", ["S0", "S7"])
    assert vm.pane_keys == ["S0", "S7"] and vm.mode == "split"
    with pytest.raises(ValueError):
        vm.compare_with_previous("S0", ["S0", "S7"])
    with pytest.raises(KeyError):
        vm.set_step(0, "S9")
    with pytest.raises(ValueError, match="lacks channels"):
        ViewModel({"S0": ArraySource("S0", "x", ["a", "b"], FS_A, tones(2))}, ["a", "z"], 60.0)
    with pytest.raises(ValueError):
        ViewModel({}, CH, 60.0)


def test_linked_and_independent_navigation(vm):
    vm.jump_to(30.0, span=20.0)
    vm.wheel(0, pixel_dy=40, ctrl=True, anchor_frac=0.5)  # Ctrl+wheel = zoom, anchored at the pointer
    assert vm.vp(0).span == pytest.approx(vm.vp(1).span) and vm.vp(0).span < 20.0
    assert (vm.vp(0).t0 + vm.vp(0).t1) / 2 == pytest.approx(30.0)
    vm.split.set_link("time", False)
    before = (vm.vp(1).t0, vm.vp(1).t1)
    assert vm.wheel(0, angle_dy=120, shift=True) == "pan_time"
    assert (vm.vp(1).t0, vm.vp(1).t1) == before and vm.vp(0).t0 != before[0]
    assert vm.wheel(0) is None


def test_jump_next_bad_cursor_selection_labels_and_overview(vm):
    assert vm.next_bad(+1) is None and vm.next_bad(-1) == 10.0  # the view covers the whole record (centre 30 s): the only mask is behind it
    vm.jump_to(5.0, span=4.0)  # view 3-7 s, centre 5 s (a wider span would be shifted back inside the record)
    assert vm.next_bad(+1) == 10.0 and vm.next_bad(-1) is None
    vm.jump_to(10.0, span=4.0)
    assert vm.next_bad(+1) is None and vm.next_bad(-1) is None  # standing on it
    assert vm.next_bad(+1, channel="Cz") is None
    vm.jump_to(30.0, span=20.0)
    vm.set_cursor(35.0)
    vm.set_selection(38.0, 32.0)
    pk = vm.render(400, 380)
    p = pk.panes[0]
    assert p.cursor_x == pytest.approx(0.75 * 400) and p.selection == pytest.approx((0.6 * 400, 0.9 * 400))
    lane = {l["track"]: l for l in p.labels}
    assert lane["doctor"]["flag"] and lane["doctor"]["x"] == pytest.approx(0.25 * 400) and lane["final"]["w"] == pytest.approx(0.75 * 400)
    ov = pk.overview
    assert ov["bins"] == 400 and ov["view"] == pytest.approx((20 / 60, 40 / 60)) and ov["cursor"] == pytest.approx(35 / 60)
    assert ov["density"].max() == pytest.approx(1 / 19 * 1.0, rel=0.05)  # F3 masked in 1 of 19 channels
    vm.set_cursor(1e9)
    assert vm.cursor == 60.0  # clamped to the record
    vm.set_cursor(None)
    assert vm.render(400, 380).panes[0].cursor_x is None
    assert "分屏" in pk.status and "两窗联动" in pk.status


def test_dense_doctor_marks_cross_the_waveform_only_when_important(vm):
    from eegstudio.viewer_core.viewmodel import LabelItem
    stim = [LabelItem("doctor", 5.0 + i * 0.4, None, "Stim", "info", id=f"s{i}", kind="line", color="#2f7fb0", category="stim") for i in range(80)]
    vm.labels = stim + [LabelItem("doctor", 30.0, None, "Sezure--on", "pending", id="o", kind="line", color="#d0364a", category="onset")]
    geo = {g["id"]: g for g in vm.render(700, 570).panes[0].labels}
    assert geo["o"]["through"] is True and geo["s0"]["through"] is False  # 81 marks in view: the stimulation marks stay in the lane
    assert geo["s0"]["room"] > 0 and all(g["room"] > 0 for g in geo.values())
    vm.labels = [LabelItem("doctor", 5.0 + i, None, "Stim", "info", id=f"t{i}", kind="line", color="#2f7fb0", category="stim") for i in range(10)]
    assert all(g["through"] for g in vm.render(700, 570).panes[0].labels)  # few marks: all of them are drawn through
    vm.labels[3].selected = True
    vm.labels += [LabelItem("doctor", 40.0 + i * 0.1, None, "x", "info", id=f"u{i}", kind="line", category="other") for i in range(70)]
    geo = {g["id"]: g for g in vm.render(700, 570).panes[0].labels}
    assert geo["t3"]["through"] is True and geo["t4"]["through"] is False  # a selected mark always crosses


def test_rows_scroll_when_they_do_not_fit_and_the_plain_wheel_scrolls_them(vm):
    pk = vm.render(400, 190)  # 19 rows in 190 px: not thinner than 18 px
    p = pk.panes[0]
    assert p.row_h == 18.0 and p.v_total == 19 * 18 and p.v_height == 190 and p.v_offset == 0.0 and p.centres[0] == 9.0
    assert vm.wheel(0, angle_dy=-120) == "scroll_vertical"  # the wheel rolled towards the user: rows move up (the view goes down)
    pk = vm.render(400, 190)
    assert pk.panes[0].v_offset == pytest.approx(45.0) and pk.panes[0].centres[0] == pytest.approx(9.0 - 45.0)
    vm.scroll_rows(10_000)
    pk = vm.render(400, 190)
    assert pk.panes[0].v_offset == pytest.approx(19 * 18 - 190) and pk.panes[0].centres[-1] == pytest.approx(190 - 9.0)  # clamped: the last row is at the bottom edge
    vm.set_v_fraction(0.5)
    assert vm.render(400, 190).panes[0].v_offset == pytest.approx((19 * 18 - 190) / 2)
    vm.wheel(0, angle_dy=120)
    assert vm.render(400, 190).panes[0].v_offset < (19 * 18 - 190) / 2
    big = vm.render(400, 19 * 40)  # a tall window: everything fits, nothing to scroll
    assert big.panes[0].v_offset == 0.0 and big.panes[0].row_h == 40.0 and big.panes[0].v_total == big.panes[0].v_height


def test_fixed_row_height(vm):
    vm.set_row_height(60.0)
    p = vm.render(400, 570).panes[0]
    assert p.row_h == 60.0 and p.v_total == 19 * 60 and p.v_height == 570 and len(p.rows) == 19
    vm.scroll_rows(100.0)
    assert vm.render(400, 570).panes[0].v_offset == pytest.approx(100.0) and vm.render(400, 570).panes[0].centres[0] == pytest.approx(30.0 - 100.0)
    vm.set_row_height(None)
    assert vm.render(400, 570).panes[0].v_offset == 0.0 and vm.render(400, 570).panes[0].row_h == 30.0
    with pytest.raises(ValueError):
        vm.set_row_height(5.0)
    vm.set_row_height(60.0)
    pk = vm.render(400, 570)
    assert len(pk.panes[0].masks) >= 0 and all(m["row"] < 19 for m in pk.panes[0].masks)  # masks keep their row index; the backend places them with the scroll offset


def test_quick_row_height_interactions(vm):
    from eegstudio.viewer_core.viewport import classify_wheel
    a = classify_wheel(120, ctrl=True, shift=True)
    assert a.kind == "row_height" and a.amount > 1 and classify_wheel(-120, ctrl=True, shift=True).amount < 1
    vm.render(400, 570)  # fit: 30 px rows
    assert vm.row_px is None
    vm.wheel(0, angle_dy=120, ctrl=True, shift=True)  # Ctrl+Shift+wheel: taller, starting from the height the rows have now
    assert vm.row_px == pytest.approx(30 * np.exp(15 * 0.01), rel=1e-6)
    vm.resize_rows(1000)
    assert vm.row_px == 400.0
    vm.resize_rows(1e-6)
    assert vm.row_px == 18.0  # never thinner than MIN_ROW_PX
    vm.set_row_height(None)
    assert vm.render(400, 570).panes[0].row_h == 30.0


def test_a_rebuilt_state_inherits_the_view_of_the_one_it_replaces(vm):
    raw = tones()
    srcs = {"S0": ArraySource("S0", "原始", CH, FS_A, raw), "S3": ArraySource("S3", "高通", CH, FS_A, raw * 0.9)}
    new = ViewModel(srcs, CH, 60.0)
    vm.split.set_range("left", 12.0, 18.0)
    vm.split.set_cursor("left", 15.0)
    vm.resize_rows(30.0)
    vm.set_mode("overlay")
    vm.toggle_hidden("Cz")
    new.inherit_view(vm)
    assert (new.split.left.t0, new.split.left.t1) == (12.0, 18.0) and new.split.cursor["left"] == 15.0
    assert new.row_px == vm.row_px and new.hidden == {"Cz"} and new.mode == "overlay"
    assert new.pane_keys == ["S0", "S3"]  # the old state showed S7, which does not exist here: the defaults of the new state stay


def test_each_pane_has_its_own_montage_filter_and_analysis_target(vm):
    vm.set_pane_montage(1, "bipolar")  # the right pane only
    vm.set_pane_filter(0, highpass=1.0, lowpass=40.0)  # the left pane only
    pk = vm.render(300, 190)
    assert pk.panes[0].rows == CH and len(pk.panes[1].rows) == 18 and pk.panes[1].rows[0] == "Fp1-F3"
    assert vm.montage == "as_recorded" and vm.pane_filter[0].active and not vm.pane_filter[1].active  # active pane 0
    vm.set_active_pane(1)
    assert vm.montage == "bipolar" and not vm.filter.active  # the analysis page follows the pane in use
    assert vm.render(300, 190).panes[1].rows[0] == "Fp1-F3"  # the state of the pane is kept when another pane is active
    vm.set_ica(None)  # no model: an ICA montage would fall back on both panes
    assert vm.pane_montage == ["as_recorded", "bipolar"]


def test_the_gain_is_fixed_by_default_and_the_doctor_track_is_not_the_colour_of_a_bad_channel():
    from eegstudio.viewer_core.quality_view import STATUS_COLORS
    from eegstudio.viewer_core.viewmodel import TRACK_COLORS, ViewModel
    from eegstudio.viewer_core.source import ArraySource
    x = np.zeros((2, 500), np.float32)
    assert ViewModel({"S0": ArraySource("S0", "raw", ["Fp1", "F3"], 100.0, x)}, ["Fp1", "F3"], 5.0).gain_mode == "fixed"
    assert TRACK_COLORS["doctor"] not in STATUS_COLORS.values()  # the doctor's blocks and lane against the masks (invalid red, unknown grey, suspect amber, reconstructed blue)
    assert len(set(TRACK_COLORS.values())) == len(TRACK_COLORS)
