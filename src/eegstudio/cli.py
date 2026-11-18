"""Command line: ``eegstudio ingest-survey | ingest-confirm | ingest-extract | ingest-legacy | process``."""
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
            confirm_layout(plan, fp, by=a.by, include_aux=a.include_aux)
        n = len(a.layout)
    elif a.all_defaults:
        n = confirm_all_defaults(plan, by=a.by)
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
    res = extract_batch(plan, a.out, only=a.only, verify=not a.no_verify,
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
        cfg = make_config(names, processing=dict(reference=a.reference), repair=dict(asr=a.asr, interpolate=a.interpolate))
        t = time.time()
        res = run_record(lambda s, e: rec.read_uv(s, e, names).astype(np.float64), rec.samples, int(rec.fs), names, cfg, limits=limits,
                         progress=lambda f: print(f"\r  {f*100:5.1f}%", end="", flush=True))
        print()
    save_result(res, a.out)
    print(f"{len(names)} channels, {res.signal.shape[1]} output samples in {time.time()-t:.0f}s; causal={res.report['causal']}; "
          f"repaired seconds {res.report['seconds']}; QC masks {len(res.fitted.masks)}; saved to {a.out}")
    return 0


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
    c.set_defaults(fn=_cmd_confirm)
    e = sub.add_parser("ingest-extract", help="copy the scalp channels of confirmed layouts (sEEG is registered, not copied)")
    e.add_argument("plan")
    e.add_argument("--out", required=True)
    e.add_argument("--only", nargs="*")
    e.add_argument("--no-verify", action="store_true")
    e.set_defaults(fn=_cmd_extract)
    g = sub.add_parser("ingest-legacy", help="summarise a legacy raw package (read-only)")
    g.add_argument("package")
    g.set_defaults(fn=_cmd_legacy)
    r = sub.add_parser("process", help="run the preprocessing pipeline on a scalp record folder or a legacy NPZ")
    r.add_argument("record")
    r.add_argument("--out", required=True)
    r.add_argument("--reference", choices=["preserve", "average", "robust"], default="preserve")
    r.add_argument("--asr", action="store_true")
    r.add_argument("--interpolate", action="store_true")
    r.add_argument("--channels", choices=["core19", "all"], default="core19")
    r.set_defaults(fn=_cmd_process)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
