"""Qt side of the preprocessing page: exposes the step cards (key parameters, folded advanced ones, manual-check items), validation,
and runs the pipeline on a worker thread with progress and cancel."""
from __future__ import annotations

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..pipeline import cards as cd
from ..pipeline.session import Cancelled, PrepSession

CHOICE_LABELS = {"preserve": "保留系统参考", "average": "平均参考（健康通道）", "robust": "稳健平均参考（因果）"}
STATE_TEXT = {"none": "尚无处理结果", "fresh": "结果与当前参数一致", "stale": "参数已修改，结果已过期（需重新运行）"}


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()


class _Run(QRunnable):
    def __init__(self, session: PrepSession, signals: _Signals, flag):
        super().__init__()
        self.session, self.signals, self.flag = session, signals, flag

    def run(self):
        try:
            info = self.session.run(progress=lambda f, label: self.signals.progress.emit(float(f), label), cancelled=lambda: self.flag["cancel"])
            self.signals.done.emit(info)
        except Cancelled:
            self.signals.cancelled.emit()
        except Exception as e:  # shown on the page
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class PrepBackend(QObject):
    changed = pyqtSignal()
    operatorChanged = pyqtSignal()
    resultReady = pyqtSignal()
    compareRequested = pyqtSignal(str)

    def __init__(self, session: PrepSession, operator: str = ""):
        super().__init__()
        self.session = session
        self._operator = operator
        self._running = False
        self._progress, self._label = 0.0, ""
        self._message = ""
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._sig.cancelled.connect(self._on_cancelled)
        self._flag = {"cancel": False}
        self._param_errors: dict[str, str] = {}
        self._snap: dict = dict(cards=[], issues=[], can_run=False, state="none", pending=0)
        self._refresh()

    def _refresh(self) -> None:
        """Recompute what the page shows from the session (never while a run is writing; on any error keep the previous picture)."""
        if self._running:
            return
        try:
            issues = self.session.issues()
            items = self.session.items()
            self._snap = dict(cards=[self._card_dict(c, issues, items) for c in cd.CARDS],
                              issues=[dict(level=i.level, card=cd.CARD_BY_NAME[i.card].title, text=i.text) for i in issues],
                              can_run=not cd.has_errors(issues), state=self.session.state(), pending=self.session.pending())
        except Exception as e:  # pragma: no cover - defensive
            self._message = f"读取状态失败：{type(e).__name__}: {e}"

    def _changed(self) -> None:
        self._refresh()
        self.changed.emit()

    # ------------------------------------------------------------------ properties
    def _card_dict(self, card: cd.Card, issues, items) -> dict:
        cfg = self.session.cfg
        mine = [i for i in issues if i.card == card.name]
        its = [i for i in items if i["card"] == card.name]
        params = cd.card_values(cfg, card.name)
        for p in params:
            p["error"] = self._param_errors.get(p["key"], "")
            if p["kind"] == "choice":
                p["choiceLabels"] = [CHOICE_LABELS.get(c, f"{c:g} Hz" if isinstance(c, (int, float)) else str(c)) for c in p["choices"]]
                p["currentIndex"] = max(0, [str(c) for c in p["choices"]].index(str(p["value"]))) if str(p["value"]) in [str(c) for c in p["choices"]] else 0
        pending = sum(1 for i in its if i["needs"])
        level = "error" if any(i.level == "error" for i in mine) else "pending" if pending else "ok" if its else "none"
        return dict(name=card.name, title=card.title, summary=card.summary, snapshot=card.snapshot, hasSwitch=card.switch is not None, enabled=cd.is_enabled(cfg, card.name),
                    key=[p for p in params if not p["advanced"]], advanced=[p for p in params if p["advanced"]],
                    issues=[dict(level=i.level, text=i.text) for i in mine], items=its, pending=pending, level=level)

    @pyqtProperty("QVariantList", notify=changed)
    def cards(self):
        return self._snap["cards"]

    @pyqtProperty("QVariantList", notify=changed)
    def issues(self):
        return self._snap["issues"]

    @pyqtProperty(bool, notify=changed)
    def canRun(self):
        return not self._running and self._snap["can_run"]

    @pyqtProperty(bool, notify=changed)
    def running(self):
        return self._running

    @pyqtProperty(float, notify=changed)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=changed)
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
        return STATE_TEXT[self._snap["state"]]

    @pyqtProperty(int, notify=changed)
    def pending(self):
        return self._snap["pending"]

    @pyqtProperty("QStringList", constant=True)
    def orderLabels(self):
        return list(cd.ORDERS)

    @pyqtProperty(int, notify=changed)
    def orderIndex(self):
        label = cd.order_label(self.session.cfg)
        return list(cd.ORDERS).index(label) if label in cd.ORDERS else 0

    @pyqtProperty(str, notify=changed)
    def recordInfo(self):
        r = self.session.record
        return f"{len(self.session.names)} 通道 · {r.fs:g} Hz · {r.samples / r.fs / 3600:.2f} h"

    @pyqtProperty(bool, notify=changed)
    def causal(self):
        return cd.causal(self.session.cfg)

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

    @pyqtSlot(str, bool)
    def setSwitch(self, card, on):
        if not self._running:
            self.session.set_switch(card, on)
            self._changed()

    @pyqtSlot(int)
    def setOrderIndex(self, i):
        if not self._running and 0 <= i < len(cd.ORDERS):
            self.session.set_order(list(cd.ORDERS)[i])
            self._changed()

    @pyqtSlot()
    def resetDefaults(self):
        if not self._running:
            self.session.reset()
            self._param_errors.clear()
            self._changed()

    @pyqtSlot(str, result=bool)
    def confirm(self, item_id):
        if not self._operator.strip():
            self._message = "请先填写操作者姓名，再确认检查项"
            self.changed.emit()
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
        self.compareRequested.emit(cd.CARD_BY_NAME[card].snapshot)

    # ------------------------------------------------------------------ run
    @pyqtSlot()
    def run(self):
        if self._running:
            return
        errors = [i.text for i in self.session.issues() if i.level == "error"]
        if errors:
            self._message = "参数有错误：" + "；".join(errors)
            self.changed.emit()
            return
        self._running, self._progress, self._label, self._message = True, 0.0, "开始", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Run(self.session, self._sig, self._flag))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…"
        self.changed.emit()

    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.changed.emit()

    def _on_done(self, info):
        self._running = False
        self._refresh()
        self._message = f"处理完成，用时 {info['seconds']:.0f} s，全程因果：{'是' if info['causal'] else '否'}；还有 {self.session.pending()} 个检查项等待人工确认"
        self.changed.emit()
        self.resultReady.emit()

    def _on_failed(self, msg):
        self._running = False
        self._message = msg
        self._changed()

    def _on_cancelled(self):
        self._running = False
        self._message = "已取消（没有改动已有结果）"
        self._changed()

    def rebind(self, session: PrepSession) -> None:
        """Another record: its parameter table, result and checks."""
        self.session = session
        self._param_errors.clear()
        self._message = ""
        self._refresh()
        self.changed.emit()

    def report_error(self, msg: str) -> None:
        self._message = msg
        self.changed.emit()

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
