"""Export of the sEEG branch (Qt-free): the processed signals of records with their labels, the stimulation marks and the masks; or both branches together.

Per record, per signal set (``main`` band, ``hfo`` band when it was processed and stored):

* **EDF+** ``<id>.edf`` (main) / ``<id>_hfo.edf``: uV, 16 bit with each row's own range, rows named as in the viewer (``A'1-A'2`` pairs or contacts); annotations are the
  person's final events (``SEIZURE``, with the contacts when they were named), the doctor's marks and the stimulations (``stim A'1-A'2 1.0 mA``). The masks go to
  ``<id>_masks.tsv`` (``mask_items``): every stretch as it was HANDLED (its extent with the reference padding and the merging, the contacts the stimulation's reach
  took in, the stretches an interpolation could only zero), with its reasons and treatment; marks that were not handled (older results: "kept"); the removed contacts
  (whole record, treatment ``removed``). A pair row is masked wherever either contact is, a Laplacian row wherever the contact or one of its two neighbours is; the stimulations
  to ``<id>_stim.tsv``. EDF labels must be unique and at most 16 characters: otherwise the export refuses (no silent renaming).
* **NPZ** ``<id>.npz``: ``main`` (and ``hfo``) float32 arrays, ``channels``, ``fs_main`` (``fs_hfo``), the labels as JSON text, the masks as arrays.
For all records: ``labels.csv`` (one row per label, with the modality column) and ``export.json`` (what was exported, parameters, gains, removed contacts, review state --
**no label does not mean no seizure**). A **combined** export (``export_combined``) puts the EEG branch's export and this one in two sub-folders of one folder and merges
their ``labels.csv`` (modality ``eeg`` / ``seeg``) and ``export.json``. No patient information is written.
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..export import STATUS_CODES, ExportCancelled, _annotations, _clock, record_labels
from ..io_edf import write_edf
from .labels import make_store as make_seeg_store
from ..labels.modality import norm as norm_modality
from .montage import laplacian_neighbours, pair_masks
from .record import SeegRecord
from .session import SeegSession

SETS = ("main", "hfo")
FORMATS = ("edf", "npz")


def edf_labels_ok(names: list[str]) -> None:
    """EDF+ labels: at most 16 characters, unique (any case). Raises with the offenders."""
    long = [n for n in names if len(n) > 16]
    seen: dict[str, str] = {}
    dup = []
    for n in names:
        k = n.upper()
        if k in seen:
            dup.append(n)
        seen[k] = n
    if long or dup:
        raise ValueError("EDF 通道名要唯一（不分大小写）且不超过 16 个字符：" + (f"太长 {long[:5]} " if long else "") + (f"重名 {dup[:5]}" if dup else ""))


def _prefilter(info: dict, which: str) -> str:
    if which == "hfo":
        h = info["hfo"]
        return f"BP:{h['passband'][0]:g}-{h['passband'][1]:g}Hz FIR"
    m = info["main"]
    out = []
    if m["band"][0]:
        out.append(f"HP:{m['band'][0]:g}Hz")
    out.append(f"LP:{m['band'][1]:g}Hz")
    if m.get("notch"):
        out.append(f"N:{m['notch']['hz']:g}Hz")
    return " ".join(out)


def _stim_annotations(record: SeegRecord) -> list[tuple[float, float | None, str]]:
    out = []
    for s in record.stim_events:
        a, b = s.get("start"), s.get("end")
        text = f"stim {s['contacts'][0]}-{s['contacts'][1]} {s['ma']:g} mA"
        if a is not None and b is not None:
            out.append((a, b - a, text))
        elif a is not None:
            out.append((a, None, text + " (no stop)"))
        else:
            out.append((b, None, text + " (no start)"))
    return out


def export_records(entries: list[tuple[SeegRecord, SeegSession]], out_dir: str | Path, fmt: str = "edf", *, signals=("main", "hfo"), doctor: bool = True, masks: bool = True,
                   stim: bool = True, operator: str = "", progress=None, cancelled=None, make_store=None, channels: list[str] | None = None, stage: str = "final") -> dict:
    """``entries``: (record, session). Records without a result are skipped with the reason. ``channels``: only these rows (names as in the result; any case).
    ``stage``: ``final`` (the stored result) or ``raw`` (every extracted row as recorded, no result needed: ``export_raw.export_raw_seeg``; ``signals`` and ``masks`` do
    not apply)."""
    if stage == "raw":
        from ..export_raw import export_raw_seeg
        return export_raw_seeg(entries, out_dir, fmt, doctor=doctor, stim=stim, operator=operator, progress=progress, cancelled=cancelled, make_store=make_store,
                               channels=channels)
    if stage != "final":
        raise ValueError("stage must be 'final' or 'raw'")
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {FORMATS}")
    bad = [s for s in signals if s not in SETS]
    if bad:
        raise ValueError(f"signal sets are {SETS}, not {bad}")
    make_store = make_store or make_seeg_store
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, done, skipped = [], [], []
    for k, (rec, ses) in enumerate(entries):
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(k / max(len(entries), 1), f"{rec.id}（{k + 1}/{len(entries)}）")
        info = ses.result_info()
        if info is None:
            skipped.append(dict(id=rec.id, reason="还没有处理结果"))
            continue
        names = list(info["rows"])
        keep = list(range(len(names)))
        if channels:
            want = {c.strip().upper() for c in channels if c.strip()}
            keep = [i for i, n in enumerate(names) if n.upper() in want]
            if not keep:
                skipped.append(dict(id=rec.id, reason="选的通道一个也不在这条记录的结果里"))
                continue
        out_names = [names[i] for i in keep]
        d = ses.result_dir
        sets = {}
        if "main" in signals:
            sets["main"] = (np.load(d / "main.npy", mmap_mode="r"), float(info["main"]["fs"]))
        if "hfo" in signals and info.get("hfo") and (d / "hfo.npy").exists():
            sets["hfo"] = (np.load(d / "hfo.npy", mmap_mode="r"), float(info["hfo"]["out_fs"]))
        if not sets:
            skipped.append(dict(id=rec.id, reason="要导出的信号集不在结果里（没有开启 HFO？）"))
            continue
        hd = info.get("handling") or {}
        ms = mask_items(rec, ses, info, out_names) if masks else []
        store = make_store(rec, ses.labels_dir)
        lab = record_labels(rec, store, ses.dir / "detections", doctor, False, branch="seeg")
        try:
            start = datetime.fromisoformat(rec.start_local) if rec.start_local else None
        except ValueError:
            start = None
        ann = _annotations(lab) + (_stim_annotations(rec) if stim else [])
        files, sizes = [], {}
        if fmt == "edf":
            edf_labels_ok(out_names)
            for which, (arr, fs) in sets.items():
                sig = arr if len(keep) == len(names) else np.asarray(arr[keep])
                fn = f"{rec.id}.edf" if which == "main" else f"{rec.id}_hfo.edf"
                r = write_edf(out_dir / fn, sig, out_names, fs, start or datetime(2000, 1, 1), ann, prefilter=_prefilter(info, which))
                files.append(fn)
                sizes[which] = r["bytes"]
            if masks:
                with open(out_dir / f"{rec.id}_masks.tsv", "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f, delimiter="\t")
                    w.writerow(["channel", "onset_s", "duration_s", "status", "reason", "treatment"])
                    for m in ms:
                        w.writerow([m["channel"], f"{m['start']:.3f}", f"{m['end'] - m['start']:.3f}", m.get("status", ""), m.get("reason", ""), m["treatment"]])
                files.append(f"{rec.id}_masks.tsv")
        else:
            idx = {n: i for i, n in enumerate(out_names)}
            arrays = {}
            for which, (arr, fs) in sets.items():
                arrays[which] = np.asarray(arr if len(keep) == len(names) else arr[keep], np.float32)
                arrays[f"fs_{which}"] = np.float64(fs)
            np.savez(out_dir / f"{rec.id}.npz", channels=np.array(out_names), start_local=np.array(rec.start_local), record_id=np.array(rec.id), unit=np.array("uV"),
                     modality=np.array("seeg"), labels=np.array(json.dumps(lab, ensure_ascii=False)),
                     mask_channel=np.array([idx.get(m["channel"], -1) for m in ms], np.int16), mask_start=np.array([m["start"] for m in ms], np.float64),
                     mask_end=np.array([m["end"] for m in ms], np.float64), mask_status=np.array([STATUS_CODES.get(m.get("status", ""), 0) for m in ms], np.uint8),
                     mask_reason=np.array([m.get("reason", "") for m in ms]), **arrays)
            files.append(f"{rec.id}.npz")
            sizes["npz"] = (out_dir / f"{rec.id}.npz").stat().st_size
        if stim:
            files.append(write_stim_tsv(out_dir, rec))
        rows += label_rows(rec, start, lab, stim)
        gains = sorted({c.get("uv_per_count") for c in rec.channels if c["kind"] == "seeg" and c["name"] in info["kept"]})
        done.append(dict(id=rec.id, modality="seeg", files=files, bytes=sizes, sets={k: dict(fs=v[1], samples=int(v[0].shape[1])) for k, v in sets.items()}, channels=out_names,
                         contacts_removed=info["left_out"], rows_without=info["dropped"], reference=info["montage"], uv_per_count=gains, gain_rule=rec.meta.get("gain_rule"),
                         parameters=info["params"], start_local=rec.start_local, result_state=ses.result_state(), seizure_status=lab["seizure_status"],
                         review_complete=lab["review_complete"], final_segments=len(lab["finals"]), unfinished_segments=lab["unfinished"],
                         causal=dict(main=info["main"]["causal"], hfo=None if not info.get("hfo") else info["hfo"]["causal"], overall=info.get("causal_overall")), causality=info.get("causality"),
                         preset=info.get("preset", ""), handling=hd))
    _write_labels(out_dir / "labels.csv", rows)
    summary = dict(format="eegstudio_export_v1", branch="seeg", stage="final", file_format=fmt, created=datetime.now(timezone.utc).isoformat(timespec="seconds"), operator=operator, records=done,
                   skipped=skipped, contents=dict(signals=list(signals), doctor=doctor, masks=masks, stim=stim, channels=[c for c in (channels or []) if c.strip()] or "all"),
                   note="seizure_status: 'seizure' = has final segments; 'none' = review complete without final segments; 'unknown' = not reviewed completely "
                        "(no label does NOT mean no seizure). The HFO set is retrospective by the delay of its linear-phase filter (causal=false).")
    (out_dir / "export.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    if progress:
        progress(1.0, "完成")
    return summary


def write_stim_tsv(out_dir: Path, rec: SeegRecord) -> str:
    """``<id>_stim.tsv``: the record's stimulation marks. Returns the file's name."""
    name = f"{rec.id}_stim.tsv"
    with open(Path(out_dir) / name, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["start_s", "end_s", "contact_a", "contact_b", "mA", "text"])
        for s in rec.stim_events:
            w.writerow(["" if s["start"] is None else f"{s['start']:.3f}", "" if s["end"] is None else f"{s['end']:.3f}", s["contacts"][0], s["contacts"][1], s["ma"], s["text"]])
    return name


def label_rows(rec: SeegRecord, start, lab: dict, stim: bool) -> list[dict]:
    """The rows of ``labels.csv`` for one record: final events, the doctor's marks, the stimulations (``stim``)."""
    rows = []
    for f in lab["finals"]:
        rows.append(dict(record=rec.id, modality=norm_modality(f.get("modality")) if f.get("modality") else "seeg", source="final" if f["source"] == "human" else "final_model_auto", kind=f["kind"], start_clock=_clock(start, f["start"]),
                         end_clock=_clock(start, f["end"]), start_s=f["start"], end_s=f["end"], contacts=" ".join(f.get("contacts") or []), text=f["note"], score=""))
    for dm in lab.get("doctor", []):
        rows.append(dict(record=rec.id, modality="seeg", source="doctor", kind=dm["role"], start_clock=_clock(start, dm["time"]), end_clock="", start_s=dm["time"], end_s="",
                         contacts="", text=dm["text"], score=""))
    if stim:
        for s in rec.stim_events:
            t = s["start"] if s["start"] is not None else s["end"]
            rows.append(dict(record=rec.id, modality="seeg", source="stim", kind="span" if s["start"] is not None and s["end"] is not None else "mark", start_clock=_clock(start, t),
                             end_clock=_clock(start, s["end"]), start_s=t, end_s=s["end"], contacts=" ".join(s["contacts"]), text=s["text"], score=""))
    return rows


HANDLED_TEXT = {"exclude": "kept, out of reference", "zero": "zero, out of reference", "neighbours": "interpolated, out of reference", "hold": "hold", "linear": "linear"}


def mask_items(record: SeegRecord, ses: SeegSession, info: dict, rows: list[str]) -> list[dict]:
    """The mask table of a result's rows (see the module's description): ``{channel, start, end, status, reason, treatment[, derived_from]}`` in seconds."""
    fs = record.fs
    marks_now = ses.marks()
    by: dict[str, list[dict]] = {}
    for m in marks_now:
        by.setdefault(m["channel"], []).append(m)
    order = ["stim", "saturation", "flat", "common", "burst", "soft", "nbcorr", "manual"]
    items: list[dict] = []
    handled: dict[str, list[tuple[float, float]]] = {}
    for c, ivs in ses.intervals().items():
        for a_, b_, method in ivs:
            a, b = a_ / fs, b_ / fs
            over = [m for m in by.get(c, ()) if m["end"] > a and m["start"] < b]
            rs = {r for m in over for r in str(m.get("reason", "")).split(";") if r} or {"stim"}  # (no mark of its own: the stimulation's reach took it in)
            items.append(dict(channel=c, start=round(a, 6), end=round(b, 6), status="invalid", reason=";".join(sorted(rs, key=lambda r: order.index(r) if r in order else 99)),
                              treatment=HANDLED_TEXT.get(method, method)))
            handled.setdefault(c, []).append((a, b))
    for m in marks_now:  # (marks not handled: a kind left as it was, in an older result)
        if not any(b > m["start"] and a < m["end"] for a, b in handled.get(m["channel"], ())):
            items.append(dict(m, treatment=_treatment(m, info.get("handling") or {})))
    kind = info["params"]["montage"]["kind"]
    if kind == "bipolar":
        out = pair_masks(items, rows)
    elif kind == "laplacian":
        around = laplacian_neighbours(record.shafts, set(info.get("left_out", ())))
        users: dict[str, list[str]] = {}
        for r in rows:
            for c in (r, *around.get(r, ())):
                users.setdefault(c, []).append(r)
        out = [dict(m, channel=r) if r == m["channel"] else dict(m, channel=r, derived_from=m["channel"]) for m in items for r in users.get(m["channel"], ())]
    else:
        out = [m for m in items if m["channel"] in rows]
    out.sort(key=lambda m: (m["start"], m["channel"]))
    out += [dict(channel=c, start=0.0, end=round(record.duration, 6), status="invalid", reason="removed", treatment="removed") for c in sorted(info.get("left_out", ()))]
    return out


def _treatment(m: dict, handling: dict) -> str:
    """What the processing did with a mark: the S2 method (``zero``, ``hold``, ``neighbours``, ``linear``) or ``kept`` (marked only). A stimulation's method wins where both apply."""
    reasons = {r for r in str(m.get("reason", "")).split(";") if r}
    stim, bad = handling.get("stim", "keep"), handling.get("bad", "keep")
    named = {"bridge": "linear", "exclude": "kept, out of reference"}  # (exclude: the signal is as recorded, the stretch was left out of the reference)
    if "stim" in reasons and stim != "keep":
        return named.get(stim, stim)
    if reasons - {"stim"} and bad != "keep":
        return named.get(bad, bad)
    return "kept"


LABEL_COLUMNS = ["record", "modality", "source", "kind", "start_clock", "end_clock", "start_s", "end_s", "contacts", "text", "score"]


def _write_labels(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, LABEL_COLUMNS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["record"], r["start_s"] if r["start_s"] is not None else -1)):
            w.writerow({k: ("" if r.get(k) is None else r.get(k, "")) for k in LABEL_COLUMNS})


def merge_label_rows(rows: list[dict]) -> list[dict]:
    """Rows of the two branches' label files, with the recording's own events once: the same event (record, source, kind, start, end, text, contacts) in both files is one row with
    modality ``both`` (the doctor's marks are in both exports; an event the person made for both is too). Different modalities of otherwise equal events are not merged by hand: only
    what is identical is."""
    seen: dict[tuple, dict] = {}
    out = []
    for r in rows:
        key = (r.get("record"), r.get("source"), r.get("kind"), r.get("start_s"), r.get("end_s"), r.get("text"), r.get("contacts") or "")
        if key in seen:
            if seen[key]["modality"] != r["modality"]:
                seen[key]["modality"] = "both"
            continue
        seen[key] = r
        out.append(r)
    return out


def export_combined(out_dir: str | Path, *, eeg_summary_dir: str | Path | None, seeg_summary_dir: str | Path, note: str = "") -> dict:
    """Puts two finished exports together: ``<out>/eeg`` and ``<out>/seeg`` hold the two branches' folders (moved or copied there by the caller), this writes the
    merged ``labels.csv`` (a ``modality`` column; the EEG rows are ``eeg``) and ``export.json`` that lists both. Either branch may be missing (a single-branch export)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows, parts = [], {}
    for branch, d in (("eeg", eeg_summary_dir), ("seeg", seeg_summary_dir)):
        if d is None or not (Path(d) / "export.json").exists():
            continue
        parts[branch] = json.loads((Path(d) / "export.json").read_text(encoding="utf-8"))
        with open(Path(d) / "labels.csv", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                r["modality"] = norm_modality(r.get("modality")) if r.get("modality") else branch
                r.setdefault("contacts", "")
                rows.append(dict(r, start_s=float(r["start_s"]) if r.get("start_s") not in (None, "") else None, end_s=float(r["end_s"]) if r.get("end_s") not in (None, "") else None))
    rows = merge_label_rows(rows)
    if not parts:
        raise ValueError("nothing to combine: neither branch has an export.json")
    _write_labels(out_dir / "labels.csv", rows)
    summary = dict(format="eegstudio_export_combined_v1", created=datetime.now(timezone.utc).isoformat(timespec="seconds"), branches=sorted(parts), note=note,
                   folders={b: b for b in parts}, summaries=parts)
    (out_dir / "export.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary
