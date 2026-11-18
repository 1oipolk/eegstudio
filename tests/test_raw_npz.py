"""RawNpz reader against a synthetic package written in the legacy layout (no patient data)."""
import json
import zipfile

import numpy as np
import pytest

from eegstudio.ingest.raw_npz import RawNpz, clean_channel_name

FS, SPR, RECORDS = 100, 100, 12


def write_package(path, *, kind="raw_adc_npz_v1", compress=False):
    labels = ["EEG Fp1-Ref", "EEG Cz-Ref", "POL PG1"]
    slots = len(labels) + 1  # + annotation slot
    rng = np.random.default_rng(3)
    digital = rng.integers(-3000, 3000, size=(RECORDS, slots * SPR), dtype=np.int16)
    channels = [dict(label=l, transducer="", unit="uV", pmin=-500.0 - 10 * i, pmax=500.0 + 10 * i,
                     dmin=-32000.0, dmax=32000.0, prefilter="", spr=SPR, reserved="", index=i,
                     name=clean_channel_name(l), fs=float(FS)) for i, l in enumerate(labels)]
    channels.append(dict(label="EDF Annotations", transducer="", unit="", pmin=-1.0, pmax=1.0, dmin=-32768.0,
                         dmax=32767.0, prefilter="", spr=SPR, reserved="", index=3, name="EDF Annotations", fs=float(FS)))
    meta = dict(schema=1, kind=kind, digital_layout="edf_data_records_by_interleaved_samples", channels=channels,
                offsets=[i * SPR for i in range(slots + 1)], annotations_indices=[3], records=RECORDS,
                record_seconds=1.0, start_local="2025-01-01T00:00:00", continuous=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED) as z:
        with z.open("metadata_json.npy", "w") as s:
            np.save(s, np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8), allow_pickle=False)
        with z.open("digital.npy", "w", force_zip64=True) as s:
            np.save(s, digital, allow_pickle=False)
    return digital, channels


def test_clean_names():
    assert clean_channel_name("EEG Fp1-Ref") == "Fp1"
    assert clean_channel_name("POL PG1") == "PG1"
    assert clean_channel_name("  EKG ") == "EKG"
    assert clean_channel_name("POL $A1") == "$A1"


def test_geometry_and_names(tmp_path):
    p = tmp_path / "r.npz"
    write_package(p)
    with RawNpz(p) as r:
        assert r.names == ["Fp1", "Cz", "PG1"]  # annotation slot excluded
        assert r.fs == FS and r.samples == RECORDS * SPR and r.duration == RECORDS


def test_digital_matches_source_across_record_boundaries(tmp_path):
    p = tmp_path / "r.npz"
    digital, _ = write_package(p)
    with RawNpz(p) as r:
        for a, b in [(0, 1), (0, 250), (95, 105), (SPR * 5 - 1, SPR * 7 + 3), (RECORDS * SPR - 7, RECORDS * SPR)]:
            got = r.read_digital(a, b, ["Cz", "Fp1"])
            for row, slot in enumerate([1, 0]):
                expected = digital.reshape(RECORDS, 4, SPR)[:, slot, :].reshape(-1)[a:b]
                np.testing.assert_array_equal(got[row], expected)


def test_physical_scaling_is_the_edf_linear_map(tmp_path):
    p = tmp_path / "r.npz"
    digital, channels = write_package(p)
    with RawNpz(p) as r:
        x = r.read_uv(10, 20, ["PG1"])[0]
        c = channels[2]
        d = digital.reshape(RECORDS, 4, SPR)[:, 2, :].reshape(-1)[10:20].astype(np.float64)
        expected = (d - c["dmin"]) / (c["dmax"] - c["dmin"]) * (c["pmax"] - c["pmin"]) + c["pmin"]
        np.testing.assert_allclose(x, expected, rtol=0, atol=1e-4)


def test_out_of_range_reads_are_clipped_and_empty_reads_are_empty(tmp_path):
    p = tmp_path / "r.npz"
    write_package(p)
    with RawNpz(p) as r:
        assert r.read_digital(RECORDS * SPR + 5, RECORDS * SPR + 10).shape == (3, 0)
        assert r.read_digital(-50, 10).shape == (3, 10)
        assert r.read_digital(30, 30).shape == (3, 0)


def test_rejects_wrong_kind_missing_channel_and_compressed(tmp_path):
    bad = tmp_path / "bad.npz"
    write_package(bad, kind="something_else")
    with pytest.raises(ValueError):
        RawNpz(bad)
    comp = tmp_path / "comp.npz"
    write_package(comp, compress=True)
    with pytest.raises(ValueError):
        RawNpz(comp)
    ok = tmp_path / "ok.npz"
    write_package(ok)
    with RawNpz(ok) as r, pytest.raises(KeyError):
        r.read_uv(0, 10, ["O9"])
