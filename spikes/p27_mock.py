"""P27: mock records with textbook bad channels, run through the REAL first-round code (``fit_qc`` and the detectors it uses).

The figures of ``p27_bad_channel_figs.py`` are drawn from these signals and from what the engine reports for them, so every interval, threshold and number on a
figure is measured, not typed in.

    PYTHONPATH=src ../prep/.venv/Scripts/python.exe -X utf8 spikes/p27_mock.py      (prints what the engine finds for each scenario)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eegstudio.pipeline.config import make_config  # noqa: E402
from eegstudio.pipeline.runner import adc_limits, diagnostic_detector, fit_qc  # noqa: E402

FS = 500.0
GAIN = 0.09765625  # uV per count: the ADC step of all 193 real records (P26)
CLIP_COUNTS = 32255  # the level at which the real hardware clips (estimated from the data by the application)
CLIP_UV = CLIP_COUNTS * GAIN
NAMES = ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2", "F7", "F8", "T3", "T4", "T5", "T6", "Fz", "Cz", "Pz"]


def background(seconds: float, seed: int = 0, n: int = len(NAMES)) -> np.ndarray:
    """Plausible scalp EEG: 1-30 Hz noise (about 12 uV rms) + a 10 Hz rhythm, a little of it shared between the channels (the common signal)."""
    rng = np.random.default_rng(seed)
    m = int(seconds * FS)
    sos = signal.butter(4, [1, 30], "bandpass", fs=FS, output="sos")
    x = signal.sosfilt(sos, rng.standard_normal((n, m + 1000)), axis=1)[:, 1000:]
    x *= 12.0 / x.std()
    shared = signal.sosfilt(sos, rng.standard_normal(m + 1000))[1000:]  # a source that reaches every electrode (volume conduction): neighbouring channels correlate, as in real EEG
    x = np.sqrt(0.45) * x + np.sqrt(0.55) * rng.uniform(0.6, 1.4, (n, 1)) * (12.0 * shared / shared.std())[None]
    t = np.arange(m) / FS
    for i in range(n):
        x[i] += 8.0 * np.sin(2 * np.pi * 10 * t + rng.uniform(0, 6.28))
    return x


def quantize(x: np.ndarray) -> np.ndarray:
    """What the ADC delivers: whole counts, clipped at the hardware level."""
    return np.clip(np.rint(x / GAIN), -CLIP_COUNTS, CLIP_COUNTS) * GAIN


def run(x: np.ndarray, **quality):
    """The real first round over a mock record. Returns (QcFit, config)."""
    cfg = make_config(NAMES, quality=quality) if quality else make_config(NAMES)
    names = NAMES[: len(x)]
    limits = adc_limits([GAIN] * len(names))
    read = lambda a, b: x[:, a:b]  # noqa: E731
    return fit_qc(read, x.shape[1], FS, names, cfg, limits), cfg


def gains_of(x: np.ndarray):
    """The anti-phase evidence the diagnostic detector collects: per channel, its gain on the common signal in every update (1 s grid, 2 s window) whose common signal swings >= 500 uV p-p."""
    cfg = make_config(NAMES)
    d = diagnostic_detector(FS, NAMES[: len(x)], cfg, adc_limits([GAIN] * len(x)))
    d.feed(x)
    return d


# ------------------------------------------------------------------------------------------------ scenarios
def flat():
    """C3 goes flat (electrode off / cable): the same count for 5 s."""
    x = background(16, 1)
    i = NAMES.index("C3")
    a, b = int(5 * FS), int(10 * FS)
    x = quantize(x)
    x[i, a:b] = x[i, a]
    return x, dict(channel="C3", t0=5.0, t1=10.0)


def stuck_clip():
    """Cz: one short clipped blip (0.2 s) and later a channel stuck at the rail for 3 s (a 2 Hz swing on an offset that clips at every positive peak, nothing on the other channels)."""
    x = background(16, 2)
    i = NAMES.index("Cz")
    t = np.arange(x.shape[1]) / FS
    blip = (t > 3.0) & (t < 3.2)
    x[i, blip] += 4500 * np.sin(np.pi * (t[blip] - 3.0) / 0.2)  # one 0.2 s excursion past the rail
    run_ = (t >= 7.0) & (t < 10.0)
    x[i, run_] += 2300 + 2700 * np.sin(2 * np.pi * 2 * (t[run_] - 7.0) + 0.3)  # a 2 Hz swing riding on an offset: it clips at every positive peak
    return quantize(x), dict(channel="Cz", blip=(3.0, 3.2), run=(7.0, 10.0))


def head_swing(amp: float, fs_hz: float = 1.0, t0: float = 6.0, t1: float = 12.0, seed: int = 3):
    """Every channel carries the same slow swing (the reference / a movement), with a smooth onset and offset. amp > about 3150 clips it on all channels."""
    x = background(18, seed)
    t = np.arange(x.shape[1]) / FS
    env = np.zeros_like(t)
    m = (t >= t0) & (t < t1)
    env[m] = np.hanning(m.sum()) ** 0.5
    sw = amp * env * np.sin(2 * np.pi * fs_hz * (t - t0))
    x = x + sw[None]
    return quantize(x), dict(t0=t0, t1=t1, amp=amp, swing=sw)


def own_artifact():
    """T3 gets its own slow 1500 uV wave (a movement of that electrode, 1 s); later a whole-head swing of 1800 uV that every channel carries equally."""
    x = background(20, 4)
    t = np.arange(x.shape[1]) / FS
    i = NAMES.index("T3")
    m = (t >= 5.0) & (t < 6.0)
    x[i, m] += 1700 * np.sin(2 * np.pi * 1.0 * (t[m] - 5.0))
    m2 = (t >= 12.0) & (t < 16.0)
    sw = np.zeros_like(t)
    sw[m2] = 1800 * np.hanning(m2.sum()) ** 0.5 * np.sin(2 * np.pi * 1.2 * (t[m2] - 12.0))
    x = x + sw[None]
    # a single-sample jump of 320 uV on F4 (an electrode pop)
    j = NAMES.index("F4")
    x[j, int(9.0 * FS):] += 320
    return quantize(x), dict(channel="T3", art=(5.0, 6.0), swing=(12.0, 16.0), pop=("F4", 9.0))


def anti_phase():
    """C4 is recorded against another reference: it carries the common signal upside down (gain -1). The common signal is a 1 Hz rhythm of 400 uV amplitude."""
    x = background(24, 5)
    t = np.arange(x.shape[1]) / FS
    com = 400.0 * np.sin(2 * np.pi * 1.0 * t)
    x = x + com[None]
    i = NAMES.index("C4")
    x[i] = x[i] - 2 * com  # = (own) - common
    return quantize(x), dict(channel="C4", common=com)


def soft_rules():
    """Three electrodes that fail in the 'shape' rules (second round, only the calibration is affected): Fp2 has almost no signal (std < 0.1 uV, but not exactly flat),
    F8 picks up mains that drifted to 50.7 Hz (the 50 Hz notch of the detector does not remove it), O1 is broadband noise (EMG-like, not correlated with the others)."""
    x = background(16, 6)
    t = np.arange(x.shape[1]) / FS
    rng = np.random.default_rng(7)
    x[NAMES.index("F8")] += 45.0 * np.sin(2 * np.pi * 50.7 * t)
    x[NAMES.index("O1")] = 70.0 * rng.standard_normal(x.shape[1])
    x = quantize(x)
    x[NAMES.index("Fp2")] = GAIN * rng.integers(0, 2, x.shape[1])  # toggles between two counts: std 0.049 uV
    return x, dict(low="Fp2", line="F8", noisy="O1")


if __name__ == "__main__":
    for name, fn in [("flat", flat), ("stuck_clip", stuck_clip), ("head_swing_clipping", lambda: head_swing(4500)), ("head_swing_2000+", lambda: head_swing(1800)), ("own_artifact", own_artifact), ("anti_phase", anti_phase)]:
        x, meta = fn()
        qc, cfg = run(x)
        print(f"\n== {name}  (clip level +-{CLIP_UV:.0f} uV; estimated: {qc.clip})")
        for kind, items in (("MASK", qc.masks), ("FLAG", qc.flags), ("CAL ", qc.calibration)):
            by = {}
            for r in items:
                by.setdefault((r["channel"], r["reason"], r["status"]), []).append((round(r["start"], 2), round(r["end"], 2), round(r.get("lead", 0), 2)))
            for k, v in list(by.items())[:8]:
                print(f"  {kind} {k}: {len(v)} rows, first {v[0]} last {v[-1]}")
