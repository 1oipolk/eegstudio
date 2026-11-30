"""sEEG survey, part 2 (read only): where the sEEG clips, what the existing S1 detector does with 160-200 contacts, and whether the
80-500 Hz band holds anything above the spectral decay.

    python -I -X utf8 spikes/seeg_survey2.py <file.EEG | record id> --start-s S --dur-s D
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest.channels import classify_channels  # noqa: E402
from eegstudio.ingest.nk import NkRecording  # noqa: E402
from eegstudio.pipeline.config import defaults  # noqa: E402
from eegstudio.pipeline.runner import adc_limits, diagnostic_detector  # noqa: E402


def load(a):
    path = Path(a.file)
    if not path.exists():
        plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
        path = Path(next(r["path"] for r in plan["records"] if r["id"] == a.file))
    with NkRecording(path) as rec:
        fs = rec.fs
        s0 = int(a.start_s * fs)
        s1 = min(rec.samples, s0 + int(a.dur_s * fs))
        x = rec.read_adc(s0, s1, list(range(rec.header.n_channels)))
        names = list(rec.header.channel_names)
        gains = np.array([np.nan if (g := rec.header.uv_per_count(i)) is None else g for i in range(rec.header.n_channels)])  # header rule
    return path.stem, fs, x, names, gains


def main(a):
    stem, fs, x, names, gains = load(a)
    infos = classify_channels(names)
    kinds = np.array([c.kind for c in infos])
    out = dict(file=stem, window=[a.start_s, a.start_s + a.dur_s])
    # 1. clip level: the commonest large |count| per kind
    for k in ("scalp", "seeg", "aux", "unknown"):
        idx = np.flatnonzero(kinds == k)
        if not len(idx):
            continue
        big = np.abs(x[idx].astype(np.int32))
        big = big[big >= 30000]
        top = collections.Counter(big.tolist()).most_common(4)
        out[f"top_large_abscounts_{k}"] = top
    rail = [(infos[i].name, float(((x[i] >= 32767) | (x[i] <= -32768)).mean())) for i in np.flatnonzero(kinds == "seeg") if ((x[i] >= 32766) | (x[i] <= -32767)).any()]
    out["seeg_contacts_touching_rail"] = sorted(rail, key=lambda t: -t[1])[:10]
    # 2. the existing diagnostic detector on the sEEG contacts, exactly as S1 builds it
    cfg = defaults()
    si = np.flatnonzero(kinds == "seeg")
    nm = [infos[i].name for i in si]
    xuv = x[si].astype(np.float64) * gains[si][:, None]
    det = diagnostic_detector(fs, nm, cfg, adc_limits(gains[si]))
    rows = []
    for b in range(0, xuv.shape[1], fs):
        rows.extend(det.feed(xuv[:, b:b + fs]))
    out["detector_rows"] = len(rows)
    if rows:
        out["row_keys"] = list(rows[0].keys())
        cnt = collections.Counter()
        per_ch = collections.defaultdict(set)
        nrow = 0
        for r in rows:
            nrow += 1
            for why in filter(None, r["reasons"].split(";")):
                cnt[why] += 1
                per_ch[why].add(r.get("channel", r.get("name", "?")))
        out["reason_row_counts"] = dict(cnt.most_common())
        out["reason_channels"] = {k: len(v) for k, v in per_ch.items()}
        out["rows_total"] = nrow
        out["bad_row_fraction"] = float(np.mean([1 if r["reasons"] else 0 for r in rows]))
    # 3. HFO bump: spectrum of bipolar (adjacent contacts of one shaft) against a power law fitted on 30-70 Hz and 600-990 Hz
    from scipy.signal import welch
    sh = [re.match(r"([A-Za-z]+)'(\d+)$", n) for n in nm]
    pairs = [(i, i + 1) for i in range(len(nm) - 1) if sh[i] and sh[i + 1] and sh[i].group(1) == sh[i + 1].group(1) and int(sh[i + 1].group(2)) - int(sh[i].group(2)) == 1]
    bip = np.array([xuv[i] - xuv[j] for i, j in pairs])
    seg = slice(0, min(xuv.shape[1], 120 * fs))
    f, pm = welch(xuv[:, seg] - xuv[:, seg].mean(axis=1, keepdims=True), fs=fs, nperseg=4 * fs, axis=-1)
    _, pb = welch(bip[:, seg] - bip[:, seg].mean(axis=1, keepdims=True), fs=fs, nperseg=4 * fs, axis=-1)

    def bump(p):
        fit = ((f >= 30) & (f <= 70)) | ((f >= 600) & (f <= 990))
        # drop mains-like lines
        res = []
        for row in p:
            c = np.polyfit(np.log10(f[fit]), np.log10(row[fit]), 1)
            pred = 10 ** np.polyval(c, np.log10(f))
            r = {}
            for nme, lo, hi in (("80-150", 80, 150), ("150-250", 150, 250), ("250-500", 250, 500)):
                m = (f >= lo) & (f < hi)
                r[nme] = 10 * np.log10(row[m].mean() / pred[m].mean())
            r["slope"] = c[0]
            res.append(r)
        return {k: dict(median=float(np.median([r[k] for r in res])), p90=float(np.percentile([r[k] for r in res], 90)),
                        over3dB=int(np.sum([r[k] > 3 for r in res]))) for k in res[0]} | {"n": len(res)}

    out["hfo_excess_dB_over_powerlaw_monopolar"] = bump(pm)
    out["hfo_excess_dB_over_powerlaw_bipolar"] = bump(pb)
    # noise floor reference: quantisation PSD of one count (q^2/12 over fs/2)
    q = float(np.median(gains[si]))
    out["quantisation_floor_dB_re_1uV2_per_Hz"] = float(10 * np.log10(q ** 2 / 12 / (fs / 2)))
    Path(ROOT / "out/seeg_survey").mkdir(parents=True, exist_ok=True)
    (ROOT / "out/seeg_survey" / f"s2_{stem}_{int(a.start_s)}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--start-s", type=float, default=0)
    ap.add_argument("--dur-s", type=float, default=300)
    main(ap.parse_args())
