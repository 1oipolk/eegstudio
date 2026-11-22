"""AnalysisBackend without a window: worker thread, result conversion for QML, image provider, overview."""
import time

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.analysis_backend import AnalysisBackend  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from eegstudio.viewer_core.source import ArraySource  # noqa: E402
from eegstudio.viewer_core.viewmodel import ViewModel  # noqa: E402

FS = 250.0
CH = ["Fp1", "F3", "C3", "P3", "O1", "F7"]


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def wait(be, cond, seconds=20):
    t = time.time()
    while time.time() - t < seconds:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def make(tmp_path):
    t = np.arange(int(120 * FS)) / FS
    x = np.array([20 * np.sin(2 * np.pi * (8 + i) * t) for i in range(6)], np.float32) + np.random.default_rng(0).normal(0, 1, (6, t.size)).astype(np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, x), "S7": ArraySource("S7", "最终", CH, FS, x * 0.5)}, CH, 120.0)
    return AnalysisBackend(ViewerBackend(vm, [("S0", "原始"), ("S7", "最终")]), cache_dir=tmp_path)


def test_run_gives_curves_table_and_images(tmp_path):
    an = make(tmp_path)
    an.setCompareAB(True)
    an.vm.set_selection(30.0, 60.0)
    an.run()
    assert an.busy
    assert wait(an, lambda: not an.busy)
    d = an.data
    assert len(d["sides"]) == 2 and d["two"] and d["origin"] == "选区"
    assert all(0 <= p.y() <= 1 and 0 <= p.x() <= 1 for p in d["sides"][0]["points"])
    names = [r["name"] for r in d["table"]]
    assert names[:5] == an.bandNames and "RMS (µV)" in names
    alpha = next(r for r in d["table"] if r["name"].startswith("α"))
    assert alpha["delta"] == "-6.0" or alpha["delta"].startswith("-6.")
    img = an.images.requestImage(d["sides"][0]["specSource"].split("/")[-1], None)[0]
    assert img.width() > 10 and img.height() > 10
    assert an.images.requestImage("nope", None)[0].width() == 1  # unknown name: a neutral 1x1


def test_errors_become_messages(tmp_path):
    an = make(tmp_path)
    an.vm.set_selection(10.0, 10.5)
    an.run()
    assert not an.busy and "太短" in an.message and an.data == {}
    an.vm.set_selection(10.0, 40.0)
    an.setChannel("Nope")
    an.run()
    assert wait(an, lambda: not an.busy) and "没有通道" in an.message


def test_channel_and_parameters(tmp_path):
    an = make(tmp_path)
    assert an.channelNames[0].startswith("全部") and an.channelNames[1:] == CH
    an.vm.set_selection(30.0, 60.0)
    an.setChannel("C3")
    an.setParam("fmax", "40")
    an.setParam("window", "4")
    assert (an._params.fmax, an._params.window_s) == (40.0, 4.0)
    an.run()
    assert wait(an, lambda: not an.busy)
    assert an.data["channel"] == "C3" and an.data["xTicks"][-1]["v"] == 40.0


def test_overview_runs_in_the_background_and_is_cached(tmp_path):
    an = make(tmp_path)
    an.runOverview()
    assert wait(an, lambda: an.overviewRevision == 1)
    assert an.overviewProgress < 0 and "摘录" in an.overviewInfo
    assert an.images.requestImage("ov_1", None)[0].height() == 5
    assert list(tmp_path.glob("spectrum_overview_*.npy"))


def test_channel_list_and_compare_follow_the_pane_in_use(tmp_path):
    an = make(tmp_path)
    assert an.channelNames[0].startswith("全部") and len(an.channelNames) == 7 and an.pane == 0 and an.canCompare and not an.compareAB
    an.setChannel("C3")
    assert an.channelIndex == 3
    an.viewer.setPaneMontage(1, "双极（双香蕉）")
    an.viewer.setActivePane(1)  # the right pane: its rows are the pair names, the channel of the other montage is dropped
    assert an.pane == 1 and an.channelNames[1] == "Fp1-F3" and an.channelIndex == 0
    an.vm.set_selection(30.0, 60.0)
    an.run()
    assert wait(an, lambda: not an.busy)
    assert len(an.data["sides"]) == 1 and not an.data["two"]
    an.setCompareAB(True)
    an.run()
    assert wait(an, lambda: not an.busy)
    assert an.data["two"] and an.compareAB
