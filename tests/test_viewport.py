import math

import pytest

from eegstudio.viewer_core.viewport import SplitView, Viewport, classify_wheel

FS, DUR = 250.0, 14400.0


def vp(**kw):
    return Viewport(DUR, FS, **kw)


def test_starts_on_the_whole_recording_and_clamps_range():
    v = vp()
    assert (v.t0, v.t1) == (0.0, DUR)
    v.set_range(-50, 100)  # partly outside: shifted back inside, span kept
    assert v.t0 == 0.0 and v.span == pytest.approx(150)
    v.set_range(DUR - 10, DUR + 500)
    assert v.t1 == DUR and v.span == pytest.approx(510 if 510 <= DUR else DUR)


def test_zoom_keeps_the_pointer_time_at_the_same_relative_position():
    v = vp(t0=1000, t1=1100)
    anchor = 1030.0
    frac = (anchor - v.t0) / v.span
    v.zoom_at(4.0, anchor)
    assert v.span == pytest.approx(25.0)
    assert (anchor - v.t0) / v.span == pytest.approx(frac)
    v.zoom_at(0.25, anchor)  # zoom back out
    assert v.span == pytest.approx(100.0) and v.t0 == pytest.approx(1000.0)


def test_there_is_no_fixed_zoom_limit_only_a_few_samples_and_the_whole_recording():
    v = vp(t0=500, t1=800)
    for _ in range(60):
        v.zoom_at(2.0, 650)
    assert v.span == pytest.approx(16 / FS)  # 16 samples
    for _ in range(80):
        v.zoom_at(0.5, 650)
    assert v.span == pytest.approx(DUR) and (v.t0, v.t1) == (0.0, DUR)  # far beyond the old 300 s limit


def test_zoom_near_the_edges_does_not_leave_the_recording():
    v = vp(t0=0, t1=60)
    v.zoom_at(0.5, 0.0)
    assert v.t0 == 0.0 and v.t1 == pytest.approx(120)
    v = vp(t0=DUR - 60, t1=DUR)
    v.zoom_at(0.5, DUR)
    assert v.t1 == DUR and v.span == pytest.approx(120)


def test_pan_clamps_and_preserves_the_span():
    v = vp(t0=100, t1=130)
    v.pan(-1000)
    assert (v.t0, v.span) == (0.0, pytest.approx(30))
    v.pan(1e9)
    assert v.t1 == DUR and v.span == pytest.approx(30)
    v.centre_on(5000)
    assert (v.t0 + v.t1) / 2 == pytest.approx(5000)


def test_invalid_inputs_are_rejected():
    v = vp()
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            v.zoom_at(bad, 10)
    with pytest.raises(ValueError):
        v.set_range(10, 10)
    with pytest.raises(ValueError):
        Viewport(0, FS)


def test_wheel_mapping_follows_the_agreed_rules():
    assert classify_wheel(120, ctrl=True).kind == "zoom_time" and classify_wheel(120, ctrl=True).amount > 1  # roll away = zoom in
    assert classify_wheel(-120, ctrl=True).amount < 1
    plain = classify_wheel(120)
    assert plain.kind == "scroll_vertical" and plain.amount < 0  # rolling away scrolls up (negative offset)
    assert classify_wheel(120, shift=True).kind == "pan_time"
    assert classify_wheel(120, alt=True).kind == "gain" and classify_wheel(120, alt=True).amount > 1
    swipe = classify_wheel(0, 0, 0, 40)  # precision touchpad, horizontal two-finger swipe
    assert swipe.kind == "pan_time" and swipe.amount < 0
    assert classify_wheel(0) is None and classify_wheel(0, ctrl=True) is None


def test_alt_wheel_arrives_horizontal_on_windows_and_still_changes_gain():
    # captured from a real mouse: Alt held -> angleDelta = (x=+-120, y=0)
    up, down = classify_wheel(0, 120, alt=True), classify_wheel(0, -120, alt=True)
    assert up.kind == down.kind == "gain" and up.amount > 1 > down.amount
    # Shift behaves the same way (vertical or horizontal delta both pan)
    assert classify_wheel(0, 120, shift=True).kind == "pan_time"


def test_precise_pixel_delta_is_preferred_over_angle_delta():
    a = classify_wheel(120, pixel_dy=30, ctrl=True)
    b = classify_wheel(120, ctrl=True)
    assert a.amount == pytest.approx(math.exp(0.3)) and a.amount != b.amount


def test_split_view_linked_panes_move_together_and_unlinked_ones_do_not():
    sv = SplitView(vp(t0=0, t1=100), vp(t0=0, t1=100))
    sv.zoom_at("left", 2.0, 50.0)
    assert sv.left.span == pytest.approx(50) and sv.right.span == pytest.approx(50)
    sv.set_link("time", False)
    sv.pan("left", 30.0)
    assert sv.left.t0 != sv.right.t0
    before = (sv.right.t0, sv.right.t1)
    sv.zoom_at("left", 2.0, sv.left.t0 + 5)
    assert (sv.right.t0, sv.right.t1) == before  # independent
    sv.set_link("time", True)
    sv.align("left")
    assert (sv.right.t0, sv.right.t1) == pytest.approx((sv.left.t0, sv.left.t1))


def test_split_view_cursor_and_gain_links_are_independent_switches():
    sv = SplitView(vp(), vp())
    sv.set_cursor("left", 123.0)
    assert sv.cursor == dict(left=123.0, right=123.0)
    sv.set_link("cursor", False)
    sv.set_cursor("right", 7.0)
    assert sv.cursor == dict(left=123.0, right=7.0)
    sv.scale_gain("left", 2.0)
    assert sv.gain == dict(left=2.0, right=2.0)  # gain still linked
    sv.set_link("gain", False)
    sv.scale_gain("right", 0.5)
    assert sv.gain == dict(left=2.0, right=1.0)
    with pytest.raises(KeyError):
        sv.set_link("nonsense", True)
