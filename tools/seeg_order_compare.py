"""Where the reference goes: BEFORE the filters (raw rate) or AFTER the filters and the decimation (as now)? Both orders on the same REAL windows with the chain's own
filters (the main band's causal IIR cascade and decimation; the HFO band's causal FIR) and the default handling of marked stretches (mask: the signal kept, the stretch
out of the average reference, ``pad_s`` 0.5 s). The marks are those of the record without the person's decisions: stimulation windows and the saturation / flat runs of
the aids (``marks.auto_marks``).

    .venv/Scripts/python.exe -X utf8 tools/seeg_order_compare.py <records_seeg folder> <aids folder (<id>/ = a quality folder)> [--ids A B ...] [--out <json>]

For every record (windows of 120 s around stimulations, or two quiet windows), reference (bipolar, average per shaft, average over all) and band (main, HFO):
* ``diff``: RMS of (after - before) over RMS of "after", the whole window and away from every mask (> 10 s): a fixed reference commutes with the filters, so
  the clean part must agree;
* ``spread``: on the rows whose own contact is not masked at that moment, the RMS in the 5 s after a masked stretch ends (and during it), over the row's quiet RMS:
  how much of a masked artefact reaches the other rows in each order (the median over rows and stretches; 1.0 = like the quiet signal).
Writes all numbers to the JSON (default out/seeg_order_compare.json) and prints a table.
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

WARM_S = 30.0
WIN_S = 120.0
AFTER_S = 5.0
CLEAN_S = 10.0


def iir(sos, x):
    zi = signal.sosfilt_zi(sos)[:, None, :] * x[:, 0][None, :, None]
    return signal.sosfilt(sos, x, axis=1, zi=zi)[0]


def fir(h, x):
    return signal.lfilter(h, [1.0], x - x[:, :1], axis=1) + 0.0


def masked_matrix(iv: dict, kept: list[str], a: int, b: int) -> np.ndarray:
    m = np.zeros((len(kept), b - a), bool)
    for i, c in enumerate(kept):
        for s, e, how in iv.get(c, []):
            if how in ("exclude", "zero") and e > a and s < b:
                m[i, max(s, a) - a:min(e, b) - a] = True
    return m


def main(argv):
    from eegstudio.seeg import marks as mk
    from eegstudio.seeg import montage as mt
    from eegstudio.seeg import process as pr
    from eegstudio.seeg.quality import Quality
    from eegstudio.seeg.record import SeegRecord, list_records
    recs_dir, aids = Path(argv[0]), Path(argv[1])
    ids = argv[argv.index("--ids") + 1:] if "--ids" in argv else None
    if ids and "--out" in ids:
        ids = ids[:ids.index("--out")]
    out_path = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "out" / "seeg_order_compare.json"
    results = []
    for d in list_records(recs_dir):
        if ids and d.name not in ids:
            continue
        rec = SeegRecord(d)
        q = Quality(aids / d.name)
        fs = rec.fs
        p = pr.ProcessParams()
        qd = int(round(fs / p.out_fs))
        sos = pr.main_cascade(p, fs)
        hpb, hsb = pr.HFO_PRESETS["ripple"]["passband"], pr.HFO_PRESETS["ripple"]["stopband"]
        h = pr.design_hfo_fir(fs, hpb, hsb)
        qh = int(round(fs / p.hfo_out_fs))
        marks = mk.auto_marks(rec, q)
        iv = mk.handled_intervals(rec, marks, stim="exclude", scope="marked", bad="exclude", pad_s=0.5, merge_gap_s=1.0)
        kept = rec.contacts
        stims = [m for m in marks if m["reason"] == "stim"]
        if stims:
            ts = sorted({round(m["start"]) for m in stims})
            centres = [ts[0], ts[len(ts) // 2], ts[-1]]
        else:
            centres = [rec.duration * 0.3, rec.duration * 0.7]
        for c in centres:
            w0 = max(WARM_S, min(c - WIN_S / 2, rec.duration - WIN_S))
            a, b = int(round((w0 - WARM_S) * fs)), int(round((w0 + WIN_S) * fs))
            a -= a % (qd * qh)
            x = rec.read_uv(a, b, kept).astype(np.float64)
            ex = masked_matrix(iv, kept, a, b)
            ev = int(round(WARM_S * fs))  # (evaluated after the warm-up)
            for kind, scope in (("bipolar", "shaft"), ("average", "shaft"), ("average", "global")):
                mont = mt.build(mt.MontageSpec(kind, scope), rec.contacts, rec.shafts)
                own = [kept.index(n.split("-")[0]) if n.split("-")[0] in kept else None for n in mont.names]
                hp, lp = sos[:1], sos[1:]  # (the cascade: one high-pass section, then the low-pass: no notch by default)
                for band in ("main", "hfo"):
                    if band == "main":
                        qq = qd
                        orders = {"A": lambda: mont.apply(iir(sos, x)[:, ::qq], None, ex[:, ::qq]),  # now: filters, decimation, then the reference
                                  "B": lambda: iir(sos, mont.apply(x, None, ex))[:, ::qq],  # the reference first, at the raw rate
                                  "C": lambda: iir(lp, mont.apply(iir(hp, x), None, ex))[:, ::qq]}  # the high-pass, the reference, then the low-pass and decimation
                    else:
                        qq = qh
                        orders = {"A": lambda: mont.apply(fir(h, x)[:, ::qq], None, ex[:, ::qq]),
                                  "B": lambda: fir(h, mont.apply(x, None, ex))[:, ::qq],
                                  "C": lambda: fir(h, mont.apply(iir(hp, x), None, ex))[:, ::qq]}
                    e0 = ev // qq
                    Y = {k: f()[:, e0:] for k, f in orders.items()}
                    n_out = Y["A"].shape[1]
                    M = ex[:, ev::qq][:, :n_out]
                    any_m = M.any(axis=0)
                    near = np.zeros_like(any_m)
                    k = int(CLEAN_S * fs / qq)
                    for j in np.flatnonzero(np.diff(np.r_[0, any_m.astype(int), 0]) != 0):
                        near[max(0, j - k):j + k] = True
                    near |= any_m
                    quiet = ~near if (~near).sum() * qq / fs >= 10 else ~any_m  # (a window full of stimulations: the seconds outside the masks)
                    rms = lambda v: float(np.sqrt(np.mean(v * v))) if v.size else float("nan")  # noqa: E731
                    row = dict(record=rec.id, window=round(w0, 1), reference=f"{kind}/{scope}" if kind == "average" else kind, band=band,
                               masked_s=round(float(any_m.sum()) * qq / fs, 1))
                    for o in ("B", "C"):
                        row[f"diff_{o}"] = round(rms(Y[o] - Y["A"]) / max(rms(Y["A"]), 1e-12), 6)
                        row[f"diff_{o}_clean"] = round(rms((Y[o] - Y["A"])[:, ~near]) / max(rms(Y["A"][:, ~near]), 1e-12), 6) if (~near).any() else None
                    starts = np.flatnonzero(np.diff(np.r_[0, any_m.astype(int)]) == 1)
                    ends = np.flatnonzero(np.diff(np.r_[any_m.astype(int), 0]) == -1) + 1
                    for o, Yo in Y.items():
                        after, during = [], []
                        if quiet.sum() > 10 and len(starts):
                            for r in range(Yo.shape[0]):
                                own_r = own[r]
                                if own_r is None:
                                    continue
                                qr = max(rms(Yo[r, quiet]), 1e-12)
                                for s0, e1 in zip(starts, ends):
                                    if M[own_r, s0:e1].any():
                                        continue  # (its own contact is masked: its own artefact, not a spread)
                                    seg = slice(e1, min(e1 + int(AFTER_S * fs / qq), n_out))
                                    if seg.stop > seg.start:
                                        after.append(rms(Yo[r, seg]) / qr)
                                    during.append(rms(Yo[r, s0:e1]) / qr)
                        row[f"after_{o}"] = round(float(np.median(after)), 3) if after else None
                        row[f"after_{o}95"] = round(float(np.percentile(after, 95)), 3) if after else None
                        row[f"during_{o}95"] = round(float(np.percentile(during, 95)), 3) if during else None
                    results.append(row)
                    print(f"{row['record']} @{row['window']:7.1f}s {row['reference']:14s} {band:4s} masked {row['masked_s']:5.1f}s"
                          f"  diff B {row['diff_B']:.1e} (clean {row['diff_B_clean'] if row['diff_B_clean'] is None else format(row['diff_B_clean'], '.1e')})"
                          f" C {row['diff_C']:.1e} (clean {row['diff_C_clean'] if row['diff_C_clean'] is None else format(row['diff_C_clean'], '.1e')})"
                          f"  after p95 A/B/C {row['after_A95']} / {row['after_B95']} / {row['after_C95']}  during p95 A/B/C {row['during_A95']} / {row['during_B95']} / {row['during_C95']}",
                          flush=True)
    print("\nsummary (median over windows; spread = RMS after a masked stretch over the quiet RMS, rows whose own contact is not masked):", flush=True)
    for ref in ("bipolar", "average/shaft", "average/global"):
        for band in ("main", "hfo"):
            rs = [r for r in results if r["reference"] == ref and r["band"] == band and r["after_A95"] is not None]
            if not rs:
                continue
            md = lambda key: round(float(np.median([r[key] for r in rs if r[key] is not None])), 3)  # noqa: E731
            mx = lambda key: max(r[key] for r in rs if r[key] is not None)  # noqa: E731
            print(f"  {ref:14s} {band:4s} windows {len(rs):2d}: after p95 A {md('after_A95')}  B {md('after_B95')}  C {md('after_C95')}   (worst A {mx('after_A95')} B {mx('after_B95')} C {mx('after_C95')})"
                  f"   during p95 A {md('during_A95')} B {md('during_B95')} C {md('during_C95')}", flush=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"written {out_path}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
