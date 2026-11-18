"""Subprocess entry point (runs in the detector environment, which has torch):  python worker.py JOB.json

Job: {detector, params, record, kind ("scalp" | "npz"), masks (path of fitted.json or null), a, b, cache, chunk_s, names (npz channel order, optional)}.
Prints one JSON object per line: {"progress": 0..1, "msg": ...} while running, then {"done": true, "folder": ..., "key": ..., "detections": n} or {"error": ...}.
Killing the process is safe: finished chunks are in the cache and a repeated job resumes from them.
"""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def say(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def main(path: str) -> int:
    job = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        from eegstudio.detectors.base import BranchReader
        from eegstudio.detectors.registry import make_detector
        from eegstudio.detectors.scan import scan

        if job.get("kind", "scalp") == "scalp":
            from eegstudio.ingest.scalp_record import ScalpRecord
            rec = ScalpRecord(job["record"])
        else:
            from eegstudio.ingest.raw_npz import RawNpz
            rec = RawNpz(job["record"])
        masks = []
        if job.get("masks"):
            masks = json.loads(Path(job["masks"]).read_text(encoding="utf-8")).get("masks", [])
        reader = BranchReader(rec, masks)
        det = make_detector(job["detector"], **job.get("params", {}))
        res = scan(det, reader, job["cache"], job.get("a", 0.0), job.get("b"), job.get("chunk_s", 1200.0), progress=lambda f, m: say(progress=f, msg=m))
        say(done=True, folder=str(res.folder), key=res.meta["key"], detections=len(res.detections))
        return 0
    except Exception as e:
        traceback.print_exc()
        say(error=f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
