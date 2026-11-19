"""Records processed as one: a shared parameter table, merged state and checks, quality check and ASR calibration for all, confirmations of the group, one run."""
import pytest

from eegstudio.ingest.channels import CORE_19
from eegstudio.pipeline import cards
from eegstudio.pipeline.group import GroupSession
from eegstudio.pipeline.session import Cancelled
from eegstudio.project import Project
from test_project import make_record


@pytest.fixture()
def project(tmp_path):
    recs = tmp_path / "records"
    make_record(recs, "E2", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:01:40", seed=3)
    make_record(recs, "E0", "eeg_only", 500, 100, "pat_a", "2025-01-01T08:00:00", seed=1)
    make_record(recs, "S1", "seeg_with_scalp", 1000, 60, "pat_a", "2025-01-03T10:00:00", names=[n for n in CORE_19 if n not in ("T5", "T6")] + ["T1"], seed=2, contacts=40)
    make_record(recs, "OO", "seeg_only", 1000, 60, "pat_a", "2025-01-01T09:00:00", names=["A1", "A2"], seed=5)
    return Project(recs, tmp_path / "work")


def test_records_are_in_time_order_and_sEEG_only_is_left_out(project):
    g = GroupSession(project, jobs=1)
    assert g.ids == ["E0", "E2", "S1"] and len(g) == 3
    assert "3 个记录" in g.info() and "500 / 1000 Hz" in g.info() and "2025-01-01 08:00" in g.info()


def test_one_table_for_all_and_an_edit_reaches_every_record(project):
    g = GroupSession(project, jobs=1)
    assert g.set_value("processing.highpass_hz", 1.0) == ""
    assert all(s.cfg["processing"]["highpass_hz"] == 1.0 for s in g.sessions)
    assert g.set_value("processing.highpass_hz", 99.0) != "" and all(s.cfg["processing"]["highpass_hz"] == 1.0 for s in g.sessions)  # refused: nothing moved anywhere
    g.set_switch("lp_decimate", False)
    assert all(not cards.is_enabled(s.cfg, "lp_decimate") for s in g.sessions)
    g.set_part("processing.notch_enabled", False)
    assert all(s.cfg["processing"]["notch_enabled"] is False for s in g.sessions)
    again = GroupSession(project, jobs=1)  # the tables are on disk, record by record
    assert all(s.cfg["processing"]["highpass_hz"] == 1.0 for s in again.sessions)
    g.reset()
    assert all(s.cfg["processing"]["highpass_hz"] == 0.5 for s in g.sessions)


def test_a_value_the_engine_cannot_use_is_an_error_that_blocks_running_for_all(project):
    g = GroupSession(project, jobs=1)
    assert g.set_value("processing.lowpass_pass_hz", 100.0) == ""  # inside the card range, but not below the stop band edge: the engine refuses the design
    errors = [i for i in g.issues() if i.level == "error"]
    assert errors and len({(i.card, i.text) for i in errors}) == len(errors)  # one message per problem and card, not one per record
    with pytest.raises(ValueError):
        g.run()
    with pytest.raises(ValueError):
        g.ensure_working()


def test_a_record_with_its_own_old_table_adopts_the_groups(project):
    first = GroupSession(project, jobs=1)
    first.sessions[2].set_value("processing.highpass_hz", 2.0)  # edited on its own earlier
    again = GroupSession(project, jobs=1)
    hp = {s.cfg["processing"]["highpass_hz"] for s in again.sessions}
    assert len(hp) == 1  # one table now


def test_work_state_is_the_combination_of_the_records(project):
    g = GroupSession(project, jobs=1)
    assert g.work_status()["qc"] == "none" and not g.work_ready() and g.working_fitted() is None and g.work_status()["total"] == 3
    assert g.ensure_working(allow_qc=False) is False  # the quiet refresh never starts the long scans
    assert g.ensure_working() is True and g.work_ready()
    f = g.working_fitted()
    assert list(f) == ["E0", "E2", "S1"] and f["S1"].fs == 1000.0 and f["E0"].config["processing"]["highpass_hz"] == 0.5
    g.set_value("quality.abs_max_uv", 1500.0)
    assert not g.work_ready() and g.working_fitted() is None  # all of them need the check again
    g.set_value("quality.abs_max_uv", 1000.0)


def test_parallel_workers_make_the_same_quality_checks(project):
    g = GroupSession(project, jobs=2)
    ticks = []
    assert g.ensure_working(progress=lambda f, label: ticks.append((f, label))) is True and g.work_ready()
    assert ticks and ticks[-1][0] == 1.0 and "质量检测 3/3" in ticks[-1][1]
    single = GroupSession(project, jobs=1)
    assert single.work_ready()  # what the workers stored is what a single session reads


def test_cancelling_the_work_stops_between_records(project):
    g = GroupSession(project, jobs=1)
    with pytest.raises(Cancelled):
        g.ensure_working(cancelled=lambda: True)
    assert not g.work_ready()


def test_confirmations_belong_to_the_group_and_its_records(project):
    g = GroupSession(project, jobs=1)
    with pytest.raises(ValueError, match="操作者"):
        g.confirm_step("qc_mask", "")
    with pytest.raises(ValueError, match="先预览"):
        g.confirm_step("qc_mask", "tester")
    g.ensure_working()
    row = g.confirm_step("qc_mask", "tester")
    assert row["records"] == 3 and g.step_confirmation("qc_mask")["by"] == "tester"
    g.set_value("processing.highpass_hz", 1.0)
    assert g.step_confirmation("qc_mask") is not None  # before the changed step
    g.confirm_step("hp_notch", "tester")
    g.set_value("processing.highpass_hz", 0.5)
    assert g.step_confirmation("hp_notch") is None
    g.confirm_step("hp_notch", "tester")
    assert GroupSession(project, jobs=1).step_confirmation("hp_notch") is not None
    other = GroupSession(project, ids=["E0", "E2"], jobs=1)  # another set of records: not the same confirmation
    assert other.step_confirmation("hp_notch") is None


def test_run_processes_every_record_and_the_checks_are_merged(project):
    g = GroupSession(project, jobs=2)
    assert g.state() == "none" and g.counts()["total"] == 3
    ticks = []
    info = g.run(progress=lambda f, label: ticks.append(label))
    assert info["records"] == 3 and info["failed"] == [] and g.state() == "fresh" and ticks[-1] == "完成"
    assert g.counts() == dict(total=3, fresh=3, none=0, stale=0)
    items = g.items()
    assert items and all("|" not in i["id"] for i in items)
    qc_list = next(i for i in items if i["id"] == "qc.list")
    assert qc_list["status"] == "review" and "3" in qc_list["value"] and "E0" in qc_list["detail"] and "S1" in qc_list["detail"]
    assert g.pending() >= 1
    with pytest.raises(KeyError):
        g.confirm("nope", "tester")
    g.confirm("qc.list", "tester")
    again = next(i for i in g.items() if i["id"] == "qc.list")
    assert again["confirmed"] and again["by"] == "tester" and not again["needs"]
    info = g.run()
    assert info["records"] == 0  # nothing to do
    g.set_value("processing.highpass_hz", 1.0)
    assert g.state() == "stale"
    assert g.run()["records"] == 3 and g.state() == "fresh"


NEW_KEYS = {"repair": ["enabled"], "processing": ["highpass_enabled", "notch_enabled", "lowpass_enabled", "resample_enabled", "residual_enabled"]}


def strip_new_keys(work_root):
    """Make every saved table and result look like the ones an older version wrote (before steps could be left out)."""
    import json
    for f in list(work_root.rglob("config.json")) + list(work_root.rglob("fitted.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        cfg = d["config"] if "config" in d else d
        for section, keys in NEW_KEYS.items():
            for k in keys:
                cfg[section].pop(k, None)
        f.write_text(json.dumps(d), encoding="utf-8")


def test_a_workspace_of_an_older_version_opens_and_keeps_its_progress(project):
    g = GroupSession(project, jobs=1)
    g.run()
    g.ensure_working()
    g.confirm_step("qc_mask", "tester")
    strip_new_keys(project.work_root)
    again = GroupSession(Project(project.records_dir, project.work_root), jobs=1)  # used to fail with KeyError: 'enabled'
    assert again.state() == "fresh" and again.counts()["fresh"] == 3  # the old results are still valid for the old parameters
    assert again.step_confirmation("qc_mask") is not None and again.work_ready()
    assert cards.is_enabled(again.cfg, "repair") and cards.is_enabled(again.cfg, "lp_decimate")  # a missing switch means "as before"
    assert again.cfg["repair"]["enabled"] is True and again.cfg["processing"]["notch_enabled"] is True
    again.set_switch("repair", False)
    assert again.state() == "stale"
    assert again.run()["records"] == 3 and again.state() == "fresh"


def test_reopening_a_work_folder_keeps_state_checks_confirmations_and_decisions(project):
    from eegstudio.viewer_core.quality_view import QcOverride
    g = GroupSession(project, jobs=1)
    g.set_value("processing.highpass_hz", 1.0)
    g.sessions[1].save_overrides([QcOverride("add", "F3", 10.0, 20.0, by="tester")])
    g.run()
    g.confirm("qc.list", "tester")
    g.confirm_step("hp_notch", "tester")
    reopened = GroupSession(Project.for_workspace(project.work_root), jobs=1)  # a new process would do exactly this
    assert reopened.state() == "fresh" and reopened.cfg["processing"]["highpass_hz"] == 1.0
    assert next(i for i in reopened.items() if i["id"] == "qc.list")["confirmed"]
    assert reopened.step_confirmation("hp_notch")["by"] == "tester" and reopened.pending() == g.pending()
    assert [(o.channel, o.start) for o in reopened.sessions[1].overrides()] == [("F3", 10.0)]
    assert reopened.work_ready()  # the stored quality checks too


def test_the_parameter_table_can_be_exported_and_imported_into_another_work_folder(project, tmp_path):
    import json
    g = GroupSession(project, jobs=1)
    g.set_value("processing.highpass_hz", 1.0)
    g.set_switch("repair", False)
    g.set_part("processing.notch_enabled", False)
    g.set_switch("asr", True)
    g.set_value("repair.asr_calibration_seconds", 10)  # (the default 60 s would not fit the 60 s record: that refusal is tested below)
    f = tmp_path / "mine.json"
    g.export_params(f, "tester")
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert doc["format"] == "eegstudio_params_v1" and doc["by"] == "tester" and "channels" not in doc["config"]["processing"]  # the channel list belongs to the record
    other = Project(project.records_dir.parent / "records", tmp_path / "other_work")  # the same records, another work folder: nothing carried over
    h = GroupSession(other, jobs=1)
    assert h.cfg["processing"]["highpass_hz"] == 0.5
    res = h.import_params(f)
    assert res["error"] == "" and "processing.highpass_hz" in res["changed"] and res["ignored"] == []
    assert all(s.cfg["processing"]["highpass_hz"] == 1.0 and s.cfg["repair"]["enabled"] is False and s.cfg["processing"]["notch_enabled"] is False and s.cfg["repair"]["asr"] is True
               and s.cfg["processing"]["channels"] == s.names for s in h.sessions)
    assert GroupSession(other, jobs=1).cfg["processing"]["highpass_hz"] == 1.0  # and it is saved
    assert h.import_params(f)["changed"] == []  # the same file again changes nothing


def test_a_parameter_file_that_cannot_be_used_changes_nothing(project, tmp_path):
    import json
    g = GroupSession(project, jobs=1)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert "读不了" in g.import_params(bad)["error"]
    bad.write_text(json.dumps({"hello": 1}), encoding="utf-8")
    assert "不是参数文件" in g.import_params(bad)["error"]
    assert "读不了" in g.import_params(tmp_path / "missing.json")["error"]
    f = tmp_path / "p.json"
    g.export_params(f)
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["config"]["processing"]["lowpass_pass_hz"] = 100.0  # the engine refuses this design (not below the stop band)
    f.write_text(json.dumps(doc), encoding="utf-8")
    res = g.import_params(f)
    assert "不能用" in res["error"] and all(s.cfg["processing"]["lowpass_pass_hz"] == 40.0 for s in g.sessions)
    doc["config"]["processing"]["lowpass_pass_hz"] = 40.0
    doc["config"]["processing"]["future_option"] = 3  # from a newer version: ignored, said so, the rest is taken
    doc["config"]["unknown_section"] = {"a": 1}
    doc["config"]["processing"]["highpass_hz"] = "fast"  # wrong kind: ignored
    doc["config"]["quality"]["abs_max_uv"] = 1500
    f.write_text(json.dumps(doc), encoding="utf-8")
    res = g.import_params(f)
    assert res["error"] == "" and sorted(res["ignored"]) == ["processing.future_option", "processing.highpass_hz", "unknown_section"] and res["changed"] == ["quality.abs_max_uv"]
    assert all(s.cfg["quality"]["abs_max_uv"] == 1500 and s.cfg["processing"]["highpass_hz"] == 0.5 for s in g.sessions)


def test_a_single_record_session_has_the_same_import_and_export(project, tmp_path):
    s = project.open_session("E0")
    s.set_value("quality.abs_max_uv", 1200.0)
    s.export_params(tmp_path / "one.json")
    t = project.open_session("E2")
    res = t.import_params(tmp_path / "one.json")
    assert res["error"] == "" and t.cfg["quality"]["abs_max_uv"] == 1200.0


def test_the_single_record_use_of_the_application_works_through_worker_processes(project, tmp_path):
    """open_app on ONE record folder puts its work into one fixed folder: workers must find the same folder (the processing used to land elsewhere)."""
    fixed = tmp_path / "one_record_work"
    p = Project(project.records_dir, tmp_path / "root", only="E0", fixed_work=fixed)
    g = GroupSession(p, jobs=2)
    assert g.ids == ["E0"]
    assert g.run()["records"] == 1 and (fixed / "current.json").exists() and g.state() == "fresh"
    assert not (tmp_path / "root" / "E0").exists()
    g.set_value("processing.highpass_hz", 1.0)
    assert g.ensure_working(progress=lambda f, label: None) and (fixed / "work" / "qc.json").exists()


def test_a_step_is_run_for_all_records_in_workers_and_their_stages_are_kept(project):
    g = GroupSession(project, jobs=2)
    assert g.stage_state("hp_notch") == "none" and g.stage_counts("hp_notch") == dict(ran=0, total=3)
    ticks = []
    info = g.run_step("hp_notch", progress=lambda f, label: ticks.append(label))
    assert info["records"] == 3 and info["failed"] == [] and "运行到此步 3/3" in ticks[-1]
    assert g.stage_state("hp_notch") == "ran" and g.stage_state("repair") == "ran" and g.stage_state("lp_decimate") == "none"
    assert all(set(s.stage_files()) == {"S2", "S3"} for s in g.sessions)
    assert g.run_step("hp_notch")["records"] == 0  # nothing left to do
    g.set_value("processing.highpass_hz", 1.0)
    assert g.stage_state("hp_notch") == "stale"  # (kept for other parameters)
    assert g.stage_state("repair") == "ran"  # an earlier step is untouched
    g.sessions[0].run_step("hp_notch")  # one record on its own: now the group is "stale" (some ran), not "ran"
    assert g.stage_state("hp_notch") == "stale" and g.stage_counts("hp_notch")["ran"] == 1
    assert g.run_step("hp_notch")["records"] == 2  # only the records that need it
    assert g.stage_state("hp_notch") == "ran"


def test_the_first_and_last_step_of_the_group(project):
    g = GroupSession(project, jobs=2)
    g.run_step("qc_mask")
    assert g.work_ready() and g.stage_state("qc_mask") == "ran"
    g.run_step("residual")
    assert g.state() == "fresh" and g.stage_state("residual") == "ran"
    other = GroupSession(project, jobs=1)
    with pytest.raises(Cancelled):
        other.run_step("hp_notch", cancelled=lambda: True)
    assert other.stage_state("hp_notch") == "none"
