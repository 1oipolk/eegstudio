"""The application's one window without a window: EEG and sEEG side by side. Which recording is open, which branch the shared viewer / labelling / timeline show, the recordings table with
both branches, taking a recording into one branch only, and the label set that is the recording's in both."""
import time

import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.app import build_app  # noqa: E402
from seegfile import contact_names, write_seeg_record  # noqa: E402
from test_project import make_record  # noqa: E402

NAMES = contact_names()


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def wait(cond, seconds=60):
    t = time.time()
    while time.time() - t < seconds:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def settle(parts):
    assert wait(lambda: not parts["timeline"].busy, 120)
    QCoreApplication.processEvents()


@pytest.fixture()
def app(tmp_path):
    w = tmp_path / "work"
    make_record(w / "records", "E0", "eeg_only", 500, 60, "pat_a", "2025-01-01T08:00:00", seed=3)  # before the implant: scalp only
    make_record(w / "records", "S1", "seeg_with_scalp", 1000, 60, "pat_a", "2025-01-01T10:00:00", seed=2)  # both branches, one clock
    write_seeg_record(w / "records_seeg", "S1", fs=1000.0, seconds=60, names=NAMES, start_local="2025-01-01T10:00:00")
    write_seeg_record(w / "records_seeg", "S2", fs=1000.0, seconds=60, names=NAMES, start_local="2025-01-01T11:00:00")  # sEEG only
    parts = build_app(str(w / "records"), str(w), "tester")
    yield parts
    parts["seeg"].wait_idle(20000)
    parts["timeline"].invalidate()
    wait(lambda: not parts["timeline"].busy, 60)


def row(parts, rid):
    return next(r for r in parts["shell"].recordings if r["id"] == rid)


def test_the_table_has_every_recording_with_the_branches_it_has(app):
    sh = app["shell"]
    assert [r["id"] for r in sh.recordings] == ["S1", "S2", "E0"] or {r["id"] for r in sh.recordings} == {"E0", "S1", "S2"}
    e0, s1, s2 = row(app, "E0"), row(app, "S1"), row(app, "S2")
    assert (e0["hasEeg"], e0["hasSeeg"]) == (True, False) and (s1["hasEeg"], s1["hasSeeg"]) == (True, True) and (s2["hasEeg"], s2["hasSeeg"]) == (False, True)
    assert s1["pairable"] and not e0["pairable"] and not s2["pairable"] and s1["aligned"]
    assert "植入前" in e0["pairReason"] and s1["typeName"] == "sEEG文件·头皮导联" and s2["typeName"] == "仅sEEG"
    assert sh.branch == "eeg" and sh.current == "E0"


def test_the_branch_chips_say_what_is_there_and_why_not(app):
    sh = app["shell"]
    chips = {c["key"]: c for c in sh.chips}
    assert chips["eeg"]["ok"] and chips["eeg"]["active"] and not chips["seeg"]["ok"] and "植入前" in chips["seeg"]["reason"]  # E0 has no contacts
    sh.setBranch("seeg")  # refused with the reason
    assert sh.branch == "eeg" and "植入前" in sh.message
    sh.openRecording("S1")
    settle(app)
    assert all(c["ok"] for c in sh.chips) and sh.pairable and sh.pairReason == ""


def test_the_viewer_shows_the_branch_and_comes_back_to_the_other(app):
    sh, be = app["shell"], app["backend"]
    sh.openRecording("S1")
    settle(app)
    eeg_names = list(be.vm.names)
    assert not be.seegMode and "Fp1" in eeg_names and app["labels"].branchName == "eeg"
    sh.setBranch("seeg")
    settle(app)
    assert sh.branch == "seeg" and be.seegMode and be.vm.names[:2] == ["A'1", "A'2"] and [s["key"] for s in be.steps][:2] == ["S0", "S1"] and app["labels"].branchName == "seeg"
    assert be.vm.timeline.segment("S1") is not None and be.vm.timeline.segment("S2") is not None  # the patient's sEEG recordings on one timeline
    sh.setBranch("eeg")
    settle(app)
    assert sh.branch == "eeg" and not be.seegMode and "Fp1" in be.vm.names and be.vm.timeline.segment("E0") is not None and app["labels"].branchName == "eeg"


def test_opening_a_recording_that_only_one_branch_has_moves_the_window_to_that_branch(app):
    sh, be = app["shell"], app["backend"]
    sh.openRecording("S2")  # sEEG only, while the window is on EEG
    settle(app)
    assert sh.branch == "seeg" and sh.current == "S2" and app["seeg"].currentId == "S2" and be.seegMode
    chips = {c["key"]: c for c in sh.chips}
    assert not chips["eeg"]["ok"] and "只有 sEEG" in chips["eeg"]["reason"]
    sh.openRecording("E0")  # scalp only, while the window is on sEEG
    settle(app)
    assert sh.branch == "eeg" and sh.current == "E0" and not be.seegMode and app["projects"].current == "E0"


def test_a_recording_can_be_left_out_of_a_branch(app):
    sh = app["shell"]
    sh.openRecording("S1")
    settle(app)
    sh.setUse("S1", "seeg", False)
    assert not row(app, "S1")["useSeeg"] and not row(app, "S1")["pairable"] and "sEEG 没开" in row(app, "S1")["pairReason"]
    assert "S1" not in [r["id"] for r in app["seeg"].records] and [c["ok"] for c in sh.chips] == [True, False] and not sh.pairable
    sh.setUse("S1", "eeg", False)  # the last branch stays
    assert row(app, "S1")["useEeg"] and "至少" in sh.message
    sh.setUse("S1", "seeg", True)
    assert "S1" in [r["id"] for r in app["seeg"].records] and sh.pairable
    sh.setUse("S1", "eeg", False)  # EEG out: the EEG branch no longer lists it, the window moves to sEEG
    settle(app)
    assert "S1" not in [e.id for e in app["get_project"]().entries()] and sh.branch == "seeg" and not row(app, "S1")["useEeg"] and row(app, "S1")["hasEeg"]
    sh.setUse("S1", "eeg", True)
    assert "S1" in [e.id for e in app["get_project"]().entries()]


def test_the_label_set_is_the_recordings_in_both_branches_and_both_needs_both_branches(app):
    sh, labels = app["shell"], app["labels"]
    sh.openRecording("S1")
    settle(app)
    sh.setBranch("seeg")
    settle(app)
    labels.store.add_manual(10.0, 14.0, "seen on the contacts")  # a new event made while the sEEG branch is shown
    labels._changed()
    final = labels.finals[0]
    assert final["modality"] == "seeg" and final["modalityName"] == "sEEG" and final["canBoth"] is True
    sh.setBranch("eeg")
    settle(app)
    assert [f["modality"] for f in labels.finals if f["record"] == "S1"] == ["seeg"]  # the same event is there in the EEG branch's view of the label set
    labels._selected = labels.finals[0]["id"]
    labels.setSelectedModality("both")
    assert [f["modality"] for f in labels.finals] == ["both"] and "两者" in labels.message
    labels.store.undo()
    labels._changed()
    assert [f["modality"] for f in labels.finals] == ["seeg"]
    labels.setSelectedModality("both")
    sh.setUse("S1", "seeg", False)  # one branch only: 'both' is not offered, and an event that was 'both' stays what it is
    labels._changed()
    f = next(f for f in labels.finals)
    assert f["canBoth"] is False and "sEEG 没开" in f["bothReason"]
    labels.setSelectedModality("eeg")
    labels.setSelectedModality("both")
    assert "不能改成“两者”" in labels.message and next(f for f in labels.finals)["modality"] == "eeg"


def test_no_detector_in_the_seeg_branch(app):
    sh, labels = app["shell"], app["labels"]
    sh.openRecording("S1")
    settle(app)
    sh.setBranch("seeg")
    settle(app)
    labels.startScan("all")
    assert "没有可用的自动检测模型" in labels.message and not labels.scanning


def test_a_seeg_run_while_the_viewer_shows_eeg_does_not_touch_the_viewer(app):
    sh, be, seeg = app["shell"], app["backend"], app["seeg"]
    sh.openRecording("S1")
    settle(app)
    vm = be.vm
    seeg.setParam("outFs", 250.0)
    seeg.setParam("lowpass", 100.0)
    seeg.run()  # the sEEG backend is busy; the viewer shows the EEG branch
    assert wait(lambda: seeg.busy == "", 120) and seeg.resultName == "最新"
    assert be.vm is vm and not be.seegMode and sh.branch == "eeg"
    sh.setBranch("seeg")
    settle(app)
    assert "S2" in [s["key"] for s in be.steps]  # the result is there when the window goes to the sEEG branch


def test_the_seeg_branch_marks_are_per_recording_decisions_and_survive_a_switch(app):
    from eegstudio.viewer_core.quality_view import QcOverride
    sh, be = app["shell"], app["backend"]
    sh.openRecording("S1")
    settle(app)
    sh.setBranch("seeg")
    settle(app)
    be.overrides.append(QcOverride("add", "A'1", 5.0, 6.0, by="tester"))
    be._overrides_changed()  # (what the viewer does when the person marks a span)
    assert [o.channel for o in app["seeg"].session.overrides()] == ["A'1"]
    sh.setBranch("eeg")
    settle(app)
    sh.setBranch("seeg")
    settle(app)
    assert any(m["channel"] == "A'1" and m["reason"] == "manual" for m in be.vm.masks_raw)


def test_start_on_the_seeg_branch(tmp_path):
    w = tmp_path / "work"
    make_record(w / "records", "S1", "seeg_with_scalp", 1000, 60, "pat_a", "2025-01-01T10:00:00", seed=2)
    write_seeg_record(w / "records_seeg", "S1", fs=1000.0, seconds=60, names=NAMES, start_local="2025-01-01T10:00:00")
    parts = build_app(str(w / "records"), str(w), "tester", branch="seeg")
    try:
        settle(parts)
        assert parts["shell"].branch == "seeg" and parts["backend"].seegMode and parts["backend"].vm.names[0] == "A'1"
    finally:
        parts["seeg"].wait_idle(20000)
