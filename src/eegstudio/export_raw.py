"""Export of the **raw stage** (Qt-free): the signal as the import extracted it from the source file, before any processing step. Used by both branches' export
pages and by ``eegstudio export --stage raw`` / ``eegstudio seeg-export --stage raw``.

What "raw" is: the record's ``signal.npy`` (the source file's int16 ADC counts, at the file's own rate) times each row's gain (``uv_per_count``). No filter, no
resampling, the reference as recorded, no channel or contact removed by a decision, no masks. The rows are all the rows the import extracted (EEG: the scalp
channels and the aux channels the person chose; sEEG: the contacts and the chosen aux channels); a row without a known gain is left out and said so.

Per record:

* **EDF+** ``<id>.edf``: the EDF digital values ARE the ADC counts (``io_edf.write_edf_counts``: nothing is re-quantised); each row's physical range is its gain
  times the 16-bit range. Annotations as in the final export: the person's final segments, the doctor's marks (and the model's labels on the EEG branch, the
  stimulations on the sEEG branch).
* **NPZ** ``<id>.npz``: ``signal`` (float32, rows x samples, uV = counts x gain; exact for the NKT gains 0.09765625 / 0.390625), ``uv_per_count``, ``channels``,
  ``fs``, ``start_local``, ``record_id``, ``unit``, ``stage`` (``raw``), ``labels`` (JSON text). Written row by row, so a 4 h record never sits in memory whole.

For all records: ``labels.csv`` and ``export.json`` (``stage: raw``; per record the rows, gains, rate, samples and the extraction's ``signal_sha256``).
No patient information is written.
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from numpy.lib import format as npf

from .io_edf import write_edf_counts

RAW_PREFILTER = "raw: no software filter"
RAW_NOTE = ("stage 'raw': the signal as extracted from the source file (its int16 ADC counts times each row's gain uv_per_count), before any processing step: "
            "no filter, no resampling, the reference as recorded, no channel or contact removed by a decision, no masks. EDF+: the digital values are the ADC counts "
            "themselves (nothing re-quantised). NPZ: signal = counts x uv_per_count as float32. ")
SEIZURE_NOTE = ("seizure_status: 'seizure' = has final segments; 'none' = review complete without final segments; 'unknown' = not reviewed completely "
                "(no label does NOT mean no seizure).")


def raw_rows(rec, channels: list[str] | None = None) -> tuple[list[int], list[str], list[str]]:
    """(the row indices to write, the rows the person left out, the rows without a known gain). ``channels``: only these (any case; None / empty: all)."""
    names = list(rec.names)
    keep = list(range(len(names)))
    left_out: list[str] = []
    if channels:
        want = {c.strip().upper() for c in channels if c.strip()}
        left_out = [n for n in names if n.upper() not in want]
        keep = [i for i in keep if names[i].upper() in want]
    no_gain = [names[i] for i in keep if not rec.channels[i].get("uv_per_count")]
    keep = [i for i in keep if rec.channels[i].get("uv_per_count")]
    return keep, left_out, no_gain


def _counts(rec):
    """The record's int16 counts (memory-mapped; rows x samples)."""
    return np.load(Path(rec.path) / "signal.npy", mmap_mode="r")


def write_npz_streamed(path: Path, counts, rows: list[int], gains: list[float], small: dict) -> int:
    """An uncompressed NPZ like ``np.savez`` whose ``signal`` (float32, len(rows) x samples, counts x gain) is written row by row and block by block. Returns the bytes."""
    n = int(counts.shape[1])
    step = 1 << 22
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for k, v in small.items():
            with z.open(k + ".npy", "w", force_zip64=True) as f:
                npf.write_array(f, np.asanyarray(v), allow_pickle=False)
        with z.open("signal.npy", "w", force_zip64=True) as f:
            npf.write_array_header_2_0(f, dict(descr=npf.dtype_to_descr(np.dtype("<f4")), fortran_order=False, shape=(len(rows), n)))
            for r, g in zip(rows, gains):
                for a in range(0, n, step):
                    f.write((np.asarray(counts[r, a:a + step], np.float32) * np.float32(g)).astype("<f4", copy=False).tobytes())
    return Path(path).stat().st_size


def write_raw_record(rec, rid: str, out_dir: Path, fmt: str, rows: list[int], start: datetime | None, annotations, lab: dict) -> tuple[list[str], int]:
    """Write one record's raw signal (``rows`` of it) as ``<rid>.edf`` or ``<rid>.npz``. Returns (files, bytes)."""
    names = [rec.names[i] for i in rows]
    gains = [float(rec.channels[i]["uv_per_count"]) for i in rows]
    counts = _counts(rec)
    if fmt == "edf":
        from .seeg.export import edf_labels_ok
        edf_labels_ok(names)
        sig = counts if len(rows) == counts.shape[0] else _RowView(counts, rows)
        info = write_edf_counts(out_dir / f"{rid}.edf", sig, gains, names, rec.fs, start or datetime(2000, 1, 1), annotations, prefilter=RAW_PREFILTER)
        return [f"{rid}.edf"], int(info["bytes"])
    size = write_npz_streamed(out_dir / f"{rid}.npz", counts, rows, gains,
                              dict(channels=np.array(names), uv_per_count=np.array(gains, np.float64), fs=np.float64(rec.fs), start_local=np.array(rec.start_local),
                                   record_id=np.array(rid), unit=np.array("uV"), stage=np.array("raw"), labels=np.array(json.dumps(lab, ensure_ascii=False))))
    return [f"{rid}.npz"], size


class _RowView:
    """Some rows of a memory-mapped (rows, samples) array, read only where sliced (``x[:, a:b]``): the EDF writer reads it block by block."""

    def __init__(self, arr, rows: list[int]):
        self.arr, self.rows = arr, list(rows)
        self.shape = (len(self.rows), int(arr.shape[1]))
        self.dtype = arr.dtype

    def __getitem__(self, key):
        _, cols = key
        return np.asarray(self.arr[self.rows, cols])


def record_summary(rec, rid: str, rows: list[int], left_out: list[str], no_gain: list[str], files: list[str], size: int, lab: dict) -> dict:
    ext = rec.meta.get("extraction") or {}
    return dict(id=rid, stage="raw", files=files, bytes=size, fs=float(rec.fs), samples=int(rec.samples), seconds=rec.samples / rec.fs,
                channels=[rec.names[i] for i in rows], uv_per_count=[float(rec.channels[i]["uv_per_count"]) for i in rows], channels_left_out=left_out,
                channels_without_gain=no_gain, start_local=rec.start_local, signal_sha256=ext.get("signal_sha256"), gain_rule=rec.meta.get("gain_rule"),
                seizure_status=lab["seizure_status"], review_complete=lab["review_complete"], final_segments=len(lab["finals"]), unfinished_segments=lab["unfinished"])


def _start(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _skip_reason(rows: list[int], no_gain: list[str]) -> str:
    return "这条记录的通道都没有已知增益，无法换算成 µV" if no_gain else "选的通道一个也不在这条记录里"


def export_raw_eeg(project, ids: list[str], out_dir: str | Path, fmt: str = "edf", *, doctor: bool = True, model: bool = True, operator: str = "", progress=None,
                   cancelled=None, make_store=None, channels: list[str] | None = None) -> dict:
    """The EEG branch's records at the raw stage (no result needed). Same files as ``export.export_records`` minus the masks; ``export.json`` says ``stage: raw``."""
    from .export import FORMATS, ExportCancelled, _annotations, label_rows, record_labels, write_labels_csv
    from .ingest.scalp_record import ScalpRecord
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    if make_store is None:
        from .ui.app import make_store  # (Qt-free)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_csv, done, skipped = [], [], []
    for k, rid in enumerate(ids):
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(k / max(len(ids), 1), f"{rid}（{k + 1}/{len(ids)}）")
        e = project.entry(rid)
        rec = ScalpRecord(e.path)
        rows, left_out, no_gain = raw_rows(rec, channels)
        if not rows:
            skipped.append(dict(id=rid, reason=_skip_reason(rows, no_gain)))
            continue
        start = _start(e.start_local)
        store = make_store(rec, project.work_dir(rid) / "labels")
        lab = record_labels(rec, store, project.work_dir(rid) / "detections", doctor, model, branch="eeg")
        files, size = write_raw_record(rec, rid, out_dir, fmt, rows, start, _annotations(lab), lab)
        rows_csv += label_rows(rid, start, lab)
        done.append(dict(record_summary(rec, rid, rows, left_out, no_gain, files, size, lab), record_type=e.record_type))
    write_labels_csv(out_dir / "labels.csv", rows_csv)
    return _finish(out_dir, dict(format="eegstudio_export_v1", branch="eeg", stage="raw", file_format=fmt, operator=operator, records=done, skipped=skipped,
                                 contents=dict(doctor=doctor, model=model, masks=False, channels=[c for c in (channels or []) if c.strip()] or "all")), progress)


def export_raw_seeg(entries, out_dir: str | Path, fmt: str = "edf", *, doctor: bool = True, stim: bool = True, operator: str = "", progress=None, cancelled=None,
                    make_store=None, channels: list[str] | None = None) -> dict:
    """The sEEG branch's records (``entries``: (record, session)) at the raw stage (no result needed): every contact and chosen aux row as extracted, also the
    contacts that a step later removes. Stimulation marks as annotations and ``<id>_stim.tsv``; no masks."""
    from .export import FORMATS, ExportCancelled, _annotations, record_labels
    from .seeg.export import _stim_annotations, _write_labels, label_rows, write_stim_tsv
    from .seeg.labels import make_store as make_seeg_store
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    make_store = make_store or make_seeg_store
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_csv, done, skipped = [], [], []
    for k, (rec, ses) in enumerate(entries):
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(k / max(len(entries), 1), f"{rec.id}（{k + 1}/{len(entries)}）")
        rows, left_out, no_gain = raw_rows(rec, channels)
        if not rows:
            skipped.append(dict(id=rec.id, reason=_skip_reason(rows, no_gain)))
            continue
        start = _start(rec.start_local)
        store = make_store(rec, ses.labels_dir)
        lab = record_labels(rec, store, ses.dir / "detections", doctor, False, branch="seeg")
        ann = _annotations(lab) + (_stim_annotations(rec) if stim else [])
        files, size = write_raw_record(rec, rec.id, out_dir, fmt, rows, start, ann, lab)
        if stim:
            files.append(write_stim_tsv(out_dir, rec))
        rows_csv += label_rows(rec, start, lab, stim)
        done.append(dict(record_summary(rec, rec.id, rows, left_out, no_gain, files, size, lab), modality="seeg"))
    _write_labels(out_dir / "labels.csv", rows_csv)
    return _finish(out_dir, dict(format="eegstudio_export_v1", branch="seeg", stage="raw", file_format=fmt, operator=operator, records=done, skipped=skipped,
                                 contents=dict(doctor=doctor, masks=False, stim=stim, channels=[c for c in (channels or []) if c.strip()] or "all")), progress)


def _finish(out_dir: Path, summary: dict, progress) -> dict:
    summary = dict(summary, created=datetime.now(timezone.utc).isoformat(timespec="seconds"), note=RAW_NOTE + SEIZURE_NOTE)
    (out_dir / "export.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if progress:
        progress(1.0, "完成")
    return summary
