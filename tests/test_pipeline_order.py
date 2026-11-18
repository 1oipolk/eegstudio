"""The order of the middle steps (repair / hp_notch / asr / reref) is configurable; the default is the legacy order, hard rules are enforced."""
import copy

import numpy as np
import pytest

from eegstudio.pipeline.runner import DEFAULT_ORDER, Pipeline, QcFit, order_problems, preview
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal, run


@pytest.fixture(scope="module")
def signal():
    return legacy_case_signal()


def with_order(cfg, order):
    c = copy.deepcopy(cfg)
    c["processing"]["order"] = list(order)
    return c


def test_default_order_is_the_legacy_one_and_is_reported():
    assert DEFAULT_ORDER == ("repair", "hp_notch", "asr", "reref")
    pipe = Pipeline(FS, NAMES, config_for("average", True, True), [], [])
    assert pipe.order == list(DEFAULT_ORDER)
    assert pipe.report()["processing_order"] == "protect_interpolate_highpass_notch_asr_reference_lowpass_decimate"
    assert [s["name"] for s in pipe.describe()] == ["qc_mask", "repair", "hp_notch", "asr", "reref", "lp_decimate"]


@pytest.mark.parametrize("order,ok", [(("repair", "hp_notch", "asr", "reref"), True), (("hp_notch", "repair", "asr", "reref"), True),
                                      (("repair", "hp_notch", "reref", "asr"), True), (("reref", "repair", "hp_notch", "asr"), True),
                                      (("repair", "asr", "hp_notch", "reref"), False), (("asr", "repair", "hp_notch", "reref"), False),
                                      (("repair", "hp_notch", "asr"), False), (("repair", "repair", "hp_notch", "asr"), False)])
def test_order_rules(order, ok):
    assert (order_problems(list(order)) == []) is ok


def test_asr_before_the_highpass_is_refused_by_the_pipeline():
    with pytest.raises(ValueError, match="ASR"):
        Pipeline(FS, NAMES, with_order(config_for("preserve", False, True), ("asr", "repair", "hp_notch", "reref")), [], [])


def test_without_bad_channels_highpass_first_gives_the_same_signal(signal):
    """With nothing to repair, repair is a no-op, so moving it behind the high-pass cannot change anything."""
    cfg = config_for("average", True, False)
    qc = QcFit([], [])  # explicitly nothing is masked
    a = run(signal[:, :20000], cfg, qc=qc, taps=("S2", "S3", "S5"))
    b = run(signal[:, :20000], with_order(cfg, ("hp_notch", "repair", "asr", "reref")), qc=qc, taps=("S2", "S3", "S5"))
    assert np.abs(a.signal - b.signal).max() < 1e-9
    for k in ("S2", "S3", "S5"):
        if k == "S2":
            continue  # S2 is "after repair": before the high-pass in one order and after it in the other
        assert np.abs(a.taps[k] - b.taps[k]).max() < 1e-9


def test_with_masks_the_order_matters_and_the_snapshots_follow_the_steps(signal):
    cfg = config_for("average", True, False)
    mask = [dict(channel="F3", start=10.0, end=14.0, reason="test", status="invalid")]
    qc = QcFit(mask, mask)
    default = run(signal, cfg, qc=qc, taps=("S2", "S3"))
    swapped = run(signal, with_order(cfg, ("hp_notch", "repair", "asr", "reref")), qc=qc, taps=("S2", "S3"))
    i = NAMES.index("F3")
    a, b = int(10 * FS), int(14 * FS)
    assert np.abs(default.signal - swapped.signal).max() > 1e-6  # the order changes the numbers
    # default: S3 is the high-passed S2; swapped: S2 is the repaired S3 (so S2 carries the raw offset only through the interpolation)
    assert np.isfinite(default.taps["S3"]).all() and np.isfinite(swapped.taps["S2"]).all()
    # the repaired channel is zero in S2 of the default order only when no interpolation is possible; with interpolation it is a weighted sum of the others
    assert np.abs(default.taps["S2"][i, a:b]).max() > 0
    assert np.abs(swapped.taps["S2"][i, a:b]).max() > 0


def test_preview_follows_the_configured_order(signal):
    cfg = with_order(config_for("average", True, False), ("hp_notch", "repair", "asr", "reref"))
    full = run(signal, cfg, taps=("S2", "S3", "S5"))
    got = preview(lambda a, b: signal[:, a:b], signal.shape[1], full.fitted, 60.0, 72.0, keys=("S2", "S3", "S5"))
    lo, hi = int(60 * FS), int(72 * FS)
    for k in ("S2", "S3", "S5"):
        assert np.abs(got[k] - full.taps[k][:, lo:hi]).max() < 1e-6
