"""Export of the raw stage (the signal as the import extracted it): lossless EDF+ (digital values = the ADC counts), streamed NPZ, both branches, the page and the command line."""
import csv
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from eegstudio.export import export_records
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.io_edf import read_edf, write_edf_counts
from test_export import _with_labels
from test_timeline_state import project  # noqa: F401  (E0, E2 processed; S1 raw only)


def _digital(path: Path, n_signals: int) -> list[np.ndarray]:
    """The EDF's stored 16-bit values per ordinary signal (no scaling), for comparing with the counts."""
    raw = Path(path).read_bytes()
    ns, n_rec = int(raw[252:256]), int(raw[236:244])
    spr = [int(raw[256 + ns * 216 + i * 8:256 + ns * 216 + (i + 1) * 8]) for i in range(ns)]
    data = np.frombuffer(raw[256 * (ns + 1):], "<i2")[:n_rec * sum(spr)].reshape(n_rec, sum(spr))
    out, off = [], 0
    for k in range(n_signals):
        out.append(data[:, off:off + spr[k]].reshape(-1))
        off += spr[k]
    return out


def test_counts_are_written_as_they_are_and_read_back_as_uv(tmp_path):
    rng = np.random.default_rng(3)
    counts = rng.integers(-2000, 2000, (3, 500 * 4 + 7)).astype(np.int16)  # not a whole number of records
    counts[0, 5], counts[0, 6] = -32768, 32767  # the rails stay the rails
    gains = [0.09765625, 0.390625, 0.09765625]
    anns = [(1.0, 2.0, "SEIZURE"), (3.5, None, "doctor onset: x")]
    info = write_edf_counts(tmp_path / "c.edf", counts, gains, ["Fp1", "A'1", "EKG"], 500.0, datetime(2025, 9, 25, 16, 5, 8), anns, prefilter="raw: no software filter")
    assert info["annotations"] == 2
    d = _digital(tmp_path / "c.edf", 3)
    for k in range(3):
        assert np.array_equal(d[k][:counts.shape[1]], counts[k])  # nothing re-quantised
        assert not d[k][counts.shape[1]:].any()  # the padding of the last record
    e = read_edf(tmp_path / "c.edf")
    assert e.annotations == anns and e.fs == [500.0] * 3 and e.header["patient"] == "X X X X"
    for k, g in enumerate(gains):
        assert np.abs(e.signals[k][:counts.shape[1]] - counts[k] * g).max() < 1e-6 * 65536 * g  # the 8-character header range: < 1e-6 of the range
    with pytest.raises(ValueError, match="positive gain"):
        write_edf_counts(tmp_path / "bad.edf", counts, [0.1, 0.0, 0.1], ["a", "b", "c"], 500.0, datetime(2025, 1, 1))


def test_an_independent_reader_sees_the_counts_and_the_uv(tmp_path):
    pyedflib = pytest.importorskip("pyedflib")  # (when installed)
    counts = np.random.default_rng(4).integers(-30000, 30000, (2, 1000 * 3)).astype(np.int16)
    write_edf_counts(tmp_path / "c.edf", counts, [0.09765625, 0.390625], ["Fp1", "A'1"], 1000.0, datetime(2025, 1, 1), [(0.5, 1.0, "SEIZURE")])
    f = pyedflib.EdfReader(str(tmp_path / "c.edf"))
    try:
        assert f.filetype == 1 and list(f.readAnnotations()[2]) == ["SEIZURE"]
        assert np.array_equal(f.readSignal(1, digital=True), counts[1])
        assert np.abs(f.readSignal(0) - counts[0] * 0.09765625).max() < 0.01
    finally:
        f.close()


def test_eeg_raw_stage_needs_no_result_and_keeps_the_counts(project, tmp_path):
    _with_labels(project)
    out = tmp_path / "raw"
    s = export_records(project, ["E0", "S1"], out, "edf", stage="raw", operator="tester")
    assert [r["id"] for r in s["records"]] == ["E0", "S1"] and s["skipped"] == []  # S1 has no result: the raw stage does not need one
    assert s["stage"] == "raw" and s["branch"] == "eeg" and s["contents"]["masks"] is False and "stage 'raw'" in s["note"]
    e0 = s["records"][0]
    rec = ScalpRecord(project.entry("E0").path)
    assert e0["files"] == ["E0.edf"] and e0["channels"] == rec.names and e0["fs"] == rec.fs and e0["samples"] == rec.samples and e0["stage"] == "raw"
    assert e0["uv_per_count"] == [c["uv_per_count"] for c in rec.channels] and e0["seizure_status"] == "seizure"
    assert not (out / "E0_masks.tsv").exists()
    counts = np.load(rec.path / "signal.npy")
    d = _digital(out / "E0.edf", len(rec.names))
    assert all(np.array_equal(d[k][:rec.samples], counts[k]) for k in range(len(rec.names)))
    edf = read_edf(out / "E0.edf")
    assert edf.fs[0] == rec.fs and next(a for a in edf.annotations if a[2] == "SEIZURE")[:2] == (20.0, 12.5) and any(a[2].startswith("doctor onset") for a in edf.annotations)
    rows = list(csv.DictReader(open(out / "labels.csv", encoding="utf-8-sig")))
    assert any(r["record"] == "E0" and r["source"] == "final" for r in rows)
    assert json.loads((out / "export.json").read_text(encoding="utf-8"))["stage"] == "raw"
    # the final stage still says so too, and still skips a record without a result
    fin = export_records(project, ["E0", "S1"], tmp_path / "fin", "edf")
    assert fin["stage"] == "final" and [r["id"] for r in fin["skipped"]] == ["S1"]
    with pytest.raises(ValueError):
        export_records(project, ["E0"], tmp_path / "x", "edf", stage="S3")


def test_eeg_raw_npz_is_counts_times_gain_and_follows_the_channel_choice(project, tmp_path):
    out = tmp_path / "npz"
    s = export_records(project, ["E2"], out, "npz", stage="raw", channels=["fp1", "CZ"])
    rec = ScalpRecord(project.entry("E2").path)
    z = np.load(out / "E2.npz")
    assert list(z["channels"]) == ["Fp1", "Cz"] and str(z["stage"]) == "raw" and float(z["fs"]) == rec.fs and z["signal"].dtype == np.float32
    counts = np.load(rec.path / "signal.npy")
    rows = [rec.names.index("Fp1"), rec.names.index("Cz")]
    assert np.array_equal(z["signal"], counts[rows].astype(np.float32) * z["uv_per_count"][:, None].astype(np.float32))
    assert np.allclose(z["signal"], rec.read_uv(0, rec.samples, ["Fp1", "Cz"]))
    r = s["records"][0]
    assert r["channels"] == ["Fp1", "Cz"] and "Fp1" not in r["channels_left_out"] and len(r["channels_left_out"]) == len(rec.names) - 2
    none = export_records(project, ["E2"], tmp_path / "none", "npz", stage="raw", channels=["Q9"])
    assert none["records"] == [] and "一个也不在" in none["skipped"][0]["reason"]


def test_a_row_without_a_known_gain_is_left_out_and_said(project, tmp_path):
    rec = ScalpRecord(project.entry("E2").path)
    meta = json.loads((rec.path / "meta.json").read_text(encoding="utf-8"))
    meta["channels"][1]["uv_per_count"] = None
    (rec.path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    s = export_records(project, ["E2"], tmp_path / "g", "edf", stage="raw")
    r = s["records"][0]
    assert r["channels_without_gain"] == [rec.names[1]] and rec.names[1] not in r["channels"] and len(r["channels"]) == len(rec.names) - 1


# ----------------------------------------------------------------------------------------------------------------- sEEG branch
def test_seeg_raw_stage_has_every_contact_and_the_stimulations(tmp_path):
    from eegstudio.seeg import export as ex
    from test_seeg_export_labels import make
    rec, ses = make(tmp_path)
    ses.remove(["H'4"], "x")  # a decision of a later step: the raw stage still has the contact
    out = tmp_path / "out"
    s = ex.export_records([(rec, ses)], out, "edf", stage="raw", signals=())
    r = s["records"][0]
    assert s["stage"] == "raw" and s["branch"] == "seeg" and r["files"] == ["R1.edf", "R1_stim.tsv"] and r["channels"] == rec.names and "H'4" in r["channels"]
    counts = np.load(rec.path / "signal.npy")
    d = _digital(out / "R1.edf", len(rec.names))
    assert all(np.array_equal(d[k][:rec.samples], counts[k]) for k in range(len(rec.names)))
    e = read_edf(out / "R1.edf")
    texts = [a[2] for a in e.annotations]
    assert e.fs[0] == rec.fs and any(t.startswith("stim A'1-A'2") for t in texts) and any(t.startswith("doctor onset") for t in texts)
    rows = list(csv.DictReader(open(out / "labels.csv", encoding="utf-8-sig")))
    assert {r["source"] for r in rows} >= {"doctor", "stim"} and all(r["modality"] == "seeg" for r in rows)
    z_out = tmp_path / "npz"
    ex.export_records([(rec, ses)], z_out, "npz", stage="raw", stim=False, channels=["a'1", "H'4"])
    z = np.load(z_out / "R1.npz")
    assert list(z["channels"]) == ["A'1", "H'4"] and np.allclose(z["signal"], rec.read_uv(0, rec.samples, ["A'1", "H'4"])) and not (z_out / "R1_stim.tsv").exists()


def test_command_line_stage_raw(project, tmp_path, capsys):
    from eegstudio.cli import main
    out = tmp_path / "cli"
    assert main(["export", str(project.records_dir), "--work", str(project.work_root), "--out", str(out), "--stage", "raw", "--format", "npz", "--ids", "S1"]) == 0
    j = json.loads((out / "export.json").read_text(encoding="utf-8"))
    assert j["stage"] == "raw" and [r["id"] for r in j["records"]] == ["S1"] and (out / "S1.npz").exists()


# ----------------------------------------------------------------------------------------------------------------- the page
def test_the_page_offers_every_record_and_the_records_own_rows_at_the_raw_stage(project, tmp_path):
    pytest.importorskip("PyQt6.QtQuick")
    from PyQt6.QtCore import QCoreApplication
    from eegstudio.ui.app import make_store
    from eegstudio.ui.export_backend import ExportBackend
    app = QCoreApplication.instance() or QCoreApplication([])
    be = ExportBackend(project, make_store, "tester")
    be.refresh()
    can = {r["id"]: r["canExport"] for r in be.rows}
    assert can["S1"] is False and can["E0"] is True and be.stage == "final"
    final_rows = [c["name"] for c in be.channelState]
    be.toggleChannel(final_rows[0])
    be.setStage("raw")
    assert be.stage == "raw" and be.channels == ""  # the choice starts again: the rows differ
    assert all(r["canExport"] and r["picked"] for r in be.rows)  # (a stage switch picks every record that can go at it)
    names = [c["name"] for c in be.channelState]
    assert "T1" in names  # S1's own rows (an electrode no result of E0 / E2 has)
    be.setFolder(str(tmp_path / "page"))
    be.run()
    assert be.wait_idle(120000)
    for _ in range(20):
        app.processEvents()
    assert "原始信号" in be.message, be.message
    j = json.loads((tmp_path / "page" / "export.json").read_text(encoding="utf-8"))
    assert j["stage"] == "raw" and {r["id"] for r in j["records"]} == {r["id"] for r in be.rows}
    be.setStage("final")
    assert not next(r for r in be.rows if r["id"] == "S1")["picked"]  # back at the final stage: S1 cannot go
