"""The merged export: the EEG branch and the sEEG branch of the same recordings together, in the four forms, with one label set and an alignment manifest."""
import csv
import json
import zipfile

import numpy as np
import pytest

from eegstudio import recordings as rc
from eegstudio.export import ExportCancelled
from eegstudio.export_merged import FORMS, check, export_merged
from eegstudio.io_edf import read_edf, write_edf_groups
from eegstudio.project import Project, batch_process
from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg.labels import make_store as seeg_store
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import SeegSession
from eegstudio.ui.app import make_store as eeg_store
from seegfile import contact_names, write_seeg_record
from test_project import LOG, make_record

NAMES = contact_names()
START = "2026-01-01T10:00:00"


@pytest.fixture()
def world(tmp_path):
    """R1: scalp + contacts on one clock (processed in both branches, three events: eeg / seeg / both); E1: scalp only (processed); R2: both exist but nothing processed on the contacts."""
    work, recs = tmp_path / "work", tmp_path / "records"
    make_record(recs, "R1", "seeg_with_scalp", 1000, 40, "p1", START, seed=2)
    make_record(recs, "E1", "eeg_only", 500, 40, "p1", "2026-01-01T09:00:00", seed=3)
    make_record(recs, "R2", "seeg_with_scalp", 1000, 40, "p1", "2026-01-01T11:00:00", seed=4)
    project = Project(recs, work)
    batch_process(project, ids=["R1", "E1", "R2"])
    rng = np.random.default_rng(1)
    entries = {}
    for rid, start in (("R1", START), ("R2", "2026-01-01T11:00:00")):
        sig = 30 * rng.standard_normal((len(NAMES), 40000)) + 20 * np.sin(2 * np.pi * 9 * np.arange(40000) / 1000.0)
        rec = SeegRecord(write_seeg_record(work / "records_seeg", rid, fs=1000.0, seconds=40, signal_uv=sig, names=NAMES, start_local=start, log=LOG,
                                           stim=[dict(start=10.0, end=15.0, contacts=["A'1", "A'2"], ma=1.0, text="Stim Start A'1-A'2 1.0 mA", reset_on=None)]))
        entries[rid] = (rec, SeegSession(rec, work / "seeg" / rid, operator="tester"))
    rec, ses = entries["R1"]
    ses.set_params(pr.ProcessParams(montage=mt.MontageSpec("monopolar"), hfo_enabled=True, hfo_filter="fir", hfo_preset="ripple", out_fs=250.0, lowpass_hz=100.0))
    ses.run()
    s = seeg_store(rec, ses.labels_dir)  # the recording's label set (the EEG branch reads the same folder)
    s.operator = "tester"
    for a, b, m in ((10.0, 14.0, "eeg"), (25.0, 29.0, "seeg"), (30.0, 34.0, "both")):
        s.modality = m
        s.add_manual(a, b, m)
    return dict(project=project, work=work, recs=recs, entries=entries, recordings={r.id: r for r in rc.list_recordings(work, records_dir=recs)})


def run(w, out, form, ids=("R1", "E1", "R2"), **kw):
    return export_merged(out, list(ids), project=w["project"], make_store=eeg_store, recordings=w["recordings"], seeg_entries=w["entries"], form=form, operator="tester", **kw)


def labels(out):
    with open(out / "labels.csv", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------------------------------------------------ the writer
def test_edf_with_two_rates_in_one_file_reads_back_each_set_at_its_own_rate(tmp_path):
    a = np.sin(np.linspace(0, 40, 4 * 500))[None] * 50 + np.array([[0.0], [5.0]])
    b = np.cos(np.linspace(0, 60, 4 * 250))[None] * 30
    from datetime import datetime
    r = write_edf_groups(tmp_path / "x.edf", [dict(signal=a, names=["Fp1", "Fp2"], fs=500.0, prefix="EEG "), dict(signal=b, names=["A'1"], fs=250.0, prefix="sEEG ")], datetime(2026, 1, 1), [(1.0, 2.0, "x")])
    e = read_edf(tmp_path / "x.edf")
    assert e.labels == ["EEG Fp1", "EEG Fp2", "sEEG A'1"] and e.fs == [500.0, 500.0, 250.0] and r["sets"][0]["fs"] == 500.0
    assert np.allclose(e.signals[0], a[0], atol=0.01) and np.allclose(e.signals[2], b[0], atol=0.01) and e.annotations[-1][2] == "x"
    with pytest.raises(ValueError):  # the same label twice
        write_edf_groups(tmp_path / "y.edf", [dict(signal=a, names=["Fp1", "Fp2"], fs=500.0, prefix="E "), dict(signal=a, names=["Fp1", "Fp2"], fs=500.0, prefix="E ")], datetime(2026, 1, 1))


# ------------------------------------------------------------------------------------------------------------ the check table
def test_the_check_table_says_what_each_recording_will_contain(world):
    rows = {r["id"]: r for r in check(list(world["recordings"].values()), {"R1", "E1", "R2"}, {"R1"})}
    assert rows["R1"]["will"] == "两条支线" and rows["R1"]["aligned"] and rows["R1"]["canExport"]
    assert rows["E1"]["will"].startswith("只有 EEG") and rows["R2"]["will"].startswith("只有 EEG") and "还没有处理结果" in rows["R2"]["will"]
    world["recordings"]["R1"].set_use("seeg", False)
    assert check([world["recordings"]["R1"]], {"R1"}, {"R1"})[0]["will"].startswith("只有 EEG") and "没开" in check([world["recordings"]["R1"]], {"R1"}, {"R1"})[0]["will"]


# ------------------------------------------------------------------------------------------------------------ the forms
def test_files_form_one_file_per_branch_one_label_set_and_an_alignment_manifest(world, tmp_path):
    out = tmp_path / "out"
    s = run(world, out, "files")
    names = sorted(p.name for p in out.iterdir())
    assert not (out / ".merged_stage").exists()
    assert {"R1_eeg.edf", "R1_seeg.edf", "R1_seeg_hfo.edf", "R1_seeg_stim.tsv", "R1_eeg_masks.tsv", "R1_seeg_masks.tsv", "E1_eeg.edf", "labels.csv", "export.json"} <= set(names), names
    assert "R1.edf" not in names and not any(n.startswith("R2_seeg") for n in names)  # R2 has no sEEG result: EEG only
    m = {r["id"]: r for r in s["records"]}
    assert m["R1"]["branches"] == ["eeg", "seeg"] and m["R1"]["shared_clock"] and m["R1"]["offset_s"] == 0.0 and m["R1"]["start_local"] == START
    assert m["R1"]["sets"]["eeg"]["seconds"] == pytest.approx(40.0, abs=0.01) and m["R1"]["sets"]["seeg_main"]["fs"] == 250.0 and m["R1"]["sets"]["seeg_hfo"]["fs"] == 1000.0
    assert m["R1"]["length_difference_s"] < 0.01 and m["R1"]["files"]["eeg"][0] == "R1_eeg.edf" and "R1_seeg_hfo.edf" in m["R1"]["files"]["seeg"]
    assert m["E1"]["branches"] == ["eeg"] and not m["E1"]["shared_clock"] and m["R2"]["branches"] == ["eeg"]
    assert m["E1"]["why_not"] == ["只导出了一条支线"]
    rows = labels(out)
    fin = sorted((float(r["start_s"]), r["modality"]) for r in rows if r["source"] == "final")
    assert fin == [(10.0, "eeg"), (25.0, "seeg"), (30.0, "both")]  # each event once, in the set of the recording, with what it is about
    doc = [r for r in rows if r["source"] == "doctor" and r["record"] == "R1"]
    assert {d["modality"] for d in doc} == {"both"} and len({(d["kind"], d["start_s"]) for d in doc}) == len(doc)  # the same LOG mark was in both branches' files: once, about both
    assert any(r["source"] == "stim" and r["modality"] == "seeg" for r in rows)
    ej = json.loads((out / "export.json").read_text(encoding="utf-8"))
    assert ej["format"] == "eegstudio_export_merged_v1" and ej["form"] == "files" and ej["summaries"]["eeg"]["records"] and ej["summaries"]["seeg"]["records"][0]["id"] == "R1"
    assert ej["summaries"]["seeg"]["records"][0]["files"][0] == "R1_seeg.edf"
    e1, e2 = read_edf(out / "R1_eeg.edf"), read_edf(out / "R1_seeg.edf")
    fe = m["R1"]["sets"]["eeg"]["fs"]
    assert e1.fs[0] == fe and e2.fs[0] == 250.0 and abs(len(e1.signals[0]) / fe - len(e2.signals[0]) / 250.0) < 0.01  # one time axis


def test_folders_form_keeps_each_branchs_own_export_and_merges_the_labels_on_top(world, tmp_path):
    out = tmp_path / "out"
    s = run(world, out, "folders", ids=("R1",))
    assert (out / "eeg" / "R1.edf").exists() and (out / "seeg" / "R1.edf").exists() and (out / "seeg" / "R1_hfo.edf").exists() and (out / "eeg" / "labels.csv").exists()
    assert s["records"][0]["files"]["seeg"][0] == "seeg/R1.edf"
    assert sorted(float(r["start_s"]) for r in labels(out) if r["source"] == "final") == [10.0, 25.0, 30.0]
    assert len(labels(out)) < len(labels(out / "eeg")) + len(labels(out / "seeg"))  # (shared rows once)


def test_npz_single_has_both_branches_side_by_side(world, tmp_path):
    out = tmp_path / "out"
    s = run(world, out, "npz_single", ids=("R1", "E1"))
    assert sorted(p.name for p in out.iterdir()) == ["E1.npz", "R1.npz", "export.json", "labels.csv"]
    z = np.load(out / "R1.npz")
    assert {"eeg_signal", "eeg_channels", "eeg_fs", "seeg_main", "seeg_hfo", "seeg_channels", "seeg_fs_main", "seeg_fs_hfo", "record_id", "start_local", "alignment", "merged_labels"} <= set(z.files)
    assert z["eeg_signal"].shape[0] == len(z["eeg_channels"]) and z["seeg_main"].shape[0] == len(z["seeg_channels"]) and float(z["seeg_fs_main"]) == 250.0 and str(z["record_id"]) == "R1"
    assert z["eeg_signal"].shape[1] / float(z["eeg_fs"]) == pytest.approx(z["seeg_main"].shape[1] / 250.0, abs=0.01)
    assert json.loads(str(z["alignment"]))["shared_clock"] is True and len(json.loads(str(z["merged_labels"]))) >= 3
    e = np.load(out / "E1.npz")
    assert "eeg_signal" in e.files and not any(k.startswith("seeg_") for k in e.files)
    with zipfile.ZipFile(out / "R1.npz") as zf:
        assert zf.testzip() is None
    assert s["records"][0]["files"] == {"both": ["R1.npz"]}


def test_edf_single_is_one_multi_rate_file_with_the_labels_as_annotations(world, tmp_path):
    out = tmp_path / "out"
    rec, ses = world["entries"]["R1"]
    st = seeg_store(rec, ses.labels_dir)
    st.operator = "tester"
    st.modality = "both"
    st.add_manual(20.0, 24.0, "same onset as the doctor's mark")  # (a span and a point mark at one time: the annotations must still be put in order)
    s = run(world, out, "edf_single", ids=("R1", "E1"))
    assert sorted(p.name for p in out.iterdir()) == ["E1.edf", "R1.edf", "R1_masks.tsv", "R1_stim.tsv", "export.json", "labels.csv"] or "E1.edf" in [p.name for p in out.iterdir()]
    e = read_edf(out / "R1.edf")
    assert any(l.startswith("EEG ") for l in e.labels) and any(l.startswith("sEEG ") for l in e.labels) and any(l.startswith("HFO ") for l in e.labels)
    assert sorted(set(e.fs)) == [250.0, 1000.0] and s["records"][0]["sets"]["eeg"]["fs"] == 250.0  # (the HFO set is 1000 Hz; the others share the record clock at 250)
    texts = [a[2] for a in e.annotations]
    assert any(t.startswith("SEIZURE [both") for t in texts) and any(t.startswith("SEIZURE [eeg") for t in texts) and any(t.startswith("stim A'1-A'2") for t in texts) and any(t.startswith("doctor") for t in texts)
    assert s["records"][0]["files"]["both"][:1] == ["R1.edf"]
    assert (out / "R1_stim.tsv").exists()
    with open(out / "R1_masks.tsv", encoding="utf-8") as f:
        assert next(csv.reader(f, delimiter="\t"))[0] == "branch"


# ------------------------------------------------------------------------------------------------------------ what is not offered / what stops
def test_a_branch_that_is_off_is_not_exported_and_the_manifest_says_why(world, tmp_path):
    world["recordings"]["R1"].set_use("seeg", False)
    out = tmp_path / "out"
    s = run(world, out, "files", ids=("R1",))
    m = s["records"][0]
    assert m["branches"] == ["eeg"] and not m["shared_clock"] and m["why_not"] and not (out / "R1_seeg.edf").exists() and (out / "R1_eeg.edf").exists()
    assert {r["modality"] for r in labels(out) if r["source"] == "final"} == {"eeg", "both"}  # only the events that are about the scalp


def test_recordings_on_different_clocks_are_exported_but_not_declared_aligned(world, tmp_path):
    meta = world["recs"] / "R1" / "meta.json"
    d = json.loads(meta.read_text(encoding="utf-8"))
    d["start_local"] = "2026-01-01T10:00:07"
    meta.write_text(json.dumps(d), encoding="utf-8")
    world["recordings"] = {r.id: r for r in rc.list_recordings(world["work"], records_dir=world["recs"])}
    s = run(world, tmp_path / "out", "files", ids=("R1",))
    m = s["records"][0]
    assert m["branches"] == ["eeg", "seeg"] and not m["shared_clock"] and any("开始时间" in x for x in m["why_not"]) and m["offset_s"] is None and "不要" in m["note"]


def test_cancel_leaves_no_stage_folder_and_bad_arguments_are_refused(world, tmp_path):
    out = tmp_path / "out"
    with pytest.raises(ExportCancelled):
        run(world, out, "files", cancelled=lambda: True)
    assert not (out / ".merged_stage").exists()
    with pytest.raises(ValueError):
        run(world, out, "nonsense")
    with pytest.raises(ValueError):
        run(world, out, "files", file_format="csv")
    assert FORMS == ("files", "folders", "npz_single", "edf_single")


def test_the_command_line_exports_the_same_thing(world, tmp_path, capsys):
    from eegstudio.cli import main
    out = tmp_path / "cli_out"
    assert main(["export-merged", str(world["recs"]), "--work", str(world["work"]), "--out", str(out), "--form", "files", "--by", "tester"]) == 0
    text = capsys.readouterr().out
    assert "R1  eeg+seeg  same clock" in text and "E1  eeg  NOT declared aligned" in text
    assert (out / "R1_eeg.edf").exists() and (out / "R1_seeg.edf").exists() and (out / "labels.csv").exists()
    assert json.loads((out / "export.json").read_text(encoding="utf-8"))["operator"] == "tester"
