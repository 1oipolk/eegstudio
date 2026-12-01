"""The merged export (Qt-free): the EEG branch and the sEEG branch of the same recordings exported together, on the clock they share.

The branches' own exports (``export.export_records`` and ``seeg.export.export_records``) do the work of each branch (rows, masks, labels, formats); this module stages them in a
hidden folder of the target and puts the result together in one of four **forms** (the person's choice; the default is ``files``):

* ``files`` -- ``<id>_eeg.edf``, ``<id>_seeg.edf`` (and ``_seeg_hfo``, ``_masks``, ``_stim`` files beside them), **one** ``labels.csv`` for all, ``export.json``.
* ``folders`` -- ``eeg/`` and ``seeg/`` hold each branch's own export unchanged; ``labels.csv`` and ``export.json`` on top merge them.
* ``npz_single`` -- one ``<id>.npz`` per recording with both branches' arrays side by side (``eeg_*``, ``seeg_*``; every key of a branch's NPZ under its prefix; the shared keys once).
* ``edf_single`` -- one multi-rate ``<id>.edf`` per recording (EDF has a sampling rate for every signal: EEG rows ``EEG ..``, contacts ``sEEG ..``, HFO rows ``HFO ..``), with
  ``<id>_masks.tsv`` (a ``branch`` column) and ``<id>_stim.tsv``.

Whatever the form, ``labels.csv`` is the recording's label set once (``modality`` eeg / seeg / both; an event identical in both branches' files is one row) and ``export.json`` holds
an **alignment manifest** for every recording: whether the two branches share a clock (same rate, samples and start, checked from the extracted records), the start time, every
set's rate and length and the difference of lengths. Both branches share the time axis: sample ``k`` of a set at rate ``f`` is at ``k / f`` seconds from the start, in every file.
A recording of which only one branch is in use (or has a result) is exported with that branch only, and the manifest says so. No patient information is written.
"""
from __future__ import annotations

import csv
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .export import ExportCancelled, _annotations
from .export import export_records as export_eeg
from .io_edf import write_edf_groups
from .labels.modality import norm as norm_modality
from .seeg.export import _stim_annotations, _write_labels, edf_labels_ok, merge_label_rows
from .seeg.export import export_records as export_seeg

FORMS = ("files", "folders", "npz_single", "edf_single")
FORM_TEXT = dict(files="每支线各一个文件（默认）", folders="两个子文件夹", npz_single="一个 NPZ（两支线并排）", edf_single="一个多速率 EDF+")
FILE_FORMATS = ("edf", "npz")
STAGE = ".merged_stage"
_SHARED_NPZ_KEYS = ("record_id", "start_local", "unit")  # the keys of an NPZ that are about the recording, not about a branch (the label sets differ: each branch's own)


def check(recordings: list, eeg_results: set[str], seeg_results: set[str]) -> list[dict]:
    """The table shown before the export (one row per recording): what each branch has, whether the two share a clock, and what the export of the recording will contain.
    ``recordings``: ``recordings.Recording``; ``*_results``: the ids that have a processing result in that branch."""
    out = []
    for r in recordings:
        e, s = r.on("eeg") and r.id in eeg_results, r.on("seeg") and r.id in seeg_results
        al = r.alignment()
        if e and s:
            will = "两条支线" if al["aligned"] else "两条支线（时钟不一致：各自导出，不能当同一时间轴用）"
        elif e or s:
            will = ("只有 EEG" if e else "只有 sEEG") + ("（另一条支线" + ("没开" if not r.on("seeg" if e else "eeg") else "还没有处理结果") + "）")
        else:
            will = "没有可导出的结果"
        out.append(dict(id=r.id, start=r.start_local, eegOn=r.on("eeg"), seegOn=r.on("seeg"), eegResult=e, seegResult=s, aligned=al["aligned"], reasons=al["reasons"], fs=al["fs"],
                        samples=al["samples"], will=will, canExport=e or s))
    return out


def _read_labels(path: Path, branch: str) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            r["modality"] = norm_modality(r["modality"]) if r.get("modality") else branch
            r.setdefault("contacts", "")
            for k in ("start_s", "end_s"):
                r[k] = float(r[k]) if r.get(k) not in (None, "") else None
            rows.append(r)
    return rows


def _rename_files(stage: Path, out: Path, summary: dict, branch: str) -> None:
    """Moves a branch's staged files to ``out`` with the branch in the name (``<id>.edf`` -> ``<id>_eeg.edf``), and corrects the file lists of the summary."""
    for rec in summary["records"]:
        rid, new = rec["id"], []
        for fn in rec["files"]:
            nn = f"{rid}_{branch}{fn[len(rid):]}" if fn.startswith(rid) else f"{branch}_{fn}"
            shutil.move(str(stage / fn), str(out / nn))
            new.append(nn)
        rec["files"] = new


def _merge_npz(dst: Path, parts: list[tuple[str, Path]], extra: dict) -> None:
    """One NPZ from the branches' NPZ files without loading the arrays: every member of a branch's file is copied under the branch's prefix (``eeg_signal``, ``seeg_main``...), the
    keys about the recording itself (``record_id``, ``start_local``, ``unit``) once, then ``extra`` (small arrays) is added."""
    seen: set[str] = set()
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED, allowZip64=True) as out:
        for prefix, src in parts:
            with zipfile.ZipFile(src) as zf:
                for name in zf.namelist():
                    key = name[:-4] if name.endswith(".npy") else name
                    new = key if key in _SHARED_NPZ_KEYS else f"{prefix}_{key}"
                    if new in seen:
                        continue
                    seen.add(new)
                    with zf.open(name) as a, out.open(new + ".npy", "w", force_zip64=True) as b:
                        shutil.copyfileobj(a, b, 1 << 24)
        for key, val in extra.items():
            if key in seen:
                continue
            with out.open(key + ".npy", "w", force_zip64=True) as b:
                np.lib.format.write_array(b, np.asarray(val), allow_pickle=False)


def _annotations_from_rows(rows: list[dict]) -> list[tuple[float, float | None, str]]:
    out = []
    for r in rows:
        src, mod = r.get("source"), r.get("modality", "")
        if src in ("final", "final_model_auto"):
            tag = "SEIZURE" + (" (model auto)" if src == "final_model_auto" else "") + f" [{mod}" + (f" {r['contacts']}" if r.get("contacts") else "") + "]"
            a, b = r.get("start_s"), r.get("end_s")
            if a is not None and b is not None:
                out.append((a, b - a, tag))
            elif a is not None:
                out.append((a, None, tag + " start (no end)"))
            elif b is not None:
                out.append((b, None, tag + " end (no start)"))
        elif src == "doctor" and r.get("start_s") is not None:
            out.append((r["start_s"], None, f"doctor {'onset' if r.get('kind') == 'start' else 'end'}: {r.get('text', '')}"))
        elif src == "model" and r.get("start_s") is not None and r.get("end_s") is not None:
            out.append((r["start_s"], max(r["end_s"] - r["start_s"], 0.0), f"model {r.get('text', '')} {r.get('score', '')}"))
    return out


def _tsv_masks(path: Path, parts: list[tuple[str, dict]]) -> None:
    """One masks file for the two branches (a ``branch`` column) from their NPZ mask arrays."""
    inv = {1: "invalid", 2: "unknown", 4: "suspect", 8: "reconstructed"}
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["branch", "channel", "onset_s", "duration_s", "status", "reason"])
        for br, d in parts:
            chans = [str(c) for c in d["channels"]]
            for ci, a, b, st, why in zip(d["mask_channel"], d["mask_start"], d["mask_end"], d["mask_status"], d["mask_reason"]):
                w.writerow([br, chans[ci] if 0 <= ci < len(chans) else "", f"{a:.3f}", f"{b - a:.3f}", inv.get(int(st), ""), str(why)])


def _edf_single(out: Path, stage: Path, rid: str, branches: list[str], rows: list[dict], seeg_record, start: datetime | None) -> list[str]:
    groups, parts, stim = [], [], []
    for br in branches:
        d = dict(np.load(stage / br / f"{rid}.npz", allow_pickle=False))
        parts.append((br, d))
        if br == "eeg":
            groups.append(dict(signal=d["signal"], names=[str(n) for n in d["channels"]], fs=float(d["fs"]), prefix="EEG "))
        else:
            edf_labels_ok([str(n) for n in d["channels"]])
            groups.append(dict(signal=d["main"], names=[str(n) for n in d["channels"]], fs=float(d["fs_main"]), prefix="sEEG "))
            if "hfo" in d:
                groups.append(dict(signal=d["hfo"], names=[str(n) for n in d["channels"]], fs=float(d["fs_hfo"]), prefix="HFO "))
            if seeg_record is not None:
                stim = _stim_annotations(seeg_record)
    ann = sorted(_annotations_from_rows([r for r in rows if r["record"] == rid]) + stim, key=lambda a: a[0])  # (by onset only: a span and a point mark may share one)
    write_edf_groups(out / f"{rid}.edf", groups, start or datetime(2000, 1, 1), ann, recording="eegstudio merged")
    files = [f"{rid}.edf"]
    if any(len(d["mask_start"]) for _, d in parts):
        _tsv_masks(out / f"{rid}_masks.tsv", parts)
        files.append(f"{rid}_masks.tsv")
    return files


def _alignment(rec, eeg_rec: dict | None, seeg_rec: dict | None, used: list[str]) -> dict:
    """The manifest of one recording: what its two sets share (from the extracted records) and what was written (rates and lengths of the exported sets)."""
    al = rec.alignment()
    out = dict(shared_clock=bool(len(used) == 2 and al["aligned"]), branches=used, start_local=al["start_local"], extracted_fs=al["fs"], extracted_samples=al["samples"], offset_s=0.0 if len(used) == 2 and al["aligned"] else None,
               why_not=[] if len(used) == 2 and al["aligned"] else (al["reasons"] if len(used) == 2 else ["只导出了一条支线"]), sets={})
    if eeg_rec:
        out["sets"]["eeg"] = dict(fs=eeg_rec["fs"], seconds=round(eeg_rec["seconds"], 3), channels=len(eeg_rec["channels"]))
    if seeg_rec:
        for k, v in seeg_rec["sets"].items():
            out["sets"]["seeg_" + k] = dict(fs=v["fs"], seconds=round(v["samples"] / v["fs"], 3), channels=len(seeg_rec["channels"]))
    secs = [v["seconds"] for v in out["sets"].values()]
    out["length_difference_s"] = round(max(secs) - min(secs), 3) if len(secs) > 1 else 0.0
    out["note"] = ("两个分支同一时钟：任一集合的第 k 个采样点在 k / 采样率 秒（从开始时间算起），各文件相同。" if out["shared_clock"]
                   else "没有共同时钟的保证：不要把两条支线按秒对在一起用。") + " 滤波的延迟已在处理里去除（因果滤波保留其因果性，见各支线 export.json 的 causal）。"
    return out


def export_merged(out_dir: str | Path, ids: list[str], *, project, make_store, recordings: dict, seeg_entries: dict, form: str = "files", file_format: str = "edf", doctor: bool = True,
                  model: bool = True, masks: bool = True, stim: bool = True, signals=("main", "hfo"), eeg_channels: list[str] | None = None, seeg_channels: list[str] | None = None,
                  operator: str = "", progress=None, cancelled=None) -> dict:
    """Exports ``ids`` (recording ids) in the chosen ``form``. ``recordings``: id -> ``Recording``; ``seeg_entries``: id -> (SeegRecord, SeegSession) of the recordings that have a sEEG
    record; ``project`` / ``make_store``: the EEG branch's. A branch is exported for a recording when it is in use (``Recording.on``) and has a result. Returns the summary written to
    ``export.json``."""
    if form not in FORMS:
        raise ValueError(f"form must be one of {FORMS}")
    if file_format not in FILE_FORMATS:
        raise ValueError(f"file format must be one of {FILE_FORMATS}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stage = out / STAGE
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    stage_fmt = file_format if form in ("files", "folders") else "npz"

    def sub(a: float, b: float):
        return (lambda f, m: progress(a + (b - a) * f, m)) if progress else None

    try:
        eeg_ids = [i for i in ids if i in recordings and recordings[i].on("eeg")]
        seeg_ids = [i for i in ids if i in recordings and recordings[i].on("seeg") and i in seeg_entries]
        es = ss = None
        if eeg_ids:
            es = export_eeg(project, eeg_ids, stage / "eeg", stage_fmt, doctor=doctor, model=model, masks=masks, operator=operator, progress=sub(0.0, 0.4), cancelled=cancelled,
                            make_store=make_store, channels=eeg_channels)
        if seeg_ids:
            ss = export_seeg([seeg_entries[i] for i in seeg_ids], stage / "seeg", stage_fmt, signals=signals, doctor=doctor, masks=masks, stim=stim, operator=operator,
                             progress=sub(0.4, 0.8), cancelled=cancelled, channels=seeg_channels)
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(0.8, "合并")
        by_branch = {"eeg": {r["id"]: r for r in (es or dict(records=[]))["records"]}, "seeg": {r["id"]: r for r in (ss or dict(records=[]))["records"]}}
        rows = merge_label_rows(_read_labels(stage / "eeg" / "labels.csv", "eeg") + _read_labels(stage / "seeg" / "labels.csv", "seeg"))
        manifest, files_by_id = [], {}
        for rid in ids:
            used = [b for b in ("eeg", "seeg") if rid in by_branch[b]]
            if not used:
                continue
            rec = recordings[rid]
            manifest.append(dict(id=rid, **_alignment(rec, by_branch["eeg"].get(rid), by_branch["seeg"].get(rid), used)))
        skipped = [dict(branch="eeg", **s) for s in (es or {}).get("skipped", [])] + [dict(branch="seeg", **s) for s in (ss or {}).get("skipped", [])]
        if form == "files":
            for br, sm in (("eeg", es), ("seeg", ss)):
                if sm:
                    _rename_files(stage / br, out, sm, br)
                    files_by_id.update({(br, r["id"]): r["files"] for r in sm["records"]})
        elif form == "folders":
            for br, sm in (("eeg", es), ("seeg", ss)):
                if sm:
                    shutil.rmtree(out / br, ignore_errors=True)
                    shutil.move(str(stage / br), str(out / br))
                    files_by_id.update({(br, r["id"]): [f"{br}/{f}" for f in r["files"]] for r in sm["records"]})
        elif form == "npz_single":
            for m in manifest:
                rid = m["id"]
                parts = [(b, stage / b / f"{rid}.npz") for b in m["branches"]]
                sel = [r for r in rows if r["record"] == rid]
                _merge_npz(out / f"{rid}.npz", parts, dict(merged_labels=np.array(json.dumps(sel, ensure_ascii=False)), alignment=np.array(json.dumps({k: v for k, v in m.items() if k != "id"}, ensure_ascii=False))))
                files_by_id[("both", rid)] = [f"{rid}.npz"]
        else:
            for m in manifest:
                rid = m["id"]
                try:
                    start = datetime.fromisoformat(m["start_local"]) if m["start_local"] else None
                except ValueError:
                    start = None
                srec = seeg_entries[rid][0] if rid in seeg_entries and "seeg" in m["branches"] and stim else None
                files = _edf_single(out, stage, rid, m["branches"], rows, srec, start)
                if srec is not None and (stage / "seeg" / f"{rid}_stim.tsv").exists():
                    shutil.move(str(stage / "seeg" / f"{rid}_stim.tsv"), str(out / f"{rid}_stim.tsv"))
                    files.append(f"{rid}_stim.tsv")
                files_by_id[("both", rid)] = files
        _write_labels(out / "labels.csv", rows)
        for m in manifest:
            m["files"] = {k[0]: v for k, v in files_by_id.items() if k[1] == m["id"]}
        summary = dict(format="eegstudio_export_merged_v1", form=form, file_format=("npz" if form == "npz_single" else "edf" if form == "edf_single" else file_format),
                       created=datetime.now(timezone.utc).isoformat(timespec="seconds"), operator=operator, records=manifest, skipped=skipped,
                       contents=dict(doctor=doctor, model=model, masks=masks, stim=stim, signals=list(signals), eeg_channels=[c for c in (eeg_channels or []) if c.strip()] or "all",
                                     seeg_channels=[c for c in (seeg_channels or []) if c.strip()] or "all"),
                       summaries=dict(eeg=es, seeg=ss),
                       note="seizure_status: 'seizure' = has final segments; 'none' = review complete without final segments; 'unknown' = not reviewed completely "
                            "(no label does NOT mean no seizure). labels.csv is the recording's one label set; modality says what an event is about (eeg / seeg / both).")
        (out / "export.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    if progress:
        progress(1.0, "完成")
    return summary
