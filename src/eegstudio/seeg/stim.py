"""Electrical stimulation marks of an sEEG record's LOG (``Stim Start A'1-A'2 2.0 mA`` ... ``Stim Stop A'1-A'2 2.0 mA``).

What the 5-6 data showed (2026-11-30): in some files every start has a stop 5.0-5.1 s later, in another one there are 27 starts and 26 stops and pairing by order gives
"durations" from 2 s to 506 s. So pairing is never assumed: a start is paired with the next stop **of the same contact pair and current**, within ``MAX_STIM_S``
and with no other start of that pair in between; everything else stays a single mark. The stimulation itself is only *marked* (the plan leaves how it is handled
open); an amplifier ``RESET ON`` / ``RESET OFF`` pair right at the start is reported as a field of the mark when it is there.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

MAX_STIM_S = 120.0  # a start whose stop is further away than this is not paired with it (the longest low-frequency stimulation in the literature read is 60 s)
_TEXT = re.compile(r"^\s*Stim\s+(Start|Stop)\s+([A-Za-z]{1,3}'\d{1,2})\s*-\s*([A-Za-z]{1,3}'\d{1,2})\s+([\d.]+)\s*mA\s*$", re.I)


@dataclass(frozen=True)
class Stim:
    start: float | None  # seconds from the start of the record
    end: float | None
    contacts: tuple[str, str]
    ma: float
    text: str  # the LOG text of the start (or of the stop when there is no start)
    reset_on: float | None = None  # time of a RESET ON within 0.5 s of the start

    @property
    def paired(self) -> bool:
        return self.start is not None and self.end is not None

    @property
    def time(self) -> float:
        return self.start if self.start is not None else self.end

    def to_json(self) -> dict:
        d = asdict(self)
        d["contacts"] = list(self.contacts)
        return d


def parse_stim_text(text: str) -> tuple[str, tuple[str, str], float] | None:
    """('start'|'stop', (contact a, contact b), mA) or None when the text is not a stimulation mark."""
    m = _TEXT.match(text or "")
    if not m:
        return None
    return m.group(1).lower(), (m.group(2), m.group(3)), float(m.group(4))


def parse_stim(log: list[dict]) -> list[Stim]:
    """``log``: the record's LOG events (``text``, ``time_seconds``). Returns the stimulations in time order."""
    marks = []
    for e in log:
        p = parse_stim_text(e.get("text", ""))
        if p is not None:
            marks.append((float(e["time_seconds"]), e["text"].strip(), *p))
    marks.sort(key=lambda m: m[0])
    resets = sorted(float(e["time_seconds"]) for e in log if str(e.get("text", "")).strip().upper().startswith("RESET ON"))
    out: list[Stim] = []
    open_: dict[tuple, int] = {}  # (contacts, mA) -> index in ``out`` of the unpaired start
    for t, text, kind, contacts, ma in marks:
        key = (contacts, ma)
        if kind == "start":
            r = next((x for x in resets if abs(x - t) <= 0.5), None)
            out.append(Stim(t, None, contacts, ma, text, r))
            open_[key] = len(out) - 1
        else:
            i = open_.get(key)
            if i is not None and t - out[i].start <= MAX_STIM_S:
                s = out[i]
                out[i] = Stim(s.start, t, s.contacts, s.ma, s.text, s.reset_on)
                del open_[key]
            else:
                out.append(Stim(None, t, contacts, ma, text))
    return sorted(out, key=lambda s: s.time)


def stim_summary(stims: list[Stim]) -> dict:
    paired = [s for s in stims if s.paired]
    dur = sorted(s.end - s.start for s in paired)
    return dict(total=len(stims), paired=len(paired), unpaired=len(stims) - len(paired),
                median_duration=dur[len(dur) // 2] if dur else None, longest=dur[-1] if dur else None)
