"""Preprocessing of many records as one (Qt-free): the records of a work folder, in time order, share ONE parameter table, are quality-checked and
calibrated together, previewed together as one timeline, and processed together. It stands in for a ``PrepSession`` wherever the preprocessing page asks
one thing about "the data": every edit goes to every record's own work folder (each record keeps its own config.json, results and checks, so a single
record can still be opened on its own), and every answer is the combination of the records' answers.

    state     none (nothing processed) | fresh (all records processed with these parameters) | stale (some are not, or the parameters changed)
    items     the manual checks of all records merged by check: "3 of 23 records need a look", the detail names them; one confirmation covers all of them
    work      quality check and ASR calibration of every record (in worker processes; stored per record, like a single record's)
    steps     confirmations of a step are the group's: they hold for this parameter table AND this set of records
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from . import cards
from .session import Cancelled, PrepSession

PROCESSABLE = ("eeg_only", "seeg_with_scalp")


def default_jobs() -> int:
    return max(1, min(6, (os.cpu_count() or 2) - 2))


def _work_job(job: dict) -> dict:
    """Quality check + ASR calibration of one record (top level: it runs in a worker process). Never raises."""
    from ..project import Project
    t = time.time()
    try:
        proj = Project(job["records_dir"], job["work_root"], only=job.get("only"), fixed_work=job.get("fixed_work"))
        s = proj.open_session(job["id"])
        ready = s.ensure_working(allow_qc=job.get("allow_qc", True))
        return dict(id=job["id"], ready=ready, seconds=round(time.time() - t, 1))
    except Exception as e:
        return dict(id=job["id"], error=f"{type(e).__name__}: {e}")


def _step_job(job: dict) -> dict:
    """One step run of one record (top level: a worker process). Never raises."""
    from ..project import Project
    t = time.time()
    try:
        proj = Project(job["records_dir"], job["work_root"], only=job.get("only"), fixed_work=job.get("fixed_work"))
        info = proj.open_session(job["id"]).run_step(job["card"])
        return dict(id=job["id"], seconds=round(time.time() - t, 1), masks=info.get("masks", 0))
    except Exception as e:
        return dict(id=job["id"], error=f"{type(e).__name__}: {e}")


class GroupSession:
    def __init__(self, project, ids: list[str] | None = None, jobs: int | None = None):
        self.project = project
        self.jobs = jobs or default_jobs()
        entries = [e for e in project.entries() if e.record_type in PROCESSABLE and (ids is None or e.id in ids)]
        self.entries = sorted(entries, key=lambda e: (e.start_local == "", e.start_local, e.id))
        self.sessions: list[PrepSession] = [project.open_session(e.id) for e in self.entries]
        self.ids = [e.id for e in self.entries]
        self.dir = project.work_root / "group"
        self._harmonise()

    # ------------------------------------------------------------------ the shared table
    def _harmonise(self) -> None:
        """One parameter table for all records: the first record that already has its own saved table gives it, the others adopt it."""
        if len(self.sessions) < 2:
            return
        lead = next((s for s in self.sessions if (s.dir / "config.json").exists()), self.sessions[0])
        for s in self.sessions:
            if s is lead:
                continue
            if cards.changed_keys(lead.cfg, s.cfg):
                s.cfg = cards.copy_config(lead.cfg)
                s.cfg["processing"]["channels"] = list(s.names)
                s.save_config()

    @property
    def cfg(self) -> dict:
        return self.sessions[0].cfg

    def __len__(self) -> int:
        return len(self.sessions)

    def channel_names(self) -> list[str]:
        """The electrodes of the records (the first record's order, then those only others have)."""
        out: list[str] = []
        for s in self.sessions:
            out += [n for n in s.names if n not in out]
        return out

    def _each(self, fn) -> None:
        for s in self.sessions:
            fn(s)

    def set_value(self, key: str, value) -> str:
        """"" or the reason the value was refused by any record (then nothing changes anywhere)."""
        for s in self.sessions:
            trial = cards.copy_config(s.cfg)
            try:
                cards.set_value(trial, key, value)
            except (ValueError, KeyError) as e:
                return str(e)
        for s in self.sessions:
            s.set_value(key, value)
        return ""

    def set_switch(self, card: str, on: bool) -> None:
        self._each(lambda s: s.set_switch(card, on))

    def set_part(self, key: str, on: bool) -> None:
        self._each(lambda s: s.set_part(key, on))

    def set_order(self, label: str) -> None:
        self._each(lambda s: s.set_order(label))

    def reset(self) -> None:
        self._each(lambda s: s.reset())

    def export_params(self, path, by: str = "") -> None:
        self.sessions[0].export_params(path, by)

    def import_params(self, path) -> dict:
        """The same table for every record, or (one of them cannot use it) for none."""
        trials = []
        for s in self.sessions:
            try:
                trial, ignored, error = s.trial_from_file(path)
            except ValueError as e:
                return dict(error=str(e), changed=[], ignored=[])
            if error:
                return dict(error=f"这个文件的参数在记录 {s.record.meta.get('id', '')} 上不能用：{error}", changed=[], ignored=ignored)
            trials.append(trial)
        changed = cards.changed_keys(self.sessions[0].cfg, trials[0])
        for s, trial in zip(self.sessions, trials):
            s.cfg = trial
            s.save_config()
        return dict(error="", changed=changed, ignored=ignored)

    def final_rows(self) -> list[str]:
        """The rows of the final signal of the shared table (of the first record)."""
        return self.sessions[0].final_rows() if self.sessions else []

    def issues(self) -> list[cards.Issue]:
        seen, out = set(), []
        for s in self.sessions:
            for i in s.issues():
                if (i.level, i.card, i.text) not in seen:
                    seen.add((i.level, i.card, i.text))
                    out.append(i)
        return out

    # ------------------------------------------------------------------ description
    def info(self) -> str:
        hours = sum(e.hours for e in self.entries)
        rates = sorted({f"{e.fs:g}" for e in self.entries}, key=float)
        first = next((e.start_local for e in self.entries if e.start_local), "")
        last = next((e.start_local for e in reversed(self.entries) if e.start_local), "")
        span = f" · {first[:16].replace('T', ' ')} → {last[:16].replace('T', ' ')}" if first else ""
        return f"{len(self.sessions)} 个记录 · {hours:.1f} 小时 · {len(self.sessions[0].names)} 通道 · {' / '.join(rates)} Hz{span}"

    def counts(self) -> dict:
        states = [s.state() for s in self.sessions]
        return dict(total=len(states), fresh=states.count("fresh"), none=states.count("none"), stale=states.count("stale"))

    def state(self) -> str:
        c = self.counts()
        if c["none"] == c["total"]:
            return "none"
        return "fresh" if c["fresh"] == c["total"] else "stale"

    def has_result(self) -> bool:
        return any(s.has_result() for s in self.sessions)

    # ------------------------------------------------------------------ manual checks (merged)
    def items(self) -> list[dict]:
        merged: dict[str, list[tuple[str, dict]]] = {}
        for e, s in zip(self.entries, self.sessions):
            for it in s.items():
                merged.setdefault(it["id"], []).append((e.id, it))
        out = []
        for iid, rows in merged.items():
            first = rows[0][1]
            review = [(rid, it) for rid, it in rows if it["status"] == "review"]
            values = {it["value"] for _, it in rows}
            status = "review" if review else first["status"]
            confirmed_rows = [it for _, it in review if it["confirmed"]]
            if len(rows) == 1:
                value = first["value"]
            elif review:
                value = f"{len(review)} / {len(rows)} 个记录要看"
            else:
                value = first["value"] if len(values) == 1 else f"{len(rows)} 个记录（见详情）"
            lines = [f"{rid}：{it['value']}" for rid, it in rows[:10]] + ([f"… 共 {len(rows)} 个记录"] if len(rows) > 10 else [])
            detail = first["detail"] + ("\n" + "\n".join(lines) if len(rows) > 1 else "")
            latest = max(confirmed_rows, key=lambda it: it["at"], default=None)
            out.append(dict(first, value=value, status=status, detail=detail, needs=any(it["needs"] for _, it in review),
                            confirmed=bool(review) and len(confirmed_rows) == len(review), by="" if latest is None else latest["by"], at="" if latest is None else latest["at"]))
        return out

    def pending(self) -> int:
        return sum(1 for i in self.items() if i["needs"])

    def confirm(self, item_id: str, by: str, note: str = "") -> None:
        n = 0
        for s in self.sessions:
            if item_id in {i["id"] for i in s.items()}:
                s.confirm(item_id, by, note)
                n += 1
        if not n:
            raise KeyError(item_id)

    # ------------------------------------------------------------------ the working state (preview)
    def work_status(self) -> dict:
        sts = [s.work_status() for s in self.sessions]
        qc = "ok" if all(x["qc"] == "ok" for x in sts) else "none"
        kinds = {x["asr"] for x in sts}
        asr = "off" if kinds == {"off"} else "none" if "none" in kinds else "insufficient" if kinds == {"insufficient"} else "ok"
        return dict(qc=qc, asr=asr, ready=all(x["ready"] for x in sts), qc_done=sum(1 for x in sts if x["qc"] == "ok"), total=len(sts))

    def work_ready(self) -> bool:
        return all(s.work_ready() for s in self.sessions)

    def working_fitted(self) -> dict | None:
        """{record id: Fitted} for the parameters as they stand now, or None while any record lacks its quality check / calibration."""
        if not self.work_ready():
            return None
        return {e.id: s.working_fitted() for e, s in zip(self.entries, self.sessions)}

    def ensure_working(self, progress=None, cancelled=None, allow_qc: bool = True) -> bool:
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        todo = [(e, s) for e, s in zip(self.entries, self.sessions) if not s.work_ready()]
        if not todo:
            return True
        if not allow_qc:  # the quiet refresh after an edit: only what is cheap (ASR calibration of records whose quality check exists)
            for k, (e, s) in enumerate(todo):
                if cancelled and cancelled():
                    raise Cancelled()
                s.ensure_working(cancelled=cancelled, allow_qc=False)
            return self.work_ready()
        base = dict(records_dir=str(self.project.records_dir), work_root=str(self.project.work_root), **self.project.job_location())
        errors = []
        done = 0

        def finished(res):
            nonlocal done
            done += 1
            if res.get("error"):
                errors.append(f"{res['id']}: {res['error']}")
            if progress:
                progress(done / len(todo), f"质量检测 {done}/{len(todo)}（{res['id']}）")

        if self.jobs <= 1 or len(todo) == 1:
            for e, s in todo:
                if cancelled and cancelled():
                    raise Cancelled()
                try:
                    s.ensure_working(cancelled=cancelled)
                    finished(dict(id=e.id))
                except Cancelled:
                    raise
                except Exception as ex:
                    finished(dict(id=e.id, error=f"{type(ex).__name__}: {ex}"))
        else:
            from concurrent.futures import ProcessPoolExecutor, as_completed
            ex = ProcessPoolExecutor(max_workers=min(self.jobs, len(todo)))
            try:
                futs = [ex.submit(_work_job, dict(base, id=e.id)) for e, _ in todo]
                for f in as_completed(futs):
                    finished(f.result())
                    if cancelled and cancelled():
                        for g in futs:
                            g.cancel()
                        raise Cancelled()
            finally:
                ex.shutdown(wait=True, cancel_futures=True)
        if errors:
            raise ValueError("；".join(errors[:3]) + (f"（共 {len(errors)} 个记录出错）" if len(errors) > 3 else ""))
        return self.work_ready()

    # ------------------------------------------------------------------ running one step for all records
    def stage_state(self, card: str) -> str:
        """ran (every record has this step's stage for the current parameters) | stale (some have one for other parameters, or only some ran) | none"""
        states = [s.stage_state(card) for s in self.sessions]
        return "ran" if all(x == "ran" for x in states) else "none" if all(x == "none" for x in states) else "stale"

    def stage_counts(self, card: str) -> dict:
        states = [s.stage_state(card) for s in self.sessions]
        return dict(ran=states.count("ran"), total=len(states))

    def run_step(self, card: str, progress=None, cancelled=None) -> dict:
        """Run every record up to this step (worker processes) and keep the stages: the viewer then draws them over the whole timeline."""
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        t = time.time()
        if card == "qc_mask":
            self.ensure_working(progress=progress, cancelled=cancelled)
            for s in self.sessions:
                s._mark_stage(card)
            return dict(seconds=time.time() - t, records=len(self.sessions), failed=[])
        if card == "residual":
            info = self.run(progress=progress, cancelled=cancelled)
            for s in self.sessions:
                s._mark_stage(card)
            return info
        todo = [(e, s) for e, s in zip(self.entries, self.sessions) if s.stage_state(card) != "ran"]
        if not todo:
            return dict(seconds=0.0, records=0, failed=[])
        base = dict(records_dir=str(self.project.records_dir), work_root=str(self.project.work_root), card=card, **self.project.job_location())
        errors, done = [], 0

        def finished(res):
            nonlocal done
            done += 1
            if res.get("error"):
                errors.append(f"{res['id']}: {res['error']}")
            if progress:
                progress(done / len(todo), f"运行到此步 {done}/{len(todo)}（{res['id']}）")

        if self.jobs <= 1 or len(todo) == 1:
            for e, s in todo:
                if cancelled and cancelled():
                    raise Cancelled()
                try:
                    s.run_step(card, cancelled=cancelled)
                    finished(dict(id=e.id))
                except Cancelled:
                    raise
                except Exception as ex:
                    finished(dict(id=e.id, error=f"{type(ex).__name__}: {ex}"))
        else:
            from concurrent.futures import ProcessPoolExecutor, as_completed
            ex = ProcessPoolExecutor(max_workers=min(self.jobs, len(todo)))
            try:
                futs = [ex.submit(_step_job, dict(base, id=e.id)) for e, _ in todo]
                for f in as_completed(futs):
                    finished(f.result())
                    if cancelled and cancelled():
                        for g in futs:
                            g.cancel()
                        raise Cancelled()
            finally:
                ex.shutdown(wait=True, cancel_futures=True)
        if errors and len(errors) == len(todo):
            raise ValueError("；".join(errors[:3]))
        return dict(seconds=time.time() - t, records=len(todo) - len(errors), failed=errors)

    # ------------------------------------------------------------------ step confirmations (the group's)
    def _sig(self, card: str) -> str:
        return cards.signature(self.cfg, card) + hashlib.sha1("|".join(self.ids).encode()).hexdigest()[:6]

    def step_rows(self) -> list[dict]:
        try:
            return json.loads((self.dir / "steps.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def step_confirmation(self, card: str) -> dict | None:
        sig = self._sig(card)
        mine = [r for r in self.step_rows() if r["step"] == card and r["sig"] == sig]
        return mine[-1] if mine else None

    def confirm_step(self, card: str, by: str, note: str = "") -> dict:
        if not by.strip():
            raise ValueError("确认这一步需要操作者姓名")
        if card not in cards.CARD_BY_NAME:
            raise KeyError(card)
        if cards.is_enabled(self.cfg, card) and not self.work_ready():
            raise ValueError("先预览这一步（质量检测、去伪迹校准需要先运行），再确认")
        row = dict(step=card, by=by.strip(), at=datetime.now(timezone.utc).isoformat(timespec="seconds"), sig=self._sig(card), enabled=cards.is_enabled(self.cfg, card),
                   records=len(self.ids), note=note)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "steps.json").write_text(json.dumps(self.step_rows() + [row], ensure_ascii=False), encoding="utf-8")
        return row

    # ------------------------------------------------------------------ the whole thing
    def run(self, progress=None, cancelled=None) -> dict:
        """Process every record that is not fresh with the shared table (worker processes); records are independent, a failing one is reported, the rest go on."""
        from ..project import batch_process
        problems = [i.text for i in self.issues() if i.level == "error"]
        if problems:
            raise ValueError("；".join(problems))
        t = time.time()
        todo = [e.id for e, s in zip(self.entries, self.sessions) if s.state() != "fresh"]
        if not todo:
            return dict(seconds=0.0, causal=True, masks=0, records=0, failed=[])
        rep = batch_process(self.project, ids=todo, jobs=self.jobs,
                            progress=(lambda f, res: progress(0.95 * f, f"处理 {round(f * len(todo))}/{len(todo)}（{res.get('id', '')}）")) if progress else None, cancelled=cancelled)
        if cancelled and cancelled():
            raise Cancelled()
        failed = [f"{r['id']}: {r['error']}" for r in rep["records"] if r.get("error")]
        if failed and len(failed) == len(todo):
            raise ValueError("；".join(failed[:3]))
        if progress:
            progress(1.0, "完成")
        return dict(seconds=time.time() - t, causal=True, masks=sum(r.get("masks", 0) for r in rep["records"]), records=len(todo) - len(failed), failed=failed)

