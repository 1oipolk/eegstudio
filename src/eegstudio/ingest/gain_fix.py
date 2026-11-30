"""Correct the ``uv_per_count`` of records that were extracted with the old gain rule (rule 1: "sensitivity code 0x0510 -> 100/1024 for everything").

The stored int16 counts are right; only ``meta.json`` (and ``seeg_registry.json``) carry a wrong gain for the 198-contact sEEG files (the converter gives
0.390625 uV/count there, the old rule gave 0.09765625; see ``PLAN_SEEG.md`` section 0). The fix reads the gain word from the *source* header, so it
needs the folder that holds the source ``.EEG`` files (records never store source folders: they can be named after a patient).

* A record whose ``meta.json`` has ``gain_rule >= 2`` is left alone.
* The source file is found by name (and size, when the record stored it); sample count, rate and channel count must agree with the record.
* ``meta.json`` is rewritten atomically; the old gains are kept in ``gain_fix``. Results computed from the old gains are stale: the first-round quality
  key contains the gains (see ``PipelineSession.qc_key``) and ``QC_VERSION`` was raised, so stored quality fits, ASR states and stages are recomputed.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .nk import GAIN_RULE_VERSION, read_header


def _index_sources(root: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.casefold() == ".eeg":
            out.setdefault(p.name.casefold(), []).append(p)
    return out


def fix_gain(records_dir: str | Path, source_root: str | Path, *, dry_run: bool = False) -> dict[str, str]:
    """Returns ``{record id: what happened}``. Never writes anything when ``dry_run``."""
    records_dir, source_root = Path(records_dir), Path(source_root)
    index = _index_sources(source_root)
    results: dict[str, str] = {}
    for folder in sorted(p for p in records_dir.iterdir() if p.is_dir() and (p / "done.json").exists() and (p / "meta.json").exists()):
        meta_path = folder / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        rid = meta.get("id", folder.name)
        if meta.get("gain_rule", 1) >= GAIN_RULE_VERSION:
            results[rid] = "skipped: already on the current gain rule"
            continue
        src = meta.get("source", {})
        found = [p for p in index.get(str(src.get("name", "")).casefold(), []) if not src.get("size") or p.stat().st_size == src["size"]]
        if len(found) != 1:
            results[rid] = f"skipped: source file {'not found' if not found else 'is ambiguous'} below the given folder"
            continue
        try:
            header = read_header(found[0])
        except Exception as e:  # noqa: BLE001 - one unreadable file must not stop a batch
            results[rid] = f"skipped: source header unreadable ({type(e).__name__})"
            continue
        if (header.fs, header.n_samples, header.n_channels) != (meta["fs"], meta["samples"], src.get("source_channels", header.n_channels)):
            results[rid] = "skipped: the source file differs from the record (rate, length or channel count)"
            continue
        old, new = [], []
        for c in meta["channels"]:
            g = header.uv_per_count(c["source_index"])
            old.append(c.get("uv_per_count"))
            new.append(g)
            c["uv_per_count"] = g
        meta["gain_rule"], meta["gain_word"] = GAIN_RULE_VERSION, header.gain_word
        changed = [(o, n) for o, n in zip(old, new) if o != n]
        meta["gain_fix"] = dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), channels_changed=len(changed),
                                old=sorted({o for o in old if o is not None}), new=sorted({n for n in new if n is not None}), no_gain_now=sum(n is None for n in new))
        reg_path = folder / "seeg_registry.json"
        reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else None
        if reg:
            for c in reg.get("contacts", []):
                c["uv_per_count"] = header.uv_per_count(c["source_index"])
        results[rid] = (f"fixed: {sorted({o for o in old if o is not None})} -> {sorted({n for n in new if n is not None})} uV/count "
                        f"({len(changed)} of {len(new)} channels changed)") if changed else "unchanged: the gain was already right"
        if dry_run:
            continue
        tmp = meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, meta_path)
        if reg:
            tmp = reg_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, reg_path)
    return results
