"""ViewerBackend logic that does not need a window (no QML items: refresh() returns early without sizes)."""
import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.viewer_core import quality_view as qv
from eegstudio.viewer_core.source import ArraySource
from eegstudio.viewer_core.viewmodel import ViewModel

pytest.importorskip("PyQt6.QtCore")
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402

CH = ["Fp1", "F3", "C3", "P3", "O1", "F7"]


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QCoreApplication.instance() or QCoreApplication([])
    yield app


def make(masks):
    x = np.random.default_rng(0).normal(0, 10, (6, 250 * 120)).astype(np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x), "S7": ArraySource("S7", "最终", CH, 250.0, x * .5)}, CH, 120.0, masks_raw=masks)
    return ViewerBackend(vm, [("S0", "原始"), ("S7", "最终")])


# one-second pieces like the pipeline's QC produces, plus a warm-up state that overlaps the first of them
PIECES = [dict(channel="C3", start=float(s), end=float(s + 1), reason="flat", status="invalid") for s in range(10, 20)] + \
         [dict(channel="C3", start=0.0, end=2.0, reason="quality_warmup", status="unknown"),
          dict(channel="C3", start=10.0, end=14.0, reason="filter_recovery", status="unknown"),
          dict(channel="F3", start=40.0, end=45.0, reason="line_noise", status="invalid")]


def test_touching_pieces_become_one_row_and_processing_states_are_not_listed():
    be = make(PIECES)
    rows = be.badList
    assert [(r["channel"], r["start"], r["end"]) for r in rows] == [("C3", 10.0, 20.0), ("F3", 40.0, 45.0)]
    assert all(r["statusName"] == "无效" and r["color"] == qv.STATUS_COLORS["invalid"] for r in rows)
    assert len(be.vm.masks_raw) < len(PIECES)  # merged inside the model too: what is shown is what the overrides act on


def test_dismiss_needs_a_name_and_only_removes_the_clicked_status():
    be = make(PIECES)
    first = be.badList[0]["id"]
    assert be.dismissBad(first) is False and len(be.badList) == 2 and "姓名" in be._status  # nobody is identified: nothing changes
    assert be.dismissBad("nonexistent") is False
    be.operatorName = "tester"
    saved = []
    be.on_overrides = lambda o: saved.append(list(o))
    assert be.dismissBad(first) is True
    assert [(r["channel"], r["start"]) for r in be.badList] == [("F3", 40.0)]
    left = [m for m in be.vm.masks_raw if m["channel"] == "C3"]
    assert [(m["start"], m["end"], m["status"]) for m in left] == [(0.0, 2.0, "unknown"), (10.0, 14.0, "unknown")]  # the recovery states stay
    assert len(saved) == 1 and saved[0][0].by == "tester" and saved[0][0].status == "invalid" and saved[0][0].target == first


def test_add_bad_from_the_selection():
    be = make(PIECES)
    assert be.addBadFromSelection("F3") is False and "框选" in be._status  # no selection yet
    be.vm.set_selection(60.0, 70.0)
    be.operatorName = "tester"
    assert be.addBadFromSelection("nope") is False
    assert be.addBadFromSelection("Cz") is False  # a channel this record does not have
    assert be.addBadFromSelection("F3") is True
    assert ("F3", 60.0, 70.0) in [(r["channel"], r["start"], r["end"]) for r in be.badList]
    assert any(m["reason"] == "manual" for m in be.vm.masks_raw)


def test_existing_overrides_are_replayed_on_start():
    ov = [qv.QcOverride("dismiss", "F3", 40.0, 45.0, by="earlier", status="invalid")]
    x = np.zeros((6, 250 * 120), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 120.0, masks_raw=PIECES)
    be = ViewerBackend(vm, [("S0", "原始")], overrides=ov)
    assert [(r["channel"], r["start"]) for r in be.badList] == [("C3", 10.0)] and len(be.overrides) == 1


def test_state_slots_do_not_need_a_window():
    be = make(PIECES)
    be.setMode("overlay")
    assert be.mode == "overlay"
    be.setMode("nonsense")
    assert be.mode == "overlay"
    be.setLink("time", False)
    assert be.links["time"] is False
    be.setStep(1, "S0")
    assert list(be.paneKeys) == ["S0", "S0"]
    be.toggleHidden("F3")
    assert [c for c in be.channels if c["name"] == "F3"][0]["hidden"] is True
    be.scaleChannel("C3", 2.0)
    assert [c for c in be.channels if c["name"] == "C3"][0]["gain"] == pytest.approx(2.0)
    be.setTool("analysis")
    assert be.tool == "analysis"
    be.setTool("draw")
    assert be.tool == "analysis"
    be.setMontage("双极（双香蕉）")
    assert be.vm.montage == "bipolar"
    be.setFilterPreset("0.5–40 Hz")
    assert be.vm.filter.highpass == 0.5
    be.compareWithPrevious("S0")  # the first step has no previous one: ignored
    be.compareWithPrevious("S7")
    assert list(be.paneKeys) == ["S0", "S7"]
    be.jumpTo(60.0)
    assert (be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 == pytest.approx(60.0)


class FakeRects:
    def __init__(self):
        self.rects, self.colors = {}, {}

    def set_rects(self, rects, colors):
        self.rects, self.colors = rects, colors


def dense_backend(n_labels):
    from eegstudio.viewer_core.viewmodel import LabelItem
    be = make([])
    be.vm.labels = [LabelItem("doctor", 1.0 + 0.5 * i, None, f"m{i}", "info", f"id{i}", "line", color="#d0364a" if i % 2 else "#2f7fb0", category="onset") for i in range(n_labels)]
    be.lane_items = [(FakeRects(), FakeRects()), (FakeRects(), FakeRects())]
    return be


def test_many_labels_are_drawn_as_rectangles_and_picked_by_position():
    be = dense_backend(200)
    pk = be.vm.render(600, 380)
    labs = pk.panes[0].labels
    assert len(labs) > 40
    shown = be._draw_labels(0, pk.panes[0], 380.0)
    assert shown == []  # no QML item per label
    lane, lines = be.lane_items[0]
    assert sum(len(v) for v in lane.rects.values()) == len(labs) and sum(len(v) for v in lines.rects.values()) == len(labs) and len(lane.rects) == 2  # one entry per colour
    got = []
    be.labelPicked.connect(got.append)
    target = labs[7]
    be.pickLabelAt(0, target["x"] + 1, target["lane"] * 14 + 5)
    assert got == [target["id"]]
    be.pickLabelAt(0, target["x"] + 1, 3 * 14 + 5)  # another lane: nothing there
    be.pickLabelAt(0, 1.0, 5)
    assert len(got) in (1, 2)  # (x=1 may still be near the first label; anything else must not fire)


def test_few_labels_stay_qml_items_and_the_selected_ones_of_a_dense_view_do_too():
    be = dense_backend(10)
    pk = be.vm.render(600, 380)
    assert be._draw_labels(0, pk.panes[0], 380.0) == pk.panes[0].labels and be._dense[0] is None
    be = dense_backend(200)
    be.vm.labels[3].selected = True
    pk = be.vm.render(600, 380)
    shown = be._draw_labels(0, pk.panes[0], 380.0)
    assert [l["id"] for l in shown] == ["id3"]  # the selected one keeps its edge handles


def test_what_a_drag_does_follows_the_open_drawer_page_and_boxing_is_a_switch_that_starts_off():
    from eegstudio.ui.viewer_backend import TOOL_HINTS
    be = make([])
    assert be.tool == "browse"
    be.setTabTool(0)  # the bad-channel page: moving, until "框选" is turned on
    assert be.tool == "browse" and be.armed == "" and "框选" in be.toolHint
    be.setArmed("box")
    assert be.tool == "badbox" and be.armed == "box" and "标坏段" in be.toolHint
    be.setArmed("box")
    assert be.tool == "browse" and be.armed == ""  # the same switch again turns it off
    be.setArmed("lines")  # not a switch of this page
    assert be.tool == "browse" and be.armed == ""
    be.setTabTool(2)  # analysis: a drag is a span to analyse, at once
    assert be.tool == "analysis"
    be.setTabTool(3)  # judging: two ways to mark, both off at first
    assert be.tool == "browse" and be.armed == ""
    be.setArmed("box")
    assert be.tool == "annotate"
    be.setArmed("lines")
    assert be.tool == "lines" and "开始线" in be.toolHint and be.armed == "lines"
    be.setTabTool(0)
    assert be.armed == "" and be.tool == "browse"  # another page: the switch is off again
    for tab in (1, 4, 5, 6):
        be.setTabTool(tab)
        assert be.tool == "browse" and be.toolHint == TOOL_HINTS["browse"]
    be.setTabTool(3)
    be.setArmed("lines")
    x = np.zeros((6, 250 * 120), np.float32)
    from eegstudio.viewer_core.source import ArraySource
    from eegstudio.viewer_core.viewmodel import ViewModel
    vm2 = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 120.0)
    be.rebind(vm2, [("S0", "原始")])
    assert be.tool == "lines"  # a new state (a new run, another view) keeps the tool of the open page
    be.setTool("nonsense")
    assert be.tool == "lines"


def test_a_start_line_and_an_end_line_differ_in_colour_and_arrow():
    from eegstudio.labels.doctor import default_categories
    from eegstudio.viewer_core.viewmodel import END_COLOR, GLYPHS, START_COLOR, LabelItem
    cats = {c["id"]: c["color"] for c in default_categories()}
    assert cats["onset"] == START_COLOR and cats["end"] == END_COLOR and START_COLOR != END_COLOR
    assert cats["end"] not in {c for k, c in cats.items() if k != "end"}  # the end colour is nobody else's
    be = make([])
    be.vm.labels = [LabelItem("doctor", 10.0, None, "Sezure--on", "info", "a", "line", color=START_COLOR, category="onset"),
                    LabelItem("doctor", 20.0, None, "--End", "info", "b", "line", color=END_COLOR, category="end"),
                    LabelItem("manual", 30.0, None, "S", "pending", "c", "start", color=START_COLOR),
                    LabelItem("manual", 40.0, None, "E", "pending", "d", "end", color=END_COLOR)]
    labs = be.vm.render(600, 380).panes[0].labels
    assert [l["glyph"] for l in labs] == ["▶", "◀", "▶", "◀"] and GLYPHS["start"] == "▶"
    assert [l["color"] for l in labs] == [START_COLOR, END_COLOR, START_COLOR, END_COLOR]
