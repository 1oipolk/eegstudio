"""The Qt side of the timeline without a window: loading on a worker, the record list, jumping, marking bad stretches and the one guard left on the timeline
(an analysis needs a span inside one record)."""
import time

import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.project import Project, batch_process  # noqa: E402
from eegstudio.ui.timeline_backend import TimelineBackend  # noqa: E402
from eegstudio.ui.timeline_state import build_timeline_state  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from test_project import make_record  # noqa: E402
from test_timeline_state import project  # noqa: E402,F401  (the fixture)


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


@pytest.fixture()
def rig(project):
    first = build_timeline_state(project, "E0")
    # the viewer starts on a single record's state (until the timeline is built)
    from eegstudio.ui.app import build_raw_state
    from eegstudio.ingest.scalp_record import ScalpRecord
    rec = ScalpRecord(project.entry("E0").path)
    vm, steps = build_raw_state(rec, project.work_dir("E0") / "viewer_cache", labels=[])
    be = ViewerBackend(vm, steps)
    applied = []

    def apply(res):
        be.rebind(res["vm"], res["steps"], [], None)
        be.set_scope("timeline")
        applied.append(res)

    tb = TimelineBackend(be, lambda progress, cancelled: build_timeline_state(project, "E0", progress, cancelled), apply, lambda: "E0")
    return be, tb, applied, first


def test_loading_runs_on_a_worker_and_the_state_is_applied(rig):
    be, tb, applied, _ = rig
    assert be.scope == "record" and be.timelineInfo["records"] == 1
    tb.enter()
    assert tb.busy
    assert wait(lambda: not tb.busy) and len(applied) == 1 and be.scope == "timeline"
    assert be.timelineInfo["records"] == 3 and "3 个记录" in tb.message and "30 秒" in tb.message
    tb.enter()  # already there: nothing happens
    assert not tb.busy and len(applied) == 1


def test_the_record_list_follows_the_view_and_jumps(rig):
    be, tb, applied, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    recs = be.recordList
    assert [r["id"] for r in recs] == ["E0", "E2", "S1"] and recs[0]["clock"].startswith("01-01 08:0") and "h" in recs[0]["text"]
    be.vm.jump_to(10.0, span=20.0)
    assert be.recordIndex == 0
    be.jumpToRecordIndex(2)
    tl = be.vm.timeline
    assert be.recordIndex == 2 and tl.locate((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2)[0].id == "S1"
    be.jumpToRecordIndex(99)  # no such record: nothing happens
    assert be.recordIndex == 2


def test_marking_bad_stretches_on_the_timeline(rig):
    be, tb, applied, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    saved = []
    be.on_overrides = lambda o: saved.append(list(o))
    be.vm.set_selection(10.0, 20.0)
    assert be.addBadFromSelection("Fp1") is False and "操作者" in be._status  # no name, no decision
    be._operator = "tester"
    changed = []
    be.overridesChanged.connect(lambda: changed.append(1))
    assert be.addBadFromSelection("Fp1") is True and len(be.overrides) == 1 and saved and changed == [1]
    assert any(m["channel"] == "Fp1" and m["status"] == "invalid" and m["reason"] == "manual" for m in be.vm.masks_raw)
    assert [r["what"] for r in be.overridesList] == ["标为坏段"] and be.overridesList[0]["channel"] == "Fp1"
    assert be.selectionText.startswith("01-01 08:00:1") and "10.0 秒" in be.selectionText  # clock times, not seconds
    row = next(r for r in be.badList if r["channel"] == "Fp1" and r["reason"] == "manual")
    assert row["clock"].startswith("01-01 08:00:1") and row["record"] == "E0" and row["seconds"] == 10.0
    assert be.addBadFromSelection("*") is True and len(be.overrides) == 1 + len(be.vm.names)  # every channel for the selected stretch
    be.undoOverride(0)
    assert len(be.overrides) == len(be.vm.names)  # the first decision is gone, the 17 of the second remain
    be.undoOverride(99)  # no such decision: nothing happens
    assert be.addBadFromSelection("nonsense") is False


def test_jumping_by_clock_and_record_from_the_backend(rig):
    be, tb, applied, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    assert be.jumpClock("08:01:50") is True and be.vm.cursor == pytest.approx(110.0)
    assert be.jumpClock("23:59:59") is False and "没有记录覆盖" in be._status
    be.vm.jump_to(10.0, span=20.0)
    be.jumpRecord(1)
    assert be.vm.timeline.locate((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2)[0].id == "E2"
    be.jumpRecord(1)
    assert be.vm.timeline.locate((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2)[0].id == "S1"
    be.jumpRecord(1)
    assert "最后" in be._status


def test_cancelling_a_load_changes_nothing(rig):
    be, tb, applied, _ = rig
    tb.enter()
    tb.cancel()
    assert wait(lambda: not tb.busy)
    if applied:  # a very fast load may finish before the cancel is seen: then it is simply there
        assert be.scope == "timeline"
    else:
        assert tb.message == "已取消" and be.scope == "record"


def test_a_timeline_that_was_being_built_when_the_person_went_elsewhere_is_dropped(rig):
    be, tb, applied, _ = rig
    tb.refresh()
    assert tb.busy
    tb.invalidate()  # e.g. another workspace was opened meanwhile
    assert wait(lambda: not tb.busy) and applied == [] and be.scope == "record"
    tb.refresh()  # a new request after that is honoured
    assert wait(lambda: not tb.busy) and len(applied) == 1 and be.scope == "timeline"
    tb.clear()
    assert tb.message == ""


def test_an_analysis_needs_a_span_inside_one_record(rig):
    be, tb, applied, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    tl = be.vm.timeline
    e0, e2 = tl.segment("E0"), tl.segment("E2")
    be.vm.set_selection(e0.offset + 10.0, e0.offset + 30.0)
    assert be.span_record().id == "E0" and be.timeline_blocked("频谱分析") is False
    be.vm.set_selection(e0.end - 5.0, e2.offset + 5.0)  # across the boundary of two records
    assert be.span_record() is None and be.timeline_blocked("频谱分析") is True and "跨了记录边界" in be._status
    be.vm.set_selection(None)
    be.vm.jump_to(e0.offset + 50.0, span=20.0)
    assert be.span_record().id == "E0"  # no selection: the view decides
