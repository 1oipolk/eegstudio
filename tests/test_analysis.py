"""Selection analysis against independent references: a hand-written Welch in numpy, theory for pure tones, scipy's own STFT."""
import numpy as np
import pytest
from scipy import signal as sps

from eegstudio.viewer_core import analysis as an
from eegstudio.viewer_core.analysis_view import Analyzer
from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.viewmodel import ViewModel

FS = 250.0
CH = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]


def tone(freq, amp, seconds=30, fs=FS, noise=0.0, seed=0):
    t = np.arange(int(seconds * fs)) / fs
    return amp * np.sin(2 * np.pi * freq * t) + np.random.default_rng(seed).normal(0, noise, t.size)


def manual_welch(x, fs, nper, nover):
    """Textbook Welch: Hann segments, mean removed per segment, |FFT|^2 / (fs * sum(w^2)), one-sided (x2 except DC and Nyquist)."""
    w = np.hanning(nper + 1)[:-1]  # periodic Hann, as scipy uses for spectral analysis
    step = nper - nover
    acc, k = 0, 0
    for a in range(0, len(x) - nper + 1, step):
        seg = x[a:a + nper] - x[a:a + nper].mean()
        acc = acc + np.abs(np.fft.rfft(seg * w)) ** 2
        k += 1
    p = acc / k / (fs * (w ** 2).sum())
    p[1:-1 if nper % 2 == 0 else None] *= 2
    return np.fft.rfftfreq(nper, 1 / fs), p


def test_psd_equals_an_independent_welch():
    x = tone(10, 20, noise=3.0) + tone(23, 5, seed=1)
    f, p = an.welch_psd(x, FS, an.SpectrumParams(window_s=2.0, overlap=0.5, fmax=100))
    f2, p2 = manual_welch(x, FS, 500, 250)
    np.testing.assert_allclose(f, f2[f2 <= 100])
    np.testing.assert_allclose(p[0], p2[f2 <= 100], rtol=1e-9)


def test_band_power_of_a_tone_is_amplitude_squared_over_two():
    x = tone(10, 20, seconds=60)  # 20 uV sine: power 200 uV^2, all of it in the alpha band
    f, p = an.welch_psd(x, FS)
    bp = an.band_powers(f, p)
    assert bp["α 8–13"][0] == pytest.approx(200.0, rel=0.02)
    assert bp["δ 0.5–4"][0] < 0.5 and bp["β 13–30"][0] < 0.5
    assert an.rms(x[None])[0] == pytest.approx(20 / np.sqrt(2), rel=1e-3)


def test_psd_total_power_matches_the_variance_parseval():
    x = np.random.default_rng(2).normal(0, 7.0, int(60 * FS))
    f, p = an.welch_psd(x, FS, an.SpectrumParams(fmax=FS / 2))
    assert p.sum() * (f[1] - f[0]) == pytest.approx(x.var(), rel=0.03)


def test_spectrogram_matches_scipy_and_places_a_chirp():
    t = np.arange(int(40 * FS)) / FS
    x = np.sin(2 * np.pi * (5 * t + 0.5 * (20 / 40) * t ** 2))  # 5 -> 25 Hz over 40 s
    prm = an.SpectrumParams(window_s=2.0, overlap=0.5, fmax=60)
    f, tt, s = an.spectrogram(x, FS, prm)
    f_ref, t_ref, s_ref = sps.spectrogram(x, FS, window="hann", nperseg=500, noverlap=250, detrend="constant", scaling="density", mode="psd")
    np.testing.assert_allclose(s, s_ref[f_ref <= 60])
    peak = f[s.argmax(axis=0)]
    inst = 5 + 20 / 40 * tt  # instantaneous frequency at the window centres
    assert np.abs(peak[2:-2] - inst[2:-2]).max() < 1.5


def test_line_ratio():
    x = tone(10, 10, seconds=40) + tone(50, 10, seconds=40)
    f, p = an.welch_psd(x, FS, an.SpectrumParams(fmax=100))
    r = an.line_ratio(f, p, an.SpectrumParams(fmax=100))[0]
    assert r == pytest.approx(0.5, abs=0.03)
    f2, p2 = an.welch_psd(tone(10, 10), FS, an.SpectrumParams(fmax=40))
    assert an.line_ratio(f2, p2, an.SpectrumParams(fmax=40)) is None  # 50 Hz is above the analysed range


def test_parameter_checks():
    with pytest.raises(an.AnalysisError):
        an.welch_psd(tone(10, 1, seconds=1), FS)
    with pytest.raises(an.AnalysisError):
        an.welch_psd(tone(10, 1), FS, an.SpectrumParams(fmax=500))
    with pytest.raises(an.AnalysisError):
        an.welch_psd(tone(10, 1), FS, an.SpectrumParams(overlap=1.0))


def make_vm(masks=None, scale=0.5):
    rng = np.random.default_rng(3)
    raw = np.array([tone(6 + 0.5 * i, 20, seconds=120, seed=i) for i in range(19)], np.float32) + rng.normal(0, 1, (19, int(120 * FS))).astype(np.float32)
    proc = (raw * scale).astype(np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, raw), "S7": ArraySource("S7", "最终", CH, FS, proc)}, CH, 120.0, masks_raw=masks or [], masks_final=masks or [])
    return vm


def test_a_b_comparison_reports_the_gain_in_decibels_and_notes_bad_channels():
    masks = [dict(channel="F3", start=10.0, end=50.0, reason="flat", status="invalid")]
    vm = make_vm(masks, scale=0.5)
    vm.set_selection(20.0, 40.0)
    az = Analyzer(vm)
    az.compare = True  # both panes side by side (the default is only the pane in use)
    t0, t1, origin = az.span()
    assert (t0, t1, origin) == (20.0, 40.0, "选区")
    res = az.run(t0, t1)
    assert [s.key for s in res.sides] == ["S0", "S7"]
    assert "F3" in res.sides[0].excluded and len(res.sides[0].rows) == 18 and res.notes
    rows = {r["name"]: r for r in res.table()}
    # B = 0.5 * A: every band is 20*log10(0.5) = -6.02 dB lower and the RMS halves
    for name in ("θ 4–8", "α 8–13", "β 13–30"):
        assert rows[name]["delta"] == pytest.approx(-6.02, abs=0.05)
    assert rows["RMS (µV)"]["b"] == pytest.approx(rows["RMS (µV)"]["a"] * 0.5, rel=1e-3)
    assert az.run(t0, t1) is res  # cached
    one = az.run(t0, t1, channel="C3")
    assert one.sides[0].rows == res.sides[0].rows and one.sides[0].mean_psd.shape == res.sides[0].mean_psd.shape
    peak = one.sides[0].freqs[one.sides[0].mean_psd.argmax()]
    assert peak == pytest.approx(7.0, abs=0.5)  # C3 is channel 2: 6 + 0.5 * 2 Hz
    with pytest.raises(an.AnalysisError):
        az.run(t0, t1, channel="Nope")


def test_span_rules():
    vm = make_vm()
    az = Analyzer(vm)
    vm.jump_to(60.0, span=30.0)
    assert az.span()[2] == "当前视图"
    vm.set_selection(10.0, 10.5)
    with pytest.raises(an.AnalysisError):
        az.span()
    vm.set_selection(0.0, 119.0)
    az.span()
    long = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, np.zeros((19, int(400 * FS)), np.float32))}, CH, 400.0)
    long.set_selection(0.0, 399.0)
    with pytest.raises(an.AnalysisError):
        Analyzer(long).span()


def test_overview_has_one_column_per_bin_and_follows_the_signal(tmp_path):
    x = np.zeros((19, int(120 * FS)), np.float32)
    t = np.arange(x.shape[1]) / FS
    x[:] = (np.sin(2 * np.pi * 10 * t) * np.where(t > 60, 40, 10))[None] + np.random.default_rng(0).normal(0, .5, x.shape)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, x), "S7": ArraySource("S7", "最终", CH, FS, x)}, CH, 120.0)
    az = Analyzer(vm)
    db = az.overview("S7", cache_dir=tmp_path, bins=24)
    assert db.shape == (5, 24) and np.isfinite(db).all()
    alpha = db[2]
    assert alpha[12:].mean() - alpha[:12].mean() == pytest.approx(20 * np.log10(4), abs=0.5)
    assert list(tmp_path.glob("spectrum_overview_*.npy")) and np.array_equal(az.overview("S7", cache_dir=tmp_path, bins=24), db)  # second call reads the cache
    img = an.overview_image(db)
    assert img.shape == (5, 24, 3) and img.dtype == np.uint8


def test_images():
    power = np.abs(np.random.default_rng(1).normal(size=(40, 30))) ** 2
    img, (lo, hi) = an.spectrogram_image(power)
    assert img.shape == (40, 30, 3) and hi > lo
    assert np.array_equal(an.colormap(np.array([0.0, 1.0]))[0], [68, 1, 84])
    assert tuple(an.colormap(np.array([np.nan]))[0]) == (225, 230, 235)


def test_analysis_works_on_the_pane_in_use_unless_compare_is_on():
    vm = make_vm(scale=0.5)
    az = Analyzer(vm)
    vm.set_pane_montage(1, "bipolar")  # the right pane has its own rows
    assert az.pane() == 0 and az.keys() == ["S0"] and len(az.rows()[0]) == 19
    vm.set_active_pane(1)
    assert az.pane() == 1 and az.keys() == ["S7"] and len(az.rows()[0]) == 18 and az.montage() == "bipolar"
    assert az.span()[:2] == (vm.vp(1).t0, vm.vp(1).t1)  # no selection: the view of that pane
    az.compare = True
    assert az.keys() == ["S0", "S7"] and az.rows()[0][0] == "Fp1-F3"  # both sides with the montage of the pane in use
    vm.mode = "single"
    assert az.pane() == 0 and az.keys() == ["S0"]
