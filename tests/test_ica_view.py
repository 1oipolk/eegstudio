"""ICA in the viewer: two extra montages (components / components removed), nothing saved; the analysis backend fits on the selection."""
import time

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.ui.analysis_backend import AnalysisBackend  # noqa: E402
from eegstudio.ui.viewer_backend import ViewerBackend  # noqa: E402
from eegstudio.viewer_core.source import ArraySource  # noqa: E402
from eegstudio.viewer_core.viewmodel import ViewModel  # noqa: E402
from test_ica import CH, FS, mixture  # noqa: E402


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


def make(tmp_path, seconds=120):
    x, src, _ = mixture(seconds=seconds, seed=11)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, x.astype(np.float32))}, CH, float(seconds))
    return AnalysisBackend(ViewerBackend(vm, [("S0", "原始")]), cache_dir=tmp_path), src


def test_ica_montages_need_a_model(tmp_path):
    an, _ = make(tmp_path)
    with pytest.raises(ValueError, match="ICA"):
        an.vm.set_montage("ica")
    an.viewer.setMontage("ICA 成分（回顾性）")  # through the slot: a message, not an exception
    assert "ICA" in an.viewer._note and an.vm.montage == "as_recorded"  # (said after the status line; the status line itself is rebuilt at every frame)
    assert an.ica["fitted"] is False and "不保存" in an.ica["message"]


def test_fit_on_the_selection_then_components_and_removal(tmp_path):
    an, src = make(tmp_path)
    an.vm.set_selection(10.0, 100.0)
    an.fitIca()
    assert an.ica["busy"]
    assert wait(lambda: not an.ica["busy"])
    ica = an.ica
    assert ica["fitted"] and len(ica["comps"]) == an.vm.ica.k and ica["used"] == 19 and ica["span"] == "10.0–100.0 s"
    assert {"疑似眼动", "疑似肌电", "脑电样"} <= {c["hint"] for c in ica["comps"]}
    img = an.images.requestImage(ica["comps"][0]["topo"].split("/")[-1], None)[0]
    assert img.width() == 44
    an.vm.jump_to(60.0, span=20.0)
    an.showIca("components")
    pk = an.vm.render(500, 400)
    assert an.vm.montage == "ica" and pk.panes[0].rows == an.vm.ica.component_names and "ICA成分" in pk.status and "不保存" in pk.status
    eye = next(c["index"] for c in ica["comps"] if c["hint"] == "疑似眼动")
    an.toggleIcaComponent(eye)
    assert an.ica["comps"][eye]["removed"] and an.ica["removed"] == 1
    an.showIca("clean")
    pk = an.vm.render(500, 400)
    assert pk.panes[0].rows == CH and "去除后" in pk.status and f"[{eye + 1}]" in pk.status
    # the displayed signal really lacks the blinks: frontal channel vs. its recorded version
    raw = an.vm._samples_for(an.vm.sources["S0"], 60.0, 80.0, None)
    an.vm.montage = "ica_clean"
    _, m = an.vm._rows()
    clean = an.vm._samples_for(an.vm.sources["S0"], 60.0, 80.0, m)
    fp1 = CH.index("Fp1")
    assert np.abs(clean[fp1]).max() < np.abs(raw[fp1]).max() * 0.7 and np.allclose(clean[CH.index("O1")], raw[CH.index("O1")], atol=raw[CH.index("O1")].std() * 1.0)
    an.showIca("recorded")
    assert an.vm.montage == "as_recorded"
    an.clearIca()
    assert an.vm.ica is None and an.ica["fitted"] is False
    assert not list(tmp_path.glob("*ica*"))  # nothing was written


def test_too_short_selection_and_a_gone_model_fall_back(tmp_path):
    an, _ = make(tmp_path)
    an.vm.set_selection(10.0, 20.0)
    an.fitIca()
    assert "太短" in an.ica["message"] or "至少" in an.ica["message"]
    an.vm.set_selection(10.0, 100.0)
    an.fitIca()
    assert wait(lambda: an.vm.ica is not None)
    an.vm.set_montage("ica")
    an.vm.set_ica(None)
    assert an.vm.montage == "as_recorded"
    with pytest.raises(ValueError):
        an.vm.toggle_ica_component(0)


def test_ica_of_a_stage_made_of_pairs_is_fitted_on_its_rows_and_laid_only_on_that_stage(tmp_path):
    from eegstudio.viewer_core.display import apply_montage, montage_matrix
    x, _, _ = mixture(seconds=120, seed=11)
    names, m = montage_matrix("bipolar", CH)
    pairs = apply_montage(x, m).astype(np.float32)
    vm = ViewModel({"S0": ArraySource("S0", "原始", CH, FS, x.astype(np.float32)), "S5": ArraySource("S5", "双极", names, FS, pairs, reference="bipolar")}, CH, 120.0)
    an = AnalysisBackend(ViewerBackend(vm, [("S0", "原始"), ("S5", "双极")]), cache_dir=tmp_path)
    vm.set_step(0, "S0")
    vm.set_step(1, "S5")
    an.viewer.setActivePane(1)  # the analysis follows the pane of pairs
    vm.set_selection(10.0, 100.0)
    an.fitIca()
    assert wait(lambda: not an.ica["busy"])
    assert an.ica["fitted"] and vm.ica.names == names and "电极对" in an.ica["message"] and "没有头皮图" in an.ica["message"]
    an.viewer.setPaneMontage(1, "ICA 成分（回顾性）")  # the pane the model was fitted on
    assert vm.pane_montage[1] == "ica" and an.viewer._note == ""
    pk = vm.render(300, 400)
    assert pk.panes[1].rows[0] == "IC1" and pk.panes[0].rows == CH
    an.viewer.setPaneMontage(0, "ICA 成分（回顾性）")  # the electrode pane has other rows: said, not applied
    assert vm.pane_montage[0] == "as_recorded" and "另一组通道" in an.viewer._note
    vm.set_step(1, "S0")  # that pane now shows electrodes: its components are not made for them
    assert vm.render(300, 400).panes[1].rows == CH
