"""The label store: candidates from three tracks (doctor / model / manual), the person's decisions, and the final events (Qt-free).

Rules that this module enforces (plan section 6):
* a **final** event only comes from a person's decision (``decision_source = human``) or, if the project explicitly enabled it, from a model's
  automatic decision (``model_auto``, with its provenance); doctor labels, rule candidates and model candidates never turn final by being saved or
  browsed;
* every change needs the operator's name and is appended to the audit log (time, operator, action, before / after, whether the model track was visible);
* every change can be undone and redone (also after a restart: the stacks are rebuilt from the audit log);
* a span never crosses an acquisition gap; a manual pair refuses a partner that already belongs to a final event; the doctor's tags inside an
  accepted span are shown as covered (invalid) and come back when the span is revoked;
* "no label" never means "no seizure": ``seizure_status`` is ``none`` only after the person marked the review complete (no manual segment left without its end) and nothing is left uncertain.
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .doctor import DoctorLine, categories_of, category_counts, doctor_lines
from .rules import Candidate, default_rules, doctor_candidates, markers_from_log, upgrade_rules

TRACKS = ("doctor", "model", "manual", "final")
MODEL_AUTO_DEFAULTS = dict(enabled=False, threshold=0.9, min_channels=3, detector="")


class LabelError(ValueError):
    """A request the rules refuse; the message is shown to the person."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


TRACK_COLORS_AUTO = "#9c30e8"  # the model's labels, until the person gives one another colour
WAVE_CATEGORIES = ("onset", "end")  # the doctor marks drawn on the waveform by default: seizure starts and ends (the rest are in the list)


from .modality import norm as norm_modality  # noqa: E402


class LabelStore:
    def __init__(self, folder: str | Path, duration: float, doctor_log: list[dict] | None = None, coverage=None, rules: dict | None = None, grid: float = 0.0,
                 doctor_comments: list[dict] | None = None, modality: str = ""):
        """``modality``: what the events of this store are about ("" = the scalp EEG, as before; "seeg"): every final event the person makes carries it, so
        the events of the two branches can be told apart when they are put together (``PLAN_SEEG.md``: one label set, entries with their modality)."""
        self.modality = modality
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.duration = float(duration)
        self.coverage = [tuple(c) for c in (coverage or [(0.0, self.duration)])]
        self.grid = grid  # seconds; times are snapped to it (0 = off)
        self.operator = ""
        self._log = list(doctor_log or [])
        self._comments = list(doctor_comments or [])  # CMT comments as marks (see doctor.cmt_marks)
        self.model_candidates: list[Candidate] = []
        self.model_run: dict = {}
        path = self.dir / "labels.json"
        if path.exists():
            self.state = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.state = dict(version=1, rules=rules or default_rules(), drafts={}, decisions={}, finals={}, review=None,
                              settings=dict(blind=False, model_auto=dict(MODEL_AUTO_DEFAULTS)), counters=dict(draft=0, final=0))
        if rules is not None:
            self.state["rules"] = rules
        self.state["rules"] = upgrade_rules(self.state["rules"])  # (labels saved with older rules: the end words off / over, device lines never a marker)
        self.audit_path = self.dir / "audit.jsonl"
        self.seq = 0
        self._stack: list[dict] = []  # applied actions that can be undone
        self._redo: list[dict] = []
        self._load_audit()
        self._repair()
        self._doctor_cache: list[Candidate] | None = None
        self._lines_cache: list[DoctorLine] | None = None
        self.state.setdefault("view", dict(hidden_categories=None))  # display preference of the doctor marks (not a labelling decision: no audit entry)

    # ------------------------------------------------------------------ persistence
    def _save(self) -> None:
        tmp = self.dir / "labels.json.tmp"
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "labels.json")

    def _load_audit(self) -> None:
        if not self.audit_path.exists():
            return
        by_seq: dict[int, dict] = {}
        for line in self.audit_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            self.seq = max(self.seq, e["seq"])
            if e["action"] == "undo":
                t = by_seq[e["target"]]
                self._stack.remove(t)
                self._redo.append(t)
            elif e["action"] == "redo":
                t = by_seq[e["target"]]
                self._redo.remove(t)
                self._stack.append(t)
            elif e["action"] == "repair":  # (a clean-up of the file, not something to undo)
                continue
            else:
                by_seq[e["seq"]] = e
                self._stack.append(e)
                self._redo.clear()

    def _repair(self) -> None:
        """Decisions that point at nothing (an "accepted" whose final event is gone, or a decision on a manual draft that is gone) are removed and the clean-up is
        written to the audit log. (Undoing a segment once left its decision behind: the records page then said "judged" with no label in it.)"""
        drafts, finals = self.state.get("drafts", {}), self.state.get("finals", {})
        orphans = [cid for cid, d in self.state.get("decisions", {}).items()
                   if (d.get("verdict") == "accepted" and d.get("final") not in finals) or (str(cid).startswith("man-") and cid not in drafts)]
        if not orphans:
            return
        before = {cid: copy.deepcopy(self.state["decisions"][cid]) for cid in orphans}
        for cid in orphans:
            del self.state["decisions"][cid]
        self.seq += 1
        entry = dict(seq=self.seq, at=_now(), operator="eegstudio", action="repair", args=dict(decisions=orphans), summary=f"清理 {len(orphans)} 条没有对应标签的判读记录",
                     model_visible=not self.blind, before=dict(decisions=before), after=dict(decisions={c: None for c in orphans}))
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._save()

    def audit(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        return [json.loads(l) for l in self.audit_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    # ------------------------------------------------------------------ settings / helpers
    @property
    def rules(self) -> dict:
        return self.state["rules"]

    @property
    def blind(self) -> bool:
        return bool(self.state["settings"]["blind"])

    @property
    def model_auto(self) -> dict:
        return self.state["settings"]["model_auto"]

    def _need_operator(self) -> str:
        if not self.operator.strip():
            raise LabelError("需要操作者姓名")
        return self.operator.strip()

    def snap(self, t: float) -> float:
        return round(t / self.grid) * self.grid if self.grid else float(t)

    def _check_time(self, t: float, what: str) -> float:
        t = self.snap(float(t))
        if not any(a <= t <= b for a, b in self.coverage):
            raise LabelError(f"{what}不在采集范围内")
        return t

    def _check_span(self, start: float | None, end: float | None) -> tuple[float | None, float | None]:
        if start is None and end is None:
            raise LabelError("至少需要起点或终点")
        s = None if start is None else self._check_time(start, "起点")
        e = None if end is None else self._check_time(end, "终点")
        if s is not None and e is not None:
            if e <= s:
                raise LabelError("终点必须晚于起点")
            if not any(a <= s and e <= b for a, b in self.coverage):
                raise LabelError("不能跨越采集中断（停采空白）")
        return s, e

    # ------------------------------------------------------------------ candidates
    def doctor_candidates(self) -> list[Candidate]:
        if self._doctor_cache is None:
            self._doctor_cache = doctor_candidates(markers_from_log(self._log, self.rules), self.rules, self.coverage)
        return self._doctor_cache

    def set_doctor_log(self, log: list[dict]) -> None:
        self._log = list(log)
        self._doctor_cache = None
        self._lines_cache = None

    # ------------------------------------------------------------------ the doctor's marks (lines)
    def doctor_lines(self) -> list[DoctorLine]:
        if self._lines_cache is None:
            self._lines_cache = doctor_lines(self._log, self.rules, self._comments)
        return self._lines_cache

    def categories(self) -> list[dict]:
        """Categories with their count and whether they are shown (the person's choice, else the category default)."""
        hidden = self.state["view"].get("hidden_categories")
        counts = category_counts(self.doctor_lines())
        out = []
        for c in categories_of(self.rules):
            shown = (c["id"] not in hidden) if hidden is not None else not c.get("hidden", False)
            out.append(dict(id=c["id"], name=c["name"], color=c["color"], shown=shown, count=counts.get(c["id"], 0)))
        return out

    def set_category_shown(self, cid: str, shown: bool) -> None:
        cats = self.categories()
        if cid not in {c["id"] for c in cats}:
            raise LabelError("没有这个类别")
        hidden = {c["id"] for c in cats if not c["shown"]}
        (hidden.discard if shown else hidden.add)(cid)
        self.state["view"]["hidden_categories"] = sorted(hidden)
        self._save()

    # ------------------------------------------------------------------ which labels are on the waveform (the two columns of the marks page) and in what colour
    def _marks(self) -> dict:
        return self.state["view"].setdefault("marks", {})

    def mark_view(self, mid: str) -> dict:
        """The person's display choice for one label: ``show`` (True: put it in its column even if its category is hidden / it is below the threshold; False: take
        it out; absent: the default) and ``category`` (the category whose colour its line takes). Display only: not a decision, not audited."""
        return dict(self._marks().get(mid, {}))

    def set_mark_view(self, mid: str, show: bool | None = None, category: str | None = None) -> None:
        if category is not None and category != "" and category not in {c["id"] for c in categories_of(self.rules)}:
            raise LabelError("没有这个类别")
        row = self._marks().setdefault(mid, {})
        if show is not None:
            row["show"] = bool(show)
        if category is not None:
            if category == "":
                row.pop("category", None)
            else:
                row["category"] = category
        if not row:
            self._marks().pop(mid, None)
        self._save()

    def set_mark_role(self, mid: str, role: str) -> None:
        """The person says what a doctor mark is: "start" (a seizure start), "end" (a seizure end) or "none" (neither). Start and end marks are drawn on the
        waveform and listed with the model's labels; the rules' guess is only the default. Display only: not a decision, not audited."""
        if role not in ("start", "end", "none"):
            raise LabelError("只能设为开始、结束或无")
        line = next((d for d in self.doctor_lines() if d.id == mid), None)
        if line is None:
            raise LabelError("没有这个医生标记")
        row = self._marks().setdefault(mid, {})
        row.pop("show", None)
        want = {"start": "onset", "end": "end"}.get(role)
        if want is None:
            want = "other" if line.category in WAVE_CATEGORIES else None
        if want is None or want == line.category:
            row.pop("category", None)
        else:
            row["category"] = want
        if not row:
            self._marks().pop(mid, None)
        self._save()

    def role_of(self, d: DoctorLine, cols: dict | None = None) -> str:
        cat = self._category_of(d, cols if cols is not None else {c["id"]: c for c in self.categories()})
        return "start" if cat == "onset" else "end" if cat == "end" else "none"

    def _category_of(self, d: DoctorLine, cols: dict) -> str:
        """The category of a doctor line: the person's choice (the colour of its line) if any, else the one the rules gave it."""
        cat = self._marks().get(d.id, {}).get("category")
        return cat if cat in cols else d.category

    def _on_wave(self, d: DoctorLine, cols: dict) -> bool:
        """Is this doctor line drawn on the waveform? Only seizure starts and ends are (by the rules or because the person made it one), unless the person put a
        line there or took one away. Every line is in the list either way."""
        v = self._marks().get(d.id, {}).get("show")
        return self._category_of(d, cols) in WAVE_CATEGORIES if v is None else bool(v)

    def visible_lines(self) -> list[DoctorLine]:
        """The lines of the list: those whose category is ticked (a filter of the list only; the waveform follows ``_on_wave``)."""
        cols = {c["id"]: c for c in self.categories()}
        shown = {cid for cid, c in cols.items() if c["shown"]}
        return [d for d in self.doctor_lines() if self._category_of(d, cols) in shown]

    def wave_lines(self) -> list[DoctorLine]:
        cols = {c["id"]: c for c in self.categories()}
        return [d for d in self.doctor_lines() if self._on_wave(d, cols)]

    def _model_shown(self, cid: str) -> bool:
        return self._marks().get(cid, {}).get("show", True) is not False

    def auto_items(self) -> list[dict]:
        """The right column of the marks page: every label the model proposed (``onWave``: drawn on the waveform, unless the person took it away), time order."""
        cols = {c["id"]: c for c in self.categories()}
        out = []
        for c in self.model_candidates:
            if self.blind:
                continue
            it = self._item(c, None)
            it["onWave"] = self._model_shown(c.id)
            cat = self._marks().get(c.id, {}).get("category")
            if cat in cols:
                it.update(category=cat, color=cols[cat]["color"], categoryName=cols[cat]["name"])
            out.append(it)
        return sorted(out, key=lambda d: d["start"] if d["start"] is not None else d["end"])

    def all_items(self) -> list[dict]:
        """The table under the two columns: the doctor's seizure starts and ends (by the rules or as the person set them) and every label the model proposed,
        time order, with ``inTop``: is it drawn on the waveform."""
        cols = {c["id"]: c for c in self.categories()}
        out = []
        pairs = {c.id: c.end for c in self.doctor_candidates() if c.kind == "span"}  # an onset line that is paired with an end: where that seizure ends
        for d in self.doctor_lines():
            cat = self._category_of(d, cols)
            if cat not in WAVE_CATEGORIES:
                continue
            out.append(dict(id=d.id, source="doctor", start=d.time, end=None, text=d.text, category=cat, categoryName=cols[cat]["name"], color=cols[cat]["color"], score=None,
                            uncertain=d.uncertain, inTop=self._on_wave(d, cols), changed=cat != d.category, pair_end=pairs.get(d.id)))
        if not self.blind:
            for c in self.model_candidates:
                m = self._marks().get(c.id, {})
                cat = m.get("category") if m.get("category") in cols else ""
                out.append(dict(id=c.id, source="auto", start=c.start, end=c.end, text=c.text, category=cat, categoryName=cols[cat]["name"] if cat else "自动判别",
                                color=cols[cat]["color"] if cat else TRACK_COLORS_AUTO, score=c.score, uncertain=c.uncertain, inTop=self._model_shown(c.id), changed=bool(cat)))
        return sorted(out, key=lambda d: (d["start"] if d["start"] is not None else d["end"]))

    def candidate_for_line(self, line_id: str) -> str | None:
        """The doctor candidate a mark belongs to (the onset line is the candidate; the paired end line belongs to it), else None."""
        for c in self.doctor_candidates():
            if c.id == line_id or c.meta.get("end_marker") == line_id:
                return c.id
        return None

    def line_items(self, where: str = "list") -> list[dict]:
        """The doctor's marks as items: ``where`` = "list" (the categories ticked for the list) or "wave" (what is drawn on the waveform: seizure starts and ends,
        and whatever the person added). An onset / end line that belongs to a candidate carries that candidate's decision status."""
        cols = {c["id"]: c for c in self.categories()}
        cand_status = {}
        for c in self.doctor_candidates():
            st = "covered" if self.covered_by(c) else self.status_of(c.id)
            cand_status[c.id] = st
            if c.meta.get("end_marker"):
                cand_status[c.meta["end_marker"]] = st
        out = []
        for d in (self.wave_lines() if where == "wave" else self.visible_lines()):
            cat = self._category_of(d, cols)  # (the colour the person chose for this line: a category of the list)
            out.append(dict(id=d.id, track="doctor", kind="line", start=d.time, end=None, text=d.text, status=cand_status.get(d.id, "info"), score=None, uncertain=d.uncertain, badge="",
                            editable=False, category=cat, color=cols[cat]["color"], categoryName=cols[cat]["name"], candidate=d.id in cand_status, onWave=self._on_wave(d, cols),
                            role="start" if cat == "onset" else "end" if cat == "end" else "none"))
        return out

    def set_rules(self, rules: dict) -> None:
        """Refresh the doctor candidates with another rule set. Decisions and final events are kept (they are independent objects)."""
        self.state["rules"] = rules
        self._doctor_cache = None
        self._lines_cache = None
        self._save()

    def set_model_candidates(self, cands: list[Candidate], run: dict | None = None) -> None:
        self.model_candidates = list(cands)
        self.model_run = dict(run or {})

    def draft_candidates(self) -> list[Candidate]:
        return [Candidate(**{**d, "channels": tuple(d.get("channels", ()))}) for d in self.state["drafts"].values()]

    def all_candidates(self) -> list[Candidate]:
        return self.doctor_candidates() + (self.model_candidates if not self.blind else []) + self.draft_candidates()

    def candidate(self, cid: str) -> Candidate:
        for c in self.doctor_candidates() + self.model_candidates + self.draft_candidates():
            if c.id == cid:
                return c
        d = self.state["decisions"].get(cid)
        if d and d.get("candidate"):
            return Candidate(**{**d["candidate"], "channels": tuple(d["candidate"].get("channels", ()))})
        raise LabelError(f"没有这个候选：{cid}")

    def status_of(self, cid: str) -> str:
        d = self.state["decisions"].get(cid)
        return d["verdict"] if d else "pending"

    def covered_by(self, c: Candidate) -> str | None:
        """Final event whose span contains this candidate's time strictly inside (the doctor's tag inside an accepted span is invalid)."""
        for f in self.state["finals"].values():
            if f["start"] is not None and f["end"] is not None and c.id not in f["sources"] and f["start"] < c.time < f["end"]:
                return f["id"]
        return None

    # ------------------------------------------------------------------ the action wrapper (before/after snapshots, audit, stacks)
    def _slice(self, touch: dict) -> dict:
        out: dict = {}
        for key in ("drafts", "decisions", "finals"):
            if key in touch:
                out[key] = {i: copy.deepcopy(self.state[key].get(i)) for i in touch[key]}
        if touch.get("review"):
            out["review"] = copy.deepcopy(self.state["review"])
        if touch.get("settings"):
            out["settings"] = copy.deepcopy(self.state["settings"])
        return out

    def _put(self, sl: dict) -> None:
        for key in ("drafts", "decisions", "finals"):
            for i, v in sl.get(key, {}).items():
                if v is None:
                    self.state[key].pop(i, None)
                else:
                    self.state[key][i] = copy.deepcopy(v)
        if "review" in sl:
            self.state["review"] = copy.deepcopy(sl["review"])
        if "settings" in sl:
            self.state["settings"] = copy.deepcopy(sl["settings"])

    def _do(self, action: str, args: dict, touch: dict, fn, summary: str = "") -> object:
        who = self._need_operator()
        before = self._slice(touch)
        visible = not self.blind  # what the person saw when deciding (before this action may change it)
        result = fn()
        extra = result[1] if isinstance(result, tuple) else {}
        value = result[0] if isinstance(result, tuple) else result
        for key, ids in extra.items():  # ids created by the action: absent before
            before.setdefault(key, {}).update({i: None for i in ids if i not in before.get(key, {})})
            touch = {**touch, key: list(dict.fromkeys(list(touch.get(key, [])) + list(ids)))}
        after = self._slice(touch)
        self.seq += 1
        entry = dict(seq=self.seq, at=_now(), operator=who, action=action, args=args, summary=summary, model_visible=visible, before=before, after=after)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._stack.append(entry)
        self._redo.clear()
        self._save()
        return value

    def undo(self) -> str:
        who = self._need_operator()
        if not self._stack:
            raise LabelError("没有可撤销的操作")
        e = self._stack.pop()
        self._put(e["before"])
        self._redo.append(e)
        self.seq += 1
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(seq=self.seq, at=_now(), operator=who, action="undo", target=e["seq"], summary=f"撤销：{e['summary'] or e['action']}", model_visible=not self.blind), ensure_ascii=False) + "\n")
        self._save()
        return e["summary"] or e["action"]

    def redo(self) -> str:
        who = self._need_operator()
        if not self._redo:
            raise LabelError("没有可重做的操作")
        e = self._redo.pop()
        self._put(e["after"])
        self._stack.append(e)
        self.seq += 1
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(seq=self.seq, at=_now(), operator=who, action="redo", target=e["seq"], summary=f"重做：{e['summary'] or e['action']}", model_visible=not self.blind), ensure_ascii=False) + "\n")
        self._save()
        return e["summary"] or e["action"]

    @property
    def can_undo(self) -> bool:
        return bool(self._stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    # ------------------------------------------------------------------ the person's own drafts (manual track)
    def create_draft(self, start: float | None, end: float | None = None, text: str = "") -> str:
        s, e = self._check_span(start, end)

        def fn():
            self.state["counters"]["draft"] += 1
            cid = f"man-{self.state['counters']['draft']:04d}"
            self.state["drafts"][cid] = dict(id=cid, track="manual", start=s, end=e, text=text, uncertain=False, score=None, channels=[], meta=dict(by=self.operator.strip(), at=_now()))
            return cid, {"drafts": [cid]}

        return self._do("draft_create", dict(start=s, end=e, text=text), {}, fn, f"新建人工草稿 {self._fmt(s)}–{self._fmt(e)}")

    def edit_draft(self, cid: str, start: float | None, end: float | None) -> None:
        if cid not in self.state["drafts"]:
            raise LabelError("没有这个人工草稿")
        s, e = self._check_span(start, end)
        if self.status_of(cid) == "accepted":
            raise LabelError("该草稿已被接受为最终标签：请先撤销判读再修改，或直接修改最终事件")

        def fn():
            self.state["drafts"][cid].update(start=s, end=e)

        self._do("draft_edit", dict(id=cid, start=s, end=e), {"drafts": [cid]}, fn, f"修改人工草稿 {cid}")

    def delete_draft(self, cid: str) -> None:
        if cid not in self.state["drafts"]:
            raise LabelError("没有这个人工草稿")
        if self.status_of(cid) == "accepted":
            raise LabelError("该草稿已被接受为最终标签：请先撤销判读")

        def fn():
            del self.state["drafts"][cid]
            self.state["decisions"].pop(cid, None)

        self._do("draft_delete", dict(id=cid), {"drafts": [cid], "decisions": [cid]}, fn, f"删除人工草稿 {cid}")

    # ------------------------------------------------------------------ the person's segments ARE the final labels (one action each, undoable)
    def add_manual(self, start: float | None, end: float | None, text: str = "", draft: str | None = None) -> str:
        """A seizure segment the person marked: with both ends it is a final event at once (decision of a person); with one end only it stays an
        unfinished draft until the other end is given. ``draft``: an unfinished draft this completes. Returns the final event's id (or the draft's)."""
        s, e = self._check_span(start, end)
        if draft is not None and (draft not in self.state["drafts"] or self.status_of(draft) == "accepted"):
            raise LabelError("没有这个未完成的人工段")

        def fn():
            if draft is None:
                self.state["counters"]["draft"] += 1
                cid = f"man-{self.state['counters']['draft']:04d}"
                self.state["drafts"][cid] = dict(id=cid, track="manual", start=s, end=e, text=text, uncertain=False, score=None, channels=[], meta=dict(by=self.operator.strip(), at=_now()))
            else:
                cid = draft
                self.state["drafts"][cid].update(start=s, end=e)
            if s is None or e is None:
                return cid, {"drafts": [cid]}
            fid = self._new_final_id()
            self.state["finals"][fid] = dict(id=fid, start=s, end=e, kind="span", pairing="manual", decision_source="human", sources=[cid], note=text, by=self.operator.strip(),
                                             at=_now(), provenance=dict(track="manual", text=text), modality=self.modality)
            self.state["decisions"][cid] = dict(verdict="accepted", final=fid, by=self.operator.strip(), at=_now(), note=text, model_visible=not self.blind,
                                                candidate=dict(self.state["drafts"][cid], channels=[]))
            return fid, {"drafts": [cid], "finals": [fid], "decisions": [cid]}

        touch = {"drafts": [draft], "decisions": [draft]} if draft else {}
        return self._do("manual_add", dict(start=s, end=e, draft=draft), touch, fn, f"人工段 {self._fmt(s)}–{self._fmt(e)}")

    def remove_manual(self, cid: str) -> None:
        """Delete one of the person's segments: a final event (and the manual draft it came from; a doctor or model label it came from is simply not decided any
        more) or an unfinished draft. One action, undoable. The id of a manual draft that became a final event deletes that final event."""
        d = self.state["decisions"].get(cid)
        if cid in self.state["drafts"] and d and d.get("verdict") == "accepted" and d.get("final") in self.state["finals"]:
            cid = d["final"]
        if cid in self.state["finals"]:
            f = self.state["finals"][cid]
            drafts = [x for x in f["sources"] if x in self.state["drafts"]]

            def fn():
                for x in f["sources"]:
                    self.state["decisions"].pop(x, None)
                for x in drafts:
                    self.state["drafts"].pop(x, None)
                del self.state["finals"][cid]

            self._do("manual_remove", dict(final=cid), {"finals": [cid], "decisions": list(f["sources"]), "drafts": drafts}, fn, f"删除人工段 {self._fmt(f['start'])}–{self._fmt(f['end'])}")
        elif cid in self.state["drafts"]:
            self.delete_draft(cid)
        else:
            raise LabelError("没有这个人工段")

    def unfinished(self) -> list[Candidate]:
        """The person's segments that are not final yet: one end only, or a draft of an older version (both ends, never accepted)."""
        done = self._final_sources()
        return [c for c in self.draft_candidates() if c.id not in done]

    # ------------------------------------------------------------------ judgement
    def _new_final_id(self) -> str:
        self.state["counters"]["final"] += 1
        return f"fin-{self.state['counters']['final']:04d}"

    def _final_sources(self) -> set[str]:
        return {s for f in self.state["finals"].values() for s in f["sources"]}

    def accept(self, cid: str, start: float | None = None, end: float | None = None, note: str = "", *, _source: str = "human", _provenance: dict | None = None) -> str:
        """Make the candidate (optionally with the person's corrected boundaries) a final event."""
        c = self.candidate(cid)
        if self.status_of(cid) == "accepted" or cid in self._final_sources():
            raise LabelError("这个候选已经接受过：先撤销判读再重新判读")
        s, e = self._check_span(c.start if start is None else start, c.end if end is None else end)
        prov = _provenance if _provenance is not None else self._provenance(c)

        def fn():
            fid = self._new_final_id()
            who = self.operator.strip() if _source == "human" else _source
            self.state["finals"][fid] = dict(id=fid, start=s, end=e, kind="span" if s is not None and e is not None else "start" if s is not None else "end",
                                             pairing="unpaired" if s is None or e is None else "manual" if c.track == "manual" or c.end is None else "auto",
                                             decision_source=_source, sources=[cid], note=note, by=who, at=_now(), provenance=prov, modality=self.modality)
            self.state["decisions"][cid] = dict(verdict="accepted", final=fid, by=who, at=_now(), note=note, model_visible=not self.blind,
                                                candidate=asdict(c) if c.track != "doctor" else None)
            return fid, {"finals": [fid]}

        return self._do("accept" if _source == "human" else "accept_model_auto", dict(candidate=cid, start=s, end=e, note=note), {"decisions": [cid]}, fn,
                        f"接受 {cid} → 最终 {self._fmt(s)}–{self._fmt(e)}" + ("" if _source == "human" else "（模型自动判别）"))

    def reject(self, cid: str, note: str = "") -> None:
        self._decide(cid, "rejected", note)

    def mark_uncertain(self, cid: str, note: str = "") -> None:
        self._decide(cid, "uncertain", note)

    def _decide(self, cid: str, verdict: str, note: str) -> None:
        c = self.candidate(cid)
        if self.status_of(cid) == "accepted":
            raise LabelError("已接受的候选：请先撤销判读")

        def fn():
            self.state["decisions"][cid] = dict(verdict=verdict, final=None, by=self.operator.strip(), at=_now(), note=note, model_visible=not self.blind,
                                                candidate=asdict(c) if c.track != "doctor" else None)

        self._do("reject" if verdict == "rejected" else "uncertain", dict(candidate=cid, note=note), {"decisions": [cid]}, fn,
                 f"{'拒绝' if verdict == 'rejected' else '标为不确定'} {cid}")

    def reset(self, cid: str) -> None:
        """Back to pending (a rejected / uncertain candidate; an accepted one is revoked through its final event)."""
        d = self.state["decisions"].get(cid)
        if d is None:
            return
        if d["verdict"] == "accepted":
            return self.revoke(d["final"])

        def fn():
            del self.state["decisions"][cid]

        self._do("reset", dict(candidate=cid), {"decisions": [cid]}, fn, f"恢复为待判读 {cid}")

    def revoke(self, fid: str) -> None:
        """Remove a final event; its source candidates become pending again (and the doctor tags it covered reappear)."""
        f = self.state["finals"].get(fid)
        if f is None:
            raise LabelError("没有这个最终事件")

        def fn():
            for s in f["sources"]:
                self.state["decisions"].pop(s, None)
            del self.state["finals"][fid]

        self._do("revoke", dict(final=fid), {"finals": [fid], "decisions": list(f["sources"])}, fn, f"撤销最终事件 {fid}")

    def edit_final(self, fid: str, start: float | None, end: float | None) -> None:
        f = self.state["finals"].get(fid)
        if f is None:
            raise LabelError("没有这个最终事件")
        s, e = self._check_span(start, end)

        def fn():
            f2 = self.state["finals"][fid]
            f2.update(start=s, end=e, kind="span" if s is not None and e is not None else "start" if s is not None else "end", by=self.operator.strip(), at=_now())
            if f2["decision_source"] == "model_auto":  # a person changed it: now it is the person's decision
                f2["decision_source"] = "human"
                f2["provenance"] = dict(f2.get("provenance") or {}, edited_from_model_auto=True)

        self._do("edit_final", dict(final=fid, start=s, end=e), {"finals": [fid]}, fn, f"修改最终事件 {fid}")

    def set_event_contacts(self, fid: str, contacts: list[str]) -> None:
        """The contacts (or the electrode shaft) a final event is about: an event of the sEEG branch is modelled as modality + contacts. Undoable, in the audit trail."""
        if fid not in self.state["finals"]:
            raise LabelError("没有这个最终事件")
        cs = [str(c) for c in contacts]

        def fn():
            self.state["finals"][fid]["contacts"] = cs

        self._do("set_contacts", dict(final=fid, contacts=cs), {"finals": [fid]}, fn, f"最终事件 {fid} 的触点：{', '.join(cs) or '无'}")

    def set_event_modality(self, fid: str, modality: str) -> None:
        """What a final event is about: "eeg", "seeg" or "both" (an event that holds for the scalp and for the contacts of the same recording). Undoable, in the audit trail."""
        from .modality import MODALITIES, norm
        if fid not in self.state["finals"]:
            raise LabelError("没有这个最终事件")
        m = norm(modality)
        if m not in MODALITIES:
            raise LabelError(f"模态要是 {MODALITIES} 之一")
        old = self.state["finals"][fid].get("modality", "")

        def fn():
            self.state["finals"][fid]["modality"] = m

        if norm(old) == m and old:
            return
        self._do("set_modality", dict(final=fid, modality=m, was=old), {"finals": [fid]}, fn, f"最终事件 {fid} 是关于：{m}")

    def pair(self, start_id: str, end_id: str, note: str = "") -> str:
        """Explicitly pair a start candidate with an end candidate (the doctor's own pairing rule did not)."""
        a, b = self.candidate(start_id), self.candidate(end_id)
        if a.start is None:
            raise LabelError("需要一个起点标签")
        if a.end is not None:
            raise LabelError("这个起点已经配好了终点")
        if b.end is None or b.start is not None:
            raise LabelError("需要一个单独的终点标签")
        used = self._final_sources()
        if start_id in used or end_id in used or self.status_of(start_id) == "accepted" or self.status_of(end_id) == "accepted":
            raise LabelError("其中一个标签已有配对（属于一个最终事件）")
        s, e = self._check_span(a.start, b.end)

        def fn():
            fid = self._new_final_id()
            self.state["finals"][fid] = dict(id=fid, start=s, end=e, kind="span", pairing="manual", decision_source="human", sources=[start_id, end_id], note=note,
                                             by=self.operator.strip(), at=_now(), provenance=self._provenance(a), modality=self.modality)
            for cid, c in ((start_id, a), (end_id, b)):
                self.state["decisions"][cid] = dict(verdict="accepted", final=fid, by=self.operator.strip(), at=_now(), note=note, model_visible=not self.blind,
                                                    candidate=asdict(c) if c.track != "doctor" else None)
            return fid, {"finals": [fid]}

        return self._do("pair", dict(start=start_id, end=end_id), {"decisions": [start_id, end_id]}, fn, f"手动配对 {self._fmt(s)}–{self._fmt(e)}")

    def unpair(self, fid: str) -> list[str]:
        """Split a span into an explicit start-only and an explicit end-only final event (they stay unpaired when the rules are refreshed)."""
        f = self.state["finals"].get(fid)
        if f is None or f["kind"] != "span":
            raise LabelError("只有完整的起止事件可以取消配对")

        def fn():
            a, b = self._new_final_id(), self._new_final_id()
            old = self.state["finals"].pop(fid)
            base = dict(pairing="unpaired", decision_source=old["decision_source"], note=old["note"], by=self.operator.strip(), at=_now(), provenance=old.get("provenance"))
            self.state["finals"][a] = dict(base, id=a, start=old["start"], end=None, kind="start", sources=old["sources"][:1])
            self.state["finals"][b] = dict(base, id=b, start=None, end=old["end"], kind="end", sources=old["sources"][1:] or [])
            for s in old["sources"]:
                if s in self.state["decisions"]:
                    self.state["decisions"][s]["final"] = a if s == old["sources"][0] else b
            return [a, b], {"finals": [a, b]}

        return self._do("unpair", dict(final=fid), {"finals": [fid], "decisions": list(f["sources"])}, fn, f"取消配对 {fid}")

    def complete(self, fid: str, end: float) -> None:
        """Give a start-only final event its end (explicit completion)."""
        f = self.state["finals"].get(fid)
        if f is None or f["kind"] != "start":
            raise LabelError("只有单起点事件可以补充终点")
        s, e = self._check_span(f["start"], end)

        def fn():
            self.state["finals"][fid].update(end=e, kind="span", pairing="manual")

        self._do("complete", dict(final=fid, end=e), {"finals": [fid]}, fn, f"补充终点 {fid} → {self._fmt(e)}")

    def _provenance(self, c: Candidate) -> dict:
        p = dict(track=c.track, text=c.text)
        if c.track == "model":
            p.update(score=c.score, channels=list(c.channels), **{k: v for k, v in c.meta.items() if k in ("detector", "version", "threshold", "weights_hash")})
        return p

    # ------------------------------------------------------------------ project-level switches
    def set_blind(self, on: bool) -> None:
        def fn():
            self.state["settings"]["blind"] = bool(on)

        self._do("blind", dict(on=bool(on)), {"settings": True}, fn, "盲评模式开" if on else "显示模型轨道")

    def configure_model_auto(self, enabled: bool, threshold: float = 0.9, min_channels: int = 3, detector: str = "") -> None:
        if enabled and not (0.5 <= threshold <= 1.0):
            raise LabelError("模型自动判别的置信阈值应在 0.5–1.0 之间")

        def fn():
            self.state["settings"]["model_auto"] = dict(enabled=bool(enabled), threshold=float(threshold), min_channels=int(min_channels), detector=detector)

        self._do("model_auto_config", dict(enabled=enabled, threshold=threshold, min_channels=min_channels, detector=detector), {"settings": True}, fn,
                 "开启模型自动判别" if enabled else "关闭模型自动判别")

    def apply_model_auto(self) -> list[str]:
        """Accept pending model candidates that pass the project's strict criteria. Does nothing unless explicitly enabled; a person can override any of them."""
        cfg = self.model_auto
        if not cfg["enabled"]:
            return []
        made = []
        for c in self.model_candidates:
            if c.start is None or c.end is None or self.status_of(c.id) != "pending" or c.id in self._final_sources():
                continue
            if cfg["detector"] and c.meta.get("detector") != cfg["detector"]:
                continue
            if (c.score or 0) < cfg["threshold"] or len(c.channels) < cfg["min_channels"]:
                continue
            made.append(self.accept(c.id, note="模型自动判别", _source="model_auto", _provenance=dict(self._provenance(c), threshold=cfg["threshold"], min_channels=cfg["min_channels"])))
        return made

    # ------------------------------------------------------------------ review completion
    def pending(self) -> list[Candidate]:
        out = []
        for c in self.all_candidates():
            if self.status_of(c.id) == "pending" and self.covered_by(c) is None:
                out.append(c)
        return out

    def mark_review_complete(self, note: str = "") -> None:
        """The person has looked at the whole record. The doctor's and the model's labels are references (nothing to do with them); only a segment of the
        person's that still lacks its start or end blocks it."""
        pend = self.unfinished()
        if pend:
            raise LabelError(f"还有 {len(pend)} 个未完成的人工段（只有起点或终点，或旧版留下的草稿）：补上/保存起止或删掉，再标记审阅完成")

        def fn():
            self.state["review"] = dict(complete=True, by=self.operator.strip(), at=_now(), note=note)

        self._do("review_complete", dict(note=note), {"review": True}, fn, "标记审阅完成")

    def clear_review(self) -> None:
        def fn():
            self.state["review"] = None

        self._do("review_clear", {}, {"review": True}, fn, "取消审阅完成")

    @property
    def review_complete(self) -> bool:
        r = self.state["review"]
        return bool(r and r.get("complete"))

    def seizure_status(self) -> str:
        """``seizure`` (at least one final event) | ``none`` (review complete, nothing final, nothing left uncertain) | ``unknown`` (everything else)."""
        if any(f for f in self.state["finals"].values()):
            return "seizure"
        if self.review_complete and not any(d["verdict"] == "uncertain" for d in self.state["decisions"].values()):
            return "none"
        return "unknown"

    # ------------------------------------------------------------------ views
    @staticmethod
    def _fmt(t: float | None) -> str:
        if t is None:
            return "?"
        h, r = divmod(t, 3600)
        m, s = divmod(r, 60)
        return f"{int(h):02d}:{int(m):02d}:{s:04.1f}"

    def track_items(self, tracks=TRACKS, doctor_spans: bool = False) -> list[dict]:
        """Everything to draw on the waveform, per track. The doctor track is the marks that are drawn (vertical lines: seizure starts and ends unless the person
        chose otherwise); with ``doctor_spans`` also the doctor's start-end pairs as blocks, like the model's. Hidden: the model track in blind mode, and model
        labels the person took away."""
        out = list(self.line_items("wave")) if "doctor" in tracks else []
        if "doctor" in tracks and doctor_spans:
            out += [self._item(c, self.covered_by(c)) for c in self.doctor_candidates() if c.kind == "span"]
        rest = self.candidate_items(tuple(t for t in tracks if t not in ("doctor", "model")))
        out += rest
        if "model" in tracks:
            out += [i for i in self.auto_items() if i["onWave"]]
        if "final" in tracks:
            out += self.final_items()
        return sorted(out, key=lambda d: (d["start"] if d["start"] is not None else d["end"]))

    def candidate_items(self, tracks=("doctor", "model", "manual")) -> list[dict]:
        out = []
        if "doctor" in tracks:
            out += [self._item(c, self.covered_by(c)) for c in self.doctor_candidates()]
        if "model" in tracks and not self.blind:
            out += [self._item(c, None) for c in self.model_candidates]
        if "manual" in tracks:
            done = self._final_sources()
            out += [self._item(c, None, editable=True) for c in self.draft_candidates() if c.id not in done]
        return out

    def final_items(self) -> list[dict]:
        out = []
        for f in self.state["finals"].values():
            out.append(dict(id=f["id"], track="final", kind=f["kind"], start=f["start"], end=f["end"], text=f["note"] or f["provenance"].get("text", "") if f.get("provenance") else f["note"],
                            status="accepted", score=None, uncertain=False, badge="model_auto" if f["decision_source"] == "model_auto" else "", editable=True,
                            pairing=f["pairing"], by=f["by"], at=f["at"], sources=f["sources"], modality=norm_modality(f.get("modality")), contacts=list(f.get("contacts") or [])))
        return out

    def _item(self, c: Candidate, covered: str | None, editable: bool = False) -> dict:
        st = "covered" if covered else self.status_of(c.id)
        return dict(id=c.id, track=c.track, kind=c.kind, start=c.start, end=c.end, text=c.text, status=st, score=c.score, uncertain=c.uncertain, badge="", editable=editable,
                    channels=list(c.channels), covered_by=covered)

    def queue(self, tracks=("doctor", "model", "manual"), sort: str = "time", include_judged: bool = False) -> list[dict]:
        items = [i for i in self.candidate_items(tracks) if i["status"] in (("pending", "uncertain", "rejected", "accepted") if include_judged else ("pending", "uncertain"))]
        items.sort(key=lambda d: d["start"] if d["start"] is not None else d["end"])
        if sort == "score":
            items.sort(key=lambda i: -(i["score"] if i["score"] is not None else -1))
        return items

    def next_pending(self, t: float, direction: int = 1) -> dict | None:
        items = [i for i in self.queue() if i["status"] == "pending"]
        if direction >= 0:
            return next((i for i in items if (i["start"] if i["start"] is not None else i["end"]) > t + 1e-6), None)
        return next((i for i in reversed(items) if (i["start"] if i["start"] is not None else i["end"]) < t - 1e-6), None)

    def finals(self, branch: str = "") -> list[dict]:
        """The final events by time. ``branch`` ("eeg" | "seeg"): only those that are about that branch (or both): what a branch's view and export show of the shared label set."""
        from .modality import applies
        return sorted((f for f in self.state["finals"].values() if applies(f.get("modality"), branch)), key=lambda f: f["start"] if f["start"] is not None else f["end"])
