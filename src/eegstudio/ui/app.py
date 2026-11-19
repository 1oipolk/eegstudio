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
from ..pipeline.engine.signal import output_rate
from ..pipeline.runner import DEFAULT_ORDER, SNAPSHOTS, TAP_KEYS, Fitted
from ..viewer_core.quality_view import load_overrides, load_quality
from ..viewer_core.source import ArraySource, ReaderSource, StepSource
from ..viewer_core.timeline import Timeline
from ..viewer_core.viewmodel import LabelItem, ViewModel

def doctor_flags(events: list[dict]) -> list[LabelItem]:
    """Flags for LOG events that look like seizure onsets (the rules live in ``labels.rules``; candidates only, never final labels)."""
    return [LabelItem("doctor", m.time, None, m.text) for m in markers_from_log(events) if m.role == "start"]


def record_timeline(record) -> Timeline:
    """The clock of one record: its id, the local time of its first sample, its length."""
    try:
        start = record.start_local
    except (KeyError, AttributeError):
        start = ""
    return Timeline.single(getattr(record, "meta", {}).get("id", ""), start, record.samples / record.fs)


def _step_sources(record: ScalpRecord, fitted: Fitted, cache_dir: Path, raw: dict | None = None) -> dict:
    """The raw signal and every step that is switched on in ``fitted.config`` (steps left out have no picture of their own), in the order they run.
    ``raw``: the raw sources of an earlier call (building them again costs a pyramid load)."""
    from ..pipeline import cards as cd
    names = list(fitted.names)
    cfg = fitted.config
    order = list(cfg["processing"].get("order", DEFAULT_ORDER))
    read = lambda a, b: record.read_uv(a, b, names).astype(np.float64)
    if raw is None:
        raw = {"S0": ReaderSource(record, record.names, "S0", "原始", cache_dir),
               "S1": ReaderSource(record, record.names, "S1", SNAPSHOTS["S1"], cache_dir)}  # S1: the signal is unchanged by the quality step, the masks are its product
    sources = {"S0": raw["S0"]}
    raw_base = np.array([raw["S0"].baseline()[raw["S0"].names.index(n)] for n in names], np.float32)
    keys = ["S1"] + [TAP_KEYS[n] for n in order if cd.is_enabled(cfg, n)]
    keys.append("S6")
    for k in keys:
        if k == "S1":
            sources[k] = raw["S1"]
        else:
            # steps before the high-pass still carry each channel's DC offset: show them around the raw record's baseline
            name = {v: k_ for k_, v in TAP_KEYS.items()}.get(k)
            before_hp = name is not None and order.index(name) < order.index("hp_notch") and name != "hp_notch"
            sources[k] = StepSource(k, read, record.samples, fitted, baseline=raw_base if before_hp else None)
    return sources


def build_state(record: ScalpRecord, processed: str | Path, cache_dir: str | Path, *, labels: list[LabelItem] | None = None):
    """Returns (ViewModel, steps) for a record, its pipeline result folder (processed.npy, fitted.json, quality.json, report.json) and a cache folder."""
    processed, cache_dir = Path(processed), Path(cache_dir)
    fitted = Fitted.from_json(json.loads((processed / "fitted.json").read_text(encoding="utf-8")))
    quality = load_quality(processed)
    names = list(fitted.names)
    sources = _step_sources(record, fitted, cache_dir)
    out_fs = output_rate(fitted.config["processing"], fitted.fs)
    sources["S7"] = ArraySource("S7", SNAPSHOTS["S7"], names, out_fs, np.load(processed / "processed.npy", mmap_mode="r"), first_block=16)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"])
    vm = ViewModel(sources, names, record.samples / record.fs, masks_raw=fitted.masks, masks_final=quality["masks"], flags_final=quality["flags"],
                   labels=labels, panes=("S0", "S7"), timeline=record_timeline(record))
    steps = [(k, s.label) for k, s in sources.items()]
    return vm, steps


def build_working_state(record: ScalpRecord, fitted: Fitted, cache_dir: str | Path, *, labels: list[LabelItem] | None = None, raw: dict | None = None):
    """The state for step-by-step work: the raw signal and every step computed on demand from the working parameters; no final result exists
    (the masks shown are the first-round quality masks). Returns (ViewModel, steps, raw sources to reuse next time)."""
    cache_dir = Path(cache_dir)
    sources = _step_sources(record, fitted, cache_dir, raw)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"]) if hasattr(record, "doctor_events") else []
    keys = list(sources)
    vm = ViewModel(sources, list(fitted.names), record.samples / record.fs, masks_raw=fitted.masks, masks_final=fitted.masks, labels=labels, panes=(keys[0], keys[-1]),
                   timeline=record_timeline(record))
    return vm, [(k, s.label) for k, s in sources.items()], {"S0": sources["S0"], "S1": sources["S1"]}


def make_store(record, folder):
    """The label store of a record: coverage is the whole record, the doctor's LOG is the source of the doctor track."""
    from ..labels.store import LabelStore
    from ..labels.doctor import cmt_marks
    ev = record.doctor_events if hasattr(record, "doctor_events") else {}
    return LabelStore(folder, record.samples / record.fs, ev.get("log", []), grid=1.0 / float(record.fs), doctor_comments=cmt_marks(ev.get("cmt"), getattr(record, "start_local", "")))


def build_raw_state(record, cache_dir: str | Path, labels: list[LabelItem] | None = None):
    """A viewer state for a record that has no processing result yet: only the raw signal (no masks, no steps)."""
    src = ReaderSource(record, record.names, "S0", "原始", Path(cache_dir))
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"]) if hasattr(record, "doctor_events") else []
    vm = ViewModel({"S0": src}, list(record.names), record.samples / record.fs, labels=labels, panes=("S0", "S0"), timeline=record_timeline(record))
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


PLACEHOLDER = "__none__"


def make_placeholder(work_root: Path) -> Path:
    """A minute of zeros (19 scalp channels) that stands in while no record is open, so every page has something to bind to; the pages cover it with a hint."""
    import json

    from ..ingest.channels import CORE_19
    d = Path(work_root) / ".placeholder"
    if not (d / "done.json").exists():
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "signal.npy", np.zeros((len(CORE_19), 250 * 60), np.int16))
        meta = dict(schema=1, kind="eegstudio_scalp_v1", id=PLACEHOLDER, fs=250, samples=250 * 60, start_local="2000-01-01T00:00:00", record_type="eeg_only", patient_key="",
                    channels=[dict(name=n, uv_per_count=0.09765625) for n in CORE_19])
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (d / "doctor_events.json").write_text(json.dumps(dict(log=[], cmt=None)), encoding="utf-8")
        (d / "seeg_registry.json").write_text(json.dumps(dict(contacts=[])), encoding="utf-8")
        (d / "done.json").write_text('{"done": true}', encoding="utf-8")
    return d


def open_app(path: str, work_dir: str, size=(1100, 680), operator: str = "", import_folder: str = ""):  # pragma: no cover - needs a display
    """The window: ① records (a folder of extracted records, EEG and sEEG-file scalp records together, batch processing), ② preprocessing, ③ the viewer with analysis, labelling
    and the doctor's marks. ``path`` is either one record folder (single-record use; ``work_dir`` is that record's work folder) or a folder of records
    (``work_dir`` is the project's work root with one sub-folder per record)."""
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    import sys

    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtQuick import QQuickView

    from ..project import Project
    from ..viewer_core.quality_view import save_overrides
    from . import wave_item  # noqa: F401  (registers the QML type)
    from .analysis_backend import AnalysisBackend
    from .label_backend import LabelBackend
    from .prep_backend import PrepBackend
    from .import_backend import ImportBackend
    from .project_backend import ProjectBackend
    from .timeline_backend import TimelineBackend
    from .timeline_state import build_timeline_state
    from .viewer_backend import ViewerBackend

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    path = Path(path)
    single = (path / "done.json").exists()
    if single:
        rid0 = ScalpRecord(path).meta["id"]
        project = Project(path.parent, work_dir, only=path.name, fixed_work=work_dir)
    else:
        project = Project(path, work_dir)
        first = next((e for e in project.entries() if e.record_type in ("eeg_only", "seeg_with_scalp")), None)
        rid0 = first.id if first is not None else PLACEHOLDER  # an empty project starts with the placeholder and the import page
    cur: dict = {}
    wpv: dict = {"raw": None}  # the raw sources of the working preview (kept: building them again costs a pyramid load)

    def load(rid: str) -> None:
        if rid == PLACEHOLDER:
            from ..pipeline.session import PrepSession
            ph = make_placeholder(project.work_root)
            rec = ScalpRecord(ph)
            work = project.work_root / ".placeholder_work"
            cur.update(id=rid, record=rec, session=PrepSession(rec, work), work=work, cache=work / "viewer_cache", path=str(ph))
            return
        e = project.entry(rid)
        rec = ScalpRecord(e.path)
        session = project.open_session(rid, rec)
        work = project.work_dir(rid)
        cur.update(id=rid, record=rec, session=session, work=work, cache=work / "viewer_cache", path=str(e.path))

    def state():
        record, session, cache = cur["record"], cur["session"], cur["cache"]
        if session.has_result():
            ov = session.result_dir / "qc_overrides.json"
            return (*build_state(record, session.result_dir, cache), load_overrides(ov), lambda o: save_overrides(ov, o))
        return (*build_raw_state(record, cache), [], None)

    def masks_path():
        return str(cur["session"].result_dir / "fitted.json") if cur["session"].has_result() else None

    load(rid0)
    vm, steps, overrides, saver = state()
    backend = ViewerBackend(vm, steps, overrides, operator, on_overrides=saver)
    analysis = AnalysisBackend(backend, cache_dir=cur["cache"])
    backend.stateChanged.connect(analysis.changed)
    prep = PrepBackend(cur["session"], operator)
    labels = LabelBackend(backend, make_store(cur["record"], cur["work"] / "labels"), cur["path"], "scalp", masks_path(), cur["work"] / "detections", operator)

    def open_record(rid: str, force: bool = False) -> None:
        """Hand another record to every page (the previous one is simply left; everything of it is on disk). ``force``: rebuild even for the open record."""
        if rid == cur["id"] and rid != PLACEHOLDER and not force:
            return
        if rid != cur["id"] or rid == PLACEHOLDER:
            load(rid)
            timeline.clear()  # (the timeline of the previous record's patient)
        wpv["raw"] = None
        vm2, steps2, ov2, saver2 = state()
        backend.rebind(vm2, steps2, ov2, saver2)
        analysis.cache_dir = cur["cache"]
        analysis.rebind()
        prep.rebind(cur["session"])
        labels.rebind(make_store(cur["record"], cur["work"] / "labels"), cur["path"], masks_path(), cur["work"] / "detections")

    def switch_workspace(folder: str):
        nonlocal project
        project = Project.for_workspace(folder)
        importer.rebind(project)
        open_record(PLACEHOLDER)  # nothing is open in a freshly opened workspace
        return project

    def build_timeline(progress, cancelled):
        return build_timeline_state(project, cur["id"], progress, cancelled)

    def apply_timeline(res: dict) -> None:
        """All records of the patient in the viewer; the window stays where the person was looking (in the open record)."""
        old = backend.vm
        vm2 = res["vm"]
        vm2.inherit_view(old)
        seg = res["timeline"].segment(cur["id"])
        vp = old.vp(0)
        if seg is not None:
            span = min(vp.span, 600.0, seg.duration)
            vm2.jump_to(seg.offset + (vp.t0 + vp.t1) / 2, span=span)
            vm2.cursor = None if old.cursor is None else seg.offset + old.cursor
        backend.rebind(vm2, res["steps"], [], None)
        backend.set_scope("timeline")
        analysis.rebind()

    def leave_timeline(rid, record_t, mark) -> None:
        """Back to one record (``rid`` None: the one under the middle of the window), at ``record_t`` seconds into it; ``mark``: select that mark of the record."""
        vm_t = backend.vm
        vp = vm_t.vp(0)
        centre = (vp.t0 + vp.t1) / 2
        if rid is None:
            seg = vm_t.timeline.nearest(centre)
            rid = seg.id
            record_t = min(max(centre - seg.offset, 0.0), seg.duration)
        else:
            seg = vm_t.timeline.segment(rid)
        span = min(vp.span, 600.0, seg.duration) if seg is not None else None
        open_record(rid, force=True)
        projects.set_current(rid)
        backend.vm.jump_to(record_t, span=span)
        backend.vm.cursor = record_t if mark else None
        if mark:
            labels.jumpToLine(mark) if cur["record"] is not None and mark in {i["id"] for i in labels._snap.get("lines_all", [])} else labels.select(mark)
        backend.stateChanged.emit()
        backend.refresh()

    timeline = TimelineBackend(backend, build_timeline, apply_timeline, leave_timeline, lambda: cur["id"])
    backend.openRecordAt.connect(lambda rid, t, mark: leave_timeline(rid, t, mark))

    projects = ProjectBackend(project, open_record, "" if rid0 == PLACEHOLDER else rid0, start_page=1 if single else 0, switch_workspace=switch_workspace)
    importer = ImportBackend(project, operator)
    if import_folder:
        importer.setFolder(import_folder)
    importer.imported.connect(projects.refresh)
    prep.operatorChanged.connect(lambda: setattr(importer, "operatorName", prep.operatorName))

    def reload():
        try:  # an exception inside a Qt slot would terminate the process: report it on the page instead
            vm2, steps2, ov2, saver2 = state()
            backend.rebind(vm2, steps2, ov2, saver2)
            analysis.rebind()
            labels.masks_path = masks_path()
            projects.refresh()
        except Exception as e:
            import traceback
            traceback.print_exc()
            prep.report_error(f"结果已保存，但检查页载入失败：{type(e).__name__}: {e}")


    def show_working(key: str, enter: bool) -> None:
        """The working preview: the steps as the parameters stand now, in the viewer. It replaces the stored result's view until the next run."""
        try:
            fitted = cur["session"].working_fitted()
            if fitted is None:
                return
            vm2, steps2, wpv["raw"] = build_working_state(cur["record"], fitted, cur["cache"], raw=wpv["raw"])
            vm2.inherit_view(backend.vm)
            backend.rebind(vm2, steps2, [], None)
            if enter:  # (here and not in the page: the order in which the window and this handler hear the signal is not something to depend on)
                backend.compareWithPrevious(key)
                vp = backend.vm.vp(0)
                if vp.span > 120.0:  # a step is computed on demand for a short window only: do not show a whole record that can only say "zoom in"
                    backend.vm.jump_to(backend.vm.cursor if backend.vm.cursor is not None else (vp.t0 + vp.t1) / 2, span=30.0)
                    backend.stateChanged.emit()
                    backend.refresh()
            analysis.rebind()
        except Exception as e:
            import traceback
            traceback.print_exc()
            prep.report_error(f"预览载入失败：{type(e).__name__}: {e}")

    prep.workingReady.connect(show_working)
    prep.resultReady.connect(reload)
    prep.operatorChanged.connect(lambda: setattr(backend, "operatorName", prep.operatorName))
    prep.operatorChanged.connect(lambda: setattr(labels, "operatorName", prep.operatorName))
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    ctx = view.engine().rootContext()
    for name, obj in (("backend", backend), ("analysis", analysis), ("prep", prep), ("labels", labels), ("project", projects), ("importer", importer), ("timeline", timeline)):
        ctx.setContextProperty(name, obj)
    view.engine().addImageProvider("analysis", analysis.images)
    view._keep = (backend, analysis, prep, cur, labels, projects, importer, timeline)  # the Python objects live as long as the window
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Main.qml")))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit("QML errors: " + "; ".join(e.toString() for e in view.errors()))
    view.resize(*size)
    view.show()
    root = view.rootObject()
    backend.set_items([[root.findChild(wave_item.WaveItem, f"wave_{p}_{l}") for l in (0, 1)] for p in (0, 1)])
    return app, view, backend, prep, analysis
