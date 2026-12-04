"""How the sEEG branch shows its marks (2026-12-04): the electrical stimulation apart from the bad stretches (its own colour, its own lane, its own filter in the list),
the bad stretches dark red when a hard fault is among their reasons and light red when only statistical ones are, every reason of a stretch named. The status the
processing and the export read is not changed; the EEG branch looks as before."""
import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.seeg import assess as asx
from eegstudio.viewer_core import quality_view as qv

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from eegstudio.viewer_core.source import ArraySource  # noqa: E402
from eegstudio.viewer_core.viewmodel import ViewModel  # noqa: E402

CH = ["A'1", "A'2", "A'3", "B'1"]


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QCoreApplication.instance() or QCoreApplication([])


def mark(c, a, b, reason, draw=None, status="invalid"):
    m = dict(channel=c, start=float(a), end=float(b), status=status, reason=reason, source="test")
    if draw:
        m["draw"] = draw
    return m


MARKS = [mark("A'1", 10, 15, "stim", "stim"), mark("A'2", 10, 15, "stim", "stim"),
         mark("A'3", 12, 13, "burst;nbcorr", asx.draw_class("burst;nbcorr")),  # (during the stimulation, on another contact: a stretch of its own)
         mark("B'1", 40, 41, "saturation;burst", asx.draw_class("saturation;burst")),
         mark("A'3", 60, 70, "soft", asx.draw_class("soft")),
         mark("B'1", 0, 100, "removed", status="unknown")]


def test_the_drawing_class_of_a_stretch():
    assert asx.draw_class("burst;nbcorr") == "soft" and asx.draw_class("saturation;burst") == "invalid" and asx.draw_class("common") == "invalid"
    assert qv.draw_of(MARKS[0]) == "stim" and qv.draw_of(dict(status="suspect")) == "suspect"
    t = qv.MaskTable(MARKS)
    got = {(r["row"], r["status"]) for r in t.rects(CH, 0.0, 100.0, 1000)}
    assert (0, "stim") in got and (2, "soft") in got and (3, "invalid") in got and (3, "unknown") in got


def test_the_lanes_keep_the_stimulation_apart_and_leave_out_contacts_struck_out():
    spans = qv.lane_spans(MARKS)
    assert (10.0, 15.0, "stim") in spans and (12.0, 13.0, "soft") in spans and (40.0, 41.0, "invalid") in spans and (60.0, 70.0, "soft") in spans
    assert not any(b - a >= 99 for a, b, _ in spans)  # (the removed contact would fill the lane)


def make(seeg: bool):
    x = np.zeros((len(CH), 250 * 100), np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, 250.0, x)}, CH, 100.0, masks_raw=list(MARKS))
    be = ViewerBackend(vm, [("S0", "原始")])
    be.set_seeg_mode(seeg)
    be.rebind(vm, [("S0", "原始")], [], lambda o: None, list(MARKS))
    return be


def test_the_seeg_viewer_has_a_stimulation_lane_and_a_filtered_list_with_every_reason():
    be = make(True)
    assert [l["id"] for l in be.lanes] == ["stim", "bad", "doctor", "manual"] and next(l for l in be.lanes if l["id"] == "bad")["name"] == "坏段"
    rows = be.badGroups
    kinds = [(r["kind"], r["start"]) for r in rows]
    assert kinds == [("stim", 10.0), ("bad", 12.0), ("bad", 40.0), ("bad", 60.0)], kinds  # (the stimulation and the burst during it are two rows)
    burst = rows[1]
    assert set(burst["reasons"]) == {"与邻点不相关", "短时突发"} and burst["color"] == qv.STATUS_COLORS["soft"]
    assert rows[2]["color"] == qv.STATUS_COLORS["invalid"] and rows[0]["color"] == qv.STATUS_COLORS["stim"]
    assert {f["id"]: f["count"] for f in be.marksFilters} == dict(all=4, bad=3, stim=1)
    be.setMarksFilter("stim")
    assert [r["kind"] for r in be.badGroups] == ["stim"] and be.marksFilter == "stim"
    be.setMarksFilter("bad")
    assert [r["kind"] for r in be.badGroups] == ["bad"] * 3


def test_the_eeg_viewer_is_unchanged():
    be = make(False)
    assert [l["id"] for l in be.lanes] == ["bad", "doctor", "model", "manual"]
    assert all(r["kind"] == "bad" for r in be.badGroups) and len(be.badGroups) == 3  # (one list: the stimulation and the burst during it are one span, as before)


def test_a_stimulation_and_a_bad_stretch_of_one_contact_stay_apart_and_are_handled_each_its_own_way():
    from eegstudio.seeg import marks as mk
    from eegstudio.seeg.record import SeegRecord
    from seegfile import contact_names, write_seeg_record
    import tempfile
    from pathlib import Path
    stim = mark("A'1", 10, 15, "stim", "stim")
    bad = mark("A'1", 14, 18, "saturation", "invalid")
    got = qv.apply_overrides([stim, bad], [])
    assert len(got) == 2 and {m["reason"] for m in got} == {"stim", "saturation"} and {m["draw"] for m in got} == {"stim", "invalid"}
    plain = [dict(channel="Fp1", start=1.0, end=3.0, status="invalid", reason="flat"), dict(channel="Fp1", start=2.0, end=5.0, status="invalid", reason="saturation")]
    assert [(m["start"], m["end"], m["reason"]) for m in qv.apply_overrides(plain, [])] == [(1.0, 5.0, "flat;saturation")]  # (EEG: merged as before)
    d = Path(tempfile.mkdtemp())
    write_seeg_record(d, "R", fs=500.0, seconds=30, names=contact_names(), seed=1)
    rec = SeegRecord(d / "R")
    iv = mk.handled_intervals(rec, got, stim="keep", bad="exclude")
    spans = [(a / 500.0, b / 500.0, how) for a, b, how in iv["A'1"]]
    assert spans == [(14.0, 18.0, "exclude")], spans  # (before: the merged 10-18 s was excluded as a bad stretch, the stimulation window with it)
