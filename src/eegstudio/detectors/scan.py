"""Scanning a record (or a span of it) with a detector: chunked, cached by "model version + data fingerprint", resumable, cancellable.

Cache layout (``<cache>/<key>/``): ``meta.json`` (provenance, range, chunk plan), ``chunk_0000.json`` ... one file per finished chunk (written atomically),
``done.json`` when every chunk is there. Interrupting a scan (cancel, crash, power) loses at most the running chunk; running the same scan again
reuses the finished chunks. A scan with the same key (same detector version / weights / parameters / data / range) is returned from the cache.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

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


CURVE_DT = 0.25  # seconds per value of the curve derived from boxes


@dataclass
class ScanResult:
    folder: Path
    meta: dict
    detections: list[Detection]
    curves: list[dict] = field(default_factory=list)  # the model's own probability, one piece per chunk (``dict(t0, dt, v)``); empty for box-only models / old caches

    def probability(self) -> tuple[float, float, np.ndarray, str] | None:
        """(t0, dt, values, kind) of the model's probability over the scanned range, in record seconds, NaN where nothing was scanned.
        ``kind``: "model" (the model's own continuous score) or "boxes" (derived: at every moment the best score of the stored boxes that cover it, 0 elsewhere)."""
        a, b = self.meta.get("range", [0.0, 0.0])
        if self.curves:
            dt = float(self.curves[0]["dt"])
            out = np.full(int(round((b - a) / dt)) + 1, np.nan, np.float32)
            for c in self.curves:
                i = int(round((c["t0"] - a) / dt))
                v = np.asarray(c["v"], np.float32)
                v = v[: max(0, len(out) - i)]
                out[i:i + len(v)] = v
            return float(a), dt, out, "model"
        if b <= a:
            return None
        out = np.zeros(int(np.ceil((b - a) / CURVE_DT)), np.float32)
        for d in self.detections:
            i, j = int((d.start - a) // CURVE_DT), int(np.ceil((d.end - a) / CURVE_DT))
            if j > i >= 0:
                out[i:j] = np.maximum(out[i:j], d.score)
        return float(a), CURVE_DT, out, "boxes"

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
    curves: list[dict] = []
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
            found, curve = det.run_curve(reader, ca, cb)
            payload = dict(range=[ca, cb], detections=[d.to_json() for d in found], **({"curve": curve} if curve else {}))
            _atomic(f, payload)
        dets += [Detection.from_json(d) for d in payload["detections"]]
        if payload.get("curve"):
            curves.append(payload["curve"])
        if progress:
            progress((i + 1) / len(chunks), f"chunk {i + 1}/{len(chunks)}")
    _atomic(folder / "done.json", dict(done=True, detections=len(dets)))
    return ScanResult(folder, meta, sorted(dets, key=lambda d: d.start), curves)


def load_cached(folder: str | Path) -> ScanResult | None:
    folder = Path(folder)
    if not (folder / "done.json").exists():
        return None
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    dets, curves = [], []
    for f in sorted(folder.glob("chunk_*.json")):
        payload = json.loads(f.read_text(encoding="utf-8"))
        dets += [Detection.from_json(d) for d in payload["detections"]]
        if payload.get("curve"):
            curves.append(payload["curve"])
    return ScanResult(folder, meta, sorted(dets, key=lambda d: d.start), curves)


def finished_chunks(folder: str | Path) -> int:
    return len(list(Path(folder).glob("chunk_*.json")))
