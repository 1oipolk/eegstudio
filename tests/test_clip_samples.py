"""Clipping sample by sample (ClipTracker), the policy switch (zero / flag) and what the model is blinded by (integrity masks)."""
import numpy as np
import pytest

from eegstudio.detectors.base import BranchReader, integrity_masks
from eegstudio.pipeline import cards
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.engine.channel_quality import ClipTracker
from eegstudio.pipeline.masks import annotated
from eegstudio.pipeline.runner import fit_qc, run_record

FS = 500
GAIN = 0.09765625
NAMES = ["Fp1", "Fp2", "F3", "F4"]
LIM = [(-32255 * GAIN, 32255 * GAIN, 3 * GAIN)] * len(NAMES)
LEVEL = 32255 * GAIN


def tracker(**kw):
    return ClipTracker(FS, NAMES, LIM, **kw)


def signal(seconds=30):
    return np.random.default_rng(1).normal(0, 10, (len(NAMES), seconds * FS))


def test_a_plateau_is_masked_from_its_first_sample_to_a_hold_after_its_last():
    x = signal()
    x[0, 5000:5100] = LEVEL  # t = 10.000 .. 10.198 s
    x[1, 8000:8100] = -LEVEL
    t = tracker(hold_seconds=0.1)
    t.feed(x)
    items = t.finish()
    assert [(i["channel"], i["start"]) for i in items] == [("Fp1", 10.0), ("Fp2", 16.0)]
    assert items[0]["end"] == pytest.approx(10.2 + 0.1) and items[0]["reason"] == "saturation" and items[0]["status"] == "invalid" and items[0]["lead"] == 0.0


def test_the_result_does_not_depend_on_how_the_signal_is_cut_into_chunks():
    x = signal()
    x[0, 4990:5100] = LEVEL  # a plateau
    x[0, 5150:5160] = LEVEL  # another one, 50 samples later (inside the hold): one interval
    x[2, 9000:9300] = -LEVEL
    x[3, 14999:15001] = LEVEL  # a plateau that straddles a boundary of 1 s
    whole = tracker()
    whole.feed(x)
    expected = whole.finish()
    for chunk in (1, 7, 250, 333, 500, 999, 4000):
        t = tracker()
        for k in range(0, x.shape[1], chunk):
            t.feed(x[:, k:k + chunk])
        assert t.finish() == expected, chunk
    a = whole
    assert len([i for i in a.items if i["channel"] == "Fp1"]) == 1  # the two plateaus run into one interval


def test_a_single_sample_at_the_level_is_not_a_plateau_and_plateaus_far_apart_stay_apart():
    x = signal()
    x[0, 3000] = LEVEL
    x[1, 3000:3002] = LEVEL  # two in a row: a plateau
    x[1, 6000:6002] = LEVEL  # (1 s later: not joined)
    t = tracker(hold_seconds=0.1, min_run=2)
    t.feed(x)
    items = t.finish()
    assert not [i for i in items if i["channel"] == "Fp1"]
    assert [i["start"] for i in items if i["channel"] == "Fp2"] == [6.0, 12.0]
    one = tracker(min_run=1)
    one.feed(x)
    assert [i["start"] for i in one.finish() if i["channel"] == "Fp1"] == [6.0]


def test_the_hold_is_cut_at_the_end_of_the_record_and_a_plateau_at_the_end_counts():
    x = signal(10)
    x[0, -20:] = LEVEL
    t = tracker(hold_seconds=1.0)
    t.feed(x)
    (item,) = t.finish()
    assert item["start"] == pytest.approx(10 - 20 / FS) and item["end"] == pytest.approx(10.0)


def test_non_finite_samples_are_not_clipped():
    x = signal()
    x[0, 100:200] = np.nan
    t = tracker()
    t.feed(x)
    assert t.finish() == []


# ------------------------------------------------------------------------------------------------ in the first round
def clipped_record(seconds=60):
    x = signal(seconds)
    for k in range(5):  # plateaus now and then in one channel
        a = (10 + 8 * k) * FS
        x[0, a:a + 80] = LEVEL
    return x


def qc(x, **quality):
    cfg = make_config(NAMES, quality=quality)
    return fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, [(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES)), cfg


def test_the_first_round_masks_the_plateaus_and_only_them():
    fit, _ = qc(clipped_record(), common_mode_enabled=False)
    sat = [m for m in fit.masks if "saturation" in m["reason"]]
    assert [m["channel"] for m in sat] == ["Fp1"] * 5 and [m["start"] for m in sat] == [10.0, 18.0, 26.0, 34.0, 42.0]
    assert all(m["end"] - m["start"] == pytest.approx(80 / FS + 0.1) for m in sat) and all(m.get("lead", 0) == 0 for m in sat)  # the gate starts where the plateau does
    assert fit.clip["level_counts"] == 32255


def test_the_old_window_rule_is_a_switch_and_masks_much_more():
    x = clipped_record()
    old, _ = qc(x, clip_per_sample=False)
    new, _ = qc(x)
    cover = lambda fit: sum(m["end"] - m["start"] for m in fit.masks if "saturation" in m["reason"])
    assert cover(old) > 3 * cover(new)  # a window of 2 s + the hold, for 0.16 s of clipping


def test_flag_only_keeps_the_signal_and_marks_the_plateaus_as_suspect():
    x = clipped_record()
    zero = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=dict(common_mode_enabled=False)), limits=[(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES))
    flag_cfg = make_config(NAMES, quality=dict(common_mode_enabled=False, clip_policy="flag"))
    flag = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, flag_cfg, limits=[(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES))
    assert [m for m in zero.quality_masks if "saturation" in m["reason"]] and not [f for f in zero.quality_flags if "saturation" in f["reason"]]
    assert not [m for m in flag.quality_masks if "saturation" in m["reason"]]
    marks = [f for f in flag.quality_flags if "saturation" in f["reason"]]
    assert len(marks) == 5 and all(f["status"] == "suspect" and f["channel"] == "Fp1" for f in marks)
    assert zero.signal[0, 10 * 250 + 20] == 0.0 and flag.signal[0, 10 * 250 + 20] != 0.0  # (output at 250 Hz) inside the plateau at 10 s


def test_the_card_has_few_clip_parameters_and_the_details_are_not_on_it():
    keys = {p.key: p for p in cards.CARD_BY_NAME["qc_mask"].params}
    shown = [k for k, p in keys.items() if not p.advanced]
    assert shown == ["quality.clip_level_counts", "quality.common_mode_enabled", "quality.clip_episode_blind"]  # what a person sets: the level, the episodes, whether the model is blind in them
    for gone in ("clip_policy", "clip_per_sample", "clip_min_samples", "clip_hold_seconds", "clip_channel_min_seconds", "clip_episode_fraction", "clip_episode_hold_seconds",
                 "clip_estimate", "saturation_fraction", "common_mode_fraction"):
        assert f"quality.{gone}" not in keys, gone  # (still in the configuration, with a default: they are not for the card)
    cfg = make_config(NAMES)
    assert cfg["quality"]["common_mode_enabled"] is True and cards.is_shown(cfg, keys["quality.clip_episode_blind"]) and cards.is_shown(cfg, keys["quality.common_mode_ptp_uv"])
    cards.set_value(cfg, "quality.common_mode_enabled", False)
    assert not cards.is_shown(cfg, keys["quality.clip_episode_blind"]) and not cards.is_shown(cfg, keys["quality.common_mode_ptp_uv"])


# ------------------------------------------------------------------------------------------------ the model is blinded only by a broken signal
def test_only_integrity_masks_blind_the_model():
    masks = [dict(channel="Fp1", start=1, end=2, reason="flat", status="invalid"), dict(channel="Fp1", start=3, end=4, reason="saturation;recovery_hold", status="invalid"),
             dict(channel="Fp1", start=5, end=6, reason="nonfinite", status="invalid"), dict(channel="Fp1", start=7, end=9, reason="filter_recovery", status="unknown"),
             dict(channel="Fp1", start=10, end=11, reason="composite_outlier", status="invalid"), dict(channel="Fp1", start=12, end=14, reason="filter_warmup", status="unknown"),
             dict(channel="Fp1", start=15, end=16, reason="common_mode", status="suspect"), dict(channel="Fp1", start=17, end=18, reason="flat", status="suspect")]
    assert [m["start"] for m in integrity_masks(masks)] == [1, 3, 5]
    more = masks + [dict(channel="Fp1", start=20, end=21, reason="manual", status="invalid"), dict(channel="Fp1", start=22, end=23, reason="", status="invalid")]
    assert [m["start"] for m in integrity_masks(more)] == [1, 3, 5, 20, 22]  # what the person marked bad, and a mask that does not say why, still blind the model


def test_the_branch_reader_leaves_the_grey_recovery_and_the_composite_stretches_alone():
    from types import SimpleNamespace
    rec = SimpleNamespace(fs=100.0, samples=2000, names=["Fp1"], read_uv=lambda a, b, names: np.ones((len(names), b - a)))
    masks = [dict(channel="Fp1", start=2.0, end=3.0, reason="flat", status="invalid"), dict(channel="Fp1", start=5.0, end=8.0, reason="filter_recovery", status="unknown"),
             dict(channel="Fp1", start=10.0, end=12.0, reason="composite_outlier", status="invalid")]
    x = BranchReader(rec, masks)(0.0, 20.0, ["Fp1"])[0]
    assert np.isnan(x[200:300]).all() and not np.isnan(x[:200]).any() and not np.isnan(x[300:]).any()


# ------------------------------------------------------------------------------------------------ whole-head episodes
def head_record(seconds=60):
    x = signal(seconds)
    x[:, 10 * FS:10 * FS + 100] = LEVEL  # all four channels clip together: a whole-head episode
    x[:, 10 * FS + 300:10 * FS + 400] = -LEVEL  # (0.6 s later: the same episode)
    x[0, 30 * FS:30 * FS + 80] = LEVEL  # one electrode on its own
    x[0, 50 * FS:50 * FS + 400] = LEVEL  # one electrode, a long plateau ...
    x[:, 50 * FS + 300:50 * FS + 340] = LEVEL  # ... with a whole-head moment inside it
    return x


def test_episodes_are_where_half_of_the_channels_clip_together_and_single_channels_keep_their_plateaus():
    x = head_record()
    t = tracker(episode_fraction=0.5, episode_hold_seconds=1.0)
    t.feed(x)
    single = t.finish()
    assert len(t.episodes) == 2
    assert t.episodes[0][0] == 10.0 and t.episodes[0][1] == pytest.approx(10 + 400 / FS + 1.0)  # first to last such sample + the hold: the two plateaus are one episode
    assert not [i for i in single if 10.0 <= i["start"] < 12.0]  # nothing of the episode is left as a plateau of a channel
    assert [(i["channel"], i["start"]) for i in single if i["start"] < 40] == [("Fp1", 30.0)]
    long_one = [i for i in single if i["start"] >= 40]  # the long plateau loses the stretch of the episode (the two pieces around it stay)
    assert [i["channel"] for i in long_one] == ["Fp1"] and long_one[0]["start"] == 50.0 and long_one[0]["end"] == pytest.approx(t.episodes[1][0])


def test_episodes_do_not_depend_on_the_chunks_and_a_single_channel_makes_none():
    x = head_record()
    whole = tracker(episode_fraction=0.5)
    whole.feed(x)
    ref = (whole.finish(), whole.episodes)
    for chunk in (1, 333, 500, 4000):
        t = tracker(episode_fraction=0.5)
        for k in range(0, x.shape[1], chunk):
            t.feed(x[:, k:k + chunk])
        assert (t.finish(), t.episodes) == ref, chunk
    y = signal()
    y[0, 5000:5200] = LEVEL
    y[1, 5000:5200] = LEVEL  # two of four channels: exactly half: an episode (need = 2); one channel: not
    z = tracker(episode_fraction=0.5)
    z.feed(y)
    z.finish()
    assert len(z.episodes) == 1
    y[1, 5000:5200] = 0.0
    z = tracker(episode_fraction=0.5)
    z.feed(y)
    assert len(z.finish()) == 1 and z.episodes == []


def test_the_episode_policy_keeps_the_signal_flags_every_channel_and_masks_only_single_channels():
    x = head_record()
    lim = [(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES)
    cfg = make_config(NAMES, quality=dict())
    fit = fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, lim)
    eps = [f for f in fit.flags if f["reason"] == "clip_episode"]
    assert len(eps) == 2 * len(NAMES) and all(f["status"] == "suspect" and f["blind"] for f in eps) and {f["channel"] for f in eps} == set(NAMES)
    sat = [m for m in fit.masks if "saturation" in m["reason"]]
    # the single electrode: the plateau of 0.16 s (+ the hold) is too short to be a stuck electrode: a flag, the signal stays; the long one (cut at the episode, 0.6 s left) is a mask
    assert [(m["channel"], m["start"], m["lead"]) for m in sat] == [("Fp1", pytest.approx(50.5), 0.5)] and annotated(sat)[0]["start"] == pytest.approx(50.0)
    short = [f for f in fit.flags if f["reason"] == "saturation"]
    assert [(f["channel"], f["start"], f["status"]) for f in short] == [("Fp1", 30.0, "suspect")]
    keep = fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=dict(clip_channel_min_seconds=0.0)),
                  [(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES))
    assert len([m for m in keep.masks if "saturation" in m["reason"]]) == 2  # no minimum: both are masks
    off = fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=dict(clip_episode_blind=False)), lim)
    assert not [f for f in off.flags if f["reason"] == "clip_episode" and f["blind"]]
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, limits=lim)
    got = [f for f in res.quality_flags if f["reason"] == "clip_episode"]
    assert len(got) == 2 * len(NAMES)  # reaches the final flags as a note of its own, not merged into the common-mode flag
    assert res.signal[1, 10 * 250 + 20] != 0.0  # the signal inside the episode is not zeroed (the output is 250 Hz)


def test_the_model_is_blind_in_an_episode_unless_that_is_switched_off(tmp_path):
    from types import SimpleNamespace
    rec = SimpleNamespace(fs=100.0, samples=2000, names=["Fp1"], read_uv=lambda a, b, names: np.ones((len(names), b - a)))
    ep = dict(channel="Fp1", start=2.0, end=3.0, reason="clip_episode", status="suspect")
    x = BranchReader(rec, [ep])(0.0, 20.0, ["Fp1"])[0]
    assert np.isnan(x[200:300]).all() and not np.isnan(x[:200]).any()
    x = BranchReader(rec, [dict(ep, blind=False)])(0.0, 20.0, ["Fp1"])[0]
    assert not np.isnan(x).any()
    x = BranchReader(rec, [dict(ep, reason="saturation")])(0.0, 20.0, ["Fp1"])[0]
    assert not np.isnan(x).any()  # a plain "suspect" flag blinds nothing
    assert integrity_masks([dict(ep, reason="common_mode")]) == []


def test_the_checks_name_the_episodes():
    from eegstudio.pipeline.checks import compute_items
    x = head_record()
    lim = [(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=dict()), limits=lim)
    items = {i.id: i for i in compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), 60.0)}
    assert items["qc.clip_episode"].value.startswith("2 个") and "读取为空" in items["qc.clip_episode"].detail and "全头事件" in items["qc.clip"].detail
    plain = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, quality=dict(common_mode_enabled=False)), limits=lim)
    assert "qc.clip_episode" not in {i.id for i in compute_items(plain.fitted, plain.report, dict(masks=plain.quality_masks, flags=plain.quality_flags), 60.0)}


def test_short_clipping_of_one_channel_is_a_flag_a_long_run_is_a_mask_and_bursts_close_together_are_one_run():
    from eegstudio.pipeline.engine.channel_quality import stuck_channels
    it = lambda ch, a, b: dict(channel=ch, start=a, end=b, reason="saturation", status="invalid", lead=0.0)
    found = [it("Fp1", 10.0, 10.3), it("Fp1", 20.0, 20.3), it("Fp1", 20.5, 20.8), it("Fp1", 21.0, 21.3), it("Fp2", 30.0, 30.2)]
    masks, flags = stuck_channels(found, 0.5, 1.0)
    assert [(m["channel"], m["start"], m["end"], m["lead"]) for m in masks] == [("Fp1", pytest.approx(20.5), pytest.approx(21.3), 0.5)]  # one run of 1.3 s, from 0.5 s after it began
    assert annotated(masks)[0]["start"] == pytest.approx(20.0)  # (the picture reaches back to where it began)
    assert sorted((f["channel"], f["start"]) for f in flags) == [("Fp1", 10.0), ("Fp2", 30.0)] and all(f["status"] == "suspect" for f in flags)
    assert stuck_channels(found, 0.0, 1.0)[1] == [] and stuck_channels([], 0.5, 1.0) == ([], [])


def test_the_default_leaves_short_clipping_of_a_single_channel_as_flags():
    fit, _ = qc(clipped_record())
    assert not [m for m in fit.masks if "saturation" in m["reason"]]
    assert len([f for f in fit.flags if f["reason"] == "saturation"]) == 5
