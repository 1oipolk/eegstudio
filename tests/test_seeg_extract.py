"""sEEG branch, M1: shafts, stimulation marks, one-pass extraction of the contacts (and of the scalp part together), resume, records. Synthetic files only."""
import json

import numpy as np
import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.nk import NkRecording
from eegstudio.ingest.plan import confirm_layout, survey
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.seeg import extract as sx
from eegstudio.seeg.record import SeegRecord, list_records
from eegstudio.seeg.shafts import adjacent_pairs, group_shafts, parse_contact, shaft_of, uid
from eegstudio.seeg.stim import parse_stim, parse_stim_text, stim_summary
from test_gain_rule import write_1200a

CORE = ["FP1", "FP2", "F7", "F3", "FZ", "F4", "F8", "T3", "C3", "CZ", "C4", "T4", "T5", "P3", "PZ", "P4", "T6", "O1", "O2"]
CONTACTS = [f"A'{i}" for i in range(1, 7)] + [f"B'{i}" for i in range(1, 5)] + ["D'1", "D'2"]
LAYOUT = CORE + ["F3X"] + CONTACTS + ["EKG", "ekg", "DC01", "D1", "D2", ""]  # D1/D2 are unused inputs named like the contacts D'1/D'2 without the prime


def test_contact_names_shafts_and_pairs():
    assert parse_contact("A'12") == ("A", 12) and parse_contact("F3") is None and parse_contact("EKG") is None and shaft_of("H'3") == "H"
    shafts = group_shafts(["A'1", "A'2", "B'1", "EKG", "A'3", "B'3"])
    assert [(s.name, s.numbers, s.complete) for s in shafts] == [("A", (1, 2, 3), True), ("B", (1, 3), False)]
    assert adjacent_pairs(shafts) == [("A'1", "A'2"), ("A'2", "A'3")]  # B'1 and B'3 are not neighbours
    assert adjacent_pairs(shafts, left_out={"A'2"}) == []  # the gap left by a removed contact is not bridged
    assert uid("seeg", 12) == "seeg:12" != uid("eeg", 12)


def test_stimulation_marks_are_paired_only_when_they_belong_together():
    def ev(*pairs):
        return [dict(text=t, time_seconds=s) for t, s in pairs]

    ok = parse_stim(ev(("REC START", 0), ("RESET ON", 55.14), ("Stim Start P'1-P'2 0.5 mA", 55.14), ("RESET OFF", 55.2), ("Stim Stop P'1-P'2 0.5 mA", 60.24),
                       ("Stim Start P'1-P'2 1.0 mA", 71.82), ("Stim Stop P'1-P'2 1.0 mA", 76.86)))
    assert [(s.start, s.end, s.contacts, s.ma, s.reset_on) for s in ok] == [(55.14, 60.24, ("P'1", "P'2"), 0.5, 55.14), (71.82, 76.86, ("P'1", "P'2"), 1.0, None)]
    # a start without its stop, then a stop of another pair: nothing is paired by order
    odd = parse_stim(ev(("Stim Start A'1-A'2 1.0 mA", 10), ("Stim Stop B'1-B'2 1.0 mA", 15), ("Stim Start A'1-A'2 2.0 mA", 30), ("Stim Stop A'1-A'2 2.0 mA", 400)))
    assert [(s.start, s.end) for s in odd] == [(10.0, None), (None, 15.0), (30.0, None), (None, 400.0)]
    assert sum(s.paired for s in odd) == 0  # (the second stop is 370 s after its start: not the same stimulation)
    sm = stim_summary(ok)
    assert sm["total"] == 2 and sm["paired"] == 2 and abs(sm["median_duration"] - 5.1) < 1e-6 and parse_stim_text("Stim Start A'1 - A'2 2.0 mA") is not None
    assert parse_stim_text("Sezure--on") is None and parse_stim_text("Stim Start junk") is None


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "src"
    words = write_1200a(r, "S128", LAYOUT, 128, fs=200, samples=1500, seed=3)
    only = write_1200a(r, "ONLY", CONTACTS + ["EKG", "DC01", "D1"], 512, fs=200, samples=900, seed=4)
    return r, words, only


def _confirmed(root_dir, **kw):
    plan = survey(root_dir)
    for lay in {x.layout for x in plan.records}:
        confirm_layout(plan, lay, by="tester", where_possible=True, **kw)
    return plan


def test_the_survey_types_the_synthetic_files(root):
    plan = _confirmed(root[0])
    got = {x.id: x.record_type for x in plan.records}
    assert got == {"S128": "seeg_with_scalp", "ONLY": "seeg_only"}


def test_both_branches_in_one_pass_exact_copies_and_one_read(root, tmp_path, monkeypatch):
    r, words, _ = root
    plan = _confirmed(r, branches=["eeg", "seeg"], include_aux_seeg=["EKG"])
    rec = next(x for x in plan.records if x.id == "S128")
    calls = []
    orig = NkRecording.read_adc

    def counting(self, a, b, columns=None):
        calls.append((a, b, tuple(columns or ())))
        return orig(self, a, b, columns)

    monkeypatch.setattr(NkRecording, "read_adc", counting)
    out = sx.extract_branches(rec, plan, tmp_path / "eeg", tmp_path / "seeg", chunk_samples=500, verify=True)
    monkeypatch.undo()
    assert len({c[2] for c in calls}) == 1 and len(calls) == 2 * 3  # one union read per chunk (3 chunks) and one more per chunk to verify: not once per branch
    with SeegRecord(out["seeg"]) as s, ScalpRecord(out["eeg"]) as e:
        assert s.meta["kind"] == "eegstudio_seeg_v1" and s.meta["branch"] == "seeg" and s.fs == 200 and s.samples == 1500
        assert s.names == CONTACTS + ["EKG"] and s.contacts == CONTACTS and s.aux == ["EKG"]  # the lower-case twin, the unused inputs and the empty name are not copied
        idx = [LAYOUT.index(n) for n in s.names]
        np.testing.assert_array_equal(s.read_digital(0, 1500), (words[:, idx].astype(np.int32) - 32768).T)
        assert s.uids == [f"seeg:{i}" for i in idx] and {c["uv_per_count"] for c in s.channels if c["kind"] == "seeg"} == {0.390625}
        assert [sh.name for sh in s.shafts] == ["A", "B", "D"] and s.shafts[0].numbers == (1, 2, 3, 4, 5, 6)
        assert s.channels[0]["shaft"] == "A" and s.channels[0]["contact"] == 1 and s.channels[-1]["shaft"] == ""  # (EKG is no contact)
        assert s.meta["extraction"]["verified"] and "D1" in s.meta["extraction"]["skipped"] and "DC01" in s.meta["extraction"]["skipped"] and "Fp1" in s.meta["extraction"]["skipped"] and "EKG#2" in s.meta["extraction"]["skipped"]
        assert [x["text"] for x in s.doctor_events["log"]] == ["REC START"] and s.stim_events == []
        np.testing.assert_allclose(s.read_uv(5, 15, ["A'2"])[0], s.read_digital(5, 15, ["A'2"])[0] * 0.390625)
        assert e.names[:19][0] == "Fp1" and e.fs == 200 and len(e.names) == 19
        np.testing.assert_array_equal(e.read_digital(0, 1500), (words[:, :19].astype(np.int32) - 32768).T)
    assert list_records(tmp_path / "seeg") == [out["seeg"]]
    again = sx.extract_branches(rec, plan, tmp_path / "eeg", tmp_path / "seeg")  # complete records are returned untouched
    assert again == out


def test_an_unsure_name_collision_does_not_mix_up_rows(root, tmp_path):
    """The contact D'1 and the unused input D1 are two channels with two source indices; only the contact is in the sEEG record."""
    r, words, _ = root
    plan = _confirmed(r, branches=["seeg"])
    rec = next(x for x in plan.records if x.id == "S128")
    out = sx.extract_seeg_record(rec, plan, tmp_path / "seeg")
    with SeegRecord(out) as s:
        i = s.names.index("D'1")
        assert s.channels[i]["source_index"] == LAYOUT.index("D'1") != LAYOUT.index("D1")
        np.testing.assert_array_equal(s.read_digital(0, 10, ["D'1"])[0], words[:10, LAYOUT.index("D'1")].astype(np.int32) - 32768)


def test_interrupted_run_resumes_and_gives_the_same_record(root, tmp_path):
    r, words, _ = root
    plan = _confirmed(r, branches=["eeg", "seeg"])
    rec = next(x for x in plan.records if x.id == "S128")
    n = {"k": 0}

    def cancel():
        n["k"] += 1
        return n["k"] > 2  # the third chunk is not written

    with pytest.raises(ex.Cancelled):
        sx.extract_branches(rec, plan, tmp_path / "eeg", tmp_path / "seeg", chunk_samples=500, cancelled=cancel)
    assert (tmp_path / "seeg" / "S128.partial" / "progress.json").exists() and not (tmp_path / "seeg" / "S128").exists()
    out = sx.extract_branches(rec, plan, tmp_path / "eeg", tmp_path / "seeg", chunk_samples=500)
    with SeegRecord(out["seeg"]) as s:
        idx = [LAYOUT.index(n_) for n_ in s.names]
        np.testing.assert_array_equal(s.read_digital(0, 1500), (words[:, idx].astype(np.int32) - 32768).T)


def test_a_seeg_only_file_has_no_eeg_branch_and_the_batch_reports_each_branch(root, tmp_path):
    r, _, only = root
    plan = _confirmed(r, branches=["eeg", "seeg"])
    res = ex.extract_batch(plan, tmp_path / "eeg", out_seeg=tmp_path / "seeg")
    assert res["S128"] == "done" and res["S128:seeg"] == "done" and "ONLY" not in res and res["ONLY:seeg"] == "done"  # (asked for both: the sEEG-only file gets the branch it can take)
    assert sorted(p.name for p in list_records(tmp_path / "seeg")) == ["ONLY", "S128"]
    with SeegRecord(tmp_path / "seeg" / "ONLY") as s:
        assert s.names == CONTACTS  # no aux chosen: contacts only (EKG was not chosen)
        np.testing.assert_array_equal(s.read_digital(0, 900), (only[:, :len(CONTACTS)].astype(np.int32) - 32768).T)
        assert {c["uv_per_count"] for c in s.channels} == {0.09765625}  # this file's gain word is 512
    # the defaults: the EEG branch where it is possible (unchanged for EEG files and sEEG files with scalp leads), the sEEG branch for a file with only contacts
    plan2 = _confirmed(r)
    by_id = {x.id: plan2.decision(x.layout).branches for x in plan2.records}
    assert by_id == {"S128": ["eeg"], "ONLY": ["seeg"]}
    res2 = ex.extract_batch(plan2, tmp_path / "eeg2")
    assert set(res2) == {"S128", "ONLY:seeg"} and res2["ONLY:seeg"].startswith("skipped: no output folder")
    with pytest.raises(ValueError, match="不能走 eeg"):  # one layout explicitly given a branch it cannot take: refused, with the reason
        confirm_layout(plan2, next(x.layout for x in plan2.records if x.id == "ONLY"), by="tester", branches=["eeg"])


def test_a_batch_without_an_sEEG_folder_says_so(root, tmp_path):
    plan = _confirmed(root[0], branches=["seeg"])
    res = ex.extract_batch(plan, tmp_path / "eeg")
    assert res["S128:seeg"].startswith("skipped: no output folder") and not (tmp_path / "eeg" / "S128").exists()
    manifest = json.loads((tmp_path / "eeg" / "ingest_manifest.json").read_text(encoding="utf-8"))
    assert "S128:seeg" in manifest["results"]


def test_command_line_survey_confirm_both_branches_extract(root, tmp_path, capsys):
    from eegstudio.cli import main
    plan = tmp_path / "plan.json"
    assert main(["ingest-survey", str(root[0]), "--out", str(plan)]) == 0
    assert main(["ingest-confirm", str(plan), "--by", "tester", "--all-defaults", "--branches", "eeg", "seeg", "--include-aux-seeg", "EKG"]) == 0
    assert main(["ingest-extract", str(plan), "--out", str(tmp_path / "eeg"), "--out-seeg", str(tmp_path / "seeg")]) == 0
    out = capsys.readouterr().out
    assert "'done': 3" in out or "done" in out
    assert sorted(p.name for p in list_records(tmp_path / "seeg")) == ["ONLY", "S128"]
    assert (tmp_path / "eeg" / "S128" / "done.json").exists() and not (tmp_path / "eeg" / "ONLY").exists()
