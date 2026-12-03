"""Extract channels from NK ``.EEG`` files into records: ``eegstudio_scalp_v1`` (EEG branch) and ``eegstudio_seeg_v1`` (sEEG branch, ``seeg/extract.py``).

* Source files are only read. The EEG branch copies the scalp leads (and chosen aux channels); contacts are only registered in ``seeg_registry.json``.
  The sEEG branch copies the contacts. A layout may be given to both branches: the source file is then read **once** for both (``stream_copy``).
* Writing goes to ``<id>.partial/`` with a progress file; an interrupted run resumes where it stopped; the folder is renamed
  to ``<id>/`` only after the optional point-by-point verification passed and ``done.json`` was written.
* Layouts must be confirmed first (see ``plan.py``); a ``seeg_only`` record has no EEG branch.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .nk import GAIN_RULE_VERSION, NkRecording
from .nk_meta import read_cmt, read_log
from .plan import ChannelPlan, IngestPlan, RecordInfo, branch_reason, branches_of_type, effective_branches, effective_type, resolve_channels
from .scalp_record import KIND


class Cancelled(Exception):
    pass


def _sha256_file(path: Path, block: int = 1 << 24) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def _gain(rec: NkRecording, column: int):
    """uV per count from the header rule (``NkHeader.uv_per_count``); None when there is no verified rule for the channel."""
    return rec.header.uv_per_count(column)


def stream_copy(rec: NkRecording, record_id: str, sinks: list[tuple[list[int], Path]], *, chunk_samples: int, verify: bool, progress=None, cancelled=lambda: False,
                identity_extra: dict | None = None) -> None:
    """One streaming pass over the source file that fills ``<part>/signal.npy`` (int16, rows x samples) of every sink; ``sinks``: (source columns, partial folder).

    The file is read once for all sinks (the data area is interleaved by sample, so reading a few columns costs as much as reading all of them); a verification
    pass (optional) reads it once more and compares. Resumable: the progress of each sink is written after every chunk; a run resumes from the point every sink
    reached when the source and the columns are the same. The partial folders are created here."""
    union = sorted({c for cols, _ in sinks for c in cols})
    at = {c: i for i, c in enumerate(union)}
    rows = [[at[c] for c in cols] for cols, _ in sinks]
    identities, starts = [], []
    for cols, part in sinks:
        part.mkdir(parents=True, exist_ok=True)
        identity = dict(identity_extra or {}, cols=list(cols), samples=rec.samples)
        identities.append(identity)
        sig_path, prog_path = part / "signal.npy", part / "progress.json"
        done_to = 0
        if sig_path.exists() and prog_path.exists():
            prev = json.loads(prog_path.read_text(encoding="utf-8"))
            if prev.get("identity") == identity:
                done_to = int(prev["next_sample"])
        starts.append(done_to)
    done_to = min(starts) if all(starts) else 0
    mms = []
    for cols, part in sinks:
        if done_to == 0:
            mms.append(np.lib.format.open_memmap(part / "signal.npy", mode="w+", dtype=np.int16, shape=(len(cols), rec.samples)))
        else:
            mms.append(np.lib.format.open_memmap(part / "signal.npy", mode="r+"))
    try:
        for a in range(done_to, rec.samples, chunk_samples):
            if cancelled():
                raise Cancelled(record_id)
            b = min(rec.samples, a + chunk_samples)
            block = rec.read_adc(a, b, union)
            for mm, r in zip(mms, rows):
                mm[:, a:b] = block[r]
                mm.flush()
            for (_, part), identity in zip(sinks, identities):
                (part / "progress.json").write_text(json.dumps(dict(identity=identity, next_sample=b)), encoding="utf-8")
            if progress:
                progress(b / rec.samples * (0.5 if verify else 1.0), record_id)
        if verify:
            for a in range(0, rec.samples, chunk_samples):
                if cancelled():
                    raise Cancelled(record_id)
                b = min(rec.samples, a + chunk_samples)
                block = rec.read_adc(a, b, union)
                for mm, r in zip(mms, rows):
                    if not np.array_equal(mm[:, a:b], block[r]):
                        raise ValueError(f"{record_id}: verification failed between samples {a} and {b}")
                if progress:
                    progress(0.5 + b / rec.samples * 0.5, record_id)
    finally:
        del mms


def sidecars(src: Path) -> tuple[list, dict | None]:
    """The record's doctor marks: (LOG events, CMT comments or None)."""
    log = read_log(src.with_suffix(".LOG")) if src.with_suffix(".LOG").exists() else []
    cmt = read_cmt(src.with_suffix(".CMT")) if src.with_suffix(".CMT").exists() else None
    return log, cmt


def scalp_job(record: RecordInfo, plan: IngestPlan, out_dir: Path) -> tuple[Path, Path, ChannelPlan, list[int]] | None:
    """(final folder, partial folder, channel plan, source columns) of the EEG branch for a record; None when the folder is complete already.
    Raises for a record that cannot be extracted."""
    final, part = out_dir / record.id, out_dir / f"{record.id}.partial"
    if (final / "done.json").exists():
        return None
    decision = plan.decision(record.layout)
    if not decision.confirmed:
        raise PermissionError(f"layout {record.layout} of {record.id} has not been confirmed by a person")
    cp: ChannelPlan = resolve_channels(record, decision)
    t = effective_type(record, decision)
    if "eeg" not in branches_of_type(t):  # (by the confirmed classification, not the automatic one)
        raise ValueError(f"{record.id} is {t} by the confirmed classification: nothing for the EEG branch ({branch_reason(t)})")
    return final, part, cp, [c.index for c in cp.extract]


def finish_scalp(record: RecordInfo, plan: IngestPlan, cp: ChannelPlan, src: Path, st, part: Path, final: Path, rec: NkRecording, verify: bool) -> Path:
    """Write meta, registry and doctor events of a scalp record whose signal is complete in ``part``, then rename it into place."""
    decision = plan.decision(record.layout)
    sig_path, prog_path = part / "signal.npy", part / "progress.json"
    gains = {c.index: _gain(rec, c.index) for c in cp.extract + cp.seeg}
    gain_word = rec.header.gain_word
    seeg_rows = [dict(source_index=c.index, name=c.name, original=c.original, uv_per_count=gains[c.index]) for c in cp.seeg]
    channels = [dict(name=c.name, original=c.original, kind=c.kind, source_index=c.index, uv_per_count=gains[c.index]) for c in cp.extract]
    log, cmt = sidecars(src)
    meta = dict(schema=1, gain_rule=GAIN_RULE_VERSION, gain_word=gain_word, kind=KIND, id=record.id, fs=record.fs, samples=record.samples, start_local=record.start_local, model=record.model,
                patient_key=record.patient_key, record_type=effective_type(record, decision), channels=channels,
                source=dict(name=src.name, root_id=hashlib.sha1(str(plan.root).encode("utf-8")).hexdigest()[:10], size=st.st_size, mtime_ns=st.st_mtime_ns,
                            layout=record.layout, source_channels=len(record.channels)),  # (no folder path: it may contain a patient's name; the import plan keeps the mapping locally)
                decision=dict(overrides=decision.overrides, include_aux=decision.include_aux, confirmed_by=decision.confirmed_by,
                              confirmed_at=decision.confirmed_at),
                extraction=dict(verified=bool(verify), created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                signal_sha256=_sha256_file(sig_path), skipped=[c.name for c in cp.skipped]))
    (part / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "seeg_registry.json").write_text(json.dumps(dict(source=src.name, fs=record.fs, samples=record.samples, contacts=seeg_rows,
                                                             note="sEEG signals are not copied here; the sEEG branch extracts them into its own record (seeg/extract.py)"),
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "doctor_events.json").write_text(json.dumps(dict(log=log, cmt=cmt), ensure_ascii=False, indent=1), encoding="utf-8")
    prog_path.unlink(missing_ok=True)
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    os.replace(part, final)
    return final


def extract_record(record: RecordInfo, plan: IngestPlan, out_dir: str | Path, *, chunk_samples: int = 1 << 20, verify: bool = True,
                   progress=None, cancelled=lambda: False) -> Path:
    """Returns the path of the finished record folder (already existing, complete records are returned untouched)."""
    out_dir = Path(out_dir)
    job = scalp_job(record, plan, out_dir)
    if job is None:
        return out_dir / record.id
    final, part, cp, cols = job
    src = Path(record.path)
    st = src.stat()
    with NkRecording(src) as rec:
        if (rec.fs, rec.samples) != (record.fs, record.samples):
            raise ValueError(f"{record.id}: the file changed since the survey (rate/length differ)")
        stream_copy(rec, record.id, [(cols, part)], chunk_samples=chunk_samples, verify=verify, progress=progress, cancelled=cancelled,
                    identity_extra=dict(size=st.st_size, mtime_ns=st.st_mtime_ns))
        return finish_scalp(record, plan, cp, src, st, part, final, rec, verify)


def _overlap(a: Path, b: Path) -> bool:
    """One folder is the other or lies inside it (resolved: a mapped drive letter and its UNC path, ``..`` and links are seen through where the system can)."""
    try:
        a, b = a.resolve(strict=False), b.resolve(strict=False)
    except OSError:
        a, b = a.absolute(), b.absolute()
    ka, kb = str(a).rstrip("\\/").casefold(), str(b).rstrip("\\/").casefold()
    return ka == kb or ka.startswith(kb + os.sep) or kb.startswith(ka + os.sep)


def check_outside_source(source_root: str | Path, *targets: str | Path | None) -> None:
    """The source folder (e.g. the NAS) is only ever read: a folder written to must not be the source folder or lie inside it (nor the other way round). Raises ValueError."""
    src = Path(source_root)
    for t in targets:
        if t is not None and _overlap(src, Path(t)):
            raise ValueError(f"输出文件夹 {t} 和源文件夹 {src} 重叠：源文件夹只读，记录要写到别处（例如本机的工作文件夹）")


def extract_batch(plan: IngestPlan, out_dir: str | Path, *, only: list[str] | None = None, chunk_samples: int = 1 << 20,
                  verify: bool = True, progress=None, cancelled=lambda: False, out_seeg: str | Path | None = None) -> dict:
    """Extract every eligible record. Returns {id: 'done'|'skipped: ...'|'failed: ...'|'cancelled'} and writes ingest_manifest.json.

    The EEG branch writes into ``out_dir`` (result under the record's id). Layouts whose decision lists the ``seeg`` branch are extracted into ``out_seeg``
    (result under ``"<id>:seeg"``); when a record goes to both, the file is read once for both. Without ``out_seeg`` the sEEG branch is skipped (and says so).
    Nothing is written into the source folder: an output folder inside it is refused before anything is written (``check_outside_source``)."""
    from ..seeg.extract import extract_branches  # (the sEEG branch imports this module)
    check_outside_source(plan.root, out_dir, out_seeg)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, str] = {}
    chosen = [r for r in plan.records if only is None or r.id in only]
    for i, r in enumerate(chosen):
        decision = plan.decision(r.layout)
        if not decision.confirmed:
            results[r.id] = "skipped: layout not confirmed"
            continue
        try:  # the chosen branches that the confirmed classification allows (an sEEG-only file never goes to the EEG branch, whatever an old plan says)
            branches = effective_branches(r, decision)
        except ValueError as e:
            results[r.id] = f"failed: ValueError: {e}"
            continue
        if not branches:
            results[r.id] = ("skipped: no branch chosen (not extracted)" if not decision.branches
                             else f"skipped: no branch for this file ({branch_reason(effective_type(r, decision))})")
            continue
        want_eeg, want_seeg = "eeg" in branches, "seeg" in branches
        if want_seeg and out_seeg is None:
            results[f"{r.id}:seeg"] = "skipped: no output folder for the sEEG branch"
            want_seeg = False
        if not want_eeg and not want_seeg:
            continue
        sub = (lambda f, name, i=i: progress((i + f) / len(chosen), name)) if progress else None
        try:
            if want_seeg:
                extract_branches(r, plan, out_dir if want_eeg else None, out_seeg, chunk_samples=min(chunk_samples, 1 << 18), verify=verify, progress=sub, cancelled=cancelled)
                if want_eeg:
                    results[r.id] = "done"
                results[f"{r.id}:seeg"] = "done"
            else:
                extract_record(r, plan, out_dir, chunk_samples=chunk_samples, verify=verify, progress=sub, cancelled=cancelled)
                results[r.id] = "done"
        except Cancelled:
            results[r.id if want_eeg else f"{r.id}:seeg"] = "cancelled"
            break
        except Exception as e:  # keep going: one bad file must not stop a batch of hundreds
            msg = f"failed: {type(e).__name__}: {e}"
            if want_eeg:
                results[r.id] = msg
            if want_seeg:
                results[f"{r.id}:seeg"] = msg
    # no source path here: the records folder is what gets shared, and NKT folder names are often patient names (the plan in the work folder keeps them)
    (out_dir / "ingest_manifest.json").write_text(json.dumps(dict(results=results, summary=plan.summary()), ensure_ascii=False, indent=1), encoding="utf-8")
    return results
