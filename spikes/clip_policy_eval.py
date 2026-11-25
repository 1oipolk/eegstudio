"""Does the clip policy matter for the detectors? The reviewed seizures of d-example P1 / P3 (read only), SzCORE-style event scoring, with the first-round masks of
four conditions as what the model is blinded by (NaN):

    none          no masks at all (the P7 baseline)
    window        the old clip rule: a 2 s window with >= 1 % of its samples at the level, + the decision hold
    sample-zero   clipping sample by sample, masked (the new default)
    sample-flag   clipping sample by sample, only flagged: the model sees the clipped signal
    episode       whole-head clipping is an all-channel episode (suspect, signal kept) the model reads nothing in (NaN); single channels' clipping is masked  (A + C)
    episode-A     the same, but the model reads the signal inside the episodes (A only)

    .venv/Scripts/python.exe -X utf8 -u spikes/clip_policy_eval.py <detector> [<condition> ...]     (detector: EventNet | DINO-EEG)    -> out/clip_eval/<detector>.md

The records are those of ``spikes/p7_evaluate.py`` (every record with a reviewed event + 2 without per patient). The masks are the quality round's own
(``fit_qc``) as ``fitted.json``-style files; the scan reads the raw record with them (the same input as S8 "raw"). Also printed per condition: how much of the
reference seizures is masked.
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.compat.legacy_package import LegacyPackage  # noqa: E402
from eegstudio.detectors import evaluate as ev  # noqa: E402
from eegstudio.detectors.registry import make_detector, run_job  # noqa: E402
from eegstudio.detectors.scan import load_cached  # noqa: E402
from eegstudio.ingest.channels import CORE_19  # noqa: E402
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402
from eegstudio.pipeline import mask_share  # noqa: E402
from eegstudio.pipeline.config import make_config  # noqa: E402
from eegstudio.pipeline.runner import adc_limits, fit_qc  # noqa: E402

D = ROOT.parent / "d-example" / "NPZ"
OUT = ROOT / "out" / "clip_eval"
CONDITIONS = {"none": None, "window": dict(clip_per_sample=False), "sample-zero": dict(clip_per_sample=True), "sample-flag": dict(common_mode_enabled=False, clip_policy="flag"),
              "episode": dict(), "episode-A": dict(clip_episode_blind=False)}
SETTINGS = {"EventNet": [(0.30, 0), (0.44, 0)], "DINO-EEG": [(0.30, 1), (0.37, 1), (0.37, 3)]}
DET = sys.argv[1]
WANT = sys.argv[2:] or list(CONDITIONS)


def records(extra_negative=2):
    out = []
    for name in ("P1", "P3"):
        pkg = LegacyPackage(D / name)
        evs = [e for e in pkg.events if e.status == "accept"]
        with_events, without = [], []
        for r in pkg.records:
            mine = [(e.onset - r.start, (e.offset - r.start) if e.offset is not None else e.onset - r.start + 60.0, e.offset is None) for e in evs if r.start <= e.onset < r.start + r.duration]
            (with_events if mine else without).append((r, mine))
        out += [(name, r, mine) for r, mine in with_events + [x for x in without if x[0].duration > 3600][:extra_negative]]
    return out


def quality(rec, q, path):
    """The first round's masks of a record under the quality parameters ``q`` (cached as a file next to the results)."""
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    names = [n for n in CORE_19 if n in rec.names]
    gains = [c.gain for n in names for c in rec.channels if c.name == n]
    cfg = make_config(names, quality=q)
    fit = fit_qc(lambda a, b: rec.read_uv(a, b, names).astype(np.float64), rec.samples, int(rec.fs), names, cfg, adc_limits(gains))
    data = dict(names=names, masks=fit.masks, flags=fit.flags, clip=fit.clip)  # (the scan reads masks AND flags: the flags blind only where they say so)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def main():
    recs = records()
    det = make_detector(DET)
    (OUT / DET).mkdir(parents=True, exist_ok=True)
    lines = [f"# 限幅策略对 {DET} 的影响（P1/P3 已审核发作，{len(recs)} 条记录，参考事件 {sum(len(m) for _, _, m in recs)} 个）", "",
             "| 条件 | 阈值/最少通道 | TP | FP | FN | 灵敏度 | 精确率 | F1 | 误报/24 h | 参考发作里被掩码 % | 参考发作里只标记 % | 掩码占全部时间 % |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for cond in WANT:
        q = CONDITIONS[cond]
        folder = OUT / "masks" / cond
        folder.mkdir(parents=True, exist_ok=True)
        scans, inside, inside_f, overall = {}, [], [], []
        t = time.time()
        for i, (pkg, r, mine) in enumerate(recs):
            rec = RawNpz(r.npz)
            mpath = None
            if q is not None:
                mpath = folder / f"{pkg}_{r.id[:8]}.json"
                data = quality(rec, q, mpath)
                idx = mask_share.index_of(dict(names=data["names"], masks=data["masks"], flags=data["flags"]))
                overall.append(mask_share.stretch(idx, 0.0, rec.duration)["masked"])
                inside += [mask_share.stretch(idx, a, b)["masked"] for a, b, _ in mine]
                inside_f += [mask_share.stretch(idx, a, b)["flagged"] for a, b, _ in mine]
            job = dict(detector=DET, params={}, record=str(r.npz), kind="npz", masks=str(mpath) if mpath else None, a=0.0, b=None, cache=str(OUT / DET / "cache" / cond), chunk_s=1200.0)
            res = run_job(job)
            scans[(pkg, r.id)] = load_cached(res["folder"])
            print(f"  {DET} {cond} {i + 1}/{len(recs)} {pkg} {r.id[:8]}  ({time.time() - t:.0f} s)", flush=True)
        for thr, minch in SETTINGS[DET]:
            total = ev.Score()
            for pkg, r, mine in recs:
                events = scans[(pkg, r.id)].events(det, thr, minch)
                total = total.add(ev.score_events([(a, b) for a, b, _ in mine], [(e.start, e.end) for e in events], r.duration))
            s = total.as_dict()
            f = lambda x, d=2: "—" if x != x else f"{x:.{d}f}"
            lines.append(f"| {cond} | {thr}/min{minch} | {s['tp']} | {s['fp']} | {s['fn']} | {f(s['sensitivity'])} | {f(s['precision'])} | {f(s['f1'])} | {f(s['fp_per_24h'], 1)} | "
                         f"{'—' if not inside else f'{100 * np.mean(inside):.1f}'} | {'—' if not inside_f else f'{100 * np.mean(inside_f):.1f}'} | {'—' if not overall else f'{100 * np.mean(overall):.2f}'} |")
        (OUT / f"{DET}.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
