"""Step ⑦ of the sEEG branch: an audit of the final main band (Qt-free; marks only, the signal is not changed; off by default).

For every row of the stored result (a bipolar pair, or a contact after an average / Laplacian) and every second: the standard deviation and the largest step between samples.
A second in which a row is far above the other rows at that moment (robust z beyond ``audit.z_limit`` for either number) AND above its own usual level (robust z beyond
the same limit against its own seconds) is marked ``audit`` (suspect). Both conditions, so that a seizure (several rows louder at once, or a row louder than usual for a
while) does not fill the list. Seconds within ``pad_s`` of a stretch the earlier steps marked on the row's contacts (``known``: stimulation, the assessment's stretches,
the person's own marks) are not reported again: the audit lists what the earlier steps LEFT. Written to ``<result>/audit.json`` with the key of the result it was made for.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

AUDIT_VERSION = 1


def _z_rows(v: np.ndarray) -> np.ndarray:
    med = np.nanmedian(v, axis=0, keepdims=True)
    mad = 1.4826 * np.nanmedian(np.abs(v - med), axis=0, keepdims=True)
    return (v - med) / np.maximum(mad, 1e-6 + 0.05 * np.abs(med))


def _z_own(v: np.ndarray) -> np.ndarray:
    med = np.nanmedian(v, axis=1, keepdims=True)
    mad = 1.4826 * np.nanmedian(np.abs(v - med), axis=1, keepdims=True)
    return (v - med) / np.maximum(mad, 1e-6 + 0.05 * np.abs(med))


def row_contacts(rows: list[str], shafts=None, left_out=frozenset()) -> dict[str, list[str]]:
    """The contacts a row of the result is made of as far as its marks go: a pair's two contacts; a Laplacian row's contact and its two neighbours (``shafts`` given);
    else the row's own contact."""
    from .montage import laplacian_neighbours, split_pair
    lap = laplacian_neighbours(shafts, left_out) if shafts is not None else {}
    out = {}
    for r in rows:
        pair = split_pair(r)
        out[r] = list(pair) if pair else [r, *lap.get(r, ())]
    return out


def known_spans(marks: list[dict], rows_contacts: dict[str, list[str]]) -> dict[str, list[tuple[float, float]]]:
    """{row: [(start, end) s]} of the marks on the row's contacts."""
    by: dict[str, list] = {}
    for m in marks:
        by.setdefault(m.get("channel"), []).append((float(m["start"]), float(m["end"])))
    return {r: sorted(x for c in cs for x in by.get(c, ())) for r, cs in rows_contacts.items()}


def audit_result(result_dir: str | Path, z_limit: float, key: str = "", known: dict[str, list[tuple[float, float]]] | None = None, pad_s: float = 1.0,
                 stim: list[tuple[float, float]] = ()) -> dict:
    """Marks of the audit for the stored result in ``result_dir`` (written to ``audit.json``)."""
    d = Path(result_dir)
    info = json.loads((d / "result.json").read_text(encoding="utf-8"))
    fs = float(info["main"]["fs"])
    rows = info["rows"]
    main = np.load(d / "main.npy", mmap_mode="r")
    w = max(int(round(fs)), 1)
    nw = main.shape[1] // w
    std = np.empty((len(rows), nw), np.float32)
    jump = np.empty((len(rows), nw), np.float32)
    for k0 in range(0, nw, 600):  # (ten minutes of windows at a time: bounded memory)
        k1 = min(nw, k0 + 600)
        x = np.asarray(main[:, k0 * w:k1 * w], np.float64).reshape(len(rows), k1 - k0, w)
        std[:, k0:k1] = x.std(axis=2)
        jump[:, k0:k1] = np.abs(np.diff(x, axis=2)).max(axis=2)
    del main
    with np.errstate(all="ignore"):
        bad = np.zeros((len(rows), nw), bool)
        for v in (std, jump):
            bad |= (_z_rows(v) > z_limit) & (_z_own(v) > z_limit)
    found = int(bad.sum())
    for i, r in enumerate(rows):  # (what the earlier steps marked is not reported again)
        for t0, t1 in (known or {}).get(r, ()):
            bad[i, max(0, int((t0 - pad_s) * fs) // w):max(0, int(np.ceil((t1 + pad_s) * fs / w)))] = False
    marks = []
    for i, r in enumerate(rows):
        k = np.flatnonzero(bad[i])
        if not len(k):
            continue
        start = prev = int(k[0])
        for j in list(k[1:]) + [None]:  # (consecutive seconds: one mark)
            if j is not None and j == prev + 1:
                prev = j
                continue
            marks.append(dict(channel=r, start=start * w / fs, end=(prev + 1) * w / fs, status="suspect", reason="audit", source="audit"))
            if j is not None:
                start = prev = int(j)
    near = sum(m["end"] - m["start"] for m in marks if any(a - 2.0 <= m["start"] <= b + 2.0 for a, b in stim))  # (stimulation reaching contacts beyond ①'s reach)
    out = dict(version=AUDIT_VERSION, key=key, z_limit=z_limit, rows=len(rows), seconds=nw, marks=marks, found_s=found, known_s=found - int(bad.sum()), near_stim_s=round(near, 1), marked_s=round(sum(m["end"] - m["start"] for m in marks), 1))
    tmp = d / "audit.json.tmp"
    tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "audit.json")
    return out


def stored(result_dir: str | Path, key: str) -> dict | None:
    """The audit of this result when it was made for ``key`` (the result's key and the threshold)."""
    try:
        d = json.loads((Path(result_dir) / "audit.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if d.get("key") == key else None
