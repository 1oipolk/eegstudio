"""The overview of step ① (``seeg/overview.py``): every contact of the patient one row, the records side by side along x, drawn from the aids' coarse spectrogram; the
bad stretches and the stimulation over it; the share bars; a click mapped back to the contact, the record and the moment."""
import numpy as np

from eegstudio.seeg import overview as ov
from eegstudio.seeg.working import record_masks
from test_seeg_prep import NAMES, group, work  # noqa: F401  (the fixture)


def test_the_overview_has_a_row_per_contact_and_the_records_side_by_side(work):  # noqa: F811
    g = group(work)
    assert ov.parts_of(g) == []  # (no aids yet: nothing to draw)
    g.ensure_working()
    parts = ov.parts_of(g)
    assert [p.rid for p in parts] == ["P1", "P2"] and parts[0].spec.shape[0] == len(NAMES)
    shafts = {n: n.split("'")[0] for n in NAMES}
    tl = g.assessment()["timeline"]
    shares = {r["name"]: r["share"] for r in tl["contacts"]}
    marks = {rid: record_masks(g, rid) for rid in g.ids}
    img, lay = ov.render(parts, NAMES, shafts, mode="band", width=800, row_h=4, marks=marks, shares=shares, suggested=tl["candidates"], ticked=[], removed=[])
    assert img.shape == (len(NAMES) * 4, 800, 3) and img.dtype == np.uint8
    assert [r["name"] for r in lay["rows"]] == NAMES and lay["rows"][NAMES.index("A'3")]["suggested"]
    (a0, a1), (b0, b1) = (lay["records"][0]["x0"], lay["records"][0]["x1"]), (lay["records"][1]["x0"], lay["records"][1]["x1"])
    assert a0 == ov.LEFT and b0 == a1 + ov.GAP and abs((a1 - a0) - (b1 - b0)) <= 1  # (two records of the same length)
    # A'3 (noise that fits no neighbour, all along) is drawn unlike its neighbours; B'2's saturation in P1 (40-48 s of 120) is red over its row
    r3, r2 = NAMES.index("A'3"), NAMES.index("A'2")
    assert np.abs(img[r3 * 4, a0:a1].astype(int) - img[r2 * 4, a0:a1].astype(int)).mean() > 20
    yb = NAMES.index("B'2") * 4
    xs = a0 + int(44 / 120 * (a1 - a0))
    assert img[yb, xs, 0] > 150 and img[yb, xs, 2] < 140  # (red)
    assert img[r3 * 4, 2:20, 0].mean() > 150  # (the share bar of a suggested contact: red, long)
    p = ov.pick(lay, xs, yb + 1)
    assert p["contact"] == "B'2" and p["record"] == "P1" and abs(p["t"] - 44.0) < 2.0 and 0 < p["frac"] < 1
    assert ov.pick(lay, 5, yb)["contact"] == "B'2" and "record" not in ov.pick(lay, 5, yb) and ov.pick(lay, xs, 10_000) == {}


def test_the_small_time_frequency_pictures_and_a_contact_struck_out(work):  # noqa: F811
    g = group(work)
    g.ensure_working()
    parts = ov.parts_of(g)
    shafts = {n: n.split("'")[0] for n in NAMES}
    img, lay = ov.render(parts, NAMES, shafts, mode="tf", width=600, row_h=4, removed=["H'4"], ticked=["H'4"])
    assert lay["row_h"] == ov.TF_ROWS + 1 and img.shape[0] == len(NAMES) * lay["row_h"]
    rh = lay["row_h"]
    h4 = NAMES.index("H'4") * rh
    x0, x1 = lay["records"][0]["x0"], lay["records"][0]["x1"]
    sat = lambda a: (a.max(axis=-1).astype(int) - a.min(axis=-1).astype(int)).mean()  # noqa: E731
    assert sat(img[h4:h4 + rh - 1, x0:x1]) < sat(img[0:rh - 1, x0:x1]) * 0.6  # (greyed)
    assert (img[h4, ov.LEFT - 3] == (36, 55, 70)).all()  # (the frame of a ticked contact)
    img2, _ = ov.render(parts, NAMES, shafts, mode="band", band="80-250", width=600, row_h=3)
    assert img2.shape == (len(NAMES) * 3, 600, 3)
