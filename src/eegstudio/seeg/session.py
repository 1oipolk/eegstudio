"""One sEEG record's work folder: parameters, the person's decisions about contacts, quality aids, the processed result, and what is stale (Qt-free).

``<work>/``::

    params.json      the ProcessParams in force (main band, reference, HFO)
    decisions.json   contacts removed for the whole record (who, when, why); decisions.jsonl is the append-only trail (every removal and restoration)
    qc_overrides.json  the person's decisions on marked stretches (dismissed marks, own marks), as in the EEG branch; each carries who and when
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
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..viewer_core import quality_view as qv
from . import marks
from .montage import MontageSpec
from .process import RESULT_VERSION, ProcessParams, process_record
from .quality import QUALITY_VERSION, Quality, compute_quality
from .record import SeegRecord


AIDS_DEFAULTS = dict(fine_s=1.0, rail_count=marks.RAIL_COUNT, rail_gap_s=marks.RAIL_GAP_S, rail_min_samples=marks.RAIL_MIN_SAMPLES,
                     flat_min_s=marks.FLAT_MIN_S)  # compute_quality's own defaults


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
        # set by the patient's session (``seeg/prep.py``) when the record is processed as part of its timeline; unset, the record works on its own as before
        self.aids_options: dict = {}  # passed to compute_quality (e.g. fine_s), part of the aids' key
        self.marks_provider = None  # callable(session) -> the automatic marks (stimulation with the step's margins + the timeline assessment's stretches)
        self.handling_options: dict = {}  # passed to handled_intervals (pad_s, merge_gap_s)
        self.group = None  # the patient's session that wires this one (its table is the parameters)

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

    @property
    def labels_dir(self) -> Path:
        """The label set of this recording: ``<work>/<id>/labels``, the same folder the EEG branch uses (the labels are the recording's, not a branch's; ``recordings.py``).
        A session outside the ``<work>/seeg/<id>`` layout keeps its own ``labels`` folder. Labels that an earlier version wrote into ``<work>/seeg/<id>/labels`` are moved there
        the first time they are looked for (when the shared set is still empty; otherwise they stay where they are and ``labels_not_merged.txt`` says so)."""
        old = self.dir / "labels"
        if self.dir.parent.name != "seeg":
            return old
        new = self.dir.parent.parent / self.record.id / "labels"
        if (old / "labels.json").exists():
            if not (new / "labels.json").exists():
                new.mkdir(parents=True, exist_ok=True)
                for name in ("labels.json", "audit.jsonl"):
                    if (old / name).exists():
                        shutil.copy2(old / name, new / name)
                old.rename(self.dir / "labels.migrated")
            else:
                (self.dir / "labels_not_merged.txt").write_text(f"{old} has labels, and so has {new}: the shared set in {new} is used, these were not merged.\n", encoding="utf-8")
        return new

    # ------------------------------------------------------------------ parameters
    def save_params(self) -> None:
        self._write(self.dir / "params.json", self.params.to_json())

    def set_params(self, params: ProcessParams) -> list[str]:
        """Takes the parameters if they are valid for this record (returns the problems otherwise and keeps the old ones)."""
        problems = params.problems(self.record.fs)
        if problems:
            return problems
        if self.group is not None:  # a record of a patient's timeline: the parameters are the patient's table (every record), not this record's own
            from .config import from_params
            self.group.set_table(from_params(params, base=self.group.cfg))
            return []
        self.params = params
        self.save_params()
        return []

    def set_montage(self, spec: MontageSpec) -> None:
        if self.group is not None:
            p = ProcessParams.from_json(self.params.to_json())
            p.montage = spec
            self.set_params(p)
            return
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
        blob = json.dumps([self.params.to_json(), sorted(self._removed), self.record_identity(), RESULT_VERSION, marks.intervals_signature(self.intervals())], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    def quality_key(self) -> str:
        opts = {k: v for k, v in self.aids_options.items() if AIDS_DEFAULTS.get(k) != v}  # (the default options give the same key as a session that sets none)
        extra = [sorted(opts.items())] if opts else []
        return hashlib.sha1(json.dumps([self.record_identity(), QUALITY_VERSION, *extra]).encode()).hexdigest()[:16]

    # ------------------------------------------------------------------ quality aids
    def quality_state(self) -> str:
        """none | fresh | stale"""
        p = self.quality_dir / "quality.json"
        try:  # (another thread may be replacing the folder just now: what cannot be read is not there yet)
            if not (self.quality_dir / "done.json").exists() or not p.exists():
                return "none"
            info = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "none"
        return "fresh" if info.get("key") == self.quality_key() else "stale"

    def compute_quality(self, progress=None, cancelled=lambda: False, **kw) -> dict:
        return compute_quality(self.record, self.quality_dir, progress=progress, cancelled=cancelled, key=self.quality_key(), **{**self.aids_options, **kw})

    def quality(self) -> Quality | None:
        return Quality(self.quality_dir) if self.quality_state() != "none" else None

    # ------------------------------------------------------------------ S1 marks, the person's decisions on them, S2 handling
    @property
    def overrides_path(self) -> Path:
        return self.dir / "qc_overrides.json"

    def overrides(self) -> list:
        try:
            return qv.load_overrides(self.overrides_path)
        except (OSError, ValueError, TypeError):
            return []

    def save_overrides(self, overrides: list) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        qv.save_overrides(self.overrides_path, overrides)

    def auto_marks(self) -> list[dict]:
        """The marks without the person's decisions (stimulation of the log; saturation and flat runs when the aids were computed, also stale aids: they are what is on disk)."""
        if self.marks_provider is not None:
            return self.marks_provider(self)
        q = self.quality()
        return marks.auto_marks(self.record, q)

    def marks(self) -> list[dict]:
        """The marks in force: the automatic ones after the person's dismissals and own marks, without the contacts the person removed."""
        return marks.effective_marks(self.auto_marks(), self.overrides(), self._removed)

    def intervals(self) -> dict[str, list[tuple[int, int]]]:
        """The stretches S2 treats under the parameters in force ({} when everything is 'keep': then the marks do not touch the signal and cannot make the result stale)."""
        p = self.params
        if p.stim_handling == "keep" and p.bad_handling == "keep":
            return {}
        return marks.handled_intervals(self.record, self.marks(), stim=p.stim_handling, scope=p.stim_scope, bad=p.bad_handling, removed=frozenset(self._removed),
                                       **self.handling_options)

    # ------------------------------------------------------------------ result
    def result_state(self) -> str:
        """none | fresh | stale"""
        p = self.result_dir / "result.json"
        try:
            if not (self.result_dir / "done.json").exists() or not p.exists():
                return "none"
            key = json.loads(p.read_text(encoding="utf-8")).get("key")
        except (OSError, ValueError):
            return "none"
        return "fresh" if key == self.result_key() else "stale"

    def has_result(self) -> bool:
        return self.result_state() != "none"

    def result_info(self) -> dict | None:
        p = self.result_dir / "result.json"
        return json.loads(p.read_text(encoding="utf-8")) if self.has_result() else None

    def run(self, progress=None, cancelled=lambda: False, **kw) -> dict:
        """Process the record with the parameters and decisions now in force."""
        res = process_record(self.record, self.params, self._removed.keys(), self.result_dir, progress=progress, cancelled=cancelled, extra=dict(key=self.result_key()),
                             intervals=self.intervals(), **kw)
        return res

    def state(self) -> dict:
        return dict(quality=self.quality_state(), result=self.result_state(), removed=sorted(self._removed), params=self.params.to_json())
