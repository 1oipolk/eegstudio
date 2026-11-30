"""Direct reader for Nihon Kohden ``.EEG`` waveform files (no converter, no copy of unused channels).

Header parsing is ported from ``transferSoft/selected/survey_disk.py`` (read-only reference). Verified on real data:
  * data layout is sample-major with ``n_channels + 1`` little-endian uint16 words per sample (the extra word is the
    event/marker word); the signed ADC value is ``word - 32768``;
  * for an EEG-type record all 31 x 14400 s x 500 Hz words equal the official converter's digital values (0 mismatches);
  * the gain is NOT fixed by the sensitivity code (0x0510 on every channel of every file). The official converter writes 0.09765625
    uV per count for the EEG-type files and for the 162-contact sEEG files, but **0.390625** for the 198-contact sEEG files (6 files compared,
    samples identical, see ``PLAN_SEEG.md`` section 0). What tells them apart is the u16 at header offset 0x1820 (EEG-1200A V01.00): 512 -> 50/512,
    128 -> 50/128 uV per count (all 374 real files hold one of the two). Any other value, any other sensitivity code and the DC-type inputs
    (``DC01``..., ``$A1``...: another scale in the converter) give no gain instead of a guess. Other header versions keep the legacy rule
    (code 0x0510 -> 100/1024; never compared with a converter).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

VALID_HEADERS = {
    "EEG-1100A V01.00", "EEG-1100B V01.00", "EEG-1100C V01.00", "QI-403A   V01.00", "QI-403A   V02.00",
    "EEG-2100  V01.00", "EEG-2100  V02.00", "DAE-2100D V01.30", "DAE-2100D V02.00", "EEG-1200A V01.00",
}

DEFAULT_CHANNELS = (
    ["FP1", "FP2", "F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2", "F7", "F8", "T3", "T4", "T5", "T6", "FZ", "CZ", "PZ", "E",
     "PG1", "PG2", "A1", "A2", "T1", "T2"]
    + [f"X{i}" for i in range(1, 12)] + [f"NA{i}" for i in range(1, 6)] + [f"DC{i:02}" for i in range(1, 33)]
    + ["BN1", "BN2", "Mark1", "Mark2"] + [f"NA{i}" for i in range(6, 28)] + ["X12/BP1", "X13/BP2", "X14/BP3", "X15/BP4"]
    + [f"X{i}" for i in range(16, 166)] + ["NA28", "Z"]
)

# sensitivity code (last u16 of the 10-byte channel entry) -> microvolts per ADC count. LEGACY rule: valid as such only for header versions other than
# EEG-1200A; for EEG-1200A the gain comes from GAIN_FROM_WORD (``NkHeader.uv_per_count``).
UV_PER_COUNT = {0x0510: 100.0 / 1024.0}
GAIN_WORD_OFFSET = 0x1820  # EEG-1200A V01.00: u16 whose value fixes the gain (empirical, matches the official converter on 6 files)
GAIN_FROM_WORD = {512: 50.0 / 512.0, 128: 50.0 / 128.0}  # -> uV per count (0.09765625 and 0.390625)
GAIN_RULE_VERSION = 2  # 1 = "code 0x0510 -> 100/1024 for everything" (wrong by 4x for the 198-contact sEEG files)


def is_dc_input(name: str) -> bool:
    """DC-type inputs (``DC01``..., ``$A1``...) are scaled differently by the converter (about 366 / 183 uV per count); not modelled."""
    n = name.strip().upper()
    return n.startswith("$") or (n.startswith("DC") and n[2:].isdigit())


@dataclass(frozen=True)
class NkHeader:
    version: str
    n_channels: int  # signal channels; every sample carries one more (event) word
    n_samples: int
    fs: int
    data_offset: int
    physical_channel_indices: tuple[int, ...]
    channel_names: tuple[str, ...]
    sensitivity_codes: tuple[int, ...]
    gain_word: int | None = None  # EEG-1200A only: the u16 at GAIN_WORD_OFFSET

    def uv_per_count(self, column: int) -> float | None:
        """Microvolts per ADC count of a channel, or None when there is no verified rule (never a guess)."""
        if is_dc_input(self.channel_names[column]):
            return None
        code = self.sensitivity_codes[column]
        if code not in UV_PER_COUNT:
            return None
        if self.version == "EEG-1200A V01.00":
            return GAIN_FROM_WORD.get(self.gain_word)
        return UV_PER_COUNT[code]

    @property
    def words_per_sample(self) -> int:
        return self.n_channels + 1

    @property
    def duration(self) -> float:
        return self.n_samples / self.fs


def _decode(data: bytes) -> str:
    end = next((i for i in range(0, len(data) - 1, 2) if data[i] == 0 and data[i + 1] == 0), len(data))
    sig = data[:end]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or (len(sig) >= 4 and sig[1::2].count(0) >= max(2, (len(sig[1::2]) * 4) // 5)):
        for enc in ("utf-16", "utf-16le", "utf-16be"):
            try:
                return sig.decode(enc).rstrip("\x00").strip()
            except UnicodeDecodeError:
                pass
    for enc in ("utf-8", "gb18030", "shift_jis", "latin1"):
        try:
            return data.decode(enc).rstrip("\x00").strip()
        except UnicodeDecodeError:
            continue
    return ""


def channel_labels(path_21e: Path) -> list[str]:
    """Electrode-index -> name table from the ``.21E`` file (falls back to the NK default table)."""
    labels = list(DEFAULT_CHANNELS)
    if not path_21e.exists():
        return labels
    data = path_21e.read_bytes()
    text = ""
    for enc in ("utf-8", "gb18030", "shift_jis", "latin1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    active = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            active = "ELECTRODE" in line.upper() or "REFERENCE" in line.upper()
        elif active and "=" in line:
            idx, name = line.split("=", 1)
            try:
                i = int(idx.strip())
            except ValueError:
                continue
            if i < 0:
                continue
            if i >= len(labels):
                labels.extend(["UNK"] * (i + 1 - len(labels)))
            labels[i] = name.strip()
    return labels


class _Reader:
    def __init__(self, stream):
        self.s = stream

    def raw(self, offset: int, size: int) -> bytes:
        self.s.seek(offset)
        data = self.s.read(size)
        if len(data) != size:
            raise ValueError(f"file too short at offset {offset} (+{size})")
        return data

    def u8(self, o): return self.raw(o, 1)[0]
    def u16(self, o): return struct.unpack("<H", self.raw(o, 2))[0]
    def u32(self, o): return struct.unpack("<I", self.raw(o, 4))[0]


def read_header(path: str | Path) -> NkHeader:
    path = Path(path)
    labels = channel_labels(path.with_suffix(".21E"))
    size = path.stat().st_size
    with path.open("rb") as stream:
        r = _Reader(stream)
        version = _decode(r.raw(0, 16))
        if version not in VALID_HEADERS:
            raise ValueError(f"not a supported Nihon Kohden EEG header: {version!r}")
        if version != "EEG-1200A V01.00" and r.u8(0x17FE) != 1:
            raise ValueError("bad waveform block signature")
        n_control = r.u8(0x91)
        if n_control < 1:
            raise ValueError("no control block in EEG header")
        ext_sfreq = ext_indices = None
        data_start = None
        gain_word = None
        if version == "EEG-1200A V01.00":
            gain_word = r.u16(GAIN_WORD_OFFSET) if size >= GAIN_WORD_OFFSET + 2 else None
            ext = r.u32(0x03EE)
            block2 = r.u32(ext + 18)
            block3 = r.u32(block2 + 20)
            n_ch = r.u16(block3 + 68)
            if not 1 <= n_ch <= 4096:
                raise ValueError(f"invalid channel count {n_ch}")
            ext_sfreq = r.u16(block3 + 40) & 0x3FFF
            ext_indices = [r.u16(block3 + 72 + i * 10) for i in range(n_ch)]
            data_start = block3 + 72 + n_ch * 10
            if data_start >= size or (size - data_start) % ((n_ch + 1) * 2):
                raise ValueError("EEG-1200A data area is not a whole number of samples")
        blocks = []
        for ci in range(n_control):
            ca = r.u32(0x92 + ci * 20)
            n_data = r.u8(ca + 17)
            if n_data < 1:
                raise ValueError("no data block in control block")
            for di in range(n_data):
                da = r.u32(ca + 18 + di * 20)
                fs = r.u16(da + 0x1A) & 0x3FFF
                if ext_indices is not None:
                    if ext_sfreq and 1 <= ext_sfreq <= 100000:
                        fs = ext_sfreq
                    if n_control != 1 or n_data != 1:
                        raise ValueError("EEG-1200A with several control/data blocks is not supported")
                    indices, start = ext_indices, data_start
                    samples = (size - start) // ((len(indices) + 1) * 2)
                else:
                    n_ch = r.u8(da + 0x26)
                    if not 1 <= n_ch <= 255:
                        raise ValueError(f"invalid channel count {n_ch}")
                    indices = [r.u8(da + 0x27 + i * 10) for i in range(n_ch)]
                    start = da + 0x27 + n_ch * 10
                    samples = r.u32(da + 0x1C) * fs // 10
                table = r.raw(start - len(indices) * 10, len(indices) * 10)
                codes = tuple(struct.unpack("<H", table[i * 10 + 8:i * 10 + 10])[0] for i in range(len(indices)))
                names = tuple(labels[i] if i < len(labels) else f"UNK{i}" for i in indices)
                blocks.append(dict(fs=fs, samples=samples, indices=tuple(indices), names=names, start=start, codes=codes))
    first = blocks[0]
    for b in blocks[1:]:
        if b["names"] != first["names"] or b["fs"] != first["fs"]:
            raise ValueError("data blocks differ in channels or sampling rate")
    if first["fs"] <= 0 or first["samples"] <= 0:
        raise ValueError("invalid sampling rate or sample count")
    return NkHeader(version, len(first["names"]), sum(b["samples"] for b in blocks), first["fs"], first["start"],
                    first["indices"], first["names"], first["codes"], gain_word)


class NkRecording:
    """Memory-mapped ADC words of one ``.EEG`` file (read-only)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.header = read_header(self.path)
        h = self.header
        self._words = np.memmap(self.path, dtype="<u2", mode="r", offset=h.data_offset, shape=(h.n_samples, h.words_per_sample))

    @property
    def fs(self) -> int:
        return self.header.fs

    @property
    def samples(self) -> int:
        return self.header.n_samples

    @property
    def names(self) -> tuple[str, ...]:
        return self.header.channel_names

    def read_adc(self, start: int, stop: int, columns=None) -> np.ndarray:
        """Signed ADC counts, int16, shape (channels, samples). ``columns`` are channel indices (not the event word)."""
        start, stop = max(0, start), min(self.samples, stop)
        cols = list(range(self.header.n_channels)) if columns is None else list(columns)
        if any(not 0 <= c < self.header.n_channels for c in cols):
            raise IndexError("channel column out of range")
        if stop <= start:
            return np.zeros((len(cols), 0), np.int16)
        block = np.asarray(self._words[start:stop][:, cols])  # (samples, ch) uint16
        return (block.astype(np.int32) - 32768).astype(np.int16).T.copy()

    def uv_per_count(self, column: int) -> float:
        g = self.header.uv_per_count(column)
        if g is None:
            raise ValueError(f"no verified gain for channel {self.names[column]!r} (sensitivity code 0x{self.header.sensitivity_codes[column]:04x}, "
                             f"gain word {self.header.gain_word}); cannot scale to uV")
        return g

    def read_uv(self, start: int, stop: int, columns=None) -> np.ndarray:
        cols = list(range(self.header.n_channels)) if columns is None else list(columns)
        adc = self.read_adc(start, stop, cols).astype(np.float32)
        return adc * np.array([self.uv_per_count(c) for c in cols], np.float32)[:, None]

    def iter_chunks(self, columns, chunk_samples: int = 2 ** 20):
        """Yield (start, int16 array) over the whole file for the chosen channels, bounded memory."""
        for a in range(0, self.samples, chunk_samples):
            yield a, self.read_adc(a, a + chunk_samples, columns)

    def close(self) -> None:
        self._words = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
