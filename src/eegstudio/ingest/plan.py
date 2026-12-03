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


BRANCHES = ("eeg", "seeg")


def branches_of_type(rtype: str) -> list[str]:
    """The branches a file of this type can go to: EEG needs the 19 core scalp leads, sEEG at least 8 contacts (``channels.record_type``)."""
    return [b for b, ok in (("eeg", rtype in ("eeg_only", "seeg_with_scalp")), ("seeg", rtype in ("seeg_only", "seeg_with_scalp"))) if ok]


def default_branches(rtype: str) -> list[str]:
    """The proposal before a person chooses: the EEG branch where it is possible (unchanged for EEG files and sEEG files with scalp leads), the sEEG branch for a file that
    has only contacts, none for a file in which neither was recognised (the person can reclassify its channels)."""
    can = branches_of_type(rtype)
    return ["eeg"] if "eeg" in can else can


@dataclass
class LayoutDecision:
    overrides: dict = field(default_factory=dict)  # str(index) -> {"kind": ..., "name": ...}
    include_aux: list[str] = field(default_factory=list)  # canonical aux names to copy with the scalp signal (e.g. ["EKG"])
    branches: list[str] = field(default_factory=lambda: ["eeg"])  # which branches take this layout: "eeg" (scalp leads), "seeg" (contacts); both when both are listed
    # (the default here is only for old plans; ``IngestPlan.decision`` proposes by the file's type, and only the branches the confirmed classification allows count: ``effective_branches``)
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
        if layout not in self.decisions:
            rep = next((r for r in self.records if r.layout == layout), None)
            self.decisions[layout] = LayoutDecision(branches=default_branches(rep.record_type) if rep is not None else ["eeg"])
        return self.decisions[layout]

    def normalize_branches(self) -> list[str]:
        """Bring the stored branch choices in line with what each layout allows (plans written before the rule existed proposed the EEG branch for every layout, also for
        files with only contacts). A choice that was never confirmed becomes the proposal for the file's type; a confirmed choice keeps the branches it allows; a confirmed
        choice that allows none (an sEEG-only layout confirmed for the EEG branch: it never extracted anything) goes back to "to be confirmed". Returns those layouts."""
        reset = []
        for fp, recs in self.layouts().items():
            d = self.decisions.get(fp)
            if d is None:
                continue
            try:
                t = effective_type(recs[0], d)
            except ValueError:  # (duplicate names after the overrides: shown as an error on the page)
                continue
            if not d.confirmed:
                d.branches = default_branches(t)
                continue
            ok = [b for b in d.branches if b in branches_of_type(t)]
            if not d.branches:  # a confirmed "no branch" (not extracted) stays as it is
                continue
            if ok:
                d.branches = ok
            elif branches_of_type(t):
                d.branches, d.confirmed, d.confirmed_by, d.confirmed_at = default_branches(t), False, "", ""
                reset.append(fp)
        return reset

    # ------------------------------------------------------------------ persistence
    def save(self, path: str | Path) -> None:
        data = dict(root=self.root, created=self.created, records=[asdict(r) for r in self.records],
                    decisions={k: asdict(v) for k, v in self.decisions.items()})
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "IngestPlan":
        """The saved plan, with its branch choices brought in line with the rule (``normalize_branches``; the layouts that went back to "to be confirmed" are in
        ``plan.reset_layouts``)."""
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        plan = cls(d["root"], d["created"], [RecordInfo(**r) for r in d["records"]],
                   {k: LayoutDecision(**v) for k, v in d.get("decisions", {}).items()})
        plan.reset_layouts = plan.normalize_branches()
        return plan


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
                   branches: list[str] | None = None, include_aux_seeg: list[str] | None = None, where_possible: bool = False) -> LayoutDecision:
    """Record a person's decision for one layout. ``overrides`` maps a source channel index to {"kind": ..., "name": ...}.
    ``branches``: which branches take the layout (``["eeg"]``, ``["seeg"]`` or both; unchanged when None). A branch the layout cannot go to (by the confirmed
    classification) is refused, unless ``where_possible`` (a bulk confirmation of many layouts: "these branches where the file allows them")."""
    if layout not in plan.layouts():
        raise KeyError(f"unknown layout {layout}")
    if not by.strip():
        raise ValueError("confirmation needs the name of the person who confirms")
    old = plan.decision(layout)
    for idx, o in (overrides or {}).items():
        if o.get("kind") not in (None, *KINDS):
            raise ValueError(f"bad kind {o.get('kind')!r}")
    if branches is not None:
        bad = [b for b in branches if b not in BRANCHES]
        if bad:
            raise ValueError(f"branches must be a subset of eeg, seeg (got {branches!r}; empty = not extracted)")
    # the new decision is checked as a whole before it replaces the old one (a refused confirmation leaves the old one as it was)
    d = LayoutDecision(overrides={str(k): dict(v) for k, v in (overrides or old.overrides).items()},
                       include_aux=list(include_aux if include_aux is not None else old.include_aux),
                       branches=[b for b in BRANCHES if b in branches] if branches is not None else list(old.branches),
                       include_aux_seeg=list(include_aux_seeg if include_aux_seeg is not None else old.include_aux_seeg))
    rep = plan.layouts()[layout][0]
    t = effective_type(rep, d)  # (with the overrides just given: the classification the person confirms; raises for duplicate names)
    can = branches_of_type(t)
    if branches is not None and not where_possible and not set(d.branches) <= set(can):
        raise ValueError(f"这种布局不能走 {'、'.join(b for b in d.branches if b not in can)} 支线（按确认的通道分类：{branch_reason(t)}）")
    if branches is not None and not branches:
        d.branches = []  # the person chose no branch: the files of this layout are not extracted
    else:
        d.branches = [b for b in d.branches if b in can] or default_branches(t)
    d.confirmed, d.confirmed_by = True, by.strip()
    d.confirmed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    plan.decisions[layout] = d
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


def effective_type(record: RecordInfo, decision: LayoutDecision) -> str:
    """The file's type by the classification as confirmed (the person's overrides included), not by the automatic one: e.g. contacts the automatic rule did not
    recognise and the person marked as contacts make a file that was "unknown" a sEEG file. Raises ValueError like ``resolve_channels``."""
    cp = resolve_channels(record, decision)
    return record_type(cp.scalp + cp.seeg)


def effective_branches(record: RecordInfo, decision: LayoutDecision) -> list[str]:
    """The chosen branches that the confirmed classification allows (what extraction does)."""
    can = branches_of_type(effective_type(record, decision))
    return [b for b in decision.branches if b in can]


def branch_reason(rtype: str) -> str:
    """Why a branch is not possible for a file of this type (for the page)."""
    return {"eeg_only": "没有 sEEG 触点（少于 8 个）", "seeg_only": "没有完整的头皮 19 导", "unknown": "既没有完整的头皮 19 导，也没有 sEEG 触点；可以在通道表里改分类",
            "seeg_with_scalp": ""}.get(rtype, "")
