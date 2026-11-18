"""Read-only import of the legacy raw package written by the old eegprep software (``raw_package.json`` + ``records/*.npz`` +
``labels.json``), e.g. the P1/P3 examples. Nothing is modified or copied.

Time basis: label times are global seconds from ``origin_local``; every record has its own ``start`` on that axis.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..ingest.raw_npz import RawNpz


@dataclass(frozen=True)
class LegacyRecord:
    index: int
    id: str
    start: float  # global seconds
    duration: float
    npz: Path
    sha256: str
    source_events: tuple  # doctor LOG events as stored by the old software (record-relative seconds)

    def open(self) -> RawNpz:
        return RawNpz(self.npz)


@dataclass(frozen=True)
class LegacyEvent:
    id: str
    onset: float  # global seconds
    offset: float | None
    status: str
    description: str
    uncertain: bool
    decision_source: str


class LegacyPackage:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        pkg = json.loads((self.root / "raw_package.json").read_text(encoding="utf-8"))
        if pkg.get("kind", "").find("raw") < 0:
            raise ValueError("not a raw package")
        src = pkg["source"]
        files = pkg["records"]
        if len(files) != len(src["records"]):
            raise ValueError("record lists of the package and its source disagree")
        self.origin_local = src["origin_local"]
        self.coverage = [tuple(c) for c in src["coverage"]]
        self.records = [
            LegacyRecord(i, s["id"], float(s["start"]), float(s["duration"]), self.root / f["npz"], f.get("sha256", ""),
                         tuple(s.get("source_events", ())))
            for i, (s, f) in enumerate(zip(src["records"], files))
        ]
        for a, b in zip(self.records, self.records[1:]):
            if b.start < a.start:
                raise ValueError("records are not in time order")
        self.events: list[LegacyEvent] = []
        lab = self.root / "labels.json"
        if lab.exists():
            review = json.loads(lab.read_text(encoding="utf-8")).get("review", {})
            for e in review.get("events", []):
                self.events.append(LegacyEvent(e["id"], float(e["onset"]), None if e.get("offset") is None else float(e["offset"]),
                                               e.get("status", ""), e.get("description", ""), bool(e.get("uncertain")),
                                               e.get("decision_source", "")))

    @property
    def duration(self) -> float:
        last = self.records[-1]
        return last.start + last.duration

    def record_at(self, t: float) -> LegacyRecord | None:
        """Record that contains global time ``t`` (None inside an acquisition gap)."""
        return next((r for r in self.records if r.start <= t < r.start + r.duration), None)

    def to_record_time(self, t: float) -> tuple[LegacyRecord, float]:
        r = self.record_at(t)
        if r is None:
            raise ValueError(f"time {t} s is not covered by any record (acquisition gap)")
        return r, t - r.start

    def events_in(self, record: LegacyRecord, status: str | None = "accept") -> list[tuple[LegacyEvent, float, float | None]]:
        """Events whose onset lies in ``record`` as (event, onset_in_record, offset_in_record or None)."""
        out = []
        for e in self.events:
            if (status is None or e.status == status) and record.start <= e.onset < record.start + record.duration:
                out.append((e, e.onset - record.start, None if e.offset is None else e.offset - record.start))
        return out

    def doctor_events_global(self, record: LegacyRecord) -> list[tuple[str, float]]:
        return [(x["description"], record.start + float(x["log_time_seconds"])) for x in record.source_events]
