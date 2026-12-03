"""The recordings of a work folder, whichever branches took them (Qt-free): one row per NK file, with its scalp (EEG branch) and contact (sEEG branch) records.

A **recording** is one NK file (its id is the file stem, the same in both branches). It can have

* an EEG-branch record ``<records>/<id>`` (the scalp leads; for a sEEG-only file the EEG branch only registers it),
* a sEEG-branch record ``<work>/records_seeg/<id>`` (the contacts),

and the person chooses which branches to *use* for it (``<work>/<id>/recording.json``): a recording that has both can be processed in one branch only. Everything that needs both
branches (an event "for both", the aligned view, an export with both sets) is offered only when both exist **and** both are on (``Recording.pairable``).

Within one file the scalp and the contacts are sampled by the same clock: same rate, same number of samples, same start (checked, not assumed: ``Recording.alignment``). Between
files the only link is the start time (to the second).

Shared per recording (not per branch): the label set ``<work>/<id>/labels`` (``labels.modality`` says what an event is about), the doctor's LOG/CMT, the patient, the clock.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

BRANCHES = ("eeg", "seeg")


def _meta(folder: Path) -> dict | None:
    try:
        if (folder / "done.json").exists():
            return json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return None


@dataclass
class Recording:
    id: str
    work: Path  # <work root>/<id>: the recording's own folder (labels, branch choice)
    eeg_dir: Path | None  # the EEG-branch record (None: not extracted by that branch)
    seeg_dir: Path | None
    eeg_meta: dict | None = None
    seeg_meta: dict | None = None
    use: dict = field(default_factory=lambda: dict(eeg=True, seeg=True))  # the person's choice

    # ------------------------------------------------------------------ what exists
    @property
    def record_type(self) -> str:
        return (self.eeg_meta or self.seeg_meta or {}).get("record_type", "")

    @property
    def patient_key(self) -> str:
        return (self.seeg_meta or self.eeg_meta or {}).get("patient_key", "")

    @property
    def start_local(self) -> str:
        return (self.seeg_meta or self.eeg_meta or {}).get("start_local", "")

    @property
    def has_scalp(self) -> bool:
        """The EEG branch has scalp leads of this file to work on (a sEEG-only file is only registered there)."""
        return self.eeg_meta is not None and self.eeg_meta.get("record_type") in ("eeg_only", "seeg_with_scalp")

    @property
    def has_contacts(self) -> bool:
        return self.seeg_meta is not None

    def exists(self, branch: str) -> bool:
        return self.has_scalp if branch == "eeg" else self.has_contacts

    def on(self, branch: str) -> bool:
        """The branch can be used for this recording (it exists and the person did not turn it off)."""
        return self.exists(branch) and bool(self.use.get(branch, True))

    @property
    def branches(self) -> list[str]:
        return [b for b in BRANCHES if self.on(b)]

    @property
    def pairable(self) -> bool:
        """Both branches are in use and share a clock: events for both, the aligned view and the combined export are offered."""
        return self.on("eeg") and self.on("seeg") and self.alignment()["aligned"]

    def alignment(self) -> dict:
        """Do the scalp and the contact records of this file have the same clock? {aligned, reasons, fs, samples, start_local}."""
        if not (self.has_scalp and self.has_contacts):
            return dict(aligned=False, reasons=["只有一边的记录"], fs=None, samples=None, start_local=self.start_local)
        a, b = self.eeg_meta, self.seeg_meta
        why = []
        for key, name in (("fs", "采样率"), ("samples", "采样点数"), ("start_local", "开始时间")):
            if a.get(key) != b.get(key):
                why.append(f"{name}不同（EEG {a.get(key)}，sEEG {b.get(key)}）")
        return dict(aligned=not why, reasons=why, fs=b.get("fs"), samples=b.get("samples"), start_local=b.get("start_local"))

    def missing_reason(self, branch: str) -> str:
        """Why this recording has no record of ``branch``: the file does not have those leads, or it has them and the import did not give them to the branch (then the
        import page can: tick the branch for the file's layout and extract; the other branch's record is left as it is)."""
        t = self.record_type
        if branch == "eeg":
            if t == "seeg_with_scalp":
                return "文件里有头皮导联，但导入时没有交给 EEG 支线（① 导入里给这种布局勾上 EEG 支线再提取）"
            return "只有 sEEG 触点，没有完整的头皮 19 导" if t == "seeg_only" else "导入时没有交给 EEG 支线"
        if t == "seeg_with_scalp":
            return "文件里有 sEEG 触点，但导入时没有交给 sEEG 支线（① 导入里给这种布局勾上 sEEG 支线再提取）"
        return "植入前的 EEG 记录，没有 sEEG 触点" if t == "eeg_only" else "导入时没有交给 sEEG 支线"

    def pair_reason(self) -> str:
        """Why the 'both' features are greyed out (empty when they are available)."""
        if self.pairable:
            return ""
        if not (self.has_scalp and self.has_contacts):
            return self.missing_reason("eeg" if not self.has_scalp else "seeg")
        off = [n for b, n in (("eeg", "EEG"), ("seeg", "sEEG")) if not self.use.get(b, True)]
        if len(off) == 2:
            return "两条支线都没开"
        if off:
            return f"你只走了一条支线（{'、'.join(off)} 没开）"
        return "；".join(self.alignment()["reasons"])

    # ------------------------------------------------------------------ what is shared
    @property
    def labels_dir(self) -> Path:
        return self.work / "labels"

    @property
    def off(self) -> bool:
        """The person left this recording out of every branch it has (it stays in the table, greyed; no branch's pages show it)."""
        return not self.branches and any(self.exists(b) for b in BRANCHES)

    def set_use(self, branch: str, on: bool) -> None:
        """Take the recording into a branch or leave it out; both may be off (the recording is then in no branch)."""
        if branch not in BRANCHES:
            raise ValueError(f"branch must be one of {BRANCHES}")
        self.use[branch] = bool(on)
        self.work.mkdir(parents=True, exist_ok=True)
        tmp = self.work / "recording.json.tmp"
        tmp.write_text(json.dumps(dict(use=self.use), indent=1), encoding="utf-8")
        tmp.replace(self.work / "recording.json")

    def summary(self) -> dict:
        al = self.alignment()
        return dict(id=self.id, type=self.record_type, patient=self.patient_key[:6], start=self.start_local, eeg=self.exists("eeg"), seeg=self.exists("seeg"), useEeg=self.on("eeg"), useSeeg=self.on("seeg"),
                    pairable=self.pairable, pairReason=self.pair_reason(), aligned=al["aligned"], off=self.off)


def branch_used(work_root: str | Path, rid: str, branch: str) -> bool:
    """Has the person left this branch on for the recording (default: yes)? Read from ``<work>/<id>/recording.json``; cheap, for the branches' own record lists."""
    try:
        return bool(json.loads((Path(work_root) / rid / "recording.json").read_text(encoding="utf-8")).get("use", {}).get(branch, True))
    except (OSError, ValueError):
        return True


def records_dir_of(work: Path) -> Path:
    """Where the EEG branch keeps its records: the folder named in ``project.json``, else ``<work>/records`` (as ``Project.for_workspace``)."""
    try:
        r = json.loads((work / "project.json").read_text(encoding="utf-8")).get("records")
        if r:
            return Path(r)
    except (OSError, ValueError):
        pass
    return work / "records"


def list_recordings(work: str | Path, records_dir: str | Path | None = None, seeg_dir: str | Path | None = None) -> list[Recording]:
    """Every recording of the work folder (either branch has it), in order of patient and start time."""
    work = Path(work)
    eeg_root = Path(records_dir) if records_dir is not None else records_dir_of(work)
    seeg_root = Path(seeg_dir) if seeg_dir is not None else work / "records_seeg"
    ids: dict[str, list] = {}
    for root, slot in ((eeg_root, 0), (seeg_root, 1)):
        if root.exists():
            for d in sorted(root.iterdir()):
                m = _meta(d) if d.is_dir() else None
                if m is not None and not d.name.startswith("."):
                    ids.setdefault(d.name, [None, None])[slot] = (d, m)
    out = []
    for rid, (e, s) in ids.items():
        use = dict(eeg=True, seeg=True)
        try:
            use.update(json.loads((work / rid / "recording.json").read_text(encoding="utf-8")).get("use", {}))
        except (OSError, ValueError):
            pass
        out.append(Recording(rid, work / rid, e[0] if e else None, s[0] if s else None, e[1] if e else None, s[1] if s else None, use))
    out.sort(key=lambda r: (r.patient_key, r.start_local, r.id))
    return out


def get_recording(work: str | Path, rid: str, **kw) -> Recording:
    r = next((x for x in list_recordings(work, **kw) if x.id == rid), None)
    if r is None:
        raise KeyError(rid)
    return r
