"""Step ①'s picture of the whole timeline (``seeg/overview.py``, 2026-12-08): one contact's coarse time-frequency picture over every record, from the aids, with the
evidence lanes of step ① under it (the neighbour correlation, the gain against the shaft's median; flagged segments coloured, the stimulation left out); a shaft as
stacked strips; each record with its own clock; a click mapped back to the record, the moment and the contact."""
import numpy as np
import pytest

from eegstudio.seeg import overview as ov
from eegstudio.seeg.prep import SeegGroupSession
from seegfile import write_seeg_record
from test_seeg_negative_gain import FS, NAMES, shaft_signal

SEC = 300


@pytest.fixture(scope="module")
def timeline(tmp_path_factory):
    """Two records of the patient: A'3 fits no neighbour (noise of its own), B'3 is wired the wrong way round; P2 has a stimulation of H'1-H'2 at 100-105 s."""
    w = tmp_path_factory.mktemp("tl")
    stim = [dict(start=100.0, end=105.0, contacts=["H'1", "H'2"], ma=1.0, text="Stim Start H'1-H'2 1.0 mA", reset_on=None)]
    for rid, seed, start, st in (("P1", 1, "2026-01-01T10:00:00", None), ("P2", 2, "2026-01-01T11:00:00", stim)):
        x = shaft_signal(SEC, seed=seed, invert=("B'3",))
        x[NAMES.index("A'3")] = 150 + 80 * np.random.default_rng(seed + 10).standard_normal(x.shape[1])
        write_seeg_record(w / "records_seeg", rid, fs=FS, seconds=SEC, signal_uv=x, names=NAMES, start_local=start, stim=st, seed=seed)
    g = SeegGroupSession(w, w / "records_seeg", "p1", "tester", jobs=1)
    assert ov.parts_of(g) == []  # (no aids yet: nothing to draw)
    g.ensure_working()
    c = g.corr_assessment()
    return g, ov.parts_of(g), {it.id: it for it in c["items"]}


def colour_at(img, y, x):
    return tuple(int(v) for v in img[y, x])


def test_one_contacts_picture_over_every_record_with_its_evidence(timeline):
    g, parts, corr = timeline
    assert [p.rid for p in parts] == ["P1", "P2"] and parts[0].nbcorr is not None and parts[0].shgain is not None
    lo, hi = ov.colour_range(parts)
    img, lay = ov.render_contact(parts, "A'3", width=600, tf_h=100, lo=lo, hi=hi, corr=corr)
    assert img.shape == (lay["height"], 600, 3) and img.dtype == np.uint8 and lay["kind"] == "contact" and lay["name"] == "A'3"
    (a0, a1), (b0, b1) = [(r["x0"], r["x1"]) for r in lay["records"]]
    assert a0 == 0 and b0 == a1 + ov.GAP and b1 == 600 and abs((a1 - a0) - (b1 - b0)) <= 1  # (two records of the same length, side by side)
    corr_lane, gain_lane = (next(ln for ln in lay["lanes"] if ln["key"] == k) for k in ("corr", "gain"))
    assert corr_lane["y"] >= lay["tf_h"] and gain_lane["y"] > corr_lane["y"] and lay["fticks"] and all(0 <= t["y"] <= lay["tf_h"] for t in lay["fticks"])
    # A'3 fits no neighbour: its correlation lane is red where step ① counted it (most of the time)
    yc = corr_lane["y"] + 2
    red = [colour_at(img, yc, x) == ov.COLORS["low"] for x in range(a0, a1)]
    assert sum(red) > 0.6 * (a1 - a0) and len(corr["P1"].low["A'3"]) > 0
    # a healthy contact: no red; the inverted B'3: its gain lane purple
    img2, lay2 = ov.render_contact(parts, "A'2", width=600, tf_h=100, lo=lo, hi=hi, corr=corr)
    assert not any(colour_at(img2, yc, x) == ov.COLORS["low"] for x in range(0, 600))
    img3, lay3 = ov.render_contact(parts, "B'3", width=600, tf_h=100, lo=lo, hi=hi, corr=corr)
    yg = gain_lane["y"] + 2
    assert sum(colour_at(img3, yg, x) == ov.COLORS["neg"] for x in range(a0, a1)) > 0.6 * (a1 - a0)
    # the stimulation window of P2 (99-110 s with the margins) is left out: light blue in the lanes, there only
    xs = b0 + int(102 / SEC * (b1 - b0))
    assert colour_at(img2, yc, xs) == ov.COLORS["cut"] and colour_at(img2, yc, b0 + int(200 / SEC * (b1 - b0))) != ov.COLORS["cut"]
    assert colour_at(img2, yc, a0 + int(102 / SEC * (a1 - a0))) != ov.COLORS["cut"]
    # the contacts look different in the picture itself (A'3: broad-band noise of its own)
    assert np.abs(img[:100, a0:a1].astype(int) - img2[:100, a0:a1].astype(int)).mean() > 10
    # a click: the record, the moment, the contact (and the lane)
    p = ov.pick(lay, b0 + 0.3 * (b1 - b0), 50)
    assert p["record"] == "P2" and p["contact"] == "A'3" and abs(p["t"] - 0.3 * SEC) < 2 and "lane" not in p
    assert ov.pick(lay, a0 + 5, yc)["lane"] == "corr" and ov.pick(lay, a1 + 2, 50) == {} and ov.pick(lay, 10, 10_000) == {}
    # the own colour range differs from the common one
    assert ov.colour_range(parts, ["A'3"]) != (lo, hi)


def test_a_shaft_is_its_contacts_stacked_with_their_flags(timeline):
    g, parts, corr = timeline
    lo, hi = ov.colour_range(parts)
    shaft = [n for n in NAMES if n.startswith("B")]
    img, lay = ov.render_shaft(parts, shaft, width=500, strip_h=20, lo=lo, hi=hi, corr=corr, removed={"B'2"})
    assert img.shape == (20 * len(shaft), 500, 3) and [r["name"] for r in lay["rows"]] == shaft and lay["rows"][1]["removed"]
    r3 = shaft.index("B'3")
    x0, x1 = lay["records"][0]["x0"], lay["records"][0]["x1"]
    lane_y = r3 * 20 + lay["tf_h"] + 1
    assert sum(colour_at(img, lane_y, x) == ov.COLORS["neg"] for x in range(x0, x1)) > 0.6 * (x1 - x0)  # (B'3: inverted)
    grey = img[20:20 + lay["tf_h"], x0:x1].astype(int)  # (B'2, removed: pale)
    assert np.abs(grey - grey.mean(axis=2, keepdims=True)).mean() < 20 and grey.mean() > 140
    assert ov.pick(lay, x0 + 10, r3 * 20 + 5)["contact"] == "B'3"


def test_each_record_has_its_own_clock():
    t = ov.time_ticks("2026-01-01T10:07:00", 3600.0, 0, 600)  # (600 px for an hour: a label every 10 minutes, on the round clock times)
    assert [x["label"] for x in t] == ["10:07", "10:20", "10:30", "10:40", "10:50", "11:00"] and t[0]["x"] == 0 and t[1]["x"] == 130
    assert [x["label"] for x in ov.time_ticks("", 120.0, 40, 90)] == ["0 min"]  # (too narrow: the start only; no clock: minutes)


def test_bins_narrower_than_the_spectrums_resolution_show_the_nearest_point_not_a_blank_row(timeline):
    """Below ~2.5 Hz the 48 log bins are narrower than the 0.5 Hz resolution of the aids' spectrum (2 s Welch window): some hold no spectral point (NaN in
    ``spectro.npy``). The picture reads, for such a bin, the nearest bin that has a point (by centre frequency): no blank rows (2026-12-10)."""
    g, parts, corr = timeline
    have = parts[0].have
    first, last = np.flatnonzero(have)[[0, -1]]
    empty = [j for j in range(first, last + 1) if not have[j]]
    assert empty and max(parts[0].edges[j + 1] for j in empty) < 4.0  # (the case: empty bins, all at the low end; up to 3.5 Hz at this 500 Hz test rate, 2.4 Hz at 2000 Hz)
    src, edges = ov.bins_used(parts)
    assert len(src) == last - first + 1 and len(edges) == len(src) + 1 and all(have[s] for s in src)
    centre = np.sqrt(parts[0].edges[:-1] * parts[0].edges[1:])
    full = np.flatnonzero(have)
    for j, s in zip(range(first, last + 1), src):
        assert s == (j if have[j] else full[np.argmin(np.abs(centre[full] - centre[j]))])
    rows = ov._tf_rows(parts[0], parts[0].row_of["A'2"], src, 200, len(src))
    assert np.isfinite(rows).all()  # (every row of the picture has a value)
