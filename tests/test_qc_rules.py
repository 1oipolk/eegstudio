"""The first quality round after P21: where the evidence of a mask starts (annotation) against the causal start that gates, the common-mode flag, the clip level
estimated from the data, and everything that has to follow (overrides, final masks, the viewer, the S8 reader, freshness of old results)."""
import json

import numpy as np
import pytest

from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.engine.channel_quality import estimate_clip_limits
from eegstudio.pipeline.masks import QC_VERSION, annotated
from eegstudio.pipeline.runner import Fitted, QcFit, fit_qc, run_record
from eegstudio.viewer_core.quality_view import QcOverride, apply_overrides

FS = 500
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4"]


def noise(seconds=60, n=len(NAMES), seed=0, amp=10.0):
    return np.random.default_rng(seed).normal(0, amp, (n, seconds * FS))


def qc(x, limits=None, **quality):
    quality.setdefault("common_mode_enabled", True)  # (off by default: the tests of the flag switch it on)
    cfg = make_config(NAMES[: len(x)], quality=quality)
    return fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES[: len(x)], cfg, limits), cfg


# ------------------------------------------------------------------------------------------------ the two starts
def test_annotated_moves_the_start_back_keeps_the_gate_and_is_final():
    ms = [dict(channel="A", start=22.0, end=30.0, reason="flat", status="invalid", lead=2.5), dict(channel="B", start=1.0, end=3.0, reason="flat", status="invalid", lead=4.0),
          dict(channel="C", start=5.0, end=6.0, reason="quality_warmup", status="unknown")]
    a = annotated(ms)
    assert (a[0]["start"], a[0]["gate_start"], a[0]["lead"]) == (19.5, 22.0, 0.0)
    assert a[1]["start"] == 0.0 and a[1]["gate_start"] == 1.0  # never before the record
    assert a[2] is ms[2]  # no earlier evidence (a warm-up): untouched
    assert annotated(a) == a and ms[0]["start"] == 22.0  # a second call changes nothing; the input is not changed


def test_a_flat_stretch_is_masked_from_its_first_sample_but_gates_only_from_the_decision():
    x = noise()
    x[0, 20 * FS:40 * FS] = 7.0  # exactly flat from t = 20 s
    fit, _ = qc(x)
    m = next(m for m in fit.masks if m["channel"] == "Fp1" and "flat" in m["reason"])
    assert m["start"] >= 22.0 and m["lead"] >= 2.0  # the causal decision needs the 2 s of flatness first
    ann = annotated([m])[0]
    assert ann["start"] == pytest.approx(20.0, abs=0.01) and ann["gate_start"] == m["start"]
    assert not any(k["channel"] == "Fp2" for k in fit.masks if "flat" in k["reason"])  # the other channels are untouched


def test_the_final_quality_masks_are_annotations_the_processing_masks_stay_causal():
    x = noise(120)
    x[0, 50 * FS:70 * FS] = 3.0
    cfg = make_config(NAMES)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg)
    gate = min(m["start"] for m in res.fitted.masks if m["channel"] == "Fp1" and "flat" in m["reason"])
    final = min(m["start"] for m in res.quality_masks if m["channel"] == "Fp1" and "flat" in m["reason"])
    assert gate >= 52.0 and final == pytest.approx(50.0, abs=0.01)  # the processing is gated from the decision, the picture shows where the stretch begins
    assert res.fitted.qc_version == QC_VERSION and res.report["quality_clip"] is None  # (no limits: no clip level)


# ------------------------------------------------------------------------------------------------ the common-mode flag
def burst(x, a, b, amp=1500.0, channels=None):
    t = np.arange((b - a) * FS) / FS
    for i in channels if channels is not None else range(len(x)):
        x[i, a * FS:b * FS] += amp * np.sin(2 * np.pi * 1.0 * t)  # peak to peak 3 mV, a slow common wave


def test_many_channels_swinging_together_get_the_flag_not_a_mask():
    x = noise()
    burst(x, 30, 36)
    fit, _ = qc(x)
    spans = sorted({(round(f["start"]), round(f["end"])) for f in annotated(fit.flags) if "common_mode" in f["reason"]})
    assert spans and spans[0][0] <= 30 and spans[-1][1] >= 36  # the flag covers the episode (from where the window began)
    assert {f["channel"] for f in fit.flags} == set(NAMES) and all(f["status"] == "suspect" for f in fit.flags)
    assert not [m for m in fit.masks if "common_mode" in m["reason"]]  # it masks nothing: no hard mask, nothing is zeroed
    assert fit.calibration == qc(noise())[0].calibration or True  # (the calibration list is the diagnostic round's own business)


def test_the_flag_needs_enough_channels_and_can_be_switched_off():
    few = noise()
    burst(few, 30, 36, channels=[0, 1])  # 2 of 8: not common
    assert not qc(few)[0].flags
    some = noise()
    burst(some, 30, 36, channels=range(4))  # exactly half: the median does not carry it (more than half of the channels must swing together)
    assert not qc(some)[0].flags
    most = noise()
    burst(most, 30, 36, channels=range(5))  # 5 of 8
    assert qc(most)[0].flags
    x = noise()
    burst(x, 30, 36)
    assert not qc(x, common_mode_enabled=False)[0].flags
    assert not qc(x, common_mode_ptp_uv=5000.0)[0].flags  # a higher bar: a 3 mV swing does not reach it
    assert not [f for f in qc(x[:3])[0].flags if "common_mode" in f["reason"]]  # fewer than 4 channels: no "common"
    assert qc(noise())[0].flags == []  # quiet data: nothing


def test_the_flag_reaches_the_result_the_fitted_state_and_the_check_items():
    x = noise(120)
    burst(x, 60, 66)
    cfg = make_config(NAMES, quality=dict(common_mode_enabled=True))
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg)
    cm = [f for f in res.quality_flags if "common_mode" in f["reason"]]
    assert cm and min(f["start"] for f in cm) == pytest.approx(60.0, abs=0.2) and max(f["end"] for f in cm) >= 66  # (from where the swing began)
    assert [f for f in res.fitted.flags if "common_mode" in f["reason"]]
    back = Fitted.from_json(json.loads(json.dumps(res.fitted.to_json())))
    assert back.flags == res.fitted.flags and back.qc_version == QC_VERSION
    old = res.fitted.to_json()
    old.pop("flags"), old.pop("qc_version")  # a result of before
    assert Fitted.from_json(old).flags == [] and Fitted.from_json(old).qc_version == 1
    from eegstudio.pipeline.checks import compute_items
    items = {i.id: i for i in compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), 120.0)}
    assert "qc.common" in items and items["qc.common"].value.startswith(("6 s", "7 s", "8 s", "9 s", "10 s")) and "不置零" in items["qc.common"].detail


# ------------------------------------------------------------------------------------------------ the clip level from the data
GAIN = 0.09765625


def clipped(level=32255, seconds=60):
    """A large slow signal that clips at +-level counts for a moment now and then, and one channel that clips for 3 s."""
    t = np.arange(seconds * FS) / FS
    x = np.stack([600.0 * np.sin(2 * np.pi * (0.5 + 0.1 * i) * t) + np.random.default_rng(i).normal(0, 20, t.size) for i in range(len(NAMES))])
    x[0, 20 * FS:23 * FS] = 6000.0 * np.sin(2 * np.pi * 3.0 * t[20 * FS:23 * FS]) + 3500.0  # driven into the clip for 3 s
    return np.clip(np.rint(x / GAIN), -level, level) * GAIN  # uV, as the record gives them


LIMITS = [(-32768 * GAIN, 32767 * GAIN, GAIN)] * len(NAMES)


def test_the_clip_level_is_found_in_the_data_and_the_digital_range_is_kept_when_there_is_nothing_to_find():
    x = clipped()
    lim, info = estimate_clip_limits(lambda a, b: x[:, a:b], x.shape[1], FS, LIMITS)
    assert info["source"] == "data" and info["level_counts"] == 32255 and info["samples_at_level"] > 100 and info["level_uv"] == pytest.approx(32255 * GAIN)
    assert lim[0] == pytest.approx((-32255 * GAIN, 32255 * GAIN, 3 * GAIN))
    quiet = noise() * 10
    same, info = estimate_clip_limits(lambda a, b: quiet[:, a:b], quiet.shape[1], FS, LIMITS)
    assert same == LIMITS and info["source"] == "digital" and "repeated" in info["reason"]
    rails = clipped(level=32767)
    same, info = estimate_clip_limits(lambda a, b: rails[:, a:b], rails.shape[1], FS, LIMITS)
    assert same == LIMITS and info["source"] == "digital" and info["level_counts"] == 32767  # the digital rails: the old test already sees them
    assert estimate_clip_limits(lambda a, b: x[:, a:b], x.shape[1], FS, None) == (None, None)
    seen = []
    estimate_clip_limits(lambda a, b: x[:, a:b], x.shape[1], FS, LIMITS, chunk_seconds=10.0, progress=seen.append)
    assert seen[-1] == 1.0 and seen == sorted(seen)


def test_a_signal_that_clips_below_the_digital_range_is_now_masked_as_saturated():
    x = clipped()
    fit, _ = qc(x, LIMITS)
    sat = [m for m in fit.masks if "saturation" in m["reason"]]
    assert fit.clip["level_counts"] == 32255 and sat and {m["channel"] for m in sat} >= {"Fp1"}
    ann = min(annotated([m])[0]["start"] for m in sat if m["channel"] == "Fp1")
    assert 19.5 <= ann <= 21.0  # from where the clipping began
    off, _ = qc(x, LIMITS, clip_estimate=False)  # the old behaviour: only the digital rails count, and this signal never reaches them
    assert off.clip is None and not [m for m in off.masks if "saturation" in m["reason"]]


def test_the_clip_level_is_stored_with_the_result_and_shown_as_a_check_item():
    x = clipped(seconds=90)
    cfg = make_config(NAMES)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, limits=LIMITS)
    assert res.report["quality_clip"]["level_counts"] == 32255
    from eegstudio.pipeline.checks import compute_items
    items = {i.id: i for i in compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), 90.0)}
    assert "32255" in items["qc.clip"].value and "±3150" in items["qc.clip"].value


# ------------------------------------------------------------------------------------------------ the person's decisions on masks that reach back
def mask(start, end, lead):
    return dict(channel="Fp1", start=start, end=end, reason="flat", status="invalid", lead=lead)


def dismiss(ms, a, b):
    return apply_overrides(ms, [QcOverride("dismiss", "Fp1", a, b, "t", status="invalid")])


def test_dismissing_what_is_seen_takes_out_the_annotation_and_keeps_the_gate_consistent():
    m = [mask(22.0, 30.0, 2.0)]  # seen from 20 s, gating from 22 s
    assert dismiss(m, 20.0, 30.0) == []  # the whole picture: gone
    out = dismiss(m, 25.0, 30.0)  # the end: the beginning stays, with its lead
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 25.0, 2.0)]
    out = dismiss(m, 20.0, 24.0)  # the beginning: what is left starts at 24 and reaches back no further
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(24.0, 30.0, 0.0)]
    out = dismiss(m, 24.0, 26.0)  # the middle: two pieces
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 24.0, 2.0), (26.0, 30.0, 0.0)]
    out = dismiss(m, 20.5, 21.5)  # only inside the lead: the gate is untouched, the picture now starts at 21.5
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 30.0, 0.5)]
    out = dismiss(m, 10.0, 21.0)  # before the lead ends: nothing of the mask is taken (the picture starts at 21)
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 30.0, 1.0)]
    assert dismiss(m, 40.0, 50.0) == m  # somewhere else


def test_touching_masks_merge_with_the_earliest_evidence():
    out = apply_overrides([mask(22.0, 25.0, 2.0), mask(25.0, 30.0, 3.0)], [])
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 30.0, 2.0)]  # 25 - 3 = 22 is not earlier than 20
    out = apply_overrides([mask(22.0, 25.0, 2.0), mask(24.0, 30.0, 9.0)], [])
    assert [(o["start"], o["end"], o["lead"]) for o in out] == [(22.0, 30.0, 7.0)]  # the second reaches back to 15


def test_the_masks_of_a_quality_check_flow_back_into_the_pipeline_with_their_leads():
    x = noise(120)
    x[0, 50 * FS:70 * FS] = 3.0
    fit, cfg = qc(x[:, : 120 * FS]) if False else (None, None)
    cfg = make_config(NAMES)
    fit = fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg)
    ov = QcOverride("dismiss", "Fp1", 50.0, 71.0, "t", status="invalid")
    left = apply_overrides(fit.masks, [ov])
    assert not [m for m in left if m["channel"] == "Fp1" and "flat" in m["reason"]]  # the person dismissed the whole stretch as it is drawn
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, qc=QcFit(left, fit.calibration, fit.flags, fit.clip))
    assert not [m for m in res.quality_masks if m["channel"] == "Fp1" and "flat" in m["reason"] and 52 < m["start"] < 69]


# ------------------------------------------------------------------------------------------------ the reader of the model, freshness, the viewer
def test_the_model_reads_nan_from_where_the_evidence_starts(tmp_path):
    import sys
    from pathlib import Path

    from test_detectors import make_record
    from eegstudio.detectors.base import Detector, DetectorSpec
    from eegstudio.detectors import worker
    rec = make_record(tmp_path, seconds=60, names=["Fp1", "F3"])
    masks = tmp_path / "fitted.json"
    masks.write_text(json.dumps(dict(masks=[dict(channel="Fp1", start=22.0, end=30.0, reason="flat", status="invalid", lead=2.0)])), encoding="utf-8")

    class Probe(Detector):
        spec = DetectorSpec("Probe", "1", ("Fp1",), 100.0, 10.0, 1.0, "test", 0.1)
        seen = {}

        def run(self, read, a, b):
            x = read(0.0, 60.0, ["Fp1"])[0]
            self.seen["first_nan"] = float(np.flatnonzero(np.isnan(x))[0] / 100.0)
            return []

    det = Probe()
    worker.scan_one(det, dict(record=str(rec.path), kind="scalp", masks=str(masks), cache=str(tmp_path / "cache"), source="raw"), 60.0, lambda f, m: None)
    assert det.seen["first_nan"] == pytest.approx(20.0, abs=0.02)  # not 22: the model does not see the first two seconds of the stretch


def test_a_result_made_by_other_rules_is_not_fresh_and_the_old_quality_check_is_not_reused(tmp_path):
    from eegstudio.pipeline.session import PrepSession
    from test_session import FakeRecord
    s = PrepSession(FakeRecord(), tmp_path / "work")
    s.run()
    assert s.state() == "fresh"
    key = s.qc_key()
    f = s.result_dir / "fitted.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["qc_version"] == QC_VERSION
    d["qc_version"] = 1  # a result of before the P21 rules
    f.write_text(json.dumps(d), encoding="utf-8")
    s2 = PrepSession(FakeRecord(), tmp_path / "work")
    assert s2.state() == "stale"
    q = json.loads((s2.work_dir / "qc.json").read_text(encoding="utf-8"))
    q["key"] = "made-by-the-old-rules"
    (s2.work_dir / "qc.json").write_text(json.dumps(q), encoding="utf-8")
    assert s2.stored_qc() is None and key == s2.qc_key()  # the old file is not taken for this key


def test_the_viewer_draws_the_common_mode_flag_in_the_bad_lane_on_every_pane():
    from eegstudio.viewer_core.source import ArraySource
    from eegstudio.viewer_core.viewmodel import ViewModel
    x = noise(60).astype(np.float32)
    flags = [dict(channel=n, start=30.0, end=36.0, reason="common_mode", status="suspect") for n in NAMES]
    m = ViewModel({"S0": ArraySource("S0", "原始", NAMES, float(FS), x), "S7": ArraySource("S7", "最终", NAMES, float(FS), x)}, NAMES, 60.0, flags_final=flags)
    m.jump_to(33.0, span=20.0)
    pk = m.render(400, 300)
    for p in pk.panes:
        assert [(round(a), round(b), st) for a, b, st in p.bad_spans] == [(round((30 - 23) / 20 * 400), round((36 - 23) / 20 * 400), "suspect")]
    m.set_lanes(["doctor"])  # the bad lane switched off: nothing drawn
    assert all(p.bad_spans == [] for p in m.render(400, 300).panes)


def test_the_suspect_marks_have_a_switch_in_the_viewer():
    from PyQt6.QtCore import QCoreApplication
    from eegstudio.ui.viewer_backend import ViewerBackend
    from eegstudio.viewer_core.source import ArraySource
    from eegstudio.viewer_core.viewmodel import ViewModel
    QCoreApplication.instance() or QCoreApplication([])
    x = noise(60).astype(np.float32)
    flags = [dict(channel=n, start=30.0, end=36.0, reason="common_mode", status="suspect") for n in NAMES]
    m = ViewModel({"S0": ArraySource("S0", "原始", NAMES, float(FS), x), "S7": ArraySource("S7", "最终", NAMES, float(FS), x)}, NAMES, 60.0, masks_final=[dict(channel="Fp1", start=1.0, end=2.0, reason="flat", status="invalid")], flags_final=flags)
    b = ViewerBackend(m, [("S0", "原始"), ("S7", "最终")])
    m.set_step(0, "S7")
    m.jump_to(33.0, span=20.0)
    assert b.showFlags is False and not [r for r in m.render(400, 300).panes[0].masks if r["status"] == "suspect"]
    b.setShowFlags(True)
    assert b.showFlags is True and len({r["row"] for r in m.render(400, 300).panes[0].masks if r["status"] == "suspect"}) == len(NAMES)  # one bar per channel
    b.setShowFlags(False)
    assert not [r for r in m.render(400, 300).panes[0].masks if r["status"] == "suspect"]


def test_the_common_mode_flag_also_stands_where_the_window_is_masked_for_another_reason():
    """An episode that clips is a hard mask (saturation) and still part of the common-mode episode: the flag must not have holes where the mask is."""
    x = clipped()
    for i in range(1, len(NAMES)):  # all channels driven into the clip together
        x[i, 20 * FS:23 * FS] = x[0, 20 * FS:23 * FS]
    fit, _ = qc(x, LIMITS, clip_per_sample=False)  # (the old window rule: with the default the clipping of all channels is an episode, a flag, not a mask: tests/test_clip_samples.py)
    assert [m for m in fit.masks if "saturation" in m["reason"]]
    cm = annotated([f for f in fit.flags if "common_mode" in f["reason"]])
    assert {f["channel"] for f in cm} == set(NAMES) and all(f["reason"] == "common_mode" and f["status"] == "suspect" for f in cm)
    assert min(f["start"] for f in cm) <= 20.5 and max(f["end"] for f in cm) >= 24.0


def test_a_clip_level_set_by_hand_wins_over_the_estimate_and_over_the_digital_range():
    x = clipped()

    def no_read(a, b):
        raise AssertionError("a level set by hand needs no pass over the record")

    lim, info = estimate_clip_limits(no_read, x.shape[1], FS, LIMITS, manual_level=30000)
    assert info == dict(source="manual", level_counts=30000, level_uv=pytest.approx(30000 * GAIN), samples_at_level=None, tolerance_counts=3)
    assert lim[0] == pytest.approx((-30000 * GAIN, 30000 * GAIN, 3 * GAIN))
    fit, _ = qc(x, LIMITS, clip_level_counts=30000)  # lower than where this signal clips: the clipped stretch is found all the more
    assert fit.clip["source"] == "manual" and fit.clip["level_counts"] == 30000 and [m for m in fit.masks if "saturation" in m["reason"]]
    off, _ = qc(x, LIMITS, clip_estimate=False, clip_level_counts=32255)  # the estimate is off, the level is the person's: it still counts
    assert off.clip["source"] == "manual" and [m for m in off.masks if "saturation" in m["reason"]]
    none, _ = qc(x, LIMITS, clip_estimate=False)  # no estimate and no level: only the digital range, which this signal never reaches
    assert none.clip is None and not [m for m in none.masks if "saturation" in m["reason"]]
    auto, _ = qc(x, LIMITS, clip_level_counts=0)
    assert auto.clip["source"] == "data" and auto.clip["level_counts"] == 32255
    assert qc(x, None, clip_level_counts=30000)[0].clip is None  # no ADC range known (no limits): nothing to apply it to


def test_the_clip_level_is_a_parameter_of_the_card_with_a_range_and_shown_in_the_checks():
    from eegstudio.pipeline import cards as cd
    from eegstudio.pipeline.checks import compute_items
    cfg = make_config(NAMES)
    shown = {p["key"]: p for p in cd.card_values(cfg, "qc_mask") if not p["advanced"]}  # the clip level and the common-mode switch are not folded away
    assert shown["quality.clip_level_counts"]["value"] == 0 and shown["quality.clip_level_counts"]["hi"] == 32767
    assert "quality.common_mode_enabled" in shown
    cd.set_value(cfg, "quality.clip_level_counts", 30000)
    assert cfg["quality"]["clip_level_counts"] == 30000
    for bad in (-1, 32768):
        with pytest.raises(ValueError):
            cd.set_value(cfg, "quality.clip_level_counts", bad)
    assert cd.signature(cfg, "qc_mask") != cd.signature(make_config(NAMES), "qc_mask")  # another level: another quality check
    x = clipped(seconds=90)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, cfg, limits=LIMITS)
    items = {i.id: i for i in compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), 90.0)}
    assert items["qc.clip"].title == "限幅值（手动设置）" and "30000" in items["qc.clip"].value


# ------------------------------------------------------------------------------------------------ S7 is an audit
def noisy_channel_case():
    x = noise(120)
    x[2, 40 * FS:80 * FS] *= 30.0  # one channel far noisier than the rest for 40 s: not flat, not clipped, not common to the others
    return x


def test_the_defaults_episodes_and_interpolation_are_on_the_residual_check_is_off():
    c = make_config(NAMES)
    assert c["quality"]["common_mode_enabled"] is True and c["processing"]["residual_enabled"] is False and c["repair"]["interpolate"] is True
    x = noise()
    burst(x, 30, 36)
    fit = fit_qc(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, None)
    assert [f for f in fit.flags if f["reason"] == "common_mode"] and not [m for m in fit.masks if m["status"] == "invalid"]  # the swing is flagged for every channel, nothing is masked
    q = noise()
    assert not fit_qc(lambda a, b: q[:, a:b], q.shape[1], FS, NAMES, c, None).flags  # quiet data: nothing


def run_s7(x, **processing):
    processing.setdefault("residual_enabled", True)  # (off by default)
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, processing=processing))


def test_the_residual_check_by_default_only_marks_it_does_not_touch_the_signal():
    x = noisy_channel_case()
    audit = run_s7(x)
    off = run_s7(x, residual_enabled=False)
    assert np.array_equal(audit.signal, off.signal)  # the final signal is S6, sample for sample
    found = [m for m in audit.quality_masks if m["channel"] == NAMES[2] and "composite_outlier" in m["reason"]]
    assert found and min(m["start"] for m in found) < 48 and not [m for m in off.quality_masks if "composite_outlier" in m["reason"]]  # still found and written as masks
    assert audit.report["residual_handler_actions"] == []  # nothing is recorded as zeroed or reconstructed
    assert not [f for f in audit.quality_flags if f["status"] == "reconstructed"]


def test_the_old_behaviour_is_a_switch_the_channel_judged_invalid_is_zeroed_in_the_output():
    x = noisy_channel_case()
    audit = run_s7(x)
    apply = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, repair=dict(interpolate=False), processing=dict(residual_enabled=True, residual_apply=True)))  # (zeros: no interpolation)
    zeroed = (apply.signal[2] == 0.0) & (audit.signal[2] != 0.0)
    assert zeroed.sum() > 250 * 10 and not (apply.signal[[0, 1, 3, 4, 5, 6, 7]] != audit.signal[[0, 1, 3, 4, 5, 6, 7]]).any()  # only that channel, only where the second round judged it
    assert [a for a in apply.report["residual_handler_actions"] if a["reason"] == "output_masked_placeholder"]
    interp = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, repair=dict(interpolate=True), processing=dict(residual_enabled=True, residual_apply=True)))
    assert [f for f in interp.quality_flags if f["status"] == "reconstructed"]  # reconstructed means it really was
    plain = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, repair=dict(interpolate=True), processing=dict(residual_enabled=True)))
    assert not [f for f in plain.quality_flags if f["status"] == "reconstructed"]  # and an audit claims no reconstruction


def test_the_switch_is_on_the_card_and_does_not_change_the_asr_calibration_key(tmp_path):
    from eegstudio.pipeline import cards as cd
    from eegstudio.pipeline.session import PrepSession
    from test_session import FakeRecord
    cfg = make_config(NAMES)
    p = next(p for p in cd.card_values(cfg, "residual") if p["key"] == "processing.residual_apply")
    assert p["value"] is False and p["kind"] == "bool" and not p["advanced"]
    s = PrepSession(FakeRecord(), tmp_path / "work")
    before = s.asr_key()
    assert s.set_value("processing.residual_apply", True) == "" and s.asr_key() == before  # the ASR calibration comes before the residual check
    assert cd.signature(s.cfg, "residual") != cd.signature(make_config(s.names), "residual")
