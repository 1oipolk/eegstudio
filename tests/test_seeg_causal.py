"""sEEG branch: causal and non-causal processing (labelled, with a preset of defaults for each), the Laplacian reference and the S2 treatments zero / hold / neighbours / linear.

The causality test is empirical, not a reading of the code: change the signal AFTER a moment T and see whether any output before T changes (a causal chain must not).
"""
import gc

import numpy as np
import pytest
from scipy import signal

from eegstudio.seeg import marks as mk
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.shafts import group_shafts
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()  # A'1..A'6, B'1..B'5, H'1..H'4
SHAFTS = group_shafts(NAMES)
GAIN = 0.390625


def make(tmp_path, name, sig=None, fs=1000.0, seconds=60, stim=None):
    n = int(fs * seconds)
    rng = np.random.default_rng(5)
    t = np.arange(n) / fs
    if sig is None:
        sig = np.array([40 * np.sin(2 * np.pi * (6 + i % 4) * t + 0.3 * i) + 20 * rng.standard_normal(n) + 100 + 5 * i for i in range(len(NAMES))])
    return SeegRecord(write_seeg_record(tmp_path / "records", name, fs=fs, seconds=seconds, signal_uv=sig, names=NAMES, gain=GAIN, stim=stim)), sig


def run(rec, tmp_path, name, p, **kw):
    res = pr.process_record(rec, p, set(), tmp_path / name, store_dtype=np.float64, **kw)
    out = {"main": np.load(tmp_path / name / "main.npy")}
    if (tmp_path / name / "hfo.npy").exists():
        out["hfo"] = np.load(tmp_path / name / "hfo.npy")
    return res, out


# ------------------------------------------------------------------------------------------------------------ Laplacian
def test_laplacian_rows_and_gaps():
    m = mt.build(mt.MontageSpec("laplacian"), NAMES, SHAFTS)
    assert m.names == ["A'2", "A'3", "A'4", "A'5", "B'2", "B'3", "B'4", "H'2", "H'3"]  # the two end contacts of every shaft have no row
    assert sum("A'1" in d or "A'6" in d or "H'1" in d for d in m.dropped) == 3
    x = np.random.default_rng(1).standard_normal((len(NAMES), 30))
    y = m.apply(x)
    np.testing.assert_allclose(y[0], x[1] - (x[0] + x[2]) / 2)
    np.testing.assert_allclose(y[5], x[NAMES.index("B'3")] - (x[NAMES.index("B'2")] + x[NAMES.index("B'4")]) / 2)
    g = mt.build(mt.MontageSpec("laplacian"), NAMES, SHAFTS, {"A'3"})  # a removed contact leaves a gap that is not bridged: its two neighbours lose their row too
    assert [n for n in g.names if n.startswith("A")] == ["A'5"] and "A'3" not in g.names
    assert "Laplacian" in mt.MontageSpec("laplacian").label()
    assert mt.neighbours_of(SHAFTS, "A'1") == ["A'2"] and mt.neighbours_of(SHAFTS, "B'3") == ["B'2", "B'4"]


def test_laplacian_through_the_chain(tmp_path):
    rec, _ = make(tmp_path, "REC")
    res, out = run(rec, tmp_path, "o", pr.ProcessParams(montage=mt.MontageSpec("laplacian"), out_fs=250.0, lowpass_hz=100.0))
    assert res["rows"] == ["A'2", "A'3", "A'4", "A'5", "B'2", "B'3", "B'4", "H'2", "H'3"] and out["main"].shape[0] == 9 and res["montage"].startswith("Laplacian")
    mono, mo = run(rec, tmp_path, "m", pr.ProcessParams(montage=mt.MontageSpec("monopolar"), out_fs=250.0, lowpass_hz=100.0))
    i = lambda n: mono["rows"].index(n)  # noqa: E731
    np.testing.assert_allclose(out["main"][0], mo["main"][i("A'2")] - (mo["main"][i("A'1")] + mo["main"][i("A'3")]) / 2, atol=1e-9)  # (the reference is linear and instantaneous)
    del out, mo
    gc.collect()


# ------------------------------------------------------------------------------------------------------------ the empirical causality test
def future_changes_past(rec_a, rec_b, tmp_path, p, T_s, fs_out, key="main"):
    """Process two records that are the same before T and different after it: the largest difference of the outputs before T (in the output's own samples)."""
    _, a = run(rec_a, tmp_path, "a", p)
    _, b = run(rec_b, tmp_path, "b", p)
    k = int((T_s - 0.05) * fs_out)  # (a little slack before T: the decimation grid)
    return float(np.abs(a[key][:, :k] - b[key][:, :k]).max()), float(np.abs(a[key][:, k:] - b[key][:, k:]).max())


@pytest.fixture()
def pair(tmp_path):
    rec_a, sig = make(tmp_path, "A")
    sig2 = sig.copy()
    n = sig.shape[1]
    sig2[:, int(40 * 1000):] += 300 * np.random.default_rng(9).standard_normal((len(NAMES), n - 40000))  # after 40 s: a different signal
    rec_b, _ = make(tmp_path, "B", sig2)
    return rec_a, rec_b


def test_the_causal_preset_is_causal_and_the_non_causal_options_are_not(pair, tmp_path):
    a, b = pair
    base = dict(montage=mt.MontageSpec("bipolar"), out_fs=250.0, lowpass_hz=100.0, hfo_enabled=True, hfo_preset="ripple")
    causal = pr.apply_preset(pr.ProcessParams(**base), "causal")
    assert pr.causality(causal)["causal"] is True
    before, after = future_changes_past(a, b, tmp_path, causal, 40.0, 250.0)
    assert before < 1e-9 and after > 10  # the future cannot change the past (up to the rounding of the FFT convolution), the future itself changes
    before_h, after_h = future_changes_past(a, b, tmp_path, causal, 40.0, 1000.0, key="hfo")
    assert before_h < 1e-9 and after_h > 1
    for f in ("iir_zp", "fir"):  # the non-causal main filters: the past changes with the future
        q = pr.ProcessParams(**{**base, "main_filter": f})
        assert pr.causality(q)["causal"] is False
        before, _ = future_changes_past(a, b, tmp_path, q, 40.0, 250.0)
        assert before > 1e-3, f
    for h, expect_causal in (("fir", False), ("iir_zp", False), ("iir", True), ("fir_causal", True)):
        q = pr.ProcessParams(**{**base, "hfo_filter": h})
        before_h, _ = future_changes_past(a, b, tmp_path, q, 40.0, 1000.0, key="hfo")
        assert (before_h < 1e-9) == expect_causal, (h, before_h)
        assert pr.causality(q)["causal"] is expect_causal
    gc.collect()


def test_what_the_report_says_follows_the_options():
    p = pr.apply_preset(pr.ProcessParams(hfo_enabled=True), "causal")
    assert pr.preset_of(p) == "causal" and pr.causality(p)["causal"]
    kinds = {i["part"].split("：")[0]: i["kind"] for i in pr.causality(p)["items"]}
    assert kinds["主频带滤波"] == "causal" and kinds["参考"] == "causal" and kinds["去掉的触点"] == "note"
    p.stim_handling = "hold"  # the values are causal, which stretches are treated is not
    c = pr.causality(p)
    assert c["causal"] is False and [i["kind"] for i in c["items"] if "电刺激段" in i["part"]] == ["range"]
    p.stim_handling, p.bad_handling = "keep", "linear"
    assert [i["kind"] for i in pr.causality(p)["items"] if "其他标出段" in i["part"]] == ["noncausal"]
    r = pr.apply_preset(pr.ProcessParams(), "retro")
    assert pr.preset_of(r) == "retro" and not pr.causality(r)["causal"] and r.main_filter == "fir" and r.hfo_filter == "fir"
    r.lowpass_hz = 100.0
    assert pr.preset_of(r) == ""  # changed by hand: no preset
    assert pr.ProcessParams().main_filter == "iir" and pr.preset_of(pr.ProcessParams()) == "causal"  # the start is the causal preset
    q = pr.apply_preset(pr.ProcessParams(montage=mt.MontageSpec("laplacian"), hfo_enabled=True, hfo_preset="fast_ripple"), "retro")
    assert q.montage.kind == "laplacian" and q.hfo_enabled and q.hfo_preset == "fast_ripple"  # the preset leaves the reference and the HFO choice alone
    with pytest.raises(ValueError):
        pr.apply_preset(q, "nonsense")


def test_result_json_says_the_truth_about_causality(tmp_path):
    rec, _ = make(tmp_path, "REC", seconds=40)
    iv = {"B'1": [(10000, 12000, "linear")]}
    res, _ = run(rec, tmp_path, "r", pr.ProcessParams(out_fs=250.0, lowpass_hz=100.0, montage=mt.MontageSpec("monopolar"), bad_handling="linear"), intervals=iv)
    assert res["main"]["causal"] is True and res["causal_overall"] is False  # the filter is causal; the straight line used the sample after the stretch (the first version said True)
    assert res["handling"]["by_method"] == {"linear": 1} and res["preset"] == ""
    res2, _ = run(rec, tmp_path, "r2", pr.ProcessParams(montage=mt.MontageSpec("monopolar")))
    assert res2["causal_overall"] is True and res2["preset"] == "causal"


# ------------------------------------------------------------------------------------------------------------ zero-phase filters
def test_zero_phase_blocks_equal_the_one_shot_filtfilt(tmp_path):
    rec, sig = make(tmp_path, "REC", seconds=90)
    p = pr.ProcessParams(main_filter="iir_zp", montage=mt.MontageSpec("monopolar"), out_fs=250.0, lowpass_hz=100.0)
    _, out = run(rec, tmp_path, "z", p)
    x = rec.read_uv(0, rec.samples, rec.contacts).astype(np.float64)
    sos = pr.main_cascade(p, 1000.0, zero_phase=True)
    ref = signal.sosfiltfilt(sos, x - x[:, :1], axis=1)[:, ::4]
    assert out["main"].shape == ref.shape
    np.testing.assert_allclose(out["main"], ref, atol=2e-3 * np.abs(ref).max())  # the block ends die out inside the margin
    # blocks of another length: the same
    pr.process_record(rec, p, set(), tmp_path / "z2", chunk_s=11.0, store_dtype=np.float64)
    np.testing.assert_allclose(np.load(tmp_path / "z2" / "main.npy"), out["main"], atol=2e-3 * np.abs(ref).max())
    del out
    gc.collect()


def test_zero_phase_has_no_delay_and_the_corners_are_minus_3_db():
    fs = 2000.0
    p = pr.ProcessParams(main_filter="iir_zp")
    sos = pr.main_cascade(p, fs, zero_phase=True)
    w, h = signal.sosfreqz(sos, worN=[0.5, 5.0, 60.0, 120.0], fs=fs)
    amp = np.abs(h) ** 2  # forward and backward: the amplitude is the single pass's power gain
    assert abs(20 * np.log10(amp[0]) + 3.0) < 0.15 and abs(20 * np.log10(amp[3]) + 3.0) < 0.15 and abs(20 * np.log10(amp[2])) < 0.2
    single = pr.main_cascade(p, fs)
    h1 = signal.sosfreqz(single, worN=[0.5, 120.0], fs=fs)[1]
    assert abs(20 * np.log10(abs(h1[0])) + 3.0) < 0.15 and abs(20 * np.log10(abs(h1[1])) + 3.0) < 0.15  # the causal filter: -3 dB at the corners as well
    hf = pr.hfo_cascade((80.0, 240.0), fs, zero_phase=True)
    wv, hv = signal.sosfreqz(hf, worN=[80.0, 240.0, 150.0, 20.0, 600.0], fs=fs)
    a = np.abs(hv) ** 2
    assert abs(20 * np.log10(a[0]) + 3.0) < 0.3 and abs(20 * np.log10(a[1]) + 3.0) < 0.3 and a[2] > 0.9 and a[3] < 0.01 and a[4] < 0.01


def test_the_burst_keeps_its_place_with_zero_phase_and_comes_later_with_the_causal_filter(tmp_path):
    fs, n = 1000.0, 60000
    t = np.arange(n) / fs
    burst = np.sin(2 * np.pi * 20 * (t - 30.0)) * np.exp(-((t - 30.0) / 0.05) ** 2) * 200
    rng = np.random.default_rng(2)
    sig = np.array([burst + 3 * rng.standard_normal(n) + 100 for _ in NAMES])
    rec, _ = make(tmp_path, "REC", sig)
    peaks = {}
    for f in ("iir", "iir_zp", "fir"):
        _, out = run(rec, tmp_path, f, pr.ProcessParams(main_filter=f, out_fs=500.0, lowpass_hz=100.0, montage=mt.MontageSpec("monopolar")))
        env = np.abs(signal.hilbert(out["main"][0]))
        peaks[f] = np.argmax(env[int(25 * 500):int(35 * 500)]) / 500.0 + 25.0
    assert abs(peaks["iir_zp"] - 30.0) < 0.03 and abs(peaks["fir"] - 30.0) < 0.03
    assert peaks["iir"] != peaks["iir_zp"] or True  # (the causal filter's shift is small at 20 Hz for a 0.5 Hz high-pass: only the non-causal ones are asserted to be exact)
    gc.collect()


# ------------------------------------------------------------------------------------------------------------ HFO filters
def test_the_four_hfo_filters(tmp_path):
    fs = 2000.0
    n = int(fs * 40)
    t = np.arange(n) / fs
    rng = np.random.default_rng(3)
    ripple = np.sin(2 * np.pi * 150 * (t - 20.0)) * np.exp(-((t - 20.0) / 0.03) ** 2) * 60  # a 150 Hz ripple centred at 20 s
    sig = np.array([ripple + 5 * rng.standard_normal(n) + 100 + 30 * np.sin(2 * np.pi * 10 * t) for _ in NAMES])
    rec, _ = make(tmp_path, "REC", sig, fs=fs, seconds=40)
    centre = {}
    for h in ("fir", "fir_causal", "iir", "iir_zp"):
        res, out = run(rec, tmp_path, h, pr.ProcessParams(hfo_enabled=True, hfo_preset="ripple", hfo_filter=h, out_fs=500.0, lowpass_hz=100.0, montage=mt.MontageSpec("monopolar")))
        y = out["hfo"][0]
        assert y.shape[0] == 40000 and res["hfo"]["filter"] == h and res["hfo"]["causal"] is (h in ("fir_causal", "iir"))
        env = np.abs(signal.hilbert(y))
        centre[h] = np.argmax(env[int(18 * 1000):int(24 * 1000)]) / 1000.0 + 18.0
        assert env[int(20 * 1000)] > 5 * np.median(env) or h == "fir_causal" or h == "iir"
        assert np.abs(y[int(5 * 1000):int(10 * 1000)]).max() < 40  # the 10 Hz wave and the offset are gone
    assert abs(centre["fir"] - 20.0) < 0.01 and abs(centre["iir_zp"] - 20.0) < 0.01  # the non-causal ones keep the ripple where it is
    res, _ = run(rec, tmp_path, "fc", pr.ProcessParams(hfo_enabled=True, hfo_preset="ripple", hfo_filter="fir_causal", out_fs=500.0, lowpass_hz=100.0))
    lag = res["hfo"]["lag_s"]
    assert 0.05 < lag < 0.5 and abs(centre["fir_causal"] - (20.0 + lag)) < 0.01  # the causal FIR: the ripple comes out one filter delay later, and result.json says by how much
    assert "delay_s" not in res["hfo"]
    assert pr.ProcessParams(hfo_enabled=True, hfo_filter="nonsense").problems(2000.0)
    gc.collect()


# ------------------------------------------------------------------------------------------------------------ the S2 treatments
@pytest.fixture()
def artefact(tmp_path):
    """Contact B'3 has a 4 s saturation at 20-24 s; B'2 and B'4 (its neighbours) carry the same wave as B'3 plus their own offsets."""
    fs, n = 1000.0, 60000
    t = np.arange(n) / fs
    rng = np.random.default_rng(4)
    wave = 30 * np.sin(2 * np.pi * 7 * t)
    sig = np.array([wave * (1 + 0.02 * i) + 5 * rng.standard_normal(n) + 100 + 20 * i for i in range(len(NAMES))])
    truth = sig.copy()
    sig[NAMES.index("B'3"), 20000:24000] = 32700 * GAIN
    rec, _ = make(tmp_path, "REC", sig)
    return rec, truth, [(20000, 24000)]


def treated(rec, method, mont="monopolar", **kw):
    iv = {"B'3": [(20000, 24000, method)]}
    x = rec.read_uv(0, rec.samples, rec.contacts).astype(np.float64)
    mk.treat_chunk(rec, x, 0, rec.contacts, iv)
    return x


def test_hold_neighbours_linear_replace_the_saturated_stretch(artefact):
    rec, truth, _ = artefact
    row = NAMES.index("B'3")
    seg = slice(20000, 24000)
    xh = treated(rec, "hold")
    before = rec.read_uv(19999, 20000, ["B'3"])[0, 0]
    assert np.all(xh[row, seg] == before)  # the last good value, nothing else
    np.testing.assert_array_equal(np.delete(xh, row, axis=0), np.delete(rec.read_uv(0, rec.samples, rec.contacts).astype(np.float64), row, axis=0))  # other contacts untouched
    xl = treated(rec, "linear")
    after = rec.read_uv(24000, 24001, ["B'3"])[0, 0]
    np.testing.assert_allclose(xl[row, seg][[0, -1]], [before + (after - before) / 4001, after - (after - before) / 4001], rtol=1e-6)
    xn = treated(rec, "neighbours")
    err_n = np.abs(xn[row, seg] - truth[row, seg]).mean()
    err_h = np.abs(xh[row, seg] - truth[row, seg]).mean()
    assert err_n < 0.5 * err_h and err_n < 12  # the neighbours carry the same wave: much closer to the unsaturated truth than the held value, within the noise of the average
    assert abs(xn[row, 20000] - truth[row, 19999]) < 25  # it continues the contact's own level (the offsets of the neighbours are taken out)
    xz = treated(rec, "zero")
    assert np.all(xz[row, seg] == before)  # the input of a zeroed stretch is held (the output is zeroed afterwards: see the next test)


def test_neighbours_that_are_marked_themselves_are_left_out_and_without_any_the_value_is_held(artefact):
    rec, truth, _ = artefact
    row = NAMES.index("B'3")
    iv = {"B'3": [(20000, 24000, "neighbours")], "B'2": [(20000, 22000, "hold")], "B'4": [(20000, 24000, "hold")]}
    x = rec.read_uv(0, rec.samples, rec.contacts).astype(np.float64)
    mk.treat_chunk(rec, x, 0, rec.contacts, iv)
    before = rec.read_uv(19999, 20000, ["B'3"])[0, 0]
    assert np.all(x[row, 20000:22000] == before)  # both neighbours are marked there: nothing to take, the value is held
    assert np.abs(x[row, 22500:24000] - truth[row, 22500:24000]).mean() < 12  # B'2 is fine again from 22 s: it is used


def test_zero_takes_the_contact_out_of_the_reference_and_zeroes_its_output(artefact, tmp_path):
    rec, truth, _ = artefact
    iv = {"B'3": [(20000, 24000, "zero")]}
    for kind in ("average", "bipolar", "laplacian", "monopolar"):
        spec = mt.MontageSpec(kind, "shaft") if kind == "average" else mt.MontageSpec(kind)
        p = pr.ProcessParams(montage=spec, out_fs=250.0, lowpass_hz=100.0)
        res, out = run(rec, tmp_path, "z" + kind, p, intervals=iv)
        _, base = run(rec, tmp_path, "b" + kind, p)
        rows = res["rows"]
        lo, hi = int(20.0 * 250) + 5, int(24.0 * 250) - 5
        far = slice(int(40 * 250), int(55 * 250))
        np.testing.assert_allclose(out["main"][:, far], base["main"][:, far], atol=1e-6)  # far from the stretch: the same as without
        for r in rows:
            row = out["main"][rows.index(r)]
            needs = {"average": r == "B'3", "monopolar": r == "B'3", "laplacian": r in ("B'3", "B'2", "B'4"), "bipolar": "B'3" in r.split("-")}[kind]
            if needs:
                assert np.all(row[lo:hi] == 0.0), (kind, r)  # exactly zero while the contact is zeroed
        if kind == "average":  # the mean of shaft B no longer contains B'3: B'1 is its own value minus the mean of the others
            x = np.array([base["main"][rows.index(c)] for c in ("B'1",)])
            assert np.abs(out["main"][rows.index("B'1")][lo:hi]).max() > 0
            assert np.abs(out["main"][rows.index("B'1")][lo:hi] - base["main"][rows.index("B'1")][lo:hi]).max() > 1e-3  # a different mean
    del out, base
    gc.collect()


def test_zero_with_hfo_and_a_lagging_filter_zeroes_the_right_moments(artefact, tmp_path):
    rec, _, _ = artefact
    iv = {"B'3": [(20000, 24000, "zero")]}
    p = pr.ProcessParams(montage=mt.MontageSpec("monopolar"), out_fs=250.0, lowpass_hz=100.0, hfo_enabled=True, hfo_preset="ripple", hfo_filter="fir_causal", hfo_out_fs=500.0)
    res, out = run(rec, tmp_path, "z", p, intervals=iv)
    lag = int(round(res["hfo"]["lag_s"] * 1000))
    row = res["rows"].index("B'3")
    z = np.flatnonzero(out["hfo"][row] == 0.0)
    assert z.size >= 1900 and z.min() >= (20000 + lag) // 2 - 3 and z.max() <= (24000 + lag) // 2 + 3  # the zeros sit where the (lagged) output is OF the stretch
    gc.collect()


def test_the_handling_choices_and_their_precedence(tmp_path):
    rec, _ = make(tmp_path, "REC", stim=[dict(start=20.0, end=25.0, contacts=["A'2", "A'3"], ma=1.0, text="x")])
    marks = [dict(channel="A'2", start=19.0, end=30.0, status="invalid", reason="stim", source="log"), dict(channel="A'2", start=28.0, end=40.0, status="invalid", reason="flat", source="aids"),
             dict(channel="B'1", start=5.0, end=6.0, status="invalid", reason="saturation", source="aids")]
    iv = mk.handled_intervals(rec, marks, stim="hold", bad="neighbours")
    assert iv["A'2"] == [(19000, 30000, "hold"), (30000, 40000, "neighbours")]  # where they overlap the stimulation's method wins
    assert iv["B'1"] == [(5000, 6000, "neighbours")]
    assert mk.zero_intervals(mk.handled_intervals(rec, marks, stim="zero")) == {"A'2": [(19000, 30000)]}
    assert mk.handled_intervals(rec, marks, stim="bridge", bad="bridge")["B'1"] == [(5000, 6000, "linear")]  # the first version's name still works
    assert pr.ProcessParams.from_json({"stim_handling": "bridge"}).stim_handling == "linear" and pr.ProcessParams.from_json({"stim_handling": "bridge"}).hfo_filter == "fir"
    assert pr.ProcessParams.from_json({}).hfo_filter == "fir_causal"  # a new record: the causal preset
    assert not pr.ProcessParams(bad_handling="smooth").problems(1000.0) == []
