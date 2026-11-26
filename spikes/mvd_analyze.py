"""Model detections against the doctor's marks, with a loose match (read only).

    .venv/Scripts/python.exe -X utf8 spikes/mvd_analyze.py [<detector> ...]        (needs the scans of ``spikes/mvd_scan.py``)

Doctor side: what the application calls the doctor's candidates (``rules.doctor_candidates``): a paired start + end (a span), a start alone, an end alone. Their
words are the seizure words of the rules (onset / end categories); a mark whose text says "maybe / no" is ``uncertain``.
Model side: the events of a scan at a threshold (``Detector.events``: overlapping detections merged).
A model event MATCHES a doctor unit at tolerance tau when the gap between the two intervals is at most tau seconds (0 = they overlap; a single mark is an
interval of zero length). Reported per tolerance: the share of doctor units that have an event within tau (recall), the share of events that have a unit within
tau (precision, a LOWER bound: nobody labelled everything), and the share of the recorded time that lies within tau of some unit (what a detector that fires
at random would get as precision: the chance level).
"""
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.detectors.registry import make_detector  # noqa: E402
from eegstudio.detectors.scan import load_cached  # noqa: E402
from eegstudio.labels import rules as rl  # noqa: E402
from mvd_doctor_marks import CASES, load  # noqa: E402

OUT = ROOT / "out" / "model_vs_doctor"
TAUS = (0, 30, 120, 300, 600)
SETTINGS = {"EventNet": [(0.3, 0), (0.44, 0), (0.5, 0), (0.55, 0), (0.6, 0), (0.7, 0)], "DINO-EEG": [(0.3, 1), (0.37, 1), (0.37, 3), (0.5, 3), (0.7, 3)]}
DEFAULT = {"EventNet": (0.44, 0), "DINO-EEG": (0.37, 1)}
rules = rl.default_rules()


@dataclass
class Unit:
    case: str
    rid: str
    kind: str  # span | start | end
    a: float
    b: float
    text: str
    uncertain: bool


def merge_units(us: list, gap_s: float) -> list:
    """Units of one record that lie within ``gap_s`` seconds of one another become one unit from the first start to the last end (a train of marks is one episode:
    the doctor marked it again and again). A group of several is a span whatever its marks were; a unit that stands alone stays what it was."""
    out = []
    for u in sorted(us, key=lambda u: (u.a, u.b)):
        last = out[-1] if out else None
        if last is not None and u.a - last[0].b <= gap_s:
            first, n = last
            out[-1] = (Unit(first.case, first.rid, "span", first.a, max(first.b, u.b), first.text, first.uncertain or u.uncertain), n + 1)
        else:
            out.append((u, 1))
    return [Unit(u.case, u.rid, u.kind, u.a, u.b, u.text + (f" ×{n}" if n > 1 else ""), u.uncertain) for u, n in out]


def doctor_units(merge: float = 0.0) -> tuple[dict, dict]:
    """({(case, record): [Unit]}, {(case, record): duration in seconds}); with ``merge`` the units closer than that many seconds are one."""
    units, dur = {}, {}
    for case, d in CASES.items():
        for rid, meta, ev in load(d):
            duration = meta["samples"] / meta["fs"]
            dur[(case, rid)] = duration
            marks = rl.markers_from_log(ev.get("log", []), rules)
            cands = rl.doctor_candidates(marks, rules, [(0.0, duration)])
            units[(case, rid)] = [Unit(case, rid, c.kind, c.start if c.start is not None else c.end, c.end if c.end is not None else c.start, c.text, bool(c.uncertain)) for c in cands]
            if merge > 0:
                units[(case, rid)] = merge_units(units[(case, rid)], merge)
    return units, dur


def gap(a0, a1, b0, b1):
    """Distance between two intervals: 0 when they overlap."""
    return max(0.0, max(a0, b0) - min(a1, b1))


def coverage_share(units, duration, tau):
    """The part of [0, duration] within tau of some unit (a unit: anything with ``a`` and ``b``)."""
    iv = sorted((max(0.0, u.a - tau), min(duration, u.b + tau)) for u in units)
    total, last = 0.0, 0.0
    for a, b in iv:
        a = max(a, last)
        if b > a:
            total, last = total + b - a, b
    return total


def evaluate(detector: str, thr: float, minch: int, scans: dict, units: dict, dur: dict, only_certain: bool = False):
    det = make_detector(detector)
    rows = []  # per unit: (unit, nearest event gap, delay of that event's start)
    ev_hits = {t: [0, 0] for t in TAUS}  # hits, events
    cover = {t: 0.0 for t in TAUS}
    chance_units = {t: [] for t in TAUS}  # for every doctor unit: the share of ITS record that lies within tau of a model event (what a mark put anywhere would get)
    hours = 0.0
    events_by = {}
    for (case, rid), us in units.items():
        folder = scans.get(case, {}).get(rid)
        if folder is None:
            continue
        events = [(e.start, e.end, e.score) for e in det.events(load_cached(folder).detections, thr, minch)]
        events_by[(case, rid)] = events
        d = dur[(case, rid)]
        hours += d / 3600
        us = [u for u in us if not (only_certain and u.uncertain)]
        for u in us:
            best = min(((gap(u.a, u.b, s, e), s - u.a) for s, e, _ in events), default=(np.inf, np.nan))
            rows.append((u, best[0], best[1]))
        for s, e, _ in events:
            g = min((gap(u.a, u.b, s, e) for u in us), default=np.inf)
            for t in TAUS:
                ev_hits[t][0] += g <= t
                ev_hits[t][1] += 1
        span = [type("E", (), dict(a=s, b=e)) for s, e, _ in events]
        for t in TAUS:
            cover[t] += coverage_share(us, d, t)
            chance_units[t] += [coverage_share(span, d, t) / d] * len(us)
    total_h = hours
    out = dict(detector=detector, threshold=thr, min_channels=minch, hours=total_h, events=ev_hits[0][1], per24=ev_hits[0][1] / total_h * 24 if total_h else 0.0, units=len(rows))
    for t in TAUS:
        out[f"recall_{t}"] = float(np.mean([g <= t for _, g, _ in rows])) if rows else float("nan")
        out[f"precision_{t}"] = ev_hits[t][0] / ev_hits[t][1] if ev_hits[t][1] else float("nan")
        out[f"chance_{t}"] = cover[t] / (total_h * 3600) if total_h else float("nan")
        out[f"chance_recall_{t}"] = float(np.mean(chance_units[t])) if chance_units[t] else float("nan")
    return out, rows, events_by


def window_scores(detector: str, scans: dict, units: dict, dur: dict, tau: float, per_record: int = 30, seed: int = 0):
    """The best score the model gives within tau of every doctor unit, and the same for windows of the same kind put at random in the stretches of each record that are
    farther than 2 tau from every unit (no threshold: the detections of the scan, whose floor is low). Returns (unit scores with case, control scores with case)."""
    rng = np.random.default_rng(seed)
    pos, neg = [], []
    for (case, rid), us in units.items():
        folder = scans.get(case, {}).get(rid)
        if folder is None:
            continue
        dets = load_cached(folder).detections
        s = np.array([d.start for d in dets]), np.array([d.end for d in dets]), np.array([d.score for d in dets])

        def best(a, b):
            m = (s[0] <= b + tau) & (s[1] >= a - tau)
            return float(s[2][m].max()) if m.any() else 0.0

        for u in us:
            pos.append((case, best(u.a, u.b)))
        d = dur[(case, rid)]
        lengths = [max(u.b - u.a, 0.0) for u in us] or [0.0]
        tries = 0
        got = 0
        while got < per_record and tries < per_record * 20:
            tries += 1
            L = float(rng.choice(lengths))
            a = float(rng.uniform(0, max(d - L, 1.0)))
            if all(gap(u.a, u.b, a, a + L) > 2 * tau for u in us):
                neg.append((case, best(a, a + L)))
                got += 1
    return pos, neg


def auc(pos, neg):
    """P(a unit scores higher than a control), ties half (Mann-Whitney)."""
    p, n = np.array(pos), np.array(neg)
    if not len(p) or not len(n):
        return float("nan")
    return float(((p[:, None] > n[None, :]).mean() + 0.5 * (p[:, None] == n[None, :]).mean()))


def auc_ci(pos, neg, reps=300, seed=1):
    rng = np.random.default_rng(seed)
    p, n = np.array(pos), np.array(neg)
    if len(p) < 3 or len(n) < 3:
        return float("nan"), float("nan")
    xs = [auc(rng.choice(p, len(p)), rng.choice(n, len(n))) for _ in range(reps)]
    return float(np.percentile(xs, 5)), float(np.percentile(xs, 95))


def pct(x):
    return "—" if x != x else f"{100 * x:.0f}"


if __name__ == "__main__":
    which = sys.argv[1:] or list(SETTINGS)
    units, dur = doctor_units()
    allu = [u for us in units.values() for u in us]
    print(f"doctor units: {len(allu)} ({sum(u.kind == 'span' for u in allu)} spans, {sum(u.kind == 'start' for u in allu)} starts alone, {sum(u.kind == 'end' for u in allu)} ends alone), "
          f"{sum(u.uncertain for u in allu)} uncertain; {sum(1 for us in units.values() if us)} of {len(units)} records have some")
    summary = {}
    for detector in which:
        f = OUT / f"{detector}_scans.json"
        if not f.exists():
            print(f"no scans for {detector}")
            continue
        scans = json.loads(f.read_text(encoding="utf-8"))
        have = sum(len(v) for v in scans.values())
        print(f"\n=== {detector}: scans of {have} records ===")
        print("  thr/minch  events  per 24h | " + " | ".join(f"tau {t:3d}s recall/prec/chance" for t in TAUS))
        for thr, minch in SETTINGS[detector]:
            r, rows, _ = evaluate(detector, thr, minch, scans, units, dur)
            summary[f"{detector}@{thr}/{minch}"] = r
            print(f"  {thr}/{minch:<6} {r['events']:6d} {r['per24']:7.1f} | " + " | ".join(f"{pct(r[f'recall_{t}']):>4}/{pct(r[f'precision_{t}']):>3}/{pct(r[f'chance_{t}']):>3}" for t in TAUS))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=float), encoding="utf-8")
