"""Qt side of the preprocessing page: exposes the step cards (key parameters, folded advanced ones, manual-check items), validation,
and runs the pipeline on a worker thread with progress and cancel. The steps are a ``pipeline.cards.CardSet`` (the EEG branch's by default; the sEEG branch
has its own, ``seeg/cards.py``, with a session that speaks the same protocol)."""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtProperty, pyqtSignal, pyqtSlot

from ..pipeline import cards as cd
from ..pipeline.session import Cancelled, PrepSession

CHOICE_LABELS = cd.CHOICE_LABELS  # (kept for older imports)
STATE_TEXT = {"none": "尚无处理结果", "fresh": "结果与当前参数一致", "stale": "参数已修改，结果已过期（需重新运行）"}


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()
    work_done = pyqtSignal(object)  # the working preview state is ready (or could not be made)


class _Run(QRunnable):
    """The whole run, or (``card``) the run up to one step."""

    def __init__(self, session: PrepSession, signals: _Signals, flag, card: str = ""):
        super().__init__()
        self.session, self.signals, self.flag, self.card = session, signals, flag, card

    def run(self):
        try:
            progress, cancelled = (lambda f, label: self.signals.progress.emit(float(f), label)), (lambda: self.flag["cancel"])
            info = self.session.run_step(self.card, progress=progress, cancelled=cancelled) if self.card else self.session.run(progress=progress, cancelled=cancelled)
            self.signals.done.emit(info)
        except Cancelled:
            self.signals.cancelled.emit()
        except Exception as e:  # shown on the page
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class _Work(QRunnable):
    """Make the working state current (quality check, ASR calibration): ``allow_qc`` False is the quiet refresh after a parameter edit."""

    def __init__(self, session: PrepSession, signals: _Signals, flag, card: str, enter: bool, allow_qc: bool):
        super().__init__()
        self.session, self.signals, self.flag, self.card, self.enter, self.allow_qc = session, signals, flag, card, enter, allow_qc

    def run(self):
        info = dict(card=self.card, enter=self.enter, ready=False, error="", cancelled=False)
        try:
            info["ready"] = self.session.ensure_working(progress=(lambda f, label: self.signals.progress.emit(float(f), label)) if self.allow_qc else None,
                                                        cancelled=lambda: self.flag["cancel"], allow_qc=self.allow_qc)
        except Cancelled:
            info["cancelled"] = True
        except Exception as e:
            info["error"] = f"{type(e).__name__}: {e}"
        self.signals.work_done.emit(info)


class PrepBackend(QObject):
    changed = pyqtSignal()
    operatorChanged = pyqtSignal()
    operatorNeeded = pyqtSignal()  # a confirmation wants the operator's name and there is none: the window points at the field
    resultReady = pyqtSignal()
    compareRequested = pyqtSignal(str)
    progressChanged = pyqtSignal()  # separate from ``changed``: a progress tick must not rebuild every step chip and parameter row
    workingReady = pyqtSignal(str, bool)  # (snapshot key of the step, enter): the working preview can be shown / refreshed
    aboutToRun = pyqtSignal()  # a run (or a run up to a step) is about to start: whoever maps stored results lets go of them first (Windows cannot replace mapped files)
    scanRequested = pyqtSignal()  # "scan every record now" (the detector runs in the labelling page's worker; its progress is shown here too)

    # ------------------------------------------------------------------ S8: the automatic detection (a setting of the work folder)
    detectChanged = pyqtSignal()  # the model / its input changed here: the labelling page follows
    DETECT_DEFAULTS = dict(auto=True, detectors=["EventNet"], source="raw")
    DETECT_SOURCES = {"raw": "原始＋模型自己的预处理（推荐）", "final": "最终信号 S7"}

    def _detect_path(self):
        d = getattr(self.session, "dir", None) or getattr(self.session, "work_dir", None)
        return None if d is None else Path(d) / "detect.json"

    def detect_settings(self) -> dict:
        """S8: ``auto`` (scan every record after a run), ``detectors`` (the models it runs, one or several of EventNet | DINO-EEG), ``source`` ("raw": the record with the
        first-round masks, each model doing its own preprocessing, the default | "final": the final signal S7 with the final masks). A file of before there were several
        models has ``detector``: that one model."""
        from ..detectors import registry
        p = self._detect_path()
        out = dict(self.DETECT_DEFAULTS)
        try:
            if p is not None and p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                out.update({k: v for k, v in d.items() if k in out})
                if "detectors" not in d and d.get("detector"):
                    out["detectors"] = [d["detector"]]
        except (OSError, ValueError):
            pass
        out["detectors"] = [n for n in registry.NAMES if n in out["detectors"]] or list(self.DETECT_DEFAULTS["detectors"])
        return out

    def _save_detect(self, **kw) -> None:
        p = self._detect_path()
        if p is None:
            return
        d = dict(self.detect_settings(), **kw)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self._message = f"保存失败：{e}"
        self.changed.emit()

    @pyqtProperty(bool, notify=changed)
    def autoDetect(self):
        """Scan every record with the detector when a run has finished (on unless the person turned it off)."""
        return bool(self.detect_settings()["auto"])

    @pyqtSlot(bool)
    def setAutoDetect(self, on):
        self._save_detect(auto=bool(on))

    @pyqtProperty("QVariantMap", notify=changed)
    def detect(self):
        d = self.detect_settings()
        from ..detectors import registry
        problem = ""
        try:
            rows = self.session.final_rows()
            problem = next((f"{n}：{p}" if len(d["detectors"]) > 1 else p for n in d["detectors"] for p in [registry.final_problem(n, rows)] if p), "")  # (a bipolar table: the final signal is pairs)
        except Exception:  # pragma: no cover - defensive (a getter's data path)
            problem = ""
        return dict(d, finalProblem=problem, names=list(registry.NAMES), texts=registry.display_names(), sources=[dict(id=k, name=v) for k, v in self.DETECT_SOURCES.items()],
                    sourceIndex=list(self.DETECT_SOURCES).index(d["source"]) if d["source"] in self.DETECT_SOURCES else 0)

    @pyqtSlot(str, str)
    def setDetectOption(self, key, value):
        """The S8 card: "source", or "detector" (that one model only)."""
        from ..detectors import registry
        if key == "detector" and value in registry.NAMES:
            self.set_detectors([value])
        elif key == "source" and value in self.DETECT_SOURCES and self.detect_settings().get("source") != value:
            self._save_detect(source=value)
            self.detectChanged.emit()

    def set_detectors(self, names: list[str]) -> None:
        """The models S8 runs (at least one; in the order of the models)."""
        from ..detectors import registry
        new = [n for n in registry.NAMES if n in names]
        if new and new != self.detect_settings()["detectors"]:
            self._save_detect(detectors=new)
            self.detectChanged.emit()

    @pyqtSlot(str, bool)
    def setDetectorOn(self, name, on):
        """A check box of the S8 card: a model is run, or not (the last one cannot be switched off)."""
        now = self.detect_settings()["detectors"]
        self.set_detectors([n for n in now if n != name] + ([name] if on else []))

    @pyqtSlot()
    def scanNow(self):
        d = self.detect
        if d["source"] == "final" and d["finalProblem"]:
            self._message = d["finalProblem"]
            self.changed.emit()
            return
        self.scanRequested.emit()

    def __init__(self, session: PrepSession, operator: str = "", cs: cd.CardSet | None = None):
        super().__init__()
        self.session = session
        self.cs = cs or cd.EEG
        self._operator = operator
        self._running = False
        self._run_card = ""  # the step a running "run up to this step" is for ("" = the whole run)
        self._progress, self._label = 0.0, ""
        self._message = ""
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._sig.cancelled.connect(self._on_cancelled)
        self._sig.work_done.connect(self._on_work_done)
        self._selected = self.cs.first
        self._queued = ""  # a preview asked for while the quiet refresh was still running
        self._work_active = False  # the viewer shows the working preview (not a stored result)
        self._working = ""  # "" | "preview" (a worker is making the working state)
        self._work_key = ""
        self._timer = QTimer(self)  # parameter edits refresh the working preview once they stop
        self._timer.setSingleShot(True)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._refresh_working)
        self._flag = {"cancel": False}
        self._param_errors: dict[str, str] = {}
        self._snap: dict = dict(cards=[], issues=[], can_run=False, state="none", pending=0, work=dict(qc="none", asr="off", ready=False), reviewed=0)
        self._refresh()

    def _refresh(self) -> None:
        """Recompute what the page shows from the session (never while a run is writing; on any error keep the previous picture)."""
        if self._running:
            return
        try:
            issues = self.session.issues()
            items = self.session.items()
            by = self.cs.by_name
            self._snap = dict(cards=[self._card_dict(c, issues, items) for c in self.cs.cards],
                              issues=[dict(level=i.level, card=by[i.card].title if i.card in by else i.card, text=i.text) for i in issues],
                              can_run=not cd.has_errors(issues), state=self.session.state(), pending=self.session.pending(),
                              work=self.session.work_status(), counts=self.session.counts() if hasattr(self.session, "counts") else None,
                              reviewed=sum(1 for c in self.cs.cards if self.session.step_confirmation(c.name) is not None))
            self._snap["locked"] = self._locked_stages()
        except Exception as e:  # pragma: no cover - defensive
            self._message = f"读取状态失败：{type(e).__name__}: {e}"

    def _locked_stages(self) -> list[str]:
        if not self._work_active:
            return []
        cs = self._snap["cards"]
        sel = next((i for i, c in enumerate(cs) if c["name"] == self._selected), 0)
        frontier = next((i for i, c in enumerate(cs) if c["enabled"] and not c["confirmed"]), len(cs))
        reach = max(sel, frontier)
        out = [c["snapshot"] for i, c in enumerate(cs) if i > reach and c["enabled"] and c["snapshot"] not in self.cs.never_locked]
        return out + [k for s in out for k in getattr(self.cs, "companions", {}).get(s, ())]

    def external_change(self) -> None:
        """Something outside the page changed what the preview depends on (a stretch marked bad in the viewer): refresh the status and the preview."""
        self._changed()

    def _changed(self) -> None:
        self._refresh()
        self.changed.emit()
        if self._work_active:
            self._timer.start()

    # ------------------------------------------------------------------ properties
    def _card_dict(self, card: cd.Card, issues, items) -> dict:
        cfg = self.session.cfg
        mine = [i for i in issues if i.card == card.name]
        its = [i for i in items if i["card"] == card.name]
        params = self.cs.card_values(cfg, card.name)
        for p in params:
            p["error"] = self._param_errors.get(p["key"], "")
            self.cs.decorate(p, self.session)
            if p["kind"] == "choice":
                p["choiceLabels"] = [self.cs.choice_label(p["key"], c) for c in p["choices"]]
                p["currentIndex"] = max(0, [str(c) for c in p["choices"]].index(str(p["value"]))) if str(p["value"]) in [str(c) for c in p["choices"]] else 0
        pending = sum(1 for i in its if i["needs"])
        level = "error" if any(i.level == "error" for i in mine) else "pending" if pending else "ok" if its else "none"
        conf = self.session.step_confirmation(card.name)
        ran = self.session.stage_state(card.name)
        counts = self.session.stage_counts(card.name)
        ran_text = {"ran": f"已运行（{counts['ran']}/{counts['total']} 个记录）", "stale": f"参数或数据变了，需要重新运行（{counts['ran']}/{counts['total']} 个记录是新的）",
                    "none": "未运行"}[ran]
        return dict(name=card.name, title=card.title, short=card.title.split(" ", 1)[-1], ranState=ran, ranText=ran_text, confirmed=conf is not None, confirmedBy="" if conf is None else conf["by"],
                    confirmedAt="" if conf is None else conf["at"][:16].replace("T", " "), summary=card.summary, snapshot=card.snapshot, hasSwitch=self.cs.has_switch(card), parts=self.cs.part_values(cfg, card.name), enabled=self.cs.is_enabled(cfg, card.name),
                    runLabel=self.cs.run_label(card.name),
                    key=[p for p in params if not p["advanced"]], advanced=[p for p in params if p["advanced"]],
                    issues=[dict(level=i.level, text=i.text) for i in mine], items=its, pending=pending, level=level)

    @pyqtProperty("QVariantList", notify=changed)
    def cards(self):
        return self._snap["cards"]

    @pyqtProperty(str, notify=changed)
    def selected(self):
        return self._selected

    @pyqtProperty(bool, notify=changed)
    def workActive(self):
        return self._work_active

    @pyqtProperty(bool, notify=changed)
    def previewing(self):
        """A preview the person asked for is being made (the quiet refresh after an edit is not shown: it must not take the button away)."""
        return self._working == "preview"

    @pyqtProperty(int, notify=changed)
    def reviewed(self):
        return self._snap["reviewed"]

    @pyqtProperty(int, notify=changed)
    def stepCount(self):
        return len(self.cs.cards)

    @pyqtProperty(str, notify=changed)
    def workText(self):
        return self.cs.work_text(self._snap["work"])

    @pyqtProperty("QVariantList", notify=changed)
    def issues(self):
        return self._snap["issues"]

    @pyqtProperty(bool, notify=changed)
    def canRun(self):
        return not self._running and self._snap["can_run"]

    @pyqtProperty(bool, notify=changed)
    def running(self):
        return self._running

    @pyqtProperty(float, notify=progressChanged)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=progressChanged)
    def progressLabel(self):
        return self._label

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(str, notify=changed)
    def state(self):
        return self._snap["state"]

    @pyqtProperty(str, notify=changed)
    def stateText(self):
        c = self._snap.get("counts")
        if c and c["total"] > 1 and self._snap["state"] != "none":
            return f"{c['fresh']} / {c['total']} 个记录已用当前参数处理" + ("" if self._snap["state"] == "fresh" else "（其余需要处理）")
        return STATE_TEXT[self._snap["state"]]

    @pyqtProperty("QStringList", notify=changed)
    def lockedStages(self):
        """Stages of the viewer that do not exist yet while working step by step: those of the steps after the one being looked at (and after the first unconfirmed one)."""
        return list(self._snap.get("locked", []))

    @pyqtProperty(int, notify=changed)
    def pending(self):
        return self._snap["pending"]

    @pyqtProperty("QStringList", constant=True)
    def orderLabels(self):
        return list(self.cs.orders)

    @pyqtProperty(int, notify=changed)
    def orderIndex(self):
        label = self.cs.order_label(self.session.cfg)
        return list(self.cs.orders).index(label) if label in self.cs.orders else 0

    @pyqtProperty(str, notify=changed)
    def recordInfo(self):
        return self.session.info()

    @pyqtProperty(bool, notify=changed)
    def causal(self):
        return self.cs.causal(self.session.cfg)

    @pyqtProperty(str, notify=operatorChanged)
    def operatorName(self):
        return self._operator

    @operatorName.setter
    def operatorName(self, v):
        self._operator = v
        self.operatorChanged.emit()

    # ------------------------------------------------------------------ editing
    @pyqtSlot(str, "QVariant", result=str)
    def setParam(self, key, value):
        if self._running:
            return "正在运行，不能修改参数"
        msg = self.session.set_value(key, value)
        if msg:
            self._param_errors[key] = msg
        else:
            self._param_errors.pop(key, None)
        self._changed()
        return msg

    @pyqtSlot(str, str)
    def toggleChannel(self, key, name):
        """A click on a channel button of a "channels" parameter: it is left out, or put back."""
        if self._running:
            return
        now = cd.parse_channels(self.cs.get_value(self.session.cfg, key))
        mine = {c.upper() for c in now}
        new = [c for c in now if c.upper() != name.upper()] if name.upper() in mine else now + [name]
        self.setParam(key, ", ".join(new))

    @pyqtSlot(str, bool)
    def setSwitch(self, card, on):
        if not self._running:
            self.session.set_switch(card, on)
            self._changed()

    @pyqtSlot(str, bool)
    def setPart(self, key, on):
        if not self._running:
            self.session.set_part(key, on)
            self._changed()

    @pyqtSlot(str)
    def select(self, name):
        if name in self.cs.by_name and name != self._selected:
            self._selected = name
            if self._snap.get("cards") and not self._running:  # (which step is chosen changes only the stages that are locked: every step's state was read again for nothing)
                self._snap["locked"] = self._locked_stages()
            else:
                self._refresh()
            self.changed.emit()

    @pyqtSlot(str)
    def preview(self, name):
        """Show this step against the one before it, with the parameters as they stand now (runs the quality check and the ASR calibration first when needed)."""
        if name not in self.cs.by_name:
            return
        if self._running:
            self._message = "正在处理，请稍等或先取消"
            self.changed.emit()
            return
        if self._working:  # the quiet refresh after an edit is still going: the request waits for it
            self._queued = name
            self._selected = name
            self.changed.emit()
            return
        self._selected = name
        errors = [i.text for i in self.session.issues() if i.level == "error"]
        if errors:
            self._message = "参数有错误：" + "；".join(errors)
            self.changed.emit()
            return
        if self.session.work_ready():
            self._work_key = self.cs.by_name[name].snapshot
            self._work_active = True
            self._message = ""
            self._refresh()
            self.changed.emit()
            self.workingReady.emit(self._work_key, True)
            return
        self._start_work(name, True, True)

    def _start_work(self, name: str, enter: bool, allow_qc: bool) -> None:
        self._working = "preview" if enter else "refresh"
        self._work_key = self.cs.by_name[name].snapshot
        self._progress, self._label, self._message = 0.0, "准备预览", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Work(self.session, self._sig, self._flag, name, enter, allow_qc))

    def _refresh_working(self) -> None:
        """After a parameter edit: bring the preview the viewer shows up to date (no new quality scan; that one is started by the person)."""
        if not self._work_active:
            return
        if self._running or self._working:
            self._timer.start()
            return
        self._start_work(self._selected, False, False)

    def _on_work_done(self, info) -> None:
        self._working = ""
        self._refresh()
        queued, self._queued = self._queued, ""
        if queued and not info["error"] and not info["cancelled"]:
            self.changed.emit()
            self.preview(queued)
            return
        if info["cancelled"]:
            self._message = "已取消"
        elif info["error"]:
            self._message = info["error"]
        elif info["ready"]:
            self._message = ""
            self._work_active = True
            self._refresh()
            self.changed.emit()
            self.workingReady.emit(self.cs.by_name[info["card"]].snapshot, bool(info["enter"]))
            return
        elif not info["enter"]:
            self._message = "质量检测的参数改过了：预览前要重新做质量检测（点“预览”）"
        self.changed.emit()

    @pyqtSlot(str, result=bool)
    def confirmStep(self, name):
        if not self._operator.strip():
            self._message = "请先在窗口右上角填写“操作者”姓名，再确认这一步"
            self.changed.emit()
            self.operatorNeeded.emit()
            return False
        try:
            self.session.confirm_step(name, self._operator)
        except (ValueError, KeyError) as e:
            self._message = str(e)
            self.changed.emit()
            return False
        self._message = f"已确认「{self.cs.by_name[name].title}」（{self._operator}）：此步及它之前的参数保持不变时有效"
        self._refresh()  # (no parameter changed: the preview the viewer shows stays as it is)
        self.changed.emit()
        return True

    @pyqtSlot(int)
    def setOrderIndex(self, i):
        if not self._running and 0 <= i < len(self.cs.orders):
            self.session.set_order(list(self.cs.orders)[i])
            self._changed()

    @staticmethod
    def _path(url: str) -> str:
        from PyQt6.QtCore import QUrl
        return QUrl(url).toLocalFile() or url

    @pyqtSlot(str)
    def exportParams(self, url):
        """Save the parameter table (steps on/off, every parameter, the order) as a file."""
        path = self._path(url)
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            self.session.export_params(path, self._operator)
            self._message = f"参数已导出：{path}"
        except OSError as e:
            self._message = f"导出失败：{e}"
        self.changed.emit()

    @pyqtSlot(str)
    def importParams(self, url):
        """Take the parameter table from a file (for all records); results made with other parameters become 'stale'."""
        if self._running:
            self._message = "正在运行，不能改参数"
            self.changed.emit()
            return
        res = self.session.import_params(self._path(url))
        if res["error"]:
            self._message = "导入失败：" + res["error"]
        else:
            self._param_errors.clear()
            n = len(res["changed"])
            self._message = ("已导入参数：和原来相同" if n == 0 else f"已导入参数：{n} 项和原来不同") + (f"；忽略了本版本不认识的 {len(res['ignored'])} 项" if res["ignored"] else "")
            self._changed()
            return
        self.changed.emit()

    @pyqtSlot()
    def resetDefaults(self):
        if not self._running:
            self.session.reset()
            self._param_errors.clear()
            self._changed()

    @pyqtSlot(str, result=bool)
    def confirm(self, item_id):
        if not self._operator.strip():
            self._message = "请先在窗口右上角填写“操作者”姓名，再确认检查项"
            self.changed.emit()
            self.operatorNeeded.emit()
            return False
        self.session.confirm(item_id, self._operator)
        self._message = f"已确认（{self._operator}）"
        self._changed()
        return True

    @pyqtSlot(str)
    def compare(self, card):
        if self.session.state() == "none":
            self._message = "还没有处理结果，请先运行"
            self.changed.emit()
            return
        self.compareRequested.emit(self.cs.by_name[card].snapshot)

    # ------------------------------------------------------------------ run
    @pyqtSlot(str)
    def runStep(self, name):
        """Run all records up to this step and keep its stage (the viewer then draws it over the whole timeline, at any zoom). The first step is the quality
        check, the last the whole run."""
        if name not in self.cs.by_name:
            return
        if self._running or self._working:
            self._message = "正在处理，请稍等或先取消"
            self.changed.emit()
            return
        self._selected = name
        if name == self.cs.final:
            self.run()
            return
        errors = [i.text for i in self.session.issues() if i.level == "error"]
        if errors:
            self._message = "参数有错误：" + "；".join(errors)
            self.changed.emit()
            return
        self._running, self._run_card = True, name
        self._progress, self._label, self._message = 0.0, "开始", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self.aboutToRun.emit()
        self._pool.start(_Run(self.session, self._sig, self._flag, name))

    @pyqtSlot()
    def run(self):
        if self._running:
            return
        errors = [i.text for i in self.session.issues() if i.level == "error"]
        if errors:
            self._message = "参数有错误：" + "；".join(errors)
            self.changed.emit()
            return
        self._running, self._run_card, self._progress, self._label, self._message = True, "", 0.0, "开始", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self.aboutToRun.emit()
        self._pool.start(_Run(self.session, self._sig, self._flag))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…"
        self.changed.emit()

    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.progressChanged.emit()

    def _on_done(self, info):
        card, self._run_card = self._run_card, ""
        if card:  # a step was run: the viewer shows the steps (this one over the whole timeline), the result is still the old one
            self._running = False
            self._work_active = True
            self._refresh()
            bad = f"；{len(info['failed'])} 个记录失败：{'；'.join(info['failed'][:2])}" if info.get("failed") else ""
            self._message = f"已运行到「{self.cs.by_name[card].title}」，用时 {info['seconds']:.0f} s：整条时间线上都能看这一步{bad}"
            self.changed.emit()
            self.workingReady.emit(self.cs.by_name[card].snapshot, True)
            return
        self._running = False
        self._work_active = False  # the viewer now shows the stored result
        self._refresh()
        bad = f"；{len(info['failed'])} 个记录失败：{'；'.join(info['failed'][:2])}" if info.get("failed") else ""
        self._message = f"处理完成，用时 {info['seconds']:.0f} s，全程因果：{'是' if info['causal'] else '否'}；还有 {self.session.pending()} 个检查项等待人工确认{bad}"
        self.changed.emit()
        self.resultReady.emit()

    def _on_failed(self, msg):
        self._running, self._run_card = False, ""
        self._message = msg
        self._changed()

    def _on_cancelled(self):
        self._running, self._run_card = False, ""
        self._message = "已取消（没有改动已有结果）"
        self._changed()

    def rebind(self, session: PrepSession) -> None:
        """Another record: its parameter table, result and checks."""
        self.session = session
        self._param_errors.clear()
        self._message = ""
        self._work_active = False
        self._selected = self.cs.first
        self._timer.stop()
        self._refresh()
        self.detectChanged.emit()  # (another work folder: its S8 settings)
        self.changed.emit()

    def report_error(self, msg: str) -> None:
        self._message = msg
        self.changed.emit()

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
