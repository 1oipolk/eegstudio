"""Reader for the extracted scalp record (``eegstudio_scalp_v1``): int16 ADC counts, channel-major, memory-mapped.

Same read interface as ``RawNpz`` (``names``, ``fs``, ``samples``, ``read_digital``, ``read_uv``) so viewer, pipeline and
detectors accept either. Gains come from the recorded sensitivity code; a channel without a known gain refuses ``read_uv``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

KIND = "eegstudio_scalp_v1"


class ScalpRecord:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not (self.path / "done.json").exists():
            raise ValueError(f"{self.path} is not a completed scalp record (no done.json; an interrupted extraction?)")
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

    @property
    def duration(self) -> float:
        return self.samples / self.fs

    @property
    def start_local(self) -> str:
        return self.meta["start_local"]

    @property
    def doctor_events(self) -> dict:
        return json.loads((self.path / "doctor_events.json").read_text(encoding="utf-8"))

    @property
    def seeg_registry(self) -> dict:
        return json.loads((self.path / "seeg_registry.json").read_text(encoding="utf-8"))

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
                raise ValueError(f"channel {self.names[r]!r} has no known gain (unknown sensitivity code); cannot scale to uV")
            gains.append(g)
        return self.read_digital(start, stop, [self.names[r] for r in rows]).astype(np.float32) * np.array(gains, np.float32)[:, None]

    def close(self) -> None:
        self._sig = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
