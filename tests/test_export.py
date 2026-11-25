"""Export of the final signal and the labels: the EDF+ writer (read back with an independent reader when one is installed), and export_records (EDF+ and NPZ)."""
import csv
import json
from datetime import datetime

import numpy as np
import pytest

from eegstudio.export import export_records
from eegstudio.io_edf import read_edf, write_edf
from test_timeline_state import project  # noqa: F401  (the fixture: E0, E2 processed; S1 raw only)


def test_edf_plus_keeps_the_signal_to_half_a_step_and_the_annotations_exactly(tmp_path):
    rng = np.random.default_rng(1)
    x = rng.normal(0, 40, (3, 250 * 7 + 11)).astype(np.float32)  # not a whole number of records: the last one is padded
    x[2] = 5.0  # a flat channel
    anns = [(1.5, 2.25, "SEIZURE"), (3.0, None, "doctor onset: Sezure--on 发作"), (6.9, 0.5, "model EventNet 0.91")]
    info = write_edf(tmp_path / "a.edf", x, ["Fp1", "F3", "Cz"], 250.0, datetime(2025, 12, 1, 10, 0, 5), anns, prefilter="HP:0.5Hz")
    assert info["records"] == 8 and info["annotations"] == 3
    e = read_edf(tmp_path / "a.edf")
    assert e.labels == ["EEG Fp1", "EEG F3", "EEG Cz"] and e.fs == [250.0] * 3 and e.start == datetime(2025, 12, 1, 10, 0, 5)
    assert e.header["reserved"] == "EDF+C" and e.header["patient"] == "X X X X"  # no patient information
    assert e.annotations == anns
    for k in range(3):
        step = (info["physical_max"][k] - info["physical_min"][k]) / 65535
        assert np.abs(e.signals[k][:x.shape[1]] - x[k]).max() <= step / 2 + 1e-6
    pyedflib = pytest.importorskip("pyedflib")  # (an independent reader, when installed)
    f = pyedflib.EdfReader(str(tmp_path / "a.edf"))
    try:
        assert f.filetype == 1 and list(f.getSignalLabels()) == e.labels and list(f.readAnnotations()[2]) == [a[2] for a in anns]
        assert np.allclose(f.readSignal(0)[:x.shape[1]], e.signals[0][:x.shape[1]])
    finally:
        f.close()


def test_a_range_too_long_for_the_header_is_shortened_outwards_so_nothing_is_clipped(tmp_path):
    x = np.zeros((2, 250 * 2), np.float32)
    x[0, 10], x[0, 20] = -12345.6789, 23456.7891  # 10 characters: the header keeps 8 ("-12345.7" would cut the minimum)
    x[1, 5], x[1, 6] = -0.0004321, 0.0004321
    info = write_edf(tmp_path / "r.edf", x, ["Fp1", "Cz"], 250.0, datetime(2025, 12, 1, 10, 0, 0), [])
    assert info["physical_min"][0] <= -12345.6789 and info["physical_max"][0] >= 23456.7891
    e = read_edf(tmp_path / "r.edf")
    for k in range(2):
        step = (info["physical_max"][k] - info["physical_min"][k]) / 65535
        assert np.abs(e.signals[k][:x.shape[1]] - x[k]).max() <= step / 2 + 1e-6


def test_a_sample_rate_without_whole_samples_per_second_gets_longer_records(tmp_path):
    x = np.zeros((1, 2560), np.float32)
    info = write_edf(tmp_path / "b.edf", x, ["Fp1"], 256.5, datetime(2025, 1, 1), [])
    assert info["record_seconds"] == 2 and info["samples_per_record"] == 513


def _with_labels(project, rid="E0"):
    from eegstudio.ingest.scalp_record import ScalpRecord
    from eegstudio.ui.app import make_store
    st = make_store(ScalpRecord(project.entry(rid).path), project.work_dir(rid) / "labels")
    st.operator = "t"
    st.add_manual(20.0, 32.5, "seen")
    return st


def test_export_edf_writes_one_file_per_processed_record_with_its_labels_and_a_summary(project, tmp_path):
    _with_labels(project)
    out = tmp_path / "out"
    s = export_records(project, ["E0", "E2", "S1"], out, "edf", operator="tester")
    assert [r["id"] for r in s["records"]] == ["E0", "E2"] and [r["id"] for r in s["skipped"]] == ["S1"]  # S1 has no result
    e0 = next(r for r in s["records"] if r["id"] == "E0")
    assert e0["seizure_status"] == "seizure" and e0["final_segments"] == 1 and e0["files"] == ["E0.edf", "E0_masks.tsv"] and e0["resolution_uv"]
    assert next(r for r in s["records"] if r["id"] == "E2")["seizure_status"] == "unknown"  # nothing marked, not reviewed: unknown, not "no seizure"
    edf = read_edf(out / "E0.edf")
    assert ("SEIZURE" in [a[2] for a in edf.annotations]) and next(a for a in edf.annotations if a[2] == "SEIZURE")[:2] == (20.0, 12.5)
    assert any(a[2].startswith("doctor onset") for a in edf.annotations)  # the doctor's seizure start of the fixture's LOG
    assert edf.fs[0] == e0["fs"] and len(edf.labels) == len(e0["channels"])
    sig = np.load(project.work_dir("E0") / "results" / json.loads((project.work_dir("E0") / "current.json").read_text())["result"] / "processed.npy")
    assert np.abs(edf.signals[0][:sig.shape[1]] - sig[0]).max() <= e0["resolution_uv"][0] / 2 + 1e-6
    rows = list(csv.DictReader(open(out / "labels.csv", encoding="utf-8-sig")))
    fin = next(r for r in rows if r["source"] == "final")
    assert fin["record"] == "E0" and fin["start_clock"] == "2025-01-01 08:00:20.000" and float(fin["end_s"]) == 32.5
    summary = json.loads((out / "export.json").read_text(encoding="utf-8"))
    assert summary["file_format"] == "edf" and "no label does NOT mean no seizure" in summary["note"]
    assert (out / "E0_masks.tsv").read_text(encoding="utf-8").startswith("channel\tonset_s")


def test_export_npz_holds_the_signal_masks_and_labels(project, tmp_path):
    _with_labels(project)
    s = export_records(project, ["E0"], tmp_path / "n", "npz", model=False)
    z = np.load(tmp_path / "n" / "E0.npz")
    assert z["signal"].dtype == np.float32 and z["signal"].shape[0] == len(z["channels"]) and float(z["fs"]) == s["records"][0]["fs"] and str(z["record_id"]) == "E0"
    lab = json.loads(str(z["labels"]))
    assert lab["finals"][0]["start"] == 20.0 and lab["finals"][0]["source"] == "human" and lab["seizure_status"] == "seizure" and "model" not in lab
    assert len(z["mask_start"]) == len(z["mask_end"]) == len(z["mask_status"]) and z["mask_channel"].dtype == np.int16
    with pytest.raises(ValueError):
        export_records(project, ["E0"], tmp_path / "x", "mat")


def test_export_can_write_only_some_of_the_channels(project, tmp_path):
    _with_labels(project)
    full = export_records(project, ["E0"], tmp_path / "all", "edf")
    names = full["records"][0]["channels"]
    pick = [names[0].lower(), names[2]]  # (any case)
    s = export_records(project, ["E0", "E2"], tmp_path / "some", "edf", channels=pick)
    e0 = next(r for r in s["records"] if r["id"] == "E0")
    assert e0["channels"] == [names[0], names[2]] and e0["channels_left_out"] == [n for n in names if n not in e0["channels"]] and s["contents"]["channels"] == pick
    edf, whole = read_edf(tmp_path / "some" / "E0.edf"), read_edf(tmp_path / "all" / "E0.edf")
    assert len(edf.labels) == 2 and np.allclose(edf.signals[0], whole.signals[0], atol=1e-3) and np.allclose(edf.signals[1], whole.signals[2], atol=1e-3)
    masks = (tmp_path / "some" / "E0_masks.tsv").read_text(encoding="utf-8").splitlines()[1:]
    assert all(line.split("\t")[0] in e0["channels"] for line in masks)  # the masks of the channels that are not written are not written either
    z = export_records(project, ["E0"], tmp_path / "npz", "npz", channels=[names[1]])
    assert np.load(tmp_path / "npz" / "E0.npz")["signal"].shape[0] == 1 and list(np.load(tmp_path / "npz" / "E0.npz")["channels"]) == [names[1]]
    none = export_records(project, ["E0"], tmp_path / "none", "edf", channels=["Nope"])
    assert none["records"] == [] and "一个也不在" in none["skipped"][0]["reason"]
    assert export_records(project, ["E0"], tmp_path / "empty", "edf", channels=[])["records"][0]["channels"] == names  # empty: all of them
