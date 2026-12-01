"""The standalone window of the sEEG branch (kept until the application's one window has replaced it: ``seeg-app`` then opens that window with the sEEG branch chosen).

``build_seeg_app`` assembles the backends (no window; tested); ``make_seeg_view`` / ``open_seeg_app`` put them in a window. The viewer is the same QML ``Viewer.qml`` as the EEG
branch's, bound to a state built from the sEEG records by ``SeegBinding`` (``seeg_binding.py``, which the application's one window uses too).
"""
from __future__ import annotations

import os
from pathlib import Path

from ..seeg.labels import make_store
from .label_backend import LabelBackend
from .seeg_backend import SeegBackend
from .seeg_binding import PLACEHOLDER, SeegBinding, make_placeholder  # noqa: F401  (re-exported)


class SeegLabelBackend(LabelBackend):
    """The labelling pages for sEEG records: the doctor's marks, the person's segments; no detector (the models in the package are scalp models)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.branch = "seeg"


def build_seeg_app(records_dir: str | Path, work_dir: str | Path, operator: str = "") -> dict:
    """Backends of the sEEG window, wired together. Returns a dict (``seeg``, ``backend``, ``analysis``, ``labels``, ``timeline`` ...) for the window (or for tests)."""
    from .analysis_backend import AnalysisBackend
    from .timeline_backend import TimelineBackend
    from .viewer_backend import ViewerBackend

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    seeg = SeegBackend(records_dir, work_dir, operator)
    holder: dict = {}

    def current():
        return holder["b"].current()

    rec0, ses0 = (seeg.record, seeg.session) if seeg.record is not None else (make_placeholder(work_dir), None)
    from ..seeg.viewer_state import build_record_state
    vm, steps = build_record_state(rec0, ses0)
    viewer = ViewerBackend(vm, steps, ses0.overrides() if ses0 else [], operator, on_overrides=ses0.save_overrides if ses0 else (lambda o: None))
    viewer.set_seeg_mode(True)
    viewer.rebind(vm, steps, ses0.overrides() if ses0 else [], ses0.save_overrides if ses0 else (lambda o: None), getattr(vm, "seeg_base_masks", None))
    analysis = AnalysisBackend(viewer, cache_dir=work_dir / "seeg" / "_analysis_cache")
    viewer.stateChanged.connect(analysis.changed)
    labels = SeegLabelBackend(viewer, make_store(rec0, ses0.labels_dir if ses0 else work_dir / ".placeholder_work" / "labels"), str(rec0.path), "seeg", None, work_dir / "seeg" / "_no_detections", operator)
    viewer.operatorName = operator
    timeline = TimelineBackend(viewer, None, None, None)
    binding = SeegBinding(seeg, viewer, analysis, labels, timeline, work_dir, records_dir)
    holder["b"] = binding
    timeline.set_callbacks(binding.build_timeline, binding.apply_timeline, lambda: binding.current()[0].id)
    binding.connect()
    seeg.operatorNeeded.connect(lambda: None)
    return dict(seeg=seeg, backend=viewer, analysis=analysis, labels=labels, timeline=timeline, binding=binding, jump_to_record=binding.jump_to_record, on_opened=binding.on_opened,
                set_operator=lambda name: [setattr(o, "operatorName", name) for o in (seeg, viewer, labels)])


def make_seeg_view(parts: dict, size=(1300, 820), gpu_backend=None):  # pragma: no cover - needs Qt Quick (tested by tools/seeg_ui_check.py on the offscreen platform)
    """The QML view of the sEEG window for ``parts`` (from ``build_seeg_app``), not shown yet: context properties, image providers, the viewer's scene-graph items."""
    from PyQt6.QtCore import QUrl
    from PyQt6.QtQuick import QQuickView

    from . import wave_item

    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    ctx = view.engine().rootContext()
    for name in ("seeg", "backend", "analysis", "labels", "timeline"):
        ctx.setContextProperty(name, parts[name])
    if gpu_backend is not None:
        ctx.setContextProperty("gpu", gpu_backend)
    view.engine().addImageProvider("analysis", parts["analysis"].images)
    view.engine().addImageProvider("seeg", parts["seeg"].images)
    view._keep = (parts, gpu_backend)
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "SeegMain.qml")))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit("QML errors: " + "; ".join(e.toString() for e in view.errors()))
    view.resize(*size)
    root = view.rootObject()
    backend = parts["backend"]
    backend.set_items([[root.findChild(wave_item.WaveItem, f"wave_{p}_{l}") for l in (0, 1)] for p in (0, 1)])
    backend.set_mask_items([root.findChild(wave_item.MaskItem, f"masks_{p}") for p in (0, 1)],
                           [(root.findChild(wave_item.MaskItem, f"laneRects_{p}"), root.findChild(wave_item.MaskItem, f"lineRects_{p}")) for p in (0, 1)],
                           root.findChild(wave_item.MaskItem, "overviewRects"))
    backend.set_bad_lane_items([root.findChild(wave_item.MaskItem, f"badLane_{p}") for p in (0, 1)])
    return view


def open_seeg_app(records_dir: str, work_dir: str, size=(1300, 820), operator: str = "", gpu: str | None = None):  # pragma: no cover - needs a display
    """The sEEG window. ``records_dir``: the folder of sEEG records (default: ``<work>/records_seeg``)."""
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    import sys

    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QGuiApplication

    from . import gpu as gpu_mod
    from . import wave_item  # noqa: F401  (registers the QML types)

    gpu_info = gpu_mod.apply(gpu)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    parts = build_seeg_app(records_dir, work_dir, operator)
    view = make_seeg_view(parts, size, gpu_mod.backend(gpu_info))
    view.show()
    if parts["seeg"].hasRecord:
        QTimer.singleShot(0, parts["timeline"].refresh)
    return app, view, parts["backend"]
