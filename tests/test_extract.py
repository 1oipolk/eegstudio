import json

import numpy as np
import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.plan import IngestPlan, confirm_all_defaults, confirm_layout, resolve_channels, survey
from eegstudio.ingest.scalp_record import ScalpRecord
from nkfile import EEG_LAYOUT, SEEG_ONLY_LAYOUT, SEEG_SCALP_LAYOUT, write_recording


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "src"
    words = {
        "EEGREC": write_recording(r, "EEGREC", EEG_LAYOUT, seed=1),
        "SCALPSEEG": write_recording(r / "sub", "SCALPSEEG", SEEG_SCALP_LAYOUT, seed=2, fs=200, samples=1500),
        "SEEGONLY": write_recording(r, "SEEGONLY", SEEG_ONLY_LAYOUT, seed=3, patient="Li Si"),
    }
    return r, words


def test_survey_types_layouts_and_sidecar_metadata(root):
    r, _ = root
    plan = survey(r)
    got = {x.id: x for x in plan.records}
    assert {k: v.record_type for k, v in got.items()} == {"EEGREC": "eeg_only", "SCALPSEEG": "seeg_with_scalp", "SEEGONLY": "seeg_only"}
    assert len({x.layout for x in plan.records}) == 3
    assert got["SCALPSEEG"].fs == 200 and got["EEGREC"].start_local == "2025-11-24T10:52:55" and got["EEGREC"].model == "JE-921A"
    assert got["EEGREC"].patient_key == got["SCALPSEEG"].patient_key != got["SEEGONLY"].patient_key  # same person, different person
    assert plan.summary()["types"] == {"eeg_only": 1, "seeg_with_scalp": 1, "seeg_only": 1}
    assert "Zhang" not in json.dumps([x.__dict__ for x in plan.records])


def test_extraction_needs_a_confirmed_layout_and_a_named_confirmer(root, tmp_path):
    r, _ = root
    plan = survey(r)
    rec = next(x for x in plan.records if x.id == "EEGREC")
    with pytest.raises(PermissionError):
        ex.extract_record(rec, plan, tmp_path / "out")
    with pytest.raises(ValueError):
        confirm_layout(plan, rec.layout, by="  ")
    with pytest.raises(KeyError):
        confirm_layout(plan, "nope", by="me")
    assert ex.extract_batch(plan, tmp_path / "out")["EEGREC"] == "skipped: layout not confirmed"


def test_scalp_signal_is_copied_exactly_and_seeg_is_only_registered(root, tmp_path):
    r, words = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    rec = next(x for x in plan.records if x.id == "SCALPSEEG")
    out = ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=400)
    with ScalpRecord(out) as s:
        assert s.names[:19] == [n for n in ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]]
        assert len(s.names) == 19 and s.fs == 200 and s.samples == 1500  # EKG is not included by default
        expect = (words["SCALPSEEG"][:, :19].astype(np.int32) - 32768).T
        np.testing.assert_array_equal(s.read_digital(0, 1500), expect)
        np.testing.assert_allclose(s.read_uv(10, 20, ["Fz"])[0], expect[8, 10:20] * 0.09765625)
        reg = s.seeg_registry
        assert [c["name"] for c in reg["contacts"]] == [f"A'{i}" for i in range(1, 11)] and reg["contacts"][0]["source_index"] == 19
        ev = s.doctor_events
        assert [e["text"] for e in ev["log"]] == ["REC START", "Sezure--on"] and ev["cmt"]["active_count"] == 1
        assert s.meta["extraction"]["verified"] and len(s.meta["extraction"]["signal_sha256"]) == 64
        assert "EKG" in s.meta["extraction"]["skipped"] or "ekg" in [x.lower() for x in s.meta["extraction"]["skipped"]]


def test_ekg_can_be_chosen_and_case_only_duplicates_stay_separate(root, tmp_path):
    r, words = root
    plan = survey(r)
    rec = next(x for x in plan.records if x.id == "SCALPSEEG")
    confirm_layout(plan, rec.layout, by="tester", include_aux=["EKG"])
    out = ex.extract_record(rec, plan, tmp_path / "out")
    with ScalpRecord(out) as s:
        assert s.names[-1] == "EKG" and "EKG#2" not in s.names and len(s.names) == 20
        np.testing.assert_array_equal(s.read_digital(0, 1500, ["EKG"])[0], words["SCALPSEEG"][:, 29].astype(np.int32) - 32768)  # first EKG, not 'ekg'
    names = [c.name for c in resolve_channels(rec, plan.decision(rec.layout)).skipped]
    assert "EKG#2" in names  # the lower-case twin is kept apart, not merged and not copied


def test_overrides_change_kind_and_duplicate_names_are_refused(root):
    r, _ = root
    plan = survey(r)
    rec = next(x for x in plan.records if x.id == "EEGREC")
    idx = next(c["index"] for c in rec.channels if c["name"] == "X1")
    confirm_layout(plan, rec.layout, by="tester", overrides={idx: {"kind": "scalp", "name": "Oz"}})
    cp = resolve_channels(rec, plan.decision(rec.layout))
    assert "Oz" in [c.name for c in cp.scalp]
    with pytest.raises(ValueError, match="unique"):  # a confirmation that makes two names the same is refused, and the confirmed decision stays as it was
        confirm_layout(plan, rec.layout, by="tester", overrides={idx: {"name": "Fp1"}})
    assert plan.decision(rec.layout).overrides[str(idx)]["name"] == "Oz"
    with pytest.raises(ValueError, match="kind"):
        confirm_layout(plan, rec.layout, by="tester", overrides={idx: {"kind": "banana"}})


def test_interrupted_extraction_resumes_and_a_changed_source_restarts(root, tmp_path):
    r, words = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    rec = next(x for x in plan.records if x.id == "EEGREC")
    calls = {"n": 0}

    def cancel_after_two():
        calls["n"] += 1
        return calls["n"] > 2

    with pytest.raises(ex.Cancelled):
        ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=300, cancelled=cancel_after_two)
    part = tmp_path / "out" / "EEGREC.partial"
    assert part.exists() and not (tmp_path / "out" / "EEGREC").exists()
    prog = json.loads((part / "progress.json").read_text())
    assert prog["next_sample"] == 600  # two chunks were committed
    out = ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=300)
    with ScalpRecord(out) as s:
        cols = [c["source_index"] for c in s.channels]
        np.testing.assert_array_equal(s.read_digital(0, 1000), (words["EEGREC"][:, cols].astype(np.int32) - 32768).T)
    assert not part.exists()


def test_source_change_during_a_pause_does_not_mix_old_and_new_data(root, tmp_path):
    r, _ = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    rec = next(x for x in plan.records if x.id == "EEGREC")
    n = {"i": 0}
    with pytest.raises(ex.Cancelled):
        ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=300, cancelled=lambda: (n.__setitem__("i", n["i"] + 1) or n["i"] > 2))
    new_words = write_recording(r, "EEGREC", EEG_LAYOUT, seed=99)  # same size, different content (and a new mtime)
    out = ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=300)
    with ScalpRecord(out) as s:
        cols = [c["source_index"] for c in s.channels]
        np.testing.assert_array_equal(s.read_digital(0, 1000), (new_words[:, cols].astype(np.int32) - 32768).T)


def test_verification_catches_a_corrupted_copy(root, tmp_path, monkeypatch):
    r, _ = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    rec = next(x for x in plan.records if x.id == "EEGREC")
    original = ex.NkRecording.read_adc
    seen = {"calls": 0}

    def flaky(self, a, b, cols=None):
        seen["calls"] += 1
        out = original(self, a, b, cols)
        if seen["calls"] > 4:  # 1000 samples / 300 per chunk = 4 write reads; later calls are the verification pass
            out = out.copy()
            out[0, 0] ^= 1
        return out

    monkeypatch.setattr(ex.NkRecording, "read_adc", flaky)
    with pytest.raises(ValueError, match="verification failed"):
        ex.extract_record(rec, plan, tmp_path / "out", chunk_samples=300)
    assert not (tmp_path / "out" / "EEGREC").exists()  # never published


def test_batch_skips_seeg_only_and_unconfirmed_and_writes_manifest(root, tmp_path):
    r, _ = root
    plan = survey(r)
    sc = next(x for x in plan.records if x.id == "SCALPSEEG")
    confirm_layout(plan, sc.layout, by="tester")
    res = ex.extract_batch(plan, tmp_path / "out", verify=False)
    assert res["SCALPSEEG"] == "done" and res["EEGREC"].startswith("skipped: layout not confirmed") and res["SEEGONLY"] == "skipped: layout not confirmed"  # (an sEEG-only file waits for its confirmation like any other)
    manifest = (tmp_path / "out" / "ingest_manifest.json").read_text(encoding="utf-8")
    assert json.loads(manifest)["results"] == res
    assert "root" not in json.loads(manifest) and json.dumps(str(r))[1:-1] not in manifest  # the source folder (often a patient's name) is not in the shared records folder
    assert ex.extract_batch(plan, tmp_path / "out", verify=False)["SCALPSEEG"] == "done"  # idempotent: complete records are kept


def test_plan_round_trips_through_json(root, tmp_path):
    r, _ = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    plan.save(tmp_path / "plan.json")
    again = IngestPlan.load(tmp_path / "plan.json")
    assert again.summary() == plan.summary() and all(d.confirmed and d.confirmed_by == "tester" for d in again.decisions.values())
    assert again.records[0].channels == plan.records[0].channels


def test_incomplete_record_cannot_be_opened(tmp_path):
    (tmp_path / "x").mkdir()
    with pytest.raises(ValueError, match="completed"):
        ScalpRecord(tmp_path / "x")


def test_extracted_record_keeps_no_folder_path(root, tmp_path):
    r, _ = root
    plan = survey(r)
    confirm_all_defaults(plan, by="tester")
    res = ex.extract_batch(plan, tmp_path / "out", verify=False)
    assert res["SCALPSEEG"] == "done"
    for rid in ("EEGREC", "SCALPSEEG"):
        folder = tmp_path / "out" / rid
        text = (folder / "meta.json").read_text(encoding="utf-8") + (folder / "seeg_registry.json").read_text(encoding="utf-8")
        assert str(r) not in text and "pytest" not in text and "sub" not in json.loads((folder / "meta.json").read_text(encoding="utf-8"))["source"].get("name", "")
        src = json.loads((folder / "meta.json").read_text(encoding="utf-8"))["source"]
        assert src["name"] == f"{rid}.EEG" and len(src["root_id"]) == 10 and "path" not in src  # only the file name; the plan (local) maps it back
