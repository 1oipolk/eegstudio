"""sEEG branch, M3: the quality aids (per-contact numbers, spectrogram wall) and the session (parameters, decisions, freshness)."""
import json

import numpy as np
import pytest

from eegstudio.seeg import montage as mt
from eegstudio.seeg import process as pr
from eegstudio.seeg import quality as ql
from eegstudio.seeg.record import SeegRecord
from eegstudio.seeg.session import DecisionError, SeegSession
from seegfile import contact_names, write_seeg_record

NAMES = contact_names()
FS, SECS = 1000.0, 120.0


def planted(tmp_path, rid="REC"):
    """Three shafts that share a slow wave per shaft, plus: B'3 flat all along; A'2 unrelated noise; H'1 a strong 50 Hz line; A'5 a 20 s seizure-like burst."""
    rng = np.random.default_rng(3)
    n = int(FS * SECS)
    t = np.arange(n) / FS
    sig = []
    for nm in NAMES:
        shaft = nm[0]
        base = {"A": 70 * np.sin(2 * np.pi * 9 * t), "B": 70 * np.sin(2 * np.pi * 11 * t + 1), "H": 70 * np.sin(2 * np.pi * 7 * t + 2)}[shaft]
        sig.append(base + 15 * rng.standard_normal(n) + 100.0)
    sig = np.array(sig)
    sig[NAMES.index("B'3")] = 250.0  # flat
    sig[NAMES.index("A'2")] = 40 * rng.standard_normal(n)
    sig[NAMES.index("H'1")] += 60 * np.sin(2 * np.pi * 50 * t)
    burst = (t >= 50) & (t < 70)
    sig[NAMES.index("A'5")] += burst * 300 * np.sin(2 * np.pi * 9 * t)  # the same rhythm as its shaft, 4x as big: neighbours follow it
    sig[NAMES.index("A'4")] += burst * 200 * np.sin(2 * np.pi * 9 * t)
    sig[NAMES.index("A'6")] += burst * 200 * np.sin(2 * np.pi * 9 * t)
    return SeegRecord(write_seeg_record(tmp_path, rid, fs=FS, seconds=SECS, signal_uv=sig, names=NAMES))


def test_quality_aids_flag_what_is_stuck_unrelated_or_noisy_but_not_a_burst(tmp_path):
    rec = planted(tmp_path)
    res = ql.compute_quality(rec, tmp_path / "q")
    q = ql.Quality(tmp_path / "q")
    assert res["segments"] == 12 and q.spectro.shape == (len(NAMES), 12, 48) and q.spectro.dtype == np.float16
    rows = q.rows
    assert "flat" in rows["B'3"]["hard_faults"] and rows["B'3"]["hard"]["flat"] > 0.9 and rows["B'3"]["score"] >= 2
    assert "nbcorr" in rows["A'2"]["persistent"]  # nothing on its shaft looks like it
    assert "line50" in rows["H'1"]["persistent"] and rows["H'1"]["median"]["line50"] > 10
    a5 = rows["A'5"]
    assert a5["outlier_fraction"]["std"] < 0.5 and "std" not in a5["persistent"] and not a5["hard_faults"]  # a burst of 20 of 120 s is not persistent
    assert a5["median"]["nbcorr"] > 0.8  # and during it the contact is the best correlated of all with its neighbours
    ok = rows["A'3"]
    assert ok["persistent"] == [] and ok["hard_faults"] == []
    tbl = q.table()
    assert tbl[0]["contact"] == "B'3" or tbl[0]["score"] >= tbl[-1]["score"]
    assert {t["contact"] for t in tbl[:3]} >= {"B'3"}  # the most flagged come first
    assert [t["contact"] for t in q.table("name")] == NAMES


def test_spectrogram_images(tmp_path):
    rec = planted(tmp_path)
    ql.compute_quality(rec, tmp_path / "q")
    q = ql.Quality(tmp_path / "q")
    im = q.image("H'1")
    assert im.dtype == np.uint8 and im.shape == (48, 12, 3)
    wall, order = q.wall(cell=(30, 12))
    assert wall.shape == (12 * 3, 30 * 6, 3) and order == NAMES  # one row of cells per shaft, widest shaft sets the width
    only, ord2 = q.wall("H", cell=(30, 12))
    assert ord2 == [n for n in NAMES if n[0] == "H"] and only.shape == (12, 30 * 4, 3)
    assert q.wall("Z")[1] == []
    # the line is visible in the picture of H'1 as a bright row near 50 Hz that the other contacts do not have
    edges = np.array(json.loads((tmp_path / "q" / "quality.json").read_text(encoding="utf-8"))["spectro_edges"])
    j = int(np.searchsorted(edges, 50.0) - 1)
    h1 = np.asarray(q.spectro[NAMES.index("H'1")], np.float32).mean(axis=0)
    a3 = np.asarray(q.spectro[NAMES.index("A'3")], np.float32).mean(axis=0)
    assert h1[j] - a3[j] > 15


def test_quality_progress_cancel_and_a_short_record(tmp_path):
    rec = planted(tmp_path)
    seen = []
    ql.compute_quality(rec, tmp_path / "q", progress=seen.append)
    assert seen[-1] == 1.0 and seen == sorted(seen)
    with pytest.raises(RuntimeError):
        ql.compute_quality(rec, tmp_path / "c", cancelled=lambda: True)
    assert not (tmp_path / "c").exists() and not (tmp_path / "c.partial").exists()
    short = SeegRecord(write_seeg_record(tmp_path, "S", fs=FS, seconds=4.0))
    with pytest.raises(ValueError, match="shorter"):
        ql.compute_quality(short, tmp_path / "s")


# ----------------------------------------------------------------------------------------------------------------- session
@pytest.fixture()
def session(tmp_path):
    rec = SeegRecord(write_seeg_record(tmp_path / "rec", "R", fs=FS, seconds=40.0, seed=2))
    return SeegSession(rec, tmp_path / "work", operator="tester")


def test_a_removal_needs_a_named_person_is_recorded_and_makes_the_result_stale(session):
    assert session.result_state() == "none" and session.quality_state() == "none"
    res = session.run()
    assert session.result_state() == "fresh" and res["key"] == session.result_key() and session.has_result()
    quiet = SeegSession(session.record, session.dir, operator="  ")
    with pytest.raises(DecisionError, match="操作者"):
        quiet.remove(["A'1"])
    with pytest.raises(DecisionError, match="没有这些触点"):
        session.remove(["Z'9"])
    assert session.remove(["A'1", "B'2"], note="断线") == ["A'1", "B'2"] and session.remove(["A'1"]) == []  # the second removal changes nothing
    assert session.removed == {"A'1", "B'2"} and session.result_state() == "stale"
    assert session.removal_info("A'1")["by"] == "tester" and session.removal_info("A'1")["note"] == "断线"
    again = SeegSession(session.record, session.dir, operator="x")
    assert again.removed == {"A'1", "B'2"}  # kept on disk
    session.run()
    assert session.result_state() == "fresh" and "A'1" not in session.result_info()["rows"] or "A'1-A'2" not in session.result_info()["rows"]
    assert session.restore(["A'1"]) == ["A'1"] and session.result_state() == "stale"
    trail = session.trail()
    assert [(t["action"], t["contact"]) for t in trail] == [("remove", "A'1"), ("remove", "B'2"), ("restore", "A'1")] and all(t["by"] == "tester" for t in trail)


def test_parameters_are_validated_saved_and_make_the_result_stale(session):
    session.run()
    bad = pr.ProcessParams(out_fs=300.0)
    assert session.set_params(bad) and session.params.out_fs == 500.0  # refused, unchanged
    assert session.set_params(pr.ProcessParams(montage=mt.MontageSpec("average", "global"), hfo_enabled=True)) == []
    assert session.result_state() == "stale"
    session.run()
    assert (session.result_dir / "hfo.npy").exists() and session.result_info()["montage"].startswith("平均")
    assert SeegSession(session.record, session.dir).params.hfo_enabled  # reloaded from params.json
    session.set_montage(mt.MontageSpec("bipolar"))
    assert session.result_state() == "stale"
    assert set(session.state()) == {"quality", "result", "removed", "params"}


def test_quality_is_stale_when_the_data_identity_changes(session, tmp_path):
    session.compute_quality()
    assert session.quality_state() == "fresh" and session.quality().rows
    meta = json.loads((session.record.path / "meta.json").read_text(encoding="utf-8"))
    meta["channels"][0]["uv_per_count"] = 0.09765625  # another gain: every uV value (and the quality numbers) would differ
    (session.record.path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    other = SeegSession(SeegRecord(session.record.path), session.dir)
    assert other.quality_state() == "stale" and other.record_identity() != session.record_identity()
    session.run()
    assert other.result_state() == "stale"  # the result depends on the identity too


def test_segments_of_a_stimulation_are_not_a_contact_fault(tmp_path):
    rng = np.random.default_rng(9)
    n = int(FS * SECS)
    sig = 30 * rng.standard_normal((len(NAMES), n)) + 50 * np.sin(2 * np.pi * 9 * np.arange(n) / FS)
    big = 14000.0  # uV: at the 0.39 uV/count of the 198-contact files this is beyond the ADC range (12.8 mV), so the samples sit at the rail
    sig[NAMES.index("A'3"), int(20 * FS):int(25 * FS)] = big  # during the stimulation (marked in the LOG)
    sig[NAMES.index("A'4"), int(70 * FS):int(75 * FS)] = big  # the same without any stimulation mark: a fault
    stim = [dict(start=20.0, end=25.0, contacts=["A'1", "A'2"], ma=1.0, text="Stim Start A'1-A'2 1.0 mA", reset_on=None)]
    rec = SeegRecord(write_seeg_record(tmp_path, "STIM", fs=FS, seconds=SECS, signal_uv=sig, names=NAMES, stim=stim, gain=0.390625))
    ql.compute_quality(rec, tmp_path / "qual")
    q = ql.Quality(tmp_path / "qual")
    assert q.skipped_segments.sum() >= 1 and q.skipped_segments[2] and not q.skipped_segments[7]  # segments 20-30 s; 70-80 s are not
    assert q.rows["A'3"]["hard_faults"] == [] and q.rows["A'3"]["hard"]["rail"] == 0.0  # the rail samples are inside the stimulation segments
    assert "rail" in q.rows["A'4"]["hard_faults"]
    assert q.info["stim_segments"] == int(q.skipped_segments.sum())
    # the per-segment numbers are still there for the picture
    assert q.features["rail"][NAMES.index("A'3"), 2] > 0
