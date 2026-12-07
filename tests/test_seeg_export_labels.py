"""sEEG branch, M4 + M5: labels with modality and contacts, stimulation marks, export (EDF+ / NPZ), combined export."""
import csv
import json

import numpy as np
import pytest

from eegstudio.io_edf import read_edf
from eegstudio.labels.store import LabelStore
from eegstudio.seeg import export as ex
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.labels import make_store
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()
FS = 1000.0
STIM = [dict(start=10.0, end=15.0, contacts=["A'1", "A'2"], ma=1.0, text="Stim Start A'1-A'2 1.0 mA", reset_on=None),
        dict(start=None, end=30.0, contacts=["B'1", "B'2"], ma=2.0, text="Stim Stop B'1-B'2 2.0 mA", reset_on=None)]
LOG = [dict(text="REC START", time_seconds=0.0), dict(text="Sezure--on", time_seconds=20.0)]


def make(tmp_path, rid="R1", seconds=40.0, seed=1, **kw):
    rng = np.random.default_rng(seed)
    n = int(FS * seconds)
    sig = 40 * rng.standard_normal((len(NAMES), n)) + 25 * np.sin(2 * np.pi * 9 * np.arange(n) / FS)
    rec = SeegRecord(write_seeg_record(tmp_path / "rec", rid, fs=FS, seconds=seconds, signal_uv=sig, names=NAMES, stim=STIM, log=LOG, seed=seed, **kw))
    return rec, SeegSession(rec, tmp_path / "work" / rid, operator="tester")


# ----------------------------------------------------------------------------------------------------------------- labels (M5)
def test_events_carry_their_modality_and_may_name_contacts(tmp_path):
    rec, ses = make(tmp_path)
    store = make_store(rec, tmp_path / "lab")
    store.operator = "tester"
    assert store.modality == "seeg"
    fid = store.add_manual(22.0, 31.0, "发作")
    f = store.state["finals"][fid]
    assert f["modality"] == "seeg" and f.get("contacts") is None
    store.set_event_contacts(fid, ["H'1", "H'2"])
    assert store.state["finals"][fid]["contacts"] == ["H'1", "H'2"]
    assert store.undo() and "contacts" not in store.state["finals"][fid]  # undoable, in the audit trail
    store.redo()
    assert store.state["finals"][fid]["contacts"] == ["H'1", "H'2"] and any(e.get("action") == "set_contacts" for e in store.audit())
    with pytest.raises(Exception):
        store.set_event_contacts("fin-9999", ["A'1"])
    # the doctor's marks come from the LOG: the seizure start is a candidate to judge, the stimulation lines are marks too
    assert any("Sezure" in d.text for d in store.doctor_lines())
    eeg = LabelStore(tmp_path / "lab_eeg", 40.0, [])
    eeg.operator = "tester"
    assert eeg.modality == "" and eeg.state["finals"].get(eeg.add_manual(1.0, 2.0)) is not None  # the EEG branch is unchanged
    again = make_store(rec, tmp_path / "lab")
    assert again.state["finals"][fid]["modality"] == "seeg"  # kept on disk


# ----------------------------------------------------------------------------------------------------------------- export (M4)
def _processed(tmp_path, rid="R1", hfo=True, montage="bipolar", **kw):
    rec, ses = make(tmp_path, rid, **kw)
    ses.set_params(pr.ProcessParams(montage=mt.MontageSpec(montage), hfo_enabled=hfo, hfo_filter="fir", hfo_preset="ripple", out_fs=250.0, lowpass_hz=100.0))
    ses.remove(["H'4"], "x")
    ses.run()
    store = make_store(rec, ses.dir / "labels")
    store.operator = "tester"
    fid = store.add_manual(22.0, 31.0, "发作")
    store.set_event_contacts(fid, ["A'5"])
    return rec, ses


def test_edf_export_has_both_sets_labels_stimulation_and_masks(tmp_path):
    rec, ses = _processed(tmp_path)
    out = tmp_path / "out"
    summary = ex.export_records([(rec, ses)], out, "edf")
    r = summary["records"][0]
    assert r["files"] == ["R1.edf", "R1_hfo.edf", "R1_masks.tsv", "R1_stim.tsv"] and r["modality"] == "seeg" and r["reference"].startswith("双极")
    assert r["contacts_removed"] == ["H'4"] and r["uv_per_count"] == [0.390625] and r["causal"] == dict(main=True, hfo=False, overall=False) and r["sets"]["main"]["fs"] == 250.0 and r["sets"]["hfo"]["fs"] == 1000.0
    e = read_edf(out / "R1.edf")
    assert e.fs[0] == 250.0 and len(e.labels) == len(ses.result_info()["rows"]) and e.labels[0] == "EEG A'1-A'2" and e.header["patient"] == "X X X X"
    texts = [a[2] for a in e.annotations]
    assert any(t == "SEIZURE" for t in texts) and any(t.startswith("stim A'1-A'2 1 mA") for t in texts) and any("stim B'1-B'2" in t and "no start" in t for t in texts)
    assert any(a[0] == 22.0 and a[1] == 9.0 for a in e.annotations if a[2] == "SEIZURE")
    assert any(t.startswith("doctor onset") for t in texts)
    h = read_edf(out / "R1_hfo.edf")
    assert h.fs[0] == 1000.0 and h.labels == e.labels
    tsv = (out / "R1_masks.tsv").read_text(encoding="utf-8").splitlines()
    assert tsv[0].split("\t") == ["channel", "onset_s", "duration_s", "status", "reason", "treatment"] and all(l.split("\t")[5] == "kept" for l in tsv[1:-1])  # nothing was handled here (the session's own default: keep)
    assert tsv[-1].split("\t") == ["H'4", "0.000", f"{rec.duration:.3f}", "invalid", "removed", "removed"]  # the removed contact, the whole record
    assert any(l.split("\t")[0] == "A'1-A'2" and l.split("\t")[4] == "stim" for l in tsv[1:])  # a pair is flagged wherever either contact is
    assert "H'3-H'4" not in "".join(tsv)  # the removed contact has no pair at all
    assert (out / "R1_stim.tsv").read_text(encoding="utf-8").splitlines()[1].split("\t")[2:5] == ["A'1", "A'2", "1.0"]
    rows = list(csv.DictReader(open(out / "labels.csv", encoding="utf-8-sig")))
    assert {r["source"] for r in rows} == {"final", "doctor", "stim"} and all(r["modality"] == "seeg" for r in rows)
    fin = next(r for r in rows if r["source"] == "final")
    assert fin["contacts"] == "A'5" and fin["start_s"] == "22.0" and fin["end_s"] == "31.0"
    j = json.loads((out / "export.json").read_text(encoding="utf-8"))
    assert j["branch"] == "seeg" and "no label does NOT mean no seizure" in j["note"] and j["records"][0]["seizure_status"] in ("seizure", "unknown")


def test_npz_export_channel_choice_and_skips(tmp_path):
    rec, ses = _processed(tmp_path, montage="average")
    out = tmp_path / "npz"
    s = ex.export_records([(rec, ses)], out, "npz", channels=["a'1", "A'2", "B'3"], signals=("main",))
    z = np.load(out / "R1.npz")
    assert list(z["channels"]) == ["A'1", "A'2", "B'3"] and z["main"].shape[0] == 3 and float(z["fs_main"]) == 250.0 and "hfo" not in z.files and str(z["modality"]) == "seeg"
    assert json.loads(str(z["labels"]))["finals"][0]["contacts"] == ["A'5"] and len(z["mask_start"]) == len(z["mask_channel"])
    assert s["contents"]["channels"] == ["a'1", "A'2", "B'3"]
    none = ex.export_records([(rec, ses)], tmp_path / "n2", "npz", channels=["Z'1"])
    assert none["records"] == [] and "一个也不在" in none["skipped"][0]["reason"]
    rec2, ses2 = make(tmp_path, "R2")
    sk = ex.export_records([(rec2, ses2)], tmp_path / "n3", "edf")
    assert sk["skipped"] == [dict(id="R2", reason="还没有处理结果")]
    rec3, ses3 = _processed(tmp_path / "three", rid="R3", hfo=False)
    nohfo = ex.export_records([(rec3, ses3)], tmp_path / "n4", "edf", signals=("hfo",))
    assert "没有开启 HFO" in nohfo["skipped"][0]["reason"]
    with pytest.raises(ValueError):
        ex.export_records([(rec, ses)], tmp_path / "n5", "pdf")


def test_edf_refuses_labels_that_do_not_fit(tmp_path):
    ex.edf_labels_ok(["A'1", "H'12-H'13"])
    with pytest.raises(ValueError, match="重名"):
        ex.edf_labels_ok(["A'1", "a'1"])
    with pytest.raises(ValueError, match="太长"):
        ex.edf_labels_ok(["ABC'12-ABC'13-X-Y-Z"])


def test_combined_export_merges_the_two_branches(tmp_path):
    rec, ses = _processed(tmp_path)
    ex.export_records([(rec, ses)], tmp_path / "comb" / "seeg", "edf")
    eeg = tmp_path / "comb" / "eeg"
    eeg.mkdir(parents=True)
    (eeg / "export.json").write_text(json.dumps(dict(format="eegstudio_export_v1", records=[dict(id="E1")])), encoding="utf-8")
    with open(eeg / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["record", "source", "kind", "start_clock", "end_clock", "start_s", "end_s", "text", "score"])
        w.writeheader()
        w.writerow(dict(record="E1", source="final", kind="span", start_clock="", end_clock="", start_s="5.0", end_s="9.0", text="F3 发作", score=""))
    s = ex.export_combined(tmp_path / "comb", eeg_summary_dir=eeg, seeg_summary_dir=tmp_path / "comb" / "seeg")
    assert s["branches"] == ["eeg", "seeg"] and set(s["summaries"]) == {"eeg", "seeg"}
    rows = list(csv.DictReader(open(tmp_path / "comb" / "labels.csv", encoding="utf-8-sig")))
    by = {(r["record"], r["modality"]) for r in rows}
    assert ("E1", "eeg") in by and ("R1", "seeg") in by and next(r for r in rows if r["record"] == "E1")["contacts"] == ""
    only = ex.export_combined(tmp_path / "comb2", eeg_summary_dir=None, seeg_summary_dir=tmp_path / "comb" / "seeg")  # a single branch is fine
    assert only["branches"] == ["seeg"]
    with pytest.raises(ValueError):
        ex.export_combined(tmp_path / "comb3", eeg_summary_dir=None, seeg_summary_dir=tmp_path / "nowhere")


def test_command_line_list_remove_process_export(tmp_path, capsys):
    from eegstudio.cli import main
    rec, _ = make(tmp_path)
    rd, work = str(tmp_path / "rec"), str(tmp_path / "work")
    assert main(["seeg-list", rd, "--work", work]) == 0 and "R1" in capsys.readouterr().out
    assert main(["seeg-remove", str(rec.path), "--work", work, "--operator", "tester", "--contacts", "H'4", "--note", "x"]) == 0
    assert main(["seeg-remove", str(rec.path), "--work", work, "--operator", "  ", "--contacts", "H'3"]) == 2  # a person's decision needs a name
    assert main(["seeg-process", str(rec.path), "--work", work, "--montage", "average-shaft", "--hfo", "100-200", "--out-fs", "250", "--lowpass", "100", "--quiet"]) == 0
    assert main(["seeg-process", str(rec.path), "--work", work, "--out-fs", "300", "--quiet"]) == 2  # refused with the problem
    out = capsys.readouterr()
    assert "refused" in out.err
    assert main(["seeg-quality", str(rec.path), "--work", work, "--top", "3", "--quiet"]) == 0
    assert main(["seeg-export", rd, "--work", work, "--out", str(tmp_path / "ex"), "--format", "npz"]) == 0
    z = np.load(tmp_path / "ex" / "R1.npz")
    assert "H'4" not in list(z["channels"]) and z["main"].shape[0] == 14 and float(z["fs_hfo"]) == 1000.0
    eeg = tmp_path / "eegx"
    eeg.mkdir()
    (eeg / "export.json").write_text("{}", encoding="utf-8")
    (eeg / "labels.csv").write_text("record,source,kind,start_clock,end_clock,start_s,end_s,text,score\n", encoding="utf-8")
    assert main(["seeg-export", rd, "--work", work, "--out", str(tmp_path / "both"), "--format", "npz", "--eeg-export", str(eeg)]) == 0
    assert (tmp_path / "both" / "seeg" / "R1.npz").exists() and (tmp_path / "both" / "eeg" / "export.json").exists() and (tmp_path / "both" / "labels.csv").exists()
