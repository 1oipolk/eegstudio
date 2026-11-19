"""The timeline of one patient's records as one view state: order, capped gaps, stages strung together, masks and marks in timeline time, no change to the records' folders."""
import json

import numpy as np
import pytest

from eegstudio.ingest.channels import CORE_19
from eegstudio.project import Project, batch_process
from eegstudio.ui.timeline_state import build_timeline_state, patient_entries
from test_project import LOG, make_record


@pytest.fixture()
def project(tmp_path):
    recs = tmp_path / "records"
    make_record(recs, "E2", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:01:40", seed=3)  # follows E0 directly
    make_record(recs, "E0", "eeg_only", 500, 100, "pat_a", "2025-01-01T08:00:00", seed=1)
    make_record(recs, "S1", "seeg_with_scalp", 1000, 60, "pat_a", "2025-01-03T10:00:00", names=[n for n in CORE_19 if n not in ("T5", "T6")] + ["T1"], seed=2, contacts=40)
    make_record(recs, "X1", "eeg_only", 500, 60, "pat_b", "2025-01-02T10:00:00", seed=4)  # another patient: not on this timeline
    make_record(recs, "OO", "seeg_only", 1000, 60, "pat_a", "2025-01-01T09:00:00", names=["A1", "A2"], seed=5)  # no scalp: not on any timeline
    p = Project(recs, tmp_path / "work")
    batch_process(p, ids=["E0", "E2"])  # S1 stays unprocessed: raw only
    return p


def test_the_patients_processable_records_are_found(project):
    assert [e.id for e in patient_entries(project, "E2")] == ["E0", "E2", "S1"]
    assert patient_entries(project, "nope") == []


def test_state_strings_the_stages_together_in_time_order(project):
    got = build_timeline_state(project, "E0")
    vm, tl = got["vm"], got["timeline"]
    assert got["records"] == ["E0", "E2", "S1"] and got["skipped"] == [] and [s.id for s in tl.segments] == ["E0", "E2", "S1"]
    e0, e2, s1 = tl.segments
    assert e2.offset == pytest.approx(e0.end)  # E2 follows E0 without a gap
    assert s1.offset == pytest.approx(e2.end + 30.0) and len(tl.gaps) == 1  # two days compressed to the cap
    assert vm.duration == pytest.approx(tl.total) and vm.timeline is tl
    assert "T5" not in vm.names and "T6" not in vm.names and "Fp1" in vm.names  # the channels every record has
    assert list(vm.sources) == ["S0", "S1", "S2", "S3", "S6", "S7"]  # the default steps of the processed records (ASR and the reference are off in the EEG profile)
    assert vm.pane_keys == ["S7", "S7"] and vm.mode == "single"
    raw, fin = vm.sources["S0"], vm.sources["S7"]
    assert raw.fs == 1000.0  # the highest rate of the raw records; the stored results are all at the output rate
    w = fin.window(e2.offset + 10.0, e2.offset + 12.0)
    assert np.isfinite(w).all()
    s1_fin = fin.window(s1.offset + 5.0, s1.offset + 7.0)
    assert np.isnan(s1_fin).all()  # S1 is not processed: nothing at the final stage there
    assert np.isfinite(raw.window(s1.offset + 5.0, s1.offset + 7.0)).all()  # but its raw signal is on the timeline
    assert np.isnan(raw.window(e2.end + 5.0, e2.end + 10.0)).all()  # and the gap is empty


def test_marks_are_in_timeline_time_with_the_record_in_the_id(project):
    got = build_timeline_state(project, "E0")
    tl = got["timeline"]
    ids = {m["id"] for m in got["marks"]}
    assert all("|" in i for i in ids) and {m["record"] for m in got["marks"]} == {"E0", "E2", "S1"}
    onset = [m for m in got["marks"] if m["record"] == "E2" and m["category"] == "onset"][0]
    assert onset["time"] == pytest.approx(tl.segment("E2").offset + 20.0) and onset["local"] == 20.0 and onset["text"] == "Sezure--on"
    assert [m["time"] for m in got["marks"]] == sorted(m["time"] for m in got["marks"])
    labs = {l.id: l for l in got["vm"].labels}
    assert labs[onset["id"]].start == pytest.approx(onset["time"]) and labs[onset["id"]].track == "doctor" and labs[onset["id"]].kind == "line"
    assert len(got["vm"].labels) == len(got["marks"])


def test_masks_are_moved_to_the_time_of_their_record(project):
    got = build_timeline_state(project, "E0")
    tl, vm = got["timeline"], got["vm"]
    e2 = tl.segment("E2")
    single = json.loads((project.work_dir("E2") / "results").iterdir().__next__().joinpath("quality.json").read_text(encoding="utf-8"))
    n_e2 = len(single["masks"])
    in_e2 = [m for m in vm.masks_final if e2.offset <= m["start"] < e2.end]
    assert len(in_e2) == n_e2
    for m in in_e2:
        assert m["end"] <= e2.end + 1e-6


def test_the_ruler_reads_clock_times_across_records(project):
    got = build_timeline_state(project, "E0")
    vm, tl = got["vm"], got["timeline"]
    t = tl.find_clock("08:01:50")
    assert t == pytest.approx(tl.segment("E2").offset + 10.0)
    assert vm.jump_clock("2025-01-03 10:00:30", span=20.0) and vm.cursor == pytest.approx(tl.segment("S1").offset + 30.0)
    assert "2025-01-03 10:00:30" in vm.clock_summary() and "S1" in vm.clock_summary()
    assert not vm.jump_clock("23:00")
    vm.jump_to(tl.segment("E0").offset + 50.0, span=20.0)
    assert vm.jump_record(1) and abs((vm.vp(0).t0 + vm.vp(0).t1) / 2 - (tl.segment("E2").offset + 10.0)) < 1e-6
    pk = vm.render(600, 380)
    assert pk.panes[0].ticks and any(b["kind"] == "record" for b in pk.panes[0].bands)
    vm.split.set_range("left", tl.segment("E2").end - 20.0, tl.segment("S1").offset + 20.0)
    pk = vm.render(600, 380)
    kinds = [b["kind"] for b in pk.panes[0].bands]
    assert kinds == ["record", "gap", "record"] and pk.overview["records"]


def test_the_records_folders_are_left_alone_and_a_failing_record_does_not_hide_the_rest(project, tmp_path):
    before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if "viewer_cache" not in str(p) and ".pytest" not in str(p))
    build_timeline_state(project, "E0")
    after = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if "viewer_cache" not in str(p) and ".pytest" not in str(p))
    created = set(after) - set(before)
    assert not any("labels" in c or "results" in c or "current.json" in c for c in created), created  # (work folders of unprocessed records may be created; nothing of a label store)
    (project.entry("S1").path / "meta.json").write_text("{broken", encoding="utf-8")
    got = build_timeline_state(Project(project.records_dir, project.work_root), "E0")
    assert got["records"] == ["E0", "E2"]  # an unreadable record is not a record to the project: the others still show
