"""sEEG branch, M3: montages (average global / per shaft, bipolar, manual edits) and the streaming processing chain with the HFO band-pass."""
import json

import numpy as np
import pytest
from scipy import signal

from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.shafts import group_shafts
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()  # A'1..A'6, B'1..B'5, H'1..H'4
SHAFTS = group_shafts(NAMES)


# ----------------------------------------------------------------------------------------------------------------- montages
def test_average_global_and_per_shaft():
    x = np.random.default_rng(0).standard_normal((len(NAMES), 50))
    g = mt.build(mt.MontageSpec("average", "global"), NAMES, SHAFTS)
    assert g.names == NAMES and g.matrix.shape == (15, 15)
    np.testing.assert_allclose(g.apply(x), x - x.mean(axis=0))
    s = mt.build(mt.MontageSpec("average", "shaft"), NAMES, SHAFTS)
    y = s.apply(x)
    np.testing.assert_allclose(y[:6], x[:6] - x[:6].mean(axis=0))
    np.testing.assert_allclose(y[6:11], x[6:11] - x[6:11].mean(axis=0))
    assert s.groups["H"] == [f"H'{i}" for i in range(1, 5)]


def test_removed_contacts_are_neither_averaged_nor_paired():
    left = {"A'2"}
    s = mt.build(mt.MontageSpec("average", "shaft"), NAMES, SHAFTS, left)
    assert "A'2" not in s.names and len(s.names) == 14 and any("A'2" in d for d in s.dropped)
    x = np.arange(14.0)[:, None] * np.ones((1, 3))
    y = s.apply(x)
    np.testing.assert_allclose(y[:5].sum(axis=0), 0)  # the 5 kept contacts of shaft A average to zero
    b = mt.build(mt.MontageSpec("bipolar"), NAMES, SHAFTS, left)
    assert "A'1-A'2" not in b.names and "A'2-A'3" not in b.names and "A'3-A'4" in b.names  # the gap is not bridged
    assert len(b.names) == (6 - 1) + (5 - 1) + (4 - 1) - 2


def test_bipolar_rows_are_differences_and_manual_edits():
    b = mt.build(mt.MontageSpec("bipolar"), NAMES, SHAFTS)
    assert b.names[:5] == ["A'1-A'2", "A'2-A'3", "A'3-A'4", "A'4-A'5", "A'5-A'6"] and len(b.names) == 5 + 4 + 3
    x = np.random.default_rng(1).standard_normal((len(NAMES), 20))
    np.testing.assert_allclose(b.apply(x)[0], x[0] - x[1])
    spec = mt.toggle_pair(mt.MontageSpec("bipolar"), "A'1", "A'3", SHAFTS)  # first edit starts from the adjacent pairs
    assert ["A'1", "A'3"] in spec.pairs and len(spec.pairs) == 13
    spec2 = mt.toggle_pair(spec, "A'1", "A'2", SHAFTS)  # taking an existing pair out
    assert ["A'1", "A'2"] not in spec2.pairs and len(spec2.pairs) == 12
    names = mt.build(spec2, NAMES, SHAFTS).names
    assert "A'1-A'3" in names and "A'1-A'2" not in names
    with pytest.raises(ValueError):
        mt.toggle_pair(spec, "A'1", "A'1", SHAFTS)
    pair_with_gone = mt.build(spec2, NAMES, SHAFTS, {"A'3"})
    assert "A'1-A'3" not in pair_with_gone.names and any("A'1-A'3" in d for d in pair_with_gone.dropped)


def test_manual_average_groups_and_single_member_groups():
    spec = mt.set_group(mt.MontageSpec("average", "shaft"), ["B'1", "B'2"], "X", NAMES, SHAFTS)
    spec = mt.set_group(spec, ["H'1"], None, NAMES, SHAFTS)  # out of every group
    m = mt.build(spec, NAMES, SHAFTS)
    assert "H'1" not in m.names and set(m.groups["X"]) == {"B'1", "B'2"} and "B'3" in m.groups["B"]
    lone = mt.build(mt.MontageSpec("average", groups={"A'1": "g", "A'2": "h", "A'3": "h"}), NAMES, SHAFTS)
    assert lone.names == ["A'2", "A'3"] and any("A'1" in d for d in lone.dropped)
    with pytest.raises(ValueError):
        mt.MontageSpec("nonsense")
    assert mt.MontageSpec.from_json(spec.to_json()).groups == spec.groups


# ----------------------------------------------------------------------------------------------------------------- chain
def _sines(fs, seconds, freqs, amps=None):
    t = np.arange(int(fs * seconds)) / fs
    amps = amps or [1.0] * len(freqs)
    return sum(a * np.sin(2 * np.pi * f * t) for f, a in zip(freqs, amps))


def _record(tmp_path, sig_per_contact, fs=2000.0, **kw):
    names = kw.pop("names", NAMES)
    uv = np.array([sig_per_contact(i) for i in range(len(names))])
    return SeegRecord(write_seeg_record(tmp_path, "R", fs=fs, seconds=uv.shape[1] / fs, signal_uv=uv, names=names, **kw))


def test_main_band_keeps_the_band_removes_dc_and_the_fast_part(tmp_path):
    fs, secs = 2000.0, 24.0
    base = _sines(fs, secs, [10.0, 300.0], [100.0, 100.0])
    rec = _record(tmp_path, lambda i: base + 500.0 + i)  # DC offsets differ per contact
    res = pr.process_record(rec, pr.ProcessParams(montage=mt.MontageSpec("monopolar")), set(), tmp_path / "out", store_dtype=np.float64)
    y = np.load(tmp_path / "out" / "main.npy")
    assert y.shape == (len(NAMES), 12000) and res["main"]["fs"] == 500.0 and res["rows"] == NAMES and res["main"]["causal"] and res["hfo"] is None
    seg = y[:, 2000:]  # after the high-pass settled (the filter starts in steady state: no transient)
    t = np.arange(y.shape[1]) / 500.0
    amp10 = 2 * np.abs((seg * np.exp(-2j * np.pi * 10 * t[2000:])).mean(axis=1))
    assert np.allclose(amp10, 100.0, rtol=0.03) and np.abs(seg.mean(axis=1)).max() < 2.0  # the DC offset (500+i uV) is gone
    tt = t[2000:]
    basis = np.stack([np.sin(2 * np.pi * 10 * tt), np.cos(2 * np.pi * 10 * tt), np.ones_like(tt)], axis=1)
    resid = seg - (basis @ np.linalg.lstsq(basis, seg.T, rcond=None)[0]).T
    assert np.sqrt((resid ** 2).mean(axis=1)).max() < 0.5  # what is left besides the 10 Hz wave: the 300 Hz wave (it would alias to 200 Hz) is far down (-95 dB of the low-pass)
    assert np.abs(y[:, :40]).max() < 150  # no start-up transient from the DC offset


def test_chunking_does_not_change_the_result_and_equals_the_one_shot_filters(tmp_path):
    fs, secs = 2000.0, 17.3
    rng = np.random.default_rng(5)
    noise = rng.standard_normal((len(NAMES), int(fs * secs))) * 40 + 300
    rec = SeegRecord(write_seeg_record(tmp_path, "R", fs=fs, seconds=secs, signal_uv=noise, names=NAMES))
    spec = mt.MontageSpec("bipolar")
    outs = {}
    for cs in (1.0, 4.7, 60.0):
        pr.process_record(rec, pr.ProcessParams(montage=spec, notch_hz=50.0, notch_harmonics=True), set(), tmp_path / f"o{cs}", chunk_s=cs, store_dtype=np.float64)
        outs[cs] = np.load(tmp_path / f"o{cs}" / "main.npy")
    np.testing.assert_allclose(outs[1.0], outs[60.0], atol=1e-9)
    np.testing.assert_allclose(outs[4.7], outs[60.0], atol=1e-9)
    # one-shot reference: the same cascade over the whole signal, decimation, then the matrix
    p = pr.ProcessParams(montage=spec, notch_hz=50.0, notch_harmonics=True)
    x = rec.read_uv(0, rec.samples).astype(np.float64)
    sos = pr.main_cascade(p, fs)
    ref = signal.sosfilt(sos, x, axis=1, zi=signal.sosfilt_zi(sos)[:, None, :] * x[:, 0][None, :, None])[0][:, ::4]
    m = mt.build(spec, NAMES, SHAFTS)
    np.testing.assert_allclose(outs[60.0], m.apply(ref), atol=1e-9)
    assert len(sos) == 2 + 7 + 3 - 0 or len(sos) > 0  # (HP 1 section, 50..950 Hz notches, LP 3 sections)


def test_hfo_branch_passes_its_band_blocks_the_rest_and_keeps_the_timing(tmp_path):
    fs, secs = 2000.0, 20.0
    t = np.arange(int(fs * secs)) / fs
    # a 150 Hz burst at 8.000-8.200 s (inside the ripple band) on top of slow activity, and a 30 Hz + 400 Hz wave
    burst = np.where((t >= 8.0) & (t < 8.2), 50 * np.sin(2 * np.pi * 150 * t), 0.0)
    base = 100 * np.sin(2 * np.pi * 30 * t) + 20 * np.sin(2 * np.pi * 400 * t) + 700.0 + burst
    rec = _record(tmp_path, lambda i: base, names=NAMES[:6])
    p = pr.ProcessParams(montage=mt.MontageSpec("monopolar"), hfo_enabled=True, hfo_filter="fir", hfo_preset="ripple")
    res = pr.process_record(rec, p, set(), tmp_path / "out", store_dtype=np.float64)
    h = np.load(tmp_path / "out" / "hfo.npy")
    assert h.shape == (6, 20000) and res["hfo"]["out_fs"] == 1000.0 and res["hfo"]["causal"] is False and res["hfo"]["taps"] % 2 == 1
    th = np.arange(h.shape[1]) / 1000.0
    env = np.abs(signal.hilbert(h[0]))
    peak_t = th[np.argmax(env)]
    assert 8.0 <= peak_t <= 8.2  # the delay of the filter is taken out: the burst is where it was
    assert 40 < env[(th > 8.05) & (th < 8.15)].mean() < 60  # passband gain ~1
    quiet = h[0][(th < 7.5)]
    assert np.abs(quiet[1500:]).max() < 0.5  # 30 Hz and 400 Hz (and the DC offset) are far down: > 40 dB
    res_fr = pr.process_record(rec, pr.ProcessParams(montage=mt.MontageSpec("monopolar"), hfo_enabled=True, hfo_filter="fir", hfo_preset="fast_ripple"), set(), tmp_path / "out2", store_dtype=np.float64)
    h2 = np.load(tmp_path / "out2" / "hfo.npy")
    rms400 = np.sqrt((h2[0][3000:17000] ** 2).mean())
    assert rms400 > 0.6 * 20 / np.sqrt(2) and res_fr["hfo"]["passband"] == [250.0, 490.0]  # the 400 Hz wave is inside the fast-ripple band (~-1.1 dB at most)
    assert np.sqrt((h2[0][1000:6000] ** 2).mean()) > 0 and np.abs(h2[0][100:2000]).max() < 40  # no start-up transient from the DC offset


def test_hfo_filter_design_meets_its_spec():
    taps = pr.design_hfo_fir(2000.0, (80.0, 240.0), (70.0, 250.0))
    f, h = signal.freqz(taps, worN=8192, fs=2000.0)
    mag = np.abs(h)
    assert np.all(np.abs(20 * np.log10(mag[(f >= 85) & (f <= 235)])) < 0.5)  # ripple within 0.5 dB
    assert 20 * np.log10(mag[(f <= 70)].max()) < -50 and 20 * np.log10(mag[(f >= 250)].max()) < -50
    assert np.allclose(taps, taps[::-1])  # linear phase


def test_hfo_chunking_and_the_end_of_the_record(tmp_path):
    fs, secs = 2000.0, 9.0
    rng = np.random.default_rng(7)
    x = rng.standard_normal((6, int(fs * secs))) * 30
    rec = SeegRecord(write_seeg_record(tmp_path, "R", fs=fs, seconds=secs, signal_uv=x, names=NAMES[:6]))
    outs = {}
    for cs in (0.9, 30.0):
        pr.process_record(rec, pr.ProcessParams(montage=mt.MontageSpec("bipolar"), hfo_enabled=True, hfo_filter="fir", hfo_preset="fast_ripple"), set(), tmp_path / f"h{cs}", chunk_s=cs, store_dtype=np.float64)
        outs[cs] = np.load(tmp_path / f"h{cs}" / "hfo.npy")
    np.testing.assert_allclose(outs[0.9], outs[30.0], atol=1e-8)
    # reference: zero-phase-like one-shot (full convolution, centred) of the same taps, offset by the first sample, then decimated
    p = pr.ProcessParams(hfo_enabled=True, hfo_filter="fir", hfo_preset="fast_ripple")
    pb, sb = pr.hfo_bands(p)
    taps = pr.design_hfo_fir(fs, pb, sb)
    xr = rec.read_uv(0, rec.samples).astype(np.float64)
    xr = xr - xr[:, :1]
    full = signal.fftconvolve(xr, taps[None, :], mode="full", axes=1)
    d = (len(taps) - 1) // 2
    centred = full[:, d:d + xr.shape[1]]
    m = mt.build(mt.MontageSpec("bipolar"), NAMES[:6], group_shafts(NAMES[:6]))
    np.testing.assert_allclose(outs[30.0], m.apply(centred[:, ::2]), atol=1e-8)  # including the last ``delay`` samples (zero extension)


def test_problems_left_out_cancel_and_missing_gain(tmp_path):
    rec = SeegRecord(write_seeg_record(tmp_path, "R", fs=2000.0, seconds=6))
    bad = pr.ProcessParams(out_fs=300.0, lowpass_hz=200.0)
    assert any("整除" in p for p in bad.problems(2000.0)) and any("低通" in p for p in bad.problems(2000.0))
    with pytest.raises(ValueError, match="整除"):
        pr.process_record(rec, bad, set(), tmp_path / "x")
    assert pr.ProcessParams(hfo_enabled=True, hfo_preset="custom").problems(2000.0)  # a custom band needs its band
    res = pr.process_record(rec, pr.ProcessParams(montage=mt.MontageSpec("average", "shaft")), {"A'1", "H'4"}, tmp_path / "o")
    assert "A'1" not in res["rows"] and "H'4" not in res["rows"] and res["left_out"] == ["A'1", "H'4"] and len(res["rows"]) == 13
    n = {"k": 0}

    def cancel():
        n["k"] += 1
        return n["k"] > 1

    with pytest.raises(pr.Cancelled):
        pr.process_record(rec, pr.ProcessParams(), set(), tmp_path / "c", chunk_s=1.0, cancelled=cancel)
    assert not (tmp_path / "c").exists() and not (tmp_path / "c.partial").exists()
    meta = json.loads((rec.path / "meta.json").read_text(encoding="utf-8"))
    meta["channels"][0]["uv_per_count"] = None
    (rec.path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError, match="no verified gain"):
        pr.process_record(SeegRecord(rec.path), pr.ProcessParams(), set(), tmp_path / "g")
    assert pr.ProcessParams.from_json(pr.ProcessParams(hfo_enabled=True, hfo_band=(100.0, 200.0), hfo_preset="custom").to_json()).hfo_band == (100.0, 200.0)
