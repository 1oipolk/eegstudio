"""LabelBackend without a window: rules errors become messages, the viewer shows the store's tracks, threshold re-filtering, restoring the last scan."""
import json

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.detectors.base import Detection  # noqa: E402
from eegstudio.detectors.scan import ScanResult  # noqa: E402
from eegstudio.labels.store import LabelStore  # noqa: E402
from eegstudio.ui.label_backend import LabelBackend, fmt_time, parse_time  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from eegstudio.viewer_core.source import ArraySource  # noqa: E402
from eegstudio.viewer_core.viewmodel import ViewModel  # noqa: E402

CH = ["Fp1", "F3", "C3"]
LOG = [dict(text="seizure", time_seconds=100.0), dict(text="epc", time_seconds=140.0), dict(text="Ss", time_seconds=300.0), dict(text="end", time_seconds=400.0), dict(text="end", time_seconds=410.0)]


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def make(tmp_path, operator="tester"):
    x = np.zeros((3, 250 * 600), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 600.0)
    viewer = ViewerBackend(vm, [("S0", "原始")])
    store = LabelStore(tmp_path / "labels", 600.0, LOG, grid=0.004)
    return LabelBackend(viewer, store, "rec", "scalp", None, tmp_path / "det", operator), viewer


def test_time_parsing_and_formatting():
    assert parse_time("1:02:03.5") == 3723.5 and parse_time("02:03") == 123.0 and parse_time("45.25") == 45.25 and parse_time("  ") is None
    assert fmt_time(3723.5) == "01:02:03.5" and fmt_time(None) == ""
    with pytest.raises(Exception, match="时间格式"):
        parse_time("a:b")
    with pytest.raises(Exception, match="负"):
        parse_time("-5")


def test_viewer_shows_the_store_tracks_and_selection(tmp_path):
    lb, viewer = make(tmp_path)
    assert sorted((l.start, l.end, l.kind) for l in viewer.vm.labels) == [(100.0, 140.0, "span"), (300.0, None, "start"), (400.0, None, "end"), (410.0, None, "end")]
    assert all(l.track == "doctor" and l.status == "pending" for l in viewer.vm.labels)
    end_only = [l for l in viewer.vm.labels if l.kind == "end"]
    assert len(end_only) == 2 and all(l.end is None for l in end_only)  # end-only flags are drawn at their time
    cid = lb.queue[0]["id"]
    lb.select(cid)
    assert lb.selected["id"] == cid and next(l for l in viewer.vm.labels if l.id == cid).selected
    assert lb.status.startswith("未知") and lb.pending == 4


def test_rules_errors_become_messages_not_exceptions(tmp_path):
    lb, _ = make(tmp_path, operator="")
    lb.select(lb.queue[0]["id"])
    lb.accept("", "", "")
    assert "操作者" in lb.message and lb.finals == []
    lb.operatorName = "tester"
    lb.accept("", "", "")
    assert len(lb.finals) == 1 and lb.status.startswith("有发作")
    lb.accept("", "", "")  # accepting twice
    assert "已经接受" in lb.message
    lb.select(lb.queue[0]["id"])
    lb.accept("00:99", "", "")  # nonsense time: a message, not a crash
    lb.accept("abc", "", "")
    assert "时间格式" in lb.message
    lb.select("nope")
    lb.reject("")
    assert "没有这个候选" in lb.message


def test_accept_with_typed_boundaries_and_undo(tmp_path):
    lb, viewer = make(tmp_path)
    first = lb.queue[0]
    lb.select(first["id"])
    lb.accept("00:01:41.0", "00:02:19.5", "careful")
    f = lb.store.finals()[0]
    assert (f["start"], f["end"], f["note"]) == (101.0, 139.5, "careful")
    assert any(l.track == "final" and l.start == 101.0 for l in viewer.vm.labels)
    assert lb.canUndo
    lb.undo()
    assert lb.finals == [] and lb.canRedo and "已撤销" in lb.message
    lb.redo()
    assert len(lb.finals) == 1


def test_draft_from_the_viewer_selection_and_boundary_editing(tmp_path):
    lb, viewer = make(tmp_path)
    lb.draftFromSelection()
    assert "拖出" in lb.message
    viewer.vm.set_selection(200.0, 230.0)
    lb.draftFromSelection()
    sel = lb.selected
    assert sel["track"] == "manual" and sel["editable"] and sel["startText"] == "00:03:20.0" and viewer.vm.selection is None
    lb.nudge("end", 2.0)
    assert lb.selected["endText"] == "00:03:52.0"
    viewer.vm.set_cursor(231.0)
    lb.setBoundaryToCursor("end")
    assert lb.selected["endText"] == "00:03:51.0"
    lb.dragBoundary("start", -62.0, 620.0, 0)  # 62 px to the left of 620 px over the left pane's span: 10 % of 600 s
    assert lb.selected["startText"] == "00:02:20.0"
    lb.editSelected("00:03:21.0", "00:03:50.0")
    assert (lb.selected["startText"], lb.selected["endText"]) == ("00:03:21.0", "00:03:50.0")
    lb.select("man-0001")
    lb.accept("", "", "")
    assert lb.selected["track"] == "manual" and lb.finals[0]["id"].startswith("fin-")
    lb.nudge("end", 1.0)  # the draft is judged: only the final event can still move
    lb.select(lb.finals[0]["id"])
    lb.nudge("end", 1.0)
    assert lb.store.finals()[0]["end"] == pytest.approx(lb.store.finals()[0]["start"] + 30.0, abs=0.01)


def test_s_and_e_keys(tmp_path):
    lb, viewer = make(tmp_path)
    lb.flagAtCursor("start")
    assert "游标" in lb.message
    viewer.vm.set_cursor(50.0)
    lb.flagAtCursor("start")
    assert lb.store.draft_candidates()[0].end is None
    viewer.vm.set_cursor(70.0)
    lb.flagAtCursor("end")
    d = lb.store.draft_candidates()
    assert len(d) == 1 and (d[0].start, d[0].end) == (50.0, 70.0)
    viewer.vm.set_cursor(500.0)
    lb.flagAtCursor("end")  # no open start before it: an end-only flag
    assert [c.kind for c in lb.store.draft_candidates()].count("end") == 1


def test_pair_with_next_end_and_unpair(tmp_path):
    lb, _ = make(tmp_path)
    start = next(r for r in lb.queue if r["kind"] == "start" and r["startText"] == "00:05:00.0")
    lb.select(start["id"])
    lb.pairWithNextEnd()
    f = lb.store.finals()[0]
    assert (f["start"], f["end"], f["pairing"]) == (300.0, 400.0, "manual")
    lb.unpair(f["id"])
    assert sorted(x["kind"] for x in lb.store.finals()) == ["end", "start"]


def test_switches_review_and_model_auto(tmp_path):
    lb, _ = make(tmp_path)
    lb.setReviewComplete(True)
    assert not lb.reviewComplete and "待判读" in lb.message
    lb.setBlind(True)
    assert lb.blind
    lb.setBlind(False)
    lb.setModelAuto(True, 0.2)
    assert "阈值" in lb.message and not lb.auto["enabled"]
    lb.setModelAuto(True, 0.95)
    assert lb.auto["enabled"] and "自动判别 0 个" in lb.message
    assert any(a["text"] for a in lb.audit)


def fake_scan(tmp_path):
    folder = tmp_path / "det" / "eventnet_x"
    folder.mkdir(parents=True)
    meta = dict(key="eventnet_x", range=[0.0, 600.0], detector="EventNet", version="v", weights_hash="abcd")
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    dets = [Detection(200.0, 230.0, 0.9).to_json(), Detection(300.0, 330.0, 0.5).to_json(), Detection(500.0, 520.0, 0.3).to_json()]
    (folder / "chunk_0000.json").write_text(json.dumps(dict(range=[0, 600], detections=dets)), encoding="utf-8")
    (folder / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    return folder


def test_threshold_slider_refilters_stored_detections_and_the_scan_is_restored(tmp_path):
    from eegstudio.detectors.scan import load_cached
    folder = fake_scan(tmp_path)
    lb, viewer = make(tmp_path)
    assert lb.scanInfo == "还没有模型扫描结果"
    lb._scan = ("EventNet", load_cached(folder))
    lb.setThreshold(0.44)
    assert [round(c.score, 1) for c in lb.store.model_candidates] == [0.9, 0.5]
    assert sum(1 for r in lb.queue if r["track"] == "model") == 2 and any(l.track == "model" for l in viewer.vm.labels)
    lb.setThreshold(0.8)
    assert [round(c.score, 1) for c in lb.store.model_candidates] == [0.9]
    lb.setThreshold(0.2)
    assert len(lb.store.model_candidates) == 3
    c = lb.store.model_candidates[0]
    assert c.meta["detector"] == "EventNet" and c.meta["weights_hash"] == "abcd" and c.meta["threshold"] == 0.2
    (tmp_path / "det" / "last_scan.json").write_text(json.dumps(dict(folder=str(folder), threshold=0.44, min_channels=0)), encoding="utf-8")
    again, _ = make(tmp_path)
    assert len(again.store.model_candidates) == 2 and again.scanInfo.startswith("EventNet") and again.detector == "EventNet"
    lb.setDetector("DINO-EEG")
    assert lb.threshold == 0.37 and lb.minChannels == 1


def test_scan_needs_a_selection_for_the_selection_scope(tmp_path):
    lb, _ = make(tmp_path)
    lb.startScan("selection")
    assert "框选" in lb.message and not lb.scanning
