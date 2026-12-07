"""Qt side of the sEEG branch's step page: the generic step backend (``PrepBackend``) over the patient's session (``seeg.prep.SeegGroupSession``) and the sEEG cards
(``seeg.cards.SEEG``), plus what only this branch has: the two presets (causal / retrospective), step ①'s list of contacts and the records' own exceptions."""
from __future__ import annotations

from PyQt6.QtCore import pyqtProperty, pyqtSignal, pyqtSlot

from ..seeg import config as sc
from ..seeg.cards import SEEG
from ..seeg.process import PRESETS, causality
from .prep_backend import PrepBackend


class SeegPrepBackend(PrepBackend):
    seegChanged = pyqtSignal()  # (PyQt: a property's notify signal must be the class's own: it follows ``changed``)
    contactsChanged = pyqtSignal()  # step ①'s list, its confirmation or a record's exception changed: the contact table follows

    def __init__(self, group, operator: str = ""):
        super().__init__(group, operator, cs=SEEG)
        self.changed.connect(self.seegChanged)

    # ------------------------------------------------------------------ steps ① and ②: the lists, the records' exceptions
    LISTS = {"contacts.remove_corr": "corr", "contacts.remove_bad": "bad"}

    def _which(self) -> str:
        """The list a click from the contact table or the picture panel goes to: the step on screen (① or ②; any other step: ②'s)."""
        return "corr" if self._selected == "s_corr" else "bad"

    @pyqtSlot(str, str)
    def toggleChannel(self, key, name):
        """A click on a row of step ① or ②'s list (ticked = removed for the timeline)."""
        if self._running:
            return
        if key in self.LISTS and hasattr(self.session, "toggle_candidate"):
            try:
                self.session.toggle_candidate(name, self.LISTS[key])
                self._message = ""
            except ValueError as e:
                self._message = str(e)
            self._changed()
            self.contactsChanged.emit()
            return
        super().toggleChannel(key, name)

    @pyqtSlot(str, bool)
    def setProposed(self, name, on):
        """Put a contact on the list of the step on screen (① or ②) or take it off (the contact table's and the picture panel's buttons): in force when that step is
        confirmed."""
        if self._running or not hasattr(self.session, "proposed_removed"):
            return
        which = self._which()
        if (name in self.session.proposed_removed(which)) != bool(on):
            self.toggleChannel(f"contacts.remove_{which}", name)

    @pyqtProperty("QStringList", notify=seegChanged)
    def proposed(self):
        try:
            return list(self.session.proposed_removed())
        except Exception:  # pragma: no cover - a getter must not raise
            return []

    @pyqtProperty("QStringList", notify=seegChanged)
    def recordIds(self):
        return list(getattr(self.session, "ids", []))

    @pyqtProperty("QVariantList", notify=seegChanged)
    def exceptions(self):
        """[{record, contact, action}] of the records' own exceptions."""
        out = []
        for rid, ex in self.session.cfg["contacts"]["exceptions"].items():
            out += [dict(record=rid, contact=c, action=a) for a in ("keep", "remove") for c in ex.get(a, [])]
        return out

    @pyqtSlot(str, str, str)
    def setException(self, rid, contact, action):
        """``keep``: this record keeps a contact the timeline removes; ``remove``: only this record removes it; ``clear``."""
        if self._running:
            return
        try:
            self.session.set_exception(rid, contact, action)
            self._message = {"keep": f"{rid} 保留 {contact}（例外）", "remove": f"只在 {rid} 里去掉 {contact}（例外）", "clear": f"{rid} 的 {contact} 不再例外"}.get(action, "")
        except (KeyError, ValueError) as e:
            self._message = f"不能设例外：{e}"
        self._changed()
        self.contactsChanged.emit()

    @pyqtProperty("QVariantMap", notify=seegChanged)
    def badStats(self):
        """Step ②'s statistics over the patient's timeline (from the stored assessment; nothing is computed here): {rows: [{name, share, hardShare, reasons, perRecord:
        [{id, share}], candidate, ticked, byCorr}], text}. Rows: every contact with bad time, or ticked; the highest share first."""
        try:
            if self._running or not hasattr(self.session, "assessment"):
                return dict(rows=[], text="")
            a = self.session.assessment()
            if a is None:
                return dict(rows=[], text="还没有运行这一步的评估")
            from ..seeg.assess import REASON_TEXT
            ticked, by_corr = set(self.session.proposed_removed("bad")), set(self.session.proposed_removed("corr"))
            c = self.session.cfg["contacts"]
            rows = []
            for r in a["timeline"]["contacts"]:
                if r["share"] <= 0 and r["name"] not in ticked:
                    continue
                reasons = sorted(((k, v) for k, v in r.get("reasons", {}).items() if not k.startswith("_")), key=lambda kv: -kv[1])
                rows.append(dict(name=r["name"], share=round(100 * r["share"], 1), hardShare=round(100 * r["hard_share"], 1),
                                 reasons="、".join(f"{REASON_TEXT.get(k, k)} {v:.0f} s" for k, v in reasons[:3]),
                                 perRecord=[dict(id=k, share=round(100 * v, 1)) for k, v in r.get("per_record", {}).items()],
                                 candidate=bool(r["candidate"]), ticked=r["name"] in ticked, byCorr=r["name"] in by_corr))
            rows.sort(key=lambda x: -x["share"])
            n_c = sum(x["candidate"] for x in rows)
            text = (f"{len(rows)} 个触点有坏段；{n_c} 个超过阈值（坏时间 > {100 * c['bad_share_max']:.0f} % 或硬故障 > {100 * c['hard_share_max']:.0f} %）"
                    + ("；阈值自动勾选：开" if c.get("auto_bad") else ""))
            return dict(rows=rows, text=text)
        except Exception:  # pragma: no cover - a getter must not raise
            return dict(rows=[], text="")

    @pyqtSlot(str, result=bool)
    def confirmStep(self, name):
        ok = super().confirmStep(name)
        if ok and name in ("s_corr", "s_bad"):
            self.contactsChanged.emit()  # (the removals are in force now: every record's own decisions follow)
        return ok

    # ------------------------------------------------------------------ the presets (a set of defaults for causal or retrospective processing)
    @pyqtProperty("QVariantList", constant=True)
    def presets(self):
        return [dict(key=k, label=v["label"], text=v["text"]) for k, v in PRESETS.items()]

    @pyqtProperty(str, notify=seegChanged)
    def preset(self):
        return sc.preset_of(self.session.cfg) if self.session.records else ""

    @pyqtSlot(str)
    def applyPreset(self, name):
        if self._running or name not in PRESETS:
            return
        self.session.set_table(sc.apply_preset(self.session.cfg, name))
        self._param_errors.clear()
        self._message = f"已用“{PRESETS[name]['label']}”这套默认参数（滤波器、频带、采样率）；参考、HFO 开关、坏段的处理方法不变"
        self._changed()

    @pyqtProperty("QVariantList", notify=seegChanged)
    def causalityItems(self):
        tags = {"causal": "因果", "range": "范围事后定", "noncausal": "非因果", "note": "人工决定"}
        try:
            return [dict(i, tag=tags[i["kind"]]) for i in causality(sc.to_params(self.session.cfg))["items"]]
        except Exception:  # pragma: no cover - a getter must not raise
            return []
