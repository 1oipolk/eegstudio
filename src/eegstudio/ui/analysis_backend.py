"""Qt side of the selection analysis: runs ``Analyzer`` on a worker thread, turns the result into plain data for QML (curves, ticks, a band
table) and serves the spectrogram / overview pictures through an image provider (``image://analysis/<name>``)."""
from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QObject, QPointF, QRunnable, QSize, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QImage
from PyQt6.QtQuick import QQuickImageProvider

from ..pipeline.montage import split_pair
from .viewer_backend import record_only
from ..viewer_core import analysis as an
from ..viewer_core import ica as icamod
from ..viewer_core.analysis_view import Analyzer

SIDE_COLORS = ["#286579", "#c2701a"]  # A: teal like the first layer in the viewer, B: orange (the overlay colour of the second layer)
WINDOW_CHOICES = ["1", "2", "4", "8"]
FMAX_CHOICES = ["40", "70", "100"]


class Images(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.images: dict[str, QImage] = {}

    def put(self, name: str, rgb: np.ndarray) -> None:
        h, w, _ = rgb.shape
        self.images[name] = QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()

    def requestImage(self, id, requested):  # noqa: A002 - PyQt6 signature: (id, requestedSize) -> (QImage, QSize)
        img = self.images.get(id.split("?", 1)[0])  # (a ?revision after the name only makes the URL new for the QML Image)
        if img is None:
            img = QImage(1, 1, QImage.Format.Format_RGB888)
            img.fill(0xE1E6EB)
        return img, QSize(img.width(), img.height())


class _Signals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(float)
    overview = pyqtSignal(object, str)
    ica_done = pyqtSignal(object)
    ica_failed = pyqtSignal(str)


class _Job(QRunnable):
    def __init__(self, fn, signals):
        super().__init__()
        self.fn, self.signals = fn, signals

    def run(self):
        try:
            self.fn()
        except an.AnalysisError as e:
            self.signals.failed.emit(str(e))
        except Exception as e:  # keep the UI alive, show the reason
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


def _ticks(lo, hi, step):
    first = np.ceil(lo / step) * step
    return [float(v) for v in np.arange(first, hi + 1e-9, step)]


class AnalysisBackend(QObject):
    changed = pyqtSignal()

    def __init__(self, viewer, cache_dir=None):
        super().__init__()
        self.viewer, self.vm = viewer, viewer.vm
        self.az = Analyzer(self.vm)
        self.cache_dir = cache_dir
        self.images = Images()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.done.connect(self._finished)
        self._sig.failed.connect(self._failed)
        self._sig.progress.connect(self._progress)
        self._sig.overview.connect(self._overview_done)
        self._sig.ica_done.connect(self._ica_finished)
        self._sig.ica_failed.connect(self._ica_failed)
        self._ica_busy = False
        self._ica_message = "对框选的一段（20 s–5 min）做 ICA，只用于看：回顾性、不保存、不参与处理。"
        self._ica_rev = 0
        self._channel = ""
        self._params = an.SpectrumParams()
        self._busy = False
        self._message = "框选一段波形（“分析/框选”工具），或直接点“分析”使用当前视图"
        self._data: dict = {}
        self._rev = 0
        self._ov_progress = -1.0
        self._ov_rev = 0
        self._ov_info = ""
        self._cancel = False
        viewer.stateChanged.connect(self._viewer_changed)  # another pane in use / another montage: the channel list and the pane named on the page follow

    def _viewer_changed(self) -> None:
        names = self.az.rows()[0]
        if self._channel and self._channel not in names:  # a channel of the other montage (e.g. "Fp1-F3" after going back to the recorded rows)
            self._channel = ""
        self.changed.emit()

    def _span(self, t0: float, t1: float) -> str:
        """A span as clock times and its length (timeline seconds mean nothing to the person)."""
        try:
            tl = self.vm.timeline
            a, b = tl.clock_text(t0), tl.clock_text(t1)
            if len(a) > 11 and a[4] == "-":
                a, b = a[5:], b[11:] if len(b) > 11 and b[4] == "-" else b
                return f"{a} – {b}，{t1 - t0:.1f} 秒"
            return f"{t0:.1f}–{t1:.1f} s"  # (a record without a clock: its own seconds)
        except Exception:  # pragma: no cover - defensive (used in getters)
            return f"{t0:.1f}–{t1:.1f} s"

    # ------------------------------------------------------------------ ICA (a look at the selection; never saved, never part of the processing)
    @pyqtProperty("QVariantMap", notify=changed)
    def ica(self):
        m = self.vm.ica
        if m is None:
            return dict(fitted=False, busy=self._ica_busy, message=self._ica_message, comps=[])
        comps = []
        for k in range(m.k):
            x = m.metrics[k]
            comps.append(dict(index=k, name=f"IC{k + 1}", hint=m.hints[k], variance=f"{100 * x['variance']:.1f}", kurtosis=f"{x['kurtosis']:.1f}", removed=k in self.vm.ica_removed,
                              topo=f"image://analysis/ica_{self._ica_rev}_{k}", detail=f"<4 Hz {100 * x['low']:.0f}% · >20 Hz {100 * x['high']:.0f}% · 额区权重 {100 * x['frontal']:.0f}% · 颞区权重 {100 * x['temporal']:.0f}%"))
        return dict(fitted=True, busy=self._ica_busy, message=self._ica_message, comps=comps, removed=len(self.vm.ica_removed), used=len(m.used), total=len(m.names),
                    span=self._span(m.span[0], m.span[1]), converged=m.converged, montage=self.az.montage())

    @pyqtSlot()
    @record_only("ICA", span_ok=True)
    def fitIca(self):
        if self._ica_busy or self._busy:
            return
        try:
            t0, t1, origin = self.az.span()
        except an.AnalysisError as e:
            self._ica_message = str(e)
            self.changed.emit()
            return
        if t1 - t0 < icamod.MIN_SECONDS:
            self._ica_message = f"ICA 至少需要 {icamod.MIN_SECONDS:g} s（{origin}只有 {t1 - t0:.1f} s）"
            self.changed.emit()
            return
        self._ica_busy, self._ica_message = True, f"正在对{origin}（{self._span(t0, t1)}）做 ICA…"
        self.changed.emit()
        key = self.az.keys()[0]

        def work():
            self.az.prepare(t0, t1)
            src = self.vm.sources[key]
            base = self.vm.base_names(src)  # (the rows this stage has: electrodes, or pairs)
            x = src.window(t0, t1)[[src.names.index(n) for n in base]].astype("float64")
            bad = self.az.bad_fraction(key, t0, t1)
            for i, n in enumerate(base):
                if bad.get(n, 0.0) > 0.2:  # a channel masked for most of the span would only teach the decomposition about the artefact
                    x[i] = float("nan")
            model = icamod.fit_ica(x, src.fs, list(base), span=(t0, t1))
            self._sig.ica_done.emit((model, src.label, [n for n, b in bad.items() if b > 0.2]))

        self._pool.start(_Job(lambda: self._run_ica(work), self._sig))

    def _run_ica(self, work):
        try:
            work()
        except (icamod.IcaError, an.AnalysisError) as e:
            self._sig.ica_failed.emit(str(e))

    def _ica_finished(self, payload):
        model, label, dropped = payload
        self._ica_busy = False
        self.vm.set_ica(model)
        self._ica_rev += 1
        for k in range(model.k):
            self.images.put(f"ica_{self._ica_rev}_{k}", icamod.topo_rgb(model.mixing[:, k], model.names))
        extra = f"；因被掩码而未使用：{', '.join(dropped)}" if dropped else ""
        if any(split_pair(n) for n in model.names):  # rows that are pairs have no position on the head
            extra += "；行是电极对：没有头皮图，“疑似…”只按频谱和额区/颞区的对来判断"
        self._ica_message = f"{label} · {len(model.used)} 个通道 · {model.k} 个成分{'' if model.converged else '（弱成分未完全收敛，属正常）'}{extra}"
        self.changed.emit()

    def _ica_failed(self, msg):
        self._ica_busy = False
        self._ica_message = msg
        self.changed.emit()

    @pyqtSlot(int)
    def toggleIcaComponent(self, k):
        try:
            self.vm.toggle_ica_component(k)
        except ValueError:
            return
        self.viewer.refresh()
        self.changed.emit()

    @pyqtSlot(str)
    def showIca(self, which):
        label = {"components": "ICA 成分（回顾性）", "clean": "ICA 去除后（回顾性）", "recorded": "原样"}[which]
        self.viewer.setMontage(label)
        self.changed.emit()

    @pyqtSlot()
    def clearIca(self):
        self.vm.set_ica(None)
        self._ica_message = "已丢弃 ICA（本来就没有保存任何东西）"
        self.viewer.stateChanged.emit()
        self.viewer.refresh()
        self.changed.emit()

    def rebind(self) -> None:
        """Follow the viewer after it switched to another state (new result): forget the old analysis."""
        self.vm = self.viewer.vm
        self.az = Analyzer(self.vm)
        self._data, self._rev = {}, self._rev + 1
        self._message = "框选一段波形（“分析/框选”工具），或直接点“分析”使用当前视图"
        self._ov_rev = 0
        self._ov_progress, self._ov_info = -1.0, ""
        self.changed.emit()

    # ------------------------------------------------------------------ properties
    @pyqtProperty("QVariantMap", notify=changed)
    def data(self):
        return self._data

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(bool, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(int, notify=changed)
    def revision(self):
        return self._rev

    @pyqtProperty(int, notify=changed)
    def overviewRevision(self):
        return self._ov_rev

    @pyqtProperty(float, notify=changed)
    def overviewProgress(self):
        return self._ov_progress

    @pyqtProperty(str, notify=changed)
    def overviewInfo(self):
        return self._ov_info

    @pyqtProperty("QStringList", constant=True)
    def windowChoices(self):
        return WINDOW_CHOICES

    @pyqtProperty("QStringList", constant=True)
    def fmaxChoices(self):
        return FMAX_CHOICES

    @pyqtProperty("QStringList", notify=changed)
    def channelNames(self):
        return ["全部（平均）"] + list(self.az.rows()[0])

    @pyqtProperty(int, notify=changed)
    def channelIndex(self):
        names = self.az.rows()[0]
        return names.index(self._channel) + 1 if self._channel in names else 0

    @pyqtProperty(int, notify=changed)
    def pane(self):
        """The pane the analysis works on (0 left / top, 1 right / bottom)."""
        return self.az.pane()

    @pyqtProperty(str, notify=changed)
    def paneTitle(self):
        return self.vm._name(self.vm.pane_keys[self.az.pane()])

    @pyqtProperty(bool, notify=changed)
    def compareAB(self):
        return self.az.compare

    @pyqtProperty(bool, notify=changed)
    def canCompare(self):
        return self.az.can_compare()

    @pyqtSlot(bool)
    def setCompareAB(self, on):
        self.az.compare = bool(on)
        self.changed.emit()

    @pyqtProperty("QStringList", constant=True)
    def bandNames(self):
        return list(an.BANDS)

    # ------------------------------------------------------------------ actions
    @pyqtSlot()
    @record_only("频谱分析", span_ok=True)
    def run(self):
        if self._busy:
            return
        try:
            t0, t1, origin = self.az.span()
        except an.AnalysisError as e:
            self._message = str(e)
            self._data = {}
            self.changed.emit()
            return
        self._busy, self._message = True, f"正在分析{origin}（{self._span(t0, t1)}）…"
        self.changed.emit()
        channel, params = self._channel, self._params

        def work():
            self.az.prepare(t0, t1)
            self._sig.done.emit((self.az.run(t0, t1, channel, params), origin))

        self._pool.start(_Job(work, self._sig))

    @pyqtSlot(str)
    def setChannel(self, name):
        self._channel = "" if name.startswith("全部") else name

    @pyqtSlot(str, str)
    def setParam(self, which, value):
        p = self._params
        v = float(value)
        if which == "window":
            self._params = an.SpectrumParams(v, p.overlap, p.fmax, p.line_hz, p.line_halfwidth_hz)
        elif which == "fmax":
            self._params = an.SpectrumParams(p.window_s, p.overlap, v, p.line_hz, p.line_halfwidth_hz)

    @pyqtSlot()
    def runOverview(self):  # (over the whole timeline: the gaps between records stay empty)
        if self._busy or self._ov_progress >= 0:
            return
        key = next((k for k in [self.vm.pane_keys[0], "S7", "S0"] if k in self.vm.sources and self.vm.sources[k].uses_pyramid), None)
        if key is None:
            return
        self._ov_progress, self._cancel = 0.0, False
        self._ov_info = f"来源 {self.vm.sources[key].label}"
        self.changed.emit()

        def work():
            db = self.az.overview(key, self.cache_dir, progress=lambda f: self._sig.progress.emit(f), cancelled=lambda: self._cancel)
            self._sig.overview.emit(db, key)

        self._pool.start(_Job(work, self._sig))

    @pyqtSlot()
    def cancelOverview(self):
        self._cancel = True

    # ------------------------------------------------------------------ results
    def _progress(self, f):
        self._ov_progress = f
        self.changed.emit()

    def _overview_done(self, db, key):
        self.images.put(f"ov_{self._ov_rev + 1}", an.overview_image(db))
        self._ov_rev += 1
        self._ov_progress = -1.0
        self._ov_info = f"来源 {self.vm.sources[key].label} · 每段取 8 s 摘录（概览，不是连续测量）"
        self.changed.emit()

    def _failed(self, msg):
        self._busy = False
        self._ica_busy = False
        if self._ov_progress >= 0:
            self._ov_progress = -1.0
            self._ov_info = msg
        else:
            self._message, self._data = msg, {}
        self.changed.emit()

    def _finished(self, payload):
        res, origin = payload
        self._busy = False
        sides = []
        lo = min(float(an.to_db(s.mean_psd).min()) for s in res.sides)
        hi = max(float(an.to_db(s.mean_psd).max()) for s in res.sides)
        lo = max(lo, hi - 70.0)
        hi = hi + 2
        fmax = res.params.fmax
        self._rev += 1
        for i, s in enumerate(res.sides):
            db = an.to_db(s.mean_psd)
            pts = [QPointF(float(f / fmax), float(np.clip((d - lo) / (hi - lo), 0, 1))) for f, d in zip(s.freqs, db)]
            img, (vmin, vmax) = an.spectrogram_image(s.spec_power)
            self.images.put(f"spec{i}_{self._rev}", img)
            sides.append(dict(label=s.label, color=SIDE_COLORS[i % 2], points=pts, fs=s.fs, rows=len(s.rows), excluded=s.excluded, specRange=[vmin, vmax],
                              specSource=f"image://analysis/spec{i}_{self._rev}", fmax=float(s.spec_freqs[-1])))
        table = []
        for r in res.table():
            fmt = (lambda v, d=1: "—" if v is None else f"{v:.{d}f}")
            unit = r["name"].startswith(("RMS", "工频"))
            table.append(dict(name=r["name"], a=fmt(r["a"], 2 if unit else 1), b="" if r["b"] is None and len(res.sides) < 2 else fmt(r["b"], 2 if unit else 1),
                              delta="" if "delta" not in r else f"{r['delta']:+.2f}" if unit else f"{r['delta']:+.1f}"))
        self._data = dict(t0=res.t0, t1=res.t1, origin=origin, channel=res.channel or "全部通道平均", sides=sides, table=table, notes=res.notes,
                          xTicks=[dict(v=v, f=v / fmax) for v in _ticks(0, fmax, 10 if fmax <= 70 else 20)],
                          yTicks=[dict(v=v, f=(v - lo) / (hi - lo)) for v in _ticks(lo, hi, 10)], unit="dB (µV²/Hz)", two=len(res.sides) > 1)
        self._message = f"{origin} {self._span(res.t0, res.t1)} · {res.channel or '全部通道平均'}"
        self.changed.emit()
