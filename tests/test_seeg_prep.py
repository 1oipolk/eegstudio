"""The sEEG branch's preprocessing over one patient's timeline (``seeg/prep.py``): one table for all records (written through to each), the aids and the assessment
of the timeline, the contacts removed when the person confirms step ③ (with per-record exceptions), the step confirmations, the whole run."""
import json

import numpy as np
import pytest

from eegstudio.seeg import config as sc
from eegstudio.seeg.prep import SeegGroupSession, patient_folder
from eegstudio.seeg.process import ProcessParams
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from seegfile import contact_names, write_seeg_record
from test_seeg_assess import FS, signal

NAMES = contact_names()


@pytest.fixture()
def work(tmp_path):
    w = tmp_path / "work"
    for rid, seed, start, kw in (("P1", 1, "2026-01-01T10:00:00", dict(bad_all="A'3", rail=("B'2", 40.0, 8.0))), ("P2", 2, "2026-01-01T11:00:00", dict(bad_all="A'3"))):
        write_seeg_record(w / "records_seeg", rid, fs=FS, seconds=120, signal_uv=signal(seed, **kw)[:, :int(120 * FS)], names=NAMES, start_local=start, seed=seed)
    write_seeg_record(w / "records_seeg", "Q1", fs=FS, seconds=60, names=NAMES, seed=3)  # (another patient key below)
    meta = json.loads((w / "records_seeg" / "Q1" / "meta.json").read_text(encoding="utf-8"))
    meta["patient_key"] = "p2"
    (w / "records_seeg" / "Q1" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return w


def group(w, **kw):
    return SeegGroupSession(w, w / "records_seeg", "p1", "tester", jobs=1, **kw)


def test_one_table_for_the_patient_written_through_to_every_record(work):
    g = group(work)
    assert g.ids == ["P1", "P2"] and g.cfg == sc.defaults() and (patient_folder(work, "p1") / "config.json").exists()
    assert "2 个记录" in g.info() and g.channel_names() == NAMES
    assert g.set_value("filter.lowpass_hz", 100) == ""
    for rid in g.ids:
        p = ProcessParams.from_json(json.loads((work / "seeg" / rid / "params.json").read_text(encoding="utf-8")))
        assert p.lowpass_hz == 100.0 and p.bad_handling == "exclude"
    assert g.set_value("filter.highpass_hz", 50) != ""  # refused, the table unchanged
    assert g.cfg["filter"]["highpass_hz"] == 0.5
    again = group(work)
    assert again.cfg["filter"]["lowpass_hz"] == 100.0  # (kept)


def test_an_older_records_parameters_become_the_patients_table(work):
    s = SeegSession(SeegRecord(work / "records_seeg" / "P1"), work / "seeg" / "P1")
    s.set_params(ProcessParams(main_filter="fir", lowpass_hz=100.0))
    g = group(work)
    assert g.cfg["filter"]["main_filter"] == "fir" and g.cfg["stretch"]["handling"] == "keep"  # (as it was processed: the old default kept)


def test_records_left_out_of_the_seeg_branch_are_not_on_the_patients_timeline(work):
    from eegstudio.recordings import Recording
    Recording("P2", work / "P2", None, work / "records_seeg" / "P2").set_use("seeg", False)
    assert group(work).ids == ["P1"]


def test_the_assessment_the_removals_on_confirmation_and_the_exceptions(work):
    g = group(work)
    assert g.work_status()["qc"] == "none" and not g.work_ready() and g.assessment() is None
    with pytest.raises(ValueError):
        g.confirm_step("s_assess", "tester")  # (nothing to confirm yet)
    assert g.ensure_working(allow_qc=False) is False
    assert g.ensure_working() and g.work_ready() and g.work_status() == dict(qc="ok", asr="off", ready=True, qc_done=2, total=2, contacts="unconfirmed")
    a = g.assessment()
    assert a["timeline"]["candidates"] == ["A'3"] and len(a["items"]) == 2
    rows = g.contact_candidates()
    # the suggestion is listed with its share and reasons, but NOT ticked: the person decides (2026-12-04)
    assert [r["name"] for r in rows] == ["A'3"] and not rows[0]["removed"] and rows[0]["candidate"] and rows[0]["share"] > 0.9 and "建议" in rows[0]["text"]
    assert g.suggested() == ["A'3"] and g.proposed_removed() == []
    assert any(i.card == "s_assess" and "还没有确认" in i.text for i in g.issues()) and any("没有替你勾上" in i.text and "A'3" in i.text for i in g.issues())
    assert g.removed_in("P1") == []  # nothing removed before step ① is confirmed
    g.toggle_candidate("A'3")  # ticked by the person
    assert g.contact_candidates()[0]["removed"] and g.proposed_removed() == ["A'3"]
    g.toggle_candidate("H'4")  # any other contact can be ticked too
    assert g.proposed_removed() == ["A'3", "H'4"] and [r["name"] for r in g.contact_candidates()] == ["A'3", "H'4"] and "你加的" in g.contact_candidates()[1]["text"]
    with pytest.raises(ValueError):
        g.toggle_candidate("Z'9")
    g.set_exception("P2", "A'3", "keep")  # P2 keeps A'3
    with pytest.raises(ValueError):
        g.confirm_step("s_assess", " ")
    g.confirm_step("s_assess", "tester")
    assert g.removed_in("P1") == ["A'3", "H'4"] and g.removed_in("P2") == ["H'4"] and g.step_confirmation("s_assess")["by"] == "tester"
    assert SeegSession(SeegRecord(work / "records_seeg" / "P1"), work / "seeg" / "P1").removed == {"A'3", "H'4"}  # written into the record's own decisions
    assert SeegSession(SeegRecord(work / "records_seeg" / "P2"), work / "seeg" / "P2").removed == {"H'4"}
    assert g.work_status()["contacts"] == "confirmed" and not g.contacts_stale()
    g.toggle_candidate("H'4")  # changed after the confirmation: stale until confirmed again
    assert g.contacts_stale() and g.step_confirmation("s_assess") is None and any("重新看一遍" in i.text for i in g.issues())
    g.confirm_step("s_assess", "tester")
    assert g.removed_in("P1") == ["A'3"] and SeegSession(SeegRecord(work / "records_seeg" / "P1"), work / "seeg" / "P1").removed == {"A'3"}
    trail = (patient_folder(work, "p1") / "contacts_trail.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(trail) == 2 and json.loads(trail[-1])["by"] == "tester"


def test_a_confirmation_holds_while_the_step_and_the_ones_before_it_do_not_change(work):
    g = group(work)
    g.ensure_working()
    g.confirm_step("s_stretch", "tester")
    g.confirm_step("s_hp", "tester")
    assert g.step_confirmation("s_stretch") and g.step_confirmation("s_hp")
    g.set_value("filter.lowpass_hz", 100)  # (step ④: after both)
    assert g.step_confirmation("s_stretch") and g.step_confirmation("s_hp")
    g.set_value("stim.handling", "zero")  # (step ②: before ③)
    assert g.step_confirmation("s_stretch") is None and g.step_confirmation("s_hp") is None
    g.confirm_step("s_stretch", "tester")
    g.set_value("stim.margin_after_s", 6.0)  # (step ①'s advanced setting: the assessment changes, so every step after it)
    assert g.step_confirmation("s_stretch") is None


def test_the_whole_run_uses_the_confirmed_removals_and_the_assessed_stretches(work):
    g = group(work)
    g.ensure_working()
    g.toggle_candidate("A'3")
    g.confirm_step("s_assess", "tester")
    assert g.state() == "none" and g.stage_state("s_ref") == "none"
    info = g.run()
    assert info["failed"] == [] and info["done"] == 2 and g.state() == "fresh" and g.counts() == dict(fresh=2, stale=0, none=0, total=2)
    r1 = g.sessions["P1"].result_info()
    assert "A'3" in r1["left_out"] and r1["handling"]["bad"] == "exclude" and r1["handling"]["stretches"] > 0  # B'2's saturation (and the start-up) left out of the reference
    assert g.stage_state("s_ref") == "ran" and g.stage_counts("s_ref") == dict(ran=2, total=2)
    g.set_value("stretch.handling", "zero")
    assert g.state() == "stale"
    main = np.load(g.sessions["P1"].result_dir / "main.npy", mmap_mode="r")
    assert main.shape[0] == len(r1["rows"])
    del main


def test_the_aids_of_several_records_are_computed_in_worker_processes(work):
    g = SeegGroupSession(work, work / "records_seeg", "p1", "tester", jobs=2)
    seen = []
    assert g.ensure_working(progress=lambda f, label: seen.append(label))
    assert g.work_status()["qc_done"] == 2 and any("质量辅助" in s for s in seen) and g.assessment()["timeline"]["candidates"] == ["A'3"]


def test_the_command_line_and_the_exports_see_what_the_step_page_did(work, capsys):
    from eegstudio.cli import main
    from eegstudio.seeg.cli_cmds import open_session
    from eegstudio.seeg.prep import wired_sessions
    g = group(work)
    g.ensure_working()
    g.toggle_candidate("A'3")
    g.confirm_step("s_assess", "tester")
    g.run()
    rd = str(work / "records_seeg")
    s = open_session(str(work / "records_seeg" / "P1"), str(work))
    assert s.result_state() == "fresh" and s.group is not None and "A'3" in s.removed  # (a plain session would see the result as stale: no assessed stretches)
    w = wired_sessions(work, work / "records_seeg", [x.record for x in g.sessions.values()] + [SeegRecord(work / "records_seeg" / "Q1")])
    assert w["P2"].result_state() == "fresh" and w["Q1"].group is not None and w["Q1"].group.patient_key == "p2"
    assert main(["seeg-list", rd, "--work", str(work)]) == 0 and "fresh" in capsys.readouterr().out
    # a removal from the command line on a record of the timeline: the record's own exception, in force at once; step ③ must be confirmed again
    assert main(["seeg-remove", str(work / "records_seeg" / "P2"), "--work", str(work), "--operator", "cli", "--contacts", "H'4"]) == 0
    assert "exception" in capsys.readouterr().out
    g2 = group(work)
    assert g2.removed_in("P2") == ["A'3", "H'4"] and g2.removed_in("P1") == ["A'3"] and g2.cfg["contacts"]["exceptions"]["P2"]["remove"] == ["H'4"]
    assert g2.step_confirmation("s_assess") is None and not g2.contacts_stale()  # (the decision is what the list + exceptions give; the confirmation is for the old table)
    assert main(["seeg-remove", str(work / "records_seeg" / "P2"), "--work", str(work), "--operator", "cli", "--contacts", "H'4", "--restore"]) == 0
    g3 = group(work)
    assert g3.removed_in("P2") == ["A'3"] and "P2" not in g3.cfg["contacts"]["exceptions"]


def test_a_table_of_the_nine_step_page_keeps_what_was_confirmed(work):
    g = group(work)
    g.ensure_working()
    g.toggle_candidate("A'3")
    g.confirm_step("s_assess", "tester")
    cfgp = patient_folder(work, "p1") / "config.json"
    old = json.loads(cfgp.read_text(encoding="utf-8"))
    old["contacts"].pop("remove")
    old["contacts"].update(keep=[], extra=["H'4"])  # (the old form: candidates ticked unless kept, plus those added by hand)
    cfgp.write_text(json.dumps(old), encoding="utf-8")
    again = group(work)
    assert again.proposed_removed() == ["A'3"] and "keep" not in again.cfg["contacts"]  # (what was confirmed; the old keys dropped)
    (patient_folder(work, "p1") / "contacts_decision.json").unlink()
    cfgp.write_text(json.dumps(old), encoding="utf-8")
    assert group(work).proposed_removed() == ["H'4"]  # (nothing confirmed: only the contacts added by hand stay ticked)
