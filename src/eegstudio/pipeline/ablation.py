"""Ablation bench: run the same recording segments through pipeline variants (methods and step order) and compare them.

What is measured (per segment and variant), all on the final signal:
* **event retention**: 1–30 Hz RMS inside labelled event windows relative to the reference variant, divided by the same ratio in control
  windows away from every label (``retention_index``). 1.0 = the variant changes event and control alike (it does not single out the seizure);
  clearly below 1.0 = the variant removes more from the events than from the quiet background, which is the failure to watch for with ASR.
* **difference to the reference**: RMS of (variant − reference) relative to RMS of the reference, over the whole segment after the warm-up.
  For step-order variants the reference is the same configuration in the legacy order, so this isolates the effect of the order.
* repaired / ASR-reconstructed seconds, run time, whether the whole chain is causal.

No labels are created or changed here; windows come from reviewed events (d-example P1/P3) or doctor flags and are only used to place the windows.
"""
from __future__ import annotations

import copy
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from scipy import signal as sps

from . import cards
from .checks import pick_controls
from .config import make_config
from .engine.signal import output_rate
from .runner import run_record

WARMUP_S = 90.0  # skipped at the start of every segment (filter/ASR settling) when comparing


@dataclass
class Segment:
    name: str
    read: object  # (a, b) -> float64 (channels, n) in uV
    samples: int
    fs: float
    names: list[str]
    events: list[tuple[float, float]]  # event windows in seconds from the segment start
    limits: object = None

    @property
    def duration(self) -> float:
        return self.samples / self.fs


@dataclass
class Variant:
    name: str
    deltas: dict  # flat parameter key -> value ("repair.asr": True, "processing.order": [..])
    against: str = "plain"  # variant whose output is the reference for this one
    note: str = ""


PRESETS: list[Variant] = [
    Variant("plain", {}, note="项目默认：置零、保留系统参考、无 ASR、旧引擎顺序"),
    Variant("interp", {"repair.interpolate": True}, note="坏道插值"),
    Variant("interp+avg", {"repair.interpolate": True, "processing.reference": "average"}, note="插值 + 平均参考"),
    Variant("interp+robust", {"repair.interpolate": True, "processing.reference": "robust"}, note="插值 + 稳健参考（因果）"),
    Variant("asr20", {"repair.asr": True, "repair.asr_cutoff": 20.0}, note="ASR 阈值 20（常用）"),
    Variant("asr8", {"repair.asr": True, "repair.asr_cutoff": 8.0}, note="ASR 阈值 8（激进）"),
    Variant("hp1", {"processing.highpass_hz": 1.0}, note="高通 1 Hz"),
    Variant("no-notch", {"processing.notch_hz": []}, note="不陷波"),
    Variant("full", {"repair.interpolate": True, "repair.asr": True, "processing.reference": "average"}, note="插值 + ASR + 平均参考（旧引擎顺序）"),
    Variant("full:hp→repair", {"repair.interpolate": True, "repair.asr": True, "processing.reference": "average", "processing.order": ["hp_notch", "repair", "asr", "reref"]},
            against="full", note="顺序：先高通再修复"),
    Variant("full:reref→…", {"repair.interpolate": True, "repair.asr": True, "processing.reference": "average", "processing.order": ["reref", "repair", "hp_notch", "asr"]},
            against="full", note="顺序：先重参考，再修复、高通、ASR"),
    Variant("full:asr↔reref", {"repair.interpolate": True, "repair.asr": True, "processing.reference": "average", "processing.order": ["repair", "hp_notch", "reref", "asr"]},
            against="full", note="顺序：重参考在 ASR 之前"),
]


def build_config(names: list[str], base: dict | None, deltas: dict) -> dict:
    cfg = copy.deepcopy(base) if base is not None else make_config(names)
    cfg["processing"]["channels"] = list(names)
    for key, value in deltas.items():
        if key == "processing.order":
            cfg["processing"]["order"] = list(value)
        elif key == "processing.notch_hz":
            cfg["processing"]["notch_hz"] = list(value)
        else:
            section, name = key.split(".")
            if name not in cfg[section]:
                raise KeyError(key)
            cfg[section][name] = value
    return cfg


def _band_rms_windows(x: np.ndarray, fs: float, windows: list[tuple[float, float]], band=(1.0, 30.0)) -> float:
    """Root of the mean square over the given windows, channels and samples of the 1-30 Hz filtered signal (channels that are exactly zero are left out)."""
    sos = sps.butter(4, band, "bandpass", fs=fs, output="sos")
    y = sps.sosfiltfilt(sos, x, axis=1)
    acc, n = 0.0, 0
    for a, b in windows:
        seg = y[:, int(a * fs): int(b * fs)]
        alive = seg.std(axis=1) > 1e-9
        if alive.any():
            acc += float((seg[alive] ** 2).sum())
            n += int(seg[alive].size)
    return float(np.sqrt(acc / n)) if n else float("nan")


def metrics(seg: Segment, res, windows: tuple[list, list], reference, seconds: float) -> dict:
    out_fs = output_rate(res.fitted.config["processing"], res.fitted.fs)
    events, controls = windows
    m = dict(runtime_s=seconds, causal=bool(res.report["causal"]), replaced_s=float(sum(res.report["seconds"].get(k, 0.0) for k in ("interpolated", "masked_placeholder"))),
             asr_reconstructed_s=float(res.report["seconds"].get("asr_reconstructed", 0.0)), masks=len(res.fitted.masks),
             event_rms=_band_rms_windows(res.signal.astype(np.float64), out_fs, events), control_rms=_band_rms_windows(res.signal.astype(np.float64), out_fs, controls))
    if reference is not None:
        ref_event, ref_control = reference["event_rms"], reference["control_rms"]
        m["event_ratio"] = m["event_rms"] / ref_event if ref_event else float("nan")
        m["control_ratio"] = m["control_rms"] / ref_control if ref_control else float("nan")
        m["retention_index"] = m["event_ratio"] / m["control_ratio"] if m["control_ratio"] else float("nan")
        a = int(WARMUP_S * out_fs)
        d = res.signal[:, a:].astype(np.float64) - reference["signal"][:, a:]
        base = reference["signal"][:, a:]
        m["diff_rel"] = float(np.sqrt(np.mean(d ** 2)) / max(np.sqrt(np.mean(base ** 2)), 1e-12))
    return m


@dataclass
class BenchResult:
    rows: list[dict] = field(default_factory=list)
    segments: list[dict] = field(default_factory=list)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(dict(rows=self.rows, segments=self.segments), ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def run_bench(segments: list[Segment], variants: list[Variant] = PRESETS, base_config: dict | None = None, progress=None) -> BenchResult:
    """Every variant on every segment. The reference variants (``against``) are run first so the others can be compared with them."""
    result = BenchResult()
    names_order = [v.name for v in variants]
    for v in variants:
        if v.against != v.name and v.against not in names_order:
            raise ValueError(f"variant {v.name!r} refers to unknown reference {v.against!r}")
    total, done = len(segments) * len(variants), 0
    for seg in segments:
        controls = pick_controls(seg.duration, seg.events, [], n=5, length=60.0)
        windows = ([(max(0.0, a), min(seg.duration, b)) for a, b in seg.events], controls)
        result.segments.append(dict(name=seg.name, duration=seg.duration, events=seg.events, controls=controls, channels=len(seg.names), fs=seg.fs))
        outputs: dict[str, dict] = {}
        ordered, left = [], list(variants)
        while left:  # a variant runs after the one it is compared with
            ready = [v for v in left if v.against == v.name or v.against in {o.name for o in ordered}]
            if not ready:
                raise ValueError("circular references between variants")
            ordered += ready
            left = [v for v in left if v not in ready]
        for v in ordered:
            cfg = build_config(seg.names, base_config, v.deltas)
            t = time.time()
            res = run_record(seg.read, seg.samples, seg.fs, seg.names, cfg, limits=seg.limits)
            seconds = time.time() - t
            ref = outputs.get(v.against) if v.against != v.name else None
            m = metrics(seg, res, windows, ref, seconds)
            outputs[v.name] = dict(event_rms=m["event_rms"], control_rms=m["control_rms"], signal=res.signal.astype(np.float64))
            result.rows.append(dict(segment=seg.name, variant=v.name, against=v.against if v.against != v.name else "", note=v.note, **m))
            done += 1
            if progress:
                progress(done / total, f"{seg.name} · {v.name}")
    return result


# ---------------------------------------------------------------------------------------------------- report
def _med(rows, key):
    vals = [r[key] for r in rows if key in r and np.isfinite(r[key])]
    return float(np.median(vals)) if vals else float("nan")


def markdown(result: BenchResult, title: str = "消融实验报告") -> str:
    lines = [f"# {title}", "", f"片段 {len(result.segments)} 个：" + "；".join(f"{s['name']}（{s['duration'] / 60:.0f} min，{s['channels']} 导，{len(s['events'])} 个事件窗，{len(s['controls'])} 个对照窗）" for s in result.segments), ""]
    lines += ["指标说明：**事件保留比** = 变体在事件窗内 1–30 Hz RMS / 参考；**对照保留比** = 同样在远离标签的对照窗；**保留指数** = 事件保留比 / 对照保留比（≈1：对发作与背景一视同仁；明显 < 1：更多地削弱了发作段）；**与参考差** = RMS(变体−参考)/RMS(参考)。", ""]
    variants = list(dict.fromkeys(r["variant"] for r in result.rows))
    lines += ["## 各变体（各片段的中位数）", "", "| 变体 | 说明 | 参考 | 事件保留比 | 对照保留比 | 保留指数 | 与参考差 | 修复 s | ASR 重构 s | 用时 s | 因果 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in variants:
        rows = [r for r in result.rows if r["variant"] == v]
        f = lambda k, d=3: "—" if np.isnan(_med(rows, k)) else f"{_med(rows, k):.{d}f}"
        lines.append(f"| {v} | {rows[0]['note']} | {rows[0]['against'] or '—'} | {f('event_ratio')} | {f('control_ratio')} | {f('retention_index')} | {f('diff_rel')} | {f('replaced_s', 0)} | {f('asr_reconstructed_s', 0)} | {f('runtime_s', 1)} | {'是' if all(r['causal'] for r in rows) else '否'} |")
    lines += ["", "## 逐片段", ""]
    for s in result.segments:
        lines += [f"### {s['name']}", "", "| 变体 | 事件保留比 | 对照保留比 | 保留指数 | 与参考差 |", "|---|---|---|---|---|"]
        for r in [r for r in result.rows if r["segment"] == s["name"]]:
            g = lambda k: "—" if k not in r or not np.isfinite(r[k]) else f"{r[k]:.3f}"
            lines.append(f"| {r['variant']} | {g('event_ratio')} | {g('control_ratio')} | {g('retention_index')} | {g('diff_rel')} |")
        lines.append("")
    return "\n".join(lines)
