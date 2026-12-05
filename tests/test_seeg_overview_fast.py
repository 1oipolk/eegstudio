"""The overview of step ① drawn for all the contacts of a record at once (seeg/overview.py ``render``): the picture must be the one the row-by-row drawing made, pixel
for pixel, in both drawings, with the marks, removed contacts, a contact a record lacks and both row heights. ``old_render`` below is the row-by-row version as it was
(2026-12-04), kept here as the reference."""
import numpy as np
import pytest

from eegstudio.seeg import overview as ov
from eegstudio.seeg.overview import COLORS, LEFT, TF_ROWS, Part, _coverage, _reduce, _resample, colormap, layout_x  # noqa: F401
import warnings  # noqa: E402


def old_render(parts: list[Part], names: list[str], shafts: dict[str, str], *, mode: str = "band", band: str = "1-80", width: int = 1000, row_h: int = 3,
           marks: dict[str, list[dict]] | None = None, shares: dict[str, float] | None = None, suggested=(), ticked=(), removed=(), overlay: bool = True) -> tuple[np.ndarray, dict]:
    """The overview image (RGB uint8) and its layout: ``rows`` (name, shaft, y0, h, share, suggested, ticked, removed), ``records`` (id, x0, x1), ``width``,
    ``height``, ``row_h`` (the height of a contact's row, its gap included), ``left``, ``mode``, ``band``."""
    shares, marks = shares or {}, marks or {}
    suggested, ticked, removed = set(suggested), set(ticked), set(removed)
    rh = max(int(row_h), TF_ROWS + 1 if mode == "tf" else 1)
    gap = 1 if (mode == "tf" or rh >= 4) else 0
    xs = layout_x(parts, width) if parts else []
    W = max(width, xs[-1][1] if xs else LEFT + 1)
    H = max(rh * len(names), 1)
    img = np.full((H, W, 3), 236, np.uint8)
    # the common colour range: over every contact and time (per frequency row in the small pictures)
    vals = [_reduce(p, mode, band) for p in parts]
    if vals:
        flat = np.concatenate([v.reshape(-1, v.shape[2]) if v.ndim == 3 else v.reshape(-1, 1) for v in vals], axis=0)
        with warnings.catch_warnings():  # (a frequency row above the record's Nyquist holds nothing)
            warnings.simplefilter("ignore", RuntimeWarning)
            lo = np.nan_to_num(np.nanpercentile(flat, 2, axis=0), nan=0.0)
            hi = np.nan_to_num(np.nanpercentile(flat, 98, axis=0), nan=1.0)
    for (x0, x1), p, v in zip(xs, parts, vals):
        cols = _resample(v, x1 - x0)
        z = np.clip((cols - lo) / np.maximum(hi - lo, 1e-6), 0, 1)
        cover_bad = {n: _coverage([m for m in marks.get(p.rid, []) if m["channel"] == n], p.duration, x1 - x0, ("invalid",)) for n in names}
        cover_soft = {n: _coverage([m for m in marks.get(p.rid, []) if m["channel"] == n], p.duration, x1 - x0, ("soft",)) for n in names} if overlay else {}
        cover_stim = {n: _coverage([m for m in marks.get(p.rid, []) if m["channel"] == n], p.duration, x1 - x0, ("stim",)) for n in names} if overlay else {}
        idx = {c: i for i, c in enumerate(p.contacts)}
        for r, n in enumerate(names):
            y0 = r * rh
            h = rh - gap
            if n not in idx:  # (a contact this record lacks: left empty)
                continue
            if mode == "tf":
                pic = colormap(z[idx[n]].T[::-1])  # (rows, columns, 3): high frequencies on top
                pic = np.repeat(pic, max(1, h // TF_ROWS), axis=0)[:h]
                if pic.shape[0] < h:
                    pic = np.concatenate([pic, np.repeat(pic[-1:], h - pic.shape[0], axis=0)], axis=0)
            else:
                pic = np.repeat(colormap(z[idx[n]])[None], h, axis=0)
            pic = pic.astype(np.float32)
            if n in removed:
                g = pic.mean(axis=2, keepdims=True)
                pic = 0.25 * pic + 0.75 * (0.55 * g + 0.45 * 200)
            if overlay:
                band_h = h if mode == "band" else max(2, h // 4)  # (the small pictures keep their frequencies visible: a bar along the top)
                for cov, (col, a) in ((cover_stim[n], (COLORS["stim"], 0.6)), (cover_soft[n], (COLORS["soft"], 0.65)), (cover_bad[n], (COLORS["invalid"], 0.75))):
                    on = cov > 0
                    if on.any():
                        pic[:band_h, on] = (1 - a) * pic[:band_h, on] + a * np.array(col, np.float32)
            img[y0:y0 + h, x0:x1] = np.clip(pic, 0, 255).astype(np.uint8)
    # the share bars at the left: red when suggested, grey otherwise; a dark frame when ticked
    for r, n in enumerate(names):
        y0, h = r * rh, rh - gap
        s = float(np.clip(shares.get(n, 0.0), 0, 1))
        img[y0:y0 + h, 2:LEFT - 4] = (250, 250, 250)
        img[y0:y0 + h, 2:2 + max(1, int(round(s * (LEFT - 6))))] = (208, 54, 74) if n in suggested else (150, 160, 170)
        if n in ticked or n in removed:
            img[y0:y0 + h, LEFT - 4:LEFT - 1] = (36, 55, 70)
    rows = [dict(name=n, shaft=shafts.get(n, ""), y0=r * rh, h=rh - gap, share=round(float(shares.get(n, 0.0)), 4), suggested=n in suggested, ticked=n in ticked,
                 removed=n in removed) for r, n in enumerate(names)]
    recs = [dict(id=p.rid, x0=x0, x1=x1, duration=p.duration) for (x0, x1), p in zip(xs, parts)]
    return img, dict(rows=rows, records=recs, width=W, height=H, row_h=rh, left=LEFT, mode=mode, band=band)




def parts_and_marks():
    rng = np.random.default_rng(3)
    names = [f"A'{i}" for i in range(1, 9)] + [f"B'{i}" for i in range(1, 7)]
    edges = np.geomspace(0.5, 500.0, 49)
    parts = []
    for k, (rid, dur, n_seg) in enumerate((("R1", 600.0, 60), ("R2", 1500.0, 150), ("R3", 300.0, 30))):
        have = names if k != 1 else [n for n in names if n != "B'3"]  # (R2 lacks a contact)
        spec = (rng.normal(size=(len(have), n_seg, 48)) * 5 + 20).astype(np.float16)
        spec[:, :, :3] = np.nan  # (the lowest bins are empty, as in the aids)
        parts.append(Part(rid, dur, 10.0, have, spec, edges))
    marks = {"R1": [dict(channel="A'2", start=10.0, end=80.0, status="invalid"), dict(channel="A'2", start=100.0, end=130.0, status="soft", draw="soft"),
                    dict(channel="B'1", start=0.0, end=40.0, status="invalid", draw="stim"), dict(channel="A'5", start=200.0, end=260.0, status="invalid", reason="removed")],
             "R2": [dict(channel=n, start=500.0, end=520.0, status="invalid") for n in names] + [dict(channel="B'6", start=900.0, end=1400.0, status="soft", draw="soft")]}
    return parts, names, marks


@pytest.mark.parametrize("mode,row_h,overlay", [("band", 3, True), ("band", 12, True), ("band", 6, False), ("tf", 9, True), ("tf", 15, True), ("tf", 15, False)])
def test_the_picture_is_the_row_by_row_one(mode, row_h, overlay):
    parts, names, marks = parts_and_marks()
    shafts = {n: n.split("'")[0] for n in names}
    kw = dict(mode=mode, band="1-80", width=900, row_h=row_h, marks=marks, shares={"A'2": 0.9, "B'1": 0.3}, suggested=["A'2"], ticked=["B'1"], removed=["A'5", "B'6"],
              overlay=overlay)
    for p in parts:
        p.reduced.clear()
    want, lay_w = old_render(parts, names, shafts, **kw)
    for p in parts:
        p.reduced.clear()
    got, lay_g = ov.render(parts, names, shafts, **kw)
    assert got.dtype == want.dtype and got.shape == want.shape
    np.testing.assert_array_equal(got, want)
    assert lay_g == lay_w
