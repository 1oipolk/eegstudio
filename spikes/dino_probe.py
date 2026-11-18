"""Run the DINO-EEG adapter on an excerpt of a real record and compare with the reviewed labels (headless, GPU compute).

    envs/detect/.venv/Scripts/python.exe -I spikes/dino_probe.py P1 3 3000 4800 [window_s] [notch_hz]
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
from eegstudio.detectors.dino_eeg import DinoConfig, DinoEEG  # noqa: E402
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402

patient, index, t0, t1 = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
window = float(sys.argv[5]) if len(sys.argv) > 5 else 600.0
notch = float(sys.argv[6]) if len(sys.argv) > 6 else 50.0
base = Path(rf"D:/Projects/Motion/Epilepsy/d-example/NPZ/{patient}")
pkg = json.load(open(base / "raw_package.json", encoding="utf-8"))
labels = json.load(open(base / "labels.json", encoding="utf-8"))["review"]["events"]
rec = pkg["source"]["records"][index]
mine = [(e["onset"] - rec["start"], None if e["offset"] is None else e["offset"] - rec["start"])
        for e in labels if e.get("status") == "accept" and rec["start"] <= e["onset"] < rec["start"] + rec["duration"]]
print(f"{patient} record #{index}, excerpt {t0:.0f}-{t1:.0f} s, window {window:.0f} s, notch {notch} Hz; reviewed events (record-relative):",
      [(round(a), None if b is None else round(b)) for a, b in mine if t0 - 100 <= a <= t1])

t = time.time()
with RawNpz(base / pkg["records"][index]["npz"]) as r:
    names = [n for n in ["Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2", "F7", "F8", "T3", "T4", "T5", "T6", "Fz", "Cz", "Pz", "A1", "A2"]]
    chans = {n: r.read_uv(int(t0 * r.fs), int(t1 * r.fs), [n])[0] for n in names}
    fs = r.fs
print(f"read {len(chans)} channels in {time.time()-t:.1f}s")

det = DinoEEG(DinoConfig(window_s=window, stride_s=window / 2, notch_hz=notch)).load()
t = time.time()
events, boxes = det.detect(chans, fs)
import torch  # noqa: E402
torch.cuda.synchronize() if torch.cuda.is_available() else None
dt = time.time() - t
print(f"detect: {dt:.1f}s for {(t1-t0)/60:.0f} min ({dt/((t1-t0)/3600):.0f} s per recording-hour); peak GPU mem {torch.cuda.max_memory_allocated()/2**30:.1f} GiB")
print(f"per-channel boxes after NMS: {len(boxes)}; merged events: {len(events)}")
for e in events:
    print(f"  event {e.start+t0:8.1f} - {e.end+t0:8.1f} s  score {e.score:.2f}  cat {e.category}  channels {len(e.channels)}: {','.join(e.channels[:6])}")
for a, b in mine:
    if t0 <= a <= t1:
        hit = [e for e in events if e.start + t0 <= (b or a + 60) + 30 and e.end + t0 >= a - 30]
        print(f"  label {a:.0f}-{'?' if b is None else round(b)}: {'DETECTED' if hit else 'missed'}")
