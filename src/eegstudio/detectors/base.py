"""Detector protocol, results and the input branch (numpy only; no torch import here).

A detector declares **what it needs** (channels, sampling rate, window, context, which preprocessing it does itself) and returns **raw detections
with a low floor threshold** so the person can move the threshold afterwards without recomputing. It does NOT read the archived final
signal: it has its own input branch (``read_branch``) taken from the raw record, with the quality masks applied, and the adapter does the
filtering / resampling / montage its model was trained with. The branch is recorded in the provenance.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

import numpy as np

BRANCH_VERSION = 2  # bump when read_branch changes (invalidates cached scans); 2: only masks of a broken signal blind the model (integrity_masks)

# What blinds a model: a signal that is not there (flat, the amplifier clipped, not a number). The other masks are the pipeline's own bookkeeping or a statistical
# suspicion - the grey stretch after a mask while the filters settle (``filter_recovery``), the warm-ups, ``composite_outlier`` / ``line_noise`` / ``low_std`` of the
# residual check - and they say nothing about whether the raw signal can be read.
INTEGRITY_REASONS = ("flat", "saturation", "nonfinite", "manual")  # ("manual": the person marked it bad: that is a decision, not a suspicion)


def integrity_masks(masks: list[dict]) -> list[dict]:
    """The masks (invalid / unknown) that mean a broken signal, or that the person made. Merged masks keep every reason (``flat;filter_recovery``): they count when one of
    them is such a reason. A mask that says nothing about its reason is kept (a signal that is distrusted for an unknown cause is not read)."""
    out = []
    for m in masks:
        reasons = str(m.get("reason", "")).split(";")
        if m.get("status", "invalid") in ("invalid", "unknown"):
            if not m.get("reason") or any(r in INTEGRITY_REASONS for r in reasons):
                out.append(m)
        elif m.get("status") == "suspect" and "clip_episode" in reasons and m.get("blind", True):  # a whole-head clipping episode: a note, but the model reads nothing in it
            out.append(m)
    return out


@dataclass(frozen=True)
class DetectorSpec:
    name: str
    version: str
    channels: tuple[str, ...]  # electrodes the model needs (unipolar names); missing ones are allowed only where ``optional``
    fs: float  # sampling rate of the model input
    window_s: float
    context_s: float  # extra signal read on each side of a chunk so windows at the edges see real data
    branch: str  # human-readable description of the input branch (goes into the provenance)
    floor: float  # lowest score that is stored (the threshold can be raised afterwards without recomputing)
    optional: tuple[str, ...] = ()


@dataclass
class Detection:
    start: float  # seconds from the record start
    end: float
    score: float
    channels: tuple[str, ...] = ()  # channels (bipolar pairs) that support it; empty for a model that does not report them
    extra: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return dict(start=self.start, end=self.end, score=self.score, channels=list(self.channels), extra=self.extra)

    @classmethod
    def from_json(cls, d: dict) -> "Detection":
        return cls(d["start"], d["end"], d["score"], tuple(d.get("channels", ())), d.get("extra", {}))


class Detector:
    """Interface of an adapter. ``run`` gets a reader that can supply the branch signal for any span (see ``read_branch``)."""

    spec: DetectorSpec

    def params(self) -> dict:  # everything that changes the numbers, goes into the cache key
        return {}

    def weights_hash(self) -> str:
        return ""

    def load(self) -> "Detector":
        return self

    def run(self, read, a: float, b: float) -> list[Detection]:  # pragma: no cover - interface
        """Detections for the chunk [a, b) seconds. ``read(t0, t1, names) -> (channels, n)`` float64 uV at the record rate, NaN where a channel is masked."""
        raise NotImplementedError

    def accepts_final(self, rows: list[str]) -> tuple[bool, str]:
        """Can this model read the FINAL signal whose rows are ``rows``? Every model builds what it needs (a common average, TCP pairs) from the electrodes it names in
        ``spec.channels``; a final signal that consists of bipolar pairs ("Fp1-F3") has none of them, and cannot be turned back into electrodes. (True, "") or (False, why)."""
        have = {r.upper() for r in rows}
        if any(c.upper() in have for c in self.spec.channels):
            return True, ""
        shown = "、".join(list(rows)[:3]) + ("…" if len(rows) > 3 else "")
        return False, (f"最终信号的行是电极对（{shown}），{self.spec.name} 需要电极信号（{'、'.join(self.spec.channels[:3])}…）自己做参考："
                       "请读“原始＋模型自己的预处理”")

    def run_curve(self, read, a: float, b: float) -> tuple[list[Detection], dict | None]:
        """``run`` plus, when the model has one, its continuous probability over [a, b): ``dict(t0=a, dt=seconds per value, v=[0..1 values])`` (max over each
        step, so a threshold line compares fairly). None: the model only gives boxes (the curve is then derived from the stored detections)."""
        return self.run(read, a, b), None

    def events(self, detections: list[Detection], threshold: float, min_channels: int = 0) -> list[Detection]:
        """Events at ``threshold`` from the stored raw detections (cheap; used by the threshold slider)."""
        out = [d for d in detections if d.score >= threshold and len(d.channels) >= min_channels]
        return merge_overlapping(out)


def merge_overlapping(dets: list[Detection]) -> list[Detection]:
    """Union of overlapping detections: earliest start, latest end, the best score, the union of channels."""
    out: list[Detection] = []
    for d in sorted(dets, key=lambda x: x.start):
        if out and d.start < out[-1].end:
            o = out[-1]
            out[-1] = Detection(o.start, max(o.end, d.end), max(o.score, d.score), tuple(sorted(set(o.channels) | set(d.channels))), o.extra)
        else:
            out.append(Detection(d.start, d.end, d.score, tuple(d.channels), dict(d.extra)))
    return out


# ------------------------------------------------------------------------------------------------ the input branch
class BranchReader:
    """Reads the branch signal of one record: raw microvolts (the record's own gains) with the quality masks applied (masked stretches -> NaN).
    The masks are the ones that mean a broken signal (``integrity_masks``). Nothing else is done to the signal here: every adapter filters, resamples and
    re-references the way its model expects."""

    def __init__(self, record, masks: list[dict] | None = None):
        self.record = record
        self.fs = float(record.fs)
        self.duration = record.samples / self.fs
        self.masks = integrity_masks(masks or [])
        self._by_channel: dict[str, list[tuple[float, float]]] = {}
        for m in self.masks:
            self._by_channel.setdefault(m["channel"], []).append((m["start"], m["end"]))

    def fingerprint(self) -> str:
        """Identifies the DATA (not the path): sizes, channel names, the masks, and a hash of one second of signal at nine places of the first channel.
        Two recordings of the same length and layout must not share a cache entry."""
        if getattr(self, "_fp", None) is None:
            n, fs = self.record.samples, self.fs
            h = hashlib.sha1(json.dumps([n, fs, sorted(self.record.names), sorted((m["channel"], round(m["start"], 3), round(m["end"], 3)) for m in self.masks), BRANCH_VERSION]).encode())
            first = self.record.names[0]
            for k in range(1, 10):
                a = min(int(n * k / 10), max(n - int(fs), 0))
                h.update(np.ascontiguousarray(self.record.read_digital(a, a + int(fs), [first])).tobytes())
            self._fp = h.hexdigest()[:16]
        return self._fp

    def __call__(self, t0: float, t1: float, names: list[str]) -> np.ndarray:
        a, b = max(0, int(round(t0 * self.fs))), min(self.record.samples, int(round(t1 * self.fs)))
        present = [n for n in names if n in self.record.names]
        x = np.full((len(names), max(b - a, 0)), np.nan)
        if b > a and present:
            got = self.record.read_uv(a, b, present).astype(np.float64)
            for row, n in zip(got, present):
                x[names.index(n)] = row
        for i, n in enumerate(names):
            for s, e in self._by_channel.get(n, ()):
                lo, hi = max(int(round(s * self.fs)) - a, 0), min(int(round(e * self.fs)) - a, x.shape[1])
                if hi > lo:
                    x[i, lo:hi] = np.nan
        return x


def result_rows(fitted: dict) -> list[str]:
    """The rows of the stored final signal of a result (its fitted.json as a dict)."""
    from ..pipeline.montage import output_names
    return list(fitted.get("output_names") or output_names(fitted["config"], fitted["names"]))


class ResultReader:
    """The alternative input: the FINAL signal of a run (S7, ``processed.npy`` at the output rate, uV) with the final quality masks (hard -> NaN). The adapter still
    does its own resampling / montage / filtering on top of it; note that S7 is already band-limited (e.g. 40 Hz low-pass), which a model trained on wider data
    may not like. Same interface as ``BranchReader`` (``record.names``, ``fs``, ``duration``, ``fingerprint``, call)."""

    source = "final"

    def __init__(self, result_dir: str, masks: list[dict] | None = None):
        from pathlib import Path
        from types import SimpleNamespace
        from ..pipeline.engine.signal import output_rate
        d = Path(result_dir)
        fitted = json.loads((d / "fitted.json").read_text(encoding="utf-8"))
        if masks is None:
            q = d / "quality.json"
            got = json.loads(q.read_text(encoding="utf-8")) if q.exists() else {}
            masks = got.get("masks", []) + got.get("flags", [])  # (the flags only count where they blind: whole-head clipping episodes)
        self.result_dir = d
        self.sig = np.load(d / "processed.npy", mmap_mode="r")
        self.names = result_rows(fitted)  # the rows of the stored signal: the electrodes, or the pairs of a bipolar run
        self.fs = float(output_rate(fitted["config"]["processing"], fitted["fs"]))
        self.samples = self.sig.shape[1]
        self.duration = self.samples / self.fs
        self.record = SimpleNamespace(names=self.names, samples=self.samples, fs=self.fs)
        # (a dropped electrode's row, kept in the result since 2026-12-09 with a whole-record "dropped" mask, is read as NaN: what the model got before, when the row
        # was missing. The raw branch (BranchReader) does not take this mask: it read the raw electrode before and still does)
        self.masks = integrity_masks(masks) + [m for m in masks if "dropped" in str(m.get("reason", "")).split(";")]
        self._by_channel: dict[str, list[tuple[float, float]]] = {}
        for m in self.masks:
            self._by_channel.setdefault(m["channel"], []).append((m["start"], m["end"]))

    def fingerprint(self) -> str:
        if getattr(self, "_fp", None) is None:
            h = hashlib.sha1(json.dumps(["final", self.samples, self.fs, self.names, sorted((m["channel"], round(m["start"], 3), round(m["end"], 3)) for m in self.masks),
                                         BRANCH_VERSION]).encode())
            for k in range(1, 10):
                a = min(int(self.samples * k / 10), max(self.samples - int(self.fs), 0))
                h.update(np.ascontiguousarray(self.sig[0, a:a + int(self.fs)]).tobytes())
            self._fp = h.hexdigest()[:16]
        return self._fp

    def __call__(self, t0: float, t1: float, names: list[str]) -> np.ndarray:
        a, b = max(0, int(round(t0 * self.fs))), min(self.samples, int(round(t1 * self.fs)))
        x = np.full((len(names), max(b - a, 0)), np.nan)
        for i, n in enumerate(names):
            if n in self.names and b > a:
                x[i] = np.asarray(self.sig[self.names.index(n), a:b], np.float64)
            for s, e in self._by_channel.get(n, ()):
                lo, hi = max(int(round(s * self.fs)) - a, 0), min(int(round(e * self.fs)) - a, x.shape[1])
                if hi > lo:
                    x[i, lo:hi] = np.nan
        return x


def params_hash(params: dict) -> str:
    return hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:12]


def provenance(det: Detector) -> dict:
    return dict(detector=det.spec.name, version=det.spec.version, weights_hash=det.weights_hash(), params=det.params(), spec=asdict(det.spec), branch_version=BRANCH_VERSION)


def file_sha256_cached(path, length: int = 16) -> str:
    """SHA-256 of a (large) weights file, remembered by (path, size, mtime) in the user's folder so a 2.6 GB checkpoint is read once, not per scan."""
    from pathlib import Path
    p = Path(path)
    st = p.stat()
    store = Path.home() / ".eegstudio" / "hash_cache.json"
    key = f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}"
    try:
        cache = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    except ValueError:
        cache = {}
    if key not in cache:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1 << 24), b""):
                h.update(block)
        cache[key] = h.hexdigest()
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps(cache), encoding="utf-8")
    return cache[key][:length]
