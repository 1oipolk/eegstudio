"""Event-level scoring in the style of SzCORE (Dan et al. 2024): reference events are widened by a pre-ictal tolerance before and a post-ictal tolerance after;
a hypothesis event that overlaps a widened reference is a true positive (one per reference), otherwise a false positive. As in SzCORE the hypothesis events
are first merged when closer than ``merge_gap`` seconds and cut into pieces of at most ``max_len`` seconds. Numbers: sensitivity, precision, F1, false positives
per 24 h, and the onset delay of every detected reference. Times in seconds; ``duration`` is the length of the scored material.
"""
from __future__ import annotations

from dataclasses import dataclass, field


def merge_close(events: list[tuple[float, float]], gap: float) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for s, e in sorted(events):
        if out and s - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def split_long(events: list[tuple[float, float]], max_len: float) -> list[tuple[float, float]]:
    out = []
    for s, e in events:
        while e - s > max_len:
            out.append((s, s + max_len))
            s += max_len
        out.append((s, e))
    return out


@dataclass
class Score:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    duration: float = 0.0
    delays: list[float] = field(default_factory=list)  # hypothesis start - reference start, for detected references
    detail: list[dict] = field(default_factory=list)

    @property
    def sensitivity(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else float("nan")

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else float("nan")

    @property
    def f1(self) -> float:
        s, p = self.sensitivity, self.precision
        return 2 * s * p / (s + p) if s == s and p == p and s + p > 0 else float("nan")

    @property
    def fp_per_24h(self) -> float:
        return self.fp / (self.duration / 86400) if self.duration else float("nan")

    def add(self, other: "Score") -> "Score":
        return Score(self.tp + other.tp, self.fp + other.fp, self.fn + other.fn, self.duration + other.duration, self.delays + other.delays, self.detail + other.detail)

    def as_dict(self) -> dict:
        return dict(tp=self.tp, fp=self.fp, fn=self.fn, hours=self.duration / 3600, sensitivity=self.sensitivity, precision=self.precision, f1=self.f1, fp_per_24h=self.fp_per_24h,
                    median_delay_s=sorted(self.delays)[len(self.delays) // 2] if self.delays else float("nan"))


def score_events(ref: list[tuple[float, float]], hyp: list[tuple[float, float]], duration: float, pre: float = 30.0, post: float = 60.0, merge_gap: float = 90.0,
                 max_len: float = 300.0) -> Score:
    hyp = split_long(merge_close(hyp, merge_gap), max_len)
    sc = Score(duration=duration)
    claimed = [False] * len(hyp)
    for rs, re_ in sorted(ref):
        lo, hi = rs - pre, re_ + post
        hits = [i for i, (hs, he) in enumerate(hyp) if hs < hi and he > lo]
        if hits:
            sc.tp += 1
            claimed[hits[0]] = True
            for i in hits:
                claimed[i] = True
            sc.delays.append(hyp[hits[0]][0] - rs)
            sc.detail.append(dict(ref=(rs, re_), hit=hyp[hits[0]], delay=hyp[hits[0]][0] - rs))
        else:
            sc.fn += 1
            sc.detail.append(dict(ref=(rs, re_), hit=None, delay=None))
    sc.fp = sum(1 for c in claimed if not c)
    return sc
