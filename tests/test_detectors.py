"""Detector core without torch: branch reader, chunked scan (cache / resume / cancel), thresholds on stored detections, candidates, scoring, EventNet helpers.
One test runs the real subprocess worker in the detector environment on a synthetic record (skipped when that environment is missing)."""
import json
from pathlib import Path

import numpy as np
import pytest

from eegstudio.detectors import evaluate as ev
from eegstudio.detectors.base import BranchReader, Detection, Detector, DetectorSpec, merge_overlapping
from eegstudio.detectors.eventnet import ORDER19, car_masked, resample_to
from eegstudio.detectors.registry import detector_python, make_detector, run_job, to_candidates
from eegstudio.detectors.scan import ScanCancelled, finished_chunks, load_cached, plan_chunks, scan, scan_key
from eegstudio.ingest.scalp_record import ScalpRecord

FS = 100


def make_record(tmp_path, seconds=300, names=ORDER19, seed=0, amp=40.0):
    rng = np.random.default_rng(seed)
    n = seconds * FS
    sig = np.round(rng.normal(0, amp / 0.09765625, (len(names), n))).astype(np.int16)
    folder = Path(tmp_path) / "rec"
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / "signal.npy", sig)
    meta = dict(schema=1, kind="eegstudio_scalp_v1", id="TEST", fs=FS, samples=n, start_local="2026-01-01T00:00:00",
                channels=[dict(name=nm, uv_per_count=0.09765625) for nm in names])
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (folder / "done.json").write_text('{"done": true}', encoding="utf-8")
    return ScalpRecord(folder)


class Fake(Detector):
    """Reports one detection per chunk, scored by the chunk number; counts its runs."""
    spec = DetectorSpec("Fake", "1", ("Fp1",), 100.0, 10.0, 1.0, "test", 0.1)

    def __init__(self, version="1"):
        self.runs = []
        self.v = version

    def params(self):
        return dict(v=self.v)

    def run(self, read, a, b):
        self.runs.append((a, b))
        return [Detection(a + 10, a + 20, 0.5 + 0.1 * len(self.runs), ("c1",)), Detection(a + 15, a + 25, 0.3, ("c2",))]


# ------------------------------------------------------------------------------------------------ branch
def test_branch_reader_returns_microvolts_and_masks_become_nan(tmp_path):
    rec = make_record(tmp_path, seconds=20)
    masks = [dict(channel="C3", start=5.0, end=8.0, status="invalid"), dict(channel="C3", start=10.0, end=11.0, status="suspect"), dict(channel="Fp1", start=0.0, end=2.0, status="unknown")]
    r = BranchReader(rec, masks)
    x = r(4.0, 12.0, ["Fp1", "C3", "Nope"])
    assert x.shape == (3, 800) and np.isnan(x[2]).all()  # a channel the record lacks: all NaN
    assert np.isnan(x[1, 100:400]).all() and np.isfinite(x[1, :100]).all() and np.isfinite(x[1, 400:]).all()  # invalid masked; 'suspect' is not a hard mask
    assert np.isfinite(x[0]).all()
    assert 20 < np.nanstd(x[0]) < 60  # about the 40 uV the record was made with
    edge = r(-5.0, 3.0, ["Fp1"])
    assert edge.shape == (1, 300) and np.isnan(edge[0, :200]).all()  # clipped at the record start; the first 2 s are masked
    assert r.fingerprint() == BranchReader(rec, masks).fingerprint() != BranchReader(rec, []).fingerprint()


# ------------------------------------------------------------------------------------------------ scan
def test_two_recordings_of_the_same_shape_do_not_share_a_cache_entry(tmp_path):
    a = make_record(tmp_path / "a", seed=1)
    b = make_record(tmp_path / "b", seed=2)
    det = Fake()
    assert BranchReader(a).fingerprint() != BranchReader(b).fingerprint()
    assert scan_key(det, BranchReader(a), 0, 300, 100.0) != scan_key(det, BranchReader(b), 0, 300, 100.0)
    assert BranchReader(a).fingerprint() == BranchReader(make_record(tmp_path / "a2", seed=1)).fingerprint()  # same data elsewhere: same entry


def test_plan_chunks():
    assert plan_chunks(0, 100, 40) == [(0, 40), (40, 80), (80, 100)]
    assert plan_chunks(10, 20, 40) == [(10, 20)]


def test_scan_runs_every_chunk_and_the_cache_answers_a_repeat(tmp_path):
    rec = make_record(tmp_path)
    reader, cache = BranchReader(rec), tmp_path / "cache"
    d = Fake()
    seen = []
    res = scan(d, reader, cache, chunk_s=100.0, progress=lambda f, m: seen.append(round(f, 2)))
    assert d.runs == [(0, 100), (100, 200), (200, 300)] and seen == [0.33, 0.67, 1.0] and len(res.detections) == 6
    again = Fake()
    res2 = scan(again, reader, cache, chunk_s=100.0)
    assert again.runs == [] and [x.to_json() for x in res2.detections] == [x.to_json() for x in res.detections]  # all chunks from the cache
    assert load_cached(res.folder).meta["key"] == res.meta["key"]
    other = Fake(version="2")  # different parameters: another key, runs again
    scan(other, reader, cache, chunk_s=100.0)
    assert len(other.runs) == 3 and scan_key(d, reader, 0, 300, 100.0) != scan_key(other, reader, 0, 300, 100.0)
    assert scan_key(d, BranchReader(rec, [dict(channel="C3", start=1.0, end=2.0)]), 0, 300, 100.0) != scan_key(d, reader, 0, 300, 100.0)  # other masks: other data


def test_cancel_keeps_finished_chunks_and_resume_runs_the_rest(tmp_path):
    rec = make_record(tmp_path)
    reader, cache = BranchReader(rec), tmp_path / "cache"
    d = Fake()
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 2  # the third chunk is not started

    with pytest.raises(ScanCancelled):
        scan(d, reader, cache, chunk_s=100.0, cancelled=cancelled)
    assert d.runs == [(0, 100), (100, 200)]
    folder = next(cache.iterdir())
    assert finished_chunks(folder) == 2 and load_cached(folder) is None  # not complete
    d2 = Fake()
    res = scan(d2, reader, cache, chunk_s=100.0)
    assert d2.runs == [(200, 300)] and len(res.detections) == 6  # 4 from the cache, 2 new
    assert load_cached(folder) is not None


def test_span_scan_has_its_own_key_and_is_clipped_to_the_record(tmp_path):
    rec = make_record(tmp_path)
    reader, cache = BranchReader(rec), tmp_path / "cache"
    d = Fake()
    scan(d, reader, cache, a=50.0, b=130.0, chunk_s=100.0)
    assert d.runs == [(50, 130)]
    d2 = Fake()
    scan(d2, reader, cache, a=250.0, b=999.0, chunk_s=100.0)
    assert d2.runs == [(250, 300)]
    with pytest.raises(ValueError):
        scan(d2, reader, cache, a=299.5, b=300.0)


def test_threshold_and_channel_filter_work_on_stored_detections(tmp_path):
    d = Fake()
    dets = [Detection(10, 20, 0.9, ("a", "b")), Detection(15, 25, 0.4, ("c",)), Detection(100, 110, 0.5, ("a",))]
    ev_ = d.events(dets, 0.45)
    assert [(e.start, e.end, e.score) for e in ev_] == [(10, 20, 0.9), (100, 110, 0.5)]
    assert [(e.start, e.end) for e in d.events(dets, 0.1)] == [(10, 25), (100, 110)] and d.events(dets, 0.1)[0].channels == ("a", "b", "c")
    assert [e.start for e in d.events(dets, 0.1, min_channels=2)] == [10]
    assert merge_overlapping([]) == []


def test_candidates_carry_the_provenance():
    d = Fake()
    c = to_candidates(d, [Detection(10, 20, 0.9, ("a", "b"))], 0.45, "abc123")[0]
    assert c.track == "model" and c.score == 0.9 and c.channels == ("a", "b") and c.meta == dict(detector="Fake", version="1", threshold=0.45, weights_hash="abc123")
    assert c.id == to_candidates(d, [Detection(10.2, 19.9, 0.7)], 0.45)[0].id  # the same event keeps its id when the boundaries move a little
    assert c.id != to_candidates(d, [Detection(40, 50, 0.9)], 0.45)[0].id


# ------------------------------------------------------------------------------------------------ DINO events (pure part) / EventNet helpers
def test_dino_events_follow_the_official_rule():
    from eegstudio.detectors.dino_detector import DinoDetector
    d = DinoDetector.__new__(DinoDetector)  # no model needed for the threshold logic
    boxes = [Detection(10, 30, 0.8, ("FP1-F7",), dict(category=0)), Detection(20, 40, 0.5, ("F7-T3",), dict(category=0)), Detection(100, 120, 0.45, ("T3-T5",), dict(category=0))]
    e = d.events(boxes, 0.4)
    assert [(x.start, x.end, x.score, x.channels) for x in e] == [(10, 40, 0.5, ("F7-T3", "FP1-F7")), (100, 120, 0.45, ("T3-T5",))]  # union, minimum score, channel set
    assert [(x.start, x.end) for x in d.events(boxes, 0.6)] == [(10, 30)]
    assert [x.start for x in d.events(boxes, 0.4, min_channels=2)] == [10]


def test_car_ignores_masked_channels_and_resampling_length():
    x = np.array([[1.0, 2.0, 3.0, 4.0], [3.0, 4.0, 5.0, 6.0], [5.0, np.nan, 7.0, 8.0], [7.0, 6.0, 9.0, np.nan]])
    out = car_masked(x)
    assert out[:, 0].tolist() == [-3.0, -1.0, 1.0, 3.0]  # mean 4 over all four
    assert out[2, 1] == 0.0 and out[:, 1].tolist() == [-2.0, 0.0, 0.0, 2.0]  # the masked channel enters as zero; the mean is over the other three
    assert np.allclose(out[[0, 1, 3], 1] .sum(), 0.0)
    few = np.full((4, 3), np.nan)
    few[0] = 1.0
    assert (car_masked(few) == 0).all()  # fewer than 3 valid channels: nothing is trusted
    y = resample_to(np.zeros((2, 500)), 500.0)
    assert y.shape == (2, 256) and resample_to(np.zeros((2, 100)), 256.0).shape == (2, 100)


# ------------------------------------------------------------------------------------------------ scoring
def test_event_scoring_tolerances_and_false_positives():
    ref = [(1000.0, 1060.0), (5000.0, 5050.0)]
    hyp = [(1020.0, 1030.0), (3000.0, 3010.0), (3050.0, 3060.0)]  # one hit inside, two close false alarms (merged into one by the 90 s rule)
    s = ev.score_events(ref, hyp, 86400.0)
    assert (s.tp, s.fp, s.fn) == (1, 1, 1) and s.sensitivity == 0.5 and s.precision == 0.5 and s.fp_per_24h == 1.0 and s.delays == [20.0]
    near = ev.score_events([(1000.0, 1060.0)], [(965.0, 970.0)], 3600.0)  # 35 s before: outside the 30 s pre-ictal tolerance
    assert (near.tp, near.fp, near.fn) == (0, 1, 1)
    near = ev.score_events([(1000.0, 1060.0)], [(975.0, 980.0)], 3600.0)  # 25 s before: inside
    assert near.tp == 1 and near.fp == 0
    late = ev.score_events([(1000.0, 1060.0)], [(1110.0, 1115.0)], 3600.0)  # 50 s after the end: inside the 60 s post-ictal tolerance
    assert late.tp == 1
    assert ev.split_long([(0.0, 700.0)], 300.0) == [(0.0, 300.0), (300.0, 600.0), (600.0, 700.0)]
    empty = ev.score_events([], [], 100.0)
    assert empty.sensitivity != empty.sensitivity  # NaN: no reference events
    total = s.add(near)
    assert total.tp == 2 and total.duration == 86400.0 + 3600.0
    assert s.as_dict()["fp_per_24h"] == 1.0


# ------------------------------------------------------------------------------------------------ the real worker (detector environment)
@pytest.mark.skipif("envs" not in detector_python().replace("\\", "/"), reason="detector environment not installed")
def test_worker_runs_eventnet_in_a_subprocess_and_resumes(tmp_path):
    rec = make_record(tmp_path, seconds=400, amp=30.0, seed=3)
    job = dict(detector="EventNet", params=dict(device="cpu"), record=str(rec.path), kind="scalp", masks=None, a=0.0, b=None, cache=str(tmp_path / "cache"), chunk_s=240.0)
    seen = []
    res = run_job(job, progress=lambda f, m: seen.append((round(f, 2), m)))
    assert res["done"] and seen[-1][0] == 1.0 and Path(res["folder"], "done.json").exists()
    meta = json.loads(Path(res["folder"], "meta.json").read_text(encoding="utf-8"))
    assert meta["detector"] == "EventNet" and meta["weights_hash"] and meta["spec"]["fs"] == 256.0 and meta["chunks"] == 2
    again = run_job(job)  # everything from the cache
    assert again["key"] == res["key"]
    with pytest.raises(RuntimeError, match="unknown detector"):
        run_job(dict(job, detector="Nope"))
    with pytest.raises(InterruptedError):
        run_job(dict(job, chunk_s=100.0), cancelled=lambda: True)
    assert make_detector("EventNet").spec.name == "EventNet"


class FakeCurve(Fake):
    """A model with its own continuous probability (1 value per second here)."""
    def run_curve(self, read, a, b):
        return self.run(read, a, b), dict(t0=a, dt=1.0, v=[round(0.01 * i, 3) for i in range(int(b - a))])


def test_the_probability_curve_is_stored_per_chunk_and_read_back(tmp_path):
    rec = make_record(tmp_path)
    reader, cache = BranchReader(rec), tmp_path / "cache"
    res = scan(FakeCurve(), reader, cache, chunk_s=100.0)
    t0, dt, v, kind = res.probability()
    assert (t0, dt, kind) == (0.0, 1.0, "model") and v[0] == 0 and v[99] == pytest.approx(0.99) and v[100] == 0 and v[250] == pytest.approx(0.5)
    back = load_cached(res.folder).probability()  # from the files
    assert back[3] == "model" and np.allclose(back[2], v, equal_nan=True) and len(load_cached(res.folder).curves) == 3


def test_a_box_only_model_gets_the_best_covering_score_as_its_curve(tmp_path):
    rec = make_record(tmp_path)
    res = scan(Fake(), BranchReader(rec), tmp_path / "cache", chunk_s=100.0)  # boxes 10-20 (0.6) and 15-25 (0.3) in the first chunk
    t0, dt, v, kind = res.probability()
    assert kind == "boxes" and dt == 0.25 and v[int(12 / dt)] == pytest.approx(0.6) and v[int(22 / dt)] == pytest.approx(0.3) and v[int(30 / dt)] == 0.0


def test_eventnet_curve_is_the_max_of_the_smoothed_score_per_quarter_second():
    from eegstudio.detectors.eventnet import EventNetDetector, FS
    sm = np.zeros(FS * 10, np.float32)
    sm[FS * 3 + 5] = 0.9  # one narrow peak
    c = EventNetDetector._curve([sm], 100.0, 110.0)
    assert c["t0"] == 100.0 and c["dt"] == 0.25 and len(c["v"]) == 40 and max(c["v"]) == pytest.approx(0.9) and c["v"][12] == pytest.approx(0.9) and c["v"][0] == 0
