"""A project with EEG records (500 Hz) and sEEG-file scalp records (1000 Hz here, 2000 Hz in reality) side by side: listing, profiles, batch processing."""
import json
from pathlib import Path

import numpy as np
import pytest

from eegstudio.ingest.channels import CORE_19
from eegstudio.project import Project, batch_process, process_one

LOG = [dict(text="Sezure--on", time_seconds=20.0), dict(text="--End", time_seconds=40.0), dict(text="IIDa", time_seconds=50.0)]


def make_record(root: Path, rid: str, record_type: str, fs: int, seconds: int, patient: str, start: str, names=None, seed=0, contacts=0, gain=0.09765625):
    names = list(names or CORE_19)
    rng = np.random.default_rng(seed)
    n = seconds * fs
    t = np.arange(n) / fs
    sig = np.array([20 * np.sin(2 * np.pi * (8 + .3 * i) * t) + rng.normal(0, 3, n) for i in range(len(names))]) / 0.09765625
    d = root / rid
    d.mkdir(parents=True)
    np.save(d / "signal.npy", np.round(sig).astype(np.int16))
    meta = dict(schema=1, kind="eegstudio_scalp_v1", id=rid, fs=fs, samples=n, start_local=start, record_type=record_type, patient_key=patient,
                channels=[dict(name=nm, uv_per_count=gain) for nm in names])
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (d / "doctor_events.json").write_text(json.dumps(dict(log=LOG, cmt={})), encoding="utf-8")
    (d / "seeg_registry.json").write_text(json.dumps(dict(contacts=[dict(name=f"A{i}") for i in range(contacts)])), encoding="utf-8")
    (d / "done.json").write_text('{"done": true}', encoding="utf-8")


@pytest.fixture()
def project(tmp_path):
    recs = tmp_path / "records"
    make_record(recs, "E1", "eeg_only", 500, 100, "pat_b", "2025-01-02T10:00:00", seed=1)
    make_record(recs, "S1", "seeg_with_scalp", 1000, 100, "pat_a", "2025-01-01T10:00:00", names=[n for n in CORE_19 if n not in ("T5", "T6")] + ["T1"], seed=2, contacts=40)
    make_record(recs, "E0", "eeg_only", 500, 100, "pat_a", "2025-01-01T08:00:00", seed=3)
    (recs / "PARTIAL.partial").mkdir()  # an interrupted extraction is not a record
    return Project(recs, tmp_path / "work")


def test_listing_orders_by_patient_and_time_and_describes_each_record(project):
    es = project.entries()
    assert [e.id for e in es] == ["E0", "S1", "E1"] and {e.record_type for e in es} == {"eeg_only", "seeg_with_scalp"}
    s1 = project.entry("S1")
    assert s1.fs == 1000 and s1.seeg_contacts == 40 and s1.has_a1a2 is False and s1.channels == 18
    assert s1.onset_words == 1 and s1.log_lines == 3 and s1.type_name.startswith("sEEG")
    rows = {r["id"]: r for r in project.table()}
    assert rows["S1"]["state"] == "none" and rows["S1"]["processable"] and rows["E0"]["hours"] == round(100 / 3600, 2)
    assert [r["id"] for r in project.table("eeg_only")] == ["E0", "E1"]
    with pytest.raises(KeyError):
        project.entry("nope")


def test_profiles_apply_to_new_work_folders_only(project):
    project.profiles["seeg_with_scalp"] = {"processing.reference": "average", "repair.interpolate": True}
    project.save()
    s = project.open_session("S1")
    assert s.cfg["processing"]["reference"] == "average" and s.cfg["repair"]["interpolate"] is True
    s.set_value("processing.reference", "robust")
    again = Project(project.records_dir, project.work_root).open_session("S1")
    assert again.cfg["processing"]["reference"] == "robust"  # an edited folder is not touched by the profile
    other = project.open_session("E0")
    assert other.cfg["processing"]["reference"] == "preserve"  # the other type has its own (default) profile
    project.profiles["eeg_only"] = {"processing.nonsense": 1}
    with pytest.raises(ValueError, match="profile"):
        project.open_session("E1")


def test_batch_processes_both_types_skips_fresh_and_reports(project):
    seen = []
    rep = batch_process(project, progress=lambda f, r: seen.append((round(f, 2), r["id"])))
    assert rep["summary"] == dict(total=3, processed=3, skipped=0, failed=0) and [s[0] for s in seen] == [0.33, 0.67, 1.0]
    for rid in ("E0", "S1", "E1"):
        st = project.status(rid)
        assert st["state"] == "fresh" and st["pending"] >= 1
    s1 = project.open_session("S1")
    out = np.load(s1.result_dir / "processed.npy")
    assert out.shape == (17, 25000)  # the 17 of the 19 scalp channels this record has, 1000 Hz -> 250 Hz: 100 s
    e0 = np.load(project.open_session("E0").result_dir / "processed.npy")
    assert e0.shape == (19, 25000)  # 500 Hz -> 250 Hz: the same output rate for both types
    again = batch_process(project)
    assert again["summary"]["skipped"] == 3 and again["summary"]["processed"] == 0
    forced = batch_process(project, ["E0"], force=True)
    assert forced["summary"]["processed"] == 1
    report = json.loads((project.work_root / "batch_report.json").read_text(encoding="utf-8"))
    assert report["summary"]["total"] == 1 and report["profiles"].keys() == {"eeg_only", "seeg_with_scalp"}


def test_one_type_only_and_a_failing_record_does_not_stop_the_rest(project, tmp_path):
    make_record(project.records_dir, "BAD", "eeg_only", 500, 100, "pat_c", "2025-01-03T10:00:00", gain=None)  # no known gain: the record cannot be scaled to uV
    rep = batch_process(project, record_type="eeg_only")
    assert {r["id"] for r in rep["records"]} == {"E0", "E1", "BAD"}
    bad = next(r for r in rep["records"] if r["id"] == "BAD")
    assert "gain" in bad["error"] and project.status("BAD")["error"] == bad["error"]
    assert next(r for r in rep["records"] if r["id"] == "E0")["seconds"] > 0 and project.status("S1")["state"] == "none"  # the other type was not touched


def test_seeg_only_records_are_listed_but_not_processed(project):
    make_record(project.records_dir, "OO", "seeg_only", 1000, 100, "pat_a", "2025-01-01T12:00:00")
    rows = {r["id"]: r for r in project.table()}
    assert rows["OO"]["processable"] is False
    res = process_one(dict(records_dir=str(project.records_dir), work_root=str(project.work_root), id="OO"))
    assert "skipped" in res and "sEEG" in res["skipped"]


def test_cancel_stops_between_records_and_inside_a_record(project):
    seen = []
    rep = batch_process(project, progress=lambda f, r: seen.append(r["id"]), cancelled=lambda: len(seen) >= 1)  # cancelled after the first record is done
    assert len(rep["records"]) == 1 and project.status(rep["records"][0]["id"])["state"] == "fresh"
    calls = []

    def now():
        calls.append(1)
        return len(calls) > 3  # during the first record's run

    rep = batch_process(project, ["E1"], force=True, cancelled=now)
    assert rep["records"] == [] and project.status("E1")["state"] == "none"  # nothing half-written became a result


def test_parallel_jobs(project):
    rep = batch_process(project, jobs=2)
    assert rep["summary"]["processed"] == 3 and all(project.status(r)["state"] == "fresh" for r in ("E0", "E1", "S1"))


def test_command_line_exports_a_parameter_file_and_batch_uses_it(project, tmp_path, capsys):
    import json as _json
    from eegstudio.cli import main
    from eegstudio.pipeline.group import GroupSession
    g = GroupSession(project, jobs=1)
    g.set_value("processing.highpass_hz", 1.0)
    f = tmp_path / "p.json"
    assert main(["params-export", str(project.records_dir), "--work", str(project.work_root), "--out", str(f), "--by", "tester"]) == 0
    assert _json.loads(f.read_text(encoding="utf-8"))["config"]["processing"]["highpass_hz"] == 1.0
    work2 = tmp_path / "work2"
    assert main(["batch", str(project.records_dir), "--work", str(work2), "--params", str(f), "--ids", "E0"]) == 0
    out = capsys.readouterr().out
    assert "parameters taken from" in out and "1 processed" in out
    assert project.__class__(project.records_dir, work2).open_session("E0").stored_fitted().config["processing"]["highpass_hz"] == 1.0  # the result was made with the file's table
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert main(["batch", str(project.records_dir), "--work", str(work2), "--params", str(bad)]) == 2
