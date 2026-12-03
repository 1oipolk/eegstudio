"""One recording, two branches: the registry (which branches a file has and uses, whether they share a clock), the label set that belongs to the recording (events for the scalp,
for the contacts, or for both), its move from the old sEEG folder, and the exports that show each branch only its own events and put them together without doubling."""
import csv
import json

import numpy as np
import pytest

from eegstudio import recordings as rc
from eegstudio.labels import modality as md
from eegstudio.labels.store import LabelError, LabelStore
from eegstudio.seeg import export as ex
from eegstudio.seeg.labels import make_store as seeg_store
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()
FS = 1000.0


def fake_eeg_record(work, rid, *, fs=FS, samples=60000, start="2026-01-01T10:00:00", rtype="seeg_with_scalp", patient="p1"):
    d = work / "records" / rid
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(dict(kind="eegstudio_scalp_v1", id=rid, fs=fs, samples=samples, start_local=start, record_type=rtype, patient_key=patient, channels=[])), encoding="utf-8")
    (d / "done.json").write_text('{"done": true}', encoding="utf-8")


def make_work(tmp_path, seeg_fs=FS, seeg_start="2026-01-01T10:00:00"):
    work = tmp_path / "work"
    rng = np.random.default_rng(1)
    sig = 30 * rng.standard_normal((len(NAMES), int(seeg_fs * 60)))
    write_seeg_record(work / "records_seeg", "R1", fs=seeg_fs, seconds=60, signal_uv=sig, names=NAMES, start_local=seeg_start,
                      log=[dict(text="Seizure onset", time_seconds=20.0)])
    fake_eeg_record(work, "R1")
    fake_eeg_record(work, "E1", rtype="eeg_only", start="2026-01-01T09:00:00")  # a record before the implant: scalp only
    return work


# ------------------------------------------------------------------------------------------------------------ the registry
def test_recordings_have_the_branches_that_took_them_and_a_clock_that_is_checked(tmp_path):
    work = make_work(tmp_path)
    recs = {r.id: r for r in rc.list_recordings(work)}
    assert list(recs) == ["E1", "R1"] and [r.id for r in rc.list_recordings(work)] == ["E1", "R1"]  # by patient, then time
    e, r = recs["E1"], recs["R1"]
    assert (e.has_scalp, e.has_contacts) == (True, False) and (r.has_scalp, r.has_contacts) == (True, True)
    assert r.alignment()["aligned"] and r.alignment()["fs"] == FS and r.pairable and r.pair_reason() == "" and r.branches == ["eeg", "seeg"]
    assert not e.pairable and "植入前" in e.pair_reason() and e.branches == ["eeg"]
    s = r.summary()
    assert s["pairable"] and s["eeg"] and s["seeg"] and s["useEeg"] and s["useSeeg"]


def test_a_missing_branch_says_whether_the_file_lacks_the_leads_or_the_import_left_them_out(tmp_path):
    work = make_work(tmp_path)
    fake_eeg_record(work, "S2", start="2026-01-01T12:00:00")  # a file with scalp leads AND contacts whose contacts were not given to the sEEG branch
    write_seeg_record(work / "records_seeg", "O1", fs=FS, seconds=5, names=NAMES, start_local="2026-01-01T13:00:00")  # contacts only (seegfile writes seeg_only)
    recs = {r.id: r for r in rc.list_recordings(work)}
    s2, e1, o1 = recs["S2"], recs["E1"], recs["O1"]
    assert "有 sEEG 触点" in s2.missing_reason("seeg") and "导入" in s2.missing_reason("seeg") and s2.pair_reason() == s2.missing_reason("seeg")
    assert "植入前" in e1.missing_reason("seeg") and "19" in o1.missing_reason("eeg") and "导入时" not in o1.missing_reason("eeg")


def test_the_same_clock_is_a_fact_that_can_fail(tmp_path):
    work = make_work(tmp_path, seeg_start="2026-01-01T10:00:07")
    r = rc.get_recording(work, "R1")
    al = r.alignment()
    assert not al["aligned"] and any("开始时间" in x for x in al["reasons"]) and not r.pairable and "开始时间" in r.pair_reason()
    work2 = tmp_path / "w2"
    write_seeg_record(work2 / "records_seeg", "R1", fs=2000.0, seconds=30, names=NAMES)
    fake_eeg_record(work2, "R1", fs=500.0, samples=15000)
    r2 = rc.get_recording(work2, "R1")
    assert not r2.pairable and any("采样率" in x for x in r2.alignment()["reasons"])


def test_a_recording_can_go_one_branch_only_and_then_nothing_that_needs_both_is_offered(tmp_path):
    work = make_work(tmp_path)
    r = rc.get_recording(work, "R1")
    r.set_use("seeg", False)
    assert r.branches == ["eeg"] and not r.pairable and "sEEG 没开" in r.pair_reason()
    r.set_use("eeg", False)  # both may be off: the recording is in no branch (it stays listed)
    assert r.branches == [] and r.off and "两条支线都没开" in r.pair_reason() and r.summary()["off"]
    r.set_use("eeg", True)
    again = rc.get_recording(work, "R1")  # the choice is kept
    assert again.use == dict(eeg=True, seeg=False) and not again.pairable and not again.off
    again.set_use("seeg", True)
    assert rc.get_recording(work, "R1").pairable
    with pytest.raises(ValueError):
        again.set_use("nonsense", True)
    with pytest.raises(KeyError):
        rc.get_recording(work, "nope")


# ------------------------------------------------------------------------------------------------------------ events: eeg / seeg / both
def test_modality_names_and_what_belongs_to_a_branch():
    assert md.norm("") == "eeg" and md.norm(None) == "eeg" and md.norm("scalp") == "eeg" and md.norm("SEEG") == "seeg" and md.norm("both") == "both"
    assert md.applies("", "eeg") and not md.applies("", "seeg") and md.applies("both", "seeg") and md.applies("seeg", "") and not md.applies("seeg", "eeg")


@pytest.fixture()
def store(tmp_path):
    s = LabelStore(tmp_path / "labels", 60.0, [dict(text="Seizure onset", time_seconds=20.0)], grid=0.001)
    s.operator = "tester"
    return s


def make_final(s, start, end, modality):
    s.modality = modality
    fid = s.add_manual(start, end, "x")
    return next(f["id"] for f in s.finals() if f["start"] == start)


def test_events_for_the_scalp_the_contacts_or_both_and_the_change_is_undoable(store):
    a = make_final(store, 10.0, 15.0, "")  # (the old empty value: the scalp)
    b = make_final(store, 30.0, 35.0, "seeg")
    c = make_final(store, 40.0, 45.0, "both")
    assert [f["start"] for f in store.finals("eeg")] == [10.0, 40.0] and [f["start"] for f in store.finals("seeg")] == [30.0, 40.0] and len(store.finals()) == 3
    store.set_event_modality(a, "both")  # an onset that holds for the contacts too
    assert [f["start"] for f in store.finals("seeg")] == [10.0, 30.0, 40.0]
    store.undo()
    assert [f["start"] for f in store.finals("seeg")] == [30.0, 40.0]
    store.redo()
    assert md.norm(store.state["finals"][a]["modality"]) == "both"
    store.set_event_modality(b, "seeg")  # no change: nothing to undo or record
    n = store.seq
    store.set_event_modality(b, "seeg")
    assert store.seq == n
    with pytest.raises(LabelError):
        store.set_event_modality(b, "nonsense")
    with pytest.raises(LabelError):
        store.set_event_modality("nope", "both")
    reopened = LabelStore(store.dir, 60.0, [dict(text="Seizure onset", time_seconds=20.0)], grid=0.001)  # the audit trail and the state survive
    assert md.norm(reopened.state["finals"][a]["modality"]) == "both" and any(e["action"] == "set_modality" for e in map(json.loads, (store.dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()))


# ------------------------------------------------------------------------------------------------------------ one label set for the recording
def make_session(tmp_path, work=None):
    work = work or make_work(tmp_path)
    rec = SeegRecord(work / "records_seeg" / "R1")
    return work, rec, SeegSession(rec, work / "seeg" / "R1", operator="tester")


def test_the_seeg_window_uses_the_recordings_label_set(tmp_path):
    work, rec, ses = make_session(tmp_path)
    assert ses.labels_dir == work / "R1" / "labels"  # where the EEG branch keeps its own
    s = seeg_store(rec, ses.labels_dir)
    s.operator = "tester"
    s.add_manual(5.0, 9.0, "from the sEEG side")
    eeg_side = LabelStore(work / "R1" / "labels", 60.0, grid=0.001)  # what the EEG window opens
    assert [f["start"] for f in eeg_side.finals()] == [5.0] and md.norm(eeg_side.finals()[0]["modality"]) == "seeg" and eeg_side.finals("eeg") == []


def test_labels_an_earlier_version_wrote_into_the_seeg_folder_are_moved_once(tmp_path):
    work, rec, ses = make_session(tmp_path)
    old = LabelStore(ses.dir / "labels", 60.0, grid=0.001, modality="seeg")
    old.operator = "tester"
    old.add_manual(12.0, 18.0, "old")
    assert (ses.dir / "labels" / "labels.json").exists()
    moved = ses.labels_dir
    assert (moved / "labels.json").exists() and (moved / "audit.jsonl").exists() and not (ses.dir / "labels").exists() and (ses.dir / "labels.migrated").exists()
    assert [f["start"] for f in LabelStore(moved, 60.0, grid=0.001).finals()] == [12.0]
    assert ses.labels_dir == moved  # asked again: nothing to do
    # both sides have labels: the shared set wins and nothing is merged behind the person's back
    work2, rec2, ses2 = make_session(tmp_path / "second")
    shared = LabelStore(work2 / "R1" / "labels", 60.0, grid=0.001)
    shared.operator = "tester"
    shared.add_manual(1.0, 2.0, "shared")
    old2 = LabelStore(ses2.dir / "labels", 60.0, grid=0.001, modality="seeg")
    old2.operator = "tester"
    old2.add_manual(3.0, 4.0, "old")
    assert ses2.labels_dir == work2 / "R1" / "labels" and (ses2.dir / "labels_not_merged.txt").exists() and (ses2.dir / "labels" / "labels.json").exists()
    assert [f["start"] for f in LabelStore(work2 / "R1" / "labels", 60.0, grid=0.001).finals()] == [1.0]


# ------------------------------------------------------------------------------------------------------------ exports
def processed_export(tmp_path, out_name="out"):
    work, rec, ses = make_session(tmp_path)
    from eegstudio.seeg import montage as mt
    from eegstudio.seeg import process as pr
    ses.set_params(pr.ProcessParams(montage=mt.MontageSpec("monopolar"), out_fs=250.0, lowpass_hz=100.0))
    ses.run()
    s = seeg_store(rec, ses.labels_dir)  # the recording's label set: events of all three kinds
    s.operator = "tester"
    for start, end, m in ((10.0, 14.0, "eeg"), (25.0, 29.0, "seeg"), (40.0, 44.0, "both")):
        s.modality = m
        s.add_manual(start, end, m)
    summary = ex.export_records([(rec, ses)], tmp_path / out_name, "edf")
    return work, rec, ses, summary


def test_the_seeg_export_has_only_the_events_about_the_contacts_or_both(tmp_path):
    work, rec, ses, summary = processed_export(tmp_path)
    rows = list(csv.DictReader(open(tmp_path / "out" / "labels.csv", encoding="utf-8-sig")))
    fin = sorted((float(r["start_s"]), r["modality"]) for r in rows if r["source"] == "final")
    assert fin == [(25.0, "seeg"), (40.0, "both")]  # the scalp event is not in the sEEG export
    assert summary["records"][0]["final_segments"] == 2
    from eegstudio.io_edf import read_edf
    texts = [(a[0], a[2]) for a in read_edf(tmp_path / "out" / "R1.edf").annotations if a[2].startswith("SEIZURE")]
    assert sorted(t for t, _ in texts) == [25.0, 40.0]


def test_combined_labels_have_each_event_once_and_both_where_both_files_have_it(tmp_path):
    work, rec, ses, summary = processed_export(tmp_path)
    eeg = tmp_path / "eegx"
    eeg.mkdir()
    (eeg / "export.json").write_text(json.dumps(dict(format="eegstudio_export_v1", records=[dict(id="R1")])), encoding="utf-8")
    cols = ["record", "source", "kind", "start_clock", "end_clock", "start_s", "end_s", "text", "score", "modality", "contacts"]
    with open(eeg / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:  # what the EEG branch exports of the same set: the scalp event, the 'both' event, the doctor's mark
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerow(dict(record="R1", source="final", kind="span", start_s="10.0", end_s="14.0", text="eeg", modality="eeg"))
        w.writerow(dict(record="R1", source="final", kind="span", start_s="40.0", end_s="44.0", text="both", modality="both"))
        w.writerow(dict(record="R1", source="doctor", kind="start", start_s="20.0", end_s="", text="Seizure onset"))
    s = ex.export_combined(tmp_path / "comb", eeg_summary_dir=eeg, seeg_summary_dir=tmp_path / "out")
    rows = list(csv.DictReader(open(tmp_path / "comb" / "labels.csv", encoding="utf-8-sig")))
    by = sorted((r["source"], float(r["start_s"]), r["modality"]) for r in rows)
    assert by == [("doctor", 20.0, "both"), ("final", 10.0, "eeg"), ("final", 25.0, "seeg"), ("final", 40.0, "both")], by  # the doctor's mark and the 'both' event once each
    assert s["branches"] == ["eeg", "seeg"]
    one = ex.merge_label_rows([dict(record="R", source="doctor", kind="start", start_s=1.0, end_s=None, text="x", contacts="", modality="eeg"),
                               dict(record="R", source="doctor", kind="start", start_s=1.0, end_s=None, text="x", contacts="", modality="eeg")])
    assert len(one) == 1 and one[0]["modality"] == "eeg"  # (the same event twice from the SAME branch: still one, and not 'both')
