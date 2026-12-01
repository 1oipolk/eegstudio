"""The label stores of all records on one timeline, as one (Qt-free).

Every record keeps its own ``LabelStore`` (its labels, decisions, audit log and undo history stay in its own work folder: a decision belongs to one record).
``GroupLabels`` shows them together in **timeline time** (seconds from the first sample of the first record, see ``viewer_core.timeline``) and routes every
action to the record it falls in, so the viewer can judge, draft, edit and jump across the whole timeline without "entering" a record.

Ids are ``"<record id>|<id in that record>"``. A span must lie inside one record (it is refused with a reason when it crosses a boundary or a gap). Undo / redo
follow the order of the person's actions across records (after a restart: the most recent action of any record first).
"""
from __future__ import annotations

import dataclasses

from .rules import Candidate
from .store import LabelError, LabelStore

SEP = "|"


def _shift(t, off):
    return None if t is None else t + off


class GroupLabels:
    def __init__(self, parts: list[tuple[object, LabelStore]]):
        """``parts``: (timeline segment, that record's store), in timeline order. A segment needs ``id``, ``offset``, ``duration`` (``viewer_core.timeline.Segment``)."""
        if not parts:
            raise ValueError("need at least one record")
        self.parts = list(parts)
        self._by = {seg.id: (seg, st) for seg, st in self.parts}
        self._undo: list[str] = []  # record ids of the actions taken in this session, latest last
        self._redo: list[str] = []

    # ------------------------------------------------------------------ routing
    def records(self) -> list[str]:
        return [seg.id for seg, _ in self.parts]

    def store_of(self, rid: str) -> LabelStore:
        return self._by[rid][1]

    def segment_of(self, rid: str):
        return self._by[rid][0]

    def _split(self, gid: str):
        rid, _, cid = str(gid).partition(SEP)
        if rid not in self._by or not cid:
            raise LabelError(f"没有这个候选：{gid}")
        seg, st = self._by[rid]
        return seg, st, cid

    def _at(self, t: float, what: str = "这一点"):
        """The record holding timeline time ``t``."""
        for seg, st in self.parts:
            if seg.offset <= t <= seg.offset + seg.duration:
                return seg, st
        raise LabelError(f"{what}落在记录之间的间隔里：请标在某个记录的信号上")

    def record_at(self, t: float) -> str | None:
        """The id of the record holding timeline time ``t`` (None in a gap)."""
        try:
            return self._at(t)[0].id
        except LabelError:
            return None

    @staticmethod
    def record_of(gid: str) -> str:
        return str(gid).partition(SEP)[0]

    def _span(self, s, e):
        """The record that holds the whole span (s and/or e may be None)."""
        if s is None and e is None:
            raise LabelError("至少需要起点或终点")
        if s is not None and e is not None:
            a, b = self._at(s, "起点"), self._at(e, "终点")
            if a[0].id != b[0].id:
                raise LabelError("一段标签不能跨记录边界（起点和终点在不同的记录里）")
            return a
        return self._at(s if s is not None else e, "起点" if s is not None else "终点")

    def _local(self, seg, t):
        return None if t is None else t - seg.offset

    def _gid(self, seg, cid):
        return None if cid is None else f"{seg.id}{SEP}{cid}"

    def _did(self, rid: str) -> None:
        self._undo.append(rid)
        self._redo.clear()

    def _item(self, seg, it: dict) -> dict:
        out = dict(it, id=self._gid(seg, it["id"]), start=_shift(it.get("start"), seg.offset), end=_shift(it.get("end"), seg.offset), record=seg.id)
        if it.get("pair_end") is not None:
            out["pair_end"] = _shift(it["pair_end"], seg.offset)
        if it.get("sources"):
            out["sources"] = [self._gid(seg, s) for s in it["sources"]]
        if it.get("covered_by"):
            out["covered_by"] = self._gid(seg, it["covered_by"])
        return out

    def _cand(self, seg, c: Candidate) -> Candidate:
        return dataclasses.replace(c, id=self._gid(seg, c.id), start=_shift(c.start, seg.offset), end=_shift(c.end, seg.offset))

    @staticmethod
    def _t(i):
        return i["start"] if i["start"] is not None else i["end"]

    def _merged(self, fn) -> list[dict]:
        out = []
        for seg, st in self.parts:
            out += [self._item(seg, i) for i in fn(st)]
        return sorted(out, key=self._t)

    # ------------------------------------------------------------------ settings shared by all records
    @property
    def operator(self) -> str:
        return self.parts[0][1].operator

    @operator.setter
    def operator(self, v: str) -> None:
        for _, st in self.parts:
            st.operator = v

    @property
    def blind(self) -> bool:
        return any(st.blind for _, st in self.parts)

    @property
    def model_auto(self) -> dict:
        return self.parts[0][1].model_auto

    @property
    def review_complete(self) -> bool:
        return all(st.review_complete for _, st in self.parts)

    def review_counts(self) -> tuple[int, int]:
        return sum(st.review_complete for _, st in self.parts), len(self.parts)

    # ------------------------------------------------------------------ views
    def categories(self) -> list[dict]:
        """The categories (of the first record's rules; every record starts with the same ones), counts summed over all records."""
        first = self.parts[0][1].categories()
        counts = {}
        for _, st in self.parts[1:]:
            for c in st.categories():
                counts[c["id"]] = counts.get(c["id"], 0) + c["count"]
        return [dict(c, count=c["count"] + counts.get(c["id"], 0)) for c in first]

    def line_items(self, where: str = "list") -> list[dict]:
        return self._merged(lambda st: st.line_items(where))

    def auto_items(self) -> list[dict]:
        return self._merged(lambda st: st.auto_items())

    def all_items(self) -> list[dict]:
        return self._merged(lambda st: st.all_items())

    def track_items(self, tracks=("doctor", "model", "manual", "final"), doctor_spans: bool = False) -> list[dict]:
        return self._merged(lambda st: st.track_items(tracks, doctor_spans=doctor_spans))

    def candidate_items(self, tracks=("doctor", "model", "manual")) -> list[dict]:
        return self._merged(lambda st: st.candidate_items(tracks))

    def final_items(self) -> list[dict]:
        return self._merged(lambda st: st.final_items())

    def finals(self) -> list[dict]:
        """The final events of every record (as stored, in timeline time, ids with the record), time order."""
        return self._merged(lambda st: st.finals())

    def queue(self, tracks=("doctor", "model", "manual"), sort: str = "time", include_judged: bool = False) -> list[dict]:
        items = self._merged(lambda st: st.queue(tracks, "time", include_judged))
        if sort == "score":
            items.sort(key=lambda i: -(i["score"] if i["score"] is not None else -1))
        return items

    def next_pending(self, t: float, direction: int = 1) -> dict | None:
        items = [i for i in self.queue() if i["status"] == "pending"]
        if direction >= 0:
            return next((i for i in items if self._t(i) > t + 1e-6), None)
        return next((i for i in reversed(items) if self._t(i) < t - 1e-6), None)

    def pending(self) -> list[Candidate]:
        out = []
        for seg, st in self.parts:
            out += [self._cand(seg, c) for c in st.pending()]
        return out

    def seizure_status(self) -> str:
        """``seizure`` if any record has a final event; ``none`` only if every record is ``none`` (reviewed completely); else ``unknown``."""
        sts = [st.seizure_status() for _, st in self.parts]
        if "seizure" in sts:
            return "seizure"
        return "none" if all(s == "none" for s in sts) else "unknown"

    def audit(self) -> list[dict]:
        out = []
        for seg, st in self.parts:
            out += [dict(e, record=seg.id) for e in st.audit()]
        return sorted(out, key=lambda e: (e.get("at", ""), e.get("seq", 0)))

    @property
    def model_candidates(self) -> list[Candidate]:
        out = []
        for seg, st in self.parts:
            out += [self._cand(seg, c) for c in st.model_candidates]
        return out

    def set_model_candidates(self, rid: str, cands: list[Candidate], run: dict | None = None) -> None:
        self.store_of(rid).set_model_candidates(cands, run)

    # ------------------------------------------------------------------ one label
    def candidate(self, gid: str) -> Candidate:
        seg, st, cid = self._split(gid)
        return self._cand(seg, st.candidate(cid))

    def status_of(self, gid: str) -> str:
        try:
            seg, st, cid = self._split(gid)
        except LabelError:
            return "pending"
        return st.status_of(cid)

    def is_final(self, gid: str) -> bool:
        try:
            _, st, cid = self._split(gid)
        except LabelError:
            return False
        return cid in st.state["finals"]

    def is_draft(self, gid: str) -> bool:
        try:
            _, st, cid = self._split(gid)
        except LabelError:
            return False
        return cid in st.state["drafts"]

    def candidate_for_line(self, gid: str) -> str | None:
        try:
            seg, st, cid = self._split(gid)
        except LabelError:
            return None
        return self._gid(seg, st.candidate_for_line(cid))

    def draft_candidates(self) -> list[Candidate]:
        out = []
        for seg, st in self.parts:
            out += [self._cand(seg, c) for c in st.draft_candidates()]
        return out

    def all_candidates(self) -> list[Candidate]:
        out = []
        for seg, st in self.parts:
            out += [self._cand(seg, c) for c in st.all_candidates()]
        return out

    # ------------------------------------------------------------------ display choices (not decisions)
    def set_category_shown(self, cat: str, shown: bool) -> None:
        for _, st in self.parts:
            st.set_category_shown(cat, shown)

    def set_mark_view(self, gid: str, show: bool | None = None, category: str | None = None) -> None:
        _, st, cid = self._split(gid)
        st.set_mark_view(cid, show=show, category=category)

    def set_mark_role(self, gid: str, role: str) -> None:
        _, st, cid = self._split(gid)
        st.set_mark_role(cid, role)

    # ------------------------------------------------------------------ the judging page: references (doctor / model) and the person's segments (final)
    def reference_items(self) -> list[dict]:
        """What the doctor and the model say, to look at (nothing to do with them): the doctor's seizure starts / ends and the model's labels."""
        return [i for i in self.all_items()]

    def manual_items(self) -> list[dict]:
        """The person's segments, which ARE the final labels: the final events and the unfinished drafts (one end only)."""
        out = self.final_items()
        for seg, st in self.parts:
            done = st._final_sources()
            out += [self._item(seg, st._item(c, None, editable=True)) for c in st.draft_candidates() if c.id not in done]
        return sorted(out, key=self._t)

    def unfinished(self) -> list[Candidate]:
        out = []
        for seg, st in self.parts:
            out += [self._cand(seg, c) for c in st.unfinished()]
        return out

    def add_manual(self, start: float | None, end: float | None, text: str = "", draft: str | None = None) -> str:
        """A segment of the person's at timeline times (``draft``: the unfinished one this completes); final at once when both ends are given."""
        if draft is not None:
            seg, st, cid = self._split(draft)
            if not (seg.offset <= (start if start is not None else end) <= seg.offset + seg.duration) or (end is not None and not (seg.offset <= end <= seg.offset + seg.duration)):
                raise LabelError("一段标签不能跨记录边界（起点和终点在不同的记录里）")
        else:
            seg, st = self._span(start, end)
            cid = None
        out = st.add_manual(self._local(seg, start), self._local(seg, end), text, draft=cid)
        self._did(seg.id)
        return self._gid(seg, out)

    def remove_manual(self, gid: str) -> None:
        seg, st, cid = self._split(gid)
        st.remove_manual(cid)
        self._did(seg.id)

    # ------------------------------------------------------------------ actions (each goes to the record it belongs to)
    def create_draft(self, start: float | None, end: float | None = None, text: str = "") -> str:
        seg, st = self._span(start, end)
        cid = st.create_draft(self._local(seg, start), self._local(seg, end), text)
        self._did(seg.id)
        return self._gid(seg, cid)

    def edit_draft(self, gid: str, start: float | None, end: float | None) -> None:
        seg, st, cid = self._split(gid)
        st.edit_draft(cid, self._local(seg, start), self._local(seg, end))
        self._did(seg.id)

    def delete_draft(self, gid: str) -> None:
        seg, st, cid = self._split(gid)
        st.delete_draft(cid)
        self._did(seg.id)

    def accept(self, gid: str, start: float | None = None, end: float | None = None, note: str = "") -> str:
        seg, st, cid = self._split(gid)
        fid = st.accept(cid, self._local(seg, start), self._local(seg, end), note)
        self._did(seg.id)
        return self._gid(seg, fid)

    def reject(self, gid: str, note: str = "") -> None:
        seg, st, cid = self._split(gid)
        st.reject(cid, note)
        self._did(seg.id)

    def mark_uncertain(self, gid: str, note: str = "") -> None:
        seg, st, cid = self._split(gid)
        st.mark_uncertain(cid, note)
        self._did(seg.id)

    def reset(self, gid: str) -> None:
        seg, st, cid = self._split(gid)
        st.reset(cid)
        self._did(seg.id)

    def revoke(self, gid: str) -> None:
        seg, st, cid = self._split(gid)
        st.revoke(cid)
        self._did(seg.id)

    def set_event_modality(self, gid: str, modality: str) -> None:
        """What a final event is about (eeg | seeg | both): the store of the record it lies in changes it."""
        seg, st, cid = self._split(gid)
        st.set_event_modality(cid, modality)
        self._did(seg.id)

    def edit_final(self, gid: str, start: float | None, end: float | None) -> None:
        seg, st, cid = self._split(gid)
        st.edit_final(cid, self._local(seg, start), self._local(seg, end))
        self._did(seg.id)

    def complete(self, gid: str, end: float) -> None:
        seg, st, cid = self._split(gid)
        st.complete(cid, self._local(seg, end))
        self._did(seg.id)

    def pair(self, start_gid: str, end_gid: str, note: str = "") -> str:
        sa, st, a = self._split(start_gid)
        sb, _, b = self._split(end_gid)
        if sa.id != sb.id:
            raise LabelError("起点和终点在不同的记录里：不能配对")
        fid = st.pair(a, b, note)
        self._did(sa.id)
        return self._gid(sa, fid)

    def unpair(self, gid: str) -> list[str]:
        seg, st, cid = self._split(gid)
        out = [self._gid(seg, f) for f in st.unpair(cid)]
        self._did(seg.id)
        return out

    # ------------------------------------------------------------------ switches for all records (each record audits its own)
    def set_blind(self, on: bool) -> None:
        for seg, st in self.parts:
            if st.blind != bool(on):
                st.set_blind(on)
                self._did(seg.id)

    def configure_model_auto(self, enabled: bool, threshold: float = 0.9, min_channels: int = 3, detector: str = "") -> None:
        for seg, st in self.parts:
            st.configure_model_auto(enabled, threshold, min_channels, detector)
            self._did(seg.id)

    def apply_model_auto(self) -> list[str]:
        made = []
        for seg, st in self.parts:
            got = st.apply_model_auto()
            made += [self._gid(seg, f) for f in got]
            self._undo += [seg.id] * len(got)
        return made

    def mark_review_complete(self, note: str = "") -> None:
        """Every record is marked reviewed (refused, with the number left, while any record still has a segment of the person's with one end only)."""
        left = []
        for seg, st in self.parts:
            pend = st.unfinished()
            if pend:
                left.append(f"{seg.id} {len(pend)} 个")
        if left:
            raise LabelError("还有只有起点或终点的人工段，不能标记审阅完成：" + "，".join(left[:6]) + ("…" if len(left) > 6 else ""))
        for seg, st in self.parts:
            if not st.review_complete:
                st.mark_review_complete(note)
                self._did(seg.id)

    def clear_review(self) -> None:
        for seg, st in self.parts:
            if st.state["review"] is not None:
                st.clear_review()
                self._did(seg.id)

    # ------------------------------------------------------------------ undo / redo across records
    @property
    def can_undo(self) -> bool:
        return any(st.can_undo for _, st in self.parts)

    @property
    def can_redo(self) -> bool:
        return any(st.can_redo for _, st in self.parts)

    def _latest(self, attr: str) -> str | None:
        """The record whose latest entry (undo stack / redo stack) is the most recent: used when this session has no order of its own (after a restart)."""
        best, rid = None, None
        for seg, st in self.parts:
            stack = getattr(st, attr)
            if stack and (best is None or stack[-1].get("at", "") >= best):
                best, rid = stack[-1].get("at", ""), seg.id
        return rid

    def undo(self) -> str:
        while self._undo and not self.store_of(self._undo[-1]).can_undo:
            self._undo.pop()
        rid = self._undo.pop() if self._undo else self._latest("_stack")
        if rid is None:
            raise LabelError("没有可撤销的操作")
        what = self.store_of(rid).undo()
        self._redo.append(rid)
        return f"{what}（{rid}）" if len(self.parts) > 1 else what

    def redo(self) -> str:
        while self._redo and not self.store_of(self._redo[-1]).can_redo:
            self._redo.pop()
        rid = self._redo.pop() if self._redo else self._latest("_redo")
        if rid is None:
            raise LabelError("没有可重做的操作")
        what = self.store_of(rid).redo()
        self._undo.append(rid)
        return f"{what}（{rid}）" if len(self.parts) > 1 else what
