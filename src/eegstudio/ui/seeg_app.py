"""The window of the sEEG branch: its own records, contacts and processing pages, the generic viewer (with the labelling pages), and its export.

``build_seeg_app`` assembles the backends (no window; tested); ``open_seeg_app`` puts them in a window. The viewer is the same QML ``Viewer.qml`` as the EEG branch's, bound
to a state built from the sEEG records (``seeg.viewer_state``): the records of one patient on one timeline, raw / main band / HFO band as stages. The EEG branch and this
one are separate windows with separate records, parameters and results; they share the import page (which gives each file layout to a branch) and the export folder
layout (``seeg-export --eeg-export`` puts the two together).
"""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path

import numpy as np

from ..labels.group import GroupLabels
from ..seeg.labels import make_store
from ..seeg.record import SeegRecord, list_records
from ..seeg.session import SeegSession
from ..seeg.viewer_state import build_record_state, build_timeline_state
from ..viewer_core.timeline import Timeline
from .label_backend import LabelBackend
from .seeg_backend import SeegBackend

PLACEHOLDER = "__none__"


class SeegLabelBackend(LabelBackend):
    """The labelling pages for sEEG records: the doctor's marks, the person's segments; no detector (the models in the package are scalp models)."""

    def startScan(self, scope):  # noqa: N802 - a slot of the base class
        self._changed("sEEG 没有可用的自动检测模型（现有模型都是头皮模型，没有在触点上评估过）")


def make_placeholder(work_root: Path) -> SeegRecord:
    """A minute of zeros (two contacts) that stands in while no record exists, so every page has something to bind to."""
    d = Path(work_root) / ".placeholder_seeg"
    if not (d / "done.json").exists():
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "signal.npy", np.zeros((2, 250 * 60), np.int16))
        ch = [dict(uid=f"seeg:{i}", name=f"A'{i + 1}", original=f"A'{i + 1}", kind="seeg", source_index=i, uv_per_count=0.390625, shaft="A", contact=i + 1) for i in range(2)]
        meta = dict(schema=1, kind="eegstudio_seeg_v1", branch="seeg", id=PLACEHOLDER, fs=250, samples=250 * 60, start_local="2000-01-01T00:00:00", record_type="seeg_only", patient_key="",
                    channels=ch, shafts=[dict(name="A", contacts=["A'1", "A'2"], numbers=[1, 2], complete=True)], source=dict(name="", size=0), extraction=dict(signal_sha256=""))
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (d / "doctor_events.json").write_text(json.dumps(dict(log=[], cmt=None)), encoding="utf-8")
        (d / "stim.json").write_text("[]", encoding="utf-8")
        (d / "done.json").write_text('{"done": true}', encoding="utf-8")
    return SeegRecord(d)


def build_seeg_app(records_dir: str | Path, work_dir: str | Path, operator: str = "") -> dict:
    """Backends of the sEEG window, wired together. Returns a dict (``seeg``, ``backend``, ``analysis``, ``labels``, ``timeline`` ...) for the window (or for tests)."""
    from .analysis_backend import AnalysisBackend
    from .timeline_backend import TimelineBackend
    from .viewer_backend import ViewerBackend

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    seeg = SeegBackend(records_dir, work_dir, operator)
    cur: dict = {"rec": None, "ses": None}
    placeholder = make_placeholder(work_dir)

    def current():
        if seeg.record is not None:
            return seeg.record, seeg.session
        return placeholder, None

    def single_state():
        rec, ses = current()
        return build_record_state(rec, ses)

    vm, steps = single_state()
    ses_now = current()[1]
    viewer = ViewerBackend(vm, steps, ses_now.overrides() if ses_now else [], operator, on_overrides=ses_now.save_overrides if ses_now else (lambda o: None))
    viewer.set_seeg_mode(True)
    viewer.rebind(vm, steps, ses_now.overrides() if ses_now else [], ses_now.save_overrides if ses_now else (lambda o: None), getattr(vm, "seeg_base_masks", None))
    analysis = AnalysisBackend(viewer, cache_dir=work_dir / "seeg" / "_analysis_cache")
    viewer.stateChanged.connect(analysis.changed)
    rec0, ses0 = current()
    labels = SeegLabelBackend(viewer, make_store(rec0, ses0.labels_dir if ses0 else work_dir / ".placeholder_work" / "labels"), str(rec0.path), "seeg", None, work_dir / "seeg" / "_no_detections", operator)
    viewer.operatorName = operator
    state: dict = {"jump": None, "bound": None, "patient_records": []}

    def patient_entries():
        rec, _ = current()
        if rec.id == PLACEHOLDER:
            return []
        mine = rec.meta.get("patient_key", "")
        out = []
        for d in list_records(records_dir):
            r = SeegRecord(d)
            if r.meta.get("patient_key", "") == mine:
                out.append((r, SeegSession(r, work_dir / "seeg" / r.id, seeg.operator)))
            else:
                r.close()
        return out

    def build_timeline(progress, cancelled):
        entries = patient_entries()
        if not entries:
            raise ValueError("没有 sEEG 记录可显示")
        return build_timeline_state(entries, cache_dir=work_dir / "seeg" / "_timeline_cache", progress=progress)

    def bind_labels(tl: Timeline, entries_by_id: dict) -> None:
        parts = []
        for seg in tl.segments:
            rec, ses = entries_by_id[seg.id]
            parts.append((seg, make_store(rec, ses.labels_dir)))
        key = tuple((s.id, s.offset, s.duration) for s, _ in parts)
        if state["bound"] != key:
            state["bound"] = key
            labels.rebind(GroupLabels(parts), records=[])
        else:
            labels._changed()

    def jump_to_record(rid: str) -> None:
        seg = viewer.vm.timeline.segment(rid)
        if seg is not None:
            span = min(max(viewer.vm.vp(0).span, 30.0), 600.0, seg.duration)
            viewer.vm.jump_to(seg.offset + span / 2, span=span)
            viewer.vm.cursor = None
            viewer.stateChanged.emit()
            viewer.refresh()

    def apply_timeline(res: dict) -> None:
        old = viewer.vm
        vm2 = res["vm"]
        vm2.inherit_view(old)
        viewer.rebind(vm2, res["steps"], res["overrides"], res["save_overrides"], res["base_masks"])
        viewer.set_scope("timeline")
        analysis.cache_dir = work_dir / "seeg" / "_analysis_cache"
        analysis.rebind()
        entries = {r.id: (r, SeegSession(r, work_dir / "seeg" / r.id, seeg.operator)) for r, _ in patient_entries()}
        bind_labels(res["timeline"], entries)
        rid = state.pop("jump", None) or None
        state["jump"] = None
        if rid:
            jump_to_record(rid)

    timeline = TimelineBackend(viewer, build_timeline, apply_timeline, lambda: current()[0].id)

    def on_opened(rid: str) -> None:
        tl_has = viewer.scope == "timeline" and viewer.vm.timeline.segment(rid) is not None
        if tl_has:
            jump_to_record(rid)
            return
        state["jump"] = rid
        state["bound"] = None
        timeline.invalidate()
        timeline.refresh()

    def release_result() -> None:
        """Before a run: the viewer lets go of the stored result (files that are mapped cannot be replaced on Windows) and shows the raw signal meanwhile."""
        timeline.invalidate()
        rec, _ = current()
        ses = seeg.session
        vm2, steps2 = build_record_state(rec, ses, ses.cache_dir if ses else None, results=False)
        vm2.inherit_view(viewer.vm)
        viewer.rebind(vm2, steps2, ses.overrides() if ses else [], ses.save_overrides if ses else (lambda o: None), getattr(vm2, "seeg_base_masks", None))
        viewer.set_scope("record")
        analysis.rebind()  # (the analysis page also holds the state: it must follow)
        gc.collect()

    def after_result() -> None:
        state["bound"] = None
        timeline.invalidate()
        timeline.refresh()

    seeg.recordOpened.connect(on_opened)
    seeg.aboutToProcess.connect(release_result)
    seeg.resultReady.connect(after_result)
    seeg.operatorNeeded.connect(lambda: None)
    viewer.overridesChanged.connect(seeg.marksEdited)  # a stretch dismissed / marked in the viewer: the marks in force changed, a result that treats them is stale
    return dict(seeg=seeg, backend=viewer, analysis=analysis, labels=labels, timeline=timeline, cur=cur, jump_to_record=jump_to_record, on_opened=on_opened,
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
