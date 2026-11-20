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
    path = Path(path)
    ch, n = signal.shape
    if len(names) != ch:
        raise ValueError("one name per channel")
    rec_s = _record_seconds(fs)
    spr = int(round(fs * rec_s))  # samples per record of every signal
    n_rec = max(1, math.ceil(n / spr))
    # physical range per channel: its own min / max (a flat channel gets +-1)
    lo = np.empty(ch)
    hi = np.empty(ch)
    for k in range(ch):
        lo[k], hi[k] = np.inf, -np.inf
    step = spr * chunk_records
    for a in range(0, n, step):
        x = np.asarray(signal[:, a:a + step], np.float64)
        x = np.where(np.isfinite(x), x, 0.0)
        lo, hi = np.minimum(lo, x.min(axis=1)), np.maximum(hi, x.max(axis=1))
    flat = hi - lo < 1e-9
    lo = np.where(flat, lo - 1.0, lo)
    hi = np.where(flat, hi + 1.0, hi)
    lo_f = np.array([float(_num(v, direction=-1)) for v in lo])  # the header holds 8 characters: the range is written as written, never inwards
    hi_f = np.array([float(_num(v, direction=+1)) for v in hi])
    hi_f = np.maximum(hi_f, lo_f + 1e-3)
    # the annotations, record by record (the first TAL of every record keeps the time)
    per: list[list[bytes]] = [[] for _ in range(n_rec)]
    for onset, dur, text in sorted(annotations, key=lambda a: a[0]):
        r = min(max(int(onset // rec_s), 0), n_rec - 1)
        per[r].append(_tal(float(onset), None if dur is None else float(dur), str(text)))
    tals = [_tal(r * rec_s) + b"".join(per[r]) for r in range(n_rec)]
    ann_bytes = max(len(t) for t in tals)
    ann_spr = max(30, (ann_bytes + 1) // 2 + 1)  # 2 bytes per "sample"
    ns = ch + 1
    hdr_bytes = 256 * (ns + 1)
    head = b"".join([
        _field("0", 8), _field("X X X X", 80),
        _field(f"Startdate {start.day:02d}-{MONTHS[start.month - 1]}-{start.year} X X {recording}", 80),
        _field(start.strftime("%d.%m.%y"), 8), _field(start.strftime("%H.%M.%S"), 8), _field(str(hdr_bytes), 8), _field("EDF+C", 44),
        _field(str(n_rec), 8), _field(_num(rec_s), 8), _field(str(ns), 4)])
    labels = [nm for nm in names] + ["EDF Annotations"]
    sig = [
        [_field(f"EEG {nm}" if len(nm) <= 12 else nm, 16) for nm in names] + [_field("EDF Annotations", 16)],
        [_field("AgAgCl electrode", 80)] * ch + [_field("", 80)],
        [_field(unit, 8)] * ch + [_field("", 8)],
        [_field(_num(v), 8) for v in lo_f] + [_field("-1", 8)],
        [_field(_num(v), 8) for v in hi_f] + [_field("1", 8)],
        [_field(str(DMIN), 8)] * ns,
        [_field(str(DMAX), 8)] * ns,
        [_field(prefilter, 80)] * ch + [_field("", 80)],
        [_field(str(spr), 8)] * ch + [_field(str(ann_spr), 8)],
        [_field("", 32)] * ns,
    ]
    gain = (DMAX - DMIN) / (hi_f - lo_f)
    with open(path, "wb") as f:
        f.write(head)
        for col in sig:
            f.write(b"".join(col))
        assert f.tell() == hdr_bytes
        for r0 in range(0, n_rec, chunk_records):
            r1 = min(n_rec, r0 + chunk_records)
            x = np.zeros((ch, (r1 - r0) * spr), np.float64)
            part = np.asarray(signal[:, r0 * spr:r1 * spr], np.float64)
            x[:, :part.shape[1]] = np.where(np.isfinite(part), part, 0.0)
            d = np.clip(np.round((x - lo_f[:, None]) * gain[:, None] + DMIN), DMIN, DMAX).astype("<i2")
            d = d.reshape(ch, r1 - r0, spr).transpose(1, 0, 2)  # (records, channels, samples)
            for i in range(r1 - r0):
                t = tals[r0 + i]
                ann = np.frombuffer(t + b"\x00" * (2 * ann_spr - len(t)), "<i2")
                f.write(d[i].tobytes() + ann.tobytes())
    return dict(path=str(path), records=n_rec, record_seconds=rec_s, samples_per_record=spr, annotations=sum(len(p) for p in per), bytes=path.stat().st_size,
                labels=labels, physical_min=lo_f.tolist(), physical_max=hi_f.tolist())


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
