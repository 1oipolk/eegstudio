"""Survey a folder of NK recordings, propose channel classes, record per-layout confirmations.

The result is a JSON-serialisable ``IngestPlan``. Nothing is read beyond headers and sidecars here (fast, a few KB per file).
A person (or ``confirm_all_defaults``, explicit) must confirm each channel layout before ``extract`` copies any signal:
5-6 has only 8 layouts for 374 files, so one confirmation covers many files.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .channels import AUX, SCALP, SEEG, UNKNOWN, ChannelInfo, classify_channels, layout_fingerprint, record_type
from .nk import read_header
from .nk_meta import read_pnt

KINDS = (SCALP, SEEG, AUX, UNKNOWN)


@dataclass
class RecordInfo:
    id: str
    path: str
    fs: int
    samples: int
    duration: float
    layout: str
    record_type: str
    start_local: str
    model: str
    patient_key: str
    channels: list[dict]  # {index, original, name, kind, evidence}


@dataclass
class LayoutDecision:
    overrides: dict = field(default_factory=dict)  # str(index) -> {"kind": ..., "name": ...}
    include_aux: list[str] = field(default_factory=list)  # canonical aux names to copy with the scalp signal (e.g. ["EKG"])
    branches: list[str] = field(default_factory=lambda: ["eeg"])  # which branches take this layout: "eeg" (scalp leads), "seeg" (contacts); both when both are listed
    include_aux_seeg: list[str] = field(default_factory=list)  # aux names to copy with the contacts (the sEEG branch's own choice)
    confirmed: bool = False
    confirmed_by: str = ""
    confirmed_at: str = ""


@dataclass
class IngestPlan:
    root: str
    created: str
    records: list[RecordInfo]
    decisions: dict[str, LayoutDecision] = field(default_factory=dict)  # layout fingerprint -> decision

    # ------------------------------------------------------------------ queries
    def layouts(self) -> dict[str, list[RecordInfo]]:
        out: dict[str, list[RecordInfo]] = {}
        for r in self.records:
            out.setdefault(r.layout, []).append(r)
        return out

    def summary(self) -> dict:
        types: dict[str, int] = {}
        for r in self.records:
            types[r.record_type] = types.get(r.record_type, 0) + 1
        return dict(records=len(self.records), layouts=len(self.layouts()), types=types,
                    confirmed_layouts=sum(1 for d in self.decisions.values() if d.confirmed))

    def decision(self, layout: str) -> LayoutDecision:
        return self.decisions.setdefault(layout, LayoutDecision())

    # ------------------------------------------------------------------ persistence
    def save(self, path: str | Path) -> None:
        data = dict(root=self.root, created=self.created, records=[asdict(r) for r in self.records],
                    decisions={k: asdict(v) for k, v in self.decisions.items()})
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "IngestPlan":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["root"], d["created"], [RecordInfo(**r) for r in d["records"]],
                   {k: LayoutDecision(**v) for k, v in d.get("decisions", {}).items()})


def survey(root: str | Path, progress=None) -> IngestPlan:
    """Parse the header, channel table and sidecars of every ``*.EEG`` below ``root``."""
    root = Path(root)
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.upper() == ".EEG")
    records, seen = [], {}
    for i, path in enumerate(files):
        h = read_header(path)
        infos = classify_channels(list(h.channel_names))
        try:
            pnt = read_pnt(path.with_suffix(".PNT"))
        except (FileNotFoundError, ValueError):
            pnt = dict(start_local="", model="", patient_key="")
        stem = path.stem
        seen[stem] = seen.get(stem, 0) + 1
        rid = stem if seen[stem] == 1 else f"{stem}_{seen[stem]}"
        records.append(RecordInfo(rid, str(path), h.fs, h.n_samples, h.duration, layout_fingerprint(list(h.channel_names)),
                                  record_type(infos), pnt["start_local"], pnt["model"], pnt["patient_key"], [asdict(c) for c in infos]))
        if progress:
            progress((i + 1) / len(files), path.name)
    return IngestPlan(str(root), datetime.now(timezone.utc).isoformat(timespec="seconds"), records)


def confirm_layout(plan: IngestPlan, layout: str, *, by: str, overrides: dict | None = None, include_aux: list[str] | None = None,
                   branches: list[str] | None = None, include_aux_seeg: list[str] | None = None) -> LayoutDecision:
    """Record a person's decision for one layout. ``overrides`` maps a source channel index to {"kind": ..., "name": ...}.
    ``branches``: which branches take the layout (``["eeg"]``, ``["seeg"]`` or both; unchanged when None)."""
    if layout not in plan.layouts():
        raise KeyError(f"unknown layout {layout}")
    if not by.strip():
        raise ValueError("confirmation needs the name of the person who confirms")
    d = plan.decision(layout)
    for idx, o in (overrides or {}).items():
        if o.get("kind") not in (None, *KINDS):
            raise ValueError(f"bad kind {o.get('kind')!r}")
    d.overrides = {str(k): dict(v) for k, v in (overrides or d.overrides).items()}
    d.include_aux = list(include_aux if include_aux is not None else d.include_aux)
    d.include_aux_seeg = list(include_aux_seeg if include_aux_seeg is not None else d.include_aux_seeg)
    if branches is not None:
        bad = [b for b in branches if b not in ("eeg", "seeg")]
        if bad or not branches:
            raise ValueError(f"branches must be a non-empty subset of eeg, seeg (got {branches!r})")
        d.branches = [b for b in ("eeg", "seeg") if b in branches]
    d.confirmed, d.confirmed_by = True, by.strip()
    d.confirmed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return d


def confirm_all_defaults(plan: IngestPlan, *, by: str) -> int:
    """Explicit bulk confirmation of the automatic proposal for every unconfirmed layout. Returns how many were confirmed."""
    n = 0
    for layout in plan.layouts():
        if not plan.decision(layout).confirmed:
            confirm_layout(plan, layout, by=by)
            n += 1
    return n


@dataclass
class ChannelPlan:
    scalp: list[ChannelInfo]  # to extract, in file order
    aux: list[ChannelInfo]  # optional extras that were chosen (EKG...)
    seeg: list[ChannelInfo]  # the contacts: registered (EEG branch) or copied (sEEG branch)
    skipped: list[ChannelInfo]
    seeg_aux: list[ChannelInfo] = field(default_factory=list)  # aux channels chosen for the sEEG branch

    @property
    def extract_seeg(self) -> list[ChannelInfo]:
        return self.seeg + self.seeg_aux

    @property
    def extract(self) -> list[ChannelInfo]:
        return self.scalp + self.aux


def resolve_channels(record: RecordInfo, decision: LayoutDecision) -> ChannelPlan:
    """Apply a layout decision to a record's automatic classification."""
    infos = []
    for c in record.channels:
        o = decision.overrides.get(str(c["index"]), {})
        infos.append(ChannelInfo(c["index"], c["original"], o.get("name", c["name"]), o.get("kind", c["kind"]), c["evidence"] + ("; confirmed override" if o else "")))
    names = [c.name for c in infos]
    if len(set(n.upper() for n in names)) != len(names):
        raise ValueError("channel names are not unique after the confirmed overrides")
    scalp = [c for c in infos if c.kind == SCALP]
    aux = [c for c in infos if c.kind == AUX and c.name in set(decision.include_aux)]
    seeg = [c for c in infos if c.kind == SEEG]
    chosen = {c.index for c in scalp + aux + seeg}
    seeg_aux = [c for c in infos if c.kind == AUX and c.name in set(decision.include_aux_seeg)]
    return ChannelPlan(scalp, aux, seeg, [c for c in infos if c.index not in chosen], seeg_aux)
