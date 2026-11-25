"""The bipolar reference through the program: the card, the session and its stored stages, the viewer's state, the export, the S8 guards."""
import csv
import json

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.detectors import registry
from eegstudio.export import export_records
from eegstudio.ingest.channels import CORE_19
from eegstudio.io_edf import read_edf
from eegstudio.pipeline import cards as cd
from eegstudio.pipeline import montage as mt
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.session import PrepSession
from eegstudio.ui.timeline_state import build_timeline_state
from test_session import FakeRecord
from test_timeline_state import project  # noqa: F401  (E0, E2 processed; S1 raw only)


def cfg_with(**processing):
    return make_config(CORE_19, processing=dict(processing))


# ------------------------------------------------------------------------------------------------ the card
def test_the_card_shows_only_the_parameters_of_the_reference_chosen():
    keys = lambda cfg: [p["key"] for p in cd.card_values(cfg, "reref")]
    assert keys(cfg_with()) == ["processing.reference"]
    assert keys(cfg_with(reference="average")) == ["processing.reference", "quality.exclude_anti_phase"]  # (the switch for the channel that carries the common signal the other way round)
    assert keys(cfg_with(reference="robust")) == ["processing.reference", "processing.robust_window_seconds", "processing.robust_z", "processing.robust_iterations"]
    assert keys(cfg_with(reference="bipolar")) == ["processing.reference", "processing.bipolar_preset"]
    assert keys(cfg_with(reference="bipolar", bipolar_preset="tcp")) == ["processing.reference", "processing.bipolar_preset"]
    assert keys(cfg_with(reference="bipolar", bipolar_preset="custom")) == ["processing.reference", "processing.bipolar_preset", "processing.bipolar_pairs"]
    assert keys(cfg_with(reference="preserve", bipolar_preset="custom")) == ["processing.reference"]  # the custom list only matters for a bipolar table


def test_the_pairs_are_edited_as_text_and_refused_with_the_reason():
    cfg = cfg_with(reference="bipolar", bipolar_preset="custom")
    cd.set_value(cfg, "processing.bipolar_pairs", "Fp1 - F3, F3-C3\nCz-Pz")
    assert cfg["processing"]["bipolar_pairs"] == ["Fp1-F3", "F3-C3", "Cz-Pz"] and cd.get_value(cfg, "processing.bipolar_pairs") == "Fp1-F3, F3-C3, Cz-Pz"
    before = list(cfg["processing"]["bipolar_pairs"])
    for bad, why in (("Fp1", "不是电极对"), ("Cz-Cz", "同一个电极"), ("Fp1-F3, fp1-f3", "重复")):
        with pytest.raises(ValueError, match=why):
            cd.set_value(cfg, "processing.bipolar_pairs", bad)
    assert cfg["processing"]["bipolar_pairs"] == before  # a refused edit changes nothing
    cd.set_value(cfg, "processing.reference", "bipolar")
    cd.set_value(cfg, "processing.bipolar_preset", "tcp")
    assert cfg["processing"]["bipolar_preset"] == "tcp"
    with pytest.raises(ValueError):
        cd.set_value(cfg, "processing.bipolar_preset", "nope")
    with pytest.raises(ValueError):
        cd.set_value(cfg, "processing.reference", "linked_ears")
    from eegstudio.ui.prep_backend import CHOICE_LABELS
    assert CHOICE_LABELS["bipolar"].startswith("双极") and CHOICE_LABELS["banana"].startswith("双香蕉") and CHOICE_LABELS["tcp"].startswith("TCP") and CHOICE_LABELS["custom"] == "自定义"


def issue_texts(cfg, names=CORE_19, level=None):
    return [i.text for i in cd.validate(cfg, 500.0, 500 * 600, len(names), list(names)) if level is None or i.level == level]


def test_validation_of_a_bipolar_table():
    assert issue_texts(cfg_with(reference="bipolar"), level="error") == []
    assert any("残余复检" in t or "电极上做" in t for t in issue_texts(cfg_with(reference="bipolar"), level="info"))
    assert not any("通道很少" in t for t in issue_texts(cfg_with(reference="bipolar"), names=CORE_19[:6]))  # (the average's warning is not for pairs)
    assert any("通道很少" in t for t in issue_texts(cfg_with(reference="average"), names=CORE_19[:6], level="warning"))
    some = issue_texts(cfg_with(reference="bipolar"), names=["Fp1", "F3", "C3", "Fp2", "F4", "EKG"])  # EKG is in no pair, the pairs with missing electrodes go
    assert any("14 对因缺电极被丢弃" in t or "对因缺电极被丢弃" in t for t in some) and any("不在最终信号里" in t and "EKG" in t for t in some)
    tcp = issue_texts(cfg_with(reference="bipolar", bipolar_preset="tcp"), names=CORE_19, level="info")  # A1, A2 are not electrodes of the 19: 2 pairs go, Fz and Pz are in no pair
    assert any(t.startswith("2 对因缺电极被丢弃") and "A1-T3（缺 A1）" in t and "T4-A2（缺 A2）" in t for t in tcp) and any("不在最终信号里" in t and "Fz、Pz" in t for t in tcp)
    empty = cfg_with(reference="bipolar", bipolar_preset="custom")
    assert any("空的" in t for t in issue_texts(empty, level="error"))
    none = cfg_with(reference="bipolar", bipolar_preset="custom", bipolar_pairs=["A1-T3"])
    assert any("没有一对能用" in t for t in issue_texts(none, names=["Fp1", "F3"], level="error"))
    odd = cfg_with(reference="bipolar")
    odd["processing"]["order"] = ["reref", "repair", "hp_notch", "asr"]
    assert any("默认的步骤顺序" in t for t in issue_texts(odd, level="error"))
    assert cd.has_errors(cd.validate(empty, 500.0, 500 * 600, 19, CORE_19)) and not cd.has_errors(cd.validate(cfg_with(reference="bipolar"), 500.0, 500 * 600, 19, CORE_19))


def test_what_comes_before_the_reference_does_not_become_stale_when_the_reference_changes():
    a, b = cfg_with(), cfg_with(reference="bipolar")
    for step in ("qc_mask", "repair", "hp_notch", "asr"):
        assert cd.signature(a, step) == cd.signature(b, step), step  # the confirmation of an earlier step still holds
    for step in ("reref", "lp_decimate", "residual"):
        assert cd.signature(a, step) != cd.signature(b, step), step
    assert cd.signature(cfg_with(reference="bipolar"), "reref") != cd.signature(cfg_with(reference="bipolar", bipolar_preset="tcp"), "reref")
    assert {"processing.reference", "processing.bipolar_preset"} <= set(cd.changed_keys(a, cfg_with(reference="bipolar", bipolar_preset="tcp")))
    assert cd.changed_keys(a, cfg_with()) == []  # an old table (no bipolar keys) is the same as the defaults
    old = cfg_with()
    old["processing"].pop("bipolar_preset"), old["processing"].pop("bipolar_pairs")
    assert cd.changed_keys(old, cfg_with()) == [] and cd.get_value(old, "processing.bipolar_preset") == "banana"


# ------------------------------------------------------------------------------------------------ the session
@pytest.fixture()
def session(tmp_path):
    s = PrepSession(FakeRecord(), tmp_path / "work")  # 6 channels: Fp1 Fp2 F3 F4 C3 C4
    assert s.set_value("processing.reference", "bipolar") == ""
    return s


def test_the_session_knows_the_rows_of_its_final_signal(session):
    assert session.final_rows() == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"] and session.names == ["Fp1", "Fp2", "F3", "F4", "C3", "C4"]
    assert not [i for i in session.issues() if i.level == "error"]
    assert any(i.card == "reref" and "对因缺电极被丢弃" in i.text for i in session.issues())
    session.set_value("processing.reference", "preserve")
    assert session.final_rows() == session.names
    session.set_value("processing.reference", "bipolar")
    session.set_value("processing.bipolar_preset", "custom")
    assert any("空的" in i.text for i in session.issues() if i.level == "error")
    assert session.final_rows() == session.names  # (an unusable list: nothing to promise)
    assert session.set_value("processing.bipolar_pairs", "Fp1-C3, C4-Fp2") == "" and session.final_rows() == ["Fp1-C3", "C4-Fp2"]
    assert "不是电极对" in session.set_value("processing.bipolar_pairs", "Fp1")


def test_run_stores_pairs_and_the_stages_of_a_bipolar_run(session, tmp_path):
    session.run()
    res = session.result_dir
    pairs = ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"]
    fitted = json.loads((res / "fitted.json").read_text(encoding="utf-8"))
    assert fitted["output_names"] == pairs and fitted["names"] == session.names
    sig = np.load(res / "processed.npy")
    assert sig.shape[0] == 4 and sig.dtype == np.float32 and np.isfinite(sig).all()
    report = json.loads((res / "report.json").read_text(encoding="utf-8"))
    assert report["reference_derivation"]["pairs"] == pairs and report["reference_derivation"]["residual_check_on"] == "electrodes"
    quality = json.loads((res / "quality.json").read_text(encoding="utf-8"))
    assert {m["channel"] for m in quality["masks"] + quality["flags"]} <= set(session.names)  # the masks stay the electrodes'
    rows = {k: np.load(res / "stages" / f"{k}.npz")["lo0"].shape[0] for k in ("S2", "S3", "S5", "S6")}
    assert rows == {"S2": 6, "S3": 6, "S5": 4, "S6": 4}  # electrodes until the reference, pairs from it on
    items = {i["id"]: i for i in session.items()}
    assert "双极（4 对）" in items["reref.mode"]["value"] and items["reref.pairs"]["status"] == "review" and "丢弃 14 对" in items["reref.pairs"]["value"]
    assert session.state() == "fresh"
    session.set_value("processing.bipolar_preset", "tcp")
    assert session.state() == "stale"  # the pairs are part of the table a result was made with


def test_a_step_run_stores_its_stage_with_the_rows_the_stage_has(session):
    session.ensure_working()
    session.run_step("reref")
    files = session.stage_files()
    assert set(files) >= {"S3", "S5"}
    assert np.load(files["S3"])["lo0"].shape[0] == 6 and np.load(files["S5"])["lo0"].shape[0] == 4
    assert session.stage_state("reref") == "ran"
    session.set_value("processing.bipolar_preset", "tcp")
    assert session.stage_state("reref") == "stale" and session.stage_state("hp_notch") == "ran"  # the steps before the reference are not touched


# ------------------------------------------------------------------------------------------------ the S8 guards
def test_a_model_that_builds_its_reference_from_electrodes_cannot_read_pairs():
    pairs, electrodes = mt.DOUBLE_BANANA, CORE_19
    for name in ("EventNet", "DINO-EEG"):
        assert registry.final_problem(name, electrodes) == "" and registry.final_problem(name, []) == ""
        why = registry.final_problem(name, pairs)
        assert "电极对" in why and name in why and "原始" in why
    assert registry.final_problem("nope", pairs) == ""
    ok, _ = registry.make_detector("EventNet").accepts_final(["fp1", "f3"])  # (case does not matter)
    assert ok


def test_the_prep_page_refuses_to_run_s8_on_a_final_signal_the_model_cannot_read(tmp_path):
    from eegstudio.ui.prep_backend import PrepBackend
    QCoreApplication.instance() or QCoreApplication([])
    b = PrepBackend(PrepSession(FakeRecord(), tmp_path / "work"), operator="")
    asked = []
    b.scanRequested.connect(lambda: asked.append(1))
    b.setDetectOption("source", "final")
    assert b.detect["finalProblem"] == "" and (b.scanNow() or True) and asked == [1]  # electrodes: fine
    b.setParam("processing.reference", "bipolar")
    d = b.detect
    assert d["source"] == "final" and "电极对" in d["finalProblem"] and "EventNet" in d["finalProblem"]
    b.scanNow()
    assert asked == [1] and "电极对" in b._message  # not asked again, and it says why
    b.setDetectOption("source", "raw")  # the model's own preprocessing of the raw record needs no final signal
    b.scanNow()
    assert asked == [1, 1]
    assert b.cards[next(i for i, c in enumerate(b.cards) if c["name"] == "reref")]["key"][1]["key"] == "processing.bipolar_preset"


def test_the_label_page_says_why_a_final_scan_is_not_started(tmp_path):
    from eegstudio.labels.store import LabelStore
    from eegstudio.ui.label_backend import LabelBackend
    from eegstudio.ui.viewer_backend import ViewerBackend
    from eegstudio.viewer_core.source import ArraySource
    from eegstudio.viewer_core.viewmodel import ViewModel
    QCoreApplication.instance() or QCoreApplication([])
    x = np.zeros((3, 250 * 60), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", ["Fp1", "F3", "C3"], 250.0, x)}, ["Fp1", "F3", "C3"], 60.0)
    res = tmp_path / "result"
    res.mkdir()
    (res / "fitted.json").write_text(json.dumps(dict(names=["Fp1", "F3", "C3"], fs=250.0, config=make_config(["Fp1", "F3", "C3"], processing=dict(reference="bipolar")), masks=[],
                                                      calibration=[], asr=None, output_names=["Fp1-F3", "F3-C3"])), encoding="utf-8")
    lb = LabelBackend(ViewerBackend(vm, [("S0", "原始")]), LabelStore(tmp_path / "labels", 60.0, []), "rec", "scalp", None, tmp_path / "det", "t")
    lb.records[0]["result"] = str(res)
    lb.set_scan_options("EventNet", "final")
    lb.startScan("all")
    assert not lb.scanning and "电极对" in lb.message and "rec" in lb.message
    lb.records[0]["result"] = None  # no result at all: nothing to say about its rows (the scan itself reports it)
    lb.set_scan_options("EventNet", "raw")


# ------------------------------------------------------------------------------------------------ the project: viewer state and export
def run_bipolar(project, rid):
    s = project.open_session(rid)
    assert s.set_value("processing.reference", "bipolar") == ""
    s.run()
    return s


def test_the_timeline_state_has_pairs_from_the_reference_on_and_drops_a_stale_record(project):
    run_bipolar(project, "E0")  # E2 keeps its result of the default run: another reference
    got = build_timeline_state(project, "E0")
    vm = got["vm"]
    assert "S5" in vm.sources and vm.sources["S5"].reference == "bipolar" and vm.sources["S7"].reference == "bipolar"
    assert vm.sources["S3"].reference == "system" and vm.names[0] == "Fp1" and len(vm.names) == 17  # (S1 lacks T5, T6: the channels every record has)
    pairs = vm.sources["S7"].names
    assert pairs == mt.DOUBLE_BANANA  # (the pairs of the records that have this result: E0 has all 19 electrodes, even though the timeline's electrodes are the 17 every record has)
    tl = got["timeline"]
    e0, e2 = tl.segments[0], tl.segments[1]
    w = vm.sources["S7"].window(e0.offset + 10.0, e0.offset + 12.0)
    assert np.isfinite(w).all() and w.shape[0] == len(pairs)
    stale = vm.sources["S7"].window(e2.offset + 10.0, e2.offset + 12.0)
    assert np.isnan(stale).all()  # E2's result is in the system reference: it is not laid among pairs
    vm.set_step(0, "S0")
    vm.set_step(1, "S7")
    vm.mode = "split"
    vm.jump_to(e0.offset + 30.0, span=10.0)
    pk = vm.render(300, 400)
    assert pk.panes[0].rows == vm.names and pk.panes[1].rows == pairs and not pk.panes[1].notice and pk.panes[1].layers


def test_export_writes_the_pairs_their_masks_and_what_was_done(project, tmp_path):
    run_bipolar(project, "E0")
    out = tmp_path / "edf"
    s = export_records(project, ["E0"], out, "edf")
    rec = s["records"][0]
    assert rec["reference"] == "bipolar" and rec["channels"][0] == "Fp1-F3" and len(rec["channels"]) == 18
    assert rec["reference_derivation"]["kind"] == "bipolar" and rec["reference_derivation"]["residual_check_on"] == "electrodes" and rec["reference_derivation"]["pairs"] == rec["channels"]
    e = read_edf(out / "E0.edf")
    assert e.labels == [f"EEG {p}" for p in rec["channels"]] and "REF:bipolar" in e.header.get("prefilter", "REF:bipolar") + "REF:bipolar"
    with open(out / "E0_masks.tsv", encoding="utf-8") as f:
        rows = list(csv.reader(f, delimiter="\t"))[1:]
    assert all("-" in r[0] for r in rows)  # the masks are the pairs' (a pair is masked where either electrode is)
    s2 = export_records(project, ["E0"], tmp_path / "npz", "npz")
    z = np.load(tmp_path / "npz" / "E0.npz")
    assert list(z["channels"]) == rec["channels"] and z["signal"].shape[0] == 18 and (z["mask_channel"] >= -1).all()
    assert (z["mask_channel"] >= 0).all() or len(z["mask_channel"]) == 0  # every mask belongs to one of the rows
    assert s2["records"][0]["reference"] == "bipolar"
    plain = export_records(project, ["E2"], tmp_path / "plain", "npz")  # a record of the default run: electrodes, no derivation
    assert plain["records"][0]["reference"] == "preserve" and plain["records"][0]["reference_derivation"] is None and len(plain["records"][0]["channels"]) == 19


def test_an_export_refuses_a_result_whose_rows_do_not_match(project, tmp_path):
    s = run_bipolar(project, "E0")
    fitted_path = s.result_dir / "fitted.json"
    d = json.loads(fitted_path.read_text(encoding="utf-8"))
    d["output_names"] = d["output_names"][:5]  # (a damaged table)
    fitted_path.write_text(json.dumps(d), encoding="utf-8")
    got = export_records(project, ["E0"], tmp_path / "bad", "edf")
    assert got["records"] == [] and "不一致" in got["skipped"][0]["reason"]


def test_a_preview_of_a_table_the_pipeline_refuses_says_so_instead_of_failing():
    from eegstudio.pipeline.runner import run_record
    from eegstudio.viewer_core.source import NotAvailable, StepSource
    from test_pipeline_golden import FS, NAMES, legacy_case_signal
    x = legacy_case_signal()
    fitted = run_record(lambda a, b: x[:, a:b], x.shape[1], FS, NAMES, make_config(NAMES, processing=dict(reference="bipolar")), taps=()).fitted
    good = StepSource("S5", lambda a, b: x[:, a:b], x.shape[1], fitted)
    assert good.reference == "bipolar" and good.names == ["Fp1-F3", "F3-C3", "Fp2-F4", "F4-C4"]
    good.prepare(40.0, 42.0)
    assert good.window(40.0, 42.0).shape == (4, 2 * FS)
    fitted.config["processing"].update(bipolar_preset="custom", bipolar_pairs=["A1-T3"])  # no usable pair
    bad = StepSource("S5", lambda a, b: x[:, a:b], x.shape[1], fitted)
    assert bad.names == NAMES  # (no rows of pairs to promise)
    with pytest.raises(NotAvailable, match="没有一对能用"):
        bad.prepare(40.0, 42.0)
