import json

import numpy as np
import pytest

from eegstudio.cli import main
from eegstudio.ingest.scalp_record import ScalpRecord
from nkfile import EEG_LAYOUT, SEEG_ONLY_LAYOUT, SEEG_SCALP_LAYOUT, write_recording


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "src"
    write_recording(r, "EEGREC", EEG_LAYOUT, seed=1, fs=500, samples=5000)
    write_recording(r, "SCALPSEEG", SEEG_SCALP_LAYOUT, seed=2, fs=500, samples=5000)
    write_recording(r, "SEEGONLY", SEEG_ONLY_LAYOUT, seed=3, fs=500, samples=5000)
    return r


def test_survey_confirm_extract_process_end_to_end(root, tmp_path, capsys):
    plan = tmp_path / "plan.json"
    assert main(["ingest-survey", str(root), "--out", str(plan)]) == 0
    assert "3 records, 3 layouts" in capsys.readouterr().out
    assert main(["ingest-extract", str(plan), "--out", str(tmp_path / "rec")]) == 0  # nothing confirmed yet: everything skipped
    assert not (tmp_path / "rec" / "EEGREC").exists()
    with pytest.raises(SystemExit):  # --by is required
        main(["ingest-confirm", str(plan), "--all-defaults"])
    assert main(["ingest-confirm", str(plan), "--by", "tester"]) == 2  # neither --layout nor --all-defaults
    assert main(["ingest-confirm", str(plan), "--by", "tester", "--all-defaults"]) == 0
    assert main(["ingest-extract", str(plan), "--out", str(tmp_path / "rec")]) == 0
    manifest = json.loads((tmp_path / "rec" / "ingest_manifest.json").read_text(encoding="utf-8"))["results"]
    assert manifest["EEGREC"] == "done" and manifest["SCALPSEEG"] == "done" and manifest["SEEGONLY:seeg"].startswith("skipped: no output folder")  # (the sEEG-only file goes to the sEEG branch; no --out-seeg given)
    with ScalpRecord(tmp_path / "rec" / "EEGREC") as s:
        assert s.samples == 5000 and len(s.names) == 25
    out = tmp_path / "proc"
    assert main(["process", str(tmp_path / "rec" / "EEGREC"), "--out", str(out), "--reference", "average", "--interpolate"]) == 0
    proc = np.load(out / "processed.npy")
    assert proc.shape == (19, 2500) and np.isfinite(proc).all()  # 500 Hz in, 250 Hz out
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep["causal"] is True
    # the bipolar reference: the pairs of a preset, or the person's own; refused with a reason when they cannot be made
    bip = tmp_path / "bip"
    assert main(["process", str(tmp_path / "rec" / "EEGREC"), "--out", str(bip), "--reference", "bipolar"]) == 0
    fitted = json.loads((bip / "fitted.json").read_text(encoding="utf-8"))
    assert np.load(bip / "processed.npy").shape == (18, 2500) and fitted["output_names"][:2] == ["Fp1-F3", "F3-C3"] and len(fitted["names"]) == 19
    mine = tmp_path / "mine"
    assert main(["process", str(tmp_path / "rec" / "EEGREC"), "--out", str(mine), "--reference", "bipolar", "--bipolar-pairs", "Fp1 - Cz, T3-T4"]) == 0
    assert json.loads((mine / "fitted.json").read_text(encoding="utf-8"))["output_names"] == ["Fp1-Cz", "T3-T4"] and np.load(mine / "processed.npy").shape == (2, 2500)
    assert main(["process", str(tmp_path / "rec" / "EEGREC"), "--out", str(tmp_path / "x1"), "--reference", "bipolar", "--bipolar-pairs", "Fp1"]) == 2  # not a pair
    assert main(["process", str(tmp_path / "rec" / "EEGREC"), "--out", str(tmp_path / "x2"), "--reference", "bipolar", "--bipolar-pairs", "A1-T3"]) == 2  # no such electrode
    assert not (tmp_path / "x1").exists() and not (tmp_path / "x2").exists()


def test_confirming_a_single_layout_with_ekg(root, tmp_path):
    plan = tmp_path / "plan.json"
    main(["ingest-survey", str(root), "--out", str(plan)])
    d = json.loads(plan.read_text(encoding="utf-8"))
    fp = next(r["layout"] for r in d["records"] if r["id"] == "SCALPSEEG")
    assert main(["ingest-confirm", str(plan), "--by", "tester", "--layout", fp, "--include-aux", "EKG"]) == 0
    assert main(["ingest-extract", str(plan), "--out", str(tmp_path / "rec"), "--only", "SCALPSEEG"]) == 0
    with ScalpRecord(tmp_path / "rec" / "SCALPSEEG") as s:
        assert "EKG" in s.names and len(s.names) == 20


def test_ablate_writes_a_report(root, tmp_path, capsys):
    plan = tmp_path / "plan.json"
    assert main(["ingest-survey", str(root), "--out", str(plan)]) == 0
    assert main(["ingest-confirm", str(plan), "--by", "tester", "--all-defaults"]) == 0
    assert main(["ingest-extract", str(plan), "--out", str(tmp_path / "rec")]) == 0
    out = tmp_path / "abl"
    assert main(["ablate", str(tmp_path / "rec" / "EEGREC"), "--out", str(out), "--seconds", "10", "--variants", "plain,interp,full:hp→repair,full"]) == 0
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "| interp |" in md and "| full:hp→repair |" in md and (out / "bench.json").exists()
    assert main(["ablate", str(tmp_path / "rec" / "EEGREC"), "--out", str(out), "--variants", "interp"]) == 2  # no reference variant


def test_window_size_argument():
    import argparse

    from eegstudio.cli import parse_size
    assert parse_size("1280x800") == (1280, 800) and parse_size("1100X680") == (1100, 680)
    for bad in ("1280", "axb", "100x100", "9000x9000", "1280x"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_size(bad)
