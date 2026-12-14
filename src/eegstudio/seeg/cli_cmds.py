"""Command-line commands of the sEEG branch (registered in ``eegstudio.cli``): list, quality, remove/restore, process, export."""
from __future__ import annotations

import sys
from pathlib import Path

from .montage import MontageSpec
from .process import ProcessParams, apply_preset
from .record import SeegRecord, list_records
from .session import DecisionError, SeegSession

MONTAGES = {"laplacian": MontageSpec("laplacian"), "monopolar": MontageSpec("monopolar"), "bipolar": MontageSpec("bipolar"), "average-shaft": MontageSpec("average", "shaft"),
            "average-global": MontageSpec("average", "global")}


def open_session(record_dir: str, work_root: str, operator: str = "") -> SeegSession:
    """The record's session as its patient's timeline wires it (the step page's table, the assessment's stretches, the confirmed removals): the command line sees
    what the window does. A record in no patient's timeline (the sEEG branch off for it) gets a plain session."""
    from .prep import wired_session
    rec = SeegRecord(record_dir)
    return wired_session(work_root, Path(record_dir).resolve().parent, rec, operator)


def _sessions(dirs: list, work_root: str) -> dict:
    from .prep import wired_sessions
    recs = [SeegRecord(d) for d in dirs]
    by_dir: dict = {}
    for r in recs:  # (one patient's session per records folder)
        by_dir.setdefault(Path(r.path).resolve().parent, []).append(r)
    out = {}
    for parent, rs in by_dir.items():
        out.update({rid: (next(r for r in rs if r.id == rid), s) for rid, s in wired_sessions(work_root, parent, rs).items()})
    return out


def cmd_list(a) -> int:
    dirs = list_records(a.records)
    if not dirs:
        print("no sEEG records here", file=sys.stderr)
        return 1
    print(f"{'id':12s} {'fs':>6s} {'h':>6s} {'contacts':>8s} {'shafts':>6s} {'stim':>5s}  quality   result    removed")
    wired = _sessions(dirs, a.work) if a.work else {}
    for d in dirs:
        rec = SeegRecord(d)
        ses = wired[rec.id][1] if a.work else None
        print(f"{rec.id:12s} {rec.fs:6.0f} {rec.duration / 3600:6.2f} {len(rec.contacts):8d} {len(rec.shafts):6d} {rec.meta.get('stim', {}).get('total', 0):5d}  "
              f"{ses.quality_state() if ses else '-':8s}  {ses.result_state() if ses else '-':8s}  {len(ses.removed) if ses else '-'}")
    return 0


def cmd_quality(a) -> int:
    ses = open_session(a.record, a.work)
    ses.compute_quality(progress=(lambda f: print(f"\r  {f * 100:5.1f}%", end="", flush=True)) if not a.quiet else None)
    print()
    if ses.group is not None and ses.group.assessment(compute=True) is None:  # (on a patient's timeline: its assessment once every record has its aids)
        print("note: the patient's assessment (step ②) needs the aids of all its records: " + ", ".join(r for r, v in ses.group.aids_state().items() if v != "fresh"))
    q = ses.quality()
    print(f"{'contact':9s} {'score':>5s} {'std':>8s} {'nbcorr':>7s} {'line50':>7s} {'slope':>6s} {'hf dB':>6s} {'rail%':>6s} {'flat%':>6s}  flagged")
    for r in q.table()[: a.top]:
        print(f"{r['contact']:9s} {r['score']:5d} {r['m_std']:8.1f} {r['m_nbcorr']:7.2f} {r['m_line50']:7.1f} {r['m_slope']:6.2f} {r['m_hf']:6.1f} "
              f"{q.rows[r['contact']]['hard']['rail'] * 100:6.2f} {q.rows[r['contact']]['hard']['flat'] * 100:6.2f}  {','.join(r['persistent'] + r['hard'])}")
    return 0


def cmd_remove(a) -> int:
    ses = open_session(a.record, a.work, a.operator)
    g = ses.group
    try:
        if g is not None:  # (on a patient's timeline: the record's own exception, in force at once; the step page asks to confirm step ③ again)
            done = g.remove_in_record(ses.record.id, a.contacts, a.operator, a.note, restore=a.restore)
        else:
            done = ses.restore(a.contacts, a.note) if a.restore else ses.remove(a.contacts, a.note)
    except DecisionError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(("restored " if a.restore else "removed ") + (", ".join(done) or "nothing (no change)") + f"; result is now {ses.result_state()}"
          + ("; kept as this record's exception on the patient's timeline (step ③ of the step page)" if g is not None and done else ""))
    return 0


def cmd_process(a) -> int:
    ses = open_session(a.record, a.work, a.operator)
    p = ProcessParams(montage=MONTAGES[a.montage])
    if a.preset:  # the preset's filters, band, sampling and S2 choices; the options given explicitly win over it
        p = apply_preset(p, a.preset)
    p.highpass_hz, p.lowpass_hz, p.out_fs, p.notch_hz, p.notch_harmonics = a.highpass, a.lowpass, a.out_fs, a.notch, a.notch_harmonics
    for key, val in (("main_filter", a.filter), ("hfo_filter", a.hfo_filter), ("stim_handling", a.stim_handling), ("stim_scope", a.stim_scope), ("bad_handling", a.bad_handling)):
        if val:
            setattr(p, key, val)
    if a.hfo:
        p.hfo_enabled = True
        if a.hfo in ("ripple", "fast_ripple"):
            p.hfo_preset = a.hfo
        else:
            lo, hi = (float(x) for x in a.hfo.split("-"))
            p.hfo_preset, p.hfo_band = "custom", (lo, hi)
    problems = ses.set_params(p)
    if problems:
        print("refused: " + "; ".join(problems), file=sys.stderr)
        return 2
    res = ses.run(progress=(lambda f: print(f"\r  {f * 100:5.1f}%", end="", flush=True)) if not a.quiet else None)
    print()
    print(f"{len(res['rows'])} rows, main {res['main']['fs']:g} Hz x {res['main']['samples']} samples" + (f", HFO {res['hfo']['out_fs']:g} Hz" if res["hfo"] else "")
          + f", {res['seconds']} s; removed {res['left_out'] or 'none'}; reference: {res['montage']}")
    if res["dropped"]:
        print("no row for: " + "; ".join(res["dropped"][:6]) + (" ..." if len(res["dropped"]) > 6 else ""))
    return 0


def cmd_marks(a) -> int:
    from . import marks as mk
    ses = open_session(a.record, a.work, a.operator)
    ms = ses.marks()
    if ses.quality_state() == "none" or ses.quality().marks() is None:
        print("note: only the stimulation is marked; run seeg-quality first for the saturation and flat stretches")
    for reason, d in mk.counts(ms).items():
        print(f"{reason:11s} {d['marks']:5d} stretches  {d['contacts']:4d} contacts  {d['seconds']:9.1f} s")
    if a.list:
        for m in sorted(ms, key=lambda m: (m["start"], m["channel"]))[:a.list]:
            print(f"  {m['channel']:8s} {m['start']:10.2f} - {m['end']:10.2f} s  {m['reason']}")
    p = ses.params
    if p.stim_handling != "keep" or p.bad_handling != "keep":
        iv = ses.intervals()
        print(f"S2 would bridge {sum(len(v) for v in iv.values())} stretches on {len(iv)} contacts ({p.stim_handling} stimulation, reach {p.stim_scope}; {p.bad_handling} others)")
    return 0


def cmd_export(a) -> int:
    import shutil

    from .export import export_combined, export_records
    dirs = list_records(a.records)
    if a.ids:
        dirs = [d for d in dirs if d.name in set(a.ids)]
    if not dirs:
        print("no sEEG records to export", file=sys.stderr)
        return 1
    wired = _sessions(dirs, a.work)
    entries = [wired[SeegRecord(d).id] for d in dirs]
    out = Path(a.out)
    target = out / "seeg" if a.eeg_export else out
    summary = export_records(entries, target, a.format, signals=tuple(a.signals), doctor=not a.no_doctor, masks=not a.no_masks, stim=not a.no_stim, operator=a.operator,
                             channels=a.channels, stage=a.stage)
    print(f"exported {len(summary['records'])} record(s) to {target}; skipped {[(x['id'], x['reason']) for x in summary['skipped']] or 'none'}")
    if a.eeg_export:
        eeg_target = out / "eeg"
        if eeg_target.exists():
            shutil.rmtree(eeg_target)
        shutil.copytree(a.eeg_export, eeg_target)
        export_combined(out, eeg_summary_dir=eeg_target, seeg_summary_dir=target)
        print(f"combined with the EEG export {a.eeg_export}: {out / 'export.json'}, {out / 'labels.csv'}")
    return 0


def add_parsers(sub) -> None:
    ls = sub.add_parser("seeg-list", help="list the sEEG records of a folder (and their state in a work folder)")
    ls.add_argument("records")
    ls.add_argument("--work")
    ls.set_defaults(fn=cmd_list)
    q = sub.add_parser("seeg-quality", help="aids for judging contacts: per-contact numbers and the spectrogram wall of one record (evidence, not a verdict)")
    q.add_argument("record")
    q.add_argument("--work", required=True, help="work root (the session of the record is <work>/seeg/<id>)")
    q.add_argument("--top", type=int, default=20)
    q.add_argument("--quiet", action="store_true")
    q.set_defaults(fn=cmd_quality)
    r = sub.add_parser("seeg-remove", help="take contacts out of a record for the whole record (a person's decision: needs --operator), or put them back")
    r.add_argument("record")
    r.add_argument("--work", required=True)
    r.add_argument("--operator", required=True)
    r.add_argument("--contacts", nargs="+", required=True)
    r.add_argument("--note", default="")
    r.add_argument("--restore", action="store_true")
    r.set_defaults(fn=cmd_remove)
    mk_ = sub.add_parser("seeg-marks", help="S1: count (and list) the marked stretches of a record: stimulation, saturation, flat, the person's own")
    mk_.add_argument("record")
    mk_.add_argument("--work", required=True)
    mk_.add_argument("--operator", default="")
    mk_.add_argument("--list", type=int, default=0, help="also list the first N stretches")
    mk_.set_defaults(fn=cmd_marks)
    pr = sub.add_parser("seeg-process", help="run the sEEG chain on a record: main band (+ HFO band) and the chosen reference")
    pr.add_argument("record")
    pr.add_argument("--work", required=True)
    pr.add_argument("--operator", default="")
    pr.add_argument("--montage", choices=sorted(MONTAGES), default="bipolar")
    pr.add_argument("--highpass", type=float, default=0.5)
    pr.add_argument("--lowpass", type=float, default=120.0)
    pr.add_argument("--out-fs", type=float, default=500.0)
    pr.add_argument("--notch", type=float, default=None, help="notch frequency (off by default; the contacts of the 5-6 data carry no line)")
    pr.add_argument("--notch-harmonics", action="store_true")
    pr.add_argument("--hfo", help="also the HFO band, stored: ripple | fast_ripple | LO-HI (Hz, custom)")
    pr.add_argument("--preset", choices=["causal", "retro"], help="start from a preset of defaults (causal: IIR + causal HFO FIR; retro: linear-phase FIR + aligned HFO FIR); the options below then change single choices")
    pr.add_argument("--filter", choices=["iir", "iir_zp", "fir"], help="main band: causal Butterworth | zero-phase Butterworth (non-causal) | linear-phase FIR (non-causal); default iir")
    pr.add_argument("--hfo-filter", choices=["fir", "fir_causal", "iir_zp", "iir"], help="HFO band: aligned FIR (non-causal) | FIR with its delay kept (causal) | zero-phase Butterworth (non-causal) | Butterworth (causal)")
    pr.add_argument("--stim-handling", choices=["keep", "zero", "hold", "neighbours", "linear"], help="S2, stimulation marks: keep (only marked), zero, hold the last value, neighbours (shaft neighbours), linear (a straight line); default keep")
    pr.add_argument("--stim-scope", choices=["marked", "near2", "all"], help="which contacts a treated stimulation reaches: those marked, + same shaft within 2, all; default marked")
    pr.add_argument("--bad-handling", choices=["keep", "zero", "hold", "neighbours", "linear"], help="S2, the other marks (saturation, flat, the person's own); default keep")
    pr.add_argument("--quiet", action="store_true")
    pr.set_defaults(fn=cmd_process)
    ex = sub.add_parser("seeg-export", help="export processed sEEG records (EDF+ / NPZ) with labels, stimulation marks and masks; --eeg-export merges an EEG export folder")
    ex.add_argument("records")
    ex.add_argument("--work", required=True)
    ex.add_argument("--out", required=True)
    ex.add_argument("--format", choices=["edf", "npz"], default="edf")
    ex.add_argument("--ids", nargs="*")
    ex.add_argument("--stage", choices=["final", "raw"], default="final",
                    help="final: the stored results (default); raw: every contact and aux row as the import extracted it (ADC counts x gain; no result needed; no masks)")
    ex.add_argument("--signals", nargs="+", choices=["main", "hfo"], default=["main", "hfo"], help="the result's signal sets (stage final only)")
    ex.add_argument("--channels", nargs="*", help="only these rows of the result (names as in the viewer)")
    ex.add_argument("--no-doctor", action="store_true")
    ex.add_argument("--no-masks", action="store_true")
    ex.add_argument("--no-stim", action="store_true")
    ex.add_argument("--operator", default="")
    ex.add_argument("--eeg-export", help="folder of an EEG branch export (eegstudio export): copied to <out>/eeg and merged with this one in <out>")
    ex.set_defaults(fn=cmd_export)
