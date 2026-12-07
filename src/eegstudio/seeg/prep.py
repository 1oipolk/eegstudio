"""The sEEG branch's preprocessing over one patient's timeline (Qt-free): the session the step page (``ui/prep_backend.py``) drives for the sEEG branch, step by step,
like the EEG branch's ``GroupSession``.

One patient, all of its recordings that use the sEEG branch, ONE parameter table (``seeg/config.py``), the steps of ``seeg/cards.py``. Stored in
``<work>/seeg/_patients/<patient key>/``::

    config.json                 the table (the first time: from the first record's params.json)
    steps.json                  the confirmations of the steps (who, when, and the signature they hold for)
    corr_assessment.json        step ①: every record's neighbour correlation and negative gain, and the contacts' shares over the timeline (with its key)
    assessment.json             step ②: every record's bad stretches and the contacts' bad-time shares over the timeline (with its key)
    contacts_decision_corr.json step ① in force: the contacts removed for the timeline and in each record (written when the person confirms the step)
    contacts_decision.json      step ② in force: the same for step ② (a table of the seven-step page had its one list here)
    contacts_trail.jsonl        every confirmation of step ① or ② (append-only, with the step)
    auto.json                   the suggestions ticked by the threshold (when its switch is on), per step, and the assessment they came from

Each record keeps its own folder (``<work>/seeg/<id>``: aids, the person's decisions on stretches, the result), and its ``params.json`` / ``decisions.json`` are written
from here, so the record's own session, the export and the command line see the same thing.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ..pipeline.cards import Issue
from . import assess as asx
from . import config as sc
from . import marks as mk
from .cards import SEEG, validate
from .process import causality
from .quality import Quality
from .record import SeegRecord, list_records
from .session import SeegSession

ASSESS_CARDS = ("s_corr", "s_bad", "s_filter", "s_ref", "s_audit")  # the steps that need the assessments
STEPS_OF = {"corr": "s_corr", "bad": "s_bad"}  # the two steps that remove contacts
DECISION_FILE = {"corr": "contacts_decision_corr.json", "bad": "contacts_decision.json"}
LIST_KEY = {"corr": "remove_corr", "bad": "remove_bad"}


class Cancelled(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def patient_folder(work_root: str | Path, patient_key: str) -> Path:
    return Path(work_root) / "seeg" / "_patients" / (hashlib.sha1(patient_key.encode()).hexdigest()[:12] if patient_key else "_none")


def _aids_job(record_dir: str, work_dir: str, options: dict) -> str:
    """(a worker process) The aids of one record."""
    rec = SeegRecord(record_dir)
    ses = SeegSession(rec, work_dir)
    ses.aids_options = dict(options)
    ses.compute_quality()
    rec.close()
    return rec.id


class SeegGroupSession:
    """The step page's session for the sEEG branch: one patient's timeline (see the module's description)."""

    def __init__(self, work_root: str | Path, records_dir: str | Path, patient_key: str, operator: str = "", *, jobs: int | None = None, ids: list[str] | None = None):
        from ..recordings import branch_used
        self.work_root, self.records_dir = Path(work_root), Path(records_dir)
        self.patient_key = patient_key
        self.operator = operator
        self.jobs = jobs if jobs is not None else max(1, min(4, (os.cpu_count() or 2) - 1))
        recs = []
        for d in list_records(self.records_dir):
            if ids is not None and d.name not in ids:
                continue
            if not branch_used(self.work_root, d.name, "seeg"):
                continue
            r = SeegRecord(d)
            if r.meta.get("patient_key", "") == patient_key:
                recs.append(r)
            else:
                r.close()
        self.records = sorted(recs, key=lambda r: (r.start_local, r.id))
        self.ids = [r.id for r in self.records]
        self.dir = patient_folder(self.work_root, patient_key)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sessions = {r.id: SeegSession(r, self.work_root / "seeg" / r.id, operator) for r in self.records}
        p = self.dir / "config.json"
        if p.exists():
            raw = _read(p, None) or {}
            self.cfg = SEEG.complete(raw)
            old = raw.get("contacts", {}) if isinstance(raw.get("contacts"), dict) else {}
            changed = sc.migrate(self.cfg, raw)  # (the seven-step table: the handlings, the one list of removals is step ②'s)
            if "remove" not in old and "remove_bad" not in old and ("keep" in old or "extra" in old):  # (a table of the 9-step page: candidates were ticked unless unticked)
                d = _read(self.dir / "contacts_decision.json", None)
                self.cfg["contacts"]["remove_bad"] = list(d["removed"]) if d else list(old.get("extra", []))
                changed = True
            if changed:
                self._save_cfg()
        else:  # the first time: the first record's parameters (processed before: its result stays fresh), else the defaults
            first = next((s for s in self.sessions.values() if (s.dir / "params.json").exists()), None)
            self.cfg = sc.from_params(first.params) if first is not None else sc.defaults()
            self._save_cfg()
        self._assessment = None
        self._corr = None
        self._wire()

    # ------------------------------------------------------------------ the table, written through to every record
    def _save_cfg(self) -> None:
        _write(self.dir / "config.json", self.cfg)

    def _wire(self) -> None:
        """Every record's session follows the table: its parameters, the aids' options, the marks of the timeline's steps, the stretches' handling."""
        p = sc.to_params(self.cfg)
        options = self.aids_options()
        for rid, s in self.sessions.items():
            if not p.problems(s.record.fs):
                if s.params.to_json() != p.to_json():
                    s.params = sc.to_params(self.cfg)
                    s.save_params()
            s.aids_options = dict(options)
            s.marks_provider = self._marks_for
            st = self.cfg["stim"]
            s.handling_options = dict(pad_s=float(self.cfg["stretch"]["ref_pad_s"]), merge_gap_s=float(self.cfg["stretch"]["merge_gap_s"]),
                                      margins=(float(st["margin_before_s"]), float(st["margin_after_s"])), open_s=float(st["open_s"]))
            s.operator = self.operator
            s.group = self

    def aids_options(self) -> dict:
        """What the aids are computed with (their key): the short windows and the saturation / flat limits of the table (these were not passed before: changing
        them did nothing)."""
        q = self.cfg["quality"]
        return dict(fine_s=float(q["fine_s"]), rail_count=int(q["rail_count"]), rail_gap_s=float(q["rail_gap_s"]), rail_min_samples=int(q["rail_min_samples"]),
                    flat_min_s=float(q["flat_min_s"]))

    def _changed_table(self) -> None:
        self._save_cfg()
        self._wire()

    def set_value(self, key: str, value) -> str:
        new = copy.deepcopy(self.cfg)
        try:
            SEEG.set_value(new, key, value)
        except (ValueError, KeyError) as e:
            return str(e)
        self.cfg = new
        self._changed_table()
        if key in ("correlation.auto", "contacts.auto_bad") and value:  # (switched on: the suggestions there are now ticked at once)
            which = "corr" if key == "correlation.auto" else "bad"
            st = _read(self.dir / "auto.json", {})
            st.pop(which, None)
            _write(self.dir / "auto.json", st)
            self._auto_apply(which)
        return ""

    def set_switch(self, card: str, on: bool) -> None:
        SEEG.set_switch(self.cfg, card, on)
        self._changed_table()

    def set_part(self, key: str, on: bool) -> None:
        SEEG.set_part(self.cfg, key, on)
        self._changed_table()

    def set_order(self, label: str) -> None:  # (the order of the sEEG steps is fixed)
        return None

    def set_table(self, cfg: dict) -> None:
        """A whole table at once (a preset, an import, the reference's clicked pairs)."""
        self.cfg = SEEG.complete(cfg)
        self._changed_table()

    def reset(self) -> None:
        keep = copy.deepcopy(self.cfg["contacts"])
        self.cfg = sc.defaults()
        self.cfg["contacts"] = keep  # (the contacts are decisions, not parameters)
        self._changed_table()

    def export_params(self, path: str | Path, by: str = "") -> None:
        _write(Path(path), dict(format="eegstudio_seeg_params_v1", by=by, at=_now(), table={k: v for k, v in self.cfg.items() if k != "contacts"}))

    def import_params(self, path: str | Path) -> dict:
        d = _read(Path(path), None)
        if not isinstance(d, dict) or d.get("format") != "eegstudio_seeg_params_v1":
            return dict(error="不是 sEEG 的参数文件", changed=[], ignored=[])
        new = SEEG.complete({**d["table"], "contacts": self.cfg["contacts"]})
        ignored = [f"{s}.{k}" for s, v in d["table"].items() if isinstance(v, dict) for k in v if s not in new or k not in new[s]]
        changed = SEEG.changed_keys(self.cfg, new)
        self.cfg = new
        self._changed_table()
        return dict(error="", changed=changed, ignored=ignored)

    # ------------------------------------------------------------------ information
    def info(self) -> str:
        hours = sum(r.duration for r in self.records) / 3600
        return f"病人时间线：{len(self.records)} 个记录（{'、'.join(self.ids[:4])}{' 等' if len(self.ids) > 4 else ''}），共 {hours:.2f} 小时"

    def channel_names(self) -> list[str]:
        out: list[str] = []
        for r in self.records:
            out += [c for c in r.contacts if c not in out]
        return out

    def final_rows(self) -> list[str]:
        return []

    def issues(self) -> list[Issue]:
        if not self.records:
            return [Issue("error", "s_corr", "这个病人没有在用 sEEG 支线的记录")]
        out = validate(self.cfg, self.records[0].fs, contacts=self.channel_names())
        for which, card, n in (("corr", "s_corr", "①"), ("bad", "s_bad", "②")):
            if self.contacts_decision(which) is None:
                out.append(Issue("warning", card, f"这一步还没有确认：第 {n} 步勾的触点还没有剔除（确认这一步时，勾上的触点才在所有记录里去掉）"))
            elif self.contacts_stale(which):
                out.append(Issue("warning", card, "勾选的触点和上次确认的不一样：请重新看一遍并确认"))
            sugg = self.suggested(which)
            if sugg:
                left = [x for x in sugg if x not in set(self.proposed_removed(which)) and x not in set(self._removed_before(which))]
                auto = self.cfg["correlation"]["auto"] if which == "corr" else self.cfg["contacts"]["auto_bad"]
                out.append(Issue("info", card, f"评估建议剔除 {len(sugg)} 个触点（超过阈值，{'已按阈值自动勾上' if auto else '没有替你勾上'}）"
                                 + (f"；还没勾的：{'、'.join(left[:8])}{' 等' if len(left) > 8 else ''}" if left else "")))
        if self.cfg["audit"]["enabled"]:
            got = [a for a in (self.audit(rid) for rid in self.ids) if a is not None]
            if got:
                n, secs, near = sum(len(a["marks"]) for a in got), sum(a["marked_s"] for a in got), sum(a.get("near_stim_s", 0) for a in got)
                out.append(Issue("info", "s_audit", f"残余复检（{len(got)}/{len(self.ids)} 个记录）：" + ("没有找到前面没标出的问题" if not n else
                                 f"前面没有标出的 {n} 段、共 {secs:.0f} 行·秒，标为“残余复检”（疑似），在查看器里看")
                                 + (f"；其中 {near:.0f} 行·秒在电刺激窗口附近：刺激影响到了标出范围以外的触点，可以在 ② 把影响范围扩到同轴 ±2" if near > 0.2 * max(secs, 1) else "")))
        return out

    # ------------------------------------------------------------------ step ①: aids of every record, the assessment over the timeline
    def aids_state(self) -> dict[str, str]:
        return {rid: s.quality_state() for rid, s in self.sessions.items()}

    def work_status(self) -> dict:
        st = self.aids_state()
        done = sum(1 for v in st.values() if v == "fresh")
        ok = all(self.contacts_decision(w) is not None and not self.contacts_stale(w) for w in ("corr", "bad"))
        return dict(qc="ok" if done == len(st) and st else "none", asr="off", ready=done == len(st) and bool(st), qc_done=done, total=len(st),
                    contacts="confirmed" if ok else "unconfirmed")

    def work_ready(self) -> bool:
        return self.work_status()["ready"] and self.assessment() is not None and self.corr_assessment() is not None

    def ensure_working(self, progress=None, cancelled=lambda: False, allow_qc: bool = True) -> bool:
        """The aids of every record (computed when missing or stale: worker processes, one record each) and the assessment of the timeline."""
        todo = [rid for rid, v in self.aids_state().items() if v != "fresh"]
        if todo and not allow_qc:
            return False
        if todo:
            options = self.aids_options()
            if progress:
                progress(0.0, f"计算 {len(todo)} 个记录的质量辅助")
            if self.jobs > 1 and len(todo) > 1:
                with ProcessPoolExecutor(min(self.jobs, len(todo))) as pool:
                    futs = [pool.submit(_aids_job, str(self.sessions[r].record.path), str(self.sessions[r].dir), options) for r in todo]
                    for k, f in enumerate(futs):
                        while not f.done():
                            if cancelled():
                                for g in futs:
                                    g.cancel()
                                raise Cancelled()
                            time.sleep(0.2)
                        f.result()
                        if progress:
                            progress((k + 1) / len(todo) * 0.95, f"质量辅助 {k + 1}/{len(todo)}")
            else:
                for k, rid in enumerate(todo):
                    if cancelled():
                        raise Cancelled()
                    self.sessions[rid].compute_quality(progress=(lambda f, k=k: progress((k + f) / len(todo) * 0.95, f"质量辅助 {rid}")) if progress else None,
                                                       cancelled=cancelled)
        self.corr_assessment(compute=True)
        self.assessment(compute=True)
        if progress:
            progress(1.0, "评估完成")
        return True

    def corr_assessment_key(self) -> str:
        return asx.corr_key([self.sessions[r].quality_key() for r in self.ids], self.cfg)

    def corr_assessment(self, compute: bool = False) -> dict | None:
        """Step ①: {key, items: [CorrAssessment], timeline}, like ``assessment``."""
        k = self.corr_assessment_key()
        if self._corr is not None and self._corr["key"] == k:
            return self._corr
        d = _read(self.dir / "corr_assessment.json", None)
        if d is not None and d.get("key") == k:
            self._corr = dict(key=k, items=[asx.CorrAssessment.from_json(x) for x in d["items"]], timeline=d["timeline"])
            return self._corr
        if not compute or any(v != "fresh" for v in self.aids_state().values()):
            return None
        items = [asx.assess_correlation(s.record, Quality(s.quality_dir), self.cfg) for s in (self.sessions[r] for r in self.ids)]
        tl = asx.timeline_correlation(items, self.cfg)
        _write(self.dir / "corr_assessment.json", dict(key=k, items=[it.to_json() for it in items], timeline=tl))
        self._corr = dict(key=k, items=items, timeline=tl)
        self._auto_apply("corr")
        return self._corr

    def assessment_key(self) -> str:
        return asx.key([self.sessions[r].quality_key() for r in self.ids], self.cfg)

    def assessment(self, compute: bool = False) -> dict | None:
        """{key, items: [RecordAssessment], timeline}: the stored one when it is for the current aids and thresholds; ``compute``: made now when it is not (needs fresh aids)."""
        k = self.assessment_key()
        if self._assessment is not None and self._assessment["key"] == k:
            return self._assessment
        d = _read(self.dir / "assessment.json", None)
        if d is not None and d.get("key") == k:
            self._assessment = dict(key=k, items=[asx.RecordAssessment.from_json(x) for x in d["items"]], timeline=d["timeline"])
            return self._assessment
        if not compute or any(v != "fresh" for v in self.aids_state().values()):
            return None
        items = [asx.assess_record(s.record, Quality(s.quality_dir), self.cfg) for s in (self.sessions[r] for r in self.ids)]
        tl = asx.timeline(items, self.cfg)
        _write(self.dir / "assessment.json", dict(key=k, items=[it.to_json() for it in items], timeline=tl))
        self._assessment = dict(key=k, items=items, timeline=tl)
        self._auto_apply("bad")
        return self._assessment

    def _assessment_of(self, which: str) -> dict | None:
        return self.corr_assessment() if which == "corr" else self.assessment()

    def _auto_apply(self, which: str) -> None:
        """With its switch on, a step's suggestions are ticked: once per assessment (a contact the person unticks afterwards stays unticked until the assessment changes)."""
        on = self.cfg["correlation"]["auto"] if which == "corr" else self.cfg["contacts"]["auto_bad"]
        a = self._assessment_of(which)
        if not on or a is None:
            return
        st = _read(self.dir / "auto.json", {})
        if st.get(which) == a["key"]:
            return
        lst = self.cfg["contacts"][LIST_KEY[which]]
        before = set(self._removed_before(which))
        added = [n for n in self.suggested(which) if n not in lst and n not in before]
        st[which] = a["key"]
        st[which + "_added"] = sorted(set(st.get(which + "_added", [])) | set(added))
        _write(self.dir / "auto.json", st)
        if added:
            self.cfg["contacts"][LIST_KEY[which]] = lst + added
            self._changed_table()

    # ------------------------------------------------------------------ steps ① and ②: the contacts removed for the timeline
    def proposed_removed(self, which: str | None = None) -> list[str]:
        """The contacts the person ticked for removal in step ① (``corr``), ② (``bad``) or either (None); in force once that step is confirmed."""
        c = self.cfg["contacts"]
        if which is not None:
            return list(dict.fromkeys(c[LIST_KEY[which]]))
        return list(dict.fromkeys(c["remove_corr"] + c["remove_bad"]))

    def _removed_before(self, which: str) -> list[str]:
        """What an earlier step removed (in force): step ② does not list again what step ① removed."""
        if which != "bad":
            return []
        d = self.contacts_decision("corr")
        return list((d or {}).get("removed", []))

    def suggested(self, which: str = "bad") -> list[str]:
        """The contacts a step's assessment suggests removing (over a threshold); ticked for the person only when that step's switch is on."""
        a = self._assessment_of(which)
        before = set(self._removed_before(which))
        return [n for n in a["timeline"]["candidates"] if n not in before] if a is not None else []

    def contact_candidates(self, which: str = "bad") -> list[dict]:
        """The rows of a step's list: every suggestion, then every other contact the person ticked there; ``removed`` = ticked."""
        a = self._assessment_of(which)
        rows = {r["name"]: r for r in a["timeline"]["contacts"]} if a is not None else {}
        sugg = self.suggested(which)
        mine = self.proposed_removed(which)
        names = sugg + [n for n in mine if n not in sugg]
        removed = set(mine)
        auto = set(_read(self.dir / "auto.json", {}).get(which + "_added", []))
        out = []
        for n in names:
            r = rows.get(n, {})
            if which == "corr":
                share = max(r.get("corr_share", 0.0), r.get("neg_share", 0.0))
                reasons = r.get("why", "")
                out.append(dict(name=n, share=share, hardShare=0.0, why=r.get("why", "") or "你勾选的", reasons=reasons, candidate=n in sugg, removed=n in removed,
                                text=f"{n} · {reasons or '你加的'}" + (" · 按阈值" if n in auto and n in removed else "")))
                continue
            reasons = "、".join(f"{asx.REASON_TEXT.get(k, k)} {v:.0f} s" for k, v in list(r.get("reasons", {}).items())[:3])
            out.append(dict(name=n, share=r.get("share", 0.0), hardShare=r.get("hard_share", 0.0), why=r.get("why", "") or "你勾选的", reasons=reasons,
                            candidate=n in sugg, removed=n in removed,
                            text=f"{n} · {r.get('share', 0.0) * 100:.0f} %" + (f" · {reasons}" if reasons else "") + (" · 建议" if n in sugg else " · 你加的")
                                 + (" · 按阈值" if n in auto and n in removed else "")))
        return out

    def toggle_candidate(self, name: str, which: str = "bad") -> None:
        """A click on a row of step ① / ②'s list (or the contact table's buttons): the contact is ticked for removal there, or unticked."""
        if name not in self.channel_names():
            raise ValueError(f"没有这个触点：{name}")
        c = self.cfg["contacts"]
        k = LIST_KEY[which]
        c[k] = [x for x in c[k] if x != name] if name in c[k] else c[k] + [name]
        self._changed_table()

    def set_exception(self, rid: str, contact: str, action: str) -> None:
        """A record's own exception: ``keep`` (this record keeps a contact the timeline removes), ``remove`` (only this record removes it), ``clear``."""
        if rid not in self.sessions:
            raise KeyError(rid)
        ex = self.cfg["contacts"]["exceptions"].setdefault(rid, dict(keep=[], remove=[]))
        for k in ("keep", "remove"):
            ex[k] = [x for x in ex.get(k, []) if x != contact]
        if action in ("keep", "remove"):
            ex[action].append(contact)
        if not ex["keep"] and not ex["remove"]:
            self.cfg["contacts"]["exceptions"].pop(rid, None)
        self._changed_table()

    def remove_in_record(self, rid: str, contacts: list[str], by: str, note: str = "", restore: bool = False) -> list[str]:
        """A person's removal (or restoration) of contacts in ONE record outside step ① (the command line): kept as the record's own exception and in force at once
        (the patient's decision and trail and the record's own decisions follow). The step page then says step ① changed since its confirmation."""
        from .session import DecisionError
        if not by.strip():
            raise DecisionError("去掉或恢复触点需要操作者姓名")
        s = self.sessions[rid]
        s.operator = by.strip()
        done = s.restore(contacts, note) if restore else s.remove(contacts, note)  # (checks the names; the record's own decisions)
        listed = set(self.proposed_removed())
        for c in done:
            self.set_exception(rid, c, ("keep" if c in listed else "clear") if restore else ("clear" if c in listed else "remove"))
        d = self.contacts_decision("bad") or dict(removed=[], per_record={r: [] for r in self.ids}, shares={}, assessment="", partial=True)
        per = set(d["per_record"].get(rid, []))
        per = per - set(done) if restore else per | set(done)
        d["per_record"][rid] = sorted(per, key=s.record.contacts.index)
        d.update(by=by.strip(), at=_now(), note=f"{rid}：{'恢复' if restore else '去掉'} {', '.join(done)}（单个记录的例外）" + (f"；{note}" if note else ""))
        if done:
            _write(self.dir / "contacts_decision.json", d)
            with open(self.dir / "contacts_trail.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(d, ensure_ascii=False, default=float) + "\n")
        return done

    def contacts_decision(self, which: str = "bad") -> dict | None:
        return _read(self.dir / DECISION_FILE[which], None)

    def contacts_stale(self, which: str = "bad") -> bool:
        """The confirmed removals of a step are not what its list proposes now (the assessment, the thresholds or the person's ticks changed since)."""
        d = self.contacts_decision(which)
        if d is None:
            return False
        return d.get("per_record") != {rid: asx.removed_in(rid, self.proposed_removed(which), self.cfg, self.sessions[rid].record.contacts) for rid in self.ids}

    def removed_in(self, rid: str, which: str | None = None) -> list[str]:
        """The contacts removed in this record in force: those of the CONFIRMED step ① and ② (``which``: of that step only); nothing before a step is confirmed."""
        out: list[str] = []
        for w in (("corr", "bad") if which is None else (which,)):
            d = self.contacts_decision(w)
            out += [c for c in (d or {}).get("per_record", {}).get(rid, []) if c not in out]
        return out

    def _apply_removals(self, by: str, which: str) -> dict:
        removed = self.proposed_removed(which)
        per = {rid: asx.removed_in(rid, removed, self.cfg, self.sessions[rid].record.contacts) for rid in self.ids}
        a = self._assessment_of(which)
        key = "share" if which == "bad" else "corr_share"
        shares = {r["name"]: r.get(key) for r in a["timeline"]["contacts"]} if a else {}
        auto = set(_read(self.dir / "auto.json", {}).get(which + "_added", []))
        th = dict(bad_share_max=self.cfg["contacts"]["bad_share_max"], hard_share_max=self.cfg["contacts"]["hard_share_max"]) if which == "bad" else \
            {k: v for k, v in self.cfg["correlation"].items() if k != "auto"}
        d = dict(step=STEPS_OF[which], by=by, at=_now(), removed=removed, per_record=per, shares={n: shares.get(n) for n in removed}, assessment=a["key"] if a else "",
                 thresholds=th, by_threshold=sorted(auto & set(removed)))
        _write(self.dir / DECISION_FILE[which], d)
        with open(self.dir / "contacts_trail.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(d, ensure_ascii=False, default=float) + "\n")
        for rid, s in self.sessions.items():  # every record's own decisions follow (the export and the record's own session see them): both steps' removals
            s.operator = by
            want = set(self.removed_in(rid))
            gone = sorted(s.removed - want)
            new = sorted(want - s.removed)
            note = f"全时间线评估（第 {'①' if which == 'corr' else '②'} 步确认）"
            if gone:
                s.restore(gone, note=note)
            if new:
                s.remove(new, note=note)
        return d

    # ------------------------------------------------------------------ the marks of a record (stimulation and the stretches of step ①, handled in step ②, without removed contacts)
    def _marks_for(self, s: SeegSession) -> list[dict]:
        st = self.cfg["stim"]
        q = s.quality()
        out = [m for m in mk.auto_marks(s.record, q, (st["margin_before_s"], st["margin_after_s"]), st["open_s"]) if m["reason"] == "stim"]
        a = self.assessment()
        it = next((x for x in a["items"] if x.id == s.record.id), None) if a is not None else None
        if it is not None:
            out += asx.stretch_marks(it, self.removed_in(s.record.id))
        return out

    # ------------------------------------------------------------------ step confirmations
    def _overrides_sig(self) -> str:
        return hashlib.sha1(json.dumps([[o.__dict__ for o in self.sessions[r].overrides()] for r in self.ids], sort_keys=True, default=str).encode()).hexdigest()[:12]

    def step_sig(self, card: str) -> str:
        """A step's confirmation holds for: its parameters and those before it, the records, the assessments it and the steps before it use, the removals confirmed
        before it, and from step ② on the person's decisions on stretches."""
        parts = [SEEG.signature(self.cfg, card), hashlib.sha1(json.dumps(self.ids).encode()).hexdigest()[:6]]
        names = [c.name for c in SEEG.cards]
        i = names.index(card)
        a1 = self.corr_assessment()
        parts.append(a1["key"] if a1 else "-")

        def removals(which):
            d = self.contacts_decision(which)
            return hashlib.sha1(json.dumps((d or {}).get("per_record", {}), sort_keys=True).encode()).hexdigest()[:8]

        if i > names.index("s_corr"):
            parts.append(removals("corr"))
        if i >= names.index("s_bad"):
            a2 = self.assessment()
            parts.append(a2["key"] if a2 else "-")
            parts.append(self._overrides_sig())
        if i > names.index("s_bad"):
            parts.append(removals("bad"))
        return "|".join(parts)

    def step_rows(self) -> list[dict]:
        return _read(self.dir / "steps.json", [])

    def step_confirmation(self, card: str) -> dict | None:
        sig = self.step_sig(card)
        return next((r for r in reversed(self.step_rows()) if r["step"] == card and r["sig"] == sig), None)

    def confirm_step(self, card: str, by: str) -> None:
        if not by.strip():
            raise ValueError("确认需要操作者姓名")
        if card not in SEEG.by_name:
            raise KeyError(card)
        if card in ASSESS_CARDS and (self.assessment() is None or self.corr_assessment() is None):
            raise ValueError("先运行评估（第 ① 步）：没有评估，就没有可以确认的结果")
        if card == "s_corr":
            self._apply_removals(by.strip(), "corr")
        elif card == "s_bad":
            self._apply_removals(by.strip(), "bad")
        rows = [r for r in self.step_rows() if r["step"] != card]
        rows.append(dict(step=card, by=by.strip(), at=_now(), sig=self.step_sig(card), enabled=SEEG.is_enabled(self.cfg, card)))
        _write(self.dir / "steps.json", rows)

    # ------------------------------------------------------------------ what each step has run
    def stage_state(self, card: str) -> str:
        if card == "s_corr":
            return "ran" if self.corr_assessment() is not None else ("stale" if (self.dir / "corr_assessment.json").exists() else "none")
        if card == "s_bad":
            return "ran" if self.assessment() is not None else ("stale" if (self.dir / "assessment.json").exists() else "none")
        if card == "s_filter":
            return self._stage_files_state(card)
        if card == "s_audit":
            if not self.cfg["audit"]["enabled"]:
                return "none"
            done = [self.audit(rid) is not None for rid in self.ids]
            return "ran" if done and all(done) else "none" if not any(done) else "stale"
        if card == "s_ref":
            st = self.counts()
            return "ran" if st["fresh"] == st["total"] and st["total"] else "none" if st["none"] == st["total"] else "stale"
        return "none"

    def _stage_files_state(self, card: str) -> str:
        from .stages import stage_state  # (step ③: its stored stages)
        states = [stage_state(self, rid, card) for rid in self.ids]
        return "ran" if states and all(s == "ran" for s in states) else "none" if all(s == "none" for s in states) else "stale"

    def stage_counts(self, card: str) -> dict:
        st = self.stage_state(card)
        if card == "s_audit":
            return dict(ran=sum(1 for rid in self.ids if self.audit(rid) is not None), total=len(self.ids))
        if card == "s_ref":
            c = self.counts()
            return dict(ran=c["fresh"], total=c["total"])
        return dict(ran=len(self.ids) if st == "ran" else 0, total=len(self.ids))

    def run_step(self, card: str, progress=None, cancelled=lambda: False) -> dict:
        t = time.time()
        failed: list[str] = []
        if card in ("s_corr", "s_bad"):
            self.ensure_working(progress, cancelled, allow_qc=True)
        elif card == "s_filter":
            from .stages import run_stage
            if self.assessment() is None or self.corr_assessment() is None:
                self.ensure_working(progress, cancelled, allow_qc=True)
            for k, rid in enumerate(self.ids):
                if cancelled():
                    raise Cancelled()
                try:
                    run_stage(self, rid, card, progress=(lambda f, k=k: progress((k + f) / len(self.ids), f"{rid}")) if progress else None, cancelled=cancelled)
                except Cancelled:
                    raise
                except Exception as e:  # one record must not stop the others
                    failed.append(f"{rid}：{type(e).__name__}: {e}")
        elif card in ("s_ref", "s_audit"):
            return self.run(progress, cancelled)
        return dict(seconds=time.time() - t, failed=failed)

    # ------------------------------------------------------------------ the whole run (every record with the table, the confirmed removals and the stretches in force)
    def counts(self) -> dict:
        st = [s.result_state() for s in self.sessions.values()]
        return dict(fresh=st.count("fresh"), stale=st.count("stale"), none=st.count("none"), total=len(st))

    def state(self) -> str:
        c = self.counts()
        if not c["total"] or c["none"] == c["total"]:
            return "none"
        return "fresh" if c["fresh"] == c["total"] else "stale"

    def run(self, progress=None, cancelled=lambda: False) -> dict:
        t = time.time()
        if self.assessment() is None or self.corr_assessment() is None:
            self.ensure_working(progress, cancelled, allow_qc=True)
        failed = []
        todo = [rid for rid in self.ids if self.sessions[rid].result_state() != "fresh"]
        for k, rid in enumerate(todo):
            if cancelled():
                raise Cancelled()
            s = self.sessions[rid]
            try:
                s.run(progress=(lambda f, k=k: progress((k + f) / max(len(todo), 1), f"处理 {rid}")) if progress else None, cancelled=cancelled)
            except Exception as e:
                if type(e).__name__ == "Cancelled":
                    raise Cancelled() from e
                failed.append(f"{rid}：{type(e).__name__}: {e}")
        if self.cfg["audit"]["enabled"]:  # step ⑦: an audit of every current result (marks only)
            from .audit import audit_result
            for rid in self.ids:
                s = self.sessions[rid]
                if s.result_state() == "fresh" and self.audit(rid) is None:
                    try:
                        from .audit import known_spans, row_contacts
                        info = s.result_info()
                        ms = s.marks()
                        known = known_spans(ms, row_contacts(info["rows"], s.record.shafts, set(info.get("left_out", ()))))
                        stim = sorted({(float(m["start"]), float(m["end"])) for m in ms if m.get("reason") == "stim"})
                        audit_result(s.result_dir, float(self.cfg["audit"]["z_limit"]), key=self._audit_key(rid), known=known, stim=stim)
                    except Exception as e:  # (an audit must not lose the run)
                        failed.append(f"{rid} 残余复检：{type(e).__name__}: {e}")
        return dict(seconds=time.time() - t, causal=causality(sc.to_params(self.cfg))["causal"], failed=failed, done=len(todo) - len(failed))

    def _audit_key(self, rid: str) -> str:
        """The result's key, the threshold and the marks in force (what is marked is not listed again)."""
        s = self.sessions[rid]
        ms = sorted((str(m.get("channel")), round(float(m["start"]), 3), round(float(m["end"]), 3)) for m in s.marks())
        return f"{s.result_key()}|{float(self.cfg['audit']['z_limit']):g}|{hashlib.sha1(json.dumps(ms).encode()).hexdigest()[:12]}"

    def audit(self, rid: str) -> dict | None:
        """Step ⑦'s marks of this record's current result (None: not made for it)."""
        from .audit import stored
        s = self.sessions[rid]
        return stored(s.result_dir, self._audit_key(rid)) if s.result_state() == "fresh" else None

    # ------------------------------------------------------------------ manual checks (none yet for the sEEG branch)
    def items(self) -> list[dict]:
        return []

    def pending(self) -> int:
        return 0

    def confirm(self, item_id: str, by: str) -> None:
        return None


# ---------------------------------------------------------------------------------------------------- a record's session as its patient's timeline wires it
def group_for(work_root: str | Path, records_dir: str | Path, record: SeegRecord, operator: str = "", jobs: int | None = None) -> SeegGroupSession | None:
    """The patient's session of this record (None when the record does not use the sEEG branch)."""
    g = SeegGroupSession(work_root, records_dir, record.meta.get("patient_key", ""), operator, jobs=jobs)
    return g if record.id in g.sessions else None


def wired_session(work_root: str | Path, records_dir: str | Path, record: SeegRecord, operator: str = "", group: SeegGroupSession | None = None) -> SeegSession:
    """The record's session with the marks, aids options and handling of its patient's table (a plain session when the record is in no patient's timeline). ``group``:
    the patient's session when it is at hand (no second one is made)."""
    g = group if group is not None and record.id in group.sessions else group_for(work_root, records_dir, record, operator, jobs=1)
    return g.sessions[record.id] if g is not None else SeegSession(record, Path(work_root) / "seeg" / record.id, operator)


def wired_sessions(work_root: str | Path, records_dir: str | Path, records: list[SeegRecord], operator: str = "") -> dict[str, SeegSession]:
    """{id: the record's session as its patient's timeline wires it} for a list of records (one patient's session for all of its records). The command line, the
    exports and the aligned view use these: a plain session would not know the assessment's stretches and would see the step page's results as stale."""
    groups: dict[str, SeegGroupSession | None] = {}
    out = {}
    for r in records:
        pk = r.meta.get("patient_key", "")
        if pk not in groups or (groups[pk] is not None and r.id not in groups[pk].sessions):
            g = group_for(work_root, records_dir, r, operator, jobs=1)
            if g is not None or pk not in groups:
                groups[pk] = g
        g = groups[pk]
        out[r.id] = g.sessions[r.id] if g is not None and r.id in g.sessions else SeegSession(r, Path(work_root) / "seeg" / r.id, operator)
    return out


def empty_group(work_root: str | Path, records_dir: str | Path, operator: str = "") -> SeegGroupSession:
    """A session with no record (no sEEG record is open): the step page shows its steps and says that there is nothing to process."""
    return SeegGroupSession(work_root, records_dir, "\x00none", operator, jobs=1)
