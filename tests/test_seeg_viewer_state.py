"""sEEG branch, M2: the viewer's state (Qt-free): stages as signal sources, the montage's rows, masks and flags, a patient's records on one timeline."""
import numpy as np
import pytest

from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from eegstudio.seeg.viewer_state import build_record_state, build_timeline_state, record_masks, stage_labels
from eegstudio.viewer_core.reference import SEEG, allowed_montages
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()
FS = 1000.0


def make(tmp_path, rid, start="2026-01-01T10:00:00", seconds=60.0, stim=None, seed=1):
    rng = np.random.default_rng(seed)
    n = int(FS * seconds)
    sig = 40 * rng.standard_normal((len(NAMES), n)) + 20 * np.sin(2 * np.pi * 9 * np.arange(n) / FS)
    rec = SeegRecord(write_seeg_record(tmp_path / "rec", rid, fs=FS, seconds=seconds, signal_uv=sig, names=NAMES, start_local=start, stim=stim, seed=seed))
    return rec, SeegSession(rec, tmp_path / "work" / rid, operator="tester")


def test_the_seeg_reference_kind_offers_no_display_montage():
    assert allowed_montages(SEEG) == ("as_recorded",)


def test_a_record_without_result_shows_its_raw_signal_only(tmp_path):
    rec, ses = make(tmp_path, "R1")
    vm, steps = build_record_state(rec, ses)
    assert [k for k, _ in steps] == ["S0"] and vm.names == NAMES and vm.duration == pytest.approx(60.0)
    assert vm.available_montages(0) == ("as_recorded",) and vm.pane_source(0).reference == SEEG
    pk = vm.render(500, 380)
    assert [p.title for p in pk.panes][0].startswith("S0 原始") and len(pk.panes[0].layers) == 1


def test_the_stored_stages_have_the_rows_of_the_montage(tmp_path):
    rec, ses = make(tmp_path, "R1")
    ses.set_params(pr.ProcessParams(montage=mt.MontageSpec("bipolar"), hfo_enabled=True, hfo_preset="ripple", out_fs=250.0, lowpass_hz=100.0, hfo_out_fs=1000.0))
    ses.run()
    vm, steps = build_record_state(rec, ses)
    assert [k for k, _ in steps] == ["S0", "S1", "S2"] and vm.pane_keys == ["S0", "S2"]
    assert steps[1][1].startswith("主频带 0.5–100 Hz · 双极") and steps[2][1].startswith("HFO 80–240 Hz")
    s1, s2 = vm.sources["S1"], vm.sources["S2"]
    assert s1.reference == "bipolar" and s1.names[:3] == ["A'1-A'2", "A'2-A'3", "A'3-A'4"] and s1.fs == 250.0 and s2.fs == 1000.0
    assert vm.display_rows(1) == s2.names and len(s1.names) == 5 + 4 + 3
    vm.set_step(1, "S1")
    pk = vm.render(500, 380)
    assert all(p.notice == "" for p in pk.panes) and len(pk.panes[1].layers) == 1
    # an average reference keeps the contacts as rows (a removed one is simply not there)
    del vm, s1, s2, pk  # (Windows: the old result cannot be replaced while the viewer maps it)
    import gc
    gc.collect()
    ses.remove(["B'2"])
    ses.set_montage(mt.MontageSpec("average", "shaft"))
    ses.run()
    vm2, _ = build_record_state(rec, ses)
    assert vm2.sources["S1"].reference == SEEG and "B'2" not in vm2.sources["S1"].names and vm2.sources["S1"].left_out >= {"B'2"}
    vm2.set_step(1, "S1")
    assert len(vm2.render(500, 380).panes[1].layers) == 1 and "B'2" not in vm2.display_rows(1)


def test_masks_for_removed_contacts_hard_faults_and_flags_for_stimulation(tmp_path):
    rec, ses = make(tmp_path, "R1", stim=[dict(start=10.0, end=15.0, contacts=["A'1", "A'2"], ma=1.0, text="x", reset_on=None), dict(start=None, end=30.0, contacts=["B'1", "B'2"], ma=2.0, text="y",
                                                                                                           reset_on=None)])
    ses.remove(["H'1"], note="x")
    masks, flags = record_masks(rec, ses)
    assert {(m["channel"], m["reason"], m["start"], m["end"]) for m in masks} == {("H'1", "manual", 0.0, 60.0)}
    assert sorted((f["channel"], f["start"]) for f in flags) == [("A'1", 10.0), ("A'2", 10.0), ("B'1", 30.0), ("B'2", 30.0)] and all(f["reason"] == "stim" for f in flags)
    # a flat contact found by the aids becomes a mask over the segments in which it is flat
    sig = 40 * np.random.default_rng(2).standard_normal((len(NAMES), int(FS * 60)))
    sig[NAMES.index("B'3")] = 100.0
    rec2 = SeegRecord(write_seeg_record(tmp_path / "rec", "R2", fs=FS, seconds=60.0, signal_uv=sig, names=NAMES))
    ses2 = SeegSession(rec2, tmp_path / "work" / "R2", operator="t")
    ses2.compute_quality()
    m2, _ = record_masks(rec2, ses2)
    assert [(m["channel"], m["reason"], m["start"], m["end"]) for m in m2] == [("B'3", "flat", 0.0, 60.0)]
    vm, _ = build_record_state(rec2, ses2)
    assert any(m["channel"] == "B'3" for m in vm.masks_raw)


def test_two_records_of_a_patient_on_one_timeline(tmp_path):
    r1, s1 = make(tmp_path, "R1", "2026-01-01T10:00:00", 60.0, seed=1)
    r2, s2 = make(tmp_path, "R2", "2026-01-01T10:05:00", 40.0, seed=2)
    s1.run()
    st = build_timeline_state([(r2, s2), (r1, s1)], cache_dir=tmp_path / "cache")  # given out of order: the timeline orders them by start
    vm, tl = st["vm"], st["timeline"]
    assert [s.id for s in tl.segments] == ["R1", "R2"] and st["records"] == ["R1", "R2"] and vm.names == NAMES and st["skipped"] == []
    assert [k for k, _ in st["steps"]] == ["S0", "S1"]  # only R1 has a result: R2 takes part with its raw signal
    s1src = vm.sources["S1"]
    w = s1src.window(0.0, 1.0)
    assert w.shape[1] == 500 and np.isfinite(w).all()
    gap = s1src.window(tl.segments[0].end - 0.5, tl.segments[0].end + 0.5)
    assert np.isfinite(gap[:, :250]).all()  # the end of R1
    in_r2 = s1src.window(tl.segments[1].offset + 1.0, tl.segments[1].offset + 2.0)
    assert np.isnan(in_r2).all()  # R2 has no S1
    raw = vm.sources["S0"].window(tl.segments[1].offset + 1.0, tl.segments[1].offset + 2.0)
    assert np.isfinite(raw).all()
    pk = vm.render(500, 380)
    assert len(pk.panes) == 2


def test_the_stage_labels(tmp_path):
    rec, ses = make(tmp_path, "R1")
    ses.set_params(pr.ProcessParams(hfo_enabled=True, hfo_preset="fast_ripple"))
    res = ses.run()
    lab = stage_labels(res)
    assert lab["S0"].startswith("原始") and lab["S1"].startswith("主频带 0.5–120 Hz · 双极") and lab["S2"].startswith("HFO 250–490 Hz")
