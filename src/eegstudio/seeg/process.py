"""The sEEG processing chain: high-pass, (notch), low-pass + decimation, reference, and the HFO band-pass branch (Qt-free, streaming, bounded memory).

Main band (default 0.5-120 Hz, 500 Hz out, chosen with the person from the sEEG epilepsy literature, ``docs/p23_seeg_survey.md`` 2.5)::

    uV  ->  high-pass 0.5 Hz (2nd order Butterworth, causal)  ->  [notch 50 Hz (+ harmonics), off by default]  ->  low-pass (6th order Butterworth, causal)
        ->  decimate by fs/out_fs  ->  reference (``montage``: average global / per shaft, bipolar, or none)

The filters start in their steady state for the first sample (no start-up transient from the DC offset). The notch is off by default: the contacts of the 5-6 data
carry no 50 Hz line (``p23`` 1.5), and ACNS / Landre advise looking at the recording without a notch first; a line is reported by the quality aids instead.
Every contact the person removed is left out of the chain and of the reference.

HFO branch (optional, **stored**): the ORIGINAL signal (not the main chain's output) through its own linear-phase FIR band-pass (equiripple, ripple 80-240 Hz /
fast ripple 250-490 Hz after the multicentre protocol, or a custom band), decimated to ``hfo_out_fs`` and referenced like the main band, rows named ``<row>`` in a file of
their own. The FIR is applied causally and its constant delay is taken out afterwards, so a sample uses up to ``delay`` (a fraction of a second) of the future: this
branch is marked retrospective in ``result.json``. Linear-phase FIR is used because IIR filters ring more on sharp transients (Benar 2010, "false ripples").

Chunked streaming gives the same result for any chunk size (tested against the one-shot filters).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from scipy import signal

from .montage import Montage, MontageSpec, build
from .record import SeegRecord

HFO_PRESETS = {"ripple": dict(passband=(80.0, 240.0), stopband=(70.0, 250.0)), "fast_ripple": dict(passband=(250.0, 490.0), stopband=(240.0, 500.0))}
RESULT_VERSION = 1


class Cancelled(Exception):
    pass


@dataclass
class ProcessParams:
    highpass_hz: float | None = 0.5
    notch_hz: float | None = None  # None: no notch
    notch_harmonics: bool = False
    lowpass_hz: float = 120.0
    out_fs: float = 500.0
    montage: MontageSpec = field(default_factory=MontageSpec)
    hfo_enabled: bool = False
    hfo_preset: str = "ripple"  # ripple | fast_ripple | custom
    hfo_band: tuple[float, float] | None = None  # custom pass band
    hfo_out_fs: float = 1000.0

    def to_json(self) -> dict:
        d = asdict(self)
        d["montage"] = self.montage.to_json()
        d["hfo_band"] = list(self.hfo_band) if self.hfo_band else None
        return d

    @classmethod
    def from_json(cls, d: dict | None) -> "ProcessParams":
        d = dict(d or {})
        d["montage"] = MontageSpec.from_json(d.get("montage"))
        if d.get("hfo_band"):
            d["hfo_band"] = tuple(d["hfo_band"])
        return cls(**d)

    def problems(self, fs: float) -> list[str]:
        out = []
        q = fs / self.out_fs
        if abs(q - round(q)) > 1e-6 or q < 1:
            out.append(f"输出采样率 {self.out_fs:g} Hz 必须能整除记录采样率 {fs:g} Hz")
        if self.lowpass_hz >= self.out_fs / 2:
            out.append("低通必须低于输出采样率的一半")
        if self.highpass_hz is not None and self.highpass_hz >= self.lowpass_hz:
            out.append("高通必须低于低通")
        if self.notch_hz is not None and self.notch_hz >= fs / 2:
            out.append("陷波频率必须低于奈奎斯特频率")
        if self.hfo_enabled:
            if self.hfo_preset not in (*HFO_PRESETS, "custom"):
                out.append(f"HFO 预设 {self.hfo_preset!r} 不认识")
            try:
                pb, sb = hfo_bands(self)
                if sb[1] > self.hfo_out_fs / 2 or sb[1] > fs / 2:  # (the stop band may start at the output's Nyquist: the fast-ripple protocol has it at 500 Hz for 1000 Hz)
                    out.append("HFO 带通的上阻带必须低于输出采样率的一半")
                q2 = fs / self.hfo_out_fs
                if abs(q2 - round(q2)) > 1e-6 or q2 < 1:
                    out.append(f"HFO 输出采样率 {self.hfo_out_fs:g} Hz 必须能整除记录采样率 {fs:g} Hz")
            except ValueError as e:
                out.append(str(e))
        return out


def hfo_bands(p: ProcessParams) -> tuple[tuple[float, float], tuple[float, float]]:
    """(pass band, stop edges) of the HFO band-pass."""
    if p.hfo_preset in HFO_PRESETS:
        d = HFO_PRESETS[p.hfo_preset]
        return d["passband"], d["stopband"]
    if not p.hfo_band or not (0 < p.hfo_band[0] < p.hfo_band[1]):
        raise ValueError("自定义 HFO 带通需要 0 < 下限 < 上限")
    lo, hi = p.hfo_band
    return (lo, hi), (max(lo - 10.0, 1.0), hi + 10.0)


def design_hfo_fir(fs: float, passband: tuple[float, float], stopband: tuple[float, float]) -> np.ndarray:
    """Equiripple linear-phase band-pass (Remez), odd length. ``stopband``: the two stop edges (below and above the pass band)."""
    tw = min(passband[0] - stopband[0], stopband[1] - passband[1])
    numtaps = int(np.ceil(4.0 * fs / tw)) | 1
    return signal.remez(numtaps, [0, stopband[0], passband[0], passband[1], stopband[1], fs / 2], [0, 1, 0], weight=[3, 1, 3], fs=fs, maxiter=200)


def main_cascade(p: ProcessParams, fs: float) -> np.ndarray:
    """The causal IIR cascade of the main band as second-order sections."""
    secs = []
    if p.highpass_hz:
        secs.append(signal.butter(2, p.highpass_hz, "highpass", fs=fs, output="sos"))
    if p.notch_hz:
        f = p.notch_hz
        while f < fs / 2 - 1.0:
            secs.append(signal.tf2sos(*signal.iirnotch(f, 30.0, fs=fs)))
            if not p.notch_harmonics:
                break
            f += p.notch_hz
    secs.append(signal.butter(6, p.lowpass_hz, "lowpass", fs=fs, output="sos"))
    return np.vstack(secs)


class _Iir:
    """Streaming sos cascade; starts in the steady state of the first sample of each row."""

    def __init__(self, sos: np.ndarray):
        self.sos, self.zi = sos, None

    def push(self, x: np.ndarray) -> np.ndarray:
        if self.zi is None:
            self.zi = signal.sosfilt_zi(self.sos)[:, None, :] * x[:, 0][None, :, None]
        y, self.zi = signal.sosfilt(self.sos, x, axis=1, zi=self.zi)
        return y


class _Fir:
    """Streaming causal FIR by FFT convolution (overlap-save): output k belongs to input k, filter delay ``(L-1)//2`` not yet removed."""

    def __init__(self, taps: np.ndarray, rows: int):
        self.taps = taps
        self.tail = np.zeros((rows, len(taps) - 1))
        self.delay = (len(taps) - 1) // 2

    def push(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.tail, x], axis=1)
        y = signal.fftconvolve(buf, self.taps[None, :], mode="valid", axes=1)
        self.tail = buf[:, buf.shape[1] - (len(self.taps) - 1):]
        return y


class _Drop:
    """Drops the first ``n`` samples of a stream (the delay of a linear-phase FIR)."""

    def __init__(self, n: int):
        self.n = n

    def push(self, x: np.ndarray) -> np.ndarray:
        k = min(self.n, x.shape[1])
        self.n -= k
        return x[:, k:]


class _Decimate:
    """Keeps the samples of the stream whose global index is a multiple of q."""

    def __init__(self, q: int):
        self.q, self.seen = q, 0

    def push(self, x: np.ndarray) -> np.ndarray:
        first = (-self.seen) % self.q
        self.seen += x.shape[1]
        return x[:, first::self.q]


class _Writer:
    def __init__(self, path: Path, rows: int, total: int, dtype):
        self.mm = np.lib.format.open_memmap(path, mode="w+", dtype=dtype, shape=(rows, total))
        self.at, self.total = 0, total

    def write(self, y: np.ndarray) -> None:
        if y.shape[1]:
            if self.at + y.shape[1] > self.total:
                raise RuntimeError("more output samples than planned")
            self.mm[:, self.at:self.at + y.shape[1]] = y
            self.at += y.shape[1]

    def abort(self) -> None:
        self.mm = None  # (release the file: it cannot be deleted while mapped)

    def close(self) -> None:
        if self.at != self.total:
            raise RuntimeError(f"wrote {self.at} of {self.total} output samples")
        self.mm.flush()
        del self.mm


def process_record(record: SeegRecord, params: ProcessParams, left_out: set[str] | frozenset[str], out_dir: str | Path, *, chunk_s: float = 30.0,
                   progress=None, cancelled=lambda: False, store_dtype=np.float32, extra: dict | None = None) -> dict:
    """Runs the chain over the whole record and writes ``main.npy`` (+ ``hfo.npy``) and ``result.json`` into ``out_dir`` (replaced atomically). Returns result.json's content."""
    t0 = time.time()
    fs = record.fs
    probs = params.problems(fs)
    if probs:
        raise ValueError("; ".join(probs))
    contacts = record.contacts
    left = set(left_out) & set(contacts)
    kept = [c for c in contacts if c not in left]
    if not kept:
        raise ValueError("no contact left to process")
    no_gain = [c for c in kept if record.gain(c) is None]
    if no_gain:
        raise ValueError(f"no verified gain for {no_gain[:5]}: cannot scale to uV")
    mont: Montage = build(params.montage, contacts, record.shafts, left)
    if not mont.names:
        raise ValueError("the reference gives no row (" + "; ".join(mont.dropped[:3]) + ")")
    n = record.samples
    q = int(round(fs / params.out_fs))
    n_main = -(-n // q)
    out_dir = Path(out_dir)
    part = out_dir.with_name(out_dir.name + ".partial")
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    rows = len(kept)
    iir, dec = _Iir(main_cascade(params, fs)), _Decimate(q)
    wm = _Writer(part / "main.npy", len(mont.names), n_main, store_dtype)
    hfo = None
    if params.hfo_enabled:
        pb, sb = hfo_bands(params)
        taps = design_hfo_fir(fs, pb, sb)
        q2 = int(round(fs / params.hfo_out_fs))
        n_hfo = -(-n // q2)
        fir, drop, dec2 = _Fir(taps, rows), None, _Decimate(q2)
        drop = _Drop(fir.delay)
        wh = _Writer(part / "hfo.npy", len(mont.names), n_hfo, store_dtype)
        hfo = dict(passband=list(pb), stopband=list(sb), taps=len(taps), delay_s=fir.delay / fs, out_fs=params.hfo_out_fs, samples=n_hfo)
    chunk = max(int(round(chunk_s * fs)), 1)
    first = None
    try:
        for a in range(0, n, chunk):
            if cancelled():
                raise Cancelled(record.id)
            b = min(n, a + chunk)
            x = record.read_uv(a, b, kept).astype(np.float64)
            if first is None:
                first = x[:, 0].copy()
            wm.write(mont.apply(dec.push(iir.push(x))))
            if hfo is not None:
                wh.write(mont.apply(dec2.push(drop.push(fir.push(x - first[:, None])))))
            if progress:
                progress(b / n)
        if hfo is not None:  # the last ``delay`` samples of the delay-compensated stream: push zeros through the filter (zero extension at the end)
            wh.write(mont.apply(dec2.push(drop.push(fir.push(np.zeros((rows, fir.delay)))))))
        wm.close()
        if hfo is not None:
            wh.close()
    except BaseException:
        wm.abort()
        if hfo is not None:
            wh.abort()
        shutil.rmtree(part, ignore_errors=True)
        raise
    res = dict(version=RESULT_VERSION, record=record.id, params=params.to_json(), fs_in=fs, samples_in=n, left_out=sorted(left), kept=kept,
               rows=mont.names, montage=params.montage.label(), dropped=mont.dropped, groups=mont.groups,
               main=dict(fs=params.out_fs, samples=n_main, band=[params.highpass_hz, params.lowpass_hz], causal=True, filter="Butterworth IIR (causal)",
                         notch=None if not params.notch_hz else dict(hz=params.notch_hz, harmonics=params.notch_harmonics)),
               hfo=None if hfo is None else dict(hfo, causal=False, filter="linear-phase FIR (Remez), delay taken out: retrospective by the delay"),
               signal_sha256=record.meta.get("extraction", {}).get("signal_sha256", ""), seconds=round(time.time() - t0, 2), **(extra or {}))
    (part / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    aside = out_dir.with_name(out_dir.name + ".old")
    if aside.exists():
        shutil.rmtree(aside, ignore_errors=True)
    if out_dir.exists():
        try:
            os.replace(out_dir, aside)  # atomic: when a viewer still maps the old result (Windows) this fails and the old result is left whole
        except PermissionError as e:
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError("旧的处理结果还被打开着（查看器占用），先放开它再重新处理；旧结果没有动") from e
    os.replace(part, out_dir)
    shutil.rmtree(aside, ignore_errors=True)
    return res
