import numpy as np
import pytest
from scipy import signal

from eegstudio.viewer_core.display import DisplayFilter, apply_montage, montage_matrix, order_channels

FS = 500.0


def tone(f, seconds=20, amp=10.0):
    t = np.arange(int(seconds * FS)) / FS
    return amp * np.sin(2 * np.pi * f * t)


def band_rms(x, f0, f1):
    f, p = signal.welch(x, FS, nperseg=2048)
    m = (f >= f0) & (f <= f1)
    return float(np.sqrt(p[m].sum() * (f[1] - f[0])))


def test_inactive_filter_returns_the_same_array():
    x = np.ones((2, 100))
    assert DisplayFilter().apply(x, FS) is x


def test_bandpass_keeps_the_band_and_removes_slow_drift_and_fast_noise():
    x = (tone(10) + tone(0.1, amp=500) + tone(120, amp=50))[None]
    y = DisplayFilter(highpass=1.0, lowpass=40.0).apply(x, FS)[0]
    mid = slice(int(5 * FS), int(15 * FS))  # away from the edges
    assert band_rms(y[mid], 8, 12) > 0.9 * band_rms(x[0, mid], 8, 12)
    assert band_rms(y[mid], 0, 0.3) < 0.01 * band_rms(x[0, mid], 0, 0.3)
    assert band_rms(y[mid], 100, 140) < 0.01 * band_rms(x[0, mid], 100, 140)


def test_filter_is_zero_phase():
    x = tone(10)[None]
    y = DisplayFilter(highpass=1.0, lowpass=40.0).apply(x, FS)[0]
    mid = slice(int(5 * FS), int(15 * FS))
    lag = np.argmax(np.correlate(y[mid], x[0, mid], "full")) - (len(y[mid]) - 1)
    assert lag == 0


def test_notch_with_harmonics():
    x = (tone(10) + tone(50, amp=30) + tone(100, amp=20))[None]
    y1 = DisplayFilter(notch=50.0).apply(x, FS)[0]
    y2 = DisplayFilter(notch=50.0, harmonics=True).apply(x, FS)[0]
    mid = slice(int(5 * FS), int(15 * FS))
    assert band_rms(y1[mid], 48, 52) < 0.05 * band_rms(x[0, mid], 48, 52)
    assert band_rms(y1[mid], 98, 102) > 0.8 * band_rms(x[0, mid], 98, 102)  # 100 Hz survives a 50 Hz-only notch
    assert band_rms(y2[mid], 98, 102) < 0.05 * band_rms(x[0, mid], 98, 102)


def test_nan_stays_nan_and_does_not_spread():
    x = np.stack([tone(10), tone(10)])
    x[1, 3000:3100] = np.nan
    y = DisplayFilter(highpass=1.0, lowpass=40.0).apply(x, FS)
    assert np.isnan(y[1, 3000:3100]).all() and np.isfinite(y[0]).all() and np.isfinite(y[1, :3000]).all()


def test_validation():
    f = DisplayFilter(highpass=300.0)
    with pytest.raises(ValueError, match="Nyquist"):
        f.apply(np.zeros((1, 2000)), FS)
    with pytest.raises(ValueError, match="below"):
        DisplayFilter(highpass=40.0, lowpass=10.0).validate(FS)
    with pytest.raises(ValueError):
        DisplayFilter(highpass=1.0, order=0).validate(FS)


def test_average_montage_subtracts_the_mean_of_participating_channels():
    names = ["Fp1", "Fp2", "Cz", "EKG"]
    out, m = montage_matrix("average", names, exclude=("EKG",))
    x = np.array([[1.0], [2.0], [6.0], [100.0]], np.float32)
    y = apply_montage(x, m)
    assert out == names
    np.testing.assert_allclose(y[:3, 0], [1 - 3, 2 - 3, 6 - 3])  # mean of the three scalp channels = 3
    assert y[3, 0] == pytest.approx(100 - 3)  # an excluded channel is still shown, referenced to the same average
    with pytest.raises(ValueError):
        montage_matrix("average", ["Cz"])


def test_bipolar_double_banana_uses_only_complete_pairs_case_insensitively():
    names = ["FP1", "F3", "c3", "Cz", "Fz", "Pz"]
    out, m = montage_matrix("bipolar", names)
    assert out == ["Fp1-F3", "F3-C3", "Fz-Cz", "Cz-Pz"]
    x = np.arange(6, dtype=np.float32)[:, None] * 10  # FP1=0 F3=10 c3=20 Cz=30 Fz=40 Pz=50
    np.testing.assert_allclose(apply_montage(x, m)[:, 0], [0 - 10, 10 - 20, 40 - 30, 30 - 50])
    with pytest.raises(ValueError):
        montage_matrix("bipolar", ["X1", "X2"])


def test_nan_in_one_electrode_only_affects_the_outputs_that_use_it():
    names = ["Fp1", "F3", "C3"]
    _, m = montage_matrix("bipolar", names)  # Fp1-F3, F3-C3
    x = np.ones((3, 4), np.float32)
    x[0, 2] = np.nan
    y = apply_montage(x, m)
    assert np.isnan(y[0, 2]) and np.isfinite(y[1]).all() and np.isfinite(y[0, [0, 1, 3]]).all()


def test_unknown_montage_and_channel_order():
    with pytest.raises(ValueError):
        montage_matrix("nonsense", ["Cz"])
    names = ["Cz", "T6", "Fp1", "EKG", "Fp2"]
    assert order_channels(names, "file") == [0, 1, 2, 3, 4]
    assert [names[i] for i in order_channels(names, "clinical")] == ["Fp1", "Cz", "Fp2", "T6", "EKG"]
    with pytest.raises(ValueError):
        order_channels(names, "alphabetical")
