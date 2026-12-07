"""Signal sources for the viewer: one per pane choice (raw, each pipeline step, final result).

Two ways to get pixels:
* ``envelope`` from a min/max pyramid: any span up to the whole record, instant (raw, final result);
* ``window`` real samples of a short span: needed for step snapshots (computed on demand by the pipeline), display filters and montages.
  Step snapshots are therefore limited to ``max_window_s`` (default 300 s); asking for more raises ``NotAvailable`` with a reason the UI shows.
``ready``/``prepare`` split the cheap check from the possibly slow computation so a UI can run ``prepare`` on a worker thread.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from ..pipeline.engine.signal import output_rate
from ..pipeline.montage import output_names, stage_names
from ..pipeline.runner import SNAPSHOTS, Fitted, preview
from .envelope import MinMaxPyramid
from .reference import SYSTEM, snapshot_reference

MAX_STEP_WINDOW_S = 330.0  # the viewer limits sample views to 300 s; the rest absorbs the 10 s filter margins
PREPARE_MARGIN_MAX_S = 60.0  # a stage computed on demand computes this much (at most one view length) beyond what was asked on each side


class NotAvailable(Exception):
    """The requested view cannot be produced (e.g. a step snapshot over a span that is too long)."""


MMAP_MIN_BYTES = 1 << 20  # arrays of a cached pyramid at least this big are mapped, not read


def npz_arrays(path) -> dict[str, np.ndarray]:
    """The arrays of an UNCOMPRESSED .npz (what ``np.savez`` writes), the big ones memory-mapped where they lie in the file instead of read into memory: the pyramid of
    a 4 h record at 198 contacts is 1.5-1.9 GB, and opening a patient's records used to read all of them. The values are the file's own (read only). A compressed member,
    or anything this cannot parse, is read the ordinary way."""
    import struct
    import zipfile
    from numpy.lib import format as npf
    out: dict[str, np.ndarray] = {}
    with zipfile.ZipFile(path) as z, open(path, "rb") as f:
        for info in z.infolist():
            name = info.filename[:-4] if info.filename.endswith(".npy") else info.filename
            arr = None
            if info.compress_type == zipfile.ZIP_STORED and info.file_size >= MMAP_MIN_BYTES:
                f.seek(info.header_offset)
                head = f.read(30)
                if head[:4] == b"PK\x03\x04":
                    n_name, n_extra = struct.unpack("<HH", head[26:30])
                    f.seek(info.header_offset + 30 + n_name + n_extra)
                    version = npf.read_magic(f)
                    shape, fortran, dtype = (npf.read_array_header_1_0 if version == (1, 0) else npf.read_array_header_2_0)(f)
                    if not dtype.hasobject and len(shape) > 0 and all(n > 0 for n in shape):
                        arr = np.memmap(path, dtype=dtype, mode="r", offset=f.tell(), shape=shape, order="F" if fortran else "C")
            if arr is None:
                with z.open(info) as m:
                    arr = npf.read_array(m)
            out[name] = arr
    return out


def load_levels(path):
    if path is None or not Path(path).exists():
        return None
    try:
        z = npz_arrays(path)
        return [(int(b), z[f"lo{i}"], z[f"hi{i}"]) for i, b in enumerate(z["blocks"])]
    except (OSError, ValueError, KeyError, EOFError):
        return None


def save_levels(path, pyr) -> None:
    """Write a pyramid's derived levels next to the data, atomically (a reader never sees half a file). When another builder got there first and the file is in use
    (mapped: Windows cannot replace it), that one stays: it is the same pyramid of the same data."""
    import os
    st = pyr.levels_state()
    tmp = Path(f"{path}.{os.getpid()}.{id(pyr):x}.tmp.npz")
    np.savez(tmp, blocks=np.array([b for b, _, _ in st]), **{f"lo{i}": lo for i, (_, lo, _) in enumerate(st)}, **{f"hi{i}": hi for i, (_, _, hi) in enumerate(st)})
    try:
        tmp.replace(path)
    except OSError:
        if not Path(path).exists():
            raise
        tmp.unlink(missing_ok=True)


class SignalSource:
    key = ""
    label = ""
    names: list[str]
    fs: float
    duration: float
    max_window_s: float | None = None  # None: envelope works for any span
    uses_pyramid = True
    reference = SYSTEM  # the reference of the rows (reference.py): system | average | robust | bipolar (then ``names`` are electrode pairs)
    left_out: frozenset = frozenset()  # electrodes the person chose not to let go on after the repair step: this stage does not have them (the viewer does not call that a mismatch)

    def envelope(self, t0: float, t1: float, px: int, rows=None) -> tuple[np.ndarray, np.ndarray]:  # pragma: no cover - interface
        """Per pixel column (min, max), (channels, px). ``rows`` (indices into ``names``): only these, in this order, the same values as ``envelope(...)[rows]``."""
        raise NotImplementedError

    def window(self, t0: float, t1: float, rows=None) -> np.ndarray:  # pragma: no cover - interface
        """float32 (channels, round((t1-t0)*fs)) samples in uV starting at ``t0``; NaN where outside the record. ``rows``: as for ``envelope``."""
        raise NotImplementedError

    def exact(self, t0: float, t1: float, rows=None) -> np.ndarray:
        """``window`` made afresh for exactly [t0, t1), touching no cache of the source (the viewer's pieces are made on worker threads, several at once). The same
        values as ``window``."""
        return self.window(t0, t1, rows)

    def stage_envelope(self, t0: float, t1: float, px: int, rows=None):
        """(min, max) from a stored whole-record envelope of a stage that is otherwise computed on demand (None: there is none). Coarser than the samples, never wrong:
        it stands in while the samples are being made."""
        return None

    def stage_covers(self, t0: float, t1: float) -> bool:
        return False

    def ready(self, t0: float, t1: float, need_samples: bool = False) -> bool:
        return True

    def prepare(self, t0: float, t1: float) -> None:
        return None

    def has_data(self, t0: float, t1: float) -> bool:
        """Does this source have anything for [t0, t1)? (A stage that is stitched from several records may lack some of them.)"""
        return True

    def pyramid_for(self, t0: float, t1: float) -> bool:
        """Can [t0, t1) be drawn from an envelope (at once, any length)? Otherwise it needs real samples (computed on demand, a short span only)."""
        return self.uses_pyramid

    def robust_amplitude(self) -> np.ndarray:
        """Per-channel reference amplitude in uV (for auto gain): 2.5 x the median excursion from the baseline over the whole record,
        so a few large artefacts do not flatten everything else. From the coarsest pyramid level when available."""
        raise NotAvailable("no amplitude reference")

    def baseline(self) -> np.ndarray:
        """Per-channel display baseline in uV (median of the envelope mid-points over the record); subtracted for display only."""
        return np.zeros(len(self.names), np.float32)


class PrefixedSource(SignalSource):
    """Another source's rows under a branch prefix (``EEG·F3``, ``sEEG·F'3``): so the rows of the two branches can be in one view without meeting by name. Everything else is the
    inner source's. ``left_out``: the rows of the other branch (the view's channel list has both; this source has only its own)."""

    def __init__(self, inner: SignalSource, prefix: str, key: str, label: str, other_names=()):
        from .reference import OWN
        self.inner, self.prefix = inner, prefix
        self.key, self.label = key, label
        self.names = [prefix + n for n in inner.names]
        self.fs, self.duration = inner.fs, inner.duration
        self.max_window_s, self.uses_pyramid = inner.max_window_s, inner.uses_pyramid
        self.reference = OWN
        self.inner_reference = inner.reference
        self.left_out = frozenset(other_names) | frozenset(prefix + n for n in inner.left_out)

    def envelope(self, t0, t1, px, rows=None):
        return self.inner.envelope(t0, t1, px, rows)

    def window(self, t0, t1, rows=None):
        return self.inner.window(t0, t1, rows)

    def exact(self, t0, t1, rows=None):
        return self.inner.exact(t0, t1, rows)

    def stage_envelope(self, t0, t1, px, rows=None):
        return self.inner.stage_envelope(t0, t1, px, rows)

    def stage_covers(self, t0, t1):
        return self.inner.stage_covers(t0, t1)

    @property
    def cheap(self):
        return getattr(self.inner, "cheap", True)

    def ready(self, t0, t1, need_samples=False):
        return self.inner.ready(t0, t1, need_samples)

    def prepare(self, t0, t1):
        return self.inner.prepare(t0, t1)

    def has_data(self, t0, t1):
        return self.inner.has_data(t0, t1)

    def pyramid_for(self, t0, t1):
        return self.inner.pyramid_for(t0, t1)

    def robust_amplitude(self):
        return self.inner.robust_amplitude()

    def baseline(self):
        return self.inner.baseline()


def coarse_stats(lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(baseline, robust amplitude) per channel from coarse min/max blocks (uV, float)."""
    lo, hi = lo.astype(np.float32), hi.astype(np.float32)
    base = np.median((lo + hi) / 2, axis=1)
    ext = np.maximum(np.abs(lo - base[:, None]), np.abs(hi - base[:, None]))
    return base.astype(np.float32), np.maximum(2.5 * np.median(ext, axis=1), 1.0).astype(np.float32)


def _pad_window(arr: np.ndarray, start_sample: int, n: int, total: int) -> np.ndarray:
    """Return exactly ``n`` samples starting at ``start_sample``, NaN-padded where the record has no data."""
    out = np.full((arr.shape[0], n), np.nan, np.float32)
    a, b = max(start_sample, 0), min(start_sample + n, total)
    if b > a:
        out[:, a - start_sample:b - start_sample] = arr[:, :b - a]
    return out


class ArraySource(SignalSource):
    """In-memory or memory-mapped float array (channels, samples) with its own pyramid; used for the stored final result and in tests."""

    def __init__(self, key: str, label: str, names: list[str], fs: float, data: np.ndarray, first_block: int = 1, cache: str | Path | None = None,
                 reference: str = SYSTEM, left_out=()):
        self.key, self.label, self.names, self.fs = key, label, list(names), float(fs)
        self.reference = reference
        self.left_out = frozenset(left_out)
        self.data = data
        self.duration = data.shape[1] / fs
        levels = load_levels(cache)  # the pyramid of a stored result is computed once (seconds per hour of recording), not at every opening
        self.pyr = MinMaxPyramid(data, fs, first_block=first_block, levels=levels)
        if cache is not None and levels is None:
            save_levels(cache, self.pyr)

    def envelope(self, t0, t1, px, rows=None):
        return self.pyr.window(t0, t1, px, rows)

    def window(self, t0, t1, rows=None):
        a, n = int(round(t0 * self.fs)), int(round((t1 - t0) * self.fs))
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        return _pad_window(np.asarray(self.data[sel, max(a, 0):max(a, 0) + n], np.float32), a, n, self.data.shape[1])

    def _stats(self):
        """(baseline, robust amplitude) from the coarsest level: computed once (the view asks for them at every frame)."""
        if getattr(self, "_stats_cache", None) is None:
            _, lo, hi = self.pyr.levels[-1]
            self._stats_cache = coarse_stats(lo, hi)
        return self._stats_cache

    def robust_amplitude(self):
        return self._stats()[1]

    def baseline(self):
        return self._stats()[0]


class ReaderSource(SignalSource):
    """Raw signal of a record reader (``ScalpRecord`` or ``RawNpz``). The pyramid sits on the int16 counts and is cached on disk."""

    def __init__(self, reader, names: list[str], key="S0", label="原始", cache_dir: str | Path | None = None, first_block: int = 16):
        self.key, self.label, self.names, self.fs = key, label, list(names), float(reader.fs)
        self.reader, self.duration = reader, reader.samples / reader.fs
        if cache_dir is not None:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
        gains = []
        for n in names:
            c = next(c for c in reader.channels if (c["name"] if isinstance(c, dict) else c.name) == n)
            g = c.get("uv_per_count") if isinstance(c, dict) else c.gain
            if g is None:
                raise NotAvailable(f"channel {n} has no known gain")
            gains.append(float(g))
        counts = self._counts(reader, names, cache_dir)
        ident = f"{getattr(reader, 'path', '')}|{reader.samples}|{names}|{first_block}"
        if getattr(reader, "meta", None) and "extraction" in reader.meta:
            ident += reader.meta["extraction"].get("signal_sha256", "")
        cache = None if cache_dir is None else Path(cache_dir) / f"pyramid_{hashlib.sha1(ident.encode()).hexdigest()[:16]}.npz"
        levels = None
        if cache is not None and cache.exists():
            levels = load_levels(cache)  # (mapped, not read: the file is named after its content and never replaced)
        self.pyr = MinMaxPyramid(counts, self.fs, first_block=first_block, scale=gains, levels=levels)
        if cache is not None and levels is None:
            save_levels(cache, self.pyr)  # (atomic: the single record and the timeline may build the same one at once, in two threads)
        self.gains = np.array(gains, np.float32)

    @staticmethod
    def _counts(reader, names, cache_dir):
        sig = getattr(reader, "_sig", None)
        if sig is not None and list(names) == list(reader.names):
            return sig  # the memory-mapped int16 array itself, no copy
        if cache_dir is None:
            raise NotAvailable("a cache folder is needed to view a channel subset or a legacy package")
        path = Path(cache_dir) / f"counts_{hashlib.sha1((str(getattr(reader, 'path', '')) + str(names)).encode()).hexdigest()[:16]}.npy"
        if not path.exists():
            out = np.lib.format.open_memmap(str(path) + ".tmp", mode="w+", dtype=np.int16, shape=(len(names), reader.samples))
            for a in range(0, reader.samples, 1 << 21):
                out[:, a:a + (1 << 21)] = reader.read_digital(a, min(reader.samples, a + (1 << 21)), names)
            out.flush()
            del out
            Path(str(path) + ".tmp").replace(path)
        return np.load(path, mmap_mode="r")

    def envelope(self, t0, t1, px, rows=None):
        return self.pyr.window(t0, t1, px, rows)

    def window(self, t0, t1, rows=None):
        a, n = int(round(t0 * self.fs)), int(round((t1 - t0) * self.fs))
        names = self.names if rows is None else [self.names[int(r)] for r in rows]
        got = self.reader.read_uv(max(a, 0), max(a, 0) + n, names) if n > 0 else np.zeros((len(names), 0), np.float32)
        return _pad_window(got, a, n, self.reader.samples)

    def _stats(self):
        if getattr(self, "_stats_cache", None) is None:
            _, lo, hi = self.pyr.levels[-1]
            self._stats_cache = coarse_stats(lo.astype(np.float32) * self.gains[:, None], hi.astype(np.float32) * self.gains[:, None])
        return self._stats_cache

    def robust_amplitude(self):
        return self._stats()[1]

    def baseline(self):
        return self._stats()[0]


class StepSource(SignalSource):
    """A pipeline snapshot (S1-S6) computed on demand for a short window with warm-up and the stored fitted state (masks, ASR calibration)."""

    uses_pyramid = False

    def __init__(self, key: str, read, samples: int, fitted: Fitted, max_window_s: float = MAX_STEP_WINDOW_S, warmup: float = 20.0, baseline=None):
        if key not in SNAPSHOTS or key in ("S7",):
            raise ValueError(f"{key} is not a computable step snapshot")
        self.key, self.label = key, SNAPSHOTS[key]
        self.read, self.samples, self.fitted = read, samples, fitted
        self.reference = snapshot_reference(key, fitted.config)
        # the rows of a stage: the electrodes, or the pairs from the re-reference on in a bipolar run (what the pipeline's snapshots of it have)
        self.names = stage_names(fitted.config, fitted.names, key)
        self.left_out = frozenset(fitted.names) - frozenset(self.names) if self.reference != "bipolar" else frozenset()
        self.fs = float(fitted.fs) if key != "S6" else float(output_rate(fitted.config["processing"], fitted.fs))
        self.duration = samples / fitted.fs
        self.max_window_s, self.warmup = max_window_s, warmup
        self._baseline = None if baseline is None else np.asarray(baseline, np.float32)  # steps before the high-pass still carry the DC offset
        self._cache: tuple[float, float, np.ndarray] | None = None  # (t0, t1, samples) with a margin around what was asked

    def baseline(self):
        return np.zeros(len(self.names), np.float32) if self._baseline is None else self._baseline

    def _clamp(self, t0, t1):
        return max(t0, 0.0), min(t1, self.duration)

    def _check(self, t0, t1):
        if t1 - t0 > self.max_window_s:
            raise NotAvailable(f"{self.label}: 放大到 {self.max_window_s / 60:.0f} 分钟以内才能按需计算（当前 {(t1 - t0) / 60:.1f} 分钟）")

    def ready(self, t0, t1, need_samples=False):
        if t1 - t0 > self.max_window_s:
            return True  # nothing to wait for: it will raise NotAvailable
        a, b = self._clamp(t0, t1)
        return b <= a or (self._cache is not None and self._cache[0] <= a and self._cache[1] >= b)

    def prepare(self, t0, t1):
        self._check(t0, t1)
        if self.ready(t0, t1):
            return
        lo, hi = self._clamp(t0, t1)
        span = min(hi - lo, PREPARE_MARGIN_MAX_S)
        a, b = max(0.0, lo - span), min(self.duration, hi + span)  # margin: panning inside it costs nothing
        try:
            arr = preview(self.read, self.samples, self.fitted, a, b, keys=(self.key,), warmup=self.warmup)[self.key]
        except ValueError as e:  # a table the pipeline refuses (no usable bipolar pair, an order that does not go with it): the pane says so
            raise NotAvailable(f"{self.label}：{e}") from e
        self._cache = (a, b, arr.astype(np.float32))

    cheap = False  # (its samples are computed: the viewer makes them on a worker)

    def exact(self, t0, t1, rows=None):
        n = int(round((t1 - t0) * self.fs))
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        out = np.full((len(self.names) if rows is None else len(sel), n), np.nan, np.float32)
        lo, hi = self._clamp(t0, t1)
        if hi <= lo:
            return out
        try:
            arr = preview(self.read, self.samples, self.fitted, lo, hi, keys=(self.key,), warmup=self.warmup)[self.key]
        except ValueError as e:
            raise NotAvailable(f"{self.label}：{e}") from e
        off = int(round((lo - t0) * self.fs))
        seg = np.asarray(arr, np.float32)[sel, :max(0, n - off)]
        out[:, off:off + seg.shape[1]] = seg
        return out

    def window(self, t0, t1, rows=None):
        self._check(t0, t1)
        n = int(round((t1 - t0) * self.fs))
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        out = np.full((len(self.names) if rows is None else len(sel), n), np.nan, np.float32)
        lo, hi = self._clamp(t0, t1)
        if hi <= lo:
            return out
        self.prepare(lo, hi)
        a, _, arr = self._cache
        i = int(round((lo - a) * self.fs))  # where the clamped span starts in the cache
        off = int(round((lo - t0) * self.fs))  # where it starts in the output (NaN before the record starts)
        seg = arr[sel, i:i + (n - off)]
        out[:, off:off + seg.shape[1]] = seg
        return out

    def envelope(self, t0, t1, px, rows=None):
        w = self.window(t0, t1, rows)
        return MinMaxPyramid(w, self.fs).window(0.0, w.shape[1] / self.fs, px)


STAGE_SHORT_SPAN = 200.0  # seconds: below it a staged source shows real samples, above it the stored envelope


class StagedSource(StepSource):
    """A pipeline step that has been run over the whole record: the min/max pyramid of its output is stored, so any span is drawn at once (no five-minute limit,
    nothing to wait for). A short span still comes from the on-demand computation: real samples, and the same values the stored run made."""

    def __init__(self, key: str, read, samples: int, fitted: Fitted, stage_file: str | Path, baseline=None, **kw):
        super().__init__(key, read, samples, fitted, baseline=baseline, **kw)
        with np.load(stage_file) as z:  # (read, then closed: Windows cannot replace a file that is open when the stage is made again)
            levels = [(int(b), z[f"lo{i}"], z[f"hi{i}"]) for i, b in enumerate(z["blocks"])]
            n = int(z["samples"])
        # level 0 would be the raw samples, which are not kept: the first stored level stands in for it (a column is never finer than one block)
        self.pyr = MinMaxPyramid(np.broadcast_to(np.zeros(1, np.float32), (len(self.names), n)), self.fs, first_block=int(levels[0][0]), levels=levels)
        self.pyr.levels[0] = self.pyr.levels[1]

    def pyramid_for(self, t0, t1):
        return (t1 - t0) > STAGE_SHORT_SPAN

    def envelope(self, t0, t1, px, rows=None):
        if self.pyramid_for(t0, t1):
            return self.pyr.window(t0, t1, px, rows)
        return super().envelope(t0, t1, px, rows)

    def stage_envelope(self, t0, t1, px, rows=None):
        return self.pyr.window(t0, t1, px, rows)

    def stage_covers(self, t0, t1):
        return True

    def ready(self, t0, t1, need_samples=False):
        return True if self.pyramid_for(t0, t1) and not need_samples else super().ready(t0, t1, need_samples)

    def prepare(self, t0, t1):
        if not self.pyramid_for(t0, t1):
            super().prepare(t0, t1)

    def _check(self, t0, t1):
        if not self.pyramid_for(t0, t1):
            super()._check(t0, t1)


def stage_pyramid(levels: list, rows: int, samples: int, fs: float) -> MinMaxPyramid:
    """A pyramid from a stored stage's levels (no samples: the first stored level stands in for level 0; a column is never finer than one block)."""
    pyr = MinMaxPyramid(np.broadcast_to(np.zeros(1, np.float32), (rows, samples)), fs, first_block=int(levels[0][0]), levels=levels)
    pyr.levels[0] = pyr.levels[1]
    return pyr


class ComputedSource(SignalSource):
    """A stage computed on demand for a short window by a function of the branch (``compute(t0, t1) -> (samples, time of the first sample)``), cached with a margin
    around what was asked (panning inside it costs nothing). The sEEG branch's steps use it (the EEG branch's ``StepSource`` is bound to the EEG pipeline)."""

    uses_pyramid = False

    def __init__(self, key: str, label: str, names: list[str], fs: float, duration: float, compute, *, reference: str = SYSTEM, left_out=(), baseline=None,
                 max_window_s: float = MAX_STEP_WINDOW_S):
        self.key, self.label, self.names, self.fs, self.duration = key, label, list(names), float(fs), float(duration)
        self.compute, self.reference, self.left_out = compute, reference, frozenset(left_out)
        self.max_window_s = max_window_s
        self._baseline = None if baseline is None else np.asarray(baseline, np.float32)
        self._cache: tuple[float, float, np.ndarray] | None = None
        self.pyr: MinMaxPyramid | None = None  # a stored whole-record envelope (``attach_stage``): long spans are drawn from it, short ones while their samples are made
        self.stage_tag = ""  # (what the stored envelope was made for: the caller's signature)

    cheap = False  # (its samples are computed: the viewer makes them on a worker)

    def attach_stage(self, levels: list, samples: int, tag: str = "") -> None:
        """The stage's whole-record envelope, made in the background or stored (any thread: one assignment)."""
        self.pyr, self.stage_tag = stage_pyramid(levels, len(self.names), samples, self.fs), tag

    def baseline(self):
        return np.zeros(len(self.names), np.float32) if self._baseline is None else self._baseline

    def _clamp(self, t0, t1):
        return max(t0, 0.0), min(t1, self.duration)

    def pyramid_for(self, t0, t1):
        return self.pyr is not None and (t1 - t0) > STAGE_SHORT_SPAN

    def stage_envelope(self, t0, t1, px, rows=None):
        pyr = self.pyr
        return None if pyr is None else pyr.window(t0, t1, px, rows)

    def stage_covers(self, t0, t1):
        return self.pyr is not None

    def exact(self, t0, t1, rows=None):
        n = int(round((t1 - t0) * self.fs))
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        out = np.full((len(self.names) if rows is None else len(sel), n), np.nan, np.float32)
        lo, hi = self._clamp(t0, t1)
        if hi <= lo:
            return out
        try:
            arr, start = self.compute(lo, hi)
        except ValueError as e:
            raise NotAvailable(f"{self.label}：{e}") from e
        i = max(int(round((lo - start) * self.fs)), 0)
        off = int(round((lo - t0) * self.fs))
        seg = np.asarray(arr, np.float32)[sel, i:i + max(0, n - off)]
        out[:, off:off + seg.shape[1]] = seg
        return out

    def _check(self, t0, t1):
        if self.pyramid_for(t0, t1):
            return
        if t1 - t0 > self.max_window_s:
            raise NotAvailable(f"{self.label}: 放大到 {self.max_window_s / 60:.0f} 分钟以内才能按需计算（当前 {(t1 - t0) / 60:.1f} 分钟；“运行到此步”之后任意缩放都能看）")

    def ready(self, t0, t1, need_samples=False):
        if self.pyramid_for(t0, t1) and not need_samples:
            return True
        if t1 - t0 > self.max_window_s:
            return True
        a, b = self._clamp(t0, t1)
        return b <= a or (self._cache is not None and self._cache[0] <= a + 1e-9 and self._cache[1] >= b - 1e-9)

    def prepare(self, t0, t1):
        if self.pyramid_for(t0, t1):
            return
        self._check(t0, t1)
        if self.ready(t0, t1):
            return
        lo, hi = self._clamp(t0, t1)
        span = min(hi - lo, PREPARE_MARGIN_MAX_S)  # (the view keeps its own display window for panning: a margin of one view length up to a minute is enough here)
        a, b = max(0.0, lo - span), min(self.duration, hi + span)
        try:
            arr, start = self.compute(a, b)
        except ValueError as e:
            raise NotAvailable(f"{self.label}：{e}") from e
        self._cache = (start, start + arr.shape[1] / self.fs, arr.astype(np.float32))

    def window(self, t0, t1, rows=None):
        self._check(t0, t1)
        n = int(round((t1 - t0) * self.fs))
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        out = np.full((len(self.names) if rows is None else len(sel), n), np.nan, np.float32)
        lo, hi = self._clamp(t0, t1)
        if hi <= lo:
            return out
        self.prepare(lo, hi)
        a, _, arr = self._cache
        i = int(round((lo - a) * self.fs))
        off = int(round((lo - t0) * self.fs))
        seg = arr[sel, max(i, 0):max(i, 0) + (n - off)]
        out[:, off:off + seg.shape[1]] = seg
        return out

    def envelope(self, t0, t1, px, rows=None):
        if self.pyramid_for(t0, t1):
            return self.pyr.window(t0, t1, px, rows)
        w = self.window(t0, t1, rows)
        return MinMaxPyramid(w, self.fs).window(0.0, w.shape[1] / self.fs, px)


class ComputedStagedSource(ComputedSource):
    """A ``ComputedSource`` whose whole-record min/max pyramid is stored ("run up to this step"): any span is drawn at once; a short one still from real samples."""

    def __init__(self, *a, stage_file: str | Path, **kw):
        super().__init__(*a, **kw)
        with np.load(stage_file) as z:  # (read, then closed: the step's file is made again in place)
            levels = [(int(b), z[f"lo{i}"], z[f"hi{i}"]) for i, b in enumerate(z["blocks"])]
            n = int(z["samples"])
        self.attach_stage(levels, n, str(stage_file))


def save_stage(path: str | Path, env, samples_in_stage: int) -> None:
    """Write the pyramid of a streamed stage (``StreamingEnvelope``) next to the others; atomic."""
    levels = env.levels()
    tmp = Path(str(path) + ".tmp.npz")
    np.savez(tmp, blocks=np.array([b for b, _, _ in levels]), samples=np.int64(samples_in_stage), **{f"lo{i}": lo for i, (_, lo, _) in enumerate(levels)},
             **{f"hi{i}": hi for i, (_, _, hi) in enumerate(levels)})
    tmp.replace(path)
