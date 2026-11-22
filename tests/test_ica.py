import numpy as np
import pytest

from eegstudio.viewer_core import ica as ic
from eegstudio.viewer_core.display import apply_montage

FS = 250.0
CH = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]


def mixture(seconds=90, seed=0):
    """Three known sources mixed into 19 channels: an alpha rhythm (posterior), blinks (frontal, slow), muscle bursts (temporal, fast), plus noise."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    alpha = np.sin(2 * np.pi * 10 * t) * (1 + 0.5 * np.sin(2 * np.pi * 0.2 * t))
    blink = np.zeros_like(t)
    for c in np.arange(5, seconds, 4.0):
        blink += np.exp(-0.5 * ((t - c) / 0.12) ** 2)
    muscle = rng.normal(size=t.size)
    from scipy.signal import butter, sosfiltfilt
    muscle = sosfiltfilt(butter(4, [25, 45], "bandpass", fs=FS, output="sos"), muscle) * (1 + np.sin(2 * np.pi * 0.1 * t) ** 2)
    pos = {n: i for i, n in enumerate(CH)}
    a_alpha, a_blink, a_muscle = np.zeros(19), np.zeros(19), np.zeros(19)
    for n, v in (("O1", 1.0), ("O2", 1.0), ("P3", .6), ("Pz", .7), ("P4", .6)):
        a_alpha[pos[n]] = v
    for n, v in (("Fp1", 1.0), ("Fp2", 1.0), ("F7", .5), ("F8", .5), ("Fz", .3)):
        a_blink[pos[n]] = v
    for n, v in (("T3", 1.0), ("T4", 1.0), ("T5", .5), ("T6", .5), ("F7", .3), ("F8", .3)):
        a_muscle[pos[n]] = v
    sources = np.stack([alpha / alpha.std() * 12, blink / blink.std() * 25, muscle / muscle.std() * 8])
    mixing = np.stack([a_alpha, a_blink, a_muscle], axis=1)
    x = mixing @ sources + rng.normal(0, 1.0, (19, t.size))
    return x, sources, mixing


def test_recovers_known_sources_and_scalp_projections():
    x, src, a_true = mixture()
    m = ic.fit_ica(x, FS, CH, seed=1)
    assert m.unmix.shape == (m.k, 19) and m.mixing.shape == (19, m.k)
    act = m.unmix @ (x - x.mean(axis=1, keepdims=True))
    for s in range(3):
        best = max(abs(np.corrcoef(act[k], src[s])[0, 1]) for k in range(m.k))
        assert best > 0.9, (s, best)
    # the blink component's scalp map is the frontal one
    blink_k = max(range(m.k), key=lambda k: abs(np.corrcoef(act[k], src[1])[0, 1]))
    w = np.abs(m.mixing[:, blink_k])
    assert CH[int(np.argmax(w))] in ("Fp1", "Fp2")
    assert np.allclose(np.sort(m.variance)[::-1], np.sort(m.variance)[::-1]) and m.variance[0] >= m.variance[-1]  # ordered by carried variance


def test_hints_follow_topography_and_spectrum():
    x, src, _ = mixture(seed=2)
    m = ic.fit_ica(x, FS, CH, seed=0)
    act = m.unmix @ (x - x.mean(axis=1, keepdims=True))
    kind = {s: m.hints[max(range(m.k), key=lambda k: abs(np.corrcoef(act[k], src[s])[0, 1]))] for s in range(3)}
    assert kind[0] == "脑电样" and kind[1] == "疑似眼动" and kind[2] == "疑似肌电", kind
    line = FS and np.sin(2 * np.pi * 50 * np.arange(x.shape[1]) / FS) * 15
    y = x + np.outer(np.linspace(0.2, 1.0, 19), line)
    m2 = ic.fit_ica(y, FS, CH, seed=0, band=(1.0, 80.0))
    assert "疑似工频" in m2.hints


def test_removing_the_blink_component_removes_the_blink_and_keeps_the_rest():
    x, src, a_true = mixture(seed=3)
    m = ic.fit_ica(x, FS, CH, seed=0)
    act = m.unmix @ (x - x.mean(axis=1, keepdims=True))
    k = max(range(m.k), key=lambda k: abs(np.corrcoef(act[k], src[1])[0, 1]))
    clean = apply_montage(x.astype(np.float32), m.clean_matrix([k]))
    fp1 = CH.index("Fp1")
    blink_before = abs(np.corrcoef(x[fp1], src[1])[0, 1])
    blink_after = abs(np.corrcoef(clean[fp1], src[1])[0, 1])
    assert blink_before > 0.8 and blink_after < 0.4
    o1 = CH.index("O1")
    assert abs(np.corrcoef(clean[o1], src[0])[0, 1]) > 0.9  # the posterior rhythm is untouched
    assert np.allclose(m.clean_matrix([]), np.eye(19), atol=1e-6)


def test_unusable_channels_pass_through_and_rank_deficiency_is_handled():
    x, _, _ = mixture(seed=4)
    x[CH.index("Cz")] = np.nan  # masked channel
    x[CH.index("Pz")] = 0.0  # zeroed channel
    avg = x.copy()
    ok = np.isfinite(x).all(axis=1) & (x.std(axis=1) > 0)
    avg[ok] -= avg[ok].mean(axis=0)  # average reference: rank n-1
    m = ic.fit_ica(avg, FS, CH, seed=0)
    assert "Cz" not in m.used and "Pz" not in m.used and len(m.used) == 17 and m.k <= 16
    cm = m.clean_matrix([0])
    for name in ("Cz", "Pz"):
        i = CH.index(name)
        assert cm[i, i] == 1.0 and np.abs(np.delete(cm[i], i)).max() == 0 and np.abs(np.delete(cm[:, i], i)).max() == 0  # untouched rows and columns


def test_errors():
    x, _, _ = mixture(seconds=90)
    with pytest.raises(ic.IcaError, match="20"):
        ic.fit_ica(x[:, : int(10 * FS)], FS, CH)
    bad = np.full_like(x, np.nan)
    bad[:3] = x[:3]
    with pytest.raises(ic.IcaError, match="4"):
        ic.fit_ica(bad, FS, CH)


def test_display_scaling_and_determinism():
    x, _, _ = mixture(seed=5)
    a, b = ic.fit_ica(x, FS, CH, seed=7), ic.fit_ica(x, FS, CH, seed=7)
    assert np.allclose(a.unmix, b.unmix)
    from scipy.signal import butter, sosfiltfilt
    band = sosfiltfilt(butter(4, [1, 40], "bandpass", fs=FS, output="sos"), x - x.mean(axis=1, keepdims=True), axis=1)
    comp = apply_montage(band.astype(np.float32), a.display_unmix())
    assert np.allclose(comp.std(axis=1), ic.COMPONENT_SCALE_UV, rtol=0.05)  # 10 uV per SD on the band the fit used
    assert a.component_names[:2] == ["IC1", "IC2"]


def test_topography_picture():
    w = np.zeros(19)
    w[CH.index("Fp1")] = w[CH.index("Fp2")] = 1.0
    img = ic.topo_rgb(w, CH, 40)
    assert img.shape == (40, 40, 3) and img.dtype == np.uint8
    top, bottom = img[5:10, 14:26].reshape(-1, 3).mean(axis=0), img[28:34, 14:26].reshape(-1, 3).mean(axis=0)
    assert top[1] < bottom[1] - 25 and top[0] >= top[2]  # saturated red at the front, nearly white at the back
    assert (img[0, 0] == 235).all()  # outside the head


def test_hints_and_regions_work_on_rows_that_are_bipolar_pairs():
    """The same three sources seen through the double banana: a pair belongs to a region when either of its electrodes does, so the blink is still frontal."""
    from eegstudio.viewer_core.display import montage_matrix
    assert ic._in_region("F3", ic.FRONTAL) and not ic._in_region("C3", ic.FRONTAL) and ic._in_region("Fp1-F3", ic.FRONTAL) and ic._in_region("F7-T3", ic.TEMPORAL)
    assert not ic._in_region("C3-P3", ic.FRONTAL) and not ic._in_region("C3-P3", ic.TEMPORAL) and ic._in_region("t3-t5", ic.TEMPORAL)  # (case does not matter)
    x, src, _ = mixture(seed=2)
    names, matrix = montage_matrix("bipolar", CH)
    pairs = apply_montage(x, matrix).astype(np.float64)
    m = ic.fit_ica(pairs, FS, list(names), seed=0)
    act = m.unmix @ (pairs - pairs.mean(axis=1, keepdims=True))
    kind = {s: m.hints[max(range(m.k), key=lambda k: abs(np.corrcoef(act[k], src[s])[0, 1]))] for s in range(3)}
    assert kind[1] == "疑似眼动" and kind[2] == "疑似肌电", kind  # (the alpha is whatever the spectrum says: pairs of the occipital chain cancel much of it)
    img = ic.topo_rgb(m.mixing[:, 0], list(names))  # pairs have no position: a grey picture, not an error
    assert img.shape == (44, 44, 3) and (img == 235).all()
