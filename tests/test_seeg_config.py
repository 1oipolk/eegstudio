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


def test_the_defaults_are_the_chain_the_branch_used_so_far_except_the_handlings():
    p = sc.to_params(sc.defaults())
    old = ProcessParams()
    assert p.to_json() == dict(old.to_json(), bad_handling="exclude", stim_handling="exclude")  # (2026-12-07: mask - the signal kept, out of the reference - is the default)
    d = sc.defaults()
    assert d["stim"]["handling"] == "exclude" and d["contacts"]["bad_share_max"] == 0.5 and d["contacts"]["remove_corr"] == d["contacts"]["remove_bad"] == []
    assert d["correlation"] == dict(z_limit=6.0, share_max=0.5, neg_min_segments=20, neg_share=0.8, auto=False) and not d["contacts"]["auto_bad"]


@pytest.mark.parametrize("change", [
    lambda c: c["filter"].update(highpass_enabled=False),
    lambda c: c["filter"].update(notch_enabled=True, notch_hz=60, notch_harmonics=True),
    lambda c: c["filter"].update(main_filter="fir", out_fs=1000, lowpass_hz=200.0),
    lambda c: c["reference"].update(kind="average", scope="global"),
    lambda c: c["reference"].update(kind="bipolar", pairs=[["A'1", "A'3"]]),
    lambda c: c["hfo"].update(enabled=True, preset="custom", lo=100.0, hi=300.0, filter="iir_zp", out_fs=2000),
    lambda c: c["stim"].update(handling="zero", scope="near2"),
    lambda c: c["stretch"].update(handling="neighbours"),
])
def test_the_table_and_the_chain_parameters_translate_both_ways(change):
    cfg = sc.defaults()
    change(cfg)
    again = sc.from_params(sc.to_params(cfg), base=sc.defaults())
    assert sc.to_params(again).to_json() == sc.to_params(cfg).to_json()


def test_an_older_records_parameters_become_the_table_with_the_three_handlings():
    old = ProcessParams.from_json(dict(montage=dict(kind="laplacian"), main_filter="iir_zp", bad_handling="bridge", hfo_enabled=True))
    cfg = sc.from_params(old)
    assert cfg["stretch"]["handling"] == "neighbours" and cfg["stim"]["handling"] == "exclude"  # (linear -> interpolation, keep -> mask: 2026-12-07)
    assert cfg["reference"]["kind"] == "laplacian" and cfg["filter"]["main_filter"] == "iir_zp" and cfg["hfo"]["enabled"]
    assert sc.to_params(cfg).to_json() == dict(old.to_json(), bad_handling="neighbours", stim_handling="exclude")  # (the rest of the chain is the same; the result's key says stale)
    assert sc.from_params(ProcessParams())["stretch"]["handling"] == "exclude"


def test_an_older_table_is_brought_to_the_five_steps():
    raw = dict(contacts=dict(remove=["A'1", "B'2"], bad_share_max=0.4), stim=dict(handling="keep"), stretch=dict(handling="hold"))
    cfg = SEEG.complete(raw)
    assert sc.migrate(cfg, raw)
    assert cfg["contacts"]["remove_bad"] == ["A'1", "B'2"] and cfg["contacts"]["remove_corr"] == [] and "remove" not in cfg["contacts"]
    assert cfg["stim"]["handling"] == "exclude" and cfg["stretch"]["handling"] == "zero" and cfg["contacts"]["bad_share_max"] == 0.4
    assert not sc.migrate(cfg, cfg)  # (once is enough)


def test_the_presets():
    cfg = sc.apply_preset(sc.defaults(), "retro")
    assert cfg["filter"]["main_filter"] == "fir" and cfg["hfo"]["filter"] == "fir" and sc.preset_of(cfg) == "retro" and sc.preset_of(sc.defaults()) == "causal"
    cfg["filter"]["lowpass_hz"] = 100.0
    assert sc.preset_of(cfg) == ""


def test_the_cards_cover_the_table_and_are_edited_through_it():
    keys = {k for c in SEEG.cards for k in SEEG.card_keys(c)}
    table = {f"{s}.{k}" for s, v in sc.defaults().items() for k in v}
    assert keys <= table and [c.name for c in SEEG.cards] == ["s_corr", "s_bad", "s_filter", "s_ref", "s_audit"] and not {c.name for c in SEEG.cards} & {c.name for c in cd.CARDS}
    assert table - keys == set()  # every value of the table belongs to a step (its confirmation depends on it)
    cfg = sc.defaults()
    with pytest.raises(ValueError):
        SEEG.set_value(cfg, "filter.highpass_hz", 50)
    SEEG.set_value(cfg, "filter.out_fs", "1000")
    assert cfg["filter"]["out_fs"] == 1000
    SEEG.set_value(cfg, "contacts.remove_bad", "A'1, B'2")
    assert cfg["contacts"]["remove_bad"] == ["A'1", "B'2"] and SEEG.get_value(cfg, "contacts.remove_bad") == ["A'1", "B'2"]
    owner = {k: c.name for c in SEEG.cards for k in SEEG.card_keys(c)}
    assert owner["contacts.remove_corr"] == "s_corr" and owner["contacts.remove_bad"] == "s_bad" and owner["correlation.z_limit"] == "s_corr"
    assert owner["quality.jump_z"] == "s_bad" and owner["quality.rail_count"] == "s_bad" and owner["hfo.preset"] == "s_filter" and owner["filter.out_fs"] == "s_filter"
    assert SEEG.has_switch(SEEG.by_name["s_ref"]) and SEEG.is_enabled(cfg, "s_ref")
    SEEG.set_switch(cfg, "s_ref", False)
    assert cfg["reference"]["kind"] == "monopolar" and not SEEG.is_enabled(cfg, "s_ref")
    SEEG.set_switch(cfg, "s_ref", True)
    assert cfg["reference"]["kind"] == "bipolar"
    assert not SEEG.is_enabled(cfg, "s_audit") and SEEG.is_enabled(cfg, "s_corr") and SEEG.is_enabled(cfg, "s_filter") and not cfg["hfo"]["enabled"]
    assert [p["key"] for p in SEEG.card_values(cfg, "s_ref")] == ["reference.kind"]  # (the scope only for the average)
    cfg["reference"]["kind"] = "average"
    assert [p["key"] for p in SEEG.card_values(cfg, "s_ref")] == ["reference.kind", "reference.scope"]
    assert "因果" in SEEG.choice_label("filter.main_filter", "iir") and "非因果" in SEEG.choice_label("filter.main_filter", "fir")
    assert "范围事后定" in SEEG.choice_label("stretch.handling", "exclude") and SEEG.choice_label("filter.out_fs", 500) == "500 Hz"
    assert STRETCH_CHOICES == ("exclude", "zero", "neighbours") and all(h in marks.HANDLING for h in STRETCH_CHOICES)
    assert "掩码" in SEEG.choice_label("stim.handling", "exclude") and "插值" in SEEG.choice_label("stretch.handling", "neighbours")


def test_a_steps_signature_holds_only_while_it_and_the_steps_before_it_do_not_change():
    cfg = sc.defaults()
    sig = {c.name: SEEG.signature(cfg, c.name) for c in SEEG.cards}
    later = copy.deepcopy(cfg)
    later["filter"]["lowpass_hz"] = 100.0  # (step ③)
    assert all(SEEG.signature(later, n) == sig[n] for n in ("s_corr", "s_bad"))
    assert all(SEEG.signature(later, n) != sig[n] for n in ("s_filter", "s_ref", "s_audit"))
    pairs = copy.deepcopy(cfg)
    pairs["reference"]["pairs"] = [["A'1", "A'2"]]  # (clicked, not a parameter row: still part of the reference step)
    assert SEEG.signature(pairs, "s_ref") != sig["s_ref"] and SEEG.signature(pairs, "s_filter") == sig["s_filter"]
    bad = copy.deepcopy(cfg)
    bad["quality"]["jump_z"] = 10.0  # (step ②: not step ①)
    assert SEEG.signature(bad, "s_corr") == sig["s_corr"] and SEEG.signature(bad, "s_bad") != sig["s_bad"]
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
    assert [i.card for i in issues if i.level == "error"] == ["s_filter"]
    old = sc.defaults()
    old["stretch"]["handling"] = "hold"
    assert any(i.card == "s_bad" and i.level == "warning" and "旧" in i.text for i in validate(old, 2000.0))
    nc = sc.apply_preset(sc.defaults(), "retro")
    assert any(i.card == "s_ref" and "不是严格因果" in i.text for i in validate(nc, 2000.0))
    assert not SEEG.causal(nc) and not SEEG.causal(sc.defaults())  # (the default handles short stretches by "exclude": its range is decided afterwards)
    keep = sc.defaults()
    keep["stretch"]["handling"] = keep["stim"]["handling"] = "keep"  # (an older table's "mark only" everywhere: the chain still knows it, the card offers it no more)
    assert SEEG.causal(keep)
