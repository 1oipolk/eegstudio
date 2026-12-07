"""The sEEG branch in the application's one window (no window shown): the viewer state follows the records, the stored results and the person's decisions; labels per record."""
import time

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.app import build_app  # noqa: E402
from eegstudio.ui.seeg_binding import PLACEHOLDER  # noqa: E402
from seegfile import contact_names, write_seeg_record  # noqa: E402

NAMES = contact_names()
FS = 1000.0
LOG = [dict(text="REC START", time_seconds=0.0), dict(text="Sezure--on", time_seconds=20.0)]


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


def settle_down(p):
    """Nothing may still run when the objects go: a thread that reports to a deleted object aborts the process."""
    p["seeg"].wait_idle(20000)
    p["timeline"].invalidate()
    wait(lambda: not p["timeline"].busy, 60)
    QCoreApplication.processEvents()


@pytest.fixture()
def parts(tmp_path):
    rng = np.random.default_rng(1)
    n = int(FS * 60)
    for k, (rid, start) in enumerate((("R1", "2026-01-01T10:00:00"), ("R2", "2026-01-01T10:10:00"))):
        sig = 40 * rng.standard_normal((len(NAMES), n)) + 20 * np.sin(2 * np.pi * 9 * np.arange(n) / FS)
        write_seeg_record(tmp_path / "work" / "records_seeg", rid, fs=FS, seconds=60, signal_uv=sig, names=NAMES, start_local=start, log=LOG, seed=k)
    (tmp_path / "work" / "records").mkdir(parents=True, exist_ok=True)  # (no scalp records: the window opens on the sEEG branch)
    parts = build_app(str(tmp_path / "work" / "records"), str(tmp_path / "work"), operator="tester", branch="seeg")
    yield parts
    settle_down(parts)


def timeline_ready(p):
    p["timeline"].refresh()
    assert wait(lambda: not p["timeline"].busy)
    return p["backend"].vm


def test_the_viewer_shows_the_patients_records_on_one_timeline(parts):
    vm0 = parts["backend"].vm
    assert vm0.names == NAMES and parts["backend"].seegMode and vm0.timeline.segments[0].id == "R1"  # first the single record
    vm = timeline_ready(parts)
    assert [s.id for s in vm.timeline.segments] == ["R1", "R2"] and parts["backend"].scope == "timeline" and vm.names == NAMES
    assert "2 个记录" in parts["timeline"].message
    # contacts of the viewer are grouped in shafts, a click shows one shaft only
    groups = parts["backend"].channelGroups
    assert [(g["name"], g["count"]) for g in groups] == [("A", 6), ("B", 5), ("H", 4)]
    parts["backend"].soloGroup("B")
    assert parts["backend"].vm.solo == {n for n in NAMES if n.startswith("B")} and [g["solo"] for g in parts["backend"].channelGroups] == [False, True, False]
    parts["backend"].soloGroup("")
    assert parts["backend"].vm.solo == set()
    parts["backend"].toggleGroupHidden("H")
    assert {n for n in NAMES if n.startswith("H")} <= parts["backend"].vm.hidden and parts["backend"].channelGroups[2]["hidden"]
    parts["backend"].toggleGroupHidden("H")
    assert not parts["backend"].vm.hidden


def test_labels_per_record_and_no_detector(parts):
    timeline_ready(parts)
    lab = parts["labels"]
    assert lab.store.__class__.__name__ == "GroupLabels"
    lab.startScan("all")
    assert "没有可用的自动检测模型" in lab.message
    # the doctor's seizure mark of each record is on the timeline as a line to look at (both records' LOG lines are there)
    assert sum(1 for i in lab.store.all_items() if "Sezure" in i["text"]) == 2


def test_removing_a_contact_and_processing_lets_go_of_the_old_result_and_shows_the_new_one(parts):
    """Through the step page (``seegPrep``): the table of the patient, the assessment (step ②), a contact listed and confirmed for removal (step ③), the run; the viewer
    lets go of the old result before the run and shows the new one after it."""
    seeg, sp = parts["seeg"], parts["seeg_prep"]
    sp.operatorName = "tester"
    assert sp.setParam("filter.out_fs", 250) == "" and sp.setParam("filter.lowpass_hz", 100) == ""
    sp.run()
    assert wait(lambda: not sp.running, 120) and sp.state == "fresh", sp.message
    vm = timeline_ready(parts)
    assert "S5" in vm.sources and vm.sources["S5"].reference == "bipolar" and "预览" not in vm.sources["S5"].label
    del vm  # (this test's own hold on the old state: the application's viewer lets go by itself)
    import gc
    gc.collect()
    sp.runStep("s_bad")
    assert wait(lambda: not sp.running, 120) and sp.session.assessment() is not None, sp.message
    seeg.toggleSelect("A'1")
    seeg.removeSelected()  # (ticked on the list of the step on screen, ②: in force when the step is confirmed)
    assert "A'1" in sp.proposed and sp.session.proposed_removed("bad") == ["A'1"] and sp.session.removed_in("R1") == []
    assert sp.confirmStep("s_bad") and sp.session.removed_in("R1") == ["A'1"]
    sp.run()
    assert wait(lambda: not sp.running, 120) and sp.state == "fresh" and "失败" not in sp.message, sp.message
    assert wait(lambda: not parts["timeline"].busy)
    vm2 = parts["backend"].vm
    assert "S5" in vm2.sources and "A'1-A'2" not in vm2.sources["S5"].names and "A'2-A'3" in vm2.sources["S5"].names
    # another record of the patient: the viewer goes to it on the same timeline
    seeg.open("R2")
    assert wait(lambda: not parts["timeline"].busy)
    seg = parts["backend"].vm.timeline.segment("R2")
    assert seg is not None and seg.offset <= (parts["backend"].vm.vp(0).t0 + parts["backend"].vm.vp(0).t1) / 2 <= seg.end


@pytest.fixture()
def empty(tmp_path):
    (tmp_path / "work" / "records").mkdir(parents=True)
    p = build_app(str(tmp_path / "work" / "records"), str(tmp_path / "work"), operator="")
    wait(lambda: not p["timeline"].busy, 60)
    yield p
    settle_down(p)


def test_without_records_a_placeholder_stands_in(empty):
    p = empty
    assert not p["seeg"].hasRecord and p["backend"].vm.timeline.segments[0].id == PLACEHOLDER and p["seeg"].records == []
    assert p["seeg"].contacts == []
    p["labels"].branch = "seeg"  # (on the EEG branch a scan would load the detector environment; here the question is only that nothing breaks without a record)
    p["labels"].startScan("all")
    assert "没有可用的自动检测模型" in p["labels"].message
