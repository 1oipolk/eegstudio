"""P7 evaluation of the detectors on the reviewed seizures of d-example P1 / P3 (read-only), SzCORE-style event scoring.

    .venv/Scripts/python.exe -X utf8 -u spikes/p7_evaluate.py [extra_negative_records_per_patient]    -> out/p7_eval/report.md, results.json

Records: every record that contains a reviewed event, plus a few records without any (for false alarms). References are the reviewed events with an end;
a reviewed start-only event counts as a 60 s reference (flagged). The labels of these packages are themselves uncertain (see the report), the numbers are a
sanity check of the interface and a first look, not a performance claim.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.compat.legacy_package import LegacyPackage  # noqa: E402
from eegstudio.detectors import evaluate as ev  # noqa: E402
from eegstudio.detectors.registry import make_detector, run_job  # noqa: E402
from eegstudio.detectors.scan import load_cached  # noqa: E402

D = ROOT.parent / "d-example" / "NPZ"
OUT = ROOT / "out" / "p7_eval"
CACHE = ROOT / "out" / "p7_cache"
EXTRA_NEG = int(sys.argv[1]) if len(sys.argv) > 1 else 2
SETTINGS = {"EventNet": [(0.30, 0), (0.44, 0), (0.60, 0)], "DINO-EEG": [(0.30, 1), (0.37, 1), (0.37, 3), (0.50, 3)]}


def records():
    out = []
    for name in ("P1", "P3"):
        pkg = LegacyPackage(D / name)
        evs = [e for e in pkg.events if e.status == "accept"]
        with_events, without = [], []
        for r in pkg.records:
            mine = [(e.onset - r.start, (e.offset - r.start) if e.offset is not None else e.onset - r.start + 60.0, e.offset is None) for e in evs if r.start <= e.onset < r.start + r.duration]
            (with_events if mine else without).append((r, mine))
        picked = with_events + [x for x in without if x[0].duration > 3600][:EXTRA_NEG]
        out += [(name, r, mine) for r, mine in picked]
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    recs = records()
    print(f"{len(recs)} records ({sum(1 for _, _, m in recs if m)} with reviewed events)", flush=True)
    results = {}
    for dname in ("EventNet", "DINO-EEG"):
        det = make_detector(dname)
        scans = {}
        t = time.time()
        for i, (pkg, r, mine) in enumerate(recs):
            job = dict(detector=dname, params={}, record=str(r.npz), kind="npz", masks=None, a=0.0, b=None, cache=str(CACHE), chunk_s=1200.0)
            res = run_job(job)
            scans[(pkg, r.id)] = load_cached(res["folder"])
            print(f"  {dname} {i + 1}/{len(recs)} {pkg} {r.id[:8]} {r.duration / 3600:.2f} h  ({time.time() - t:.0f} s)", flush=True)
        for thr, minch in SETTINGS[dname]:
            total = ev.Score()
            per = {}
            for (pkg, r, mine) in recs:
                events = scans[(pkg, r.id)].events(det, thr, minch)
                sc = ev.score_events([(a, b) for a, b, _ in mine], [(e.start, e.end) for e in events], r.duration)
                per[f"{pkg}:{r.id[:8]}"] = sc.as_dict() | dict(weak_refs=sum(1 for *_, w in mine if w), detections=len(events))
                total = total.add(sc)
            results[f"{dname}@{thr}/min{minch}"] = dict(total=total.as_dict(), per_record=per, delays=total.delays)
        results[f"{dname}@scan_time_s"] = time.time() - t
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    lines = ["# P7 本地评估（P1/P3 已审核发作，SzCORE 式事件评分）", "",
             f"记录 {len(recs)} 条（含已审核事件的全部记录 + 每名患者 {EXTRA_NEG} 条无事件记录）；参考事件 {sum(len(m) for _, _, m in recs)} 个。", "",
             "| 检测器 @ 阈值 / 最少通道 | TP | FP | FN | 灵敏度 | 精确率 | F1 | 误报/24 h | 起点延迟中位数 s |", "|---|---|---|---|---|---|---|---|---|"]
    for k, v in results.items():
        if not isinstance(v, dict):
            continue
        t = v["total"]
        f = lambda x, d=2: "—" if x != x else f"{x:.{d}f}"
        lines.append(f"| {k} | {t['tp']} | {t['fp']} | {t['fn']} | {f(t['sensitivity'])} | {f(t['precision'])} | {f(t['f1'])} | {f(t['fp_per_24h'], 1)} | {f(t['median_delay_s'], 0)} |")
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
