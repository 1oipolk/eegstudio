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

import copy
import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import cards, checks, params
from .config import complete, make_config
from ..viewer_core import quality_view as qv
from ..viewer_core.envelope import StreamingEnvelope
from ..viewer_core.source import save_stage
from .masks import QC_VERSION
from .montage import pairing_of, stage_names
from .runner import DEFAULT_ORDER, TAP_KEYS, Fitted, QcFit, adc_limits, fit_asr, fit_qc, run_record, run_to_step, save_result

STAGE_BLOCK_IN, STAGE_BLOCK_OUT = 128, 64  # samples per block of the first level of a stored stage (input rate / output rate)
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
            self.cfg = complete(json.loads(saved.read_text(encoding="utf-8")))  # (a table saved by an older version lacks the newer switches)
            self.cfg["processing"]["channels"] = list(self.names)
        else:
            self.cfg = make_config(self.names)
        self.conf = checks.Confirmations(self.dir / "checks.json")
        self._json_cache: dict = {}
        self._fit_cache = None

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

    def set_part(self, key: str, on: bool) -> None:
        cards.set_part(self.cfg, key, on)
        self.save_config()

    def set_order(self, label: str) -> None:
        cards.set_order(self.cfg, label)
        self.save_config()

    def reset(self) -> None:
        self.cfg = make_config(self.names)
        self.save_config()

    def export_params(self, path, by: str = "") -> None:
        params.export_params(self.cfg, path, by)

    def trial_from_file(self, path) -> tuple[dict, list[str], str]:
        """(the table the file would give this record, keys ignored, "" or why it cannot be used here)"""
        loaded = params.read_params(path)
        trial, ignored = params.merged(self.cfg, loaded)
        trial["processing"]["channels"] = list(self.names)
        errors = [i.text for i in cards.validate(trial, self.fs, self.record.samples, len(self.names), self.names) if i.level == "error"]
        return trial, ignored, ("；".join(dict.fromkeys(errors)) if errors else "")

    def import_params(self, path) -> dict:
        """Take the parameter table from a file. Nothing changes when the file is not usable (``error`` says why)."""
        try:
            trial, ignored, error = self.trial_from_file(path)
        except ValueError as e:
            return dict(error=str(e), changed=[], ignored=[])
        if error:
            return dict(error="这个文件的参数在这条记录上不能用：" + error, changed=[], ignored=ignored)
        changed = cards.changed_keys(self.cfg, trial)
        self.cfg = trial
        self.save_config()
        return dict(error="", changed=changed, ignored=ignored)

    def issues(self) -> list[cards.Issue]:
        return cards.validate(self.cfg, self.fs, self.record.samples, len(self.names), self.names)

    def channel_names(self) -> list[str]:
        """The electrodes of the record (what a "channels" parameter offers)."""
        return list(self.names)

    def final_rows(self) -> list[str]:
        """The rows the final signal of the current table will have: the electrodes, or the pairs of a bipolar table."""
        from .montage import output_names
        try:
            return output_names(self.cfg, self.names)
        except ValueError:  # (a custom list that does not parse: the card says so)
            return list(self.names)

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
        path = self.result_dir / "fitted.json"
        try:
            st = path.stat()
            stamp = (str(path), st.st_mtime_ns, st.st_size)
            if self._fit_cache is not None and self._fit_cache[0] == stamp:  # the page asks for the state after every edit: parse the file once per version
                return self._fit_cache[1]
            fitted = Fitted.from_json(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError):
            return None
        self._fit_cache = (stamp, fitted)
        return fitted

    def state(self) -> str:
        """none | fresh | stale"""
        f = self.stored_fitted()
        if f is None:
            return "none"
        same = not cards.changed_keys(f.config, self.cfg) and f.config["processing"]["channels"] == self.names and f.qc_version == QC_VERSION  # (masks of other rules are not fresh)
        same = same and f.rows == self.final_rows()  # (a result made before 2026-12-09 left the dropped electrodes out: it has other rows than the table makes now)
        try:
            used = (self.result_dir / "overrides_sig.txt").read_text(encoding="utf-8")
        except OSError:
            used = ""
        return "fresh" if same and used == self.overrides_sig() else "stale"

    # ------------------------------------------------------------------ the person's decisions on bad stretches (they change what the pipeline does)
    @property
    def overrides_path(self) -> Path:
        return self.dir / "qc_overrides.json"

    def overrides(self) -> list:
        """Dismissed false alarms and stretches marked bad by hand, in the order decided (an old result folder's file is read when there is none here)."""
        p = self.overrides_path
        if not p.exists():
            legacy = self.result_dir / "qc_overrides.json"
            p = legacy if legacy.exists() else p
        try:
            return qv.load_overrides(p)
        except (OSError, ValueError, TypeError):
            return []

    def save_overrides(self, overrides: list) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        qv.save_overrides(self.overrides_path, overrides)

    def overrides_sig(self) -> str:
        ov = self.overrides()
        return "" if not ov else hashlib.sha1(json.dumps([(o.action, o.channel, round(o.start, 3), round(o.end, 3), o.status) for o in ov]).encode()).hexdigest()[:12]

    def effective_qc(self, qc: QcFit | None = None) -> QcFit | None:
        """The stored quality check with the person's decisions applied: what the preview and the run actually use."""
        qc = qc or self.stored_qc()
        ov = self.overrides()
        if qc is None or not ov:
            return qc
        return QcFit(qv.apply_overrides(qc.masks, ov), qv.apply_overrides(qc.calibration, ov), qc.flags, qc.clip)

    def info(self) -> str:
        r = self.record
        return f"{len(self.names)} 通道 · {r.fs:g} Hz · {r.samples / r.fs / 3600:.2f} h"

    def stage_counts(self, card: str) -> dict:
        return dict(ran=int(self.stage_state(card) == "ran"), total=1)

    def counts(self) -> dict:
        st = self.state()
        return dict(total=1, fresh=int(st == "fresh"), none=int(st == "none"), stale=int(st == "stale"))

    def run(self, progress=None, cancelled=None) -> dict:
        """Run the pipeline with the current table and store the result; returns a short summary. Raises ValueError for an invalid table."""
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        rec, names = self.record, self.names
        limits = self._limits()
        raw_qc = self.stored_qc()  # the quality check the person has looked at (if any) is the one the run uses

        def tick(f):
            if cancelled and cancelled():
                raise Cancelled()
            if progress:
                progress(0.9 * f, "处理中")

        t = time.time()
        read = lambda a, b: rec.read_uv(a, b, names).astype(np.float64)
        if raw_qc is None:
            raw_qc = fit_qc(read, rec.samples, int(rec.fs), names, self.cfg, limits, progress=lambda f: tick(0.4 * f))
            self._store_qc(raw_qc)
        envs = self._stage_sinks(None)
        res = run_record(read, rec.samples, int(rec.fs), names, self.cfg, limits=limits, qc=self.effective_qc(raw_qc), sinks={k: e.feed for k, e in envs.items()}, progress=tick)
        if cancelled and cancelled():
            raise Cancelled()
        run_id = time.strftime("%Y%m%d_%H%M%S")
        target = self.dir / "results" / run_id
        n = 1
        while target.exists():  # two runs inside one second
            n += 1
            target = self.dir / "results" / f"{run_id}_{n}"
        save_result(res, target)
        (target / "stages").mkdir(exist_ok=True)
        for key, env in envs.items():  # the whole-record view of every stage comes with the result
            save_stage(target / "stages" / f"{key}.npz", env, env.samples)
        (target / "overrides_sig.txt").write_text(self.overrides_sig(), encoding="utf-8")
        if progress:
            progress(0.93, "计算检查项")
        self.compute_items(res.fitted, res.report, dict(masks=res.quality_masks, flags=res.quality_flags), read, target)
        self.save_config()
        tmp = self.dir / "current.json.tmp"
        tmp.write_text(json.dumps({"result": target.name}), encoding="utf-8")
        os.replace(tmp, self.dir / "current.json")  # the new result becomes current only when everything is on disk
        self._prune(keep=target.name)
        self._mark_stage("residual")  # the last step has run
        if progress:
            progress(1.0, "完成")
        return dict(seconds=time.time() - t, causal=res.report["causal"], masks=len(res.fitted.masks))

    # ------------------------------------------------------------------ running one step (all of the record, up to that step) and keeping its stage
    def exec_cards(self) -> list[str]:
        """The steps that run, in the order they run (the ones left out are not in it)."""
        order = list(self.cfg["processing"].get("order", DEFAULT_ORDER))
        out = [c for c in order if cards.is_enabled(self.cfg, c)]
        return out + (["lp_decimate"] if cards.is_enabled(self.cfg, "lp_decimate") else [])

    @staticmethod
    def stage_key(card: str) -> str:
        return TAP_KEYS.get(card, "S6")

    def _stage_sinks(self, upto_card: str | None) -> dict:
        """One streaming envelope per stage that runs (up to ``upto_card``; None: all of them)."""
        out = {}
        for c in self.exec_cards():
            k = self.stage_key(c)
            out[k] = StreamingEnvelope(len(stage_names(self.cfg, self.names, k)), STAGE_BLOCK_OUT if k == "S6" else STAGE_BLOCK_IN)  # (the electrodes that go on; pairs in a bipolar run)
            if c == upto_card:
                break
        return out

    def stage_sig(self, card: str) -> str:
        """What a step's stored stage depends on: the parameters of the step and of everything run before it, the quality masks, the person's decisions."""
        order = list(self.cfg["processing"].get("order", DEFAULT_ORDER))
        idx = list(cards.CARD_BY_NAME).index
        farthest = card if card not in order else max(order[:order.index(card) + 1], key=idx)  # (the low-pass step follows all the others: its own parameters cover them)
        return hashlib.sha1((cards.signature(self.cfg, farthest) + self.qc_key() + self.overrides_sig()).encode()).hexdigest()[:16]

    def stage_state(self, card: str) -> str:
        """ran (a stored stage for exactly these parameters) | stale (there is one, for other parameters) | none"""
        e = (self._read_json("stages.json") or {}).get(card)
        if not e:
            return "none"
        ok = e.get("sig") == self.stage_sig(card) and (not e.get("file") or (self.work_dir / e["file"]).exists())
        return "ran" if ok else "stale"

    def stage_files(self) -> dict[str, Path]:
        """{snapshot key: file} of the stages that are stored and current (what the viewer draws whole)."""
        out = {}
        for c, e in (self._read_json("stages.json") or {}).items():
            if e.get("file") and self.stage_state(c) == "ran":
                out[self.stage_key(c)] = self.work_dir / e["file"]
        return out

    def _mark_stage(self, card: str, file: str = "") -> None:
        data = dict(self._read_json("stages.json") or {})
        data[card] = dict(sig=self.stage_sig(card), file=file)
        self._write_json("stages.json", data)

    def run_step(self, card: str, progress=None, cancelled=None) -> dict:
        """Run the whole record up to this step and keep the envelope of every stage on the way (the viewer then draws these stages over the whole record, at any
        zoom). The first step is the quality check; the last one is the whole run."""
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        if card not in cards.CARD_BY_NAME:
            raise KeyError(card)
        t = time.time()
        tick = lambda f, label: progress(f, label) if progress else None  # noqa: E731
        if card == "residual":
            info = self.run(progress=progress, cancelled=cancelled)
            self._mark_stage(card)
            return dict(info, seconds=time.time() - t)
        if card == "qc_mask":
            self.ensure_working(progress=progress, cancelled=cancelled)
            self._mark_stage(card)
            return dict(seconds=time.time() - t)
        if not cards.is_enabled(self.cfg, card):  # left out: there is nothing to run
            self._mark_stage(card)
            return dict(seconds=0.0, skipped=True)
        self.ensure_working(progress=(lambda f, label: tick(0.3 * f, label)) if progress else None, cancelled=cancelled)
        qc = self.effective_qc()
        read = self._reader()
        envs = self._stage_sinks(card)
        (self.work_dir / "stages").mkdir(parents=True, exist_ok=True)
        try:
            run_to_step(read, self.record.samples, self.fs, self.names, copy.deepcopy(self.cfg), qc, self.stage_key(card), {k: e.feed for k, e in envs.items()},
                        progress=lambda f: tick(0.3 + 0.7 * f, "处理中"), cancelled=cancelled)
        except InterruptedError:
            raise Cancelled()
        for c in self.exec_cards():
            k = self.stage_key(c)
            if k in envs:
                save_stage(self.work_dir / "stages" / f"{k}.npz", envs[k], envs[k].samples)
                self._mark_stage(c, f"stages/{k}.npz")
            if c == card:
                break
        tick(1.0, "完成")
        return dict(seconds=time.time() - t)

    # ------------------------------------------------------------------ workbench: step by step with a visible comparison
    @property
    def work_dir(self) -> Path:
        return self.dir / "work"

    def _limits(self):
        gains = [next((c.get("uv_per_count") for c in getattr(self.record, "channels", []) if isinstance(c, dict) and c.get("name") == n), None) for n in self.names]
        return adc_limits(gains) if all(gains) else None

    def _reader(self):
        rec, names = self.record, self.names
        return lambda a, b: rec.read_uv(a, b, names).astype(np.float64)

    def qc_key(self, cfg: dict | None = None) -> str:
        """What the first quality round depends on: the quality parameters, the channels and the record."""
        cfg = cfg or self.cfg
        gains = [next((c.get("uv_per_count") for c in getattr(self.record, "channels", []) if isinstance(c, dict) and c.get("name") == n), None) for n in self.names]
        blob = json.dumps([cfg["quality"], self.names, self.record.samples, self.fs, QC_VERSION, gains], sort_keys=True)  # (the gains are part of the data's identity: every uV value depends on them)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    def asr_key(self, cfg: dict | None = None) -> str:
        cfg = cfg or self.cfg
        c = copy.deepcopy(cfg)
        c["processing"].pop("residual_enabled", None)  # the residual check comes after ASR
        c["processing"].pop("residual_apply", None)
        return hashlib.sha1((json.dumps(c, sort_keys=True) + self.qc_key(cfg) + self.overrides_sig()).encode()).hexdigest()[:16]

    def _read_json(self, name: str):
        """Stored working state (parsed once per version of the file: the page asks for the status after every edit)."""
        path = self.work_dir / name
        try:
            st = path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            hit = self._json_cache.get(name)
            if hit is not None and hit[0] == stamp:
                return hit[1]
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        self._json_cache[name] = (stamp, obj)
        return obj

    def _write_json(self, name: str, obj) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.work_dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.work_dir / name)

    def stored_qc(self) -> QcFit | None:
        d = self._read_json("qc.json")
        if not d or d.get("key") != self.qc_key():
            return None
        return QcFit(d["masks"], d["calibration"], d.get("flags", []), d.get("clip"))

    def _store_qc(self, qc: QcFit) -> None:
        self._write_json("qc.json", dict(key=self.qc_key(), masks=qc.masks, calibration=qc.calibration, flags=qc.flags, clip=qc.clip))

    def _asr_on(self, cfg: dict | None = None) -> bool:
        cfg = cfg or self.cfg
        return bool(cfg["repair"]["asr"])

    def stored_asr(self) -> tuple[bool, dict | None]:
        """(is there a calibration for this exact configuration, the calibration - None when the record had too little clean data)"""
        d = self._read_json("asr.json")
        if not d or d.get("key") != self.asr_key():
            return False, None
        return True, d["state"]

    def work_status(self) -> dict:
        """qc: ok | none (never run, or the quality parameters changed since); asr: off | ok | none | insufficient; ready: a preview can be shown"""
        have, state = self.stored_asr()
        st = dict(qc="ok" if self.stored_qc() is not None else "none",
                  asr="off" if not self._asr_on() else ("none" if not have else "ok" if state is not None else "insufficient"))
        st["ready"] = st["qc"] == "ok" and st["asr"] in ("off", "ok", "insufficient")
        return st

    def work_ready(self) -> bool:
        return self.work_status()["ready"]

    def working_fitted(self) -> Fitted | None:
        """The fitted state for the parameters as they stand now (quality masks, ASR calibration), or None while a part is missing."""
        if not self.work_ready():
            return None
        qc = self.effective_qc()
        _, state = self.stored_asr()
        return Fitted(list(self.names), self.fs, copy.deepcopy(self.cfg), qc.masks, qc.calibration, state if self._asr_on() else None,
                      QC_VERSION, None, qc.flags)

    def ensure_working(self, progress=None, cancelled=None, allow_qc: bool = True) -> bool:
        """Make the working state current: run the quality check when it is missing or outdated (``allow_qc``), calibrate ASR when it is on.
        Returns whether the working state is ready afterwards."""
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        cfg = copy.deepcopy(self.cfg)  # parameters may be edited while this runs: work on a snapshot
        qc_key, asr_key = self.qc_key(cfg), self.asr_key(cfg)
        tick = lambda f, label: progress(f, label) if progress else None
        qc = self.stored_qc()
        if qc is None:
            if not allow_qc:
                return False
            read = self._reader()

            def cb(f):
                if cancelled and cancelled():
                    raise Cancelled()
                tick(0.85 * f, "质量检测")

            qc = fit_qc(read, self.record.samples, self.fs, self.names, cfg, self._limits(), progress=cb)
            self._write_json("qc.json", dict(key=qc_key, masks=qc.masks, calibration=qc.calibration, flags=qc.flags, clip=qc.clip))
        if self._asr_on(cfg) and not self.stored_asr()[0]:
            tick(0.88, "校准去伪迹（ASR）")
            try:
                state = fit_asr(self._reader(), self.record.samples, self.fs, self.names, cfg, self.effective_qc(qc), cancelled=cancelled)
            except InterruptedError:
                raise Cancelled()
            self._write_json("asr.json", dict(key=asr_key, state=state))
        tick(1.0, "完成")
        return self.work_ready()

    # step confirmations: "I looked at this step's effect with these parameters" (the steps before it are part of what was looked at)
    def step_rows(self) -> list[dict]:
        return self._read_json("steps.json") or []

    def step_confirmation(self, card: str) -> dict | None:
        sig = cards.signature(self.cfg, card)
        mine = [r for r in self.step_rows() if r["step"] == card and r["sig"] == sig]
        return mine[-1] if mine else None

    def confirm_step(self, card: str, by: str, note: str = "") -> dict:
        if not by.strip():
            raise ValueError("确认这一步需要操作者姓名")
        if card not in cards.CARD_BY_NAME:
            raise KeyError(card)
        if cards.is_enabled(self.cfg, card) and not self.work_ready():
            raise ValueError("先预览这一步（质量检测、去伪迹校准需要先运行），再确认")
        row = dict(step=card, by=by.strip(), at=datetime.now(timezone.utc).isoformat(timespec="seconds"), sig=cards.signature(self.cfg, card),
                   enabled=cards.is_enabled(self.cfg, card), note=note)
        self._write_json("steps.json", self.step_rows() + [row])
        return row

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
