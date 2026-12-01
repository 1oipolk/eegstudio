"""A project: the extracted scalp records of a recording folder (EEG files and the scalp leads of sEEG files side by side) and their processing state.

One folder of records, one work root; every record has its own work folder ``<work_root>/<id>`` (the same layout the preprocessing page uses: ``config.json``,
``results/``, ``checks.json``, ``labels/`` ...), so a record can be opened in the application at any time and a batch run only does what the page would do.

Record types differ in rate (500 Hz EEG, 2000 Hz sEEG files) and in what the scalp leads are connected to, so each type has a **profile**: parameter changes applied to
the *initial* parameter table of a record of that type (defaults: none, but they can be edited in ``project.json``). A work folder that already has a ``config.json``
(someone edited it) is never touched by a profile. sEEG-only files (no scalp leads) are listed but cannot be processed here.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .ingest.scalp_record import KIND, ScalpRecord
from .labels.rules import markers_from_log
from .pipeline import cards
from .pipeline.session import Cancelled, PrepSession
from .recordings import branch_used

TYPE_NAMES = {"eeg_only": "EEG", "seeg_with_scalp": "sEEG文件·头皮导联", "seeg_only": "仅sEEG"}
DEFAULT_PROFILES = {"eeg_only": dict(), "seeg_with_scalp": dict()}  # flat parameter key -> value, e.g. {"processing.reference": "robust"}


@dataclass
class Entry:
    id: str
    path: Path
    record_type: str
    fs: float
    hours: float
    channels: int
    start_local: str
    patient_key: str
    has_a1a2: bool
    seeg_contacts: int
    onset_words: int  # lines of the doctor's LOG that look like a seizure onset (candidates only)
    log_lines: int

    @property
    def type_name(self) -> str:
        return TYPE_NAMES.get(self.record_type, self.record_type)


def _label_summary(folder: Path) -> dict:
    p = folder / "labels" / "labels.json"
    """What the records page says about a record's labels: final segments (the person's, or model auto), unfinished segments (drafts not final), reviewed."""
    if not p.exists():
        return dict(finals=0, review=False, decided=0, unfinished=0)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        done = {s for f in d.get("finals", {}).values() for s in f.get("sources", [])}
        return dict(finals=len(d.get("finals", {})), review=bool(d.get("review") and d["review"].get("complete")), decided=len(d.get("decisions", {})),
                    unfinished=sum(1 for k in d.get("drafts", {}) if k not in done))
    except (OSError, ValueError):
        return dict(finals=0, review=False, decided=0, unfinished=0)


class Project:
    def __init__(self, records_dir: str | Path, work_root: str | Path, only: str | None = None, fixed_work: str | Path | None = None):
        """``only`` restricts the project to one record folder (by folder name); ``fixed_work`` is then that record's work folder itself (single-record use of the application)."""
        self.records_dir, self.work_root = Path(records_dir), Path(work_root)
        self.only, self.fixed_work = only, (Path(fixed_work) if fixed_work else None)
        self.work_root.mkdir(parents=True, exist_ok=True)
        cfg = self.work_root / "project.json"
        if cfg.exists():
            self.profiles = json.loads(cfg.read_text(encoding="utf-8")).get("profiles", {})
        else:
            self.profiles = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
            self.save()
        self._entries: list[Entry] | None = None

    @classmethod
    def for_workspace(cls, work: str | Path) -> "Project":
        """The project of a work folder (created when missing): records come from the folder named in its project.json, else from <work>/records."""
        work = Path(work)
        work.mkdir(parents=True, exist_ok=True)
        cfg = work / "project.json"
        records = None
        if cfg.exists():
            try:
                records = json.loads(cfg.read_text(encoding="utf-8")).get("records")
            except ValueError:
                records = None
        return cls(records or work / "records", work)

    def save(self) -> None:
        (self.work_root / "project.json").write_text(json.dumps(dict(records=str(self.records_dir), profiles=self.profiles), ensure_ascii=False, indent=1), encoding="utf-8")

    # ------------------------------------------------------------------ records
    def entries(self, refresh: bool = False) -> list[Entry]:
        """Completed scalp records below ``records_dir``, ordered by patient and recording time (partial extractions are ignored)."""
        if self._entries is None or refresh:
            out = []
            for d in sorted(self.records_dir.iterdir()) if self.records_dir.exists() else []:
                if not (d / "done.json").exists() or not (d / "meta.json").exists():
                    continue
                try:
                    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
                except ValueError:
                    continue
                if meta.get("kind") != KIND or (self.only and d.name != self.only):
                    continue
                if self.fixed_work is None and not branch_used(self.work_root, meta["id"], "eeg"):
                    continue  # (the person did not take this recording into the EEG branch)
                names = [c["name"] for c in meta["channels"]]
                try:
                    contacts = len(json.loads((d / "seeg_registry.json").read_text(encoding="utf-8")).get("contacts", []))
                except (OSError, ValueError):
                    contacts = 0
                try:
                    log = json.loads((d / "doctor_events.json").read_text(encoding="utf-8")).get("log", [])
                except (OSError, ValueError):
                    log = []
                out.append(Entry(meta["id"], d, meta.get("record_type", ""), float(meta["fs"]), meta["samples"] / float(meta["fs"]) / 3600, len(names), meta.get("start_local", ""),
                                 meta.get("patient_key", ""), "A1" in names and "A2" in names, contacts, sum(1 for m in markers_from_log(log) if m.role == "start"), len(log)))
            out.sort(key=lambda e: (e.patient_key, e.start_local, e.id))
            self._entries = out
        return self._entries

    def entry(self, rid: str) -> Entry:
        e = next((x for x in self.entries() if x.id == rid), None)
        if e is None:
            raise KeyError(rid)
        return e

    def job_location(self) -> dict:
        """What a worker process needs to find the same work folders (the single-record use of the application puts the work in one fixed folder)."""
        return dict(only=self.only, fixed_work=None if self.fixed_work is None else str(self.fixed_work))

    def work_dir(self, rid: str) -> Path:
        return self.fixed_work if self.fixed_work is not None else self.work_root / rid

    # ------------------------------------------------------------------ processing state
    def status(self, rid: str) -> dict:
        """Cheap state of one record for the table (reads small files and the result's parameter table, not signals)."""
        e = self.entry(rid)
        wd = self.work_dir(rid)
        info = dict(state="none", pending=0, **_label_summary(wd))
        if (wd / "current.json").exists() or (wd / "config.json").exists():
            try:
                with ScalpRecord(e.path) as rec:
                    s = PrepSession(rec, wd)
                    info["state"] = s.state()
                    info["pending"] = s.pending() if info["state"] != "none" else 0
            except (OSError, ValueError, KeyError):
                info["state"] = "error"
        failed = self._failures().get(rid)
        if failed and info["state"] in ("none", "stale"):
            info["error"] = failed
        return info

    def _failures(self) -> dict:
        p = self.work_root / "batch_report.json"
        try:
            return {r["id"]: r["error"] for r in json.loads(p.read_text(encoding="utf-8")).get("records", []) if r.get("error")}
        except (OSError, ValueError):
            return {}

    def table(self, record_type: str | None = None) -> list[dict]:
        rows = []
        for e in self.entries():
            if record_type and e.record_type != record_type:
                continue
            rows.append(dict(id=e.id, start=e.start_local[:16].replace("T", " "), type=e.record_type, typeName=e.type_name, fs=e.fs, hours=round(e.hours, 2), channels=e.channels, hasA1A2=e.has_a1a2, contacts=e.seeg_contacts,
                             onsetWords=e.onset_words, logLines=e.log_lines, patient=e.patient_key[:6], processable=e.record_type in ("eeg_only", "seeg_with_scalp"), **self.status(e.id)))
        return rows

    def profile(self, record_type: str) -> dict:
        return dict(self.profiles.get(record_type, {}))

    def open_session(self, rid: str, record=None) -> PrepSession:
        """The preprocessing session of a record; a *new* work folder starts from the project's profile for its type, an existing one is left alone."""
        e = self.entry(rid)
        rec = record or ScalpRecord(e.path)
        wd = self.work_dir(rid)
        fresh = not (wd / "config.json").exists()
        flags = [m.time for m in markers_from_log(json.loads((e.path / "doctor_events.json").read_text(encoding="utf-8")).get("log", [])) if m.role == "start"]
        s = PrepSession(rec, wd, flags=flags)
        if fresh:
            for key, value in self.profile(e.record_type).items():
                err = s.set_value(key, value)
                if err:
                    raise ValueError(f"profile of {e.record_type}: {key}={value!r}: {err}")
            s.save_config()
        return s


# ------------------------------------------------------------------------------------------------ batch
def process_one(job: dict) -> dict:
    """Process one record (top-level function so that worker processes can run it). Never raises: failures come back as ``error``."""
    t = time.time()
    rid = job["id"]
    try:
        proj = Project(job["records_dir"], job["work_root"], only=job.get("only"), fixed_work=job.get("fixed_work"))
        e = proj.entry(rid)
        if e.record_type not in ("eeg_only", "seeg_with_scalp"):
            return dict(id=rid, type=e.record_type, skipped="没有头皮导联（仅 sEEG）")
        with ScalpRecord(e.path) as rec:
            s = proj.open_session(rid, rec)
            if not job.get("force") and s.state() == "fresh":
                return dict(id=rid, type=e.record_type, skipped="结果已是最新")
            info = s.run(progress=job.get("progress"), cancelled=job.get("cancelled"))
            return dict(id=rid, type=e.record_type, seconds=round(time.time() - t, 1), masks=info["masks"], causal=info["causal"], pending=s.pending(), hours=round(e.hours, 2))
    except Cancelled:
        return dict(id=rid, cancelled=True)
    except Exception as ex:  # one broken record must not stop the batch
        return dict(id=rid, error=f"{type(ex).__name__}: {ex}", seconds=round(time.time() - t, 1))


def batch_process(project: Project, ids: list[str] | None = None, *, record_type: str | None = None, force: bool = False, jobs: int = 1, progress=None, cancelled=None) -> dict:
    """Process many records of any mix of types. ``ids`` None = every processable record (optionally of one type). Writes ``batch_report.json`` after every record
    (the run can be stopped and repeated: records whose result is fresh are skipped)."""
    pool = [e for e in project.entries(refresh=True) if (ids is None or e.id in ids) and (record_type is None or e.record_type == record_type)]
    report = dict(started=time.strftime("%Y-%m-%dT%H:%M:%S"), records=[], profiles=project.profiles)
    path = project.work_root / "batch_report.json"

    def done(res: dict) -> None:
        report["records"].append(res)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        if progress:
            progress(len(report["records"]) / max(len(pool), 1), res)

    base = dict(records_dir=str(project.records_dir), work_root=str(project.work_root), force=force, **project.job_location())
    if jobs <= 1:
        for e in pool:
            if cancelled and cancelled():
                break
            res = process_one(dict(base, id=e.id, cancelled=cancelled, progress=None))
            if res.get("cancelled"):
                break
            done(res)
    else:
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            futs = {ex.submit(process_one, dict(base, id=e.id)): e.id for e in pool}
            for f in as_completed(futs):
                done(f.result())
                if cancelled and cancelled():
                    for g in futs:
                        g.cancel()
                    break
    report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    report["summary"] = dict(total=len(pool), processed=sum(1 for r in report["records"] if "seconds" in r and "error" not in r), skipped=sum(1 for r in report["records"] if "skipped" in r),
                             failed=sum(1 for r in report["records"] if r.get("error")))
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report
