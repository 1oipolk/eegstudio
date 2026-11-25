"""Subprocess entry point (runs in the detector environment, which has torch):  python worker.py JOB.json

Job: {detector, params, record, kind ("scalp" | "npz"), masks (path of fitted.json or null), a, b, cache, chunk_s, names (npz channel order, optional)},
or for several records at once (the model is loaded once): {detector, params, chunk_s, records: [{id, record, kind, masks, cache, a, b}, ...]}.
Prints one JSON object per line: {"progress": 0..1, "msg": ...} while running, then {"done": true, "folder": ..., "key": ..., "detections": n}
(several records: {"done": true, "results": [{id, folder, key, detections}, ...], "failed": [{id, error}, ...]}) or {"error": ...}.
Killing the process is safe: finished chunks are in the cache and a repeated job resumes from them.
"""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def say(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def open_record(job):
    if job.get("kind", "scalp") == "scalp":
        from eegstudio.ingest.scalp_record import ScalpRecord
        return ScalpRecord(job["record"])
    from eegstudio.ingest.raw_npz import RawNpz
    return RawNpz(job["record"])


def scan_one(det, job, chunk_s, progress):
    """``source``: "raw" (the record with the first-round quality masks; every model does its own preprocessing) or "final" (the final signal S7 of the run in
    ``result``, with the final masks)."""
    from eegstudio.detectors.base import BranchReader, ResultReader
    from eegstudio.detectors.scan import scan
    if job.get("source", "raw") == "final":
        if not job.get("result"):
            raise ValueError("this record has no final signal yet (run the preprocessing first)")
        reader = ResultReader(job["result"])
        ok, why = det.accepts_final(reader.names)
        if not ok:
            raise ValueError(why)
    else:
        rec = open_record(job)
        masks = []
        if job.get("masks") and Path(job["masks"]).exists():
            from eegstudio.pipeline.masks import annotated  # (the model is blind from where the evidence of a bad stretch starts, not from the later causal decision)
            got = json.loads(Path(job["masks"]).read_text(encoding="utf-8"))
            masks = annotated(got.get("masks", []) + got.get("flags", []))  # (the flags only count where they blind: whole-head clipping episodes)
        reader = BranchReader(rec, masks)
    return scan(det, reader, job["cache"], job.get("a", 0.0), job.get("b"), chunk_s, progress=progress)


def main(path: str) -> int:
    job = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        from eegstudio.detectors.registry import make_detector
        det = make_detector(job["detector"], **job.get("params", {}))
        chunk_s = job.get("chunk_s", 1200.0)
        if "records" not in job:
            res = scan_one(det, job, chunk_s, lambda f, m: say(progress=f, msg=m))
            say(done=True, folder=str(res.folder), key=res.meta["key"], detections=len(res.detections))
            return 0
        recs = job["records"]
        results, failed = [], []
        for i, r in enumerate(recs):
            head = f"{r.get('id', '')}（{i + 1}/{len(recs)}）"
            say(progress=i / len(recs), msg=head)
            try:
                res = scan_one(det, r, chunk_s, lambda f, m, i=i, head=head: say(progress=(i + f) / len(recs), msg=f"{head} {m}"))
                results.append(dict(id=r.get("id", ""), folder=str(res.folder), key=res.meta["key"], detections=len(res.detections)))
            except Exception as e:  # one unreadable record must not stop the others
                traceback.print_exc()
                failed.append(dict(id=r.get("id", ""), error=f"{type(e).__name__}: {e}"))
        say(done=True, results=results, failed=failed)
        return 0
    except Exception as e:
        traceback.print_exc()
        say(error=f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
