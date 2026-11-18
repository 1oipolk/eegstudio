"""Synthetic Nihon Kohden recordings for tests (legacy header branch + .21E/.PNT/.LOG/.CMT sidecars). No patient data."""
import struct
from pathlib import Path

import numpy as np

from test_nk_meta import write_cmt, write_log, write_pnt

CORE_19 = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
EEG_LAYOUT = CORE_19 + ["T1", "T2", "PG1", "PG2", "A1", "A2", "E", "X1"]
SEEG_SCALP_LAYOUT = [n.upper() for n in CORE_19] + [f"A'{i}" for i in range(1, 11)] + ["EKG", "ekg", "DC01"]
SEEG_ONLY_LAYOUT = [f"A'{i}" for i in range(1, 11)] + [f"H'{i}" for i in range(1, 5)] + ["EKG", "DC01"]


def write_recording(folder: Path, stem: str, names: list[str], *, fs=100, samples=1000, code=0x0510, seed=7, patient="Zhang San",
                    pid="1", events=(("REC START", "000000"), ("Sezure--on", "000330"))):
    """Writes <stem>.EEG/.21E/.PNT/.LOG/.CMT; returns the (samples, n+1) uint16 words (last column = event word)."""
    folder.mkdir(parents=True, exist_ok=True)
    n = len(names)
    rng = np.random.default_rng(seed)
    words = rng.integers(0, 65536, size=(samples, n + 1), dtype=np.uint16)
    ca, da = 0x1900, 0x1A00
    start = da + 0x27 + n * 10
    buf = bytearray(start)
    buf[0:16] = b"EEG-2100  V01.00"
    buf[0x17FE] = 1
    buf[0x91] = 1
    buf[0x92:0x96] = struct.pack("<I", ca)
    buf[ca + 17] = 1
    buf[ca + 18:ca + 22] = struct.pack("<I", da)
    buf[da + 0x1A:da + 0x1C] = struct.pack("<H", fs)
    buf[da + 0x1C:da + 0x20] = struct.pack("<I", samples * 10 // fs)
    buf[da + 0x26] = n
    for i in range(n):
        o = da + 0x27 + i * 10
        buf[o] = i
        buf[o + 8:o + 10] = struct.pack("<H", code)
    (folder / f"{stem}.EEG").write_bytes(bytes(buf) + words.tobytes())
    (folder / f"{stem}.21E").write_text("[ELECTRODE]\n" + "\n".join(f"{i}={name}" for i, name in enumerate(names)) + "\n", encoding="utf-8")
    write_pnt(folder / f"{stem}.PNT", name=patient, pid=pid)
    write_log(folder / f"{stem}.LOG", list(events))
    write_cmt(folder / f"{stem}.CMT", [("comment", "00000000" + "000100" + "000000")])
    return words
