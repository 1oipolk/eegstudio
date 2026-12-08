"""The logged stimulations against the signal, and against the doctor's seizure marks, on REAL records (read only; not part of the test suite: it needs the data).

    .venv/Scripts/python.exe -X utf8 tools/seeg_stim_check.py <records_seeg folder> --aids <aids folder> [--ids <record id> ...] [--out <json>]

1. **Each logged stimulation in the signal**: the stimulated pair's two contacts (high-passed 0.5 Hz) in 50 ms bins against their own level in the 10 s before
   the Start mark; "artefact" = a bin above ``RATIO`` x that level on either contact. Per stimulation: is there an artefact at all, its first / last bin against the
   Start / Stop marks (gaps < 1 s bridged), the share of the pair's samples at the rail inside the logged span and the aids' saturation runs there, the pulse rate
   (rail-sample clusters, or spikes of the pair's difference), the strongest
   spectral line 1-200 Hz of the pair's difference inside the span (a pulse train). This calibrates the margins (default 1 s before, 5 s after).
2. **Stimulation-like rail hits outside the log**: seconds in which two neighbouring contacts of one shaft both have samples at the rail (stimulation pulses are
   single rail samples, which the aids' saturation runs do not catch), outside every logged window (default margins, plus ``CLEAR_S``), on contacts that do not hit
   the rail much of the record anyway (a hard fault such as A'12). Candidates only: a seizure, a movement or a loose connector can do it too. Reads every record whole.
3. **Seizure marks and stimulation**: every doctor onset / end mark (``labels.rules.markers_from_log``, the rules the labels use) with the nearest stimulation before
   and after it; inside a window or within ``NEAR_S`` after one = a seizure that may have been induced by the stimulation (Landre 2018: induced seizures must be told
   from spontaneous ones).
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RAIL = 32600  # counts (marks.RAIL_COUNT): a sample at the converter's rail; stimulation pulses are single samples, the aids' runs need 5
RATIO = 5.0  # an artefact bin: this many times the contact's own level before the stimulation
BIN_S = 0.05
BEFORE_S = 10.0  # the level before (ends 1 s before the Start mark)
AFTER_S = 30.0  # how far after the Stop mark the artefact is followed
CLEAR_S = 10.0  # (2.) this far outside the logged windows
NEAR_S = 60.0  # (3.) a seizure mark this soon after a stimulation


def _bins(x, fs):
    n = int(round(BIN_S * fs))
    m = x.shape[-1] // n
    return np.sqrt((x[..., :m * n].reshape(*x.shape[:-1], m, n) ** 2).mean(axis=-1))


def _runs(flags, gap):
    """[(first, last)] of the True bins, gaps shorter than ``gap`` bins bridged."""
    idx = np.flatnonzero(flags)
    if not idx.size:
        return []
    out, a, b = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - b <= gap:
            b = i
        else:
            out.append((a, b))
            a = b = i
    out.append((a, b))
    return out


def check_logged(rec, q):
    fs = rec.fs
    sos = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
    marks = q.marks() if q is not None else None
    sat = {}
    if marks is not None:
        for r, a, b, k in zip(marks["row"], marks["start"], marks["end"], marks["kind"]):
            if int(k) == 0:
                sat.setdefault(q.contacts[int(r)], []).append((float(a), float(b)))
    rows = []
    for s in rec.stim_events:
        a, b = s.get("start"), s.get("end")
        pair = [c for c in s.get("contacts", []) if c in rec.contacts]
        if a is None or len(pair) != 2:
            rows.append(dict(start=a, end=b, pair=pair, ma=s.get("ma"), skipped="no start mark" if a is None else "pair not in the record"))
            continue
        e = b if b is not None else a + 10.0
        t0, t1 = max(a - BEFORE_S - 1.0, 0.0), min(e + AFTER_S, rec.duration)
        x = rec.read_uv(int(t0 * fs), int(t1 * fs), pair).astype(np.float64)
        x = signal.sosfiltfilt(sos, x - x.mean(axis=1, keepdims=True), axis=1)
        r = _bins(x, fs)
        tb = t0 + (np.arange(r.shape[1]) + 0.5) * BIN_S
        base = np.median(r[:, tb < a - 1.0], axis=1)
        art = (r > RATIO * np.maximum(base, 1e-3)[:, None]).any(axis=0) & (tb >= a - 5.0)
        runs = _runs(art, int(1.0 / BIN_S))
        span = [(tb[i], tb[j]) for i, j in runs]
        main = max(span, key=lambda u: u[1] - u[0]) if span else None
        # (the run that overlaps the logged span; else the longest)
        over = [u for u in span if u[1] >= a - 1.0 and u[0] <= e + 1.0]
        first = min(u[0] for u in over) if over else None
        last = max(u[1] for u in over) if over else None
        inside = slice(int((a - t0) * fs), int((e - t0) * fs))
        d = x[0, inside] - x[1, inside]
        peak = None
        if d.size > int(fs):
            f, p = signal.welch(d, fs=fs, nperseg=min(d.size, int(fs)))
            band = (f >= 1) & (f <= 200)
            peak = float(f[band][np.argmax(p[band])])
        dur = max(e - a, 1e-9)
        sat_share = []
        for c in pair:
            got = sum(max(0.0, min(hi, e) - max(lo, a)) for lo, hi in sat.get(c, []))
            sat_share.append(round(got / dur, 3))
        raw = rec.read_digital(int(a * fs), int(e * fs), pair).astype(np.int32)
        hit = np.abs(raw) >= RAIL
        rail_share = [round(float(h.mean()), 4) for h in hit]
        rate = None  # (pulses: clusters of rail samples on either contact, 2 ms apart or more; or, without rail hits, spikes of the pair's difference)
        idx = np.flatnonzero(hit.any(axis=0))
        if idx.size < 3:
            dd = np.abs(np.diff(raw[0] - raw[1]).astype(np.float64))
            pre = rec.read_digital(int(max(a - BEFORE_S - 1, 0) * fs), int(max(a - 1, 0) * fs), pair).astype(np.int32)
            dp = np.abs(np.diff(pre[0] - pre[1]).astype(np.float64)) if pre.shape[1] > 10 else dd
            thr = np.median(dp) + 30 * 1.4826 * np.median(np.abs(dp - np.median(dp))) + 1
            idx, _ = signal.find_peaks(dd, height=thr, distance=max(int(0.004 * fs), 1))
        if idx.size >= 3:
            starts = idx[np.r_[True, np.diff(idx) > int(0.002 * fs)]]
            if starts.size >= 3:
                rate = round(float(fs / np.median(np.diff(starts))), 2)
        rows.append(dict(start=a, end=b, pair=pair, ma=s.get("ma"), logged_s=round(dur, 2), artefact=bool(over),
                         onset_vs_start=None if first is None else round(first - a, 2), offset_vs_stop=None if last is None or b is None else round(last - b, 2),
                         saturated=sat_share, rail_share=rail_share, pulse_hz=rate, line_hz=peak, longest_run=None if main is None else [round(main[0] - a, 2), round(main[1] - a, 2)]))
    return rows


def unlogged_rail(rec, chunk_s=60.0):
    """Seconds in which two neighbouring contacts of one shaft both have rail samples (>= 3 each), outside every logged window (default margins + ``CLEAR_S``), on
    contacts that do not have rail samples in more than 5 % of the seconds outside the windows anyway (a hard fault)."""
    from eegstudio.seeg import marks as mk
    from eegstudio.seeg.shafts import parse_contact
    fs = rec.fs
    names = list(rec.contacts)
    nsec = int(rec.duration)
    hits = np.zeros((len(names), nsec), np.int32)
    step = int(chunk_s * fs)
    sec = int(fs)
    for a in range(0, nsec * sec, step):
        b = min(a + step, nsec * sec)
        x = np.abs(rec.read_digital(a, b, names).astype(np.int32)) >= RAIL
        m = (b - a) // sec
        hits[:, a // sec:a // sec + m] = x[:, :m * sec].reshape(len(names), m, sec).sum(axis=2)
    clear = np.ones(nsec, bool)
    for w in mk.stim_windows(rec):
        clear[max(int(w["start"] - CLEAR_S), 0):min(int(w["end"] + CLEAR_S) + 1, nsec)] = False
    on = hits >= 3
    heavy = {names[i] for i in range(len(names)) if clear.sum() and on[i, clear].mean() > 0.05}
    idx = {c: i for i, c in enumerate(names)}
    both = np.zeros(nsec, bool)
    pairs_at: dict[int, list] = {}
    for c in names:
        if c in heavy:
            continue
        sh, n = parse_contact(c)
        nb = f"{sh}{n + 1}"
        if nb not in idx or nb in heavy:
            continue
        s = on[idx[c]] & on[idx[nb]] & clear
        both |= s
        for k in np.flatnonzero(s):
            pairs_at.setdefault(int(k), []).append(f"{c}-{nb}")
    events = []
    for k in np.flatnonzero(both):
        if events and k <= events[-1]["end"] + 1:
            events[-1]["end"] = int(k) + 1
            events[-1]["pairs"] = sorted(set(events[-1]["pairs"]) | set(pairs_at[int(k)]))
        else:
            events.append(dict(start=int(k), end=int(k) + 1, pairs=sorted(set(pairs_at[int(k)]))))
    in_win = ~clear
    logged_hit = int((on.any(axis=0) & in_win).sum())
    return dict(heavy=sorted(heavy), events=events, rail_seconds_in_windows=logged_hit, window_seconds=int(in_win.sum()))


def seizure_marks(rec):
    from eegstudio.labels.rules import markers_from_log
    from eegstudio.seeg import marks as mk
    log = rec.doctor_events.get("log", [])
    wins = mk.stim_windows(rec)
    out = []
    for m in markers_from_log(log):
        before = [w for w in wins if w["start"] <= m.time]
        after = [w for w in wins if w["start"] > m.time]
        inside = any(w["start"] <= m.time <= w["end"] for w in wins)
        last = max(before, key=lambda w: w["end"]) if before else None
        nxt = min(after, key=lambda w: w["start"]) if after else None
        since = None if last is None else round(m.time - last["end"], 1)
        out.append(dict(time=round(m.time, 2), role=m.role, inside_stim=inside, since_stim_end_s=since,
                        last_stim_pair=None if last is None else "-".join(last["contacts"]), last_stim_ma=None if last is None else last.get("ma"),
                        next_stim_in_s=None if nxt is None else round(nxt["start"] - m.time, 1),
                        near=bool(inside or (since is not None and 0 <= since <= NEAR_S))))
    return out


def main(argv):
    from eegstudio.seeg.quality import Quality
    from eegstudio.seeg.record import SeegRecord, list_records
    recs_dir = Path(argv[0])
    aids = Path(argv[argv.index("--aids") + 1]) if "--aids" in argv else None
    ids = argv[argv.index("--ids") + 1:] if "--ids" in argv else None
    if ids:
        ids = [i for i in ids if not i.startswith("--")]
    out_path = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
    result = {}
    for d in list_records(recs_dir):
        if ids and d.name not in ids:
            continue
        rec = SeegRecord(d)
        q = Quality(aids / d.name) if aids is not None and (aids / d.name / "done.json").exists() else None
        logged = check_logged(rec, q) if rec.stim_events else []
        un = unlogged_rail(rec)
        sz = seizure_marks(rec)
        result[d.name] = dict(duration_s=rec.duration, logged=logged, unlogged=un, seizure_marks=sz)
        ok = [r for r in logged if "skipped" not in r]
        on = [r["onset_vs_start"] for r in ok if r["onset_vs_start"] is not None]
        off = [r["offset_vs_stop"] for r in ok if r["offset_vs_stop"] is not None]
        q3 = lambda v: [round(float(x), 2) for x in np.percentile(v, [10, 50, 90])] if v else None  # noqa: E731
        print(d.name, json.dumps(dict(stims=len(logged), checked=len(ok), with_artefact=sum(r["artefact"] for r in ok), onset_vs_start=q3(on), offset_vs_stop=q3(off),
                                      offset_max=max(off) if off else None, sat_pair_median=q3([min(r["saturated"]) for r in ok]) if ok else None,
                                      lines_hz=sorted({round(r["line_hz"]) for r in ok if r["line_hz"]}),
                                      unlogged=None if un is None else len(un["events"]), heavy=None if un is None else un["heavy"],
                                      seizure_marks=len(sz), near_stim=sum(m["near"] for m in sz)), ensure_ascii=False), flush=True)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, default=float, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
