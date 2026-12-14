"""Export the final signal of every record and its labels (Qt-free; used by the export page and ``eegstudio export``).

Per record, one file:
* **EDF+** (``<id>.edf``): the final (processed) signal in uV, 16 bit with each channel's own range; the labels are EDF+ annotations: the person's final
  seizure segments (``SEIZURE`` with onset and duration; "model auto" ones say so), optionally the doctor's seizure starts / ends and the model's labels. The
  quality masks go next to it as ``<id>_masks.tsv`` (EDF has no per-channel bad segments).
* **NPZ** (``<id>.npz``): ``signal`` (float32, channels x samples, uV), ``channels``, ``fs``, ``start_local``, ``record_id``, ``labels`` (JSON text), and the
  masks as arrays (``mask_channel``, ``mask_start``, ``mask_end``, ``mask_status``, ``mask_reason``).
For all records together: ``labels.csv`` (one row per label, clock times and seconds in the record) and ``export.json`` (what was exported, the parameters,
the review state of every record: **no label does not mean no seizure** -- only a record marked "review complete" without final segments is "none").
No patient information is written (the files carry the record id only).
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from .ingest.scalp_record import ScalpRecord
from .io_edf import write_edf
from .labels.modality import norm as norm_modality
from .pipeline.engine.signal import output_rate
from .pipeline.montage import output_names, pair_masks

FORMATS = ("edf", "npz")
STATUS_CODES = {"invalid": 1, "unknown": 2, "suspect": 4, "reconstructed": 8}


class ExportCancelled(Exception):
    pass


def _prefilter(cfg: dict) -> str:
    p = cfg.get("processing", {})
    parts = []
    if p.get("highpass_enabled", True):
        parts.append(f"HP:{p.get('highpass_hz', '')}Hz")
    if p.get("lowpass_enabled", True):
        parts.append(f"LP:{p.get('lowpass_pass_hz', '')}Hz")
    if p.get("notch_enabled", True):
        parts.append("N:mains" + ("+harmonics" if p.get("notch_harmonics") else ""))
    if p.get("reference") == "bipolar":
        parts.append("REF:bipolar")  # (channel labels are the pairs)
    return " ".join(parts)


def model_labels(store, cache_dir: Path) -> list[dict]:
    """The models' labels of a record as the labelling page shows them (the last scan of EVERY model, each at its own threshold); [] when there was no scan.
    A pointer written before there were several models names one scan (``folder``, ``threshold``, ``min_channels``)."""
    p = Path(cache_dir) / "last_scan.json"
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        from .detectors import registry
        from .detectors.scan import load_cached
        d = json.loads(p.read_text(encoding="utf-8"))
        folders = list((d.get("scans") or {}).values()) or ([d["folder"]] if d.get("folder") else [])
        for folder in folders:
            scan = load_cached(folder)
            if scan is None:
                continue
            name = scan.meta["detector"]
            det = registry.make_detector(name)
            thr0, ch0 = registry.defaults(name)
            mine = (d.get("params") or {}).get(name) or (d if not d.get("scans") else {})
            thr = float(mine.get("threshold", thr0))
            events = scan.events(det, thr, int(mine.get("min_channels", ch0)))
            out += [dict(start=e.start, end=e.end, score=e.score, detector=name, threshold=thr, channels=list(e.channels)) for e in events]
        return sorted(out, key=lambda m: m["start"])
    except Exception:  # a damaged scan cache must not stop the export
        return sorted(out, key=lambda m: m["start"])


def record_labels(record, store, cache_dir: Path, doctor: bool = True, model: bool = True, branch: str = "") -> dict:
    """Everything about one record's labels, in seconds from its start: the final segments (the person's, or model auto), the doctor's seizure starts / ends,
    the model's labels, and the review state."""
    finals = []
    for f in store.finals(branch):  # (``branch``: the events that are about this branch or about both; the label set is the recording's)
        finals.append(dict(start=f["start"], end=f["end"], kind=f["kind"], source=f["decision_source"], by=f.get("by", ""), at=f.get("at", ""), note=f.get("note", ""),
                           modality=f.get("modality", ""), contacts=list(f.get("contacts") or [])))
    out = dict(finals=finals, review_complete=store.review_complete, seizure_status=store.seizure_status(), unfinished=len(store.unfinished()))
    if doctor:
        cols = {c["id"]: c for c in store.categories()}
        out["doctor"] = [dict(time=d.time, role=store.role_of(d, cols), text=d.text) for d in store.doctor_lines() if store.role_of(d, cols) in ("start", "end")]
    if model:
        out["model"] = model_labels(store, cache_dir)
    return out


def _annotations(lab: dict) -> list[tuple[float, float | None, str]]:
    out = []
    for f in lab["finals"]:
        tag = "SEIZURE" + (" (model auto)" if f["source"] == "model_auto" else "")
        if f["start"] is not None and f["end"] is not None:
            out.append((f["start"], f["end"] - f["start"], tag))
        elif f["start"] is not None:
            out.append((f["start"], None, tag + " start (no end)"))
        else:
            out.append((f["end"], None, tag + " end (no start)"))
    for d in lab.get("doctor", []):
        out.append((d["time"], None, f"doctor {'onset' if d['role'] == 'start' else 'end'}: {d['text']}"))
    for m in lab.get("model", []):
        out.append((m["start"], max(m["end"] - m["start"], 0.0), f"model {m['detector']} {m['score']:.2f}"))
    return out


def _clock(start: datetime | None, t: float | None) -> str:
    if t is None:
        return ""
    if start is None:
        return f"{t:.3f}"
    return (start + timedelta(seconds=t)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def label_rows(rid: str, start: datetime | None, lab: dict) -> list[dict]:
    """The rows of ``labels.csv`` for one record: its final segments, the doctor's starts / ends and the model's labels."""
    rows = []
    for f in lab["finals"]:
        rows.append(dict(record=rid, source="final" if f["source"] == "human" else "final_model_auto", kind=f["kind"], start_clock=_clock(start, f["start"]), end_clock=_clock(start, f["end"]),
                         start_s=f["start"], end_s=f["end"], text=f["note"], score="", modality=norm_modality(f.get("modality")), contacts=" ".join(f.get("contacts") or [])))
    for d in lab.get("doctor", []):
        rows.append(dict(record=rid, source="doctor", kind=d["role"], start_clock=_clock(start, d["time"]), end_clock="", start_s=d["time"], end_s="", text=d["text"], score=""))
    for m in lab.get("model", []):
        rows.append(dict(record=rid, source="model", kind="span", start_clock=_clock(start, m["start"]), end_clock=_clock(start, m["end"]), start_s=m["start"], end_s=m["end"],
                         text=m["detector"], score=f"{m['score']:.3f}"))
    return rows


LABEL_COLUMNS = ["record", "source", "kind", "start_clock", "end_clock", "start_s", "end_s", "text", "score", "modality", "contacts"]


def write_labels_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, LABEL_COLUMNS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["record"], r["start_s"] if r["start_s"] is not None else -1)):
            w.writerow({k: ("" if r.get(k) is None else r.get(k, "")) for k in LABEL_COLUMNS})


def export_records(project, ids: list[str], out_dir: str | Path, fmt: str = "edf", *, doctor: bool = True, model: bool = True, masks: bool = True, operator: str = "",
                   progress=None, cancelled=None, make_store=None, channels: list[str] | None = None, stage: str = "final") -> dict:
    """Export the given records (those that have a result) into ``out_dir``. ``stage``: ``final`` (the processed result, below) or ``raw`` (the signal as the import
    extracted it, no result needed: ``export_raw.export_raw_eeg``; ``masks`` does not apply). ``make_store(record, folder)``: the label store of a record (the application's).
    ``channels``: write only these rows of the final signal (names of the rows: electrodes, or the pairs of a bipolar run; any case; None or empty: all of them); a record that
    has none of them is skipped with the reason, the rows left out are said in ``export.json``. Returns the summary written as ``export.json``."""
    if stage == "raw":
        from .export_raw import export_raw_eeg
        return export_raw_eeg(project, ids, out_dir, fmt, doctor=doctor, model=model, operator=operator, progress=progress, cancelled=cancelled,
                              make_store=make_store, channels=channels)
    if stage != "final":
        raise ValueError("stage must be 'final' or 'raw'")
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    if make_store is None:
        from .ui.app import make_store  # (Qt-free)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, done, skipped = [], [], []
    for k, rid in enumerate(ids):
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(k / max(len(ids), 1), f"{rid}（{k + 1}/{len(ids)}）")
        e = project.entry(rid)
        rec = ScalpRecord(e.path)
        session = project.open_session(rid, rec)
        if not session.has_result():
            skipped.append(dict(id=rid, reason="还没有处理结果"))
            continue
        res = session.result_dir
        fitted = json.loads((res / "fitted.json").read_text(encoding="utf-8"))
        quality = json.loads((res / "quality.json").read_text(encoding="utf-8")) if (res / "quality.json").exists() else dict(masks=[], flags=[])
        names = list(fitted.get("output_names") or output_names(fitted["config"], fitted["names"]))  # the rows of the signal: the electrodes, or the pairs of a bipolar run
        paired = names != list(fitted["names"])
        sig = np.load(res / "processed.npy", mmap_mode="r")
        if sig.shape[0] != len(names):
            skipped.append(dict(id=rid, reason=f"结果的通道数（{sig.shape[0]}）与记录的通道表（{len(names)}）不一致：请重新处理"))
            continue
        all_masks = quality.get("masks", []) + quality.get("flags", [])
        if paired:  # the masks are the electrodes': a pair is masked wherever either electrode is
            all_masks = pair_masks(all_masks, names)
        in_result = list(names)
        if channels:  # only the rows the person chose (the file, its masks and the list of channels in export.json follow)
            want = {c.strip().upper() for c in channels if c.strip()}
            keep = [i for i, n in enumerate(names) if n.upper() in want]
            if not keep:
                skipped.append(dict(id=rid, reason="选的通道一个也不在这条记录的结果里（结果有：" + "、".join(names) + "）"))
                continue
            if len(keep) != len(names):
                sig = np.asarray(sig[keep])
                names = [names[i] for i in keep]
                all_masks = [m for m in all_masks if m.get("channel") in names]
        report_file = res / "report.json"
        derivation = (json.loads(report_file.read_text(encoding="utf-8")) if report_file.exists() else {}).get("reference_derivation")
        out_fs = float(output_rate(fitted["config"]["processing"], fitted["fs"]))
        try:
            start = datetime.fromisoformat(e.start_local) if e.start_local else None
        except ValueError:
            start = None
        store = make_store(rec, project.work_dir(rid) / "labels")
        lab = record_labels(rec, store, project.work_dir(rid) / "detections", doctor, model, branch="eeg")
        state = session.state()
        if fmt == "edf":
            info = write_edf(out_dir / f"{rid}.edf", sig, names, out_fs, start or datetime(2000, 1, 1), _annotations(lab), prefilter=_prefilter(fitted["config"]))
            if masks:
                with open(out_dir / f"{rid}_masks.tsv", "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f, delimiter="\t")
                    w.writerow(["channel", "onset_s", "duration_s", "status", "reason"])
                    for m in all_masks:
                        w.writerow([m["channel"], f"{m['start']:.3f}", f"{m['end'] - m['start']:.3f}", m.get("status", ""), m.get("reason", "")])
            files = [f"{rid}.edf"] + ([f"{rid}_masks.tsv"] if masks else [])
            size = info["bytes"]
            resolution = [round((hi - lo) / 65535, 6) for lo, hi in zip(info["physical_min"], info["physical_max"])]  # uV per step of the 16-bit samples
        else:
            ms = all_masks if masks else []
            idx = {n: i for i, n in enumerate(names)}
            np.savez(out_dir / f"{rid}.npz", signal=np.asarray(sig, np.float32), channels=np.array(names), fs=np.float64(out_fs), start_local=np.array(e.start_local),
                     record_id=np.array(rid), unit=np.array("uV"), labels=np.array(json.dumps(lab, ensure_ascii=False)),
                     mask_channel=np.array([idx.get(m["channel"], -1) for m in ms], np.int16), mask_start=np.array([m["start"] for m in ms], np.float64),
                     mask_end=np.array([m["end"] for m in ms], np.float64), mask_status=np.array([STATUS_CODES.get(m.get("status", ""), 0) for m in ms], np.uint8),
                     mask_reason=np.array([m.get("reason", "") for m in ms]))
            files = [f"{rid}.npz"]
            size = (out_dir / f"{rid}.npz").stat().st_size
            resolution = None  # (float32: as processed)
        rows += label_rows(rid, start, lab)
        drop = (json.loads(report_file.read_text(encoding="utf-8")) if report_file.exists() else {}).get("dropped")
        done.append(dict(id=rid, files=files, bytes=size, fs=out_fs, channels=names, channels_left_out=[n for n in in_result if n not in names],
                         channels_dropped=dict(drop) if drop else None, resolution_uv=resolution, start_local=e.start_local, seconds=sig.shape[1] / out_fs, result=res.name,
                         result_state=state, seizure_status=lab["seizure_status"], review_complete=lab["review_complete"], final_segments=len(lab["finals"]),
                         unfinished_segments=lab["unfinished"], parameters=fitted["config"], reference=fitted["config"]["processing"].get("reference", "preserve"),
                         reference_derivation=derivation))
    write_labels_csv(out_dir / "labels.csv", rows)
    summary = dict(format="eegstudio_export_v1", branch="eeg", stage="final", file_format=fmt, created=datetime.now(timezone.utc).isoformat(timespec="seconds"), operator=operator, records=done,
                   skipped=skipped, contents=dict(doctor=doctor, model=model, masks=masks, channels=[c for c in (channels or []) if c.strip()] or "all"),
                   note="seizure_status: 'seizure' = has final segments; 'none' = review complete without final segments; 'unknown' = not reviewed completely "
                        "(no label does NOT mean no seizure). Final segments come only from a person (or an explicitly enabled model auto decision, marked so).")
    (out_dir / "export.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if progress:
        progress(1.0, "完成")
    return summary
