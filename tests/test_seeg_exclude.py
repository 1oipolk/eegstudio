"""The handling "mark + out of the reference, the signal kept" (``exclude``): an average leaves the contact out of its mean during the stretch, the contact's own row keeps
its signal, bipolar and Laplacian rows keep their values (the masks say it); the stretch is a little wider for the reference (the filters carry it into its sides);
short stretches close together are one; the export names it."""
import gc

import numpy as np

from eegstudio.seeg import marks as mk
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.export import _treatment
from eegstudio.seeg.shafts import group_shafts
from seegfile import contact_names
from test_seeg_causal import make, run

NAMES = contact_names()
SHAFTS = group_shafts(NAMES)


def test_the_reference_leaves_an_excluded_contact_out_and_keeps_its_signal():
    rng = np.random.default_rng(3)
    x = rng.standard_normal((len(NAMES), 40)) + 50.0
    ex = np.zeros(x.shape, bool)
    b3 = NAMES.index("B'3")
    ex[b3, 10:20] = True
    avg = mt.build(mt.MontageSpec("average", "shaft"), NAMES, SHAFTS)
    y = avg.apply(x, None, ex)
    members = [NAMES.index(n) for n in NAMES if n.startswith("B")]
    others = [i for i in members if i != b3]
    rows = {n: i for i, n in enumerate(avg.names)}
    np.testing.assert_allclose(y[rows["B'1"], 10:20], x[NAMES.index("B'1"), 10:20] - x[others, 10:20].mean(axis=0))  # B'3 is not in the mean
    np.testing.assert_allclose(y[rows["B'3"], 10:20], x[b3, 10:20] - x[others, 10:20].mean(axis=0))  # its own row: its signal minus the others' mean (not 0)
    np.testing.assert_allclose(y[:, :10], avg.apply(x)[:, :10])  # outside the stretch: the plain reference
    allout = np.zeros(x.shape, bool)
    allout[members, 25:30] = True  # every member of the shaft out at once: the plain mean (and the marks say it)
    np.testing.assert_allclose(avg.apply(x, None, allout)[:, 25:30], avg.apply(x)[:, 25:30])
    for kind in ("bipolar", "laplacian", "monopolar"):  # values unchanged
        m = mt.build(mt.MontageSpec(kind), NAMES, SHAFTS)
        np.testing.assert_array_equal(m.apply(x, None, ex), m.apply(x))
    zero = np.zeros(x.shape, bool)
    zero[b3, 30:35] = True  # zero and exclude together: zero still zeroes
    both = avg.apply(x, zero, ex)
    assert np.all(both[rows["B'3"], 30:35] == 0.0) and np.all(both[rows["B'3"], 10:20] != 0.0)


def test_through_the_chain_the_signal_is_kept_and_only_the_average_changes(tmp_path):
    rec, _ = make(tmp_path, "REC")
    iv = {"B'3": [(20000, 24000, "exclude")]}
    lo, hi = int(20.0 * 250) + 5, int(24.0 * 250) - 5
    far = slice(int(40 * 250), int(55 * 250))
    for kind in ("average", "bipolar", "monopolar"):
        p = pr.ProcessParams(montage=mt.MontageSpec(kind, "shaft") if kind == "average" else mt.MontageSpec(kind), out_fs=250.0, lowpass_hz=100.0)
        res, out = run(rec, tmp_path, "x" + kind, p, intervals=iv)
        _, base = run(rec, tmp_path, "b" + kind, p)
        rows = res["rows"]
        np.testing.assert_allclose(out["main"][:, far], base["main"][:, far], atol=1e-9)
        if kind == "average":
            assert np.abs(out["main"][rows.index("B'1")][lo:hi] - base["main"][rows.index("B'1")][lo:hi]).max() > 1e-3  # a different mean during the stretch
            assert np.abs(out["main"][rows.index("B'3")][lo:hi]).max() > 1.0  # its own row is not zeroed
        else:
            np.testing.assert_allclose(out["main"], base["main"], atol=1e-9)  # bipolar / monopolar: the values are as without (the stretch is only in the masks)
        assert res["handling"]["by_method"] == {"exclude": 1}
    del out, base
    gc.collect()


def test_an_excluded_stretch_is_wider_for_the_reference_and_close_stretches_are_one(tmp_path):
    rec, _ = make(tmp_path, "REC")
    m = [dict(channel="B'3", start=20.0, end=21.0, reason="saturation"), dict(channel="B'3", start=21.5, end=22.0, reason="flat"),
         dict(channel="A'2", start=30.0, end=31.0, reason="saturation")]
    iv = mk.handled_intervals(rec, m, bad="exclude", pad_s=0.5, merge_gap_s=1.0)
    fs = rec.fs
    assert iv["B'3"] == [(int(19.5 * fs), int(22.5 * fs), "exclude")]  # padded 0.5 s, the two joined (0.5 s apart after padding: < 1 s)
    assert iv["A'2"] == [(int(29.5 * fs), int(31.5 * fs), "exclude")]
    plain = mk.handled_intervals(rec, m, bad="zero", pad_s=0.5, merge_gap_s=0.0)
    assert plain["B'3"] == [(int(20 * fs), int(21 * fs), "zero"), (int(21.5 * fs), int(22 * fs), "zero")]  # (zero changes the signal: its stretch is the mark, not padded)
    assert mk.out_of_reference(iv) == {"B'3": [(int(19.5 * fs), int(22.5 * fs))], "A'2": [(int(29.5 * fs), int(31.5 * fs))]}
    assert mk.CAUSALITY["exclude"] == "range" and "exclude" in mk.OUT_OF_REFERENCE


def test_the_export_names_the_handling():
    assert _treatment(dict(reason="saturation"), dict(stim="keep", bad="exclude")) == "kept, out of reference"
    assert _treatment(dict(reason="stim;saturation"), dict(stim="exclude", bad="zero")) == "kept, out of reference"
    assert _treatment(dict(reason="flat"), dict(stim="keep", bad="bridge")) == "linear" and _treatment(dict(reason="flat"), dict(bad="keep")) == "kept"
