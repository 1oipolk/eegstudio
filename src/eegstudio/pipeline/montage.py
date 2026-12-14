"""Bipolar derivations of the re-reference step (Qt-free, numpy only).

``reference = "bipolar"`` outputs pairs ("Fp1-F3": the first electrode minus the second) instead of electrodes. The pairs come from a preset (the double banana of
``epilepsy2bids``, or the TCP montage of the TUH corpus that DINO-EEG reads) or from a list the person writes ("custom"). A pair whose electrodes are not both in the
record is dropped, and so is every electrode that no pair uses: they are listed in the report and shown on the card.

WHERE the pairs are made: after the residual check, on the finished (low-passed, decimated) electrode signal. Every step before it works on electrodes, as the
bad-channel handling needs: a fault is attributed to an electrode, an electrode can be interpolated from its neighbours' positions, a pair has neither. The
low-pass, the decimation and the pairing are all linear, so the S5 / S6 snapshots (pairs of the signal at that point) equal what a chain that paired at S5 would
have; only the residual check differs, by running on electrodes. A pair is masked wherever either of its electrodes is (``pair_masks``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

# the 18 pairs of the longitudinal double banana, the order of epilepsy2bids' BIPOLAR_DBANANA
DOUBLE_BANANA = ["Fp1-F3", "F3-C3", "C3-P3", "P3-O1", "Fp1-F7", "F7-T3", "T3-T5", "T5-O1", "Fz-Cz", "Cz-Pz",
                 "Fp2-F4", "F4-C4", "C4-P4", "P4-O2", "Fp2-F8", "F8-T4", "T4-T6", "T6-O2"]
# the 22 pairs of the TUH "TCP" montage (what DINO-EEG builds): needs the ear electrodes A1 / A2 for four of them
TCP = ["Fp1-F7", "F7-T3", "T3-T5", "T5-O1", "Fp2-F8", "F8-T4", "T4-T6", "T6-O2",
       "A1-T3", "T3-C3", "C3-Cz", "Cz-C4", "C4-T4", "T4-A2",
       "Fp1-F3", "F3-C3", "C3-P3", "P3-O1", "Fp2-F4", "F4-C4", "C4-P4", "P4-O2"]
PRESETS = {
    "banana": ("双香蕉 18 对（epilepsy2bids）", DOUBLE_BANANA),
    "tcp": ("TCP 22 对（TUH、DINO-EEG；需要 A1/A2）", TCP),
    "custom": ("自定义", None),
}
PRESET_KEYS = tuple(PRESETS)
_PAIR = re.compile(r"^\s*([A-Za-z0-9]+)\s*[-–—]\s*([A-Za-z0-9]+)\s*$")


def parse_pairs(text) -> list[str]:
    """"Fp1-F3, F3-C3\\nC3-P3" (or a list of such strings) -> ["Fp1-F3", "F3-C3", "C3-P3"]. Separators: comma, semicolon, space, new line. Raises ValueError on
    a token that is not "A-B", a pair of an electrode with itself, or a repeated pair."""
    joined = " ".join(text) if isinstance(text, (list, tuple)) else str(text)
    joined = re.sub(r"\s*[-–—]\s*", "-", joined)  # "Fp1 - F3" is the pair Fp1-F3
    tokens = [t for t in re.split(r"[,;\s，；]+", joined) if t]
    out: list[str] = []
    for t in tokens:
        m = _PAIR.match(t)
        if not m:
            raise ValueError(f"“{t}”不是电极对（写成 Fp1-F3）")
        a, b = m.group(1), m.group(2)
        if a.upper() == b.upper():
            raise ValueError(f"“{t}”是同一个电极")
        if f"{a}-{b}".upper() in {x.upper() for x in out}:
            raise ValueError(f"“{t}”重复了")
        out.append(f"{a}-{b}")
    return out


def pairs_of(proc: dict) -> list[str]:
    """The pairs the configuration asks for (before anything is dropped): the preset's, or the custom list."""
    preset = proc.get("bipolar_preset", "banana")
    if preset not in PRESETS:
        raise ValueError(f"unknown bipolar preset {preset!r}")
    return list(PRESETS[preset][1]) if PRESETS[preset][1] is not None else parse_pairs(proc.get("bipolar_pairs", []))


@dataclass
class Pairing:
    names: list[str]  # the pairs that can be made, in order
    matrix: np.ndarray  # (len(names), n electrodes) float32: +1 first electrode, -1 second
    dropped_pairs: list[tuple[str, list[str]]]  # (pair, the electrodes it lacks)
    unused: list[str]  # electrodes that no pair uses

    def apply(self, x: np.ndarray) -> np.ndarray:
        """(electrodes, n) -> (pairs, n), in the dtype of ``x`` (float64 if it is not a float); a NaN in either electrode is NaN in the pair."""
        x = np.asarray(x)
        dtype = x.dtype if x.dtype.kind == "f" else np.float64
        if np.isnan(x).any():
            return _nan_matmul(self.matrix, x).astype(dtype)
        return (self.matrix.astype(np.float64) @ x.astype(np.float64)).astype(dtype)

    def to_json(self) -> dict:
        return dict(pairs=self.names, dropped_pairs=[dict(pair=p, missing=m) for p, m in self.dropped_pairs], unused_electrodes=self.unused)


def _nan_matmul(m: np.ndarray, x: np.ndarray) -> np.ndarray:
    out = np.zeros((m.shape[0], x.shape[1]), np.float64)
    nan = np.zeros_like(out, bool)
    for i in range(m.shape[0]):
        for j in np.flatnonzero(m[i]):
            out[i] += m[i, j] * np.nan_to_num(x[j], nan=0.0)
            nan[i] |= np.isnan(x[j])
    out[nan] = np.nan
    return out


def build(pairs: list[str], names: list[str]) -> Pairing:
    """The pairs of ``pairs`` whose two electrodes are both in ``names`` (case does not matter), as a matrix over ``names``."""
    index = {n.upper(): i for i, n in enumerate(names)}
    kept, rows, dropped, used = [], [], [], set()
    for pair in pairs:
        a, b = pair.split("-")
        missing = [e for e in (a, b) if e.upper() not in index]
        if missing:
            dropped.append((pair, missing))
            continue
        row = np.zeros(len(names), np.float32)
        row[index[a.upper()]], row[index[b.upper()]] = 1.0, -1.0
        kept.append(pair)
        rows.append(row)
        used |= {index[a.upper()], index[b.upper()]}
    matrix = np.stack(rows) if rows else np.zeros((0, len(names)), np.float32)
    return Pairing(kept, matrix, dropped, [n for i, n in enumerate(names) if i not in used])


DROPPED_FILL = ("filtered", "interpolate", "zero")  # what the row of a dropped electrode carries (``repair.dropped_fill``)


def dropped_of(config: dict) -> set[str]:
    """The electrodes the person does not trust for the whole record (``repair.dropped_channels``), upper case."""
    return {str(n).strip().upper() for n in config.get("repair", {}).get("dropped_channels", []) if str(n).strip()}


def kept_names(config: dict, names: list[str]) -> list[str]:
    """The electrodes the steps after the repair TRUST (the mean of the reference, the interpolation donors, the ASR), in the record's order. The rows of the snapshots and
    of the result are every electrode all the same (``stage_names``, ``output_names``: the same rows for every record and person). Fewer than two cannot make a reference:
    then nothing is left out (the card refuses the table, see ``cards.validate``)."""
    drop = dropped_of(config)
    kept = [n for n in names if n.upper() not in drop]
    return kept if len(kept) >= 2 else list(names)


def pairing_of(config: dict, names: list[str]) -> Pairing | None:
    """The pairing of a configuration (None unless it is bipolar): the preset's pairs over every electrode of the record (2026-12-09: a dropped electrode keeps its pairs,
    masked, so the pairs are the same for every person; only an electrode the record lacks drops a pair)."""
    p = config["processing"]
    return build(pairs_of(p), list(names)) if p.get("reference") == "bipolar" else None


def output_names(config: dict, names: list[str]) -> list[str]:
    """The rows of the final signal: every electrode, or the pairs of a bipolar run (dropped electrodes included: their rows are masked). A table with no usable pair makes
    no signal at all (the run is refused with the reason, see ``cards.validate``); the electrodes stand in for its rows so nothing downstream has to deal with a stage of
    no rows."""
    try:
        pairing = pairing_of(config, names)
    except ValueError:  # (a custom list that does not parse)
        return list(names)
    return list(names) if pairing is None or not pairing.names else list(pairing.names)


def stage_names(config: dict, names: list[str], key: str) -> list[str]:
    """The rows of the snapshot ``key``: every electrode (S5, S6 and the final signal: the pairs in a bipolar run). Dropped electrodes keep their rows."""
    if key in ("S5", "S6", "S7"):
        return output_names(config, names)
    return list(names)


def dropped_masks(config: dict, names: list[str], duration: float) -> list[dict]:
    """One whole-record mask per dropped electrode (``invalid / dropped``): the row is in the result, its content is not to be trusted (``repair.dropped_fill`` says what it
    carries); a pair that uses it is masked through ``pair_masks``."""
    kept = set(kept_names(config, names))
    fill = config.get("repair", {}).get("dropped_fill", "filtered")
    return [dict(channel=n, start=0.0, end=float(duration), reason="dropped", status="invalid", fill=fill, lead=0.0) for n in names if n not in kept]


def split_pair(name: str) -> tuple[str, str] | None:
    m = _PAIR.match(name)
    return (m.group(1), m.group(2)) if m else None


def pair_masks(masks: list[dict], rows: list[str]) -> list[dict]:
    """The masks of electrodes as the masks of the pair rows that use them: a pair is bad where either electrode is. Masks of rows that are not pairs are kept as they are."""
    parts = {r: split_pair(r) for r in rows}
    by_electrode: dict[str, list[str]] = {}
    for r, ab in parts.items():
        for e in ab or ():
            by_electrode.setdefault(e.upper(), []).append(r)
    out = []
    for m in masks:
        out += [dict(m, channel=r, derived_from=m["channel"]) for r in by_electrode.get(str(m.get("channel", "")).upper(), [])]
        if m.get("channel") in parts and parts[m["channel"]] is None:
            out.append(m)
    return out
