"""Measure which contacts a stimulation disturbs: per stimulation window, per contact, the saturation fraction and the standard deviation (high-passed 0.5 Hz, in the
window plus margin) against the same contact's standard deviation in the 20 s before the window. Read only; prints per record and distance class:
the stimulated pair, same shaft (by contact-number distance), other shafts.

    python -I spikes/seeg_stim_reach.py <records_seeg folder> <record id> [<record id> ...]
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scipy import signal  # noqa: E402

from eegstudio.seeg.record import SeegRecord  # noqa: E402
from eegstudio.seeg.shafts import parse_contact  # noqa: E402

MARGIN = (1.0, 5.0)


def main(folder: str, ids: list[str]) -> None:
    for rid in ids:
        rec = SeegRecord(Path(folder) / rid)
        fs = rec.fs
        sos = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
        names = rec.contacts
        gains = np.array([rec.gain(c) for c in names])
        pos = [parse_contact(c) for c in names]
        classes = {"pair": [], "same shaft 1-2": [], "same shaft 3+": [], "other shaft": []}
        rails = {k: [] for k in classes}
        n_ev = 0
        for ev in rec.stim_events[:40]:
            a, b = ev.get("start"), ev.get("end")
            if a is None or b is None or b - a > 30:
                continue
            lo, hi = max(a - MARGIN[0], 0), b + MARGIN[1]
            pre = max(lo - 20, 0)
            if lo - pre < 5:
                continue
            seg = rec.read_digital(int(pre * fs), int(hi * fs), names)
            x = signal.sosfilt(sos, seg.astype(np.float64) * gains[:, None], axis=1)
            k0 = int((lo - pre) * fs)
            base = x[:, int(2 * fs):k0].std(axis=1) + 1e-9
            during = x[:, k0:].std(axis=1)
            rail = (np.abs(seg[:, k0:].astype(np.int32)) >= 32600).mean(axis=1)
            ratio = during / base
            n_ev += 1
            stim = ev["contacts"]
            sp = [parse_contact(c) for c in stim if parse_contact(c)]
            for i, c in enumerate(names):
                if c in stim:
                    k = "pair"
                elif pos[i] and sp and pos[i][0] == sp[0][0]:
                    d = min(abs(pos[i][1] - s[1]) for s in sp)
                    k = "same shaft 1-2" if d <= 2 else "same shaft 3+"
                else:
                    k = "other shaft"
                classes[k].append(ratio[i])
                rails[k].append(rail[i])
        print(f"== {rid}: {n_ev} stimulations measured")
        for k, v in classes.items():
            if v:
                v = np.array(v)
                r = np.array(rails[k])
                print(f"  {k:16s} n={len(v):5d}  std ratio median {np.median(v):7.2f}  p90 {np.percentile(v, 90):8.2f}  >3x: {np.mean(v > 3) * 100:5.1f} %   rail>1 %: {np.mean(r > 0.01) * 100:5.1f} %")
        rec.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
