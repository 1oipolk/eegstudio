"""Step ②'s three handlings (2026-12-07): mask (default) / zero / interpolation, every one with its mask and out of an average reference. Interpolation uses the
neighbours n-1, n+1 that are usable (not removed, not treated themselves at that moment) and is ``zero`` where neither is; the stimulation's reach uses the table's
margins; the export's mask table is the stretches as handled (with the reach), derived for Laplacian rows, with the removed contacts."""
import numpy as np

from eegstudio.seeg import export as ex
from eegstudio.seeg import marks as mk
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.session import SeegSession
from test_seeg_causal import make as make_plain, run
from test_seeg_marks_fir import STIM, make
from test_seeg_prep import group, work  # noqa: F401  (the fixture)


def bad(c, a, b):
    return dict(channel=c, start=a, end=b, status="invalid", reason="saturation", source="aids")


def test_interpolation_is_zero_where_no_neighbour_is_usable(tmp_path):
    rec = make(tmp_path, seconds=30)
    marks = [bad("A'2", 10, 20), bad("A'1", 12, 15), bad("A'3", 12, 14)]
    iv = mk.handled_intervals(rec, marks, bad="neighbours")
    assert iv["A'2"] == [(10000, 12000, "neighbours"), (12000, 14000, "zero"), (14000, 20000, "neighbours")]  # (12-14 s: both neighbours treated themselves)
    assert iv["A'1"] == [(12000, 15000, "zero")]  # (an end contact: its one neighbour is treated all the while)
    assert iv["A'3"] == [(12000, 14000, "neighbours")]  # (A'4 is fine)
    gone = mk.handled_intervals(rec, marks, bad="neighbours", removed=("A'3",))
    assert "A'3" not in gone and gone["A'2"] == [(10000, 12000, "neighbours"), (12000, 15000, "zero"), (15000, 20000, "neighbours")]  # (a removed contact is no neighbour)
    assert mk.handled_intervals(rec, marks, bad="exclude")["A'2"] == [(10000, 20000, "exclude")]  # (the other two methods are not split)
    assert mk.out_of_reference(iv)["A'2"] == [(10000, 12000), (12000, 14000), (14000, 20000)] and mk.excluded_intervals(iv)["A'2"] == [(10000, 12000), (14000, 20000)]
    # the raw signal: interpolated from the usable neighbour, and the zero piece held (its output is zeroed after the filters)
    x = rec.read_uv(0, rec.samples, rec.contacts).astype(np.float64)
    y = x.copy()
    mk.treat_chunk(rec, y, 0, rec.contacts, iv, rec.shafts)
    i2 = rec.contacts.index("A'2")
    assert np.all(y[i2, 12000:14000] == y[i2, 12000]) and np.std(y[i2, 15000:20000]) > 1.0


def test_the_stimulation_reach_uses_the_margins_of_the_table_and_skips_removed_contacts(tmp_path):
    rec = make(tmp_path, stim=STIM)
    marks = mk.auto_marks(rec)
    near = mk.handled_intervals(rec, marks, stim="exclude", scope="near2")
    assert near["A'5"] == [(19000, 30000, "exclude")]  # the defaults: 1 s before, 5 s after
    tight = mk.handled_intervals(rec, marks, stim="exclude", scope="near2", margins=(0.0, 0.0))
    assert tight["A'5"] == [(20000, 25000, "exclude")]
    assert "A'4" not in mk.handled_intervals(rec, marks, stim="exclude", scope="near2", removed=("A'4",))


def test_the_group_passes_its_margins_to_every_record(work):  # noqa: F811
    g = group(work)
    assert g.set_value("stim.margin_after_s", 2.0) == ""
    assert all(s.handling_options["margins"] == (1.0, 2.0) and s.handling_options["open_s"] == 10.0 for s in g.sessions.values())


def test_an_interpolated_stretch_leaves_the_average_like_a_masked_one(tmp_path):
    rec, _ = make_plain(tmp_path, "REC")
    p = pr.ProcessParams(montage=mt.MontageSpec("average", "shaft"), out_fs=250.0, lowpass_hz=100.0)
    res, inter = run(rec, tmp_path, "n", p, intervals={"B'3": [(20000, 24000, "neighbours")]})
    _, masked = run(rec, tmp_path, "x", p, intervals={"B'3": [(20000, 24000, "exclude")]})
    rows = res["rows"]
    inside = slice(20 * 250, 24 * 250)
    # B'3 is not in the shaft's mean during the stretch either way: the other rows are the same there; B'3's own row is its interpolation
    np.testing.assert_allclose(inter["main"][rows.index("B'1"), inside], masked["main"][rows.index("B'1"), inside], atol=1e-9)
    assert np.abs(inter["main"][rows.index("B'3"), inside] - masked["main"][rows.index("B'3"), inside]).max() > 1.0


def test_the_mask_table_is_the_handled_stretches_with_the_reach_and_the_laplacian_rows(tmp_path):
    rec = make(tmp_path, stim=STIM)
    ses = SeegSession(rec, tmp_path / "s")
    ses.operator = "tester"
    ses.set_params(pr.ProcessParams(montage=mt.MontageSpec("laplacian"), stim_handling="neighbours", stim_scope="near2", out_fs=250.0, lowpass_hz=100.0))
    ses.remove(["H'4"], "x")
    ses.run()
    iv = ses.intervals()
    # the reach A'1..A'5, all treated at once: only A'5 has a usable neighbour (A'6)
    assert iv["A'5"] == [(19000, 30000, "neighbours")] and all(iv[c] == [(19000, 30000, "zero")] for c in ("A'1", "A'2", "A'3", "A'4"))
    info = ses.result_info()
    items = ex.mask_items(rec, ses, info, info["rows"])
    own = {(m["channel"], m["treatment"]) for m in items if "derived_from" not in m}
    assert ("A'4", "zero, out of reference") in own and ("A'5", "interpolated, out of reference") in own and ("A'2", "zero, out of reference") in own
    assert any(m["channel"] == "A'5" and m.get("derived_from") == "A'4" for m in items)  # (a Laplacian row is masked wherever a contact it uses is)
    assert next(m for m in items if m["channel"] == "A'4" and "derived_from" not in m)["reason"] == "stim"  # (no mark of its own: the reach)
    assert not any(m["channel"] in ("A'1", "B'3") for m in items)  # (A'1 has no Laplacian row; B'3 is untouched)
    assert items[-1] == dict(channel="H'4", start=0.0, end=60.0, status="invalid", reason="removed", treatment="removed")
    out = np.load(ses.result_dir / "main.npy")
    rows = info["rows"]
    win = slice(19 * 250, 30 * 250)
    assert np.all(out[rows.index("A'4"), win] == 0.0) and np.abs(out[rows.index("B'3"), win]).max() > 1.0  # (zero: exactly 0 in the output)
    del out
