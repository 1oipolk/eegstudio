"""P0 probe: run the released EventNet weights on one real 4 h record and compare with the reviewed labels.

Run in the detector env (read-only use of DetectionModels and d-example):
    envs/detect/.venv/Scripts/python.exe -I spikes/eventnet_probe.py P1 [record_index] [device]
Input contract (from SzCORE/epilepsy2bids code): 19 channels in ELECTRODES_10_20 order, common average over those 19,
256 Hz, raw uV, no filtering. 500 Hz -> 256 Hz by polyphase resampling (128/250).
"""
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/DetectionModels/RobustSeiz-main/Model/EventNet/eventnet/src")
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402

ORDER = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
patient = sys.argv[1] if len(sys.argv) > 1 else "P1"
base = Path(rf"D:/Projects/Motion/Epilepsy/d-example/NPZ/{patient}")
pkg = json.load(open(base / "raw_package.json", encoding="utf-8"))
labels = json.load(open(base / "labels.json", encoding="utf-8"))["review"]["events"]
records = pkg["source"]["records"]
events = [e for e in labels if e.get("status") == "accept"]


def record_of(t):
    return next(i for i, r in enumerate(records) if r["start"] <= t < r["start"] + r["duration"])


index = int(sys.argv[2]) if len(sys.argv) > 2 else record_of(events[0]["onset"])
device_name = sys.argv[3] if len(sys.argv) > 3 else "cuda"
rec = records[index]
path = base / pkg["records"][index]["npz"]
print(f"{patient} record #{index} ({rec['id'][:8]}), global start {rec['start']:.0f} s, {rec['duration']/3600:.2f} h")
mine = [(e["onset"] - rec["start"], None if e["offset"] is None else e["offset"] - rec["start"], e["description"])
        for e in events if rec["start"] <= e["onset"] < rec["start"] + rec["duration"]]
print("reviewed events inside this record (record-relative s):", [(round(a), None if b is None else round(b), d) for a, b, d in mine])

t = time.time()
with RawNpz(path) as r:
    fs = r.fs
    out = []
    for name in ORDER:  # channel by channel keeps peak memory low
        x = r.read_uv(0, r.samples, [name])[0].astype(np.float64)
        out.append(resample_poly(x, 128, 250).astype(np.float32) if fs == 500 else resample_poly(x, 256, int(fs)).astype(np.float32))
data = np.stack(out)
data -= data.mean(axis=0, keepdims=True)  # common average over exactly these 19 channels
print(f"loaded + resampled + CAR: {data.shape} in {time.time()-t:.1f}s, std per channel {data.std(axis=1).mean():.1f} uV")

import torch  # noqa: E402
from eventnet.utils import get_dataloader, load_model, predict  # noqa: E402

device = device_name if (device_name == "cpu" or torch.cuda.is_available()) else "cpu"
model = load_model().to(device)
duration = data.shape[1] / 256
t = time.time()
loader = get_dataloader(data=data, window_size_sec=120, fs=256)
mask = predict(model=model, dataloader=loader, device=device, window_size_sec=120, recording_duration=duration, fs=256, thresh=0.44)
print(f"EventNet on {device}: {time.time()-t:.1f}s for {duration/3600:.2f} h")
edges = np.diff(np.concatenate([[0], (mask > 0).astype(np.int8), [0]]))
starts, ends = np.flatnonzero(edges == 1) / 256, np.flatnonzero(edges == -1) / 256
found = [(round(a, 1), round(b, 1)) for a, b in zip(starts, ends)]
print(f"detected events: {len(found)} ->", found[:12])
for a, b, d in mine:
    hit = [f for f in found if f[0] <= (b if b is not None else a + 60) + 30 and f[1] >= a - 30]
    print(f"  label {a:.0f}-{'?' if b is None else round(b)} s ({d}): overlapping/near detections {hit}")
print("false alarms per 4 h on this record (detections not within +-60 s of a label):",
      sum(1 for f in found if not any(f[0] <= (b if b else a + 60) + 60 and f[1] >= a - 60 for a, b, _ in mine)))
