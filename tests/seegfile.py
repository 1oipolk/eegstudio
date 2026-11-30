"""A synthetic sEEG record folder (``eegstudio_seeg_v1``) written without any NK file: for tests of the processing, quality, session, viewer and export code."""
import json
from pathlib import Path

import numpy as np

from eegstudio.seeg.shafts import group_shafts, parse_contact

SHAFTS = {"A": 6, "B": 5, "H": 4}


def contact_names(shafts=None) -> list[str]:
    return [f"{s}'{i}" for s, n in (shafts or SHAFTS).items() for i in range(1, n + 1)]


def write_seeg_record(root: Path, rid: str = "R1", *, fs: float = 2000.0, seconds: float = 20.0, gain: float = 0.390625, signal_uv: np.ndarray | None = None, names=None,
                      shafts=None, start_local: str = "2026-01-01T10:00:00", aux=(), log=None, stim=None, seed: int = 1) -> Path:
    """``signal_uv`` (rows x samples, uV) is rounded to counts; default: a 10 Hz wave shared by a shaft's contacts plus noise (so neighbours correlate)."""
    names = list(names or contact_names(shafts))
    n = int(round(seconds * fs))
    rng = np.random.default_rng(seed)
    if signal_uv is None:
        t = np.arange(n) / fs
        sig = []
        for nm in names:
            sh, k = parse_contact(nm)
            ph = (ord(sh[0]) % 7) * 0.9
            sig.append(60 * np.sin(2 * np.pi * (8 + (ord(sh[0]) % 5)) * t + ph + 0.05 * k) + 30 * rng.standard_normal(n) + 200.0)
        signal_uv = np.array(sig)
    rows = names + list(aux)
    assert signal_uv.shape == (len(rows), n), (signal_uv.shape, len(rows), n)
    counts = np.clip(np.rint(signal_uv / gain), -32768, 32767).astype(np.int16)
    d = Path(root) / rid
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / "signal.npy", counts)
    channels = []
    for i, nm in enumerate(rows):
        p = parse_contact(nm) if i < len(names) else None
        channels.append(dict(uid=f"seeg:{i}", name=nm, original=nm, kind="seeg" if i < len(names) else "aux", source_index=i, uv_per_count=gain,
                             shaft=p[0] if p else "", contact=p[1] if p else None))
    meta = dict(schema=1, kind="eegstudio_seeg_v1", branch="seeg", gain_rule=2, gain_word=128, id=rid, fs=fs, samples=n, start_local=start_local, model="JE-120A/225A",
                patient_key="p1", record_type="seeg_only", channels=channels, shafts=[s.to_json() for s in group_shafts(names)], stim={},
                source=dict(name=f"{rid}.EEG", size=1, mtime_ns=1, layout="x", source_channels=len(rows)), decision={},
                extraction=dict(verified=True, signal_sha256=f"sha-{rid}-{seed}", skipped=[]))
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (d / "doctor_events.json").write_text(json.dumps(dict(log=log or [], cmt=None)), encoding="utf-8")
    (d / "stim.json").write_text(json.dumps(stim or []), encoding="utf-8")
    (d / "done.json").write_text('{"done": true}', encoding="utf-8")
    return d
