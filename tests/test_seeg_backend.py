"""SeegBackend without a window: records, contacts and decisions, parameters and reference editing, quality / process / export jobs, the wall image."""
import time

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.seeg_backend import SeegBackend  # noqa: E402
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
    return SeegBackend(tmp_path / "records_seeg", tmp_path / "work", operator="")


def test_records_open_and_the_first_one_is_current(be):
    assert [r["id"] for r in be.records] == ["R1", "R2"] and be.currentId == "R1" and be.hasRecord
    r = be.records[0]
    assert r["contacts"] == 15 and r["shafts"] == 3 and r["quality"] == "none" and r["resultName"] == "没有" and r["current"] and not be.records[1]["current"]
    assert be.shafts == ["A", "B", "H"] and [c["name"] for c in be.contacts] == NAMES
    opened = []
    be.recordOpened.connect(opened.append)
    be.open("R2")
    assert be.currentId == "R2" and opened == ["R2"]
    be.open("nope")
    assert "没有这个记录" in be.message and be.currentId == "R2"


def test_decisions_need_a_name_and_follow_the_selection(be):
    asked = []
    be.operatorNeeded.connect(lambda: asked.append(1))
    be.removeSelected()
    assert "先在触点表里选触点" in be.message
    be.toggleSelect("A'1")
    be.toggleSelect("A'2")
    assert be.selected == ["A'1", "A'2"] and next(c for c in be.contacts if c["name"] == "A'1")["selected"]
    be.removeSelected()
    assert asked == [1] and "操作者" in be.message and be.selected == ["A'1", "A'2"]
    be.operatorName = "tester"
    be.removeSelected()
    assert "已去掉 2 个触点" in be.message and be.selected == [] and next(c for c in be.contacts if c["name"] == "A'1")["removed"]
    assert next(c for c in be.contacts if c["name"] == "A'1")["removedBy"] == "tester" and be.records[0]["removed"] == 2
    be.toggleSelect("A'1")
    be.restoreSelected()
    assert not next(c for c in be.contacts if c["name"] == "A'1")["removed"]
    be.selectShaft("H")
    assert be.selected == [c for c in NAMES if c.startswith("H")]
    be.selectShaft("H")
    assert be.selected == []  # a second click on the same shaft clears it again
    be.toggleSelect("Z'9")
    assert be.selected == []


def test_parameters_are_validated_and_the_reference_is_edited_by_clicking(be):
    p = be.params
    assert (p["lowpass"], p["outFs"], p["highpass"], p["notchOn"], p["hfoOn"], p["montageKind"]) == (120.0, 500.0, 0.5, False, False, "bipolar")
    be.setParam("outFs", 300.0)
    assert "整除" in be.message and be.params["outFs"] == 500.0  # refused, unchanged
    be.setParam("lowpass", "abc")
    assert "不合法" in be.message
    be.setParam("notchOn", True)
    be.setParam("hfoOn", True)
    be.setParam("hfoPreset", "fast_ripple")
    be.setParam("hfoLo", 120.0)  # a custom band
    assert be.params["hfoPreset"] == "custom" and be.params["hfoLo"] == 120.0 and be.params["notchOn"] and be.params["hfoOn"]
    be.setParam("montageKind", "average")
    be.setParam("montageScope", "global")
    assert be.params["montageScope"] == "global" and "全部触点" in be.params["montageLabel"] and be.montageRows == NAMES
    be.toggleSelect("A'1")
    be.toggleSelect("A'2")
    be.groupSelected()
    assert be.params["montageManual"] and "手动分组" in be.params["montageLabel"] and "A'1" in be.montageRows
    be.toggleSelect("A'3")
    be.ungroupSelected()
    assert "A'3" not in be.montageRows and any("A'3" in d for d in be.montageDropped)
    be.resetMontage()
    assert not be.params["montageManual"] and "A'3" in be.montageRows
    be.setParam("montageKind", "bipolar")
    assert be.montageRows[:2] == ["A'1-A'2", "A'2-A'3"]
    be.toggleSelect("A'1")
    be.toggleSelect("A'3")
    be.toggleSelectedPair()
    assert "A'1-A'3" in be.montageRows and "手动配对" in be.params["montageLabel"]
    be.toggleSelect("A'1")
    be.toggleSelectedPair()
    assert "恰好选两个" in be.message


def test_quality_process_and_export_jobs(be, tmp_path):
    seen = []
    be.aboutToProcess.connect(lambda: seen.append("about"))
    done = []
    be.resultReady.connect(lambda: done.append(1))
    be.computeQuality()
    assert be.busy == "quality"
    assert wait(lambda: be.busy == "") and be.qualityName == "最新"
    top = be.contacts[0]
    assert top["name"] == "B'3" and top["score"] >= 2 and "flat" in top["flagged"] and top["flat"] > 90  # the flat contact comes first
    be.setSort("name")
    assert [c["name"] for c in be.contacts] == NAMES
    assert be.wallSource.startswith("image://seeg/wall?")
    img, size = be.images.requestImage("wall", None)
    assert img.width() > 100 and img.height() >= 30 * 3
    before = be.wallSource
    be.setWallShaft("H")
    assert be.wallSource != before and be.images.requestImage("wall", None)[0].width() == 150 * 4
    be.setParam("outFs", 250.0)
    be.setParam("lowpass", 100.0)
    be.setParam("hfoOn", True)
    be.toggleSelect("B'3")
    be.operatorName = "tester"
    be.removeSelected()
    assert be.resultName == "没有"
    be.run()
    assert seen == ["about"] and be.busy == "process"
    assert wait(lambda: be.busy == "") and done == [1] and be.resultName == "最新" and "HFO" in be.resultSummary and "已去掉 1 个触点" in be.resultSummary
    be.setParam("lowpass", 90.0)
    assert be.resultName == "已过期"
    # export: R2 has no result and is skipped with its reason
    be.setExportFolder(str(tmp_path / "out"))
    be.setExportFormat("npz")
    be.setExportOption("hfo", False)
    be.exportAll()
    assert wait(lambda: be.busy == "")
    assert "导出完成" in be.message and "跳过 1 条" in be.message and (tmp_path / "out" / "R1.npz").exists()
    z = np.load(tmp_path / "out" / "R1.npz")
    assert "hfo" not in z.files and "B'3-H'1" not in list(z["channels"])
    be.setExportOption("main", False)
    be.setExportOption("hfo", False)
    be.exportAll()
    assert "至少选一个信号集" in be.message
