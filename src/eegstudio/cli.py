"""Command line: ``eegstudio ingest-survey | ingest-confirm | ingest-extract | ingest-legacy | process | ablate | scan | project | batch | app``."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np


def _cmd_survey(a) -> int:
    from .ingest.plan import survey
    plan = survey(a.root, progress=None)
    plan.save(a.out)
    s = plan.summary()
    print(f"{s['records']} records, {s['layouts']} layouts, types {s['types']}")
    for layout, recs in plan.layouts().items():
        print(f"  layout {layout}: {len(recs)} records, {recs[0].record_type}, {recs[0].fs} Hz, {len(recs[0].channels)} channels (e.g. {recs[0].id})")
    print(f"plan written to {a.out}; confirm layouts with: eegstudio ingest-confirm {a.out} --by NAME")
    return 0


def _cmd_confirm(a) -> int:
    from .ingest.plan import IngestPlan, confirm_all_defaults, confirm_layout
    plan = IngestPlan.load(a.plan)
    if a.layout:
        for fp in a.layout:
            confirm_layout(plan, fp, by=a.by, include_aux=a.include_aux, branches=a.branches, include_aux_seeg=a.include_aux_seeg)
        n = len(a.layout)
    elif a.all_defaults:
        n = confirm_all_defaults(plan, by=a.by)
        if a.branches:  # the explicit bulk confirmation can also say which branches take the layouts
            for fp in plan.layouts():
                confirm_layout(plan, fp, by=a.by, branches=a.branches, include_aux_seeg=a.include_aux_seeg, where_possible=True)  # (an sEEG-only layout gets only sEEG)
    else:
        print("nothing to do: pass --layout FINGERPRINT (repeatable) or --all-defaults", file=sys.stderr)
        return 2
    plan.save(a.plan)
    print(f"confirmed {n} layout(s) as {a.by!r}; {plan.summary()['confirmed_layouts']}/{plan.summary()['layouts']} layouts confirmed")
    return 0


def _cmd_extract(a) -> int:
    from .ingest.extract import extract_batch
    from .ingest.plan import IngestPlan
    plan = IngestPlan.load(a.plan)
    t = time.time()
    res = extract_batch(plan, a.out, only=a.only, verify=not a.no_verify, out_seeg=a.out_seeg,
                        progress=lambda f, name: print(f"\r  {f*100:5.1f}%  {name}", end="", flush=True))
    print()
    counts: dict[str, int] = {}
    for v in res.values():
        key = v.split(":")[0]
        counts[key] = counts.get(key, 0) + 1
    print(f"{counts} in {time.time()-t:.0f}s; manifest: {Path(a.out) / 'ingest_manifest.json'}")
    for k, v in res.items():
        if v.startswith("failed"):
            print(f"  {k}: {v}")
    return 1 if any(v.startswith("failed") for v in res.values()) else 0


def _cmd_fix_gain(a) -> int:
    from .ingest.gain_fix import fix_gain
    res = fix_gain(a.records, a.source_root, dry_run=a.dry_run)
    counts: dict[str, int] = {}
    for v in res.values():
        counts[v.split(":")[0]] = counts.get(v.split(":")[0], 0) + 1
    for k, v in res.items():
        print(f"  {k}: {v}")
    print(f"{counts}{' (dry run: nothing written)' if a.dry_run else ''}")
    return 0


def _cmd_legacy(a) -> int:
    from .compat.legacy_package import LegacyPackage
    pk = LegacyPackage(a.package)
    print(f"{len(pk.records)} records, {pk.duration/3600:.2f} h, origin {pk.origin_local}, {len(pk.events)} events "
          f"({sum(e.status == 'accept' for e in pk.events)} accepted, {sum(e.offset is None for e in pk.events)} without an end)")
    return 0


def _open_reader(path: Path):
    if path.is_dir():
        from .ingest.scalp_record import ScalpRecord
        return ScalpRecord(path)
    from .ingest.raw_npz import RawNpz
    return RawNpz(path)


def _cmd_process(a) -> int:
    from .ingest.channels import CORE_19
    from .pipeline.config import make_config
    from .pipeline.runner import adc_limits, run_record, save_result
    with _open_reader(Path(a.record)) as rec:
        names = list(CORE_19) if a.channels == "core19" else [n for n in rec.names if n in set(rec.names)]
        missing = [n for n in names if n not in rec.names]
        if missing:
            print(f"channels missing in the record: {missing}", file=sys.stderr)
            return 2
        gains = [next((c["uv_per_count"] for c in getattr(rec, "channels", []) if isinstance(c, dict) and c.get("name") == n), None) for n in names]
        limits = adc_limits(gains) if all(g for g in gains) else None
        proc = dict(reference=a.reference)
        if a.reference == "bipolar":
            from .pipeline.montage import build, pairs_of, parse_pairs
            try:
                if a.bipolar_pairs:
                    proc.update(bipolar_preset="custom", bipolar_pairs=parse_pairs(a.bipolar_pairs))
                else:
                    proc.update(bipolar_preset=a.bipolar_preset)
                pairing = build(pairs_of(dict(proc)), names)
            except ValueError as e:
                print(f"bipolar pairs: {e}", file=sys.stderr)
                return 2
            if not pairing.names:
                print("bipolar: none of the pairs can be made from the channels of the record", file=sys.stderr)
                return 2
            for pair, lacking in pairing.dropped_pairs:
                print(f"  pair {pair} dropped (no {', '.join(lacking)})")
        cfg = make_config(names, processing=proc, repair=dict(asr=a.asr, interpolate=a.interpolate))
        t = time.time()
        res = run_record(lambda s, e: rec.read_uv(s, e, names).astype(np.float64), rec.samples, int(rec.fs), names, cfg, limits=limits,
                         progress=lambda f: print(f"\r  {f*100:5.1f}%", end="", flush=True))
        print()
    save_result(res, a.out)
    print(f"{len(names)} channels, {res.signal.shape[1]} output samples in {time.time()-t:.0f}s; causal={res.report['causal']}; "
          f"repaired seconds {res.report['seconds']}; QC masks {len(res.fitted.masks)}; saved to {a.out}")
    return 0


def _cmd_ablate(a) -> int:
    from .ingest.channels import CORE_19
    from .pipeline import ablation as ab
    with _open_reader(Path(a.record)) as rec:
        names = [n for n in CORE_19 if n in rec.names]
        t0 = a.start
        t1 = min(rec.samples / rec.fs, t0 + a.seconds)
        i0, i1 = int(t0 * rec.fs), int(t1 * rec.fs)
        x = rec.read_uv(i0, i1, names).astype(np.float64)
        events = []
        for e in a.event or []:
            lo, hi = (float(v) for v in e.split(","))
            events.append((lo, hi))
        seg = ab.Segment(Path(a.record).name, lambda s, e: x[:, s:e], x.shape[1], float(rec.fs), names, events)
        wanted = a.variants.split(",") if a.variants else None
        if wanted and "plain" not in wanted:
            print("the 'plain' variant is the reference of the others and must be included", file=sys.stderr)
            return 2
        variants = [v for v in ab.PRESETS if wanted is None or v.name in wanted]
        res = ab.run_bench([seg], variants, progress=lambda f, label: print(f"\r  {f * 100:5.1f}%  {label:<40}", end="", flush=True))
    print()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res.save(out / "bench.json")
    (out / "report.md").write_text(ab.markdown(res), encoding="utf-8")
    print(f"report: {out / 'report.md'}")
    return 0


def _cmd_scan(a) -> int:
    """Scan a record (or a span) with a detector in the detector environment; prints the events at the chosen threshold (cached, resumable)."""
    from .detectors import registry
    from .detectors.registry import make_detector, run_job
    from .detectors.scan import load_cached
    kind = "scalp" if Path(a.record).is_dir() else "npz"
    job = dict(detector=a.detector, params={}, record=a.record, kind=kind, masks=a.masks, a=a.start, b=a.end, cache=a.cache, chunk_s=a.chunk)
    res = run_job(job, progress=lambda f, m: print(f"  {f * 100:5.1f}%  {m}", flush=True))
    det = make_detector(a.detector)
    scan = load_cached(res["folder"])
    thr = a.threshold if a.threshold is not None else registry.defaults(a.detector)[0]
    events = scan.events(det, thr, a.min_channels)
    print(f"{len(scan.detections)} raw detections, {len(events)} events at threshold {thr} (cache: {res['folder']})")
    for e in events:
        print(f"  {e.start:9.1f} - {e.end:9.1f} s  score {e.score:.2f}  channels {len(e.channels)}")
    return 0


def _cmd_project(a) -> int:
    from .project import Project
    proj = Project(a.records, a.work)
    rows = proj.table(a.type)
    state = dict(none="未处理", fresh="已处理", stale="已过期", error="出错")
    print(f"{len(rows)} records in {a.records}  (work folders in {a.work})")
    print(f"{'id':<10}{'type':<18}{'fs':>6}{'hours':>7}{'ch':>4}  {'state':<8}{'pending':>8}  {'finals':>6}  onset-words  note")
    for r in rows:
        note = "" if r["processable"] else "no scalp leads (sEEG only): not processable"
        note = note or ("no A1/A2" if not r["hasA1A2"] else "")
        print(f"{r['id']:<10}{r['typeName']:<18}{r['fs']:>6.0f}{r['hours']:>7.2f}{r['channels']:>4}  {state.get(r['state'], r['state']):<8}{r['pending']:>8}  {r['finals']:>6}  {r['onsetWords']:>11}  {note}")
    return 0


def _cmd_batch(a) -> int:
    from .project import Project, batch_process
    proj = Project(a.records, a.work)
    if a.params:  # the same parameter table for every record (what "导入参数" does in the window)
        from .pipeline.group import GroupSession
        res = GroupSession(proj).import_params(a.params)
        if res["error"]:
            print("parameter file refused: " + res["error"], file=sys.stderr)
            return 2
        print(f"parameters taken from {a.params}: {len(res['changed'])} differ from before" + (f", ignored {res['ignored']}" if res["ignored"] else ""))
    rep = batch_process(proj, a.ids, record_type=a.type, force=a.force, jobs=a.jobs, progress=lambda f, r: print(f"  {f * 100:5.1f}%  {r['id']:<10} " + (f"error: {r['error']}" if r.get("error") else r.get("skipped", f"{r.get('seconds', 0):.0f} s, {r.get('masks', 0)} masks, {r.get('pending', 0)} checks to confirm")), flush=True))
    s = rep["summary"]
    print(f"{s['processed']} processed, {s['skipped']} skipped, {s['failed']} failed; report: {Path(a.work) / 'batch_report.json'}")
    return 1 if s["failed"] else 0


def _cmd_params_export(a) -> int:
    from .pipeline.group import GroupSession
    from .project import Project
    g = GroupSession(Project(a.records, a.work))
    if not len(g):
        print("no processable records in this work folder", file=sys.stderr)
        return 2
    g.export_params(a.out, a.by)
    print(f"parameter table of {len(g)} records saved to {a.out}")
    return 0


def parse_size(text: str) -> tuple[int, int]:
    """'1280x800' -> (1280, 800); anything else is an argument error."""
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"size must look like 1280x800, got {text!r}") from None
    if not (640 <= w <= 7680 and 400 <= h <= 4320):
        raise argparse.ArgumentTypeError("size must be between 640x400 and 7680x4320")
    return w, h


def _cmd_app(a) -> int:  # pragma: no cover - needs a display
    import os

    from .ui.app import open_app
    from pathlib import Path as _P
    records = a.record or str(_P(a.work) / "records")  # without a folder: an empty project whose records come from "import NKT folder"
    app, view, *_ = open_app(records, a.work, size=a.size, operator=a.operator, import_folder=a.import_folder or "", gpu=a.gpu, branch=a.branch)
    ms = os.environ.get("EEGSTUDIO_AUTOCLOSE_MS")  # for launcher self-tests: close the window by itself
    if ms:
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(int(ms), app.quit)
    code = app.exec()
    view._keep[5].wait_idle(5000)
    return code


def _cmd_seeg_app(a) -> int:  # pragma: no cover - needs a display
    """The application's one window, with the sEEG branch chosen (EEG and sEEG are side by side in it; this is the old command's name for it)."""
    import os
    from pathlib import Path as _P

    from .ui.app import open_app
    records = str(_P(a.work) / "records")
    app, view, *_ = open_app(records, a.work, size=a.size, operator=a.operator, gpu=a.gpu, branch="seeg")
    ms = os.environ.get("EEGSTUDIO_AUTOCLOSE_MS")  # for launcher self-tests: close the window by itself
    if ms:
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(int(ms), app.quit)
    code = app.exec()
    view._keep[5].wait_idle(5000)
    return code


def _cmd_export(a) -> int:
    from .export import export_records
    from .project import Project
    project = Project(a.records, a.work)
    ids = a.ids or [e.id for e in project.entries() if e.record_type in ("eeg_only", "seeg_with_scalp") and (a.stage == "raw" or project.open_session(e.id).has_result())]
    s = export_records(project, ids, a.out, a.format, doctor=not a.no_doctor, model=not a.no_model, masks=not a.no_masks, operator=a.by,
                       progress=lambda f, m: print(f"\r{f * 100:5.1f} %  {m}", end="", flush=True), channels=a.channels, stage=a.stage)
    print()
    for r in s["records"]:
        print(f"{r['id']}  {', '.join(r['files'])}  {r['bytes'] / 2 ** 20:.0f} MB  {r['seizure_status']}  {r['final_segments']} final segment(s)"
              + ("" if not r.get("channels_without_gain") else f"  left out (no gain): {', '.join(r['channels_without_gain'])}"))
    for r in s["skipped"]:
        print(f"{r['id']}  skipped: {r['reason']}")
    print(f"labels.csv and export.json in {a.out}")
    return 0


def _cmd_export_merged(a) -> int:
    from .export_merged import FILE_FORMATS, FORMS, export_merged  # noqa: F401
    from .project import Project
    from .recordings import list_recordings
    from .seeg.prep import wired_sessions
    from .seeg.record import SeegRecord
    from .ui.app import make_store
    work = Path(a.work)
    project = Project(a.records, work)
    recs = {r.id: r for r in list_recordings(work, records_dir=a.records, seeg_dir=work / "records_seeg")}
    srecs = {rid: SeegRecord(r.seeg_dir) for rid, r in recs.items() if r.on("seeg") and r.seeg_dir is not None}
    wired = wired_sessions(work, work / "records_seeg", list(srecs.values()), a.by)  # (as the step page has them: the patient's table, the assessment's stretches)
    entries = {rid: (rec, wired[rec.id]) for rid, rec in srecs.items()}
    ids = a.ids or [rid for rid, r in recs.items()
                    if (r.on("eeg") and project.open_session(rid).has_result()) or (rid in entries and entries[rid][1].result_info() is not None)]
    s = export_merged(a.out, ids, project=project, make_store=make_store, recordings=recs, seeg_entries=entries, form=a.form, file_format=a.format, doctor=not a.no_doctor,
                      model=not a.no_model, masks=not a.no_masks, stim=not a.no_stim, signals=tuple(a.signals), operator=a.by,
                      progress=lambda f, m: print(f"\r{f * 100:5.1f} %  {m}", end="", flush=True))
    print()
    for r in s["records"]:
        print(f"{r['id']}  {'+'.join(r['branches'])}  {'same clock' if r['shared_clock'] else 'NOT declared aligned'}  " + "; ".join(f"{k}: {', '.join(v)}" for k, v in r["files"].items()))
    for r in s["skipped"]:
        print(f"{r['id']}  skipped ({r['branch']}): {r['reason']}")
    print(f"labels.csv and export.json in {a.out}")
    return 0


def _cmd_start(a) -> int:  # pragma: no cover - opens a window
    from .launch import start
    return start(a.work, operator=a.operator, size=a.size, gpu=a.gpu)


def _cmd_selfcheck(a) -> int:
    from .launch import main_selfcheck
    return main_selfcheck(run_model=not a.no_run)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="eegstudio")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ingest-survey", help="read headers/sidecars of all .EEG files below ROOT and propose channel classes")
    s.add_argument("root")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=_cmd_survey)
    c = sub.add_parser("ingest-confirm", help="record a person's confirmation of channel layouts in the plan")
    c.add_argument("plan")
    c.add_argument("--by", required=True, help="name of the person confirming")
    c.add_argument("--layout", action="append", help="layout fingerprint (repeatable)")
    c.add_argument("--all-defaults", action="store_true", help="explicitly accept the automatic proposal for every unconfirmed layout")
    c.add_argument("--include-aux", action="append", help="aux channel to copy with the scalp signal, e.g. EKG (with --layout)")
    c.add_argument("--branches", nargs="+", choices=["eeg", "seeg"], help="which branches take the layout(s): eeg (scalp leads), seeg (contacts), or both")
    c.add_argument("--include-aux-seeg", action="append", help="aux channel to copy with the contacts, e.g. EKG (the sEEG branch's own choice)")
    c.set_defaults(fn=_cmd_confirm)
    e = sub.add_parser("ingest-extract", help="copy the scalp channels of confirmed layouts (sEEG is registered, not copied)")
    e.add_argument("plan")
    e.add_argument("--out", required=True, help="folder of the EEG branch's records")
    e.add_argument("--out-seeg", help="folder of the sEEG branch's records (layouts confirmed with --branches seeg are extracted there)")
    e.add_argument("--only", nargs="*")
    e.add_argument("--no-verify", action="store_true")
    e.set_defaults(fn=_cmd_extract)
    fg = sub.add_parser("ingest-fix-gain", help="correct uv_per_count of records extracted with the old gain rule (needs the folder with the source .EEG files)")
    fg.add_argument("records", help="the folder of extracted records")
    fg.add_argument("--source-root", required=True, help="a folder below which the source .EEG files of these records can be found")
    fg.add_argument("--dry-run", action="store_true")
    fg.set_defaults(fn=_cmd_fix_gain)
    g = sub.add_parser("ingest-legacy", help="summarise a legacy raw package (read-only)")
    g.add_argument("package")
    g.set_defaults(fn=_cmd_legacy)
    r = sub.add_parser("process", help="run the preprocessing pipeline on a scalp record folder or a legacy NPZ")
    r.add_argument("record")
    r.add_argument("--out", required=True)
    r.add_argument("--reference", choices=["preserve", "average", "robust", "bipolar"], default="preserve")
    r.add_argument("--bipolar-preset", choices=["banana", "tcp"], default="banana", help="--reference bipolar: the 18 pairs of the double banana, or the 22 TCP pairs (needs A1/A2)")
    r.add_argument("--bipolar-pairs", default="", help='--reference bipolar: your own pairs, e.g. "Fp1-F3,F3-C3" (the first electrode minus the second); replaces the preset')
    r.add_argument("--asr", action="store_true")
    r.add_argument("--interpolate", action="store_true")
    r.add_argument("--channels", choices=["core19", "all"], default="core19")
    r.set_defaults(fn=_cmd_process)
    ab = sub.add_parser("ablate", help="run pipeline variants (methods and step order) on a window of a record and write a comparison report")
    ab.add_argument("record")
    ab.add_argument("--out", required=True)
    ab.add_argument("--start", type=float, default=0.0, help="window start, seconds")
    ab.add_argument("--seconds", type=float, default=600.0)
    ab.add_argument("--event", action="append", help="event window 'start,end' in seconds from the window start (repeatable); only used to place the retention windows")
    ab.add_argument("--variants", help="comma separated preset names (default: all; 'plain' is the reference)")
    ab.set_defaults(fn=_cmd_ablate)
    sc = sub.add_parser("scan", help="run a detector (EventNet | DINO-EEG) over a record or a span; results are cached and resumable")
    sc.add_argument("record")
    sc.add_argument("--detector", choices=["EventNet", "DINO-EEG"], required=True)
    sc.add_argument("--cache", required=True)
    sc.add_argument("--masks", help="fitted.json of a processing result (hard masks are applied to the detector input)")
    sc.add_argument("--start", type=float, default=0.0)
    sc.add_argument("--end", type=float)
    sc.add_argument("--chunk", type=float, default=1200.0)
    sc.add_argument("--threshold", type=float)
    sc.add_argument("--min-channels", type=int, default=0)
    sc.set_defaults(fn=_cmd_scan)
    pj = sub.add_parser("project", help="list the extracted records of a folder (EEG and sEEG-file scalp records together) with their processing state")
    pj.add_argument("records")
    pj.add_argument("--work", required=True)
    pj.add_argument("--type", choices=["eeg_only", "seeg_with_scalp", "seeg_only"])
    pj.set_defaults(fn=_cmd_project)
    bt = sub.add_parser("batch", help="process many records at once (any mix of types); resumable: records with a fresh result are skipped")
    bt.add_argument("records")
    bt.add_argument("--work", required=True)
    bt.add_argument("--type", choices=["eeg_only", "seeg_with_scalp"])
    bt.add_argument("--ids", nargs="*")
    bt.add_argument("--force", action="store_true", help="process again even when the result is fresh")
    bt.add_argument("--jobs", type=int, default=1, help="records processed in parallel (processes)")
    bt.add_argument("--params", help="parameter file (from the window's 参数 > 导出参数, or params-export): used for every record")
    bt.set_defaults(fn=_cmd_batch)
    pe = sub.add_parser("params-export", help="save the parameter table of a work folder as a file (to import elsewhere)")
    pe.add_argument("records")
    pe.add_argument("--work", required=True)
    pe.add_argument("--out", required=True)
    pe.add_argument("--by", default="")
    pe.set_defaults(fn=_cmd_params_export)
    ap = sub.add_parser("app", help="open the application window: one record folder, or a folder of records (project)")
    ap.add_argument("record", nargs="?", help="a record folder, or a folder that contains many records (default: <work>/records, filled by importing an NKT folder in the window)")
    ap.add_argument("--work", required=True, help="work folder for parameters, results and confirmations")
    ap.add_argument("--operator", default="", help="name recorded with every decision (can also be typed in the window)")
    ap.add_argument("--import-folder", help="NKT folder to put into the import field of the records page (it is only filled in, nothing is scanned)")
    ap.add_argument("--size", type=parse_size, default=(1280, 800), help="window size, e.g. 1280x800")
    ap.add_argument("--gpu", default=None, help="graphics adapter: 'auto' (the discrete GPU if any) or its number (see the records page); default: the saved choice")
    ap.add_argument("--branch", choices=["eeg", "seeg"], default=None, help="the branch the pages show at the start (default: EEG; sEEG when the recording has only contacts)")
    ap.set_defaults(fn=_cmd_app)
    sa = sub.add_parser("seeg-app", help="open the application's window with the sEEG branch chosen (EEG and sEEG are side by side in one window; same as `app`)")
    sa.add_argument("--work", required=True, help="the work folder: the EEG records are in <work>/records, the sEEG records in <work>/records_seeg, sEEG parameters and results in <work>/seeg")
    sa.add_argument("--records", help="(not used: the sEEG records are in <work>/records_seeg, the EEG ones in <work>/records)")
    sa.add_argument("--operator", default="")
    sa.add_argument("--size", type=parse_size, default=(1400, 860))
    sa.add_argument("--gpu", default=None)
    sa.set_defaults(fn=_cmd_seeg_app)
    ex = sub.add_parser("export", help="export the final signal (or, --stage raw, the signal as imported) of the records (EDF+ or NPZ) with their labels, a labels.csv and an export.json")
    ex.add_argument("records", help="the folder of extracted records")
    ex.add_argument("--work", required=True)
    ex.add_argument("--out", required=True, help="folder to write into")
    ex.add_argument("--format", choices=("edf", "npz"), default="edf")
    ex.add_argument("--stage", choices=("final", "raw"), default="final",
                    help="final: the processed result (default); raw: the signal as the import extracted it (ADC counts x gain, no processing; no result needed, no masks)")
    ex.add_argument("--ids", nargs="*", help="only these records (default: every record that has a result; with --stage raw every record)")
    ex.add_argument("--channels", nargs="*", help="only these rows (any case; default: all)")
    ex.add_argument("--no-doctor", action="store_true", help="leave out the doctor's seizure starts / ends")
    ex.add_argument("--no-model", action="store_true", help="leave out the model's labels")
    ex.add_argument("--no-masks", action="store_true", help="leave out the quality masks")
    ex.add_argument("--by", default="", help="name written into export.json")
    ex.set_defaults(fn=_cmd_export)
    em = sub.add_parser("export-merged", help="export the EEG and the sEEG branch of the same recordings together (one label set, an alignment manifest in export.json)")
    em.add_argument("records", help="the folder of extracted records (EEG branch)")
    em.add_argument("--work", required=True, help="the work folder (also holds records_seeg and seeg)")
    em.add_argument("--out", required=True, help="folder to write into")
    em.add_argument("--form", choices=("files", "folders", "npz_single", "edf_single"), default="files",
                    help="files: <id>_eeg / <id>_seeg files (default); folders: eeg/ and seeg/; npz_single: one NPZ per recording; edf_single: one multi-rate EDF+ per recording")
    em.add_argument("--format", choices=("edf", "npz"), default="edf", help="file format of the files / folders forms")
    em.add_argument("--ids", nargs="*", help="only these recordings (default: every recording that has a result in a branch)")
    em.add_argument("--signals", nargs="+", choices=("main", "hfo"), default=["main", "hfo"], help="the sEEG signal sets")
    em.add_argument("--no-doctor", action="store_true")
    em.add_argument("--no-model", action="store_true")
    em.add_argument("--no-masks", action="store_true")
    em.add_argument("--no-stim", action="store_true")
    em.add_argument("--by", default="", help="name written into export.json")
    em.set_defaults(fn=_cmd_export_merged)
    st = sub.add_parser("start", help="open the application on the last work folder used (or a default one in the user folder); what the packaged EEGStudio.cmd runs")
    st.add_argument("--work", default=None, help="this work folder instead (created if missing)")
    st.add_argument("--operator", default="", help="name recorded with every decision (can also be typed in the window)")
    st.add_argument("--size", type=parse_size, default=(1400, 860), help="window size, e.g. 1400x860")
    st.add_argument("--gpu", default=None, help="graphics adapter: 'auto' or its number; default: the saved choice")
    st.set_defaults(fn=_cmd_start)
    sc2 = sub.add_parser("selfcheck", help="check the installation: runtime, graphics adapters, detector environment (torch, CUDA), models, and a real EventNet run")
    sc2.add_argument("--no-run", action="store_true", help="do not run EventNet (only check that the files are there)")
    sc2.set_defaults(fn=_cmd_selfcheck)
    from .seeg.cli_cmds import add_parsers
    add_parsers(sub)  # the sEEG branch's commands (seeg-*)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
