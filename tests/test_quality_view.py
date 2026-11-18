import numpy as np
import pytest

from eegstudio.pipeline.runner import QcFit, fit_qc, run_record
from eegstudio.viewer_core.quality_view import (QcOverride, apply_overrides, bad_list, load_overrides, mask_id, overview_strip,
                                                save_overrides, seconds_per_channel, visible_masks)
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal

M = [dict(channel="Fp1", start=10.0, end=20.0, reason="flat", status="invalid"),
     dict(channel="Cz", start=15.0, end=18.0, reason="filter_recovery", status="unknown"),
     dict(channel="Fp1", start=30.0, end=33.0, reason="line_noise", status="suspect"),
     dict(channel="O1", start=50.0, end=60.0, reason="spatial_idw", status="reconstructed")]
NAMES4 = ["Fp1", "Cz", "O1"]


def test_visible_masks_are_clipped_to_the_view_and_mapped_to_rows():
    rects = visible_masks(M, NAMES4, 12.0, 32.0)
    got = {(r["row"], r["status"]): (r["x0"], r["x1"]) for r in rects}
    assert got[(0, "invalid")] == pytest.approx((0.0, 0.4))  # 10-20 s clipped to 12-20 s of a 20 s view
    assert got[(1, "unknown")] == pytest.approx((0.15, 0.30))
    assert got[(0, "suspect")] == pytest.approx((0.9, 1.0))  # 30-33 s clipped at the right edge
    assert (2, "reconstructed") not in got  # outside the view
    only_hard = visible_masks(M, NAMES4, 0, 100, statuses=("invalid", "unknown"))
    assert {r["status"] for r in only_hard} == {"invalid", "unknown"}
    assert visible_masks(M, ["Pz"], 0, 100) == []  # hidden / absent channels produce nothing


def test_mask_ids_are_stable_and_distinct():
    assert mask_id(M[0]) == mask_id(dict(M[0])) and len({mask_id(m) for m in M}) == 4


def test_overview_strip_density():
    s = overview_strip(M, duration=100.0, bins=10, n_channels=3)
    assert s.shape == (10,)
    # bin 1 = 10-20 s: Fp1 invalid for all 10 s (1.0) + Cz unknown for 3 s (0.3), averaged over 3 channels
    assert s[1] == pytest.approx(1.3 / 3)
    assert s[0] == 0.0 and s[3] == 0.0  # the suspect stretch (30-33 s) is not part of the default hard-mask density
    assert overview_strip(M, 100.0, 10, 3, statuses=("suspect",))[3] == pytest.approx(0.3 / 3)
    assert s.max() <= 1.0


def test_overview_strip_exact_numbers():
    masks = [dict(channel="A", start=0.0, end=10.0, status="invalid"), dict(channel="B", start=5.0, end=10.0, status="unknown")]
    s = overview_strip(masks, duration=20.0, bins=2, n_channels=2)
    assert s == pytest.approx([(10 + 5) / 10 / 2, 0.0])


def test_bad_list_sorted_with_filters_and_totals():
    rows = bad_list(M)
    assert [(r["channel"], r["start"]) for r in rows] == [("Fp1", 10.0), ("Cz", 15.0)]
    assert [r["channel"] for r in bad_list(M, statuses=("suspect",))] == ["Fp1"]
    assert [r["channel"] for r in bad_list(M, min_seconds=5)] == ["Fp1"]
    assert seconds_per_channel(M) == {"Fp1": 10.0, "Cz": 3.0}


def test_dismiss_splits_a_mask_and_only_touches_hard_masks():
    out = apply_overrides(M, [QcOverride("dismiss", "Fp1", 13.0, 16.0, by="doc", note="alpha burst")])
    fp1 = sorted((m["start"], m["end"], m["status"]) for m in out if m["channel"] == "Fp1")
    assert fp1 == [(10.0, 13.0, "invalid"), (16.0, 20.0, "invalid"), (30.0, 33.0, "suspect")]
    out2 = apply_overrides(M, [QcOverride("dismiss", "Fp1", 29.0, 40.0, by="doc")])  # a suspect flag is not a hard mask: untouched
    assert any(m["status"] == "suspect" and m["start"] == 30.0 for m in out2)
    out3 = apply_overrides(M, [QcOverride("dismiss", "Fp1", 0.0, 100.0, by="doc")])
    assert [m for m in out3 if m["channel"] == "Fp1" and m["status"] == "invalid"] == []


def test_add_creates_a_manual_mask_and_merges_touching_ones():
    out = apply_overrides(M, [QcOverride("add", "Fp1", 20.0, 25.0, by="doc"), QcOverride("add", "T3", 1.0, 2.0, by="doc")])
    fp1 = [m for m in out if m["channel"] == "Fp1" and m["status"] == "invalid"]
    assert [(m["start"], m["end"]) for m in fp1] == [(10.0, 25.0)] and "flat" in fp1[0]["reason"] and "manual" in fp1[0]["reason"]
    assert any(m["channel"] == "T3" and m["reason"] == "manual" for m in out)
    assert [m["start"] for m in out] == sorted(m["start"] for m in out)


def test_override_validation_and_persistence(tmp_path):
    for bad in (dict(action="x", channel="A", start=0, end=1, by="d"), dict(action="add", channel="A", start=2, end=1, by="d"),
                dict(action="add", channel="A", start=0, end=1, by="  "), dict(action="add", channel="A", start=0, end=float("nan"), by="d")):
        with pytest.raises(ValueError):
            QcOverride(**bad)
    ovs = [QcOverride("dismiss", "Fp1", 1.0, 2.0, by="doc", note="n"), QcOverride("add", "Cz", 3.0, 4.0, by="doc")]
    save_overrides(tmp_path / "qc_overrides.json", ovs)
    again = load_overrides(tmp_path / "qc_overrides.json")
    assert [(o.action, o.channel, o.by, o.note) for o in again] == [("dismiss", "Fp1", "doc", "n"), ("add", "Cz", "doc", "")] and all(o.at for o in again)
    assert load_overrides(tmp_path / "missing.json") == []


def test_overridden_masks_flow_back_into_the_pipeline():
    """Dismissing the automatic flat-stretch mask on F3 changes what the pipeline does with that stretch; adding one creates a new repair."""
    x = legacy_case_signal()
    cfg = config_for("preserve", False, False)
    read = lambda a, b: x[:, a:b]
    qc = fit_qc(read, x.shape[1], FS, NAMES, cfg)
    base = run_record(read, x.shape[1], FS, NAMES, cfg, qc=qc, protect_residual=False)
    f3 = [m for m in qc.masks if m["channel"] == "F3"]
    assert f3, "the legacy test signal has a flat stretch on F3"
    dismissed = apply_overrides(qc.masks, [QcOverride("dismiss", "F3", min(m["start"] for m in f3) - 1, max(m["end"] for m in f3) + 1, by="doc")])
    assert not [m for m in dismissed if m["channel"] == "F3" and m["status"] in ("invalid", "unknown")]
    r1 = run_record(read, x.shape[1], FS, NAMES, cfg, qc=QcFit(dismissed, qc.calibration), protect_residual=False)
    assert r1.report["seconds"]["masked_placeholder"] < base.report["seconds"]["masked_placeholder"]
    added = apply_overrides(qc.masks, [QcOverride("add", "C4", 70.0, 75.0, by="doc")])
    r2 = run_record(read, x.shape[1], FS, NAMES, cfg, qc=QcFit(added, qc.calibration), protect_residual=False)
    assert r2.report["seconds"]["masked_placeholder"] >= base.report["seconds"]["masked_placeholder"] + 4.9
    assert any(m["channel"] == "C4" and m["reason"] == "manual" for m in r2.fitted.masks)
    assert np.isfinite(r1.signal).all() and np.isfinite(r2.signal).all()
