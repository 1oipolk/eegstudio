"""The sEEG branch's parameter table and its step cards: defaults, the translation to the processing chain and back (an older record's parameters), the cards on the
step page, the validation on the card where a value is set."""
import copy

import pytest

from eegstudio.pipeline import cards as cd
from eegstudio.seeg import config as sc
from eegstudio.seeg import marks
from eegstudio.seeg.cards import SEEG, STRETCH_CHOICES, validate
from eegstudio.seeg.montage import MontageSpec
from eegstudio.seeg.process import ProcessParams


def test_the_defaults_are_the_chain_the_branch_used_so_far_except_the_short_stretches():
    p = sc.to_params(sc.defaults())
    old = ProcessParams()
    assert p.to_json() == dict(old.to_json(), bad_handling="exclude")  # the one new default: short bad stretches out of the reference, signal kept
    assert sc.defaults()["stim"]["handling"] == "keep" and sc.defaults()["contacts"]["bad_share_max"] == 0.5


@pytest.mark.parametrize("change", [
    lambda c: c["filter"].update(highpass_enabled=False),
    lambda c: c["filter"].update(notch_enabled=True, notch_hz=60, notch_harmonics=True),
    lambda c: c["filter"].update(main_filter="fir", out_fs=1000, lowpass_hz=200.0),
    lambda c: c["reference"].update(kind="average", scope="global"),
    lambda c: c["reference"].update(kind="bipolar", pairs=[["A'1", "A'3"]]),
    lambda c: c["hfo"].update(enabled=True, preset="custom", lo=100.0, hi=300.0, filter="iir_zp", out_fs=2000),
    lambda c: c["stim"].update(handling="linear", scope="near2"),
    lambda c: c["stretch"].update(handling="neighbours"),
])
def test_the_table_and_the_chain_parameters_translate_both_ways(change):
    cfg = sc.defaults()
    change(cfg)
    again = sc.from_params(sc.to_params(cfg), base=sc.defaults())
    assert sc.to_params(again).to_json() == sc.to_params(cfg).to_json()


def test_an_older_records_parameters_become_the_table_and_keep_their_result():
    old = ProcessParams.from_json(dict(montage=dict(kind="laplacian"), main_filter="iir_zp", bad_handling="bridge", hfo_enabled=True))
    cfg = sc.from_params(old)
    assert cfg["stretch"]["handling"] == "linear" and cfg["reference"]["kind"] == "laplacian" and cfg["filter"]["main_filter"] == "iir_zp" and cfg["hfo"]["enabled"]
    assert sc.to_params(cfg).to_json() == old.to_json()  # the same chain: the old result stays fresh
    assert sc.from_params(ProcessParams())["stretch"]["handling"] == "keep"  # (a record processed before the new default: its stretches stay "mark only")


def test_the_presets():
    cfg = sc.apply_preset(sc.defaults(), "retro")
    assert cfg["filter"]["main_filter"] == "fir" and cfg["hfo"]["filter"] == "fir" and sc.preset_of(cfg) == "retro" and sc.preset_of(sc.defaults()) == "causal"
    cfg["filter"]["lowpass_hz"] = 100.0
    assert sc.preset_of(cfg) == ""


def test_the_cards_cover_the_table_and_are_edited_through_it():
    keys = {k for c in SEEG.cards for k in SEEG.card_keys(c)}
    table = {f"{s}.{k}" for s, v in sc.defaults().items() for k in v}
    assert keys <= table and len({c.name for c in SEEG.cards}) == 9 and not {c.name for c in SEEG.cards} & {c.name for c in cd.CARDS}
    assert table - keys == set()  # every value of the table belongs to a step (its confirmation depends on it)
    cfg = sc.defaults()
    with pytest.raises(ValueError):
        SEEG.set_value(cfg, "filter.highpass_hz", 50)
    SEEG.set_value(cfg, "filter.out_fs", "1000")
    assert cfg["filter"]["out_fs"] == 1000
    SEEG.set_value(cfg, "contacts.keep", "A'1, B'2")
    assert cfg["contacts"]["keep"] == ["A'1", "B'2"] and SEEG.get_value(cfg, "contacts.keep") == ["A'1", "B'2"]
    assert SEEG.has_switch(SEEG.by_name["s_ref"]) and SEEG.is_enabled(cfg, "s_ref")
    SEEG.set_switch(cfg, "s_ref", False)
    assert cfg["reference"]["kind"] == "monopolar" and not SEEG.is_enabled(cfg, "s_ref")
    SEEG.set_switch(cfg, "s_ref", True)
    assert cfg["reference"]["kind"] == "bipolar"
    assert not SEEG.is_enabled(cfg, "s_hfo") and not SEEG.is_enabled(cfg, "s_audit") and SEEG.is_enabled(cfg, "s_stim")
    assert [p["key"] for p in SEEG.card_values(cfg, "s_ref")] == ["reference.kind"]  # (the scope only for the average)
    cfg["reference"]["kind"] = "average"
    assert [p["key"] for p in SEEG.card_values(cfg, "s_ref")] == ["reference.kind", "reference.scope"]
    assert "因果" in SEEG.choice_label("filter.main_filter", "iir") and "非因果" in SEEG.choice_label("filter.main_filter", "fir")
    assert "范围事后定" in SEEG.choice_label("stretch.handling", "exclude") and SEEG.choice_label("filter.out_fs", 500) == "500 Hz"
    assert STRETCH_CHOICES == ("exclude", "neighbours", "zero", "keep") and "exclude" in marks.HANDLING


def test_a_steps_signature_holds_only_while_it_and_the_steps_before_it_do_not_change():
    cfg = sc.defaults()
    sig = {c.name: SEEG.signature(cfg, c.name) for c in SEEG.cards}
    later = copy.deepcopy(cfg)
    later["filter"]["lowpass_hz"] = 100.0  # (step ⑥)
    assert all(SEEG.signature(later, n) == sig[n] for n in ("s_stim", "s_assess", "s_contacts", "s_stretch", "s_hp"))
    assert all(SEEG.signature(later, n) != sig[n] for n in ("s_lp", "s_ref", "s_hfo", "s_audit"))
    pairs = copy.deepcopy(cfg)
    pairs["reference"]["pairs"] = [["A'1", "A'2"]]  # (clicked, not a parameter row: still part of the reference step)
    assert SEEG.signature(pairs, "s_hfo") != sig["s_hfo"] and SEEG.signature(pairs, "s_lp") == sig["s_lp"]
    assert SEEG.changed_keys(cfg, later) == ["filter.lowpass_hz"]


def test_validation_puts_each_problem_on_its_card():
    cfg = sc.defaults()
    assert not cd.has_errors(validate(cfg, 2000.0))
    cfg["filter"]["out_fs"] = 2000
    cfg["filter"]["lowpass_hz"] = 990.0
    assert not cd.has_errors(validate(cfg, 2000.0))
    bad = sc.defaults()
    bad["filter"]["lowpass_hz"] = 300.0  # above half the 500 Hz output
    issues = validate(bad, 2000.0)
    assert [i.card for i in issues if i.level == "error"] == ["s_lp"]
    old = sc.defaults()
    old["stretch"]["handling"] = "hold"
    assert any(i.card == "s_stretch" and i.level == "warning" and "旧" in i.text for i in validate(old, 2000.0))
    nc = sc.apply_preset(sc.defaults(), "retro")
    assert any(i.card == "s_ref" and "不是严格因果" in i.text for i in validate(nc, 2000.0))
    assert not SEEG.causal(nc) and not SEEG.causal(sc.defaults())  # (the default handles short stretches by "exclude": its range is decided afterwards)
    keep = sc.defaults()
    keep["stretch"]["handling"] = "keep"
    assert SEEG.causal(keep)
