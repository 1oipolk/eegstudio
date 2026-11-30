"""sEEG survey (read only; gains from the header rule since 2026-11-30, earlier numbers of the 198-contact files were 4x too small): what the sEEG part of an NK file looks like before any design is made.

    headers  : parse the headers of every sEEG record listed in out/ingest/plan_5-6.json (a few KB each) -> sensitivity codes, rates, layouts
    signal   : per file, whole file (local sample) or one window (NAS): ADC range / clipping / flat channels, amplitude, spectrum bands per
               channel group, line noise, reference structure (common signal, neighbour correlation) and read speed.
    python -I -X utf8 spikes/seeg_survey.py headers
    python -I -X utf8 spikes/seeg_survey.py signal <file.EEG> [--start-s S --dur-s D]

No source folder name is printed or stored (they can be patient names): files are named by their stem only.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest.channels import classify_channels  # noqa: E402
from eegstudio.ingest.nk import NkRecording, read_header  # noqa: E402

OUT = ROOT / "out" / "seeg_survey"
BANDS = [("0.5-4", 0.5, 4), ("4-30", 4, 30), ("30-80", 30, 80), ("80-250", 80, 250), ("250-500", 250, 500), ("500-800", 500, 800), ("800-990", 800, 990)]


def cmd_headers(_):
    plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
    codes, rates, versions, sizes = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    nsamp, bad = [], 0
    for r in plan["records"]:
        if not r["record_type"].startswith("seeg"):
            continue
        try:
            h = read_header(Path(r["path"]))
        except Exception:
            bad += 1
            continue
        for c in h.sensitivity_codes:
            codes[hex(c)] += 1
        rates[h.fs] += 1
        versions[h.version] += 1
        nsamp.append(h.n_samples / h.fs / 3600)
    dur = np.array(nsamp)
    res = dict(sensitivity_codes=dict(codes), rates=dict(rates), versions=dict(versions), unreadable=bad, n=len(nsamp),
               hours=dict(min=float(dur.min()), median=float(np.median(dur)), max=float(dur.max()), total=float(dur.sum()),
                          under_1h=int((dur < 1).sum()), over_3h=int((dur > 3).sum())))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "headers.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


def shaft(name: str) -> str:
    m = re.match(r"([A-Za-z]+)'", name)
    return m.group(1) if m else ""


def band_power(x_uv: np.ndarray, fs: int):
    """Welch PSD per channel -> mean power (uV^2) per band; plus 50 Hz line ratio. x: (ch, n)."""
    from scipy.signal import welch
    nper = int(fs * 4)
    f, p = welch(x_uv, fs=fs, nperseg=min(nper, x_uv.shape[1]), axis=-1)
    out = {}
    for name, lo, hi in BANDS:
        m = (f >= lo) & (f < min(hi, fs / 2))
        out[name] = p[:, m].mean(axis=1) if m.any() else np.full(len(p), np.nan)
    k50 = (f >= 49.5) & (f <= 50.5)
    side = ((f >= 44) & (f < 48)) | ((f >= 52) & (f < 56))
    out["line50_ratio"] = p[:, k50].max(axis=1) / p[:, side].mean(axis=1)
    return f, p, out


def cmd_signal(a):
    path = Path(a.file)
    if not path.exists():  # a record id of out/ingest/plan_5-6.json (its folder is never printed)
        plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
        path = Path(next(r["path"] for r in plan["records"] if r["id"] == a.file))
    with NkRecording(path) as rec:
        h = rec.header
        infos = classify_channels(list(h.channel_names))
        fs, n = rec.fs, rec.samples
        s0 = int(a.start_s * fs) if a.start_s is not None else 0
        s1 = min(n, s0 + int(a.dur_s * fs)) if a.dur_s else n
        t0 = time.time()
        # the data area is interleaved by sample: any window reads every channel
        x = rec.read_adc(s0, s1, list(range(h.n_channels)))
        read_s = time.time() - t0
        mb = (s1 - s0) * h.words_per_sample * 2 / 1e6
        gains = np.array([np.nan if (g := h.uv_per_count(i)) is None else g for i in range(h.n_channels)], np.float64)  # header rule (PLAN_SEEG.md section 0)
    kinds = np.array([c.kind for c in infos])
    res = dict(file=path.stem, fs=fs, samples_total=n, window_s=[s0 / fs, s1 / fs], channels=h.n_channels, read_seconds=read_s,
               read_MB_per_s=mb / max(read_s, 1e-9), sens_codes=sorted({hex(c) for c in h.sensitivity_codes}))
    xf = x.astype(np.float64)
    lo, hi = x.min(axis=1), x.max(axis=1)
    atmax = (x == 32767).mean(axis=1)
    atmin = (x == -32768).mean(axis=1)
    sd = xf.std(axis=1)
    # flat = a run of >=1 s with exactly equal samples (first differences zero)
    dz = (np.diff(x.astype(np.int32), axis=1) == 0)
    run_flat = np.zeros(len(x))
    for i in range(len(x)):
        d = dz[i]
        if d.all():
            run_flat[i] = 1.0
            continue
        edges = np.flatnonzero(np.diff(np.r_[0, d.astype(np.int8), 0]))
        lens = edges[1::2] - edges[::2]
        run_flat[i] = lens[lens >= fs].sum() / len(d) if len(lens) else 0.0
    groups = {}
    for k in ("scalp", "seeg", "aux", "unknown"):
        idx = np.flatnonzero(kinds == k)
        if not len(idx):
            continue
        g = dict(n=int(len(idx)), adc_min=int(lo[idx].min()), adc_max=int(hi[idx].max()),
                 channels_touching_rail=int(((atmax[idx] > 0) | (atmin[idx] > 0)).sum()),
                 max_fraction_at_rail=float(np.maximum(atmax[idx], atmin[idx]).max()),
                 all_zero_or_constant=int((sd[idx] == 0).sum()), flat_ge1s_fraction_median=float(np.median(run_flat[idx])),
                 flat_ge1s_channels_over_50pct=int((run_flat[idx] > 0.5).sum()),
                 std_uV=dict(p5=float(np.nanpercentile(sd[idx] * gains[idx], 5)), median=float(np.nanmedian(sd[idx] * gains[idx])),
                             p95=float(np.nanpercentile(sd[idx] * gains[idx], 95)), max=float(np.nanmax(sd[idx] * gains[idx]))))
        groups[k] = g
    res["groups"] = groups
    # spectrum per group (uV^2/Hz averaged over channels, in dB re 1 uV^2/Hz), bands
    xuv = (xf - xf.mean(axis=1, keepdims=True)) * gains[:, None]
    f, p, bp = band_power(xuv, fs)
    spec = {}
    for k in ("scalp", "seeg", "unknown", "aux"):
        idx = np.flatnonzero((kinds == k) & (sd > 0))
        if not len(idx):
            continue
        spec[k] = {b: float(10 * np.log10(np.median(bp[b][idx]) + 1e-12)) for b, *_ in BANDS}
        spec[k]["line50_ratio_median"] = float(np.median(bp["line50_ratio"][idx]))
        spec[k]["line50_ratio_gt10"] = int((bp["line50_ratio"][idx] > 10).sum())
        # harmonic lines up to Nyquist
        harm = {}
        for hz in [h_ for h_ in (50, 100, 150, 200, 250, 300, 400, 500, 600, 800) if h_ + 6 < fs / 2]:
            m = (f >= hz - 0.5) & (f <= hz + 0.5)
            side = ((f >= hz - 6) & (f < hz - 2)) | ((f > hz + 2) & (f <= hz + 6))
            harm[hz] = float(np.median(p[idx][:, m].max(axis=1) / p[idx][:, side].mean(axis=1)))
        spec[k]["line_harmonics_ratio_median"] = harm
    res["spectrum_dB_re_1uV2_per_Hz_median_over_channels"] = spec
    # reference structure on seeg contacts: variance explained by the median across all seeg contacts, neighbour correlations
    si = np.flatnonzero((kinds == "seeg") & (sd > 0))
    if len(si) > 8:
        from scipy.signal import butter, sosfiltfilt
        sos = butter(3, [1, 80], btype="band", fs=fs, output="sos")
        seg = xuv[si][:, : min(xuv.shape[1], 60 * fs)]
        y = sosfiltfilt(sos, seg, axis=1)
        names = [infos[i].name for i in si]
        sh = np.array([shaft(nm) for nm in names])
        num = np.array([int(re.search(r"(\d+)$", nm).group(1)) for nm in names])
        med = np.median(y, axis=0)
        gain_c = (y @ med) / (med @ med)
        r2 = 1 - ((y - gain_c[:, None] * med) ** 2).sum(axis=1) / (y ** 2).sum(axis=1)
        res["reference"] = dict(common_median_variance_explained_median=float(np.median(r2)), p10=float(np.percentile(r2, 10)),
                                p90=float(np.percentile(r2, 90)), common_gain_median=float(np.median(gain_c)),
                                common_rms_uV=float(med.std()), contact_rms_uV_median=float(np.median(y.std(axis=1))))
        # neighbour correlation (monopolar), same shaft contact k vs k+1, vs different shafts
        cor = np.corrcoef(y)
        nb, far = [], []
        for i in range(len(si)):
            for j in range(i + 1, len(si)):
                if sh[i] == sh[j] and abs(num[i] - num[j]) == 1:
                    nb.append(cor[i, j])
                elif sh[i] != sh[j]:
                    far.append(cor[i, j])
        res["reference"]["corr_neighbour_median"] = float(np.median(nb)) if nb else None
        res["reference"]["corr_other_shaft_median"] = float(np.median(far))
        res["reference"]["corr_other_shaft_abs_p90"] = float(np.percentile(np.abs(far), 90))
        # bipolar rms (adjacent same-shaft contacts) vs monopolar rms
        bi = []
        for i in range(len(si) - 1):
            if sh[i] == sh[i + 1] and num[i + 1] - num[i] == 1:
                bi.append((y[i] - y[i + 1]).std())
        res["reference"]["bipolar_rms_uV_median"] = float(np.median(bi)) if bi else None
        res["reference"]["n_shafts"] = int(len(set(sh)))
        # shaft-wise common signal explains how much (local average)
        loc = []
        for s in set(sh):
            m = sh == s
            if m.sum() >= 4:
                lm = y[m].mean(axis=0)
                loc.append(np.median(1 - ((y[m] - lm) ** 2).sum(axis=1) / (y[m] ** 2).sum(axis=1)))
        res["reference"]["shaft_mean_variance_explained_median"] = float(np.median(loc)) if loc else None
        # scalp vs seeg common signal
        sc = np.flatnonzero((kinds == "scalp") & (sd > 0))
        if len(sc):
            ysc = sosfiltfilt(sos, xuv[sc][:, : y.shape[1]], axis=1)
            res["reference"]["scalp_rms_uV_median"] = float(np.median(ysc.std(axis=1)))
            res["reference"]["corr_scalp_median_vs_seeg_median"] = float(np.corrcoef(np.median(ysc, axis=0), med)[0, 1])
    # unknown channels one by one summary by name pattern
    pat = collections.defaultdict(list)
    for i in np.flatnonzero(kinds == "unknown"):
        pat[re.sub(r"\d+", "#", infos[i].original)].append(i)
    res["unknown_by_pattern"] = {k: dict(n=len(v), std_uV_median=float(np.median(sd[v] * gains[v])), const=int((sd[v] == 0).sum()),
                                         rail=int(((atmax[v] > 0) | (atmin[v] > 0)).sum())) for k, v in pat.items()}
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"signal_{path.stem}_{int(res['window_s'][0])}.json"
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("headers").set_defaults(fn=cmd_headers)
    p = sub.add_parser("signal")
    p.add_argument("file")
    p.add_argument("--start-s", type=float, default=None)
    p.add_argument("--dur-s", type=float, default=None)
    p.set_defaults(fn=cmd_signal)
    args = ap.parse_args()
    args.fn(args)
