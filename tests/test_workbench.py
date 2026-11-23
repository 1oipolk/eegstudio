"""Step-by-step preprocessing without a window: the stored quality check and ASR calibration of the working parameters, their invalidation,
per-step confirmations that follow the parameters, and the final run that reuses the reviewed quality check."""
import pytest

from eegstudio.pipeline import cards, session as session_module
from eegstudio.pipeline.session import Cancelled, PrepSession
from test_session import FakeRecord


@pytest.fixture()
def s(tmp_path):
    return PrepSession(FakeRecord(), tmp_path / "work")


def test_nothing_is_ready_before_the_quality_check_ran(s):
    assert s.work_status() == dict(qc="none", asr="off", ready=False) and not s.work_ready() and s.working_fitted() is None
    assert s.ensure_working(allow_qc=False) is False and s.stored_qc() is None  # an automatic refresh never starts the long scan


def test_ensure_working_stores_the_qc_and_gives_a_fitted_state(s, tmp_path):
    assert s.ensure_working() is True
    f = s.working_fitted()
    assert f is not None and f.names == s.names and f.config == s.cfg and f.asr is None
    assert (s.work_dir / "qc.json").exists()
    assert PrepSession(FakeRecord(), tmp_path / "work").work_ready()  # survives a restart


def test_quality_parameters_invalidate_the_qc_later_ones_do_not(s):
    s.ensure_working()
    assert s.set_value("processing.highpass_hz", 1.0) == "" and s.work_ready()
    assert s.set_value("quality.abs_max_uv", 1500.0) == "" and not s.work_ready() and s.work_status()["qc"] == "none"
    assert s.ensure_working(allow_qc=False) is False


def test_asr_is_calibrated_for_the_configuration_and_redone_when_it_changes(s):
    s.ensure_working()
    s.set_switch("asr", True)
    assert s.work_status()["asr"] == "none" and not s.work_ready()  # ASR on, not calibrated yet
    assert s.ensure_working(allow_qc=False) is True and s.work_status()["asr"] in ("ok", "insufficient")
    f = s.working_fitted()
    assert (f.asr is not None) == (s.work_status()["asr"] == "ok")
    s.set_value("processing.highpass_hz", 1.0)
    assert s.work_status()["asr"] == "none" and s.work_status()["qc"] == "ok"  # earlier steps changed: recalibrate, no new scan
    s.set_switch("asr", False)
    assert s.work_status()["asr"] == "off" and s.work_ready()


def test_cancelling_the_quality_check_keeps_nothing(s):
    with pytest.raises(Cancelled):
        s.ensure_working(cancelled=lambda: True)
    assert s.stored_qc() is None


def test_invalid_parameters_refuse(s):
    s.cfg["processing"]["lowpass_pass_hz"] = 150.0
    with pytest.raises(ValueError):
        s.ensure_working()


def test_step_confirmations_follow_the_parameters(s):
    with pytest.raises(ValueError, match="操作者"):
        s.confirm_step("qc_mask", " ")
    with pytest.raises(ValueError, match="先预览"):
        s.confirm_step("qc_mask", "tester")
    s.ensure_working()
    for card in ("qc_mask", "repair", "hp_notch"):
        row = s.confirm_step(card, "tester")
        assert row["by"] == "tester" and row["enabled"] and s.step_confirmation(card)["sig"] == cards.signature(s.cfg, card)
    s.set_value("processing.highpass_hz", 1.0)
    assert s.step_confirmation("qc_mask") and s.step_confirmation("repair")  # before the changed step: still what was looked at
    assert s.step_confirmation("hp_notch") is None  # the changed step and everything after it must be looked at again
    s.set_value("quality.abs_max_uv", 1500.0)
    assert s.step_confirmation("qc_mask") is None and s.step_confirmation("repair") is None
    s.set_value("quality.abs_max_uv", 200.0 + 0)  # back to a former value: the earlier confirmation holds again (it was about those values)
    assert s.step_rows() and all(r["by"] == "tester" for r in s.step_rows())


def test_a_step_left_out_can_be_confirmed_without_a_preview_and_the_choice_is_recorded(s):
    s.set_switch("lp_decimate", False)
    row = s.confirm_step("lp_decimate", "tester")
    assert row["enabled"] is False and s.step_confirmation("lp_decimate")
    s.set_switch("lp_decimate", True)
    assert s.step_confirmation("lp_decimate") is None


def test_the_run_uses_the_reviewed_quality_check_and_stores_its_own(s, monkeypatch):
    scans = []
    real = session_module.fit_qc
    monkeypatch.setattr(session_module, "fit_qc", lambda *a, **k: (scans.append(1), real(*a, **k))[1])
    s.run()
    assert len(scans) == 1 and s.stored_qc() is not None  # no quality check yet: the run makes it, and keeps it
    s.set_value("processing.highpass_hz", 1.0)
    s.run()
    assert len(scans) == 1  # later runs use it: no second scan
    s.set_value("quality.abs_max_uv", 1500.0)
    s.run()
    assert len(scans) == 2  # the quality parameters changed: scanned again


def test_a_stretch_marked_bad_by_hand_changes_what_the_pipeline_does(s):
    import numpy as np
    from eegstudio.viewer_core.quality_view import QcOverride
    s.set_value("repair.interpolate", False)  # (a zeroed stretch is the plain thing to look at; interpolation is on by default)
    s.ensure_working()
    plain = s.working_fitted()
    assert not any(m.get("reason") == "manual" for m in plain.masks)
    s.save_overrides([QcOverride("add", "F3", 20.0, 30.0, by="tester", note="hand")])
    f = s.working_fitted()
    manual = [m for m in f.masks if m.get("reason") == "manual"]
    assert [(m["channel"], m["start"], m["end"], m["status"]) for m in manual] == [("F3", 20.0, 30.0, "invalid")]
    assert any(m["channel"] == "F3" and m["start"] <= 20.0 and m["end"] >= 30.0 for m in f.calibration)  # and ASR does not learn from it
    s.run()
    assert s.state() == "fresh"
    res = np.load(s.result_dir / "processed.npy", mmap_mode="r")
    i = s.names.index("F3")
    assert np.abs(np.asarray(res[i, int(22 * 250):int(28 * 250)])).max() < 1e-3  # the stretch is quarantined (zeroed) in the result
    assert any(m.get("reason") == "manual" for m in s.stored_fitted().masks)
    s.save_overrides([])
    assert s.state() == "stale"  # the decision was taken back: the result is out of date
    s.save_overrides([QcOverride("dismiss", "F3", 20.0, 30.0, by="tester")])
    assert s.state() == "stale"
    s.run()
    assert s.state() == "fresh"


def test_a_step_can_be_run_over_the_whole_record_and_its_stage_is_kept_while_it_is_current(s):
    import numpy as np
    assert [s.stage_state(c) for c in ("repair", "hp_notch", "lp_decimate")] == ["none"] * 3
    info = s.run_step("hp_notch")
    assert info["seconds"] >= 0 and s.stage_state("repair") == "ran" and s.stage_state("hp_notch") == "ran"  # the steps on the way are kept too
    assert s.stage_state("lp_decimate") == "none" and set(s.stage_files()) == {"S2", "S3"}
    with np.load(s.stage_files()["S3"]) as z:
        assert int(z["samples"]) == s.record.samples and z["lo0"].shape[0] == len(s.names)
    # a parameter of a LATER step does not touch what was kept; one of the step itself (or an earlier one) does
    s.set_value("processing.lowpass_pass_hz", 30.0)
    assert s.stage_state("hp_notch") == "ran"
    s.set_value("processing.highpass_hz", 1.0)
    assert s.stage_state("hp_notch") == "stale" and s.stage_state("repair") == "ran" and set(s.stage_files()) == {"S2"}
    s.set_value("processing.highpass_hz", 0.5)
    assert s.stage_state("hp_notch") == "ran"  # back to the values it was run with
    # the quality masks and the person's decisions are part of what a stage depends on
    from eegstudio.viewer_core.quality_view import QcOverride
    s.save_overrides([QcOverride("add", "F3", 20.0, 30.0, by="tester")])
    assert s.stage_state("hp_notch") == "stale" and s.stage_state("repair") == "stale"
    s.run_step("lp_decimate")
    assert s.stage_state("lp_decimate") == "ran" and set(s.stage_files()) == {"S2", "S3", "S6"}
    with np.load(s.stage_files()["S6"]) as z:
        assert int(z["samples"]) == (s.record.samples + 1) // 2


def test_first_and_last_steps_and_a_step_that_is_left_out(s):
    s.set_switch("repair", False)
    assert s.run_step("repair").get("skipped") is True and s.stage_state("repair") == "ran" and s.stage_files() == {}
    s.set_switch("repair", True)
    assert s.stage_state("repair") == "stale"  # it was "run" while it was off: with it on that no longer holds
    assert s.run_step("qc_mask")["seconds"] >= 0 and s.work_ready() and s.stage_state("qc_mask") == "ran"
    s.run_step("residual")  # the last step is the whole run
    assert s.state() == "fresh" and s.stage_state("residual") == "ran"
    assert {"S2", "S3", "S6"} <= {p.stem for p in (s.result_dir / "stages").iterdir()}  # and the run keeps every stage with its result


def test_cancelling_a_step_run_keeps_nothing(s):
    with pytest.raises(Cancelled):
        s.run_step("hp_notch", cancelled=lambda: True)
    assert s.stage_state("hp_notch") == "none" and s.stage_files() == {}
