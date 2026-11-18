"""Channel classification for Nihon Kohden recordings (EEG-only and sEEG recordings with scalp leads).

Rules come from the real channel tables on Z:\\5-6 (7 sEEG layouts + 1 EEG layout). Matching is case-insensitive
(sEEG files write scalp names in capitals: FP1, FZ, CZ). Names that only differ by case (EKG/ekg, L/l, R/r) are NOT
merged: they may be different physical inputs. Later duplicates get a ``#2`` suffix so every canonical name is unique.
Classification is a *proposal*; the ingest page lets a person confirm or edit it before extraction.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

SCALP, SEEG, AUX, UNKNOWN = "scalp", "seeg", "aux", "unknown"

# 10-20 core (what every scalp-capable model and the 19-channel detectors need), in a fixed order.
CORE_19 = ["Fp1", "Fp2", "F7", "F3", "Fz", "F4", "F8", "T3", "C3", "Cz", "C4", "T4", "T5", "P3", "Pz", "P4", "T6", "O1", "O2"]

_SCALP_EXTRA = ["Fpz", "Oz", "A1", "A2", "T1", "T2", "PG1", "PG2", "F1", "F2", "F5", "F6", "F9", "F10", "FT7", "FT8", "FT9", "FT10",
                "T7", "T8", "P7", "P8", "P9", "P10", "C1", "C2", "C5", "C6", "TP7", "TP8", "TP9", "TP10", "FC1", "FC2", "FC3",
                "FC4", "FC5", "FC6", "CP1", "CP2", "CP3", "CP4", "CP5", "CP6", "P1", "P2", "P5", "P6", "AF3", "AF4", "AF7", "AF8",
                "PO3", "PO4", "PO7", "PO8", "Fp1", "Fp2"]
_SCALP = {n.upper(): n for n in CORE_19 + _SCALP_EXTRA}

_SEEG = re.compile(r"^[A-Za-z]{1,3}'\d{1,2}$")  # contact on a shaft, e.g. A'1, H'12 (prime = left hemisphere naming)
_AUX = [
    (re.compile(r"^(EKG|ECG)$", re.I), "cardiac"),
    (re.compile(r"^[LR]$", re.I), "marker/side input"),
    (re.compile(r"^E$"), "reference/ground input"),
    (re.compile(r"^X\d$", re.I), "auxiliary input"),
    (re.compile(r"^DC\d+$", re.I), "DC input"),
    (re.compile(r"^(Events?|EDF Annotations)$", re.I), "event channel"),
]


@dataclass(frozen=True)
class ChannelInfo:
    index: int  # position in the recording's channel table
    original: str
    name: str  # canonical, unique within the recording
    kind: str  # scalp | seeg | aux | unknown
    evidence: str


def _classify_one(raw: str) -> tuple[str, str, str]:
    s = raw.strip()
    if not s:
        return UNKNOWN, "", "empty name"
    up = s.upper()
    if up in _SCALP:
        return SCALP, _SCALP[up], "10-20 / extended scalp name"
    if _SEEG.match(s):
        return SEEG, s, "shaft contact (letters + prime + number)"
    for pattern, why in _AUX:
        if pattern.match(s):
            return AUX, s, why
    return UNKNOWN, s, "generic or unrecognised name"


def classify_channels(names: list[str]) -> list[ChannelInfo]:
    """Uniqueness is checked case-insensitively; a later duplicate becomes '<first spelling>#2', '#3', ..."""
    out, seen = [], {}
    for i, raw in enumerate(names):
        kind, name, why = _classify_one(raw)
        if not name:
            name = f"ch{i}"
        count, first = seen.get(name.upper(), (0, name))
        seen[name.upper()] = (count + 1, first)
        unique = name if count == 0 else f"{first}#{count + 1}"
        if count:
            why += f"; same name as an earlier '{first}' (kept separate, not merged)"
        out.append(ChannelInfo(i, raw, unique, kind, why))
    return out


def scalp_names(infos: list[ChannelInfo]) -> set[str]:
    return {c.name for c in infos if c.kind == SCALP}


def has_core_19(infos: list[ChannelInfo]) -> bool:
    return set(CORE_19) <= scalp_names(infos)


def record_type(infos: list[ChannelInfo]) -> str:
    """eeg_only | seeg_with_scalp | seeg_only | unknown."""
    seeg = sum(c.kind == SEEG for c in infos)
    scalp = has_core_19(infos)
    if seeg >= 8:
        return "seeg_with_scalp" if scalp else "seeg_only"
    return "eeg_only" if scalp else "unknown"


def layout_fingerprint(names: list[str]) -> str:
    """Stable id of an exact channel table (order and spelling), so one confirmation can be applied to all files."""
    return hashlib.sha1("\x1f".join(names).encode("utf-8")).hexdigest()[:16]
