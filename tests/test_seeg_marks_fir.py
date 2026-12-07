"""sEEG branch, S1 marks (stimulation, saturation, flat, the person's own), S2 handling (keep / bridge, reach of a stimulation), and the FIR main band."""
import gc
import json

import numpy as np
import pytest
from scipy import signal

from eegstudio.seeg import marks as mk
from eegstudio.seeg import process as pr
from eegstudio.seeg.quality import compute_quality
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from eegstudio.viewer_core.quality_view import QcOverride
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()
FS = 1000.0


def make(tmp_path, seconds=60, stim=None, rail=(), flat=(), seed=3, fs=FS, name="REC"):
    """A record of noise + a wave; ``rail``: (contact, from s, to s) saturated; ``flat``: (contact, from s, to s) constant."""
    n = int(seconds * fs)
    rng = np.random.default_rng(seed)
    t = np.arange(n) / fs
    sig = np.array([40 * np.sin(2 * np.pi * 9 * t + 0.1 * i) + 25 * rng.standard_normal(n) + 150 for i in range(len(NAMES))])
    gain = 0.390625
    for c, a, b in rail:
        sig[NAMES.index(c), int(a * fs):int(b * fs)] = 32700 * gain
    for c, a, b in flat:
        sig[NAMES.index(c), int(a * fs):int(b * fs)] = sig[NAMES.index(c), int(a * fs)]
    d = write_seeg_record(tmp_path / "records", name, fs=fs, seconds=seconds, signal_uv=sig, names=NAMES, stim=stim, gain=gain)
    return SeegRecord(d)


STIM = [dict(start=20.0, end=25.0, contacts=["A'2", "A'3"], ma=1.0, text="Stim Start A'2-A'3 1.0 mA")]


# ------------------------------------------------------------------------------------------------------------ runs
def test_runs_merge_and_flat_runs():
    m = np.array([[0, 1, 1, 0, 1, 0, 0, 1], [1, 1, 0, 0, 0, 0, 0, 0]], bool)
    r, a, b = mk.runs(m)
    assert list(zip(r, a, b)) == [(0, 1, 3), (0, 4, 5), (0, 7, 8), (1, 0, 2)]
    row, a2, b2, inside = mk.merge_runs(r, a, b, gap=1)
    assert list(zip(row, a2, b2, inside)) == [(0, 1, 5, 3), (0, 7, 8, 1), (1, 0, 2, 2)]  # 1-3 and 4-5 are one run, 7-8 is further than the gap
    counts = np.zeros((1, 3000), np.int16)
    counts[0, :1500] = np.arange(1500) % 7  # not flat
    counts[0, 1500:2800] = 5  # 1300 identical samples (>= 1 s at 1 kHz)
    counts[0, 2800:] = np.arange(200) % 3
    fr, fa, fb = mk.flat_runs(counts, 1000.0)
    assert list(zip(fr, fa, fb)) == [(0, 1499, 2800)] or list(zip(fr, fa, fb))[0][1] in (1499, 1500)
    assert fb[0] - fa[0] >= 1300


def test_interval_helpers():
    assert mk.union([(5, 6), (1, 3), (2, 4)]) == [(1, 4), (5, 6)]
    assert mk.subtract(0, 10, [(2, 3), (5, 7)]) == [(0, 2), (3, 5), (7, 10)]
    assert mk.subtract(2, 3, [(0, 10)]) == []


# ------------------------------------------------------------------------------------------------------------ S1 marks
def test_stimulation_saturation_and_flat_marks(tmp_path):
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43), ("A'2", 21, 24), ("A'4", 22, 23)], flat=[("H'2", 10, 14)])
    res = compute_quality(rec, tmp_path / "q", seg_s=10.0)
    from eegstudio.seeg.quality import Quality
    q = Quality(tmp_path / "q")
    auto = mk.auto_marks(rec, q)
    by = {}
    for m in auto:
        by.setdefault((m["channel"], m["reason"]), []).append((round(m["start"], 2), round(m["end"], 2)))
    # the stimulation window = start - 1 s ... end + 5 s, on the pair and on the contact that saturated inside it (A'4), not on the others
    assert by[("A'2", "stim")] == [(19.0, 30.0)] and by[("A'3", "stim")] == [(19.0, 30.0)] and by[("A'4", "stim")] == [(19.0, 30.0)]
    assert not any(c in ("A'1", "A'5", "B'2") for c, r in by if r == "stim")
    # outside any stimulation: saturation and flat runs are marks of their own
    assert by[("B'1", "saturation")] == [(40.0, 43.0)] and by[("H'2", "flat")][0][0] <= 10.01 and by[("H'2", "flat")][0][1] >= 13.99
    # a saturated stretch inside the stimulation is the stimulation's, not a fault of the contact
    assert ("A'2", "saturation") not in by and ("A'4", "saturation") not in by
    # the aids' summaries leave the stimulation out as before
    assert res["stim_segments"] >= 2


def test_without_the_aids_only_the_stimulation_is_marked(tmp_path):
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43)])
    auto = mk.auto_marks(rec, None)
    assert {m["reason"] for m in auto} == {"stim"} and {m["channel"] for m in auto} == {"A'2", "A'3"}


def test_persons_decisions_change_the_marks_and_the_removed_contacts_have_none(tmp_path):
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43)])
    compute_quality(rec, tmp_path / "q")
    from eegstudio.seeg.quality import Quality
    auto = mk.auto_marks(rec, Quality(tmp_path / "q"))
    dismissed = [QcOverride("dismiss", "B'1", 39.0, 44.0, by="x", status="invalid")]
    added = [QcOverride("add", "H'1", 5.0, 6.0, by="x")]
    eff = mk.effective_marks(auto, dismissed + added)
    assert not any(m["channel"] == "B'1" for m in eff)
    assert any(m["channel"] == "H'1" and m["reason"] == "manual" and (m["start"], m["end"]) == (5.0, 6.0) for m in eff)
    eff2 = mk.effective_marks(auto, [], removed={"A'2"})
    assert not any(m["channel"] == "A'2" for m in eff2) and any(m["channel"] == "A'3" for m in eff2)
    c = mk.counts(eff)
    assert c["manual"]["marks"] == 1 and c["stim"]["contacts"] == 2


# ------------------------------------------------------------------------------------------------------------ S2 handling
def test_handled_intervals_follow_the_choices_and_the_reach(tmp_path):
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43)], flat=[("H'2", 10, 14)])
    compute_quality(rec, tmp_path / "q")
    from eegstudio.seeg.quality import Quality
    marks = mk.auto_marks(rec, Quality(tmp_path / "q"))
    assert mk.handled_intervals(rec, marks) == {}  # everything 'keep': nothing is touched
    only_bad = mk.handled_intervals(rec, marks, bad="linear")
    assert set(only_bad) == {"B'1", "H'2"} and only_bad["B'1"] == [(40000, 43000, "linear")]
    st = mk.handled_intervals(rec, marks, stim="linear")
    assert set(st) == {"A'2", "A'3"} and st["A'2"] == [(19000, 30000, "linear")]
    near = mk.handled_intervals(rec, marks, stim="linear", scope="near2")
    assert set(near) == {"A'1", "A'2", "A'3", "A'4", "A'5"}  # +-2 positions of the pair on shaft A (A'6 is 3 away from A'3)
    allc = mk.handled_intervals(rec, marks, stim="linear", scope="all")
    assert set(allc) == set(NAMES) and allc["H'4"] == [(19000, 30000, "linear")]
    with pytest.raises(ValueError):
        mk.handled_intervals(rec, marks, stim="smooth")
    assert mk.intervals_signature({}) == "" and mk.intervals_signature(near) != mk.intervals_signature(st)


def test_bridging_replaces_the_stretch_by_a_line_and_leaves_the_rest_bit_identical(tmp_path):
    rec = make(tmp_path, rail=[("B'1", 40, 43)])
    iv = {"B'1": [(40000, 43000, "linear")]}
    p = pr.ProcessParams(highpass_hz=0.5, lowpass_hz=100.0, out_fs=250.0, montage=pr.MontageSpec("monopolar"))
    kept = rec.contacts
    plain = pr.process_record(rec, p, set(), tmp_path / "r_plain", chunk_s=7.0)
    br = pr.process_record(rec, p, set(), tmp_path / "r_bridge", chunk_s=7.0, intervals=iv)
    assert br["handling"]["stretches"] == 1 and br["handling"]["seconds"] == 3.0
    a, b = np.load(tmp_path / "r_plain" / "main.npy"), np.load(tmp_path / "r_bridge" / "main.npy")
    i = kept.index("B'1")
    other = [k for k in range(len(kept)) if k != i]
    np.testing.assert_array_equal(a[other], b[other])  # other contacts: bit identical
    sat = slice(int(41 * 250), int(42.5 * 250))
    assert np.abs(a[i, sat]).max() > 5 * np.abs(b[i, sat]).max()  # the saturated step rings through the filter, the bridged line does not
    # the bridged raw samples are exactly the line between the neighbours (a chunk border inside the stretch changes nothing: the chunk is 7 s, the stretch 40-43 s)
    x = rec.read_uv(0, rec.samples, ["B'1"])[0].astype(np.float64)
    xb = x.copy()
    chunk = np.array([xb])
    mk.treat_chunk(rec, chunk, 0, ["B'1"], iv)
    left, right = x[39999], x[43000]
    np.testing.assert_allclose(chunk[0, 40000:43000], np.linspace(left, right, 3002)[1:-1], atol=1e-9)
    np.testing.assert_array_equal(chunk[0, :40000], x[:40000])
    # a stretch that straddles chunks gives the same as one chunk
    ch1 = np.array([x[30000:50000].copy()])
    mk.treat_chunk(rec, ch1, 30000, ["B'1"], iv)
    np.testing.assert_allclose(ch1[0], chunk[0, 30000:50000])
    del a, b
    gc.collect()


def test_bridge_at_the_ends_of_the_record_holds_the_neighbour(tmp_path):
    rec = make(tmp_path, seconds=20)
    x = rec.read_uv(0, rec.samples, ["A'1"]).astype(np.float64)
    y = x.copy()
    mk.treat_chunk(rec, y, 0, ["A'1"], {"A'1": [(0, 500, "linear"), (19500, 20000, "linear")]})
    assert np.all(y[0, :500] == x[0, 500]) and np.all(y[0, 19500:] == x[0, 19499])


def test_session_marks_intervals_and_the_result_key(tmp_path):
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43)])
    ses = SeegSession(rec, tmp_path / "work", operator="op")
    ses.compute_quality()
    key0 = ses.result_key()
    assert ses.intervals() == {}
    # while everything is 'keep', marks (and the person's decisions on them) do not touch the result key
    ses.save_overrides([QcOverride("add", "H'1", 5.0, 6.0, by="op")])
    assert ses.result_key() == key0
    p = pr.ProcessParams.from_json(ses.params.to_json())
    p.bad_handling = "linear"
    assert ses.set_params(p) == [] and ses.result_key() != key0
    assert set(ses.intervals()) == {"B'1", "H'1"}
    k1 = ses.result_key()
    ses.save_overrides([QcOverride("add", "H'1", 5.0, 7.0, by="op")])  # the person changes a mark that is handled: the result is stale
    assert ses.result_key() != k1
    assert ses.params.to_json()["stim_scope"] == "marked"
    ses.run()
    assert ses.result_state() == "fresh" and ses.result_info()["handling"]["contacts"] == 2
    ses.save_overrides([])
    assert ses.result_state() == "stale"
    bad = pr.ProcessParams(stim_handling="smooth")
    assert any("stim_handling" in x for x in bad.problems(1000.0))


# ------------------------------------------------------------------------------------------------------------ FIR main band
FIR_FS = 1000.0


def run_main(rec, tmp_path, name, **kw):
    p = pr.ProcessParams(montage=pr.MontageSpec("monopolar"), **kw)
    res = pr.process_record(rec, p, set(), tmp_path / name, chunk_s=9.0)
    return res, np.load(tmp_path / name / "main.npy")


def test_fir_design_hits_the_corners_and_the_stop_band():
    fs = 2000.0
    h1, h2 = pr.design_main_fir(fs, 4, 0.5, 120.0)
    assert (len(h1) - 1) // 2 % 4 == 0 and len(h1) % 2 == 1 and len(h2) % 2 == 1
    db = lambda h, f, rate: 20 * np.log10(pr._response(h, f, rate) + 1e-12)  # noqa: E731
    assert abs(db(h1, 120.0, fs) + 3.0) < 0.1 and abs(db(h2, 0.5, 500.0) + 3.0) < 0.1  # -3 dB at the corners, as for the Butterworth filters
    assert db(h1, 60.0, fs) > -0.05 and db(h2, 5.0, 500.0) > -0.05
    assert db(h1, 150.0, fs) < -60 and db(h2, 0.2, 500.0) < -40
    assert np.allclose(h1, h1[::-1]) and np.allclose(h2, h2[::-1])  # symmetric = linear phase


def test_fir_parameters_are_checked():
    p = pr.ProcessParams(main_filter="fir", lowpass_hz=230.0, out_fs=500.0)
    assert any("折叠" in x for x in p.problems(1000.0))
    assert pr.ProcessParams(main_filter="fir").problems(1000.0) == []
    assert any("不认识" in x for x in pr.ProcessParams(main_filter="box").problems(1000.0))
    assert any("太多个系数" in x for x in pr.ProcessParams(main_filter="fir", highpass_hz=0.001).problems(2000.0))


def test_fir_main_band_keeps_the_timing_and_the_length_and_blocks_the_rest(tmp_path):
    fs = FIR_FS
    n = int(fs * 90)
    t = np.arange(n) / fs
    rng = np.random.default_rng(5)
    burst = np.where(np.abs(t - 45.0) < 0.05, np.sin(2 * np.pi * 20 * (t - 45.0)) * 300, 0.0)  # a 20 Hz burst centred at 45 s
    sig = np.array([burst + 8 * rng.standard_normal(n) + 500 + 0.5 * t for _ in NAMES])  # + a DC offset and a drift
    sig[0] += 100 * np.sin(2 * np.pi * 300 * t)  # 300 Hz: out of the band
    rec = SeegRecord(write_seeg_record(tmp_path / "records", "REC", fs=fs, seconds=90, signal_uv=sig, names=NAMES, gain=0.390625))
    res_fir, y_fir = run_main(rec, tmp_path, "fir", main_filter="fir", lowpass_hz=100.0, out_fs=500.0)
    res_iir, y_iir = run_main(rec, tmp_path, "iir", main_filter="iir", lowpass_hz=100.0, out_fs=500.0)
    assert y_fir.shape == y_iir.shape == (len(NAMES), 45000)  # one output per sample at 500 Hz, the delay is taken out
    assert res_fir["main"]["causal"] is False and "FIR" in res_fir["main"]["filter"] and res_fir["main"]["delay_s"] > 3.0
    assert res_iir["main"]["causal"] is True
    # timing: the burst is centred at 45 s in the FIR output (the delay is taken out; the burst is symmetric)
    env = lambda y: np.abs(signal.hilbert(y[1] - np.median(y[1])))  # noqa: E731
    seg = slice(int(40 * 500), int(50 * 500))
    pk_fir = (np.argmax(env(y_fir)[seg]) + seg.start) / 500.0
    assert abs(pk_fir - 45.0) < 0.06, pk_fir
    # DC and drift are gone from the very beginning and to the very end (no start-up or end transient from the offset): the ends are quiet, like the middle
    quiet = lambda y: np.std(y[1, :int(5 * 500)])  # noqa: E731
    assert quiet(y_fir) < 12 and np.std(y_fir[1, -2500:]) < 12 and abs(np.mean(y_fir[1])) < 1.0
    # 300 Hz is removed before the decimation: it would fold to 500 - 300 = 200 Hz as a line 100 uV tall; at least 60 dB of it is gone (a line of amplitude A has |FFT| = A N / 2)
    spec = np.abs(np.fft.rfft(y_fir[0] - y_fir[1]))
    f = np.fft.rfftfreq(y_fir.shape[1], 1 / 500.0)
    assert spec[(f > 199.5) & (f < 200.5)].max() < 1e-3 * (100 * y_fir.shape[1] / 2)
    del y_fir, y_iir
    gc.collect()


def test_fir_blocks_do_not_change_the_result(tmp_path):
    rec = make(tmp_path, seconds=40)
    p = pr.ProcessParams(main_filter="fir", lowpass_hz=100.0, out_fs=250.0, montage=pr.MontageSpec("monopolar"))
    a = pr.process_record(rec, p, set(), tmp_path / "a", chunk_s=5.0)
    b = pr.process_record(rec, p, set(), tmp_path / "b", chunk_s=13.0)
    A, B = np.load(tmp_path / "a" / "main.npy"), np.load(tmp_path / "b" / "main.npy")
    assert A.shape == B.shape == (len(NAMES), 10000)
    np.testing.assert_allclose(A, B, atol=1e-3)
    del A, B
    gc.collect()


def test_fir_without_highpass_keeps_the_level(tmp_path):
    rec = make(tmp_path, seconds=30)
    p = pr.ProcessParams(main_filter="fir", highpass_hz=None, lowpass_hz=100.0, out_fs=250.0, montage=pr.MontageSpec("monopolar"))
    pr.process_record(rec, p, set(), tmp_path / "a", chunk_s=6.0)
    A = np.load(tmp_path / "a" / "main.npy")
    x = rec.read_uv(0, rec.samples, ["A'1"])[0]
    assert abs(A[0].mean() - x.mean()) < 3.0  # the 150 uV offset is kept (a low-pass only)
    json.loads((tmp_path / "a" / "result.json").read_text(encoding="utf-8"))
    del A
    gc.collect()


def test_command_line_marks_and_the_s2_options(tmp_path, capsys):
    from eegstudio.cli import main
    rec = make(tmp_path, stim=STIM, rail=[("B'1", 40, 43)], flat=[("H'2", 10, 14)])
    work = str(tmp_path / "work")
    assert main(["seeg-marks", str(rec.path), "--work", work]) == 0
    out = capsys.readouterr().out
    assert "only the stimulation is marked" in out and any(ln.startswith("stim ") for ln in out.splitlines()) and not any(ln.startswith("saturation ") for ln in out.splitlines())
    assert main(["seeg-quality", str(rec.path), "--work", work, "--quiet"]) == 0
    capsys.readouterr()
    assert main(["seeg-marks", str(rec.path), "--work", work, "--list", "3"]) == 0
    out = capsys.readouterr().out
    assert all(any(ln.startswith(k + " ") for ln in out.splitlines()) for k in ("saturation", "flat", "stim")) and "only the stimulation" not in out
    assert main(["seeg-process", str(rec.path), "--work", work, "--filter", "fir", "--stim-handling", "neighbours", "--stim-scope", "near2", "--bad-handling", "neighbours",
                 "--out-fs", "250", "--lowpass", "100", "--quiet"]) == 0
    ses = SeegSession(SeegRecord(rec.path), tmp_path / "work" / "seeg" / "REC")
    info = ses.result_info()
    assert info["main"]["causal"] is False and info["handling"]["stim"] == "neighbours" and info["handling"]["scope"] == "near2" and info["handling"]["contacts"] >= 7
    capsys.readouterr()
    assert main(["seeg-marks", str(rec.path), "--work", work]) == 0
    assert "S2 would bridge" in capsys.readouterr().out
    assert main(["seeg-process", str(rec.path), "--work", work, "--filter", "fir", "--lowpass", "240", "--quiet"]) == 2  # refused: the FIR's transition would fold into the band
    del info
    gc.collect()


def test_fir_designs_are_made_once_and_are_the_same_numbers():
    """The FIR designs are kept per set of numbers (the viewer's windows of a stage asked for them at every window): the same coefficients as designing anew, and a caller
    that writes into its copy changes nothing for the next one."""
    from eegstudio.seeg import process as pr
    h1, h2 = pr.design_main_fir(2000.0, 4, 0.5, 120.0)
    fresh1, fresh2 = pr._design_main_fir.__wrapped__(2000.0, 4, 0.5, 120.0)
    np.testing.assert_array_equal(h1, fresh1)
    np.testing.assert_array_equal(h2, fresh2)
    h1[:] = 0
    np.testing.assert_array_equal(pr.design_main_fir(2000.0, 4, 0.5, 120.0)[0], fresh1)
    hf = pr.design_hfo_fir(2000.0, (80.0, 240.0), (70.0, 250.0))
    np.testing.assert_array_equal(hf, pr._design_hfo_fir.__wrapped__(2000.0, (80.0, 240.0), (70.0, 250.0)))
    assert pr.design_main_fir(2000.0, 4, None, 120.0)[1] is None
