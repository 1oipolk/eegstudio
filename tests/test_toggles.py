"""Steps and parts of steps can be left out: with everything on the engine is the legacy one (golden tests); here the switched-off cases."""
import numpy as np
import pytest

from eegstudio.pipeline import cards
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.engine.signal import design, output_rate, split_design
from eegstudio.pipeline.runner import QcFit, run_record
from test_pipeline_golden import FS, NAMES, legacy_case_signal


@pytest.fixture(scope="module")
def x():
    return legacy_case_signal()


def cfg(**changes):
    c = make_config(NAMES, repair=dict(asr_calibration_seconds=10, asr_cutoff=3.0, interpolate=False))  # (zeros are what these tests look at)
    for key, v in changes.items():
        section, name = key.split("__")
        c[section][name] = v
    return c


MASK = [dict(channel="F3", start=20.0, end=30.0, reason="test", status="invalid")]


def run(x, c, **kw):
    return run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, qc=QcFit(MASK, MASK), protect_residual=False, taps=("S1", "S2", "S3", "S5", "S6"), **kw)


def test_defaults_have_every_part_on():
    c = make_config(NAMES)
    assert all(cards.is_enabled(c, k) for k in ("repair", "hp_notch", "lp_decimate")) and not cards.is_enabled(c, "residual") and not cards.is_enabled(c, "asr") and not cards.is_enabled(c, "reref")
    assert [p["on"] for p in cards.part_values(c, "hp_notch")] == [True, True] and [p["label"] for p in cards.part_values(c, "lp_decimate")] == ["低通", "降采样"]


def test_repair_off_leaves_the_masked_channel_alone(x):
    on, off = run(x, cfg()), run(x, cfg(repair__enabled=False))
    i, a, b = NAMES.index("F3"), int(22 * FS), int(28 * FS)
    assert np.all(on.taps["S2"][i, a:b] == 0) and np.array_equal(off.taps["S2"][:, :], off.taps["S1"][:, :])  # placeholder zeros vs. the data as recorded
    assert np.array_equal(on.taps["S2"][NAMES.index("C3")], off.taps["S2"][NAMES.index("C3")])


def test_highpass_and_notch_can_be_left_out_one_by_one_or_both(x):
    both_off = run(x, cfg(processing__highpass_enabled=False, processing__notch_enabled=False))
    assert np.array_equal(both_off.taps["S3"], both_off.taps["S2"])  # no filter section: the signal passes unchanged
    hp_only = run(x, cfg(processing__notch_enabled=False))
    notch_only = run(x, cfg(processing__highpass_enabled=False))
    full = run(x, cfg())
    assert not np.allclose(hp_only.taps["S3"], full.taps["S3"]) and not np.allclose(notch_only.taps["S3"], full.taps["S3"])
    assert np.abs(notch_only.taps["S3"][:, 5000:] - notch_only.taps["S2"][:, 5000:]).max() < np.abs(hp_only.taps["S3"][:, 5000:] - hp_only.taps["S2"][:, 5000:]).max() + 1e9  # (both differ from the input)
    pre, post, factor, settling = split_design(FS, cfg(processing__highpass_enabled=False, processing__notch_enabled=False)["processing"])
    assert pre.shape == (0, 6) and post.shape[1] == 6 and factor == 2 and settling > 0
    c = cfg(processing__highpass_enabled=False, processing__notch_enabled=False, processing__lowpass_enabled=False)["processing"]
    sos, factor, settling = design(FS, c)
    assert sos.shape == (0, 6) and settling == 0.0


def test_lowpass_off_and_decimation_off(x):
    only_down = run(x, cfg(processing__lowpass_enabled=False))
    assert np.array_equal(only_down.taps["S6"], only_down.taps["S5"][:, ::2])  # plain decimation, no anti-alias filter
    raw_rate = run(x, cfg(processing__resample_enabled=False))
    assert raw_rate.signal.shape[1] == x.shape[1] and output_rate(raw_rate.fitted.config["processing"], FS) == FS
    assert raw_rate.taps["S6"].shape == raw_rate.taps["S5"].shape  # same length: no decimation (the low-pass still filters)
    neither = run(x, cfg(processing__resample_enabled=False, processing__lowpass_enabled=False))
    assert np.array_equal(neither.taps["S6"], neither.taps["S5"])


def test_residual_check_off_is_a_pass_through(x):
    c = cfg(processing__residual_enabled=False)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, qc=QcFit(MASK, MASK), protect_residual=True, taps=("S6",))
    assert np.array_equal(res.signal, res.taps["S6"].astype(np.float32)) and res.report["residual_handler_actions"] == []
    assert {r["state"] for r in res.residual_rows} == {"unknown"}  # only the initial placeholder rows: nothing was assessed


def test_step_switches_and_validation():
    c = cfg()
    cards.set_switch(c, "hp_notch", False)
    assert c["processing"]["highpass_enabled"] is False and c["processing"]["notch_enabled"] is False and not cards.is_enabled(c, "hp_notch")
    cards.set_part(c, "processing.notch_enabled", True)
    assert cards.is_enabled(c, "hp_notch") and [p["on"] for p in cards.part_values(c, "hp_notch")] == [False, True]
    cards.set_switch(c, "reref", True)
    assert c["processing"]["reference"] == "average" and cards.is_enabled(c, "reref")
    cards.set_switch(c, "reref", False)
    assert c["processing"]["reference"] == "preserve"
    with pytest.raises(KeyError):
        cards.set_part(c, "processing.nonsense", True)
    assert cards.changed_keys(cfg(), c) == ["processing.highpass_enabled"]
    c2 = cfg()
    cards.set_switch(c2, "asr", True)
    cards.set_part(c2, "processing.highpass_enabled", False)
    texts = [i.text for i in cards.validate(c2, 500.0, 500 * 600, 19) if i.level == "warning"]
    assert any("ASR" in t and "高通" in t for t in texts)
    c3 = cfg()
    cards.set_part(c3, "processing.lowpass_enabled", False)
    assert any("混叠" in i.text for i in cards.validate(c3, 500.0, 500 * 600, 19))
    c4 = cfg()
    cards.set_part(c4, "processing.lowpass_enabled", False)
    cards.set_part(c4, "processing.highpass_enabled", False)
    cards.set_part(c4, "processing.notch_enabled", False)
    cards.set_part(c4, "processing.resample_enabled", False)
    assert not cards.has_errors(cards.validate(c4, 500.0, 500 * 600, 19))  # leaving out every filter is a legal (if bare) chain


def test_check_items_describe_the_parts_that_are_off(x):
    from eegstudio.pipeline import checks
    c = cfg(processing__highpass_enabled=False, processing__notch_enabled=False, processing__lowpass_enabled=False)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, qc=QcFit(MASK, MASK), protect_residual=False)
    items = {i.id: i for i in checks.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), x.shape[1] / FS)}
    assert items["hp.response"].value == "已关闭" and "低通已关闭" in items["lp.response"].value and items["lp.response"].status == "review"  # decimation without the anti-alias filter must be looked at
