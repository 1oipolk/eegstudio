"""Real-data check of the raw-stage export (the signal as imported): time, peak memory, and a lossless read-back (EDF digital values == the record's ADC counts).

    .venv/Scripts/python.exe -X utf8 tools/export_raw_real.py eeg  <records folder> <work folder> <out> <record id> [edf|npz]
    .venv/Scripts/python.exe -X utf8 tools/export_raw_real.py seeg <sEEG records folder> <work folder> <out> <record id> [edf|npz]

Prints one JSON line. Reads the EDF back block by block (a 4 h sEEG file does not fit in memory as float64).
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def peak_mb() -> float:
    try:
        import psutil
        m = psutil.Process().memory_info()
        return round(getattr(m, "peak_wset", m.rss) / 2 ** 20, 1)
    except ImportError:
        pass
    try:  # Windows without psutil: GetProcessMemoryInfo
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return -1.0
        return round(c.PeakPagefileUsage / 2 ** 20, 1)  # (private bytes: the memory-mapped files are not counted)
    except Exception:
        return -1.0


def edf_digital_equal(path: Path, counts, rows: list[int]) -> bool:
    """Compare the EDF's 16-bit values with the counts, data record by data record (memory-mapped)."""
    raw = np.memmap(path, np.uint8, "r")
    head = bytes(raw[:256])
    ns, n_rec = int(head[252:256]), int(head[236:244])
    spr = [int(bytes(raw[256 + ns * 216 + i * 8:256 + ns * 216 + (i + 1) * 8])) for i in range(ns)]
    per = sum(spr)
    data = np.memmap(path, "<i2", "r", offset=256 * (ns + 1), shape=(n_rec, per))
    n = counts.shape[1]
    s = spr[0]
    step = max(1, (64 << 20) // (per * 2))
    for r0 in range(0, n_rec, step):
        r1 = min(n_rec, r0 + step)
        blk = np.asarray(data[r0:r1, :s * len(rows)]).reshape(r1 - r0, len(rows), s).transpose(1, 0, 2).reshape(len(rows), -1)
        a, b = r0 * s, min(n, r1 * s)
        if b > a and not np.array_equal(blk[:, :b - a], np.asarray(counts[rows, a:b])):
            return False
    return True


def main(argv) -> int:
    branch, records, work, out, rid = argv[:5]
    fmt = argv[5] if len(argv) > 5 else "edf"
    out = Path(out)
    t = time.time()
    if branch == "eeg":
        from eegstudio.export import export_records
        from eegstudio.project import Project
        project = Project(records, work)
        s = export_records(project, [rid], out, fmt, stage="raw", operator="e2e-check")
        rec_path = Path(project.entry(rid).path)
    else:
        from eegstudio.seeg.cli_cmds import _sessions
        from eegstudio.seeg.export import export_records
        from eegstudio.seeg.record import SeegRecord
        d = Path(records) / rid
        wired = _sessions([d], work)
        s = export_records([wired[SeegRecord(d).id]], out, fmt, stage="raw", operator="e2e-check")
        rec_path = d
    secs = time.time() - t
    peak_export = peak_mb()
    r = s["records"][0]
    meta = json.loads((rec_path / "meta.json").read_text(encoding="utf-8"))
    counts = np.load(rec_path / "signal.npy", mmap_mode="r")
    rows = [meta["channels"].index(c) for c in meta["channels"] if c["name"] in r["channels"]]
    if fmt == "edf":
        same = edf_digital_equal(out / f"{rid}.edf", counts, rows)
    else:
        z = np.load(out / f"{rid}.npz", mmap_mode="r")
        sig = z["signal"]
        g = np.asarray(r["uv_per_count"], np.float32)
        same = all(np.array_equal(sig[k, :2_000_000], np.asarray(counts[rows[k], :2_000_000], np.float32) * g[k]) for k in range(0, len(rows), max(1, len(rows) // 8)))
    print(json.dumps(dict(branch=branch, record=rid, format=fmt, seconds_export=round(secs, 1), peak_mb_export=peak_export, peak_mb_with_check=peak_mb(), rows=len(r["channels"]), fs=r["fs"],
                          hours=round(r["seconds"] / 3600, 2), bytes_mb=round(r["bytes"] / 2 ** 20, 1), lossless=bool(same), files=r["files"],
                          without_gain=r["channels_without_gain"], stage=s["stage"]), ensure_ascii=False))
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
