"""Timeline: records of one patient in time order with capped gaps, clock ticks, bands, typed clock times, and the composite source."""
import numpy as np
import pytest

from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.timeline import GAP_CAP, Timeline, TimelineSource, shift_masks

CH = ["Fp1", "F3", "C3"]


def tl():
    # given out of order on purpose; B follows A directly (A ends 10:01:40), C starts 2 days later, D has no clock
    return Timeline.build([("C", "2025-12-03T09:00:00", 50.0), ("A", "2025-12-01T10:00:00", 100.0), ("B", "2025-12-01T10:01:40", 60.0), ("D", "", 20.0)])


def test_records_are_put_in_time_order_and_long_gaps_are_capped():
    t = tl()
    assert [s.id for s in t.segments] == ["A", "B", "C", "D"]
    a, b, c, d = t.segments
    assert a.offset == 0 and b.offset == 100.0 and b.end == 160.0  # contiguous: no gap at all
    assert c.offset == pytest.approx(160.0 + GAP_CAP) and c.end == pytest.approx(240.0)  # two days compressed to the cap
    assert d.offset == pytest.approx(c.end + GAP_CAP)  # unknown clock: a gap of unknown size
    assert [(g.t0, g.t1) for g in t.gaps] == [(160.0, 160.0 + GAP_CAP), (240.0, 240.0 + GAP_CAP)]
    assert t.gaps[0].real == pytest.approx(169040.0)  # 12-01 10:02:40 (end of B) to 12-03 09:00:00
    assert t.total == d.end


def test_a_small_gap_is_true_size_and_an_overlap_has_none():
    t = Timeline.build([("A", "2025-12-01T10:00:00", 100.0), ("B", "2025-12-01T10:01:50", 10.0), ("C", "2025-12-01T10:01:55", 10.0)])
    a, b, c = t.segments
    assert b.offset == pytest.approx(110.0) and t.gaps[0].real == pytest.approx(10.0)  # 10 s really passed between A and B
    assert c.offset == pytest.approx(b.end) and len(t.gaps) == 1  # overlapping records follow each other with no gap drawn ...
    assert t.overlaps == [("B", "C", 5.0)]  # ... but the overlap is recorded, to be said on the page
    assert [x["label"] for x in t.bands(0, t.total) if x["kind"] == "gap"] == ["间隔 10 秒"]


def test_locate_and_clock_text():
    t = tl()
    s, rt = t.locate(130.0)
    assert s.id == "B" and rt == pytest.approx(30.0)
    assert t.clock_text(130.0) == "2025-12-01 10:02:10.0"
    assert t.locate(170.0)[0] is None and "间隔" in t.clock_text(170.0)
    assert t.record_text(130.0) == "B +0:00:30"
    assert t.nearest(170.0).id in ("B", "C")
    d = t.segments[3]
    assert t.clock_text(d.offset + 5) == "+0:00:05" and t.to_time("B", 30.0) == pytest.approx(130.0)
    assert t.step_record(130.0, 1).id == "C" and t.step_record(130.0, -1).id == "A" and t.step_record(0.0, -1) is None


def test_ticks_are_at_round_clock_times_and_carry_the_date_where_it_helps():
    t = Timeline.build([("A", "2025-12-01T23:58:30", 600.0)])
    ticks = t.ticks(0, 300, target=4)  # a 60 s step; the record's own start is labelled at 0
    assert [x["label"] for x in ticks][:4] == ["12-01 23:58:30", "12-01 23:59", "12-02 00:00", "00:01"]  # a new date shows when midnight passes
    assert [x["t"] for x in ticks][:4] == [0.0, 30.0, 90.0, 150.0]
    coarse = t.ticks(0, 600, target=4)  # 120 s step
    assert [x["label"] for x in coarse][:3] == ["12-01 23:58:30", "12-02 00:00", "00:02"]
    fine = t.ticks(40, 50, target=10)  # 1 s step (the record starts before the view: no start label)
    assert [x["label"] for x in fine][:3] == ["12-01 23:59:10", "23:59:11", "23:59:12"] and [x["t"] for x in fine][:3] == [40.0, 41.0, 42.0]
    sub = t.ticks(40.0, 41.0, target=10)  # 0.1 s step
    assert [x["label"] for x in sub][:3] == ["12-01 23:59:10.0", "23:59:10.1", "23:59:10.2"]
    assert all(abs(x["t"] * 10 - round(x["t"] * 10)) < 1e-9 for x in sub)
    clockless = Timeline.build([("D", "", 100.0)]).ticks(0, 100)
    assert clockless[0]["label"] == "0:00:00" and all("-" not in x["label"] for x in clockless)
    short = Timeline.build([("A", "2025-12-01T10:00:00", 600.0), ("B", "2025-12-01T10:30:07", 25.0)])  # B contains no round minute at all
    labels = [x["label"] for x in short.ticks(0.0, short.total, target=3)]
    assert "12-01 10:30:07" in labels  # but its start is labelled


def test_ticks_cover_each_record_in_the_view_and_skip_the_gap():
    t = tl()
    ticks = t.ticks(90.0, 200.0, target=8)
    ts = [x["t"] for x in ticks]
    assert min(ts) >= 90.0 and max(ts) <= 200.0
    assert not any(160.0 < x < 160.0 + GAP_CAP for x in ts)  # nothing is labelled inside a gap
    assert any(x["label"].startswith("12-03") for x in ticks) and ticks[0]["label"].startswith("12-01")  # each record starts with its own date


def test_bands_name_records_and_gaps_clipped_to_the_view():
    t = tl()
    b = t.bands(90.0, 175.0)
    assert [(x["kind"], x["label"]) for x in b] == [("record", "A"), ("record", "B"), ("gap", "间隔 2.0 天")]
    assert b[0]["t0"] == 90.0 and b[0]["t1"] == 100.0 and not b[0]["whole"] and b[2]["t1"] == 175.0


def test_typed_clock_times():
    t = tl()
    assert t.find_clock("10:02:10") == pytest.approx(130.0)
    assert t.find_clock("10:00") == pytest.approx(0.0)
    assert t.find_clock("2025-12-03 09:00:20") == pytest.approx(t.segment("C").offset + 20.0)
    assert t.find_clock("12-03 09:00:20") == pytest.approx(t.segment("C").offset + 20.0)
    assert t.find_clock("09:00:20") == pytest.approx(t.segment("C").offset + 20.0)  # a time of day only: the first record that has it
    assert t.find_clock("03:00") is None and t.find_clock("nonsense") is None and t.find_clock("25:00") is None and t.find_clock("") is None
    assert t.find_clock("12-02 09:00:20") is None  # no record covers that day


def test_a_record_that_passes_midnight_answers_to_both_dates():
    t = Timeline.build([("N", "2025-12-01T23:50:00", 1200.0)])
    assert t.find_clock("00:05") == pytest.approx(900.0) and t.find_clock("12-02 00:05") == pytest.approx(900.0)
    assert t.find_clock("12-01 00:05") is None


def test_masks_are_shifted_into_timeline_time():
    m = [dict(channel="C3", start=1.0, end=2.0, status="invalid")]
    assert shift_masks(m, 100.0) == [dict(channel="C3", start=101.0, end=102.0, status="invalid")] and m[0]["start"] == 1.0


def make_source(key, seconds, fs, offset_value, names=CH):
    x = np.full((len(names), int(seconds * fs)), offset_value, np.float32)
    x += np.arange(x.shape[1], dtype=np.float32)[None, :] * 0.0
    return ArraySource(key, "步骤", names, fs, x)


def test_composite_source_has_data_where_records_are_and_nan_in_gaps():
    t = Timeline.build([("A", "2025-12-01T10:00:00", 60.0), ("B", "2025-12-01T10:02:00", 60.0)])  # a real 60 s gap, capped to 30
    a, gap, b = t.segments[0], t.gaps[0], t.segments[1]
    assert (gap.t0, gap.t1) == (60.0, 60.0 + GAP_CAP) and b.offset == 60.0 + GAP_CAP
    src = TimelineSource("S7", "最终", CH, t, [(a, make_source("S7", 60, 250.0, 1.0)), (b, make_source("S7", 60, 250.0, 5.0))])
    assert src.duration == t.total and src.fs == 250.0 and src.uses_pyramid
    w = src.window(55.0, 125.0)
    assert w.shape == (3, 70 * 250)
    assert np.all(w[:, : 5 * 250] == 1.0)  # the end of A
    assert np.all(np.isnan(w[:, 5 * 250: 35 * 250]))  # the gap
    assert np.all(w[:, 35 * 250:] == 5.0)  # B (it runs to 150 s, the view ends at 125 s)
    lo, hi = src.envelope(0.0, t.total, 300)
    assert lo.shape == (3, 300) and np.nanmin(lo) == 1.0 and np.nanmax(hi) == 5.0
    gap_cols = slice(int(60 / t.total * 300) + 2, int((60 + GAP_CAP) / t.total * 300) - 2)
    assert np.all(np.isnan(lo[:, gap_cols])) and np.all(np.isnan(hi[:, gap_cols]))
    assert src.baseline().shape == (3,) and src.robust_amplitude().shape == (3,)


def test_composite_with_a_missing_stage_and_mixed_rates_and_channel_subsets():
    t = Timeline.build([("A", "2025-12-01T10:00:00", 10.0), ("B", "2025-12-01T10:00:10", 10.0), ("C", "2025-12-01T10:00:20", 10.0)])
    parts = [(t.segments[0], make_source("S0", 10, 100.0, 1.0)), (t.segments[1], make_source("S0", 10, 400.0, 2.0, names=["C3", "Fp1", "F3", "O1"])), (t.segments[2], None)]
    src = TimelineSource("S0", "原始", CH, t, parts)
    assert src.fs == 400.0  # the highest rate; the slower record is repeated up to it
    w = src.window(0.0, 30.0)
    assert w.shape == (3, 30 * 400)
    assert np.all(w[:, : 10 * 400] == 1.0) and np.all(w[:, 10 * 400: 20 * 400] == 2.0) and np.all(np.isnan(w[:, 20 * 400:]))
    assert [src.names[i] for i in range(3)] == CH
    with pytest.raises(ValueError):
        TimelineSource("S4", "x", CH, t, [(s, None) for s in t.segments])


def test_composite_of_step_sources_waits_for_every_part_it_overlaps():
    class Slow(ArraySource):
        uses_pyramid = False
        max_window_s = 330.0

        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.prepared = []
            self.is_ready = False

        def ready(self, t0, t1, need_samples=False):
            return self.is_ready

        def prepare(self, t0, t1):
            self.prepared.append((t0, t1))
            self.is_ready = True

    t = Timeline.build([("A", "2025-12-01T10:00:00", 60.0), ("B", "2025-12-01T10:01:00", 60.0)])
    sa, sb = Slow("S3", "x", CH, 250.0, np.zeros((3, 60 * 250), np.float32)), Slow("S3", "x", CH, 250.0, np.zeros((3, 60 * 250), np.float32))
    src = TimelineSource("S3", "x", CH, t, [(t.segments[0], sa), (t.segments[1], sb)])
    assert not src.uses_pyramid and src.max_window_s == 330.0
    assert not src.ready(50.0, 70.0, True)
    src.prepare(50.0, 70.0)
    assert sa.prepared == [(50.0, 60.0)] and sb.prepared == [(0.0, 10.0)] and src.ready(50.0, 70.0, True)  # each record is asked for its own part, in its own time
    src.prepare(0.0, 5.0)
    assert len(sa.prepared) == 2 and len(sb.prepared) == 1  # B is not involved in a view that does not reach it


def test_labels_that_would_overlap_are_left_out_record_starts_first():
    t = Timeline.build([(f"R{i}", f"2025-12-01T{8 + i}:00:07", 600.0) for i in range(12)])
    crowded = t.ticks(0, t.total, target=40, px=300)  # 12 record starts in 300 px do not fit
    xs = sorted((k["t"] / t.total * 300, 6.3 * len(k["label"]) + 10) for k in crowded)
    assert all(a + w <= b + 1e-6 for (a, w), (b, _) in zip(xs, xs[1:]))  # no two labels overlap
    assert 0 < sum(1 for k in crowded if k.get("start")) < 12
    roomy = t.ticks(0, 600.0, target=6, px=900)  # one record, plenty of room: the start and the round times
    assert roomy[0].get("start") and len(roomy) >= 3


def test_shifting_masks_moves_both_starts():
    ms = [dict(channel="Fp1", start=2.0, end=5.0, gate_start=3.0, reason="flat", status="invalid"), dict(channel="F3", start=7.0, end=8.0, reason="flat", status="invalid")]
    out = shift_masks(ms, 100.0)
    assert (out[0]["start"], out[0]["end"], out[0]["gate_start"]) == (102.0, 105.0, 103.0) and "gate_start" not in out[1] and ms[0]["start"] == 2.0
