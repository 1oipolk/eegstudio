import sys, numpy as np
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/prep/src"); sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegprep.raw_npz import open_raw
from eegstudio.ingest.raw_npz import RawNpz
for p in ("P1/records/record_00001.npz", "P3/records/record_00001.npz", "P1/records/record_00017.npz"):
    path = rf"D:/Projects/Motion/Epilepsy/d-example/NPZ/{p}"
    with open_raw(path) as old, RawNpz(path) as new:
        names = new.names
        worst = 0.0
        for a, b in [(0, 3000), (123456, 125000), (new.samples // 2, new.samples // 2 + 77), (new.samples - 1000, new.samples)]:
            o = np.asarray(old.read(a, b, names), np.float64); n = new.read_uv(a, b, names).astype(np.float64)
            assert o.shape == n.shape, (o.shape, n.shape)
            worst = max(worst, float(np.abs(o - n).max()))
        print(p, "channels", len(names), "fs", new.fs, "hours %.2f" % (new.duration / 3600), "max |old-new| uV = %.2e" % worst)
