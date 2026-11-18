"""Quality masks for the viewer: geometry of the visible masks, a whole-record density strip, the bad-channel list, and the person's
overrides (dismiss a false alarm / add a bad stretch) that feed back into the pipeline as a modified first-round fit.

Mask item: ``{channel, start, end, reason, status}`` (seconds from the record start; status invalid | unknown | suspect | reconstructed).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

STATUS_COLORS = {"invalid": "#d0364a", "unknown": "#6b7a89", "suspect": "#e0a020", "reconstructed": "#3a78c8"}
STATUS_NAMES = {"invalid": "无效", "unknown": "未知", "suspect": "疑似", "reconstructed": "重构"}
HARD = ("invalid", "unknown")


def mask_id(m: dict) -> str:
    key = f"{m['channel']}|{round(m['start'], 3)}|{round(m['end'], 3)}|{m.get('reason', '')}|{m.get('status', 'invalid')}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def load_quality(folder: str | Path) -> dict:
    return json.loads((Path(folder) / "quality.json").read_text(encoding="utf-8"))


def visible_masks(masks: list[dict], names: list[str], t0: float, t1: float, statuses=None) -> list[dict]:
    """Masks overlapping [t0, t1) on channels in ``names`` as rectangles in view fractions: ``row`` (index in ``names``), ``x0``, ``x1``."""
    index = {n: i for i, n in enumerate(names)}
    span = t1 - t0
    out = []
    for m in masks:
        if m["channel"] not in index or m["end"] <= t0 or m["start"] >= t1:
            continue
        if statuses is not None and m.get("status", "invalid") not in statuses:
            continue
        out.append(dict(row=index[m["channel"]], x0=(max(m["start"], t0) - t0) / span, x1=(min(m["end"], t1) - t0) / span,
                        status=m.get("status", "invalid"), reason=m.get("reason", ""), id=mask_id(m)))
    return out


def overview_strip(masks: list[dict], duration: float, bins: int, n_channels: int, statuses=HARD) -> np.ndarray:
    """Fraction of channels masked in each of ``bins`` equal time bins (0..1), for the overview bar."""
    acc = np.zeros(bins)
    edge = duration / bins
    for m in masks:
        if m.get("status", "invalid") not in statuses:
            continue
        a, b = max(m["start"], 0.0), min(m["end"], duration)
        if b <= a:
            continue
        i0, i1 = int(a // edge), min(int(np.ceil(b / edge)), bins)
        for i in range(i0, i1):
            acc[i] += max(0.0, min(b, (i + 1) * edge) - max(a, i * edge)) / edge
    return np.clip(acc / max(n_channels, 1), 0.0, 1.0)


def bad_list(masks: list[dict], statuses=HARD, min_seconds: float = 0.0) -> list[dict]:
    """The list shown next to the viewer: one row per masked stretch, sorted by time; ``id`` is stable for overrides."""
    rows = [dict(id=mask_id(m), channel=m["channel"], start=m["start"], end=m["end"], duration=m["end"] - m["start"], reason=m.get("reason", ""),
                 status=m.get("status", "invalid")) for m in masks if m.get("status", "invalid") in statuses and m["end"] - m["start"] >= min_seconds]
    return sorted(rows, key=lambda r: (r["start"], r["channel"]))


def seconds_per_channel(masks: list[dict], statuses=HARD) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in masks:
        if m.get("status", "invalid") in statuses:
            out[m["channel"]] = out.get(m["channel"], 0.0) + (m["end"] - m["start"])
    return out


# ------------------------------------------------------------------------------------------------ overrides
@dataclass
class QcOverride:
    action: str  # "dismiss": this is not a bad stretch | "add": mark this stretch bad
    channel: str
    start: float
    end: float
    by: str
    note: str = ""
    at: str = ""
    target: str = ""  # id of the mask that was dismissed (informational)
    status: str = ""  # dismiss only masks of this status ("" = every hard mask); the viewer sets it so an 'invalid' dismissal never deletes 'unknown' processing states

    def __post_init__(self):
        if self.action not in ("dismiss", "add"):
            raise ValueError("action must be 'dismiss' or 'add'")
        if not (np.isfinite(self.start) and np.isfinite(self.end)) or self.end <= self.start:
            raise ValueError("an override needs a finite start < end")
        if not self.by.strip():
            raise ValueError("an override needs the name of the person who made it")
        if not self.at:
            self.at = datetime.now(timezone.utc).isoformat(timespec="seconds")


def _subtract(rows: list[tuple[float, float, dict]], a: float, b: float) -> list[tuple[float, float, dict]]:
    out = []
    for s, e, meta in rows:
        if e <= a or s >= b:
            out.append((s, e, meta))
            continue
        if s < a:
            out.append((s, a, meta))
        if e > b:
            out.append((b, e, meta))
    return out


def apply_overrides(masks: list[dict], overrides: list[QcOverride]) -> list[dict]:
    """Masks after the person's decisions, applied in order. A dismissal removes exactly its time range from that channel's hard masks
    (a mask partly covered is split); an addition becomes an 'invalid' mask with reason 'manual'. Touching masks of one channel and
    status are merged."""
    per: dict[str, list[tuple[float, float, dict]]] = {}
    for m in masks:
        per.setdefault(m["channel"], []).append((m["start"], m["end"], m))
    for o in overrides:
        rows = per.setdefault(o.channel, [])
        if o.action == "dismiss":
            def dismissible(r):  # only hard masks can be dismissed, and only of the requested status when one is given
                st = r[2].get("status", "invalid")
                return st in HARD and (not o.status or st == o.status)

            keep = [r for r in rows if not dismissible(r)]
            hard = [r for r in rows if dismissible(r)]
            per[o.channel] = keep + _subtract(hard, o.start, o.end)
        else:
            rows.append((o.start, o.end, dict(channel=o.channel, reason="manual", status="invalid")))
    out = []
    for ch, rows in per.items():
        by_status: dict[str, list[tuple[float, float, dict]]] = {}
        for s, e, meta in rows:
            by_status.setdefault(meta.get("status", "invalid"), []).append((s, e, meta))
        for status, items in by_status.items():
            merged: list[list] = []
            for s, e, meta in sorted(items, key=lambda r: r[0]):
                if merged and s <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], e)
                    reasons = set(filter(None, (merged[-1][2].get("reason", "") + ";" + meta.get("reason", "")).split(";")))
                    merged[-1][2] = dict(merged[-1][2], reason=";".join(sorted(reasons)))
                else:
                    merged.append([s, e, dict(meta)])
            out.extend(dict(m, channel=ch, start=s, end=e, status=status) for s, e, m in merged)
    return sorted(out, key=lambda m: (m["start"], m["channel"]))


def save_overrides(path: str | Path, overrides: list[QcOverride]) -> None:
    Path(path).write_text(json.dumps([asdict(o) for o in overrides], ensure_ascii=False, indent=1), encoding="utf-8")


def load_overrides(path: str | Path) -> list[QcOverride]:
    p = Path(path)
    return [QcOverride(**d) for d in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else []
