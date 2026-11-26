"""LabelBackend without a window: rules errors become messages, the viewer shows the store's tracks, threshold re-filtering, restoring the last scan.
One record on its own is a timeline of one: ids carry the record ("rec|..."), times are the record's (it has no clock)."""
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
    docs = [l for l in viewer.vm.labels if l.track == "doctor"]
    lines = [l for l in docs if l.kind == "line"]
    assert sorted((l.start, l.end, l.kind) for l in lines) == [(100.0, None, "line"), (140.0, None, "line"), (300.0, None, "line"), (400.0, None, "line"), (410.0, None, "line")]
    assert all(l.color and l.category in ("onset", "end") for l in lines)  # lines, coloured by category
    # the doctor's start-end pairs (within an hour) are blocks like the model's, and the "更多" switch takes them away
    assert [(l.start, l.end) for l in docs if l.kind == "span"] == [(100.0, 140.0)] and lb.doctorSpans is True
    lb.setDoctorSpans(False)
    assert not [l for l in viewer.vm.labels if l.track == "doctor" and l.kind == "span"] and lb.doctorSpans is False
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


def test_a_box_is_a_final_segment_at_once_its_times_can_be_edited_and_it_can_be_deleted(tmp_path):
    lb, viewer = make(tmp_path)
    lb.draftFromSelection()
    assert "拖出" in lb.message
    viewer.vm.set_selection(200.0, 230.0)
    lb.draftFromSelection()
    sel = lb.selected
    assert sel["track"] == "final" and sel["editable"] and sel["startText"] == "00:03:20.0" and viewer.vm.selection is None
    assert [r["id"] for r in lb.manualSegments] == [sel["id"]] and lb.store.finals()[0]["decision_source"] == "human"  # the person's segment IS the final label
    lb.nudge("end", 2.0)
    assert lb.selected["endText"] == "00:03:52.0"
    viewer.vm.set_cursor(231.0)
    lb.setBoundaryToCursor("end")
    assert lb.selected["endText"] == "00:03:51.0"
    n_audit = len(lb.audit)
    for _ in range(31):  # a drag is many mouse moves: 62 px to the left of 620 px over the left pane's span is 10 % of 600 s, 2 px at a time
        lb.dragBoundary("start", -2.0, 620.0, 0)
    assert lb.selected["startText"] == "00:03:20.0" and len(lb.audit) == n_audit  # the store has not been touched while the handle is held ...
    assert next(l for l in viewer.vm.labels if l.id == lb.selected["id"]).start == pytest.approx(140.0, abs=0.01)  # ... but the block is already drawn 60 s earlier
    lb.commitDrag()  # ... and gets one edit when it is let go
    assert lb.selected["startText"] == "00:02:20.0" and len(lb.audit) == n_audit + 1
    lb.commitDrag()  # (nothing is pending: no second edit)
    assert len(lb.audit) == n_audit + 1
    lb.editSelected("00:03:21.0", "00:03:50.0")
    assert (lb.selected["startText"], lb.selected["endText"]) == ("00:03:21.0", "00:03:50.0")
    lb.deleteSelected()
    assert lb.manualSegments == [] and lb.store.finals() == [] and lb.selected == {} and "删除" in lb.message
    lb.undo()
    assert len(lb.manualSegments) == 1
    refs = lb.references  # the left column: the doctor's starts / ends and the model's labels, to look at
    assert [r["sourceName"] for r in refs] == ["医生"] * 5 and refs[0]["timeText"] == "00:01:40.0"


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
    viewer_cursor = lb.viewer.vm
    viewer_cursor.set_cursor(50.0)
    lb.flagAtCursor("start")  # a segment of the person's with its start only
    lb.setReviewComplete(True)
    assert not lb.reviewComplete and "只有起点或终点" in lb.message and lb.unfinishedCount == 1
    lb.deleteSelected()
    lb.setReviewComplete(True)
    assert lb.reviewComplete  # the doctor's labels are references: they do not need a decision first
    lb.setReviewComplete(False)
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
    lb._scans = {"rec": load_cached(folder)}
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


def test_doctor_list_follows_the_waveform_and_back(tmp_path):
    lb, viewer = make(tmp_path)
    rows = lb.doctorLines
    assert [r["time"] for r in rows] == [100.0, 140.0, 300.0, 400.0, 410.0] and rows[0]["categoryName"] == "发作起点词" and rows[0]["candidate"] and not rows[0]["selected"]
    assert {c["id"] for c in lb.doctorCategories if c["count"]} == {"onset", "end"}
    lb.jumpToLine(rows[2]["id"])  # a click on a list row
    vp = viewer.vm.vp(0)
    assert (vp.t0 + vp.t1) / 2 == pytest.approx(300.0) and viewer.vm.cursor == 300.0 and lb.doctorLineIndex == 2
    assert next(l for l in viewer.vm.labels if l.id == rows[2]["id"]).selected and lb.selected["id"] == rows[2]["id"]
    lb.select(rows[0]["id"])  # a click on a mark in the waveform
    assert lb.doctorLineIndex == 0 and lb.selected["judgeable"] is True
    lb.select(rows[1]["id"])  # the paired end mark selects the candidate it belongs to, and is itself highlighted
    assert lb.selected["id"] == rows[0]["id"] and lb.doctorLineIndex == 1
    lb.nextLine(1)
    assert lb.doctorLineIndex == 2
    lb.nextLine(-1)
    assert lb.doctorLineIndex == 1
    lb.jumpToLine(rows[4]["id"])
    lb.nextLine(1)
    assert "没有更多" in lb.message


def test_doctor_list_filters(tmp_path):
    lb, viewer = make(tmp_path)
    lb.setCategoryShown("end", False)  # the ticked categories filter the LIST; the waveform keeps every seizure start and end
    assert [r["time"] for r in lb.doctorLines] == [100.0, 300.0] and sum(1 for l in viewer.vm.labels if l.track == "doctor" and l.category == "end") == 3
    lb.setCategoryShown("end", True)
    lb.setDoctorSearch("seiz")
    assert [r["time"] for r in lb.doctorLines] == [100.0]
    lb.setDoctorSearch("")
    viewer.vm.jump_to(120.0, span=60.0)
    lb.setDoctorOnlyView(True)
    assert [r["time"] for r in lb.doctorLines] == [100.0, 140.0]
    viewer.vm.jump_to(405.0, span=30.0)
    viewer.refresh()
    viewer.paneInfoChanged.emit()
    assert [r["time"] for r in lb.doctorLines] == [400.0, 410.0]  # the list follows the view while "only the current view" is on
    lb.setDoctorOnlyView(False)
    assert len(lb.doctorLines) == 5


def test_a_plain_mark_is_not_judgeable(tmp_path):
    x = np.zeros((3, 250 * 600), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 600.0)
    viewer = ViewerBackend(vm, [("S0", "原始")])
    store = LabelStore(tmp_path / "l2", 600.0, [dict(text="IIDa", time_seconds=50.0), dict(text="Stim Start A'1-A'2 2.0 mA", time_seconds=60.0)])
    lb = LabelBackend(viewer, store, "rec", "scalp", None, tmp_path / "det", "t")
    row = lb.doctorLines[0]
    lb.select(row["id"])
    assert lb.selected["judgeable"] is False and lb.selected["categoryName"] == "发作间期放电/HFO" and lb.pending == 0
    lb.accept("", "", "")
    assert lb.store.finals() == []  # a mark that is not an onset/end candidate cannot be accepted


def test_clicks_in_the_lines_mode_put_a_start_line_then_the_end_line_coloured_apart(tmp_path):
    from eegstudio.viewer_core.viewmodel import END_COLOR, START_COLOR
    lb, viewer = make(tmp_path)
    lb.markLine()  # no cursor yet: nothing happens
    assert lb.store.draft_candidates() == []
    viewer.vm.cursor = 50.0
    lb.markLine()
    d = lb.store.draft_candidates()
    assert len(d) == 1 and d[0].start == 50.0 and d[0].end is None
    mine = [l for l in viewer.vm.labels if l.track == "manual"]
    assert len(mine) == 1 and mine[0].color == START_COLOR and mine[0].kind == "start"
    viewer.vm.cursor = 70.0
    lb.markLine()  # the next click closes the open start line
    d = lb.store.draft_candidates()
    assert len(d) == 1 and (d[0].start, d[0].end) == (50.0, 70.0)
    viewer.vm.cursor = 20.0
    lb.markLine()  # before the start: a new start line, not an end
    assert len(lb.store.draft_candidates()) == 2
    viewer.vm.cursor = 25.0
    lb.markLine()
    assert sorted((c.start, c.end) for c in lb.store.draft_candidates()) == [(20.0, 25.0), (50.0, 70.0)]
    lone = lb.store.create_draft(None, 300.0, "E")
    lb._changed()
    ends = [l for l in viewer.vm.labels if l.id == lone]
    assert ends and ends[0].color == END_COLOR and ends[0].kind == "end"


def test_marks_page_two_columns_the_table_of_all_labels_and_colours(tmp_path):
    from eegstudio.labels.rules import Candidate
    lb, viewer = make(tmp_path)
    lb.store.set_model_candidates("rec", [Candidate(f"m{i}", "model", 120.0 + 100 * i, 130.0 + 100 * i, f"auto{i}", score=0.6 + 0.1 * i) for i in range(3)], {})
    lb._changed()
    assert [r["id"] for r in lb.autoLines] == ["rec|m0", "rec|m1", "rec|m2"] and len(lb.doctorLines) == 5
    table = lb.allLabels
    assert [r["sourceName"] for r in table].count("自动") == 3 and [r["sourceName"] for r in table].count("医生") == 5 and table[0]["timeText"] != ""
    assert [r["time"] for r in table] == sorted(r["time"] for r in table)
    lb.setAllFilter("自动")
    assert {r["source"] for r in lb.allLabels} == {"auto"} and lb.allFilter == "自动"
    lb.setAllFilter("医生")
    assert {r["source"] for r in lb.allLabels} == {"doctor"}
    lb.setAllFilter("全部")
    # clicking an automatic label: cursor and view go there, it is selected
    lb.jumpToMark("rec|m1")
    assert viewer.vm.cursor == 220.0 and lb.selected["id"] == "rec|m1"
    # taking it off the waveform: the column and the table keep it (marked as not drawn)
    lb.setMarkShown("rec|m1", False)
    assert [r["id"] for r in lb.autoLines] == ["rec|m0", "rec|m1", "rec|m2"] and not lb.autoLines[1]["onWave"] and next(r for r in lb.allLabels if r["id"] == "rec|m1")["inTop"] is False
    assert "rec|m1" not in {l.id for l in viewer.vm.labels}
    lb.setMarkShown("rec|m1", True)
    assert "rec|m1" in {l.id for l in viewer.vm.labels}
    # a colour for a line: the category's
    cats = {c["id"]: c for c in lb.markCategories}
    line = lb.doctorLines[0]["id"]
    new = "end" if lb.doctorLines[0]["category"] != "end" else "onset"
    lb.setMarkCategory(line, new)
    shown = next(l for l in viewer.vm.labels if l.id == line)
    assert shown.color == cats[new]["color"] and shown.category == new
    lb.setMarkCategory(line, "")
    assert next(l for l in viewer.vm.labels if l.id == line).color != cats[new]["color"]
    lb.setMarkCategory(line, "nonsense")
    assert "没有这个类别" in lb.message
    lb.setDoctorSearch("auto1")
    assert [r["id"] for r in lb.autoLines] == ["rec|m1"] and all("auto1" in r["text"] or "auto1" in r["categoryName"].lower() for r in lb.allLabels)


def test_only_seizure_starts_and_ends_of_the_doctor_are_drawn_unless_the_person_adds_one(tmp_path):
    x = np.zeros((3, 250 * 600), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 600.0)
    viewer = ViewerBackend(vm, [("S0", "原始")])
    log = LOG + [dict(text="IIDa", time_seconds=50.0), dict(text="awake", time_seconds=60.0)]
    lb = LabelBackend(viewer, LabelStore(tmp_path / "l3", 600.0, log), "rec", "scalp", None, tmp_path / "det", "t")
    drawn = {l.start for l in viewer.vm.labels if l.track == "doctor"}
    assert drawn == {100.0, 140.0, 300.0, 400.0, 410.0} and len(lb.doctorLines) == 7  # every mark is in the list; only starts and ends are on the waveform
    iid = next(r for r in lb.doctorLines if r["time"] == 50.0)
    assert not iid["onWave"]
    lb.setMarkCategory(iid["id"], "onset")  # the person makes it a seizure start: it is drawn (red)
    assert 50.0 in {l.start for l in viewer.vm.labels if l.track == "doctor"}
    lb.setMarkCategory(iid["id"], "")
    assert 50.0 not in {l.start for l in viewer.vm.labels if l.track == "doctor"}
    lb.setMarkShown(iid["id"], True)  # or adds it as it is
    assert 50.0 in {l.start for l in viewer.vm.labels if l.track == "doctor"}


def test_detection_probability_strip_follows_the_scan_the_threshold_and_blind_mode(tmp_path):
    from pathlib import Path

    from eegstudio.detectors.scan import ScanResult
    lb, viewer = make(tmp_path)
    assert viewer.vm.prob_curve is None and viewer.showProb is False and viewer.probInfo["available"] is False  # off by default, nothing scanned
    res = ScanResult(Path(tmp_path), dict(range=[0.0, 600.0], detector="EventNet"), [], [dict(t0=0.0, dt=1.0, v=[0.9 if 100 <= i < 110 else 0.1 for i in range(600)])])
    lb._scans["rec"] = res
    lb._changed()
    assert viewer.vm.prob_curve and viewer.vm.prob_threshold == pytest.approx(lb.threshold)
    info = viewer.probInfo
    assert info["available"] and "EventNet" in info["label"] and "逐点" in info["label"] and info["threshold"] == pytest.approx(lb.threshold)
    viewer.vm.jump_to(105.0, span=60.0)
    assert viewer.vm.render(300, 190).panes[0].prob == []  # not shown until switched on (更多 ▾)
    viewer.setShowProb(True)
    line = viewer.vm.render(300, 190).panes[0].prob
    assert len(line) == 1 and max(y for _, y in line[0]) == pytest.approx(0.9)
    lb.setThreshold(0.6)
    assert viewer.vm.prob_threshold == pytest.approx(0.6)  # the threshold line moves with the slider
    lb.operatorName = "tester"
    lb.setBlind(True)  # blind: the model's labels are hidden, so is its curve
    assert viewer.vm.prob_curve is None and viewer.probInfo["available"] is False
    lb.setBlind(False)
    assert viewer.vm.prob_curve


def test_a_missing_operator_is_said_where_the_person_looks_and_the_window_is_told(tmp_path):
    lb, viewer = make(tmp_path, operator="")
    told = []
    lb.operatorNeeded.connect(lambda: told.append(1))
    viewer.vm.set_selection(200.0, 230.0)
    lb.draftFromSelection()
    assert told == [1] and "右上角" in lb.message and "操作者" in lb.message and lb.manualSegments == []
    assert viewer.vm.selection == (200.0, 230.0)  # the box is still there: fill the name in and box again, or press the same button
    lb.operatorName = "tester"
    lb.draftFromSelection()
    assert len(lb.manualSegments) == 1 and told == [1]


def test_dragging_a_handle_of_a_segment_shows_it_moving_and_a_refusal_puts_it_back(tmp_path):
    lb, viewer = make(tmp_path)
    viewer.vm.set_selection(200.0, 230.0)
    lb.draftFromSelection()
    fid = lb.selected["id"]
    lb.dragBoundary("end", 31.0, 620.0, 0)  # 31 px = 30 s: shown at once
    moved = next(l for l in viewer.vm.labels if l.id == fid)
    assert moved.end == pytest.approx(230.0 + 31.0 / 620.0 * 600.0, abs=0.5) and lb.selected["endText"] == "00:03:50.0"
    lb.dragBoundary("end", -3000.0, 620.0, 0)  # far past the start: the handle stops 0.05 s after it
    assert next(l for l in viewer.vm.labels if l.id == fid).end == pytest.approx(200.05)
    lb.commitDrag()
    assert lb.store.finals()[0]["end"] == pytest.approx(200.05, abs=0.01) and lb.message == "已修改边界"  # one edit, to where the handle was let go


# ------------------------------------------------------------------------------------------------ several models: run them all, show one at a time
def fake_scan_of(tmp_path, name, folder_name, dets):
    folder = tmp_path / "det" / folder_name
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps(dict(key=folder_name, range=[0.0, 600.0], detector=name, version="v", weights_hash="w" + name[:1])), encoding="utf-8")
    (folder / "chunk_0000.json").write_text(json.dumps(dict(range=[0, 600], detections=[d.to_json() for d in dets])), encoding="utf-8")
    (folder / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    return folder


def two_models(tmp_path, monkeypatch, fail=()):
    from eegstudio.detectors import registry
    eventnet = fake_scan_of(tmp_path, "EventNet", "eventnet_x", [Detection(200.0, 230.0, 0.9), Detection(300.0, 330.0, 0.5)])
    dino = fake_scan_of(tmp_path, "DINO-EEG", "dino-eeg_x", [Detection(205.0, 240.0, 0.8, ("Fp1-F3",)), Detection(400.0, 420.0, 0.4, ("Fp1-F3",)), Detection(450.0, 460.0, 0.35, ())])
    folders = {"EventNet": eventnet, "DINO-EEG": dino}
    ran = []

    def run_job(job, progress=None, cancelled=None, python=None):
        ran.append(job["detector"])
        if job["detector"] in fail:
            raise RuntimeError("no GPU")
        progress and progress(0.5, "rec（1/1）")
        return dict(results=[dict(id=r["id"], folder=str(folders[job["detector"]])) for r in job["records"]], failed=[])

    monkeypatch.setattr(registry, "run_job", run_job)
    monkeypatch.setattr(registry, "available", lambda name: (True, ""))
    return ran


def wait_scan(lb, seconds=30):
    import time
    t = time.time()
    while lb.scanning and time.time() - t < seconds:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    QCoreApplication.processEvents()
    assert not lb.scanning


def test_several_models_are_run_one_after_the_other_and_one_is_shown(tmp_path, monkeypatch):
    ran = two_models(tmp_path, monkeypatch)
    lb, viewer = make(tmp_path)
    assert list(lb.runDetectors) == ["EventNet"] and list(lb.scannedDetectors) == []
    lb.setRunDetector("DINO-EEG", True)
    assert list(lb.runDetectors) == ["EventNet", "DINO-EEG"]
    lb.setRunDetector("EventNet", False)
    lb.setRunDetector("DINO-EEG", False)  # the last one stays ticked
    assert list(lb.runDetectors) == ["DINO-EEG"]
    lb.setRunDetector("EventNet", True)
    lb.startScan("all")
    assert lb.scanning
    wait_scan(lb)
    assert ran == ["EventNet", "DINO-EEG"] and list(lb.scannedDetectors) == ["EventNet", "DINO-EEG"]
    assert lb.detector == "DINO-EEG" and "EventNet" in lb.message and "DINO-EEG" in lb.message  # (the model shown stayed what it was when the other was unticked, a model that is run)
    # one at a time: the shown model's labels, at its own threshold
    lb.setDetector("EventNet")
    assert lb.threshold == 0.44 and {c.meta["detector"] for c in lb.store.model_candidates} == {"EventNet"}
    assert [round(c.score, 1) for c in lb.store.model_candidates] == [0.9, 0.5]
    lb.setDetector("DINO-EEG")
    assert lb.threshold == 0.37 and lb.minChannels == 1 and {c.meta["detector"] for c in lb.store.model_candidates} == {"DINO-EEG"}
    assert [round(c.score, 2) for c in lb.store.model_candidates] == [0.8, 0.4]  # (the third has no supporting channel: not at minimum 1)
    assert {l.text.split()[0] for l in viewer.vm.labels if l.track == "model"} == {"DINO-EEG"}  # the waveform shows the shown model only
    lb.setThreshold(0.6)
    assert [round(c.score, 1) for c in lb.store.model_candidates] == [0.8]
    lb.setDetector("EventNet")  # each model keeps its own threshold
    assert lb.threshold == 0.44
    lb.setDetector("DINO-EEG")
    assert lb.threshold == 0.6
    assert [d["name"] for d in lb.scanSummary] == ["EventNet", "DINO-EEG"] and [d["shown"] for d in lb.scanSummary] == [False, True]
    assert "EventNet" in lb.scanInfo  # (the other model is mentioned)


def test_the_scans_the_thresholds_and_the_model_shown_come_back_and_the_export_has_every_model(tmp_path, monkeypatch):
    two_models(tmp_path, monkeypatch)
    lb, _ = make(tmp_path)
    lb.setRunDetector("DINO-EEG", True)
    lb.startScan("all")
    wait_scan(lb)
    lb.setDetector("DINO-EEG")
    lb.setThreshold(0.6)
    lb.setDetector("EventNet")
    lb.setThreshold(0.7)
    lb.setDetector("DINO-EEG")  # (the pointer is written when the shown model changes)
    again, _ = make(tmp_path)
    assert list(again.scannedDetectors) == ["EventNet", "DINO-EEG"] and again.detector == "DINO-EEG" and again.threshold == 0.6
    again.setDetector("EventNet")
    assert again.threshold == 0.7 and [round(c.score, 1) for c in again.store.model_candidates] == [0.9]
    from eegstudio.export import model_labels
    got = model_labels(lb.store, tmp_path / "det")
    assert sorted((m["detector"], round(m["score"], 1), m["threshold"]) for m in got) == [("DINO-EEG", 0.8, 0.6), ("EventNet", 0.9, 0.7)]
    # a pointer written before there were several models: one scan, its threshold
    (tmp_path / "det" / "last_scan.json").write_text(json.dumps(dict(folder=str(tmp_path / "det" / "eventnet_x"), threshold=0.44, min_channels=0, source="raw")), encoding="utf-8")
    old, _ = make(tmp_path)
    assert list(old.scannedDetectors) == ["EventNet"] and old.detector == "EventNet" and len(old.store.model_candidates) == 2
    assert [m["detector"] for m in model_labels(old.store, tmp_path / "det")] == ["EventNet", "EventNet"]


def test_a_model_that_fails_does_not_take_the_others_with_it(tmp_path, monkeypatch):
    ran = two_models(tmp_path, monkeypatch, fail=("EventNet",))
    lb, _ = make(tmp_path)
    lb.setRunDetector("DINO-EEG", True)
    lb.startScan("all")
    wait_scan(lb)
    assert ran == ["EventNet", "DINO-EEG"] and list(lb.scannedDetectors) == ["DINO-EEG"] and lb.detector == "DINO-EEG"  # the shown model is one that has results
    assert "EventNet 扫描失败" in lb.message and "no GPU" in lb.message and "DINO-EEG" in lb.message
    assert len(lb.store.model_candidates) == 2
