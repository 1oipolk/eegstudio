"""The doctor's LOG lines -> start / end markers -> doctor-track candidates (Qt-free).

The rules are the legacy ones (``labels.onset_pattern``, ``end_pattern``, ``uncertain_pattern``, ``pair_max_seconds``) plus the whole words
``EEGs`` and ``Ss`` (case-insensitive) as onset words. Everything the rules produce is a *candidate* with ``status = pending``: nothing here
is a final label. The rule set that produced the candidates is saved with the labels (``RULES_VERSION`` + the patterns).
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field

from ..pipeline.config import defaults

RULES_VERSION = 4  # 1 = legacy patterns, 2 = + EEGs / Ss, 3 = + categories of the doctor's marks, 4 = + the end words off / over, device lines never a marker
DEVICE_PATTERN = r"^(RESET (ON|OFF)|REC START|PAT |MARK (ON|OFF)|A1\+A2|IMP CHECK|掉线|下机)"  # the recorder's own lines (RESET OFF, MARK OFF, A1+A2 OFF ...)
END_WORDS = r"(?<![A-Za-z])(?:off|over)(?![A-Za-z])"  # whole words: --OFF, EPC-OFF, over 1min; not offset, recover (2026-12-04)


def default_rules() -> dict:
    d = defaults()["labels"]
    extra = r"(?<![A-Za-z0-9_])(?:EEGs|Ss)(?![A-Za-z0-9_])"
    rules = dict(version=RULES_VERSION, onset_pattern=d["onset_pattern"] + "|" + extra, end_pattern="epc|end|(?:" + d["end_pattern"] + ")|" + END_WORDS, device_pattern=DEVICE_PATTERN,
                 uncertain_pattern=d["uncertain_pattern"], pair_max_seconds=float(d["pair_max_seconds"]))
    from .doctor import default_categories  # (doctor imports this module: import late)
    rules["categories"] = default_categories(rules)
    return rules


@dataclass
class Marker:
    id: str
    role: str  # start | end
    time: float
    text: str
    uncertain: bool = False


@dataclass
class Candidate:
    """One thing a person may judge. ``start`` is None for an end-only candidate, ``end`` is None for a start-only one."""
    id: str
    track: str  # doctor | model | manual
    start: float | None
    end: float | None
    text: str = ""
    uncertain: bool = False
    score: float | None = None
    channels: tuple = ()
    meta: dict = field(default_factory=dict)  # e.g. detector name/version/threshold; paired end marker id for the doctor track

    @property
    def kind(self) -> str:
        return "span" if self.start is not None and self.end is not None else "start" if self.start is not None else "end"

    @property
    def time(self) -> float:
        return self.start if self.start is not None else self.end


def upgrade_rules(rules: dict) -> dict:
    """Rules saved with older labels, brought to this version where they still have the defaults of their time (a pattern the person edited is kept)."""
    r = dict(rules)
    if int(r.get("version", 1)) < 4:
        if not re.search(r"(?:off|over)", r.get("end_pattern", ""), re.I):
            r["end_pattern"] = r.get("end_pattern", "epc|end") + "|" + END_WORDS
        r.setdefault("device_pattern", DEVICE_PATTERN)
        old_suffix = r"|^-*(over|OFF)\b"  # (version 3: the line category had these words at the start of a line; the candidate rule did not have them)
        cats = r.get("categories")
        if cats:
            r["categories"] = [dict(c, pattern=r["end_pattern"]) if c.get("id") == "end" and c.get("pattern", "").endswith(old_suffix) else c for c in cats]
        r["version"] = 4
    return r


def marker_id(role: str, time: float, text: str) -> str:
    return "doc-" + hashlib.sha1(f"{role}|{time:.3f}|{text}".encode("utf-8")).hexdigest()[:10]


def markers_from_log(log: list[dict], rules: dict | None = None) -> list[Marker]:
    """Classify every LOG line: a text with an end word is an end (never a start); onset words make a start; the rest are ignored."""
    rules = rules or default_rules()
    onset, end = re.compile(rules["onset_pattern"], re.I), re.compile(rules["end_pattern"], re.I)
    unc = re.compile(rules["uncertain_pattern"], re.I)
    device = re.compile(rules.get("device_pattern", DEVICE_PATTERN), re.I)
    out = []
    for e in log:
        text, t = str(e["text"]), float(e["time_seconds"])
        if device.search(text):  # (RESET OFF, MARK OFF, A1+A2 OFF: the recorder's, never a seizure end)
            continue
        if end.search(text):
            role = "end"
        elif onset.search(text):
            role = "start"
        else:
            continue
        out.append(Marker(marker_id(role, t, text), role, t, text, bool(unc.search(text))))
    return sorted(out, key=lambda m: (m.time, m.role))


def covered(a: float, b: float, coverage) -> bool:
    return any(c <= a and b <= d for c, d in coverage)


def doctor_candidates(markers: list[Marker], rules: dict | None, coverage) -> list[Candidate]:
    """Auto-pairing as in the legacy software: a start takes the end that lies between it and the next start, within ``pair_max_seconds``
    and without crossing an acquisition gap, **only if exactly one such end exists**. Ends that no start claimed become end-only candidates."""
    rules = rules or default_rules()
    starts = [m for m in markers if m.role == "start"]
    ends = [m for m in markers if m.role == "end"]
    used: set[str] = set()
    out = []
    for i, s in enumerate(starts):
        next_start = starts[i + 1].time if i + 1 < len(starts) else math.inf
        cand = [e for e in ends if s.time < e.time < next_start and e.time - s.time <= rules["pair_max_seconds"] and covered(s.time, e.time, coverage)]
        end = cand[0] if len(cand) == 1 else None
        if end:
            used.add(end.id)
        out.append(Candidate(s.id, "doctor", s.time, end.time if end else None, s.text, s.uncertain or bool(end and end.uncertain),
                             meta=dict(end_marker=end.id if end else None, end_text=end.text if end else None, evidence=[e.id for e in cand])))
    for e in ends:
        if e.id not in used:
            out.append(Candidate(e.id, "doctor", None, e.time, e.text, e.uncertain))
    return sorted(out, key=lambda c: c.time)
