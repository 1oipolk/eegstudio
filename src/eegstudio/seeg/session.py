"""One sEEG record's work folder: parameters, the person's decisions about contacts, quality aids, the processed result, and what is stale (Qt-free).

``<work>/``::

    params.json      the ProcessParams in force (main band, reference, HFO)
    decisions.json   contacts removed for the whole record (who, when, why); decisions.jsonl is the append-only trail (every removal and restoration)
    quality/         the aids (quality.json, features.npz, spectro.npy)           -- stale when the record or the quality rules changed
    result/          the processed signals (main.npy, hfo.npy, result.json)       -- stale when parameters, decisions or the record changed
    viewer_cache/    pyramids of the viewer

Decisions are the person's: removing a contact needs an operator name (as in the labelling). A removal is for the whole record, as the data call for (the contacts
are stable); a decision changes the result (the contact is neither averaged nor paired), so the stored result becomes stale.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .montage import MontageSpec
from .process import RESULT_VERSION, ProcessParams, process_record
from .quality import QUALITY_VERSION, Quality, compute_quality
from .record import SeegRecord


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DecisionError(ValueError):
    pass


class SeegSession:
    def __init__(self, record: SeegRecord, work_dir: str | Path, operator: str = ""):
        self.record = record
        self.dir = Path(work_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.operator = operator
        p = self.dir / "params.json"
        self.params = ProcessParams.from_json(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else ProcessParams()
        d = self.dir / "decisions.json"
        self._removed: dict[str, dict] = json.loads(d.read_text(encoding="utf-8")).get("removed", {}) if d.exists() else {}
        self._removed = {c: v for c, v in self._removed.items() if c in record.contacts}

    # ------------------------------------------------------------------ locations
    @property
    def quality_dir(self) -> Path:
        return self.dir / "quality"

    @property
    def result_dir(self) -> Path:
        return self.dir / "result"

    @property
    def cache_dir(self) -> Path:
        return self.dir / "viewer_cache"

    # ------------------------------------------------------------------ parameters
    def save_params(self) -> None:
        self._write(self.dir / "params.json", self.params.to_json())

    def set_params(self, params: ProcessParams) -> list[str]:
        """Takes the parameters if they are valid for this record (returns the problems otherwise and keeps the old ones)."""
        problems = params.problems(self.record.fs)
        if problems:
            return problems
        self.params = params
        self.save_params()
        return []

    def set_montage(self, spec: MontageSpec) -> None:
        self.params.montage = spec
        self.save_params()

    # ------------------------------------------------------------------ decisions
    @property
    def removed(self) -> set[str]:
        return set(self._removed)

    def removal_info(self, contact: str) -> dict | None:
        return self._removed.get(contact)

    def _decide(self, action: str, contacts: list[str], note: str) -> None:
        by = self.operator.strip()
        if not by:
            raise DecisionError("需要操作者姓名")
        unknown = [c for c in contacts if c not in self.record.contacts]
        if unknown:
            raise DecisionError(f"记录里没有这些触点：{unknown}")
        with open(self.dir / "decisions.jsonl", "a", encoding="utf-8") as f:
            for c in contacts:
                f.write(json.dumps(dict(at=_now(), by=by, action=action, contact=c, note=note), ensure_ascii=False) + "\n")

    def remove(self, contacts: list[str], note: str = "") -> list[str]:
        """Take contacts out of the record for good (whole record). Returns the ones that were newly removed."""
        new = [c for c in contacts if c not in self._removed]
        self._decide("remove", new, note)
        for c in new:
            self._removed[c] = dict(by=self.operator.strip(), at=_now(), note=note)
        self._save_decisions()
        return new

    def restore(self, contacts: list[str], note: str = "") -> list[str]:
        gone = [c for c in contacts if c in self._removed]
        self._decide("restore", gone, note)
        for c in gone:
            del self._removed[c]
        self._save_decisions()
        return gone

    def trail(self) -> list[dict]:
        p = self.dir / "decisions.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []

    def _save_decisions(self) -> None:
        self._write(self.dir / "decisions.json", dict(removed=self._removed))

    @staticmethod
    def _write(path: Path, data) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    # ------------------------------------------------------------------ keys: what the stored things depend on
    def record_identity(self) -> str:
        """The data's identity: the signal hash recorded at extraction, the gains of the rows, the shape."""
        gains = [c.get("uv_per_count") for c in self.record.channels]
        blob = json.dumps([self.record.meta.get("extraction", {}).get("signal_sha256", ""), gains, self.record.samples, self.record.fs, self.record.names], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    def result_key(self) -> str:
        blob = json.dumps([self.params.to_json(), sorted(self._removed), self.record_identity(), RESULT_VERSION], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    def quality_key(self) -> str:
        return hashlib.sha1(json.dumps([self.record_identity(), QUALITY_VERSION]).encode()).hexdigest()[:16]

    # ------------------------------------------------------------------ quality aids
    def quality_state(self) -> str:
        """none | fresh | stale"""
        p = self.quality_dir / "quality.json"
        if not (self.quality_dir / "done.json").exists() or not p.exists():
            return "none"
        info = json.loads(p.read_text(encoding="utf-8"))
        return "fresh" if info.get("key") == self.quality_key() else "stale"

    def compute_quality(self, progress=None, cancelled=lambda: False, **kw) -> dict:
        res = compute_quality(self.record, self.quality_dir, progress=progress, cancelled=cancelled, **kw)
        res["key"] = self.quality_key()
        self._write(self.quality_dir / "quality.json", res)
        return res

    def quality(self) -> Quality | None:
        return Quality(self.quality_dir) if self.quality_state() != "none" else None

    # ------------------------------------------------------------------ result
    def result_state(self) -> str:
        """none | fresh | stale"""
        p = self.result_dir / "result.json"
        if not (self.result_dir / "done.json").exists() or not p.exists():
            return "none"
        return "fresh" if json.loads(p.read_text(encoding="utf-8")).get("key") == self.result_key() else "stale"

    def has_result(self) -> bool:
        return self.result_state() != "none"

    def result_info(self) -> dict | None:
        p = self.result_dir / "result.json"
        return json.loads(p.read_text(encoding="utf-8")) if self.has_result() else None

    def run(self, progress=None, cancelled=lambda: False, **kw) -> dict:
        """Process the record with the parameters and decisions now in force."""
        res = process_record(self.record, self.params, self._removed.keys(), self.result_dir, progress=progress, cancelled=cancelled, extra=dict(key=self.result_key()), **kw)
        return res

    def state(self) -> dict:
        return dict(quality=self.quality_state(), result=self.result_state(), removed=sorted(self._removed), params=self.params.to_json())
