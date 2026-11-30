"""The extracted sEEG record (``eegstudio_seeg_v1``) and its reader.

A record folder holds ``signal.npy`` (int16 ADC counts, rows x samples, at the file's own rate), ``meta.json`` (rows with their gains, the shafts, where the
signal came from), ``doctor_events.json`` (LOG and CMT, copied), ``stim.json`` (the stimulation marks, ``seeg.stim``) and ``done.json``.
Rows are the contacts (in file order) and the aux channels the person chose; unused inputs, the scalp part and the rest are not copied.
``SeegRecord`` has the read interface of ``ScalpRecord`` (names, fs, samples, channels, read_digital, read_uv), so the viewer's raw source accepts it.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .shafts import Shaft

KIND = "eegstudio_seeg_v1"


class SeegRecord:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not (self.path / "done.json").exists():
            raise ValueError(f"{self.path} is not a completed sEEG record (no done.json; an interrupted extraction?)")
        self.meta = json.loads((self.path / "meta.json").read_text(encoding="utf-8"))
        if self.meta.get("kind") != KIND:
            raise ValueError(f"not a {KIND} record")
        self._sig = np.load(self.path / "signal.npy", mmap_mode="r")
        self.channels = self.meta["channels"]
        self.names = [c["name"] for c in self.channels]
        self.fs = float(self.meta["fs"])
        self.samples = int(self.meta["samples"])
        if self._sig.shape != (len(self.names), self.samples):
            raise ValueError("signal array does not match the metadata")

    # ------------------------------------------------------------------ description
    @property
    def id(self) -> str:
        return self.meta["id"]

    @property
    def duration(self) -> float:
        return self.samples / self.fs

    @property
    def start_local(self) -> str:
        return self.meta.get("start_local", "")

    @property
    def uids(self) -> list[str]:
        return [c["uid"] for c in self.channels]

    @property
    def contacts(self) -> list[str]:
        return [c["name"] for c in self.channels if c["kind"] == "seeg"]

    @property
    def aux(self) -> list[str]:
        return [c["name"] for c in self.channels if c["kind"] != "seeg"]

    @property
    def shafts(self) -> list[Shaft]:
        return [Shaft.from_json(s) for s in self.meta.get("shafts", [])]

    @property
    def doctor_events(self) -> dict:
        return json.loads((self.path / "doctor_events.json").read_text(encoding="utf-8"))

    @property
    def stim_events(self) -> list[dict]:
        p = self.path / "stim.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    def gain(self, name: str) -> float | None:
        return self.channels[self._rows([name])[0]].get("uv_per_count")

    # ------------------------------------------------------------------ signal
    def _rows(self, names) -> list[int]:
        if names is None:
            return list(range(len(self.names)))
        missing = [n for n in names if n not in self.names]
        if missing:
            raise KeyError(f"channels not in record: {missing}")
        return [self.names.index(n) for n in names]

    def read_digital(self, start: int, stop: int, names=None) -> np.ndarray:
        start, stop = max(0, start), min(self.samples, stop)
        rows = self._rows(names)
        if stop <= start:
            return np.zeros((len(rows), 0), np.int16)
        return np.asarray(self._sig[rows, start:stop])

    def read_uv(self, start: int, stop: int, names=None) -> np.ndarray:
        rows = self._rows(names)
        gains = []
        for r in rows:
            g = self.channels[r].get("uv_per_count")
            if g is None:
                raise ValueError(f"channel {self.names[r]!r} has no known gain; cannot scale to uV")
            gains.append(g)
        return self.read_digital(start, stop, [self.names[r] for r in rows]).astype(np.float32) * np.array(gains, np.float32)[:, None]

    def close(self) -> None:
        self._sig = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def list_records(folder: str | Path) -> list[Path]:
    """Completed sEEG record folders below ``folder`` (partial extractions are ignored)."""
    out = []
    for d in sorted(Path(folder).iterdir()) if Path(folder).exists() else []:
        if (d / "done.json").exists() and (d / "meta.json").exists():
            try:
                if json.loads((d / "meta.json").read_text(encoding="utf-8")).get("kind") == KIND:
                    out.append(d)
            except ValueError:
                continue
    return out
