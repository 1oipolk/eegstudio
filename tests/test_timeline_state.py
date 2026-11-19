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


def test_the_labels_of_every_record_are_one_store_in_timeline_time(project):
    """The timeline state carries no labels of its own: the labelling page puts the stores of all its records together (``GroupLabels``)."""
    from eegstudio.ingest.scalp_record import ScalpRecord
    from eegstudio.labels.group import GroupLabels
    from eegstudio.ui.app import make_store
    got = build_timeline_state(project, "E0")
    tl = got["timeline"]
    assert got["vm"].labels == []
    g = GroupLabels([(seg, make_store(ScalpRecord(project.entry(seg.id).path), project.work_dir(seg.id) / "labels")) for seg in tl.segments])
    lines = g.line_items()
    assert all("|" in m["id"] for m in lines) and {m["record"] for m in lines} == {"E0", "E2", "S1"}
    onset = [m for m in lines if m["record"] == "E2" and m["category"] == "onset"][0]
    assert onset["start"] == pytest.approx(tl.segment("E2").offset + 20.0) and onset["text"] == "Sezure--on"
    assert [m["start"] for m in lines] == sorted(m["start"] for m in lines)
    assert onset["id"] in {i["id"] for i in g.track_items(("doctor",))}  # a seizure start is drawn on the waveform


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
    before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if "viewer_cache" not in str(p) and ".pytest" not in str(p) and p.name != "pyramid.npz")  # (the pyramid of a result is a cache, like viewer_cache)
    build_timeline_state(project, "E0")
    after = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if "viewer_cache" not in str(p) and ".pytest" not in str(p) and p.name != "pyramid.npz")  # (the pyramid of a result is a cache, like viewer_cache)
    created = set(after) - set(before)
    assert not any("labels" in c or "results" in c or "current.json" in c for c in created), created  # (work folders of unprocessed records may be created; nothing of a label store)
    (project.entry("S1").path / "meta.json").write_text("{broken", encoding="utf-8")
    got = build_timeline_state(Project(project.records_dir, project.work_root), "E0")
    assert got["records"] == ["E0", "E2"]  # an unreadable record is not a record to the project: the others still show


def test_decisions_on_bad_stretches_are_cut_at_record_boundaries_and_saved_per_record(project):
    from eegstudio.viewer_core.quality_view import QcOverride
    got = build_timeline_state(project, "E0")
    tl = got["timeline"]
    e0, e2 = tl.segment("E0"), tl.segment("E2")
    assert got["overrides"] == [] and got["base_masks"] is not None
    over = QcOverride("add", "F3", e0.end - 10.0, e2.offset + 5.0, by="tester")  # across the boundary between E0 and E2
    gap_one = QcOverride("add", "C3", tl.segment("S1").offset - 20.0, tl.segment("S1").offset - 10.0, by="tester")  # inside the gap before S1
    got["save_overrides"]([over, gap_one])
    mine = {rid: project.open_session(rid).overrides() for rid in ("E0", "E2", "S1")}
    assert [(o.channel, o.start, o.end) for o in mine["E0"]] == [("F3", 90.0, 100.0)] and [(o.channel, o.start, o.end) for o in mine["E2"]] == [("F3", 0.0, 5.0)] and mine["S1"] == []
    again = build_timeline_state(project, "E0")
    assert sorted((o.channel, round(o.start, 3), round(o.end, 3)) for o in again["overrides"]) == [("F3", e0.end - 10.0, e0.end), ("F3", e2.offset, e2.offset + 5.0)]
    assert all(o.by == "tester" for o in again["overrides"])


def test_working_preview_of_all_records_uses_the_groups_fitted_state(project):
    from eegstudio.pipeline.group import GroupSession
    g = GroupSession(project, jobs=1)
    assert g.ensure_working()
    mine = [e for e in g.entries if e.patient_key == "pat_a"]  # the timeline is one patient's (the group may hold several)
    got = build_timeline_state(project, entries=mine, fitted=g.working_fitted())
    vm = got["vm"]
    assert list(vm.sources) == ["S0", "S1", "S2", "S3", "S6"] and "S7" not in vm.sources  # the working preview has no final stage
    assert got["records"] == ["E0", "E2", "S1"]
    s3 = vm.sources["S3"]
    s3.prepare(5.0, 15.0)  # a step is computed on demand, per record, from the group's fitted state
    assert np.isfinite(s3.window(5.0, 15.0)).all()
    s3.prepare(95.0, 110.0)  # a window over the boundary of E0 and E2
    assert np.isfinite(s3.window(95.0, 110.0)).all()
    assert vm.sources["S6"].fs == 250.0


def test_a_cache_filled_by_the_raw_view_serves_the_working_preview_too(project):
    from eegstudio.pipeline.group import GroupSession
    from eegstudio.ui.timeline_state import StateCache
    cache = StateCache()
    mine = [e for e in GroupSession(project, jobs=1).entries if e.patient_key == "pat_a"]
    first = build_timeline_state(project, entries=mine, cache=cache)  # results (E0, E2) / raw (S1): the cache holds what it built
    g = GroupSession(project, jobs=1)
    assert g.ensure_working()
    again = build_timeline_state(project, entries=mine, fitted=g.working_fitted(), cache=cache)  # the same cache, a different kind of state
    assert list(again["vm"].sources) == ["S0", "S1", "S2", "S3", "S6"]
    back = build_timeline_state(project, entries=mine, cache=cache)
    assert "S7" in back["vm"].sources and first["records"] == again["records"] == back["records"]


def test_stages_that_were_run_are_drawn_whole_at_any_zoom_the_others_on_demand(project):
    import numpy as np
    from eegstudio.pipeline.group import GroupSession
    from eegstudio.viewer_core.source import StagedSource, StepSource
    g = GroupSession(project, jobs=1)
    g.run_step("hp_notch")
    mine = [e for e in g.entries if e.patient_key == "pat_a"]
    got = build_timeline_state(project, entries=mine, fitted=g.working_fitted(), cache=None)
    vm = got["vm"]
    s3, s6 = vm.sources["S3"], vm.sources["S6"]
    assert all(isinstance(p[1], StagedSource) for p in s3.parts) and all(isinstance(p[1], StepSource) and not isinstance(p[1], StagedSource) for p in s6.parts)
    total = vm.timeline.total
    assert s3.pyramid_for(0.0, total) and not s3.pyramid_for(0.0, 50.0) and not s6.pyramid_for(0.0, total)
    lo, hi = s3.envelope(0.0, total, 400)  # the whole timeline, at once, nothing computed
    assert lo.shape == (len(vm.names), 400) and np.isfinite(lo[:, :10]).all() and (hi >= lo)[np.isfinite(hi)].all()
    assert s3.ready(0.0, total) and not s6.ready(0.0, 100.0)
    vm.pane_keys[:] = ["S3", "S3"]
    vm.mode = "single"
    vm.split.left.set_range(0.0, total)
    pk = vm.render(500, 300)
    assert pk.panes[0].notice == "" and len(pk.panes[0].layers) == 1 and pk.needs == []  # the whole range of a stage that was run: drawn, nothing to wait for
    vm.pane_keys[:] = ["S6", "S6"]
    assert vm.render(500, 300).panes[0].notice != ""  # a stage that was not run says to zoom in (or to run it)
    g.run()
    done = build_timeline_state(project, entries=mine, cache=None)
    assert all(isinstance(p[1], StagedSource) for p in done["vm"].sources["S6"].parts if p[1] is not None and p[0].id in ("E0", "E2"))  # a full run keeps every stage
