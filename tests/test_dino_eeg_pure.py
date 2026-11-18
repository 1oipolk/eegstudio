"""Numpy-only parts of the DINO-EEG adapter (no torch, no weights needed)."""
import numpy as np

from eegstudio.detectors.dino_eeg import (FREQUENCY, N_FREQ, STFT_HOP_S, channelwise_nms, merge_across_channels, stft_image,
                                          tcp_signals)


def box(ch, a, b, s, cat=1):
    return dict(channel=ch, start=a, end=b, score=s, category=cat)


def test_nms_keeps_best_and_drops_any_overlap_within_a_channel():
    preds = [box("A", 10, 20, 0.5), box("A", 15, 30, 0.9), box("A", 40, 50, 0.4), box("B", 12, 18, 0.6)]
    kept = channelwise_nms(preds, 0.0)
    a = sorted((p["start"], p["end"]) for p in kept if p["channel"] == "A")
    assert a == [(15, 30), (40, 50)]  # the 10-20 box overlaps the better 15-30 box
    assert [p for p in kept if p["channel"] == "B"][0]["start"] == 12  # other channel unaffected


def test_merge_unions_overlapping_boxes_and_uses_min_score():
    preds = [box("A", 10, 20, 0.8), box("B", 18, 35, 0.5), box("C", 60, 70, 0.9), box("A", 100, 110, 0.36)]
    ev = merge_across_channels(preds, score_threshold=0.37)
    assert [(e.start, e.end, e.score) for e in ev] == [(10, 35, 0.5), (60, 70, 0.9)]  # the 0.36 box is below threshold
    assert ev[0].channels == ("A", "B")


def test_merge_touching_boxes_are_separate_events():
    ev = merge_across_channels([box("A", 0, 10, 0.9), box("B", 10, 20, 0.9)], 0.37)
    assert len(ev) == 2


def test_stft_image_shape_columns_sum_to_one_and_time_axis():
    n = FREQUENCY * 100
    x = np.random.default_rng(0).normal(size=n).astype(np.float32)
    img = stft_image(x)
    assert img.shape[0] == N_FREQ and img.dtype == np.float32
    np.testing.assert_allclose(img.sum(axis=0), 1.0, atol=1e-4)
    assert abs(img.shape[1] * STFT_HOP_S - 100) < 2  # one column per 0.5 s (+ boundary frame)
    assert (img > 0).all()


def test_tcp_pairs_follow_available_electrodes_and_are_bipolar_differences():
    fs = 500.0
    t = np.arange(int(fs * 30)) / fs
    names = ["Fp1", "F7", "T3", "T5", "O1", "Fp2", "F8", "T4", "T6", "O2", "C3", "Cz", "C4", "F3", "P3", "F4", "P4"]
    rng = np.random.default_rng(1)
    chans = {n: np.sin(2 * np.pi * (5 + i) * t) * 10 + rng.normal(0, 1, t.size) for i, n in enumerate(names)}
    pairs = tcp_signals(chans, fs, notch_hz=None)
    assert "FP1-F7" in pairs and "T6-O2" in pairs and "CZ-C4" in pairs
    assert "A1-T3" not in pairs and "T4-A2" not in pairs  # no ear electrodes -> those two pairs are skipped
    assert len(pairs) == 20
    assert all(len(v) == 30 * FREQUENCY for v in pairs.values())
    # same signal in both electrodes -> zero bipolar signal
    same = {n: chans["Fp1"] for n in ("Fp1", "F7")}
    assert np.abs(tcp_signals(same, fs, notch_hz=None)["FP1-F7"]).max() < 1e-6


def test_names_are_matched_case_insensitively():
    t = np.arange(5000) / 500.0
    a = tcp_signals({"FP1": np.sin(t), "F7": np.cos(t)}, 500.0, notch_hz=None)
    b = tcp_signals({"Fp1": np.sin(t), "f7": np.cos(t)}, 500.0, notch_hz=None)
    assert list(a) == list(b) == ["FP1-F7"]
