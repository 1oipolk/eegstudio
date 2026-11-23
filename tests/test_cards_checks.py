import copy

import numpy as np
import pytest

from eegstudio.pipeline import cards, checks
from eegstudio.pipeline.config import defaults, make_config
from eegstudio.pipeline.runner import run_record
from test_pipeline_golden import FS, NAMES, config_for, legacy_case_signal


def cfg():
    return make_config(NAMES)


def test_every_declared_parameter_exists_in_the_default_config_and_is_inside_its_range():
    d = defaults()
    d["processing"]["channels"] = NAMES
    for key, p in cards.PARAM_BY_KEY.items():
        v = cards.get_value(d, key)
        if p.kind in ("int", "float"):
            assert p.lo <= v <= p.hi, (key, v)
        elif p.kind == "choice":
            assert v in p.choices or key == "processing.notch_hz", (key, v)
    assert cards.get_value(d, "processing.notch_hz") == "50 Hz"
    assert [c.name for c in cards.CARDS] == ["qc_mask", "repair", "hp_notch", "asr", "reref", "lp_decimate", "residual"]
    assert all(p.help for c in cards.CARDS for p in c.params if p.advanced)  # every folded-away parameter says in a line what it does
    assert all(any(not p.advanced for p in c.params) or c.name == "residual" for c in cards.CARDS)  # every card has a key parameter, except the all-advanced residual check


def test_set_value_coerces_and_refuses_out_of_range():
    c = cfg()
    cards.set_value(c, "processing.highpass_hz", "1.0")
    assert c["processing"]["highpass_hz"] == 1.0
    cards.set_value(c, "repair.interpolation_max_bad", 3.0)
    assert c["repair"]["interpolation_max_bad"] == 3 and isinstance(c["repair"]["interpolation_max_bad"], int)
    cards.set_value(c, "processing.notch_hz", "60 Hz")
    assert c["processing"]["notch_hz"] == [60]
    cards.set_value(c, "processing.notch_hz", "不陷波")
    assert c["processing"]["notch_hz"] == []
    cards.set_value(c, "processing.reference", "robust")
    with pytest.raises(ValueError):
        cards.set_value(c, "processing.highpass_hz", 50)
    with pytest.raises(ValueError):
        cards.set_value(c, "processing.reference", "linked_ears")
    with pytest.raises(KeyError):
        cards.set_value(c, "processing.nonsense", 1)
    assert cards.get_value(c, "processing.notch_hz") == "不陷波"


def test_switches_and_order_presets():
    c = cfg()
    assert cards.is_enabled(c, "asr") is False and cards.is_enabled(c, "reref") is False and cards.is_enabled(c, "repair") is True
    cards.set_switch(c, "asr", True)
    assert c["repair"]["asr"] is True
    with pytest.raises(ValueError):
        cards.set_switch(c, "qc_mask", False)  # the mask step is the base of everything and cannot be left out
    assert cards.order_label(c).startswith("默认")
    cards.set_order(c, "高通→修复→ASR→参考")
    assert cards.order_of(c) == ("hp_notch", "repair", "asr", "reref")
    assert cards.changed_keys(cfg(), c) == ["repair.asr", "processing.order"]
    from eegstudio.pipeline.runner import order_problems
    assert all(order_problems(list(v)) == [] for v in cards.ORDERS.values())  # every preset is legal


def levels(issues, level):
    return [i.text for i in issues if i.level == level]


def test_validation_errors_and_warnings():
    assert not cards.has_errors(cards.validate(cfg(), 500.0, 100000, 6))
    c = cfg()
    c["processing"]["lowpass_pass_hz"] = 120.0
    assert cards.has_errors(cards.validate(c, 500.0)) and any("低通" in t for t in levels(cards.validate(c, 500.0), "error"))
    c = cfg()
    c["processing"]["output_hz"] = 300
    assert any("整除" in t for t in levels(cards.validate(c, 500.0), "error"))
    c = cfg()
    c["quality"]["step_seconds"] = 0.25  # 125 samples at 500 Hz, but 62.5 at the 250 Hz output: the S7 detector would refuse
    assert [i.card for i in cards.validate(c, 500.0) if i.level == "error"] == ["residual"]
    c = cfg()
    c["processing"]["order"] = ["repair", "asr", "hp_notch", "reref"]
    assert any("ASR" in t for t in levels(cards.validate(c, 500.0), "error"))
    c = cfg()
    c["repair"]["asr"] = True
    c["repair"]["asr_calibration_seconds"] = 100
    assert any("记录的长度" in t for t in levels(cards.validate(c, 500.0, samples=500 * 60), "warning"))  # a short record in a group must not block the others: it only gets no ASR
    c = cfg()
    cards.set_switch(c, "asr", True)
    cards.set_value(c, "repair.asr_cutoff", 5)
    w = levels(cards.validate(c, 500.0, 500 * 600, 19), "warning")
    assert any("发作期" in t for t in w) and any("激进" in t for t in w)
    c = cfg()
    cards.set_value(c, "processing.notch_hz", "不陷波")
    assert any("未做工频陷波" in t for t in levels(cards.validate(c, 500.0), "warning"))
    c = cfg()
    cards.set_value(c, "processing.notch_hz", "60 Hz")
    assert any("不是 50 Hz" in t for t in levels(cards.validate(c, 500.0), "warning"))
    c = cfg()
    cards.set_order(c, "参考→修复→高通→ASR")
    assert any("顺序" in t for t in levels(cards.validate(c, 500.0), "warning"))


@pytest.fixture(scope="module")
def result():
    x = legacy_case_signal()
    c = config_for("average", True, True)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, protect_residual=False)
    return x, res


def test_filter_response_numbers(result):
    resp = checks.filter_response(result[1].fitted)
    assert resp["highpass"][10.0] > -0.05 and resp["highpass"][0.1] < -20
    assert all(g < -20 for g in resp["notch"].values()) and 50.0 in resp["notch"]
    assert resp["lowpass"][100.0] < -55 and resp["factor"] == 2 and resp["output_nyquist"] == 125


def test_items_cover_every_card_and_flag_what_needs_a_person(result):
    x, res = result
    items = checks.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), x.shape[1] / FS)
    by = {i.id: i for i in items}
    assert {"qc.share", "qc.together", "qc.list", "repair.share", "reref.mode", "hp.response", "hp.settling", "lp.response", "asr.share", "asr.retention", "residual.counts"} <= set(by)
    assert by["qc.list"].status == "review"  # a person must always look at the list
    assert by["hp.response"].status == "ok" and by["lp.response"].status == "ok"
    assert by["asr.retention"].status == "review" and "未评估" in by["asr.retention"].value  # no labels: not evaluated, a person decides
    assert {i.card for i in items} == {"qc_mask", "repair", "reref", "hp_notch", "lp_decimate", "asr", "residual"}


def test_residual_count_is_the_final_masks_that_overlap_no_first_round_mask(result):
    x, res = result
    first = res.fitted.masks[0]
    extra = [dict(channel=first["channel"], start=first["start"], end=first["end"], reason="composite_outlier", status="invalid"),  # overlaps: not new
             dict(channel="Cz", start=1e6, end=1e6 + 2, reason="composite_outlier", status="invalid")]  # new in S7
    items = checks.compute_items(res.fitted, res.report, dict(masks=extra, flags=[]), x.shape[1] / FS)
    assert "新增 1 段" in next(i for i in items if i.id == "residual.counts").detail


def test_asr_retention_ratio_on_a_known_signal():
    """A stationary rhythm that ASR leaves alone gives a ratio near 1 in an event window and in the controls."""
    x = legacy_case_signal()
    c = config_for("preserve", False, True)
    res = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, c, protect_residual=False)
    r = checks.asr_retention(lambda a, b: x[:, a:b], x.shape[1], res.fitted, [(60.0, 80.0)], [(30.0, 45.0), (82.0, 95.0)])
    assert len(r["events"]) == 1 and len(r["controls"]) == 2
    assert all(0.3 < v <= 1.05 for v in r["events"] + r["controls"])
    items = checks.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), x.shape[1] / FS, asr_ratios=r, label_count=1)
    ret = next(i for i in items if i.id == "asr.retention")
    assert "对照段" in ret.value and ret.status in ("ok", "review")


def test_pick_controls_avoids_labels_and_masks():
    masks = [dict(channel="F3", start=100.0, end=400.0, status="invalid")]
    ctl = checks.pick_controls(3600.0, [(1000.0, 1100.0)], masks, n=5, length=60.0)
    assert 1 <= len(ctl) <= 5
    for a, b in ctl:
        assert b - a == 60.0 and not (a < 1100 + 60 and b > 1000 - 60) and not (a < 400 + 60 and b > 100 - 60)
    assert checks.pick_controls(100.0, [], [], n=5, length=60.0) == []  # too short to have a control


def test_confirmations_need_a_name_and_follow_the_result(tmp_path, result):
    x, res = result
    rid = checks.result_id(res.fitted)
    conf = checks.Confirmations(tmp_path / "checks.json")
    with pytest.raises(ValueError):
        conf.confirm("qc.list", " ", rid)
    conf.confirm("qc.list", "tester", rid, "looked at all 3 stretches")
    assert conf.status("qc.list", rid)["by"] == "tester"
    other = copy.deepcopy(res.fitted)
    other.config["processing"]["highpass_hz"] = 1.0
    rid2 = checks.result_id(other)
    assert rid2 != rid and conf.status("qc.list", rid2) is None  # a different processing does not inherit the confirmation
    again = checks.Confirmations(tmp_path / "checks.json")
    assert again.status("qc.list", rid)["note"].startswith("looked")
    items = checks.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), x.shape[1] / FS)
    rows = {r["id"]: r for r in checks.items_as_dicts(items, again, rid)}
    assert rows["qc.list"]["confirmed"] and not rows["qc.list"]["needs"] and rows["asr.retention"]["needs"]
