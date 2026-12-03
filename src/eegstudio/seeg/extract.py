"""Extract the contacts of NK ``.EEG`` files into ``eegstudio_seeg_v1`` records (the sEEG branch), alone or together with the scalp part of the same files.

One streaming pass over the source file (``ingest.extract.stream_copy``) writes every wanted part: the file is interleaved by sample, so the contacts and the
scalp leads cost one read, not two. Same safety as the EEG branch: source only read, ``<id>.partial`` with progress and resume, point-by-point verification,
rename into place after ``done.json``. What is copied: the contacts (file order) and the aux channels the person chose for this branch; the unused inputs
(``D1``..``D64`` ...), the scalp leads and the rest are listed under ``extraction.skipped``. Channel identity is ``seeg:<source index>`` (``shafts.uid``).
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ..ingest.extract import _gain, _sha256_file, finish_scalp, scalp_job, sidecars, stream_copy
from ..ingest.nk import GAIN_RULE_VERSION, NkRecording
from ..ingest.plan import ChannelPlan, IngestPlan, RecordInfo, branch_reason, branches_of_type, effective_type, resolve_channels
from .record import KIND
from .shafts import BRANCH_SEEG, group_shafts, parse_contact, uid
from .stim import parse_stim, stim_summary


def seeg_job(record: RecordInfo, plan: IngestPlan, out_dir: Path) -> tuple[Path, Path, ChannelPlan, list[int]] | None:
    """(final folder, partial folder, channel plan, source columns) of the sEEG branch for a record; None when the folder is complete already."""
    final, part = out_dir / record.id, out_dir / f"{record.id}.partial"
    if (final / "done.json").exists():
        return None
    decision = plan.decision(record.layout)
    if not decision.confirmed:
        raise PermissionError(f"layout {record.layout} of {record.id} has not been confirmed by a person")
    cp = resolve_channels(record, decision)
    t = effective_type(record, decision)
    if "seeg" not in branches_of_type(t):  # (at least 8 contacts by the confirmed classification: the same rule as the import page)
        raise ValueError(f"{record.id} is {t} by the confirmed classification: nothing for the sEEG branch ({branch_reason(t)})")
    return final, part, cp, [c.index for c in cp.extract_seeg]


def finish_seeg(record: RecordInfo, plan: IngestPlan, cp: ChannelPlan, src: Path, st, part: Path, final: Path, rec: NkRecording, verify: bool) -> Path:
    decision = plan.decision(record.layout)
    sig_path, prog_path = part / "signal.npy", part / "progress.json"
    channels = []
    for c in cp.extract_seeg:
        p = parse_contact(c.name) if c.kind == "seeg" else None
        channels.append(dict(uid=uid(BRANCH_SEEG, c.index), name=c.name, original=c.original, kind=c.kind, source_index=c.index, uv_per_count=_gain(rec, c.index),
                             shaft=p[0] if p else "", contact=p[1] if p else None))
    shafts = group_shafts([c["name"] for c in channels if c["kind"] == "seeg"])
    log, cmt = sidecars(src)
    stims = parse_stim(log)
    chosen = {c.index for c in cp.extract_seeg}
    skipped = [dict(name=c["name"], kind=c["kind"]) for c in record.channels if c["index"] not in chosen]
    meta = dict(schema=1, kind=KIND, branch=BRANCH_SEEG, gain_rule=GAIN_RULE_VERSION, gain_word=rec.header.gain_word, id=record.id, fs=record.fs, samples=record.samples,
                start_local=record.start_local, model=record.model, patient_key=record.patient_key, record_type=effective_type(record, decision), channels=channels,
                shafts=[s.to_json() for s in shafts], stim=stim_summary(stims),
                source=dict(name=src.name, root_id=hashlib.sha1(str(plan.root).encode("utf-8")).hexdigest()[:10], size=st.st_size, mtime_ns=st.st_mtime_ns,
                            layout=record.layout, source_channels=len(record.channels)),  # (no folder path: it may contain a patient's name)
                decision=dict(overrides=decision.overrides, include_aux_seeg=decision.include_aux_seeg, confirmed_by=decision.confirmed_by, confirmed_at=decision.confirmed_at),
                extraction=dict(verified=bool(verify), created=datetime.now(timezone.utc).isoformat(timespec="seconds"), signal_sha256=_sha256_file(sig_path),
                                skipped=[s["name"] for s in skipped], skipped_by_kind={k: sum(1 for s in skipped if s["kind"] == k) for k in sorted({s["kind"] for s in skipped})}))
    (part / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "doctor_events.json").write_text(json.dumps(dict(log=log, cmt=cmt), ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "stim.json").write_text(json.dumps([s.to_json() for s in stims], ensure_ascii=False, indent=1), encoding="utf-8")
    prog_path.unlink(missing_ok=True)
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    os.replace(part, final)
    return final


def extract_branches(record: RecordInfo, plan: IngestPlan, out_eeg: str | Path | None, out_seeg: str | Path | None, *, chunk_samples: int = 1 << 18, verify: bool = True,
                     progress=None, cancelled=lambda: False) -> dict[str, Path]:
    """Extract the wanted branches of one record in one pass. ``out_eeg`` / ``out_seeg``: the folder of that branch's records, or None to skip the branch.
    Returns {branch: finished folder} (a branch that was complete already is returned untouched, and is not read again)."""
    result: dict[str, Path] = {}
    jobs = []  # (branch, final, part, cp, cols)
    if out_eeg is not None:
        j = scalp_job(record, plan, Path(out_eeg))
        if j is None:
            result["eeg"] = Path(out_eeg) / record.id
        else:
            jobs.append(("eeg", *j))
    if out_seeg is not None:
        j = seeg_job(record, plan, Path(out_seeg))
        if j is None:
            result["seeg"] = Path(out_seeg) / record.id
        else:
            jobs.append(("seeg", *j))
    if not jobs:
        return result
    src = Path(record.path)
    st = src.stat()
    with NkRecording(src) as rec:
        if (rec.fs, rec.samples) != (record.fs, record.samples):
            raise ValueError(f"{record.id}: the file changed since the survey (rate/length differ)")
        stream_copy(rec, record.id, [(cols, part) for _, _, part, _, cols in jobs], chunk_samples=chunk_samples, verify=verify, progress=progress, cancelled=cancelled,
                    identity_extra=dict(size=st.st_size, mtime_ns=st.st_mtime_ns))
        for branch, final, part, cp, _ in jobs:
            result[branch] = (finish_scalp if branch == "eeg" else finish_seeg)(record, plan, cp, src, st, part, final, rec, verify)
    return result


def extract_seeg_record(record: RecordInfo, plan: IngestPlan, out_dir: str | Path, **kw) -> Path:
    """The sEEG branch of one record alone."""
    return extract_branches(record, plan, None, out_dir, **kw)["seeg"]
