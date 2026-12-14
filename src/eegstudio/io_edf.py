"""EDF+ (continuous, "EDF+C") writing and reading, numpy only.

Writing: 16-bit samples, each channel's physical range is its own minimum / maximum (so the full range of the signal is kept; the step is (max-min)/65535),
1-second data records (or the shortest whole number of seconds that holds a whole number of samples), and an "EDF Annotations" signal that carries the
time-keeping annotation of every record and the labels (onset, duration, text; UTF-8). No patient information is written ("X X X X").
Reading: header, physical signals and the annotations (to check what was written, and for tests).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

DMIN, DMAX = -32768, 32767
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def _num(v: float, width: int = 8, direction: int = 0) -> str:
    """A number in at most ``width`` ASCII characters (EDF header fields). ``direction`` -1 / +1: shortened downwards / upwards (a physical minimum /
    maximum must not move inwards, or the extreme samples would be clipped); 0: rounded."""
    for digits in range(6, -1, -1):
        q = 10.0 ** digits
        w = math.floor(v * q) / q if direction < 0 else math.ceil(v * q) / q if direction > 0 else v
        s = f"{w:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{round(w)}"
        if s in ("-0", ""):
            s = "0"
        if len(s) <= width:
            return s.ljust(width)
    raise ValueError(f"{v} does not fit an EDF field of {width} characters")


def _field(text: str, width: int) -> bytes:
    b = text.encode("ascii", "replace")[:width]
    return b.ljust(width, b" ")


def _record_seconds(fs: float) -> int:
    for d in range(1, 101):
        if abs(fs * d - round(fs * d)) < 1e-6:
            return d
    raise ValueError(f"no whole number of samples per data record at {fs} Hz")


def _tal(onset: float, duration: float | None = None, text: str = "") -> bytes:
    s = f"{onset:+.4f}".rstrip("0").rstrip(".")
    if s in ("+", "-"):
        s = "+0"
    if duration is not None and duration > 0:
        s += "\x15" + f"{duration:.4f}".rstrip("0").rstrip(".")
    return (s + "\x14" + text.replace("\x14", " ").replace("\x15", " ").replace("\x00", " ") + "\x14").encode("utf-8") + b"\x00"


def write_edf(path: str | Path, signal: np.ndarray, names: list[str], fs: float, start: datetime, annotations=(), *, unit: str = "uV", prefilter: str = "",
              recording: str = "eegstudio", chunk_records: int = 600) -> dict:
    """Write ``signal`` (channels, samples; physical units) as EDF+C. ``annotations``: (onset s from the start, duration s or None, text). Returns a summary.
    The signal may be a memmap: it is read and written ``chunk_records`` data records at a time."""
    return write_edf_groups(path, [dict(signal=signal, names=names, fs=fs, prefix="EEG ", unit=unit, prefilter=prefilter)], start, annotations, recording=recording, chunk_records=chunk_records)


def write_edf_counts(path: str | Path, counts: np.ndarray, gains, names: list[str], fs: float, start: datetime, annotations=(), *, prefilter: str = "",
                     recording: str = "eegstudio", chunk_mb: float = 64.0) -> dict:
    """Write int16 ADC counts (channels, samples; may be a memmap) as EDF+C WITHOUT re-quantising: the EDF digital values ARE the counts, each channel's physical
    range is its gain (uV per count) times the full 16-bit range. The header holds 8 characters per number, so the maximum is written rounded outwards: a reader's
    uV differ from counts x gain by less than 1e-6 of the range (about 0.0005 uV at 0.1 uV per count)."""
    ch = counts.shape[0]
    spr = int(round(float(fs) * _record_seconds(float(fs))))
    per_record = max(1, ch * spr * 2)
    chunk = max(1, min(600, int(chunk_mb * 2 ** 20 // per_record)))
    return write_edf_groups(path, [dict(signal=counts, names=names, fs=fs, prefix="EEG ", unit="uV", prefilter=prefilter, digital_gain=np.asarray(gains, np.float64))],
                            start, annotations, recording=recording, chunk_records=chunk)


def write_edf_groups(path: str | Path, groups: list[dict], start: datetime, annotations=(), *, recording: str = "eegstudio", chunk_records: int = 600) -> dict:
    """EDF+C with several sets of signals of different sampling rates in ONE file (every set is a ``dict(signal, names, fs, prefix, unit, prefilter)``): EDF has a number of
    samples per data record for every signal, so a 250 Hz set and a 500 Hz set can share the record clock. The record length is the shortest whole number of seconds that holds
    a whole number of samples of every set; a set that is shorter than the others is padded with zeros to the end. A set with ``digital_gain`` (uV per count, one per channel)
    holds int16 counts that are written as they are (``write_edf_counts``)."""
    path = Path(path)
    gs = []
    for g in groups:
        sig = g["signal"]
        if len(g["names"]) != sig.shape[0]:
            raise ValueError("one name per channel")
        gs.append(dict(g, fs=float(g["fs"]), prefix=g.get("prefix", "EEG "), unit=g.get("unit", "uV"), prefilter=g.get("prefilter", "")))
    labels_all = [g["prefix"] + nm if len(g["prefix"] + nm) <= 16 else nm for g in gs for nm in g["names"]]
    if len(set(labels_all)) != len(labels_all):
        raise ValueError("EDF labels must be unique across all the sets")
    rec_s = 1
    for g in gs:
        r = _record_seconds(g["fs"])
        rec_s = rec_s * r // math.gcd(rec_s, r)
    for g in gs:
        g["spr"] = int(round(g["fs"] * rec_s))
        g["n"] = g["signal"].shape[1]
    n_rec = max(1, max(math.ceil(g["n"] / g["spr"]) for g in gs))
    # physical range per channel: its own min / max (a flat channel gets +-1)
    for g in gs:
        ch = g["signal"].shape[0]
        if g.get("digital_gain") is not None:  # counts: the full 16-bit range times the gain (outwards, as the header has it)
            dg = np.asarray(g["digital_gain"], np.float64)
            if dg.shape != (ch,) or not np.all(np.isfinite(dg)) or np.any(dg <= 0):
                raise ValueError("digital_gain: one positive gain per channel")
            g["lo"] = np.array([float(_num(v * DMIN, direction=-1)) for v in dg])
            g["hi"] = np.array([float(_num(v * DMAX, direction=+1)) for v in dg])
            continue
        lo, hi = np.full(ch, np.inf), np.full(ch, -np.inf)
        step = g["spr"] * chunk_records
        for a in range(0, g["n"], step):
            x = np.asarray(g["signal"][:, a:a + step], np.float64)
            x = np.where(np.isfinite(x), x, 0.0)
            lo, hi = np.minimum(lo, x.min(axis=1)), np.maximum(hi, x.max(axis=1))
        flat = hi - lo < 1e-9
        lo = np.where(flat, lo - 1.0, lo)
        hi = np.where(flat, hi + 1.0, hi)
        g["lo"] = np.array([float(_num(v, direction=-1)) for v in lo])  # the header holds 8 characters: the range is written as written, never inwards
        g["hi"] = np.maximum(np.array([float(_num(v, direction=+1)) for v in hi]), g["lo"] + 1e-3)
        g["gain"] = (DMAX - DMIN) / (g["hi"] - g["lo"])
    # the annotations, record by record (the first TAL of every record keeps the time)
    per: list[list[bytes]] = [[] for _ in range(n_rec)]
    for onset, dur, text in sorted(annotations, key=lambda a: a[0]):
        r = min(max(int(onset // rec_s), 0), n_rec - 1)
        per[r].append(_tal(float(onset), None if dur is None else float(dur), str(text)))
    tals = [_tal(r * rec_s) + b"".join(per[r]) for r in range(n_rec)]
    ann_bytes = max(len(t) for t in tals)
    ann_spr = max(30, (ann_bytes + 1) // 2 + 1)  # 2 bytes per "sample"
    chs = sum(len(g["names"]) for g in gs)
    ns = chs + 1
    hdr_bytes = 256 * (ns + 1)
    head = b"".join([
        _field("0", 8), _field("X X X X", 80),
        _field(f"Startdate {start.day:02d}-{MONTHS[start.month - 1]}-{start.year} X X {recording}", 80),
        _field(start.strftime("%d.%m.%y"), 8), _field(start.strftime("%H.%M.%S"), 8), _field(str(hdr_bytes), 8), _field("EDF+C", 44),
        _field(str(n_rec), 8), _field(_num(rec_s), 8), _field(str(ns), 4)])
    labels = labels_all + ["EDF Annotations"]
    sig = [
        [_field(lab, 16) for lab in labels],
        [_field("AgAgCl electrode", 80)] * chs + [_field("", 80)],
        [_field(g["unit"], 8) for g in gs for _ in g["names"]] + [_field("", 8)],
        [_field(_num(v), 8) for g in gs for v in g["lo"]] + [_field("-1", 8)],
        [_field(_num(v), 8) for g in gs for v in g["hi"]] + [_field("1", 8)],
        [_field(str(DMIN), 8)] * ns,
        [_field(str(DMAX), 8)] * ns,
        [_field(g["prefilter"], 80) for g in gs for _ in g["names"]] + [_field("", 80)],
        [_field(str(g["spr"]), 8) for g in gs for _ in g["names"]] + [_field(str(ann_spr), 8)],
        [_field("", 32)] * ns,
    ]
    with open(path, "wb") as f:
        f.write(head)
        for col in sig:
            f.write(b"".join(col))
        assert f.tell() == hdr_bytes
        for r0 in range(0, n_rec, chunk_records):
            r1 = min(n_rec, r0 + chunk_records)
            blocks = []
            for g in gs:
                ch = g["signal"].shape[0]
                if g.get("digital_gain") is not None:
                    d = np.zeros((ch, (r1 - r0) * g["spr"]), "<i2")
                    part = np.asarray(g["signal"][:, r0 * g["spr"]:r1 * g["spr"]])
                    if part.dtype.kind not in "iu" or (part.size and (part.min() < DMIN or part.max() > DMAX)):
                        raise ValueError("digital_gain: the signal must be 16-bit counts")
                    d[:, :part.shape[1]] = part
                    blocks.append(d.reshape(ch, r1 - r0, g["spr"]).transpose(1, 0, 2))
                    continue
                x = np.zeros((ch, (r1 - r0) * g["spr"]), np.float64)
                part = np.asarray(g["signal"][:, r0 * g["spr"]:r1 * g["spr"]], np.float64)
                x[:, :part.shape[1]] = np.where(np.isfinite(part), part, 0.0)
                d = np.clip(np.round((x - g["lo"][:, None]) * g["gain"][:, None] + DMIN), DMIN, DMAX).astype("<i2")
                blocks.append(d.reshape(ch, r1 - r0, g["spr"]).transpose(1, 0, 2))  # (records, channels, samples)
            for i in range(r1 - r0):
                t = tals[r0 + i]
                a = np.frombuffer(t + b"\x00" * (2 * ann_spr - len(t)), "<i2")
                f.write(b"".join(b[i].tobytes() for b in blocks) + a.tobytes())
    g0 = gs[0]
    return dict(path=str(path), records=n_rec, record_seconds=rec_s, samples_per_record=g0["spr"], annotations=sum(len(p) for p in per), bytes=path.stat().st_size,
                labels=[nm for g in gs for nm in g["names"]] + ["EDF Annotations"], header_labels=labels, physical_min=np.concatenate([g["lo"] for g in gs]).tolist(), physical_max=np.concatenate([g["hi"] for g in gs]).tolist(),
                sets=[dict(names=len(g["names"]), fs=g["fs"], samples_per_record=g["spr"]) for g in gs])


# ---------------------------------------------------------------------------------------------------- reading
@dataclass
class Edf:
    labels: list[str]
    fs: list[float]
    start: datetime
    signals: list[np.ndarray]  # physical values, one array per ordinary signal
    annotations: list[tuple[float, float | None, str]]
    header: dict


def read_edf(path: str | Path) -> Edf:
    raw = Path(path).read_bytes()
    h = raw[:256].decode("ascii")
    ns = int(h[252:256])
    n_rec, rec_s = int(h[236:244]), float(h[244:252])
    start = datetime.strptime(h[168:176] + " " + h[176:184], "%d.%m.%y %H.%M.%S")
    pos = 256

    def col(width):
        nonlocal pos
        out = [raw[pos + i * width:pos + (i + 1) * width].decode("ascii").strip() for i in range(ns)]
        pos += width * ns
        return out

    labels, _, _, pmin, pmax, dmin, dmax, _, spr, _ = col(16), col(80), col(8), col(8), col(8), col(8), col(8), col(80), col(8), col(32)
    spr = [int(v) for v in spr]
    per = sum(spr)
    data = np.frombuffer(raw[int(h[184:192]):], "<i2")[:n_rec * per].reshape(n_rec, per)
    signals, anns = [], []
    off = 0
    for k in range(ns):
        block = data[:, off:off + spr[k]]
        off += spr[k]
        if labels[k] == "EDF Annotations":
            for r in range(n_rec):
                for tal in block[r].tobytes().split(b"\x00"):
                    if not tal:
                        continue
                    parts = tal.decode("utf-8").split("\x14")
                    on = parts[0].split("\x15")
                    for text in parts[1:]:
                        if text:
                            anns.append((float(on[0]), float(on[1]) if len(on) > 1 else None, text))
            continue
        g = (float(pmax[k]) - float(pmin[k])) / (int(dmax[k]) - int(dmin[k]))
        signals.append((block.reshape(-1).astype(np.float64) - int(dmin[k])) * g + float(pmin[k]))
    keep = [i for i, l in enumerate(labels) if l != "EDF Annotations"]
    return Edf([labels[i] for i in keep], [spr[i] / rec_s for i in keep], start, signals, anns,
               dict(version=h[:8].strip(), patient=h[8:88].strip(), recording=h[88:168].strip(), reserved=h[192:236].strip(), records=n_rec, record_seconds=rec_s))
