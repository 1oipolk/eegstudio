"""One record's preprocessing session (Qt-free): the parameter table being edited, validation, running the pipeline, the stored result and
the manual-check items with their confirmations. Everything lives in one work folder:

    config.json      the parameter table last saved (what the cards show)
    results/<run>/   processed.npy, fitted.json, report.json, quality.json, checks_items.json (+ qc_overrides.json from the viewer); one folder per run
    current.json     which run is the current result (written last, atomically). A viewer may still have the previous run's arrays
                     memory-mapped, and Windows cannot overwrite those, so a run never writes into an existing result folder.
    checks.json      confirmations (who confirmed which item for which result)

A result is *stale* when its stored parameter table differs from the cards' current one.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import numpy as np

from . import cards, checks
from .config import make_config
from .runner import Fitted, adc_limits, run_record, save_result

PREVIEW_AFTER_FLAG_S = 60.0  # a doctor onset flag is used as the start of a 60 s retention window (no end is known)


class Cancelled(Exception):
    pass


class PrepSession:
    def __init__(self, record, work_dir: str | Path, names: list[str] | None = None, flags: list[float] | None = None):
        self.record = record
        self.dir = Path(work_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        from ..ingest.channels import CORE_19
        self.names = list(names) if names else [n for n in CORE_19 if n in record.names]
        if not self.names:
            raise ValueError("the record has none of the 19 scalp channels")
        self.flags = list(flags or [])  # seconds of doctor onset candidates (only used to place windows for the ASR check)
        saved = self.dir / "config.json"
        if saved.exists():
            self.cfg = json.loads(saved.read_text(encoding="utf-8"))
            self.cfg["processing"]["channels"] = list(self.names)
        else:
            self.cfg = make_config(self.names)
        self.conf = checks.Confirmations(self.dir / "checks.json")

    # ------------------------------------------------------------------ parameters
    @property
    def fs(self) -> float:
        return float(self.record.fs)

    def save_config(self) -> None:
        (self.dir / "config.json").write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1), encoding="utf-8")

    def set_value(self, key: str, value) -> str:
        """Returns "" or the reason the value was refused (the table is unchanged in that case)."""
        trial = cards.copy_config(self.cfg)
        try:
            cards.set_value(trial, key, value)
        except (ValueError, KeyError) as e:
            return str(e)
        self.cfg = trial
        self.save_config()
        return ""

    def set_switch(self, card: str, on: bool) -> None:
        cards.set_switch(self.cfg, card, on)
        self.save_config()

    def set_order(self, label: str) -> None:
        cards.set_order(self.cfg, label)
        self.save_config()

    def reset(self) -> None:
        self.cfg = make_config(self.names)
        self.save_config()

    def issues(self) -> list[cards.Issue]:
        return cards.validate(self.cfg, self.fs, self.record.samples, len(self.names))

    # ------------------------------------------------------------------ result
    @property
    def result_dir(self) -> Path:
        cur = self.dir / "current.json"
        try:
            name = json.loads(cur.read_text(encoding="utf-8"))["result"] if cur.exists() else ""
        except (OSError, ValueError, KeyError):
            name = ""
        return self.dir / "results" / (name or "none")

    def has_result(self) -> bool:
        d = self.result_dir
        return (d / "fitted.json").exists() and (d / "processed.npy").exists()

    def stored_fitted(self) -> Fitted | None:
        if not self.has_result():
            return None
        try:
            return Fitted.from_json(json.loads((self.result_dir / "fitted.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError):
            return None

    def state(self) -> str:
        """none | fresh | stale"""
        f = self.stored_fitted()
        if f is None:
            return "none"
        return "fresh" if not cards.changed_keys(f.config, self.cfg) and f.config["processing"]["channels"] == self.names else "stale"

    def run(self, progress=None, cancelled=None) -> dict:
        """Run the pipeline with the current table and store the result; returns a short summary. Raises ValueError for an invalid table."""
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        rec, names = self.record, self.names
        gains = [next((c.get("uv_per_count") for c in getattr(rec, "channels", []) if isinstance(c, dict) and c.get("name") == n), None) for n in names]
        limits = adc_limits(gains) if all(gains) else None

        def tick(f):
            if cancelled and cancelled():
                raise Cancelled()
            if progress:
                progress(0.9 * f, "处理中")

        t = time.time()
        read = lambda a, b: rec.read_uv(a, b, names).astype(np.float64)
        res = run_record(read, rec.samples, int(rec.fs), names, self.cfg, limits=limits, progress=tick)
        if cancelled and cancelled():
            raise Cancelled()
        run_id = time.strftime("%Y%m%d_%H%M%S")
        target = self.dir / "results" / run_id
        n = 1
        while target.exists():  # two runs inside one second
            n += 1
            target = self.dir / "results" / f"{run_id}_{n}"
        save_result(res, target)
        if progress:
            progress(0.93, "计算检查项")
        self.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), read, target)
        self.save_config()
        tmp = self.dir / "current.json.tmp"
        tmp.write_text(json.dumps({"result": target.name}), encoding="utf-8")
        os.replace(tmp, self.dir / "current.json")  # the new result becomes current only when everything is on disk
        self._prune(keep=target.name)
        if progress:
            progress(1.0, "完成")
        return dict(seconds=time.time() - t, causal=res.report["causal"], masks=len(res.fitted.masks))

    def _prune(self, keep: str) -> None:
        """Remove older result folders (best effort: one that a viewer still has mapped stays until the next run)."""
        base = self.dir / "results"
        for d in base.iterdir() if base.exists() else []:
            if d.is_dir() and d.name != keep:
                shutil.rmtree(d, ignore_errors=True)

    def compute_items(self, fitted: Fitted, report: dict, quality: dict, read=None, folder: Path | None = None) -> list[checks.Item]:
        duration = self.record.samples / self.fs
        ratios = None
        windows = [(t, min(t + PREVIEW_AFTER_FLAG_S, duration)) for t in self.flags if t + 10 < duration]
        if fitted.config["repair"]["asr"] and windows and read is not None:
            controls = checks.pick_controls(duration, windows, fitted.masks, n=4, length=PREVIEW_AFTER_FLAG_S)
            ratios = checks.asr_retention(read, self.record.samples, fitted, windows[:5], controls)
        items = checks.compute_items(fitted, report, quality, duration, asr_ratios=ratios, label_count=len(windows))
        (folder or self.result_dir).joinpath("checks_items.json").write_text(json.dumps([i.__dict__ for i in items], ensure_ascii=False, indent=1), encoding="utf-8")
        return items

    def items(self) -> list[dict]:
        """Items of the stored result with their confirmation state ([] without a result)."""
        p = self.result_dir / "checks_items.json"
        f = self.stored_fitted()
        if f is None or not p.exists():
            return []
        try:
            items = [checks.Item(**d) for d in json.loads(p.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []
        return checks.items_as_dicts(items, self.conf, checks.result_id(f))

    def confirm(self, item_id: str, by: str, note: str = "") -> None:
        f = self.stored_fitted()
        if f is None:
            raise ValueError("还没有处理结果")
        if item_id not in {i["id"] for i in self.items()}:
            raise KeyError(item_id)
        self.conf.confirm(item_id, by, checks.result_id(f), note)

    def pending(self) -> int:
        return sum(1 for i in self.items() if i["needs"])
