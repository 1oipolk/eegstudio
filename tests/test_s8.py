"""S8 (the model over every record): the final-signal input of the detectors, the work folder's S8 settings, and what a scan job carries."""
import json

import numpy as np
import pytest
from PyQt6.QtCore import QCoreApplication

from eegstudio.detectors.base import BranchReader, ResultReader, integrity_masks
from eegstudio.ingest.scalp_record import ScalpRecord
from test_timeline_state import project  # noqa: F401  (E0, E2 processed)

pytest.importorskip("PyQt6.QtQuick")


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def _result(project, rid="E0"):
    w = project.work_dir(rid)
    return w / "results" / json.loads((w / "current.json").read_text())["result"]


def test_the_final_signal_reader_reads_s7_with_its_masks_and_is_another_input_than_the_raw_one(project):
    res = _result(project)
    r = ResultReader(str(res))
    sig = np.load(res / "processed.npy")
    assert r.fs == 250.0 and r.samples == sig.shape[1] and r.duration == pytest.approx(sig.shape[1] / 250.0) and r.record.names == r.names
    x = r(1.0, 3.0, ["Fp1", "Cz", "Nope"])
    assert x.shape == (3, 500) and np.isnan(x[2]).all()  # a channel the result does not have
    i = r.names.index("Fp1")
    masked = any(m["channel"] == "Fp1" and m["start"] < 3.0 and m["end"] > 1.0 for m in r.masks)
    assert masked or np.allclose(x[0], sig[i, 250:750])
    q = json.loads((res / "quality.json").read_text(encoding="utf-8"))
    hard = next((m for m in integrity_masks(q["masks"]) if m["end"] - m["start"] > 0.1), None)
    if hard is not None:  # a mask of a broken signal (flat, clipped, not a number) is empty (NaN) in what the model reads
        y = r(hard["start"], hard["end"], [hard["channel"]])
        assert np.isnan(y[0, 1:-1]).all()
    warm = next((m for m in q["masks"] if m["reason"] == "filter_warmup" and m["end"] - m["start"] > 0.1), None)
    if warm is not None:  # the warm-up of the filters is bookkeeping, not a broken signal: the model reads it
        assert not np.isnan(r(warm["start"], warm["end"], [warm["channel"]])).any()
    raw = BranchReader(ScalpRecord(project.entry("E0").path), json.loads((res / "fitted.json").read_text(encoding="utf-8"))["masks"])
    assert r.fingerprint() != raw.fingerprint() and r.fingerprint() == ResultReader(str(res)).fingerprint()  # (the scan cache tells the two inputs apart)


def test_s8_settings_are_kept_with_the_work_folder_and_reach_the_scan_job(project, tmp_path):
    from eegstudio.pipeline.group import GroupSession
    from eegstudio.ui.label_backend import LabelBackend
    from eegstudio.ui.prep_backend import PrepBackend
    from eegstudio.labels.store import LabelStore
    from eegstudio.viewer_core.source import ArraySource
    from eegstudio.viewer_core.viewmodel import ViewModel
    from eegstudio.ui.viewer_backend import ViewerBackend
    prep = PrepBackend(GroupSession(project, jobs=1))
    assert prep.detect_settings() == dict(auto=True, detectors=["EventNet"], source="raw")  # the default: the raw signal, each model's own preprocessing
    changed = []
    prep.detectChanged.connect(lambda: changed.append(1))
    prep.setDetectOption("source", "final")
    prep.setDetectOption("detector", "DINO-EEG")
    prep.setDetectOption("source", "nonsense")
    assert prep.detect_settings() == dict(auto=True, detectors=["DINO-EEG"], source="final") and changed == [1, 1]  # ("detector": that one model only)
    assert PrepBackend(GroupSession(project, jobs=1)).detect["sourceIndex"] == 1  # kept
    vm = ViewModel({"S0": ArraySource("S0", "原始", ["Fp1"], 250.0, np.zeros((1, 2500), np.float32))}, ["Fp1"], 10.0)
    lb = LabelBackend(ViewerBackend(vm, [("S0", "原始")]), LabelStore(tmp_path / "l", 10.0, []), "rec", "scalp", None, tmp_path / "det", "t")
    lb.set_scan_options("DINO-EEG", "final")
    lb.records[0]["result"] = str(_result(project))
    job = lb._job_record(lb.records[0])
    assert lb.detector == "DINO-EEG" and list(lb.runDetectors) == ["DINO-EEG"] and lb.threshold == 0.37 and job["source"] == "final" and job["result"] == lb.records[0]["result"]
    asked = []
    lb.optionsChanged.connect(lambda: asked.append(lb.source))
    lb.setSource("raw")
    assert asked == ["raw"] and lb._job_record(lb.records[0])["source"] == "raw"



def test_s8_can_run_several_models_and_a_file_of_one_model_is_still_read(project, tmp_path):
    import json
    from eegstudio.pipeline.group import GroupSession
    from eegstudio.ui.prep_backend import PrepBackend
    prep = PrepBackend(GroupSession(project, jobs=1))
    seen = []
    prep.detectChanged.connect(lambda: seen.append(1))
    prep.setDetectorOn("DINO-EEG", True)
    assert prep.detect_settings()["detectors"] == ["EventNet", "DINO-EEG"] and prep.detect["names"] == ["EventNet", "DINO-EEG"] and seen == [1]
    prep.setDetectorOn("DINO-EEG", True)  # (nothing changes: no signal)
    assert seen == [1]
    prep.setDetectorOn("EventNet", False)
    assert prep.detect_settings()["detectors"] == ["DINO-EEG"]
    prep.setDetectorOn("DINO-EEG", False)  # the last one stays
    assert prep.detect_settings()["detectors"] == ["DINO-EEG"]
    path = prep._detect_path()
    path.write_text(json.dumps(dict(auto=False, detector="DINO-EEG", source="final")), encoding="utf-8")  # (a work folder of before: one model)
    assert PrepBackend(GroupSession(project, jobs=1)).detect_settings() == dict(auto=False, detectors=["DINO-EEG"], source="final")
