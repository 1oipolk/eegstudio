"""Read-only access to the legacy ``raw_adc_npz_v1`` packages written by the old eegprep software.

The NPZ is stored uncompressed (ZIP_STORED), so ``digital.npy`` can be memory-mapped in place:
no 460 MB array is loaded to read a few seconds. Layout of ``digital``: one row per EDF data record,
each row holds all channel slots back to back (``offsets`` gives the start of each slot, the last slot is the
EDF annotation channel). Physical value = linear map ``(dmin, dmax) -> (pmin, pmax)`` per channel.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CONTRACT = "raw_adc_npz_v1"


def _npy_data_offset(path: Path, member: str) -> tuple[int, tuple[int, ...], np.dtype]:
    """Absolute file offset, shape and dtype of an uncompressed .npy member of a zip."""
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member)
        if info.compress_type != zipfile.ZIP_STORED:
            raise ValueError(f"{member} is compressed; cannot memory-map")
        header_offset = info.header_offset
    with open(path, "rb") as stream:
        stream.seek(header_offset)
        local = stream.read(30)
        if local[:4] != b"PK\x03\x04":
            raise ValueError("bad zip local header")
        name_len, extra_len = struct.unpack("<HH", local[26:30])
        start = header_offset + 30 + name_len + extra_len
        stream.seek(start)
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError(f"unsupported npy version {version}")
        if fortran:
            raise ValueError("fortran-ordered digital array is not supported")
        return stream.tell(), tuple(shape), np.dtype(dtype)


def clean_channel_name(label: str) -> str:
    """'EEG Fp1-Ref' -> 'Fp1', 'POL PG1' -> 'PG1' (NK/EDF labels); other names are only stripped."""
    name = label.strip()
    name = re.sub(r"^(EEG|POL)\s+", "", name)
    name = re.sub(r"-(Ref|REF)$", "", name)
    return name


@dataclass(frozen=True)
class Channel:
    index: int  # slot index in the record
    label: str  # original label
    name: str  # cleaned name
    fs: float
    spr: int
    pmin: float
    pmax: float
    dmin: float
    dmax: float
    unit: str

    @property
    def gain(self) -> float:
        return (self.pmax - self.pmin) / (self.dmax - self.dmin)

    @property
    def offset(self) -> float:
        return self.pmin - self.gain * self.dmin


class RawNpz:
    """One record (about 4 h of one patient) of the legacy raw package."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        with np.load(self.path, allow_pickle=False) as archive:
            self.meta = json.loads(bytes(archive["metadata_json"]).decode("utf-8"))
        if self.meta.get("kind") != CONTRACT:
            raise ValueError(f"not a {CONTRACT} package: {self.meta.get('kind')!r}")
        offset, shape, dtype = _npy_data_offset(self.path, "digital.npy")
        if dtype != np.dtype("<i2") or len(shape) != 2:
            raise ValueError(f"unexpected digital array {dtype} {shape}")
        self._digital = np.memmap(self.path, dtype="<i2", mode="r", offset=offset, shape=shape)
        self.record_seconds = float(self.meta["record_seconds"])
        self.n_records = int(self.meta["records"])
        slots = self.meta["offsets"]
        self._slot_start = list(slots[:-1])
        self._slot_len = [b - a for a, b in zip(slots[:-1], slots[1:])]
        annotation_slots = set(self.meta.get("annotations_indices", []))
        self.channels = [
            Channel(c["index"], c["label"], clean_channel_name(c["label"]), float(c["fs"]), int(c["spr"]),
                    float(c["pmin"]), float(c["pmax"]), float(c["dmin"]), float(c["dmax"]), c.get("unit", ""))
            for c in self.meta["channels"] if c["index"] not in annotation_slots
        ]
        if len({c.fs for c in self.channels}) != 1:
            raise ValueError("mixed sampling rates are not supported")
        self.fs = self.channels[0].fs
        self.samples = int(round(self.n_records * self.record_seconds * self.fs))
        self.names = [c.name for c in self.channels]
        if len(set(self.names)) != len(self.names):
            raise ValueError("duplicate channel names after cleaning")

    @property
    def duration(self) -> float:
        return self.samples / self.fs

    @property
    def start_local(self) -> str:
        return self.meta["start_local"]

    def close(self) -> None:
        self._digital = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _index(self, names) -> list[Channel]:
        by_name = {c.name: c for c in self.channels}
        missing = [n for n in names if n not in by_name]
        if missing:
            raise KeyError(f"channels not in record: {missing}")
        return [by_name[n] for n in names]

    def read_digital(self, start: int, stop: int, names=None) -> np.ndarray:
        """Raw ADC words, shape (channels, samples), int16."""
        chans = self.channels if names is None else self._index(names)
        start, stop = max(0, start), min(self.samples, stop)
        if stop <= start:
            return np.zeros((len(chans), 0), np.int16)
        spr = chans[0].spr
        if any(c.spr != spr for c in chans):
            raise ValueError("channels have different samples per record")
        r0, r1 = start // spr, (stop - 1) // spr + 1
        block = np.asarray(self._digital[r0:r1])
        out = np.empty((len(chans), (r1 - r0) * spr), np.int16)
        for row, c in enumerate(chans):
            a = self._slot_start[c.index]
            out[row] = block[:, a:a + spr].reshape(-1)
        return out[:, start - r0 * spr:stop - r0 * spr]

    def read_uv(self, start: int, stop: int, names=None) -> np.ndarray:
        """Physical values (µV for EEG channels), float32, shape (channels, samples)."""
        chans = self.channels if names is None else self._index(names)
        digital = self.read_digital(start, stop, [c.name for c in chans])
        gain = np.array([c.gain for c in chans], np.float64)[:, None]
        offset = np.array([c.offset for c in chans], np.float64)[:, None]
        return (digital * gain + offset).astype(np.float32)
