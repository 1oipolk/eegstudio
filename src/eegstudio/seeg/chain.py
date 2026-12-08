"""The intermediate stages of the sEEG chain, for the step page (Qt-free): what the viewer shows for steps ④-⑦ while the person works step by step, computed on demand
for a window (with a warm-up before it) or streamed over the whole record ("run up to this step": its min/max pyramid is stored, ``seeg/stages.py``).

* ``S4`` the raw signal with the short stretches treated (only differs from the raw one for zero / hold / neighbours / linear: exclude and keep do not change it);
* ``S5`` after the high-pass and the notch, at the record's rate. **Display only**: the FIR main band is low-pass -> decimate -> high-pass, so the final chain has no such
  signal; here the high-pass (and notch) runs alone, with the same kind of filter (causal IIR, zero-phase IIR, or a linear-phase FIR with its delay taken out);
* ``S6`` the main band before the reference, at the output rate: the same filters, in the same order, as ``process.process_record`` (so a stored run gives the same values
  as the final chain, apart from the start of a window, where the filters settle: the warm-up);
* ``S7`` the main band with the reference (and the stretches out of the reference): the same as the stored result;
* ``H6`` the HFO band before the reference, at the HFO rate: the run's own band-pass and decimation of the treated signal (``process.process_record``);
* ``H7`` the HFO band with the reference: the same as the stored ``hfo.npy`` (an output sample of a lagging causal FIR belongs to the input ``lag`` samples earlier, for the
  stretches out of the reference, as in the run).
"""
from __future__ import annotations

import numpy as np
from scipy import signal

from . import marks as mk
from .montage import build
from .process import (_Decimate, _Drop, _Fir, _FirChain, _Iir, _corner, _notch_sos, design_main_fir, fir_taps, main_cascade, margin_s, zero_phase,
                      ProcessParams)

WARMUP_S = 20.0  # (the causal filters start in the steady state of the first sample: this long before a window they have settled)
STAGE_KEYS = ("S4", "S5", "S6", "S7", "H6", "H7")
HFO_KEYS = ("H6", "H7")
HFO_WARMUP_S = 2.0  # (the HFO band's filters settle within a fraction of a second: an 801-tap FIR is 0.4 s at 2 kHz)


def changes_raw(handling: str) -> bool:
    return handling in ("zero", "hold", "neighbours", "linear")


def hp_notch_sos(p: ProcessParams, fs: float, zero_phase_: bool = False) -> np.ndarray | None:
    secs = []
    if p.highpass_hz:
        secs.append(signal.butter(2, _corner(p.highpass_hz, 2, True, zero_phase_), "highpass", fs=fs, output="sos"))
    if p.notch_hz:
        n = _notch_sos(p, fs)
        if n is not None:
            secs.append(n)
    return np.vstack(secs) if secs else None


def _rate(p: ProcessParams, fs: float, key: str) -> tuple[float, int]:
    q = int(round(fs / (p.hfo_out_fs if key in HFO_KEYS else p.out_fs)))
    return (fs, 1) if key in ("S4", "S5") else (fs / q, q)


def stage_rows(record, p: ProcessParams, removed, key: str) -> list[str]:
    kept = [c for c in record.contacts if c not in set(removed)]
    return build(p.montage, record.contacts, record.shafts, set(removed)).names if key in ("S7", "H7") else kept


def blocks(record, p: ProcessParams, removed, intervals: dict, key: str, a0: int, b0: int, *, chunk_s: float = 30.0, cancelled=lambda: False):
    """Yields the stage ``key`` of input samples [a0, b0) block by block, at the stage's rate (``a0`` should be a multiple of q for S6 / S7: the decimation keeps the
    record's own sample grid). The filters start at ``a0`` (a window's warm-up is the caller's)."""
    if key in HFO_KEYS:
        yield from _hfo_blocks(record, p, removed, intervals, key, a0, b0, chunk_s=chunk_s, cancelled=cancelled)
        return
    fs, n = record.fs, record.samples
    kept = [c for c in record.contacts if c not in set(removed)]
    iv = {c: v for c, v in (intervals or {}).items() if c in kept}
    q = int(round(fs / p.out_fs))
    mf = p.main_filter
    margin = 0
    filt = None
    if key == "S5":
        if mf == "iir_zp":
            sos = hp_notch_sos(p, fs, True)
            margin = int(fs * margin_s(p.highpass_hz, 5.0 if not p.highpass_hz else 10.0))
        elif mf == "fir" and p.highpass_hz:
            nt = fir_taps(p.highpass_hz, fs)
            h = signal.firwin(nt, p.highpass_hz, window=("kaiser", signal.kaiser_beta(60.0)), pass_zero=False, fs=fs)
            filt = (_Fir(h, len(kept)), _Drop((nt - 1) // 2))
            nsos = _notch_sos(p, fs) if p.notch_hz else None
            notch = _Iir(nsos) if nsos is not None else None
        else:
            sos = hp_notch_sos(p, fs)
            filt = _Iir(sos) if sos is not None else None
    elif key in ("S6", "S7"):
        if mf == "fir":
            h1, h2 = design_main_fir(fs, q, p.highpass_hz, p.lowpass_hz)
            chain = _FirChain(h1, q, h2, len(kept))
            nsos = _notch_sos(p, fs) if p.notch_hz else None
            notch = _Iir(nsos) if nsos is not None else None
        elif mf == "iir_zp":
            sos_zp = main_cascade(p, fs, zero_phase=True)
            dec = _Decimate(q)
            margin = int(fs * margin_s(p.highpass_hz, 5.0 if not p.highpass_hz else 10.0))
        else:
            iir, dec = _Iir(main_cascade(p, fs)), _Decimate(q)
        if key == "S7":
            mont = build(p.montage, record.contacts, record.shafts, set(removed))
            zero_iv = mk.zero_intervals(iv)
            excl = mk.excluded_intervals(iv)
            row_of = {c: i for i, c in enumerate(kept)}
    chunk = max(int(round(chunk_s * fs)), 1)
    first = None
    at_out = a0 // q if key in ("S6", "S7") else a0

    def ref(y):  # S7: the reference, with zeroed / excluded contacts left out at those moments (output samples j <-> input j * q)
        nonlocal at_out
        j0, j1 = at_out, at_out + y.shape[1]
        at_out = j1
        if not zero_iv and not excl:
            return mont.apply(y)

        def mask(spans):
            m = np.zeros(y.shape, bool)
            for c, v in spans.items():
                if c in row_of:
                    for s, e in v:
                        a, b = -(-s // q), -(-e // q)
                        if b > j0 and a < j1:
                            m[row_of[c], max(a, j0) - j0:min(b, j1) - j0] = True
            return m
        return mont.apply(y, mask(zero_iv), mask(excl) if excl else None)

    for a in range(a0, b0, chunk):
        if cancelled():
            raise RuntimeError("cancelled")
        b = min(b0, a + chunk)
        ra, rb = max(0, a - margin), min(n, b + margin)
        x = record.read_uv(ra, rb, kept).astype(np.float64)
        if iv:
            mk.treat_chunk(record, x, ra, kept, iv, record.shafts)
        if first is None:
            first = x[:, a - ra].copy()
        core = slice(a - ra, b - ra)
        xc = x[:, core]
        if key == "S4":
            y = xc.copy()
            for c, v in mk.zero_intervals(iv).items():
                i = kept.index(c)
                for s, e in v:
                    if e > a and s < b:
                        y[i, max(s, a) - a:min(e, b) - a] = 0.0
            yield y
        elif key == "S5":
            if mf == "iir_zp":
                yield zero_phase(sos, x - first[:, None])[:, core] if sos is not None else xc
            elif mf == "fir" and p.highpass_hz:
                xx = notch.push(xc) if notch is not None else xc
                yield filt[1].push(filt[0].push(xx - first[:, None]))
            else:
                yield filt.push(xc) if filt is not None else xc
        else:
            if mf == "fir":
                y = chain.push((notch.push(xc) if notch is not None else xc) - first[:, None])
                y = y if p.highpass_hz else y + first[:, None]
            elif mf == "iir_zp":
                y = zero_phase(sos_zp, x - first[:, None])[:, core]
                y = dec.push(y if p.highpass_hz else y + first[:, None])
            else:
                y = dec.push(iir.push(xc))
            yield ref(y) if key == "S7" else y
    if key in ("S6", "S7") and mf == "fir":  # (the delay's samples at the end)
        y = chain.flush()
        y = y if p.highpass_hz else y + first[:, None]
        yield ref(y) if key == "S7" else y
    if key == "S5" and mf == "fir" and p.highpass_hz:
        yield filt[1].push(filt[0].push(np.repeat((xc[:, -1:] if b0 > a0 else np.zeros((len(kept), 1))) - first[:, None], filt[1].n + (len(filt[0].taps) - 1) // 2, axis=1)))


def window(record, p: ProcessParams, removed, intervals: dict, key: str, t0: float, t1: float, warmup: float = WARMUP_S) -> tuple[np.ndarray, float]:
    """The stage ``key`` for [t0, t1) seconds (clamped to the record), computed with ``warmup`` seconds before it (and the FIR's delay after it). Returns (samples, the time
    of the first sample)."""
    fs, n = record.fs, record.samples
    rate, q = _rate(p, fs, key)
    hfo = key in HFO_KEYS
    warmup = min(warmup, HFO_WARMUP_S) if hfo else warmup
    a = max(0, int(np.floor((t0 - warmup) * fs / q)) * q)
    want_a, want_b = max(0, int(round(t0 * fs))), min(n, int(round(t1 * fs)))
    # (a linear-phase FIR needs the samples after the window: its delay, a few seconds at most for the main band, 0.2 s for the HFO band)
    tail = (int(fs * 1.0) if p.hfo_filter == "fir" else 0) if hfo else (int(fs * 6) if p.main_filter == "fir" else 0)
    b = min(n, want_b + tail)
    out = np.concatenate([blk for blk in blocks(record, p, removed, intervals, key, a, b) if blk.shape[1]], axis=1) if b > a else np.zeros((len(stage_rows(record, p, removed, key)), 0))
    i0 = (want_a - a) // q if q > 1 else want_a - a
    i1 = i0 + (-(-(want_b - want_a) // q) if q > 1 else want_b - want_a)
    return out[:, i0:i1].astype(np.float32), (a + i0 * q) / fs


def _hfo_blocks(record, p: ProcessParams, removed, intervals: dict, key: str, a0: int, b0: int, *, chunk_s: float = 30.0, cancelled=lambda: False):
    """``H6`` / ``H7`` of input samples [a0, b0) (see the module's description), block by block at the HFO rate."""
    from .process import design_hfo_fir, hfo_bands, hfo_cascade
    if not p.hfo_enabled:
        raise ValueError("the HFO band is off")
    fs, n = record.fs, record.samples
    kept = [c for c in record.contacts if c not in set(removed)]
    iv = {c: v for c, v in (intervals or {}).items() if c in kept}
    pb, sb = hfo_bands(p)
    q2 = int(round(fs / p.hfo_out_fs))
    hf = p.hfo_filter
    margin, lag = 0, 0
    hfir = hdrop = hiir = hsos = None
    if hf in ("fir", "fir_causal"):
        hfir = _Fir(design_hfo_fir(fs, pb, sb), len(kept))
        if hf == "fir":
            hdrop = _Drop(hfir.delay)
        else:
            lag = hfir.delay  # (the run maps the stretches out of the reference this many input samples later)
    elif hf == "iir":
        hiir = _Iir(hfo_cascade(pb, fs))
    else:
        hsos = hfo_cascade(pb, fs, zero_phase=True)
        margin = int(fs * margin_s(pb[0], 2.0))
    dec2 = _Decimate(q2)
    mont = zero_iv = excl = row_of = None
    if key == "H7":
        mont = build(p.montage, record.contacts, record.shafts, set(removed))
        zero_iv, excl = mk.zero_intervals(iv), mk.excluded_intervals(iv)
        row_of = {c: i for i, c in enumerate(kept)}
    at_out = a0 // q2

    def ref(y):
        nonlocal at_out
        j0, j1 = at_out, at_out + y.shape[1]
        at_out = j1
        if not zero_iv and not excl:
            return mont.apply(y)

        def mask(spans):
            m = np.zeros(y.shape, bool)
            for c, v in spans.items():
                if c in row_of:
                    for s_, e_ in v:
                        a_, b_ = -(-(s_ + lag) // q2), -(-(e_ + lag) // q2)
                        if b_ > j0 and a_ < j1:
                            m[row_of[c], max(a_, j0) - j0:min(b_, j1) - j0] = True
            return m
        return mont.apply(y, mask(zero_iv), mask(excl) if excl else None)

    chunk = max(int(round(chunk_s * fs)), 1)
    first = None
    for a in range(a0, b0, chunk):
        if cancelled():
            raise RuntimeError("cancelled")
        b = min(b0, a + chunk)
        ra, rb = max(0, a - margin), min(n, b + margin)
        x = record.read_uv(ra, rb, kept).astype(np.float64)
        if iv:
            mk.treat_chunk(record, x, ra, kept, iv, record.shafts)
        if first is None:
            first = x[:, a - ra].copy()
        core = slice(a - ra, b - ra)
        xc = x[:, core]
        if hf == "fir":
            y = dec2.push(hdrop.push(hfir.push(xc - first[:, None])))
        elif hf == "fir_causal":
            y = dec2.push(hfir.push(xc - first[:, None]))
        elif hf == "iir":
            y = dec2.push(hiir.push(xc - first[:, None]))
        else:
            y = dec2.push(zero_phase(hsos, x - first[:, None])[:, core])
        yield ref(y) if key == "H7" else y
    if hf == "fir" and first is not None:  # (the last ``delay`` samples of the delay-compensated stream: zeros pushed through, as the run does)
        y = dec2.push(hdrop.push(hfir.push(np.zeros((len(kept), hfir.delay)))))
        yield ref(y) if key == "H7" else y
