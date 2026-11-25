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
    be.preview("repair")  # asked while the first one is still being made: the later request wins once the work is done (no flash of the first)
    assert be._queued == "repair"
    assert wait(lambda: not be.previewing and ("S2", True) in be.shown) and be.shown == [("S2", True)] and be.workActive and "已做" in be.workText
    be.preview("hp_notch")  # nothing left to compute: the preview is announced immediately
    assert be.shown[-1] == ("S3", True) and not be.previewing and be.selected == "hp_notch"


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


def test_stages_after_the_step_being_worked_on_are_locked_in_the_viewer(be):
    assert be.lockedStages == []  # not working step by step: nothing is locked
    be.preview("repair")
    assert wait(lambda: not be.previewing)
    assert be.lockedStages == ["S3", "S6"]  # repair (S2) is the step looked at; hp (S3) and lp (S6) are not there yet (ASR and re-reference are off)
    be.select("lp_decimate")
    assert be.lockedStages == []  # looking at the last step: everything before it is reachable
    be.select("qc_mask")
    assert be.lockedStages == ["S2", "S3", "S6"]
    be.operatorName = "tester"
    be.confirmStep("qc_mask")
    be.confirmStep("repair")  # the first unconfirmed step is now hp_notch: its stage (and the ones before) are open
    be.select("qc_mask")
    assert be.lockedStages == ["S6"]
    be.setParam("processing.highpass_hz", 1.0)  # the change takes the confirmation of hp_notch away again
    wait(lambda: not be.previewing, 10)
    be.run()
    assert wait(lambda: not be.running, 120) and be.lockedStages == []  # after a full run the viewer has every stage


def test_parameters_can_be_exported_and_imported_from_the_page(be, tmp_path):
    from PyQt6.QtCore import QUrl
    be.setParam("processing.highpass_hz", 1.0)
    be.setSwitch("residual", False)
    url = QUrl.fromLocalFile(str(tmp_path / "mine")).toString()  # no extension typed: .json is added
    be.exportParams(url)
    assert (tmp_path / "mine.json").exists() and "参数已导出" in be.message
    be.resetDefaults()
    assert be.session.cfg["processing"]["highpass_hz"] == 0.5
    be.importParams(QUrl.fromLocalFile(str(tmp_path / "mine.json")).toString())
    assert be.session.cfg["processing"]["highpass_hz"] == 1.0 and not card(be, "residual")["enabled"] and "项和原来不同" in be.message
    be.importParams(QUrl.fromLocalFile(str(tmp_path / "nothing.json")).toString())
    assert "导入失败" in be.message and be.session.cfg["processing"]["highpass_hz"] == 1.0


def test_confirming_does_not_start_a_refresh_and_a_preview_asked_during_one_is_not_lost(be):
    be.operatorName = "tester"
    be.preview("qc_mask")
    assert wait(lambda: not be.previewing)
    be.shown.clear()
    be.confirmStep("qc_mask")
    assert not be._timer.isActive() and not be._working and be.shown == []  # a confirmation changes no parameter: nothing is recomputed, the button stays usable
    be.setParam("processing.highpass_hz", 1.0)  # the quiet refresh after an edit
    be._timer.stop()
    be._refresh_working()
    assert be._working == "refresh" and be.previewing is False  # it does not take the preview button away
    be.preview("repair")  # asked while it runs: it waits for it
    assert be._queued == "repair" and be.selected == "repair"
    assert wait(lambda: ("S2", True) in be.shown, 20) and be._queued == ""


def test_a_step_can_be_run_on_its_own_and_its_state_is_shown(be):
    assert [c["ranState"] for c in be.cards] == ["none"] * 7 and card(be, "hp_notch")["ranText"] == "未运行"
    be.runStep("hp_notch")
    assert be.running and be.selected == "hp_notch"
    be.runStep("repair")  # busy: refused politely
    assert "正在处理" in be.message and be.running
    assert wait(lambda: not be.running, 60)
    assert be.shown[-1] == ("S3", True) and be.workActive and "已运行到" in be.message
    assert card(be, "repair")["ranState"] == "ran" and card(be, "hp_notch")["ranState"] == "ran" and card(be, "lp_decimate")["ranState"] == "none"
    assert "已运行" in card(be, "hp_notch")["ranText"] and be.state == "none"  # a step run is not a result: the final run is still to come
    be.setParam("processing.highpass_hz", 1.0)
    assert card(be, "hp_notch")["ranState"] == "stale" and "重新运行" in card(be, "hp_notch")["ranText"] and card(be, "repair")["ranState"] == "ran"
    be.runStep("qc_mask")
    assert wait(lambda: not be.running, 60) and card(be, "qc_mask")["ranState"] == "ran"
    done = []
    be.resultReady.connect(lambda: done.append(1))
    be.runStep("residual")  # the last step is the whole run
    assert wait(lambda: done, 120) and be.state == "fresh" and card(be, "residual")["ranState"] == "ran"
    be.setSwitch("asr", True)
    be.runStep("asr")
    assert wait(lambda: not be.running, 60)
    assert card(be, "asr")["ranState"] == "ran" and be.shown[-1][0] == "S4"


def test_the_scan_after_a_run_is_a_switch_kept_with_the_work_folder(be, tmp_path):
    asked = []
    be.scanRequested.connect(lambda: asked.append(1))
    assert be.autoDetect is True  # on unless the person turns it off
    be.setAutoDetect(False)
    assert be.autoDetect is False and (tmp_path / "work" / "detect.json").exists()
    again = PrepBackend(PrepSession(FakeRecord(), tmp_path / "work"))
    assert again.autoDetect is False  # kept
    be.setAutoDetect(False)
    assert be.autoDetect is False
    be.scanNow()
    assert asked == [1]


def test_channels_are_buttons_a_click_leaves_one_out_and_another_puts_it_back(be):
    p = next(x for x in card(be, "repair")["key"] if x["key"] == "repair.dropped_channels")
    assert p["kind"] == "channels" and p["options"] == list(be.session.names) and p["chosen"] == []
    be.toggleChannel("repair.dropped_channels", "C3")
    be.toggleChannel("repair.dropped_channels", "T3")
    p = next(x for x in card(be, "repair")["key"] if x["key"] == "repair.dropped_channels")
    assert p["chosen"] == [n for n in p["options"] if n in ("C3", "T3")] and be.session.cfg["repair"]["dropped_channels"] == ["C3", "T3"]
    be.toggleChannel("repair.dropped_channels", "c3")  # (any case: the same button)
    assert be.session.cfg["repair"]["dropped_channels"] == ["T3"]
    be.setParam("repair.dropped_channels", "T3, Nope")  # a name the record does not have is still offered, so that it can be clicked off
    p = next(x for x in card(be, "repair")["key"] if x["key"] == "repair.dropped_channels")
    assert p["options"][-1] == "Nope" and p["chosen"] == ["T3", "Nope"]
    be.toggleChannel("repair.dropped_channels", "Nope")
    assert be.session.cfg["repair"]["dropped_channels"] == ["T3"]
