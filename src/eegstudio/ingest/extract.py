"""Extract scalp channels from NK ``.EEG`` files into ``eegstudio_scalp_v1`` records.

* Source files are only read. sEEG channels are NOT copied: ``seeg_registry.json`` keeps the source path and contact table.
* Writing goes to ``<id>.partial/`` with a progress file; an interrupted run resumes where it stopped; the folder is renamed
  to ``<id>/`` only after the optional point-by-point verification passed and ``done.json`` was written.
* Layouts must be confirmed first (see ``plan.py``); ``seeg_only`` records are registered, never extracted.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .nk import GAIN_RULE_VERSION, NkRecording
from .nk_meta import read_cmt, read_log
from .plan import ChannelPlan, IngestPlan, RecordInfo, resolve_channels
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


def extract_record(record: RecordInfo, plan: IngestPlan, out_dir: str | Path, *, chunk_samples: int = 1 << 20, verify: bool = True,
                   progress=None, cancelled=lambda: False) -> Path:
    """Returns the path of the finished record folder (already existing, complete records are returned untouched)."""
    out_dir = Path(out_dir)
    final, part = out_dir / record.id, out_dir / f"{record.id}.partial"
    if (final / "done.json").exists():
        return final
    if record.record_type == "seeg_only":
        raise ValueError(f"{record.id} is seeg_only: nothing to extract (register it for the sEEG pipeline)")
    decision = plan.decision(record.layout)
    if not decision.confirmed:
        raise PermissionError(f"layout {record.layout} of {record.id} has not been confirmed by a person")
    cp: ChannelPlan = resolve_channels(record, decision)
    if not cp.scalp:
        raise ValueError(f"{record.id}: no scalp channels after the confirmed decision")
    cols = [c.index for c in cp.extract]
    src = Path(record.path)
    st = src.stat()
    part.mkdir(parents=True, exist_ok=True)
    sig_path, prog_path = part / "signal.npy", part / "progress.json"
    with NkRecording(src) as rec:
        if (rec.fs, rec.samples) != (record.fs, record.samples):
            raise ValueError(f"{record.id}: the file changed since the survey (rate/length differ)")
        identity = dict(size=st.st_size, mtime_ns=st.st_mtime_ns, cols=cols, samples=rec.samples)
        done_to = 0
        if sig_path.exists() and prog_path.exists():
            prev = json.loads(prog_path.read_text(encoding="utf-8"))
            if prev.get("identity") == identity:
                done_to = int(prev["next_sample"])
        if done_to == 0:
            mm = np.lib.format.open_memmap(sig_path, mode="w+", dtype=np.int16, shape=(len(cols), rec.samples))
        else:
            mm = np.lib.format.open_memmap(sig_path, mode="r+")
        try:
            for a in range(done_to, rec.samples, chunk_samples):
                if cancelled():
                    raise Cancelled(record.id)
                b = min(rec.samples, a + chunk_samples)
                mm[:, a:b] = rec.read_adc(a, b, cols)
                mm.flush()
                prog_path.write_text(json.dumps(dict(identity=identity, next_sample=b)), encoding="utf-8")
                if progress:
                    progress(b / rec.samples * (0.5 if verify else 1.0), record.id)
            if verify:
                for a in range(0, rec.samples, chunk_samples):
                    if cancelled():
                        raise Cancelled(record.id)
                    b = min(rec.samples, a + chunk_samples)
                    if not np.array_equal(mm[:, a:b], rec.read_adc(a, b, cols)):
                        raise ValueError(f"{record.id}: verification failed between samples {a} and {b}")
                    if progress:
                        progress(0.5 + b / rec.samples * 0.5, record.id)
        finally:
            del mm
        gains = {c.index: _gain(rec, c.index) for c in cp.extract + cp.seeg}
        gain_word = rec.header.gain_word
        seeg_rows = [dict(source_index=c.index, name=c.name, original=c.original, uv_per_count=gains[c.index]) for c in cp.seeg]
        channels = [dict(name=c.name, original=c.original, kind=c.kind, source_index=c.index, uv_per_count=gains[c.index]) for c in cp.extract]
    log = read_log(src.with_suffix(".LOG")) if src.with_suffix(".LOG").exists() else []
    cmt = read_cmt(src.with_suffix(".CMT")) if src.with_suffix(".CMT").exists() else None
    meta = dict(schema=1, gain_rule=GAIN_RULE_VERSION, gain_word=gain_word, kind=KIND, id=record.id, fs=record.fs, samples=record.samples, start_local=record.start_local, model=record.model,
                patient_key=record.patient_key, record_type=record.record_type, channels=channels,
                source=dict(name=src.name, root_id=hashlib.sha1(str(plan.root).encode("utf-8")).hexdigest()[:10], size=st.st_size, mtime_ns=st.st_mtime_ns,
                            layout=record.layout, source_channels=len(record.channels)),  # (no folder path: it may contain a patient's name; the import plan keeps the mapping locally)
                decision=dict(overrides=decision.overrides, include_aux=decision.include_aux, confirmed_by=decision.confirmed_by,
                              confirmed_at=decision.confirmed_at),
                extraction=dict(verified=bool(verify), created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                signal_sha256=_sha256_file(sig_path), skipped=[c.name for c in cp.skipped]))
    (part / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "seeg_registry.json").write_text(json.dumps(dict(source=src.name, fs=record.fs, samples=record.samples, contacts=seeg_rows,
                                                             note="sEEG signals are not copied; read them from the source file (the import plan maps the file name to its location)"),
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "doctor_events.json").write_text(json.dumps(dict(log=log, cmt=cmt), ensure_ascii=False, indent=1), encoding="utf-8")
    prog_path.unlink(missing_ok=True)
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    os.replace(part, final)
    return final


def extract_batch(plan: IngestPlan, out_dir: str | Path, *, only: list[str] | None = None, chunk_samples: int = 1 << 20,
                  verify: bool = True, progress=None, cancelled=lambda: False) -> dict:
    """Extract every eligible record. Returns {id: 'done'|'skipped: ...'|'failed: ...'|'cancelled'} and writes ingest_manifest.json."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, str] = {}
    chosen = [r for r in plan.records if only is None or r.id in only]
    for i, r in enumerate(chosen):
        if r.record_type == "seeg_only":
            results[r.id] = "skipped: seeg_only (registered only)"
            continue
        if not plan.decision(r.layout).confirmed:
            results[r.id] = "skipped: layout not confirmed"
            continue
        try:
            extract_record(r, plan, out_dir, chunk_samples=chunk_samples, verify=verify,
                           progress=(lambda f, name, i=i: progress((i + f) / len(chosen), name)) if progress else None, cancelled=cancelled)
            results[r.id] = "done"
        except Cancelled:
            results[r.id] = "cancelled"
            break
        except Exception as e:  # keep going: one bad file must not stop a batch of hundreds
            results[r.id] = f"failed: {type(e).__name__}: {e}"
    # no source path here: the records folder is what gets shared, and NKT folder names are often patient names (the plan in the work folder keeps them)
    (out_dir / "ingest_manifest.json").write_text(json.dumps(dict(results=results, summary=plan.summary()), ensure_ascii=False, indent=1), encoding="utf-8")
    return results
