"""SeegBackend without a window: the contact in focus and its time-frequency picture, the detail window, S1 marks and S2 handling on the page, the wall's click map."""
import time

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.seeg_backend import SeegBackend  # noqa: E402
from eegstudio.viewer_core.quality_view import QcOverride  # noqa: E402
from seegfile import contact_names, write_seeg_record  # noqa: E402

NAMES = contact_names()
FS = 1000.0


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
def be(tmp_path):
    rng = np.random.default_rng(4)
    n = int(FS * 60)
    t = np.arange(n) / FS
    for k, rid in enumerate(("R1", "R2")):
        sig = np.array([60 * np.sin(2 * np.pi * (8 + (ord(nm[0]) % 4)) * t) + 20 * rng.standard_normal(n) + 100 for nm in NAMES])
        if rid == "R1":
            sig[NAMES.index("B'3")] = 250.0  # a flat contact
        write_seeg_record(tmp_path / "records_seeg", rid, fs=FS, seconds=60, signal_uv=sig, names=NAMES, start_local=f"2026-01-01T1{k}:00:00", seed=k + 1)
    b = SeegBackend(tmp_path / "records_seeg", tmp_path / "work", operator="")
    yield b
    b.wait_idle(20000)


def test_focus_switching_and_the_pictures(be):
    assert be.focus == "" and be.focusInfo == {}
    be.ensureFocus()
    assert be.focus == NAMES[0] and be.focusInfo["position"] == 1 and be.focusInfo["total"] == 15 and be.focusInfo["shaftPosition"] == 1 and be.focusInfo["shaftSize"] == 6
    assert wait(lambda: not be.tfBusy) and be.tfError == "" and be.tfInfo["contact"] == NAMES[0]
    det = be.images.requestImage("tf_detail?" + str(be.tfInfo["nonce"]), None)[0]  # the ?revision after the name is only for the QML Image
    assert det.width() > 500 and det.height() >= 96 and be.tfInfo["rec"] == be.currentId and "over" not in be.tfInfo  # (the detail only: no pass over the whole record)
    be.setFocus("B'2")
    be.stepFocus(1)
    assert be.focus == "B'3"
    be.stepShaft(1)
    be.stepShaft(1)
    be.stepShaft(1)  # the shaft ends at B'5
    assert be.focus == "B'5"
    be.stepShaft(-1)
    be.stepShaft(-1)
    be.stepShaft(-1)
    be.stepShaft(-1)
    be.stepShaft(-1)  # ... and begins at B'1
    assert be.focus == "B'1"
    be.stepFocus(-1)  # the table's order (all scores tie: the file order): the contact before B'1 is A'6
    assert be.focus == "A'6"
    be.setFocus("nope")
    assert be.focus == "A'6"
    be.focusShaft("H")
    assert be.focus == "H'1"
    assert wait(lambda: not be.tfBusy) and be.tfInfo["contact"] == "H'1"
    # an old request is dropped when a newer one was made
    be.setFocus("A'1")
    be.setFocus("A'2")
    be.setFocus("A'3")
    assert wait(lambda: not be.tfBusy) and be.tfInfo["contact"] == "A'3"


def test_the_detail_window_and_colour_range(be):
    be.setFocus("A'1")
    assert wait(lambda: not be.tfBusy)
    be.setDetailSpan(30)
    be.setDetailCentre(0.5)
    assert wait(lambda: not be.tfBusy)
    d = be.tfInfo["detail"]
    assert d["t1"] - d["t0"] == pytest.approx(30.0) and (d["t0"] + d["t1"]) / 2 == pytest.approx(30.0, abs=0.5)
    be.setDetailCentre(1.0)  # at the end: the window stays inside the record
    assert wait(lambda: not be.tfBusy)
    assert be.tfInfo["detail"]["t1"] == pytest.approx(60.0) and be.tfInfo["detail"]["t0"] == pytest.approx(30.0)
    be.shiftDetail(-1)
    assert wait(lambda: not be.tfBusy) and be.tfInfo["detail"]["t0"] == pytest.approx(15.0)
    be.setDetailSpan(1800)  # longer than the record: the whole record
    assert wait(lambda: not be.tfBusy) and be.tfInfo["detail"]["t0"] == 0.0 and be.tfInfo["detail"]["t1"] == pytest.approx(60.0)
    common = (be.tfInfo["lo"], be.tfInfo["hi"])
    be.setTfColor("own")
    assert wait(lambda: not be.tfBusy) and be.tfColor == "own" and (be.tfInfo["lo"], be.tfInfo["hi"]) != common
    be.setTfColor("nonsense")
    assert be.tfColor == "own"
    be.setDetailSpan(60)
    assert wait(lambda: not be.tfBusy)
    ticks = be.tfInfo["detail"]["ticks"]
    assert ticks and ticks[0]["label"].count(":") >= 1 and all(0.0 <= t["pos"] <= 0.96 for t in ticks)  # clock times, none at the very edge
    assert [t["hz"] for t in be.tfInfo["fticks"]][:3] == [1, 2, 5]


def test_removing_the_contact_in_focus_needs_a_name_and_is_undoable(be):
    be.setFocus("H'3")
    asked = []
    be.operatorNeeded.connect(lambda: asked.append(1))
    be.removeFocus()
    assert asked == [1] and "操作者" in be.message and not be.focusInfo["removed"]
    be.operatorName = "tester"
    be.removeFocus()
    assert be.focusInfo["removed"] and be.focusInfo["removedBy"] == "tester" and be.selected == []
    be.restoreFocus()
    assert not be.focusInfo["removed"]
    assert [t["action"] for t in be.session.trail()] == ["remove", "restore"]


def test_the_picture_needs_neither_the_aids_nor_a_result_and_a_new_record_starts_over(be):
    assert be.qualityName == "没有" and be.resultName == "没有"
    be.setFocus("A'2")
    assert wait(lambda: not be.tfBusy) and be.tfInfo["contact"] == "A'2"
    be.open("R2")
    assert be.focus == "" and be.tfInfo == {} and be.tfDetailSource.endswith("?0")
    be.ensureFocus()
    assert wait(lambda: not be.tfBusy) and be.tfInfo["contact"] == NAMES[0]


def test_marks_summary_handling_text_and_the_new_parameters(be):
    assert be.marksNeedAids is True and be.marksSummary == [] and "没有要处理的段" in be.handlingText  # (the patient's table: short stretches "out of the reference")
    be.computeQuality()
    assert wait(lambda: be.busy == "") and be.marksNeedAids is False
    got = {m["key"]: m for m in be.marksSummary}
    assert got["flat"]["contacts"] == 1 and got["flat"]["marks"] == 1 and got["flat"]["seconds"] == pytest.approx(60.0, abs=1.0)
    be.setParam("badHandling", "neighbours")
    assert be.params["badHandling"] == "neighbours" and "插值 1 段" in be.handlingText and "1 个触点" in be.handlingText
    be.setParam("stimHandling", "neighbours")
    be.setParam("stimScope", "all")
    assert be.params["stimScope"] == "all"
    be.setParam("stimScope", "everything")
    assert "不认识" in be.message and be.params["stimScope"] == "all"
    be.setParam("mainFilter", "fir")
    be.setParam("lowpass", 230.0)
    assert "折叠" in be.message and be.params["lowpass"] == 120.0
    shown = []
    be.showMarks.connect(lambda: shown.append(1))
    be.checkMarks()
    assert shown == [1]
    # processing says what was done; a mark edited afterwards makes the result stale
    be.setParam("stimHandling", "keep")
    be.setParam("mainFilter", "iir")
    be.setParam("outFs", 250.0)
    be.run()
    assert wait(lambda: be.busy == "") and be.resultName == "最新", be.message
    assert be.session.result_info()["handling"]["contacts"] == 1
    be.session.save_overrides([QcOverride("dismiss", "B'3", 0.0, 60.0, by="t", status="invalid")])
    be.marksEdited()
    assert be.resultName == "已过期" and "已过期" in be.message


def test_without_the_step_page_the_timeline_picture_says_why_and_the_choice_is_kept(be):
    """(the picture over the patient's records needs the step page's patient; it is drawn there, see test_seeg_overview.py and tools/seeg_ui_check.py)"""
    be._put_timeline()
    assert be.timelineLayout["records"] == [] and be.timelineLayout["empty"] and be.timelineInfo(5, 5) == "" and be.timelineClick(5, 5) == ""
    be.selectTimeline("shaft", "B")
    assert be.timelineSel == dict(kind="shaft", shaft="B", contact="")
    be.selectTimeline("contact", "H'2")
    assert be.timelineSel["kind"] == "contact" and be.focus == "H'2" and be.timelineSel["contact"] == "H'2"
