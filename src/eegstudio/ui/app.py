"""Assemble the viewer for one extracted record and its processed result, and (optionally) open it in a window.

``build_state`` is Qt-free and tested; ``open_viewer`` creates the QML window. Environment: ``QSG_RHI_BACKEND`` is NOT forced here; on the
development machine D3D11 on the default adapter is the configuration that was checked in small windows (see docs).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from ..ingest.scalp_record import ScalpRecord
from ..labels.rules import markers_from_log
from ..pipeline.runner import DEFAULT_ORDER, SNAPSHOTS, TAP_KEYS, Fitted
from ..viewer_core.quality_view import load_overrides, load_quality
from ..viewer_core.source import ArraySource, ReaderSource, StepSource
from ..viewer_core.viewmodel import LabelItem, ViewModel

def doctor_flags(events: list[dict]) -> list[LabelItem]:
    """Flags for LOG events that look like seizure onsets (the rules live in ``labels.rules``; candidates only, never final labels)."""
    return [LabelItem("doctor", m.time, None, m.text) for m in markers_from_log(events) if m.role == "start"]


def build_state(record: ScalpRecord, processed: str | Path, cache_dir: str | Path, *, labels: list[LabelItem] | None = None):
    """Returns (ViewModel, steps) for a record, its pipeline result folder (processed.npy, fitted.json, quality.json, report.json) and a cache folder."""
    processed, cache_dir = Path(processed), Path(cache_dir)
    fitted = Fitted.from_json(json.loads((processed / "fitted.json").read_text(encoding="utf-8")))
    report = json.loads((processed / "report.json").read_text(encoding="utf-8"))
    quality = load_quality(processed)
    names = list(fitted.names)
    enabled = {s["name"]: s["enabled"] for s in report["steps"]}
    order = list(fitted.config["processing"].get("order", DEFAULT_ORDER))
    read = lambda a, b: record.read_uv(a, b, names).astype(np.float64)
    sources = {"S0": ReaderSource(record, record.names, "S0", "原始", cache_dir)}
    raw_base = np.array([sources["S0"].baseline()[sources["S0"].names.index(n)] for n in names], np.float32)
    # the steps in the order they ran; a switched-off ASR / reference has no picture of its own
    keys = ["S1"] + [TAP_KEYS[n] for n in order if not (n == "asr" and not enabled.get("asr")) and not (n == "reref" and not enabled.get("reref"))] + ["S6"]
    for k in keys:
        if k == "S1":  # the signal is unchanged by the quality step: same data as S0, the masks are its product
            sources["S1"] = ReaderSource(record, record.names, "S1", SNAPSHOTS["S1"], cache_dir)
        else:
            # steps before the high-pass still carry each channel's DC offset: show them around the raw record's baseline
            before_hp = order.index({v: k_ for k_, v in TAP_KEYS.items()}[k]) < order.index("hp_notch") if k in ("S2", "S4", "S5") else False
            sources[k] = StepSource(k, read, record.samples, fitted, baseline=raw_base if before_hp else None)
    out_fs = fitted.config["processing"]["output_hz"]
    sources["S7"] = ArraySource("S7", SNAPSHOTS["S7"], names, out_fs, np.load(processed / "processed.npy", mmap_mode="r"), first_block=16)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"])
    vm = ViewModel(sources, names, record.samples / record.fs, masks_raw=fitted.masks, masks_final=quality["masks"], flags_final=quality["flags"],
                   labels=labels, panes=("S0", "S7"))
    steps = [(k, s.label) for k, s in sources.items()]
    return vm, steps


def make_store(record, folder):
    """The label store of a record: coverage is the whole record, the doctor's LOG is the source of the doctor track."""
    from ..labels.store import LabelStore
    log = record.doctor_events["log"] if hasattr(record, "doctor_events") else []
    return LabelStore(folder, record.samples / record.fs, log, grid=1.0 / float(record.fs))


def build_raw_state(record, cache_dir: str | Path, labels: list[LabelItem] | None = None):
    """A viewer state for a record that has no processing result yet: only the raw signal (no masks, no steps)."""
    src = ReaderSource(record, record.names, "S0", "原始", Path(cache_dir))
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"]) if hasattr(record, "doctor_events") else []
    vm = ViewModel({"S0": src}, list(record.names), record.samples / record.fs, labels=labels, panes=("S0", "S0"))
    return vm, [("S0", src.label)]


def open_viewer(record_dir: str, processed_dir: str, cache_dir: str | None = None, size=(1100, 680), operator: str = ""):  # pragma: no cover - needs a display
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    import sys

    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtQuick import QQuickView

    from . import wave_item  # noqa: F401  (registers the QML type)
    from .viewer_backend import ViewerBackend

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    record = ScalpRecord(record_dir)
    cache = Path(cache_dir) if cache_dir else Path(processed_dir) / "viewer_cache"
    vm, steps = build_state(record, processed_dir, cache)
    ov_path = Path(processed_dir) / "qc_overrides.json"
    backend = ViewerBackend(vm, steps, load_overrides(ov_path), operator, on_overrides=lambda o: __import__("eegstudio.viewer_core.quality_view", fromlist=["x"]).save_overrides(ov_path, o))
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    from .analysis_backend import AnalysisBackend
    from .label_backend import LabelBackend
    analysis = AnalysisBackend(backend, cache_dir=cache)
    backend.stateChanged.connect(analysis.changed)
    labels = LabelBackend(backend, make_store(record, Path(processed_dir) / "labels"), str(record_dir), "scalp", str(Path(processed_dir) / "fitted.json"), cache / "detections", operator)
    view.engine().rootContext().setContextProperty("backend", backend)
    view.engine().rootContext().setContextProperty("analysis", analysis)
    view.engine().rootContext().setContextProperty("labels", labels)
    view._labels = labels
    view.engine().addImageProvider("analysis", analysis.images)
    view._analysis = analysis  # keep the Python objects alive with the window
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Viewer.qml")))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit("QML errors: " + "; ".join(e.toString() for e in view.errors()))
    view.resize(*size)
    view.show()
    root = view.rootObject()
    backend.set_items([[root.findChild(wave_item.WaveItem, f"wave_{p}_{l}") for l in (0, 1)] for p in (0, 1)])
    return app, view, backend


def open_app(record_dir: str, work_dir: str, size=(1100, 680), operator: str = ""):  # pragma: no cover - needs a display
    """The two-page window: ② preprocessing (cards, run, checks) and ③ the viewer on the result of that page."""
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    import sys

    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtQuick import QQuickView

    from ..pipeline.session import PrepSession
    from ..viewer_core.quality_view import save_overrides
    from . import wave_item  # noqa: F401  (registers the QML type)
    from .analysis_backend import AnalysisBackend
    from .prep_backend import PrepBackend
    from .viewer_backend import ViewerBackend

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    record = ScalpRecord(record_dir)
    work = Path(work_dir)
    cache = work / "viewer_cache"
    flags = [f.start for f in doctor_flags(record.doctor_events["log"])]
    session = PrepSession(record, work, flags=flags)

    def state():
        if session.has_result():
            ov = session.result_dir / "qc_overrides.json"
            return (*build_state(record, session.result_dir, cache), load_overrides(ov), lambda o: save_overrides(ov, o))
        return (*build_raw_state(record, cache), [], None)

    vm, steps, overrides, saver = state()
    backend = ViewerBackend(vm, steps, overrides, operator, on_overrides=saver)
    analysis = AnalysisBackend(backend, cache_dir=cache)
    backend.stateChanged.connect(analysis.changed)
    prep = PrepBackend(session, operator)
    from .label_backend import LabelBackend
    labels = LabelBackend(backend, make_store(record, work / "labels"), str(record_dir), "scalp",
                          str(session.result_dir / "fitted.json") if session.has_result() else None, work / "detections", operator)

    def masks_for_scans():
        labels.masks_path = str(session.result_dir / "fitted.json") if session.has_result() else None

    def reload():
        try:  # an exception inside a Qt slot would terminate the process: report it on the page instead
            vm2, steps2, ov2, saver2 = state()
            backend.rebind(vm2, steps2, ov2, saver2)
            analysis.rebind()
        except Exception as e:
            import traceback
            traceback.print_exc()
            prep.report_error(f"结果已保存，但检查页载入失败：{type(e).__name__}: {e}")

    prep.resultReady.connect(reload)
    prep.resultReady.connect(masks_for_scans)
    prep.operatorChanged.connect(lambda: setattr(backend, "operatorName", prep.operatorName))
    prep.operatorChanged.connect(lambda: setattr(labels, "operatorName", prep.operatorName))
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    ctx = view.engine().rootContext()
    ctx.setContextProperty("backend", backend)
    ctx.setContextProperty("analysis", analysis)
    ctx.setContextProperty("prep", prep)
    ctx.setContextProperty("labels", labels)
    view.engine().addImageProvider("analysis", analysis.images)
    view._keep = (backend, analysis, prep, session, labels)  # the Python objects live as long as the window
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Main.qml")))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit("QML errors: " + "; ".join(e.toString() for e in view.errors()))
    view.resize(*size)
    view.show()
    root = view.rootObject()
    backend.set_items([[root.findChild(wave_item.WaveItem, f"wave_{p}_{l}") for l in (0, 1)] for p in (0, 1)])
    return app, view, backend, prep, analysis
