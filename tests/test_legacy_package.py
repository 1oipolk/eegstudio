import json

import numpy as np
import pytest

from eegstudio.compat.legacy_package import LegacyPackage
from test_raw_npz import write_package


def make_package(root, gap=False):
    (root / "records").mkdir(parents=True)
    for i in range(2):
        write_package(root / "records" / f"record_{i+1:05d}.npz")
    starts = [0.0, 20.0 if gap else 12.0]
    src = dict(origin_local="2025-01-01T00:00:00", coverage=[[0.0, 12.0], [starts[1], starts[1] + 12.0]],
               records=[dict(id=f"R{i}", start=starts[i], duration=12.0,
                             source_events=[dict(description=f"EEGs{i}", log_time_seconds=3.5)]) for i in range(2)])
    pkg = dict(schema=1, kind="raw_adc_npz_package", source=src, records=[dict(id=f"R{i}", npz=f"records/record_{i+1:05d}.npz", sha256="x") for i in range(2)])
    (root / "raw_package.json").write_text(json.dumps(pkg), encoding="utf-8")
    labels = dict(review=dict(events=[
        dict(id="e1", onset=5.0, offset=9.0, status="accept", description="Sezure--on", uncertain=False, decision_source="automatic_rule"),
        dict(id="e2", onset=starts[1] + 2.0, offset=None, status="accept", description="Seizure", decision_source="manual_edit"),
        dict(id="e3", onset=7.0, offset=8.0, status="reject", description="x")]))
    (root / "labels.json").write_text(json.dumps(labels), encoding="utf-8")


def test_records_events_and_time_mapping(tmp_path):
    make_package(tmp_path / "p")
    pk = LegacyPackage(tmp_path / "p")
    assert [r.id for r in pk.records] == ["R0", "R1"] and pk.duration == 24.0 and pk.origin_local == "2025-01-01T00:00:00"
    r, t = pk.to_record_time(14.5)
    assert r.id == "R1" and t == pytest.approx(2.5)
    acc = pk.events_in(pk.records[0])
    assert [(e.id, a, b) for e, a, b in acc] == [("e1", 5.0, 9.0)]  # rejected event hidden by default
    assert [e.id for e, _, _ in pk.events_in(pk.records[0], status=None)] == ["e1", "e3"]
    (e2, a, b), = pk.events_in(pk.records[1])
    assert e2.id == "e2" and a == pytest.approx(2.0) and b is None  # single-ended event keeps its missing end
    assert pk.doctor_events_global(pk.records[1]) == [("EEGs1", 15.5)]


def test_gap_has_no_record_and_raises(tmp_path):
    make_package(tmp_path / "p", gap=True)
    pk = LegacyPackage(tmp_path / "p")
    assert pk.record_at(15.0) is None
    with pytest.raises(ValueError, match="gap"):
        pk.to_record_time(15.0)


def test_records_open_as_signal_readers(tmp_path):
    make_package(tmp_path / "p")
    pk = LegacyPackage(tmp_path / "p")
    with pk.records[1].open() as r:
        assert r.names == ["Fp1", "Cz", "PG1"] and r.read_uv(0, 10, ["Cz"]).shape == (1, 10)


def test_rejects_something_that_is_not_a_raw_package(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "raw_package.json").write_text(json.dumps(dict(kind="other", source={}, records=[])), encoding="utf-8")
    with pytest.raises(ValueError):
        LegacyPackage(tmp_path / "x")
