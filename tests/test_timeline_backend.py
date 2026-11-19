"""The Qt side of the timeline without a window: loading on a worker, the list of marks, picking a mark, the guards of what is not done on a timeline."""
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
    # the viewer starts on a single record's state (here: the same builder's vm is not used; a one-record viewer is enough)
    from eegstudio.ui.app import build_raw_state
    from eegstudio.ingest.scalp_record import ScalpRecord
    rec = ScalpRecord(project.entry("E0").path)
    vm, steps = build_raw_state(rec, project.work_dir("E0") / "viewer_cache", labels=[])
    be = ViewerBackend(vm, steps)
    applied, left = [], []

    def apply(res):
        be.rebind(res["vm"], res["steps"], [], None)
        be.set_scope("timeline")
        applied.append(res)

    tb = TimelineBackend(be, lambda progress, cancelled: build_timeline_state(project, "E0", progress, cancelled), apply, lambda rid, t, mark: left.append((rid, t, mark)), lambda: "E0")
    return be, tb, applied, left, first


def test_loading_runs_on_a_worker_and_the_state_is_applied(rig):
    be, tb, applied, left, _ = rig
    assert be.scope == "record" and be.timelineInfo["records"] == 1
    tb.enter()
    assert tb.busy
    assert wait(lambda: not tb.busy) and len(applied) == 1 and be.scope == "timeline"
    assert be.timelineInfo["records"] == 3 and "3 个记录" in tb.message and "30 秒" in tb.message
    assert [r["id"] for r in tb.records] == ["E0", "E2", "S1"] and tb.records[1]["offset"] == pytest.approx(100.0)
    tb.enter()  # already there: nothing happens
    assert not tb.busy and len(applied) == 1


def test_the_list_of_marks_has_clock_times_and_filters(rig):
    be, tb, applied, left, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    assert tb.markTotal == len(tb.marks) > 0 and all(m["clock"] for m in tb.marks) and tb.marks[0]["clock"].startswith("01-01 08:0")
    tb.setSearch("E2")
    assert tb.marks and all(m["record"] == "E2" for m in tb.marks)
    tb.setSearch("zzz")
    assert tb.marks == []
    tb.setSearch("")
    tb.setOnlyImportant(True)
    assert tb.marks and all(m["category"] in ("onset", "end", "start", "clinical", "final") for m in tb.marks) and len(tb.marks) <= tb.markTotal


def test_picking_a_mark_asks_for_its_record_at_its_moment(rig):
    be, tb, applied, left, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    got = []
    be.openRecordAt.connect(lambda rid, t, mark: got.append((rid, t, mark)))
    m = next(m for m in tb.marks if m["record"] == "E2" and m["category"] == "onset")
    tb.openMark(m["id"])
    assert got == [("E2", 20.0, m["id"].split("|", 1)[1])]
    be.pickMark("nonsense")  # unknown ids are ignored, nothing is raised inside a slot
    be.pickMark("E2|nope")
    assert len(got) == 1
    be.vm.jump_to(0.0, span=40.0)  # (a window as wide as the whole timeline cannot be centred on anything)
    tb.jumpMark(m["id"])
    assert be.vm.cursor == pytest.approx(m["time"]) and abs((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 - m["time"]) < 1e-6


def test_decisions_are_refused_on_the_timeline_except_marking_bad_stretches(rig):
    be, tb, applied, left, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    assert be.timeline_blocked("x") is True and "单个记录" in be._status
    be.set_scope("record")
    assert be.timeline_blocked("x") is False
    be.set_scope("timeline")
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
    assert be.addBadFromSelection("*") is True and len(be.overrides) == 1 + len(be.vm.names)  # every channel for the selected stretch
    be.undoOverride(0)
    assert len(be.overrides) == len(be.vm.names)  # the first decision is gone, the 17 of the second remain
    be.undoOverride(99)  # no such decision: nothing happens
    assert be.addBadFromSelection("nonsense") is False


def test_jumping_by_clock_and_record_from_the_backend(rig):
    be, tb, applied, left, _ = rig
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


def test_leaving_the_timeline_goes_through_the_application(rig):
    be, tb, applied, left, _ = rig
    tb.leaveToRecord()
    assert left == []  # not on a timeline: nothing to leave
    tb.enter()
    assert wait(lambda: not tb.busy)
    tb.leaveToRecord()
    assert left == [(None, None, "")]
    tb.clear()
    assert tb.marks == [] and tb.records == [] and tb.message == ""


def test_cancelling_a_load_changes_nothing(rig):
    be, tb, applied, left, _ = rig
    tb.enter()
    tb.cancel()
    assert wait(lambda: not tb.busy)
    if applied:  # a very fast load may finish before the cancel is seen: then it is simply there
        assert be.scope == "timeline"
    else:
        assert tb.message == "已取消" and be.scope == "record"


def test_a_timeline_that_was_being_built_when_the_person_went_elsewhere_is_dropped(rig):
    be, tb, applied, left, _ = rig
    tb.refresh()
    assert tb.busy
    tb.invalidate()  # e.g. a record was opened meanwhile
    assert wait(lambda: not tb.busy) and applied == [] and be.scope == "record"
    tb.refresh()  # a new request after that is honoured
    assert wait(lambda: not tb.busy) and len(applied) == 1 and be.scope == "timeline"


def test_a_span_inside_one_record_may_be_analysed_or_labelled_from_the_timeline(rig):
    be, tb, applied, left, _ = rig
    tb.enter()
    assert wait(lambda: not tb.busy)
    tl = be.vm.timeline
    e0, e2 = tl.segment("E0"), tl.segment("E2")
    be.vm.set_selection(e0.offset + 10.0, e0.offset + 30.0)
    assert be.span_record().id == "E0" and be.timeline_blocked("频谱分析", span_ok=True) is False
    assert be.timeline_blocked("起草标签") is True  # (decisions still need the record: asked for by name)
    got = []
    be.recordActionRequested.connect(got.append)
    be.request_record_action("draft")
    assert got == ["draft"]  # the application opens the record that holds the box and drafts there
    be.vm.set_selection(e0.end - 5.0, e2.offset + 5.0)  # across the boundary of two records
    assert be.span_record() is None and be.timeline_blocked("频谱分析", span_ok=True) is True and "跨了记录边界" in be._status
    be.request_record_action("draft")
    assert got == ["draft"]
    be.vm.set_selection(None)
    be.vm.jump_to(e0.offset + 50.0, span=20.0)
    assert be.span_record().id == "E0"  # no selection: the view decides
