"""The amplitude rules look at a copy without the common signal: a swing that every channel carries is an episode, not a fault of any channel; what stays large in one
channel is."""
import numpy as np
import pytest

from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import fit_qc

FS = 500
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4"]


def base(seconds=60, seed=0):
    return np.random.default_rng(seed).normal(0, 10.0, (len(NAMES), seconds * FS))


def swing(x, a, b, amp=3000.0, gains=None):
    """A slow swing of amplitude ``amp`` carried by the channels with the given gains (1 for all by default)."""
    t = np.arange((b - a) * FS) / FS
    s = amp * np.sin(2 * np.pi * 0.7 * t)
    for i in range(len(x)):
        x[i, a * FS:b * FS] += (1.0 if gains is None else gains[i]) * s
    return x


def fit(x, **q):
    return fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=q), None)


def reasons(items):
    return {r for i in items for r in i["reason"].split(";")}


def test_a_swing_all_channels_carry_is_an_episode_and_no_channels_large_amplitude():
    x = swing(base(), 20, 30)
    f = fit(x)
    assert "common_mode" in reasons(f.flags) and "high_amplitude" not in reasons(f.flags)
    assert not [c for c in f.calibration if "high_amplitude" in c["reason"]]  # (and the calibration is not kept away from the swing by an amplitude rule either)


def test_the_old_rule_would_have_called_every_channel_large():
    from eegstudio.pipeline.runner import diagnostic_detector
    from eegstudio.pipeline.engine.channel_quality import classify_rows
    from eegstudio.pipeline.engine.quality import initial_rows
    x = swing(base(), 20, 30)
    cfg = make_config(NAMES)
    cfg["quality"]["common_removal"] = False
    d = diagnostic_detector(FS, NAMES, cfg, None)
    d.c["common_removal"] = False
    rows = d.feed(x)
    assert sum("high_amplitude" in r["reasons"] for r in rows) > len(NAMES) * 5  # without the common signal taken away every channel is large for the whole swing


def test_a_channel_that_is_large_on_its_own_is_flagged_during_a_swing_too():
    x = swing(base(), 20, 30)
    x[2, 22 * FS:26 * FS] += np.random.default_rng(3).normal(0, 800.0, 4 * FS)  # F3 has its own large noise inside the swing
    f = fit(x)
    large = [i for i in f.flags if "high_amplitude" in i["reason"]]
    assert large and {i["channel"] for i in large} == {"F3"} and all(i["status"] == "suspect" for i in large)
    assert min(i["start"] for i in large) >= 22.0


def test_a_channel_that_carries_the_swing_the_other_way_round_is_not_large_either():
    gains = [1.0] * len(NAMES)
    gains[4] = -1.0  # C3, recorded against another reference
    x = swing(base(), 20, 30, gains=gains)
    assert "high_amplitude" not in reasons(fit(x).flags)


def test_nothing_changes_for_quiet_data_and_the_signal_is_not_touched():
    x = base()
    before = x.copy()
    f = fit(x)
    assert f.flags == [] and np.array_equal(x, before)
    assert not [m for m in f.masks if m["status"] == "invalid"]


def test_the_swing_threshold_is_on_the_peak_to_peak_of_the_common_signal():
    x = swing(base(), 20, 30, amp=800.0)  # 1.6 mV peak to peak: under the default 2 mV
    assert "common_mode" not in reasons(fit(x).flags)
    assert "common_mode" in reasons(fit(x, common_mode_ptp_uv=1000.0).flags)
    assert "common_mode" not in reasons(fit(swing(base(), 20, 30), common_mode_enabled=False).flags)


# ------------------------------------------------------------------------------------------------ a channel that carries the common signal the other way round
def anti_record(seconds=90):
    gains = [1.0] * len(NAMES)
    gains[4] = -1.0  # C3
    x = base(seconds)
    for a in range(10, seconds - 10, 20):  # a swing of 3 mV every 20 s, 10 s long
        swing(x, a, a + 10, gains=gains)
    return x


def test_a_channel_with_a_negative_gain_on_the_common_signal_is_found_and_kept_out_of_the_reference():
    x = anti_record()
    f = fit(x)
    anti = [c for c in f.calibration if "anti_phase" in c["reason"]]
    assert [(c["channel"], c["status"]) for c in anti] == [("C3", "suspect")] and anti[0]["end"] == pytest.approx(90.0) and 10.0 < anti[0]["start"] <= 25.0  # (known after 5 windows of a swing)
    assert [c for c in f.flags if c["reason"] == "anti_phase"] == anti  # shown to the person as well
    assert not [m for m in f.masks if m["status"] == "invalid"]  # nothing is masked: it is left out of the mean, no more
    assert not [c for c in fit(x, exclude_anti_phase=False).calibration if "anti_phase" in c["reason"]]


def test_the_average_reference_is_made_without_it_and_the_others_keep_less_of_the_swing():
    from eegstudio.pipeline.runner import run_record
    x = anti_record()

    def others_ptp(**q):
        cfg = make_config(NAMES, quality=q, processing=dict(reference="average"))
        res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg)
        y = res.signal[:, 30 * 250:40 * 250]  # (the swings are 10-20, 30-40, 50-60 and 70-80 s: this is the second)
        return float(np.median(np.delete(y.max(axis=1) - y.min(axis=1), 4)))

    with_it, without = others_ptp(exclude_anti_phase=False), others_ptp()
    assert without < 0.5 * with_it  # the mean no longer carries the swing the other way round: the others keep a fraction of what they kept
    assert without < 200.0


def test_the_robust_reference_does_not_need_it():
    from eegstudio.pipeline.runner import run_record
    x = anti_record()
    cfg = make_config(NAMES, quality=dict(exclude_anti_phase=False), processing=dict(reference="robust"))
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg)
    y = res.signal[:, 30 * 250:40 * 250]
    assert float(np.median(np.delete(y.max(axis=1) - y.min(axis=1), 4))) < 200.0  # it finds the channel by what it does to the others' residuals
