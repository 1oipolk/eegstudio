"""Scanning a record (or a span of it) with a detector: chunked, cached by "model version + data fingerprint", resumable, cancellable.

Cache layout (``<cache>/<key>/``): ``meta.json`` (provenance, range, chunk plan), ``chunk_0000.json`` ... one file per finished chunk (written atomically),
``done.json`` when every chunk is there. Interrupting a scan (cancel, crash, power) loses at most the running chunk; running the same scan again
reuses the finished chunks. A scan with the same key (same detector version / weights / parameters / data / range) is returned from the cache.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from .base import BranchReader, Detection, Detector, params_hash, provenance


class ScanCancelled(Exception):
    pass


def scan_key(det: Detector, reader: BranchReader, a: float, b: float, chunk_s: float) -> str:
    h = hashlib.sha1(json.dumps([det.spec.name, det.spec.version, det.weights_hash(), params_hash(det.params()), reader.fingerprint(), round(a, 3), round(b, 3), chunk_s]).encode())
    return f"{det.spec.name.lower().replace(' ', '_')}_{h.hexdigest()[:14]}"


def plan_chunks(a: float, b: float, chunk_s: float) -> list[tuple[float, float]]:
    out, t = [], a
    while t < b - 1e-6:
        out.append((t, min(b, t + chunk_s)))
        t += chunk_s
    return out


@dataclass
class ScanResult:
    folder: Path
    meta: dict
    detections: list[Detection]

    def events(self, det: Detector, threshold: float, min_channels: int = 0) -> list[Detection]:
        return det.events(self.detections, threshold, min_channels)


def _atomic(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def scan(det: Detector, reader: BranchReader, cache_dir: str | Path, a: float = 0.0, b: float | None = None, chunk_s: float = 1200.0,
         progress=None, cancelled=None) -> ScanResult:
    b = reader.duration if b is None else min(b, reader.duration)
    a = max(0.0, a)
    if b - a < 1.0:
        raise ValueError("the span to scan is shorter than 1 s")
    key = scan_key(det, reader, a, b, chunk_s)
    folder = Path(cache_dir) / key
    folder.mkdir(parents=True, exist_ok=True)
    chunks = plan_chunks(a, b, chunk_s)
    meta = dict(key=key, range=[a, b], chunk_s=chunk_s, chunks=len(chunks), **provenance(det))
    if not (folder / "meta.json").exists():
        _atomic(folder / "meta.json", meta)
    loaded = False
    dets: list[Detection] = []
    for i, (ca, cb) in enumerate(chunks):
        if cancelled and cancelled():
            raise ScanCancelled()
        f = folder / f"chunk_{i:04d}.json"
        if f.exists():
            payload = json.loads(f.read_text(encoding="utf-8"))
        else:
            if not loaded:
                det.load()
                loaded = True
            found = det.run(reader, ca, cb)
            payload = dict(range=[ca, cb], detections=[d.to_json() for d in found])
            _atomic(f, payload)
        dets += [Detection.from_json(d) for d in payload["detections"]]
        if progress:
            progress((i + 1) / len(chunks), f"chunk {i + 1}/{len(chunks)}")
    _atomic(folder / "done.json", dict(done=True, detections=len(dets)))
    return ScanResult(folder, meta, sorted(dets, key=lambda d: d.start))


def load_cached(folder: str | Path) -> ScanResult | None:
    folder = Path(folder)
    if not (folder / "done.json").exists():
        return None
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    dets = []
    for f in sorted(folder.glob("chunk_*.json")):
        dets += [Detection.from_json(d) for d in json.loads(f.read_text(encoding="utf-8"))["detections"]]
    return ScanResult(folder, meta, sorted(dets, key=lambda d: d.start))


def finished_chunks(folder: str | Path) -> int:
    return len(list(Path(folder).glob("chunk_*.json")))
