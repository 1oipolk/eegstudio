"""PrepBackend without a window: the palette (leave steps out), preview = quality check + calibration on a worker, confirmations, the quiet refresh after an edit."""
import time

import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.pipeline.session import PrepSession  # noqa: E402
from eegstudio.ui.prep_backend import PrepBackend  # noqa: E402
from test_session import FakeRecord  # noqa: E402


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
    b = PrepBackend(PrepSession(FakeRecord(), tmp_path / "work"), operator="")
    b.shown = []
    b.workingReady.connect(lambda key, enter: b.shown.append((key, enter)))
    return b


def card(be, name):
    return next(c for c in be.cards if c["name"] == name)


def test_every_step_is_in_the_palette_and_can_be_left_out(be):
    assert [c["name"] for c in be.cards] == ["qc_mask", "repair", "hp_notch", "asr", "reref", "lp_decimate", "residual"]
    assert not card(be, "qc_mask")["hasSwitch"] and all(card(be, n)["hasSwitch"] for n in ("repair", "hp_notch", "asr", "reref", "lp_decimate", "residual"))
    assert card(be, "hp_notch")["enabled"] and [p["on"] for p in card(be, "hp_notch")["parts"]] == [True, True]
    be.setSwitch("hp_notch", False)
    assert not card(be, "hp_notch")["enabled"] and [p["on"] for p in card(be, "hp_notch")["parts"]] == [False, False]
    be.setPart("processing.notch_enabled", True)
    assert card(be, "hp_notch")["enabled"] and [p["on"] for p in card(be, "hp_notch")["parts"]] == [False, True]
    be.setSwitch("asr", True)
    assert card(be, "asr")["enabled"] and be.selected == "qc_mask"
    be.select("asr")
    assert be.selected == "asr"
    be.select("nonsense")
    assert be.selected == "asr"


def test_preview_runs_the_quality_check_once_then_shows_at_once(be):
    assert not be.workActive and "未做" in be.workText
    be.preview("hp_notch")
    assert be.previewing and be.selected == "hp_notch"
    be.preview("repair")  # busy: refused politely, the running one is not disturbed
    assert "正在处理" in be.message
    assert wait(lambda: not be.previewing) and be.shown == [("S3", True)] and be.workActive and "已做" in be.workText
    be.preview("repair")  # nothing left to compute: the preview is announced immediately
    assert be.shown[-1] == ("S2", True) and not be.previewing and be.selected == "repair"


def test_editing_while_previewing_refreshes_quietly_and_a_quality_edit_asks_for_a_new_check(be):
    be.preview("hp_notch")
    assert wait(lambda: not be.previewing)
    be.shown.clear()
    be.setParam("processing.highpass_hz", 1.0)
    assert wait(lambda: be.shown, 10) and be.shown == [("S3", False)]  # an edit: the shown preview is refreshed, nobody is moved to another page
    be.shown.clear()
    be.setParam("quality.abs_max_uv", 1500.0)
    assert wait(lambda: "质量检测" in be.message and not be.previewing, 10) and be.shown == []  # the long scan is never started by an edit
    assert not be.session.work_ready()
    be.preview("qc_mask")
    assert wait(lambda: not be.previewing) and be.shown == [("S1", True)]


def test_asr_is_calibrated_as_part_of_the_preview(be):
    be.setSwitch("asr", True)
    assert "未做" in be.workText
    be.preview("asr")
    assert wait(lambda: not be.previewing) and be.shown and be.shown[-1] == ("S4", True) and "去伪迹校准" in be.workText


def test_confirming_a_step_needs_a_name_and_a_preview_and_follows_the_parameters(be):
    assert be.confirmStep("qc_mask") is False and "操作者" in be.message
    be.operatorName = "tester"
    assert be.confirmStep("qc_mask") is False and "先预览" in be.message
    be.preview("qc_mask")
    assert wait(lambda: not be.previewing)
    assert be.confirmStep("qc_mask") is True and card(be, "qc_mask")["confirmed"] and card(be, "qc_mask")["confirmedBy"] == "tester" and be.reviewed == 1
    assert be.confirmStep("hp_notch") is True and be.reviewed == 2
    be.setParam("processing.highpass_hz", 1.0)
    assert card(be, "qc_mask")["confirmed"] and not card(be, "hp_notch")["confirmed"] and be.reviewed == 1


def test_the_final_run_takes_the_view_back_from_the_preview(be):
    be.preview("qc_mask")
    assert wait(lambda: not be.previewing) and be.workActive
    done = []
    be.resultReady.connect(lambda: done.append(1))
    be.run()
    assert be.running and not be.previewing
    assert wait(lambda: done, 120) and not be.workActive and be.state == "fresh"
