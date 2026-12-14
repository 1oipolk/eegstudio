"""The intermediate stages of the sEEG steps (``seeg/chain.py``), their stored pyramids ("run up to this step", ``seeg/stages.py``) and the viewer state of the step page
(``seeg/working.py``): a streamed stage is the final chain's own output; a window computed on demand agrees with it after its warm-up."""
import numpy as np
import pytest

from eegstudio.seeg import chain as ch
from eegstudio.seeg import config as sc
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.prep import SeegGroupSession
from eegstudio.seeg.stages import run_stage, stage_file, stage_state
from eegstudio.seeg.working import build_working_state
from seegfile import contact_names
from test_seeg_causal import make, run
from test_seeg_prep import work  # noqa: F401  (fixture)

NAMES = contact_names()


@pytest.mark.parametrize("mf", ["iir", "iir_zp", "fir"])
def test_the_streamed_stage_is_the_final_chains_output(tmp_path, mf):
    rec, _ = make(tmp_path, "REC")
    iv = {"B'3": [(20000, 24000, "exclude")], "A'2": [(30000, 31000, "zero")]}
    for spec in (mt.MontageSpec("average", "shaft"), mt.MontageSpec("bipolar")):
        p = pr.ProcessParams(montage=spec, out_fs=250.0, lowpass_hz=100.0, main_filter=mf)
        _, out = run(rec, tmp_path, f"r{mf}{spec.kind}", p, intervals=iv)
        s7 = np.concatenate(list(ch.blocks(rec, p, set(), iv, "S7", 0, rec.samples)), axis=1)
        assert s7.shape == out["main"].shape
        np.testing.assert_allclose(s7, out["main"], atol=1e-9)  # the same chain, the same numbers
        s6 = np.concatenate(list(ch.blocks(rec, p, set(), iv, "S6", 0, rec.samples)), axis=1)
        mono = mt.build(mt.MontageSpec("monopolar"), rec.contacts, rec.shafts)
        assert s6.shape == (len(rec.contacts), out["main"].shape[1]) and mono.names == rec.contacts


@pytest.mark.parametrize("hf", ["fir", "fir_causal", "iir", "iir_zp"])
def test_the_streamed_hfo_stages_are_the_runs_hfo_band(tmp_path, hf):
    """Step ③'s HFO band before the reference (H6) and step ④'s after it (H7): the run's own filter, decimation and reference, with zeroed and masked stretches."""
    rec, _ = make(tmp_path, "REC")
    iv = {"B'3": [(20000, 24000, "exclude")], "A'2": [(30000, 31000, "zero")], "H'2": [(40000, 41000, "neighbours")]}
    for spec in (mt.MontageSpec("average", "shaft"), mt.MontageSpec("bipolar")):
        p = pr.ProcessParams(montage=spec, out_fs=250.0, lowpass_hz=100.0, hfo_enabled=True, hfo_filter=hf, hfo_out_fs=500.0, hfo_preset="custom", hfo_band=(80.0, 200.0))
        res, out = run(rec, tmp_path, f"h{hf}{spec.kind}", p, intervals=iv)
        h7 = np.concatenate(list(ch.blocks(rec, p, set(), iv, "H7", 0, rec.samples)), axis=1)
        assert h7.shape == out["hfo"].shape, (h7.shape, out["hfo"].shape)
        np.testing.assert_allclose(h7, out["hfo"], atol=1e-9)  # the same chain, the same numbers
        h6 = np.concatenate(list(ch.blocks(rec, p, set(), iv, "H6", 0, rec.samples)), axis=1)
        assert h6.shape == (len(rec.contacts), out["hfo"].shape[1]) and ch.stage_rows(rec, p, set(), "H7") == res["rows"]
    w, t = ch.window(rec, p, set(), iv, "H7", 35.0, 40.0)
    assert t == pytest.approx(35.0) and w.shape[1] == 5 * 500
    ref = out["hfo"][:, 35 * 500:40 * 500]
    assert np.abs(w - ref).max() < 0.02 * np.abs(ref).max()  # (a window with its short warm-up: the HFO filters have settled)
    with pytest.raises(ValueError):
        next(ch.blocks(rec, pr.ProcessParams(), set(), {}, "H6", 0, 1000))


@pytest.mark.parametrize("mf", ["iir", "fir"])
def test_a_window_on_demand_agrees_with_the_streamed_stage_after_its_warm_up(tmp_path, mf):
    rec, _ = make(tmp_path, "REC")
    p = pr.ProcessParams(montage=mt.MontageSpec("bipolar"), out_fs=250.0, lowpass_hz=100.0, main_filter=mf)
    full = np.concatenate(list(ch.blocks(rec, p, set(), {}, "S7", 0, rec.samples)), axis=1)
    w, t = ch.window(rec, p, set(), {}, "S7", 35.0, 40.0)
    assert t == pytest.approx(35.0) and w.shape[1] == 5 * 250
    ref = full[:, 35 * 250:40 * 250]
    assert np.abs(w - ref).max() < 0.02 * np.abs(ref).max()  # (the causal filter has settled after 20 s: what is left is the start-up's tail)
    s5, t5 = ch.window(rec, p, set(), {}, "S5", 30.0, 31.0)
    assert s5.shape == (len(rec.contacts), 1000) and t5 == pytest.approx(30.0) and abs(float(np.nanmedian(s5))) < 20.0  # (the DC offset is gone)
    s4, _ = ch.window(rec, p, set(), {"B'3": [(20000, 24000, "zero")]}, "S4", 19.0, 25.0, warmup=0.0)
    i = rec.contacts.index("B'3")
    assert np.all(s4[i, 1000:5000] == 0.0) and np.abs(s4[i, :900]).max() > 0  # the stretch as zero treats it


def test_run_up_to_a_step_stores_its_stage_and_a_change_makes_it_stale(work):  # noqa: F811
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    assert g.stage_state("s_filter") == "none"
    info = g.run_step("s_filter")
    assert info["failed"] == [] and g.stage_state("s_filter") == "ran" and g.stage_counts("s_filter") == dict(ran=2, total=2)
    f = stage_file(g, "P1", "s_filter")
    with np.load(f) as z:
        assert int(z["samples"]) == 120 * 500  # (the main band before the reference: 120 s at the output rate, 500 Hz)
    g.set_value("filter.lowpass_hz", 100)
    assert stage_state(g, "P1", "s_filter") == "stale" and g.stage_state("s_filter") == "stale" and stage_file(g, "P1", "s_filter") is None
    run_stage(g, "P1", "s_filter")
    assert stage_state(g, "P1", "s_filter") == "ran"
    g.set_value("reference.kind", "average")  # (step ④, after ③: its stored stage stays)
    assert stage_state(g, "P1", "s_filter") == "ran"


def test_with_the_hfo_band_on_step_three_stores_it_too_and_both_final_bands_have_a_preview(work):  # noqa: F811
    from eegstudio.seeg.stages import load_preview, make_preview, preview_file, preview_sig
    from eegstudio.viewer_core.source import ArraySource
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    g.set_part("hfo.enabled", True)
    vm = build_working_state(g)["vm"]
    assert list(vm.sources) == ["S0", "S1", "S2", "S3", "S4", "S5", "S6"] and "预览" in vm.sources["S6"].label  # (③ HFO before the reference; ④ HFO previewed)
    s4, s6 = vm.sources["S4"], vm.sources["S6"]
    assert s4.fs == 1000.0 and s6.fs == 1000.0 and len(s6.names) < len(s4.names)  # (bipolar: one row fewer per shaft)
    w = s4.window(30.0, 31.0)
    assert w.shape[1] == 1000 and np.isfinite(w[s4.names.index("B'1")]).all()
    g.run_step("s_filter")
    assert g.stage_state("s_filter") == "ran" and stage_file(g, "P1", "s_filter", "H6") is not None and stage_file(g, "P1", "s_filter", "S6") is not None
    with np.load(stage_file(g, "P1", "s_filter", "H6")) as z:
        assert int(z["samples"]) == 120 * 1000  # (the HFO band before the reference, at its own rate)
    s4 = build_working_state(g)["vm"].sources["S4"]
    lo, hi = s4.envelope(0.0, s4.duration, 300)  # (a long span: from the stored stage at once)
    assert s4.pyramid_for(0.0, s4.duration) and np.isfinite(lo).any()
    p = sc.to_params(g.cfg)
    removed, iv = g.removed_in("P1"), g.sessions["P1"].intervals()
    sig_m, sig_h = preview_sig(g, "P1", p, removed, iv, "S7"), preview_sig(g, "P1", p, removed, iv, "H7")
    assert sig_m != sig_h
    make_preview(g, "P1", sig_h, key="H7")
    got = load_preview(preview_file(g, "P1", sig_h, "H7"))
    assert got is not None and got[1] == 120 * 1000 and preview_file(g, "P1", sig_h, "H7").name.startswith("H7_")
    s6 = build_working_state(g)["vm"].sources["S6"]
    seg = s6.parts[0][1] if hasattr(s6, "parts") else s6
    assert getattr(seg, "preview", {}).get("key") == "H7"
    g.set_part("hfo.enabled", False)
    off = build_working_state(g)["vm"].sources
    assert g.stage_state("s_filter") in ("ran", "stale") and "仅查看" in off["S4"].label and "仅查看" in off["S6"].label  # (off: the HFO band only viewed)
    g.set_part("hfo.enabled", True)
    g.run()
    vm = build_working_state(g)["vm"]
    assert "预览" not in vm.sources["S6"].label and isinstance(vm.sources["S6"].parts[0][1], ArraySource)  # (now the stored HFO band of the result)


def test_the_working_state_has_a_stage_per_step_and_the_masks_of_the_steps(work):  # noqa: F811
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    st = build_working_state(g)
    vm = st["vm"]
    assert list(vm.sources) == ["S0", "S1", "S2", "S3", "S4", "S5", "S6"] and st["records"] == ["P1", "P2"]  # (S4 / S6: the HFO band, always there to look at)
    reasons = {(m["channel"], m["reason"]) for m in vm.masks_raw}
    assert not any(r in ("removed", "proposed") for _, r in reasons)  # (a suggestion is not ticked: nothing struck out)
    g.toggle_candidate("A'3")
    reasons = {(m["channel"], m["reason"]) for m in build_working_state(g)["vm"].masks_raw}
    assert ("A'3", "proposed") in reasons and not any(r == "removed" for _, r in reasons)  # ticked for removal, not confirmed yet
    assert any(c == "B'2" and "saturation" in r for c, r in reasons)
    g.set_exception("P2", "A'3", "keep")
    g.confirm_step("s_bad", "tester")
    st = build_working_state(g)
    vm = st["vm"]
    assert any(m["channel"] == "A'3" and m["reason"] == "removed" for m in vm.masks_raw)
    s6 = vm.sources["S3"]  # (③ the main band before the reference: the chain's own S6)
    assert "A'3" in s6.names  # (P2 keeps it: the timeline has the row, empty in P1)
    seg1 = st["timeline"].segment("P1")
    w = s6.window(seg1.offset + 30.0, seg1.offset + 32.0)
    assert np.all(np.isnan(w[s6.names.index("A'3")])) and np.isfinite(w[s6.names.index("B'1")]).all()
    seg2 = st["timeline"].segment("P2")
    w2 = s6.window(seg2.offset + 30.0, seg2.offset + 32.0)
    assert np.isfinite(w2[s6.names.index("A'3")]).all()
    g.run()
    st = build_working_state(g)
    assert st["vm"].sources["S5"].label.startswith("④") and "预览" not in st["vm"].sources["S5"].label  # (now the stored result)
    lo, hi = st["vm"].sources["S5"].envelope(0.0, st["vm"].duration, 400)
    assert np.isfinite(lo).any()
    g.run_step("s_filter")
    big = build_working_state(g)["vm"].sources["S3"]
    lo, hi = big.envelope(0.0, big.duration, 300)  # a long span: from the stored pyramid at once
    assert big.pyramid_for(0.0, big.duration) and np.isfinite(lo).any()
    assert ch.changes_raw("zero") and not ch.changes_raw("exclude") and sc.defaults()["stretch"]["handling"] == "exclude"


def test_the_final_steps_preview_has_a_whole_record_envelope_made_once_for_what_it_is_made_of(work):  # noqa: F811
    """The final step (④) before a run is computed on demand; its whole-record envelope is made in the background (``stages.make_preview``), stored under the
    parameters, removed contacts, handled stretches and data it is made of, and attached: long views come from it at once, short ones fall back to it."""
    from eegstudio.seeg.stages import PREVIEW_BLOCK, load_preview, make_preview, preview_file, preview_sig
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    src = build_working_state(g)["vm"].sources["S5"]
    part = next(p for seg, p in src.parts if seg.id == "P1")
    assert part.pyr is None and part.preview["rid"] == "P1"  # nothing stored yet
    sig = part.preview["sig"]
    assert sig == preview_sig(g, "P1")
    levels, n = make_preview(g, "P1", sig)
    assert levels[0][0] == PREVIEW_BLOCK and preview_file(g, "P1", sig).exists()
    # it contains the final step's own samples: the stream of the whole chain (what the run makes)
    p = sc.to_params(g.cfg)
    s7 = np.concatenate(list(ch.blocks(g.sessions["P1"].record, p, set(g.removed_in("P1")), g.sessions["P1"].intervals(), "S7", 0, g.sessions["P1"].record.samples)), axis=1)
    assert s7.shape[1] == n
    m = s7.shape[1] // PREVIEW_BLOCK
    r = s7[:, :m * PREVIEW_BLOCK].reshape(s7.shape[0], m, PREVIEW_BLOCK)
    np.testing.assert_allclose(levels[0][1][:, :m], r.min(axis=2), atol=1e-4)
    np.testing.assert_allclose(levels[0][2][:, :m], r.max(axis=2), atol=1e-4)
    # stored: the next state has it attached (mapped); long views are drawn from it, nothing to compute
    again = next(p for seg, p in build_working_state(g)["vm"].sources["S5"].parts if seg.id == "P1")
    assert again.pyr is not None and again.stage_tag == sig and again.pyramid_for(0.0, 300.0) and not again.pyramid_for(0.0, 100.0)
    # anything it is made of changes the signature: the stored one is not used
    g.set_value("filter.lowpass_hz", 100)
    assert preview_sig(g, "P1") != sig
    fresh = next(p for seg, p in build_working_state(g)["vm"].sources["S5"].parts if seg.id == "P1")
    assert fresh.pyr is None and load_preview(preview_file(g, "P1", preview_sig(g, "P1"))) is None
    g.set_value("filter.lowpass_hz", 120)
    g.toggle_candidate("A'3")
    g.confirm_step("s_bad", "tester")
    assert preview_sig(g, "P1") != sig  # (a contact removed)


def test_step_threes_stages_have_a_whole_record_envelope_before_run_up_to_this_step(work):  # noqa: F811
    """③ (S3 main band, S4 HFO band, before the reference) without a stored stage: computed on demand, with a whole-record envelope made in the background
    (``stages.make_preview``, keys S6 / H6) and attached; its signature leaves the reference out (③ comes before it); after "run up to this step" the stored stage
    is used instead."""
    from eegstudio.seeg.stages import PREVIEW_BLOCK, load_preview, make_preview, preview_file, preview_sig
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    g.set_part("hfo.enabled", True)
    vm = build_working_state(g)["vm"]
    for vkey, ck in (("S3", "S6"), ("S4", "H6")):
        part = next(p for seg, p in vm.sources[vkey].parts if seg.id == "P1")
        assert part.pyr is None and part.preview["key"] == ck and part.preview["sig"] == preview_sig(g, "P1", key=ck)
        levels, n = make_preview(g, "P1", part.preview["sig"], key=ck)
        rec = g.sessions["P1"].record
        st = np.concatenate(list(ch.blocks(rec, sc.to_params(g.cfg), set(g.removed_in("P1")), g.sessions["P1"].intervals(), ck, 0, rec.samples)), axis=1)
        assert st.shape[1] == n
        m = n // PREVIEW_BLOCK
        r = st[:, :m * PREVIEW_BLOCK].reshape(st.shape[0], m, PREVIEW_BLOCK)
        np.testing.assert_allclose(levels[0][1][:, :m], r.min(axis=2), atol=1e-4)  # (the stage's own samples)
        np.testing.assert_allclose(levels[0][2][:, :m], r.max(axis=2), atol=1e-4)
    vm = build_working_state(g)["vm"]
    for vkey in ("S3", "S4"):
        part = next(p for seg, p in vm.sources[vkey].parts if seg.id == "P1")
        assert part.pyr is not None and part.pyramid_for(0.0, 300.0)  # (stored: attached at once)
    sig_s6, sig_s7 = preview_sig(g, "P1", key="S6"), preview_sig(g, "P1", key="S7")
    g.set_value("reference.kind", "average")  # (after ③: its envelope stays, the final step's does not)
    assert preview_sig(g, "P1", key="S6") == sig_s6 and preview_sig(g, "P1", key="S7") != sig_s7
    g.set_value("filter.lowpass_hz", 100)
    assert preview_sig(g, "P1", key="S6") != sig_s6
    g.set_value("filter.lowpass_hz", 120)
    g.run_step("s_filter")
    part = next(p for seg, p in build_working_state(g)["vm"].sources["S3"].parts if seg.id == "P1")
    assert part.pyr is not None and not getattr(part, "preview", None)  # (the stored stage of the run; nothing to make in the background)
    assert load_preview(preview_file(g, "P1", sig_s6, "S6")) is not None and stage_file(g, "P1", "s_filter", "S6") is not None



def test_the_hfo_band_can_be_looked_at_with_its_switch_off_and_is_not_stored(work):  # noqa: F811
    """2026-12-10: the HFO stages (S4 before the reference, S6 after it) are always in the viewer. With the switch of step 3 off they are made from the card's HFO
    settings for the viewer only ("view only"): the same samples as with the switch on, their whole-record envelope made the same way and shared; a run neither
    makes nor stores them, the export has no HFO file."""
    from eegstudio.seeg.stages import load_preview, make_preview, preview_file, preview_sig
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=1)
    g.ensure_working()
    assert g.cfg["hfo"]["enabled"] is False
    vm = build_working_state(g)["vm"]
    s4, s6 = vm.sources["S4"], vm.sources["S6"]
    assert "仅查看" in s4.label and "仅查看" in s6.label and s4.fs == 1000.0 and s6.fs == 1000.0
    w_off4, w_off6 = s4.window(30.0, 31.0), s6.window(30.0, 31.0)
    assert np.isfinite(w_off4[s4.names.index("B'1")]).all() and w_off6.shape[1] == 1000
    sig_off, sig7_off = preview_sig(g, "P1", key="H6"), preview_sig(g, "P1", key="S7")
    g.set_part("hfo.enabled", True)
    assert preview_sig(g, "P1", key="S7") == sig7_off  # (nor is it part of the main band's)
    on = build_working_state(g)["vm"].sources
    assert "仅查看" not in on["S4"].label and preview_sig(g, "P1", key="H6") == sig_off  # (the switch is not part of what the band is made of)
    np.testing.assert_allclose(on["S4"].window(30.0, 31.0), w_off4, atol=1e-5)
    np.testing.assert_allclose(on["S6"].window(30.0, 31.0), w_off6, atol=1e-5)
    g.set_part("hfo.enabled", False)
    levels, n = make_preview(g, "P1", sig_off, key="H6")  # (the background envelope of a band that is only viewed)
    assert n == 120 * 1000 and load_preview(preview_file(g, "P1", sig_off, "H6")) is not None
    part = next(p for seg, p in build_working_state(g)["vm"].sources["S4"].parts if seg.id == "P1")
    assert part.pyr is not None
    g.run()
    st = build_working_state(g)
    s6 = st["vm"].sources["S6"]
    assert "仅查看" in s6.label and np.isfinite(s6.window(st["timeline"].segment("P1").offset + 30.0, st["timeline"].segment("P1").offset + 31.0)).any()
    info = g.sessions["P1"].result_info()
    assert not info.get("hfo") and not (g.sessions["P1"].result_dir / "hfo.npy").exists()  # (the run did not make it)


def test_step_threes_hfo_stage_is_locked_with_its_main_band():
    from eegstudio.seeg.cards import SeegCards
    assert SeegCards.companions == {"S3": ("S4",)} and "S6" in SeegCards.never_locked
