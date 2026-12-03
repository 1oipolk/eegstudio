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
from ..pipeline.masks import annotated
from ..pipeline.runner import DEFAULT_ORDER, SNAPSHOTS, TAP_KEYS, Fitted
from ..viewer_core.quality_view import load_overrides, load_quality
from ..viewer_core.reference import snapshot_reference
from ..viewer_core.source import ArraySource, ReaderSource, StagedSource, StepSource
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


def _step_sources(record: ScalpRecord, fitted: Fitted, cache_dir: Path, raw: dict | None = None, stages: dict | None = None) -> dict:
    """The raw signal and every step that is switched on in ``fitted.config`` (steps left out have no picture of their own), in the order they run.
    ``raw``: the raw sources of an earlier call (building them again costs a pyramid load). ``stages``: {snapshot key: file} of the steps that were run over the whole
    record: those are drawn from their stored envelope at any zoom (the others are computed on demand, a short span only)."""
    from ..pipeline import cards as cd
    names = list(fitted.names)
    cfg = fitted.config
    order = list(cfg["processing"].get("order", DEFAULT_ORDER))
    read = lambda a, b: record.read_uv(a, b, names).astype(np.float64)
    raw = dict(raw or {})  # S1: the signal is unchanged by the quality step, the masks are its product; whatever of the two is missing is built
    if "S0" not in raw:
        raw["S0"] = ReaderSource(record, record.names, "S0", "原始", cache_dir)
    if "S1" not in raw:
        raw["S1"] = ReaderSource(record, record.names, "S1", SNAPSHOTS["S1"], cache_dir)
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
            base = raw_base if before_hp else None
            f = (stages or {}).get(k)
            sources[k] = StagedSource(k, read, record.samples, fitted, f, baseline=base) if f is not None and Path(f).exists() else StepSource(k, read, record.samples, fitted, baseline=base)
    return sources


def build_state(record: ScalpRecord, processed: str | Path, cache_dir: str | Path, *, labels: list[LabelItem] | None = None, raw: dict | None = None):
    """Returns (ViewModel, steps) for a record, its pipeline result folder (processed.npy, fitted.json, quality.json, report.json) and a cache folder."""
    processed, cache_dir = Path(processed), Path(cache_dir)
    fitted = Fitted.from_json(json.loads((processed / "fitted.json").read_text(encoding="utf-8")))
    quality = load_quality(processed)
    names = list(fitted.names)
    kept = processed / "stages"  # a run keeps the envelope of every stage with its result
    sources = _step_sources(record, fitted, cache_dir, raw if raw and "S1" in raw else None, {p.stem: p for p in kept.glob("*.npz")} if kept.exists() else None)
    out_fs = output_rate(fitted.config["processing"], fitted.fs)
    sources["S7"] = ArraySource("S7", SNAPSHOTS["S7"], fitted.rows, out_fs, np.load(processed / "processed.npy", mmap_mode="r"), first_block=16, cache=processed / "pyramid.npz",
                                reference=snapshot_reference("S7", fitted.config), left_out=set(names) - set(fitted.rows))  # (the pairs of a bipolar run, else the electrodes)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"])
    vm = ViewModel(sources, names, record.samples / record.fs, masks_raw=annotated(fitted.masks), masks_final=quality["masks"], flags_final=quality["flags"],
                   labels=labels, panes=("S0", "S7"), timeline=record_timeline(record))
    steps = [(k, s.label) for k, s in sources.items()]
    return vm, steps


def build_working_state(record: ScalpRecord, fitted: Fitted, cache_dir: str | Path, *, labels: list[LabelItem] | None = None, raw: dict | None = None, stages: dict | None = None):
    """The state for step-by-step work: the raw signal and every step computed on demand from the working parameters; no final result exists
    (the masks shown are the first-round quality masks). Returns (ViewModel, steps, raw sources to reuse next time)."""
    cache_dir = Path(cache_dir)
    sources = _step_sources(record, fitted, cache_dir, raw, stages)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"]) if hasattr(record, "doctor_events") else []
    keys = list(sources)
    vm = ViewModel(sources, list(fitted.names), record.samples / record.fs, masks_raw=annotated(fitted.masks), masks_final=annotated(fitted.masks), flags_final=annotated(fitted.flags), labels=labels, panes=(keys[0], keys[-1]),
                   timeline=record_timeline(record))
    return vm, [(k, s.label) for k, s in sources.items()], {"S0": sources["S0"], "S1": sources["S1"]}


def make_store(record, folder):
    """The label store of a record: coverage is the whole record, the doctor's LOG is the source of the doctor track."""
    from ..labels.store import LabelStore
    from ..labels.doctor import cmt_marks
    ev = record.doctor_events if hasattr(record, "doctor_events") else {}
    return LabelStore(folder, record.samples / record.fs, ev.get("log", []), grid=1.0 / float(record.fs), doctor_comments=cmt_marks(ev.get("cmt"), getattr(record, "start_local", "")))


def build_raw_state(record, cache_dir: str | Path, labels: list[LabelItem] | None = None, raw: dict | None = None):
    """A viewer state for a record that has no processing result yet: only the raw signal (no masks, no steps)."""
    src = (raw or {}).get("S0") or ReaderSource(record, record.names, "S0", "原始", Path(cache_dir))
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
    backend.set_mask_items([root.findChild(wave_item.MaskItem, f"masks_{p}") for p in (0, 1)])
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


WORKSPACE_LISTENERS: list = []  # called with the folder after the person opens another work folder (the packaged start remembers it)


def build_app(path: str, work_dir: str, operator: str = "", import_folder: str = "", with_seeg: bool = True, branch: str | None = None) -> dict:
    """Everything of the window except the window (no display needed, tested headless): the project, the viewer with its analysis, labelling and timeline, the preprocessing
    page's backend, the import and export backends, and the closures that connect them. Returns the pieces in a dict (``open_app`` puts them in a window).
    ``with_seeg``: the sEEG branch is part of the same application (``shell.attach_seeg``: ``parts["shell"]``, ``parts["seeg"]``); ``branch`` is the one the window starts on.
    ``get_project()`` is the project now (it changes when another work folder is opened)."""
    from ..labels.group import GroupLabels
    from ..pipeline.group import PROCESSABLE, GroupSession
    from ..project import Project
    from .analysis_backend import AnalysisBackend
    from .export_backend import ExportBackend
    from .import_backend import ImportBackend
    from .label_backend import LabelBackend
    from .prep_backend import PrepBackend
    from .project_backend import ProjectBackend
    from .timeline_backend import TimelineBackend
    from .timeline_state import StateCache, build_timeline_state
    from .viewer_backend import ViewerBackend

    path = Path(path)
    single = (path / "done.json").exists()
    if single:
        rid0 = ScalpRecord(path).meta["id"]
        project = Project(path.parent, work_dir, only=path.name, fixed_work=work_dir)
    else:
        project = Project(path, work_dir)
        first = next((e for e in project.entries() if e.record_type in ("eeg_only", "seeg_with_scalp")), None)
        rid0 = first.id if first is not None else PLACEHOLDER  # an empty project starts with the placeholder and the import page
    hooks: dict = {"eeg_active": lambda: True, "record_requested": None, "workspace": []}  # (the window's shell: whether the EEG branch is the one shown, who gets a record asked for in the viewer, who hears of another work folder)
    cur: dict = {}
    grp: dict = {"g": None, "fitted": None}  # the group (all records of the work folder preprocessed as one); fitted: the working preview of the timeline (None: stored results)
    tl_cache = StateCache()
    after: dict = {}  # what to do once the timeline has been rebuilt (show a step against the previous one, go to a record, scan)
    bound: dict = {"records": None}  # the records whose label stores the labelling page holds

    def make_group():
        g = GroupSession(project) if any(e.record_type in PROCESSABLE for e in project.entries()) else None
        grp["g"] = g if g is not None and len(g) else None
        grp["fitted"] = None
        tl_cache.clear()
        bound["records"] = None
        return grp["g"]

    def prep_session():
        """What the preprocessing page works on: the whole group, or (nothing to process yet) the placeholder record's session."""
        return grp["g"] if grp["g"] is not None else cur["session"]

    def timeline_entries():
        """The records on the timeline: those of the open record's patient (a work folder may hold several patients)."""
        g = grp["g"]
        if g is None:
            return []
        mine = next((e.patient_key for e in g.entries if e.id == cur.get("id")), None)
        return [e for e in g.entries if mine is None or e.patient_key == mine]

    def has_timeline() -> bool:
        return len(timeline_entries()) >= 1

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
        """The viewer's state for the open record alone (only until the timeline is built, or for the placeholder)."""
        record, session, cache = cur["record"], cur["session"], cur["cache"]
        plain = session.stored_qc()
        base = None if plain is None else plain.masks
        if session.has_result():
            vm, steps = build_state(record, session.result_dir, cache)
        else:
            vm, steps = build_raw_state(record, cache)
        return vm, steps, session.overrides(), session.save_overrides, base

    def masks_path():
        return str(cur["session"].result_dir / "fitted.json") if cur["session"].has_result() else None

    def group_cache() -> Path:
        return project.work_root / "group" / "viewer_cache" if grp["g"] is not None and not single else cur["cache"]

    load(rid0)
    make_group()
    vm, steps, overrides, saver, base = state()
    backend = ViewerBackend(vm, steps, overrides, operator, on_overrides=saver)
    backend.rebind(vm, steps, overrides, saver, base)
    analysis = AnalysisBackend(backend, cache_dir=cur["cache"])
    backend.stateChanged.connect(analysis.changed)
    prep = PrepBackend(prep_session(), operator)
    labels = LabelBackend(backend, make_store(cur["record"], cur["work"] / "labels"), cur["path"], "scalp", masks_path(), cur["work"] / "detections", operator)
    backend.overridesChanged.connect(prep.external_change)  # a stretch marked bad changes the preview and makes results stale

    def apply_locks() -> None:
        if not hooks["eeg_active"]():  # (the viewer shows another branch: its own locks, not the EEG page's)
            return
        backend.set_locked(prep.lockedStages if prep.workActive else [])

    prep.changed.connect(apply_locks)

    def bind_labels(tl) -> None:
        """The label stores of every record on the timeline, as one (rebuilt only when the records changed; the detector inputs follow new results)."""
        recs, parts = [], []
        for seg in tl.segments:
            e = project.entry(seg.id)
            rec = tl_cache.records.get(seg.id) or ScalpRecord(e.path)
            work = project.work_dir(seg.id)
            session = project.open_session(seg.id, rec)
            recs.append(dict(id=seg.id, path=str(e.path), kind="scalp", masks=str(session.result_dir / "fitted.json") if session.has_result() else None, cache=str(work / "detections"),
                             result=str(session.result_dir) if session.has_result() else None))
            parts.append((seg, rec, work))
        key = tuple((s.id, s.offset, s.duration) for s, _, _ in parts)
        if bound["records"] != key:
            bound["records"] = key
            labels.rebind(GroupLabels([(seg, make_store(rec, work / "labels")) for seg, rec, work in parts]), records=recs)
        else:
            labels.set_inputs(recs)
            labels._changed()  # (the new view state has no labels of its own: draw them again)

    def jump_to_record(rid: str) -> None:
        seg = backend.vm.timeline.segment(rid)
        if seg is not None:
            span = min(max(backend.vm.vp(0).span, 30.0), 600.0, seg.duration)
            backend.vm.jump_to(seg.offset + span / 2, span=span)
            backend.vm.cursor = None
            backend.stateChanged.emit()
            backend.refresh()

    def open_record(rid: str, force: bool = False) -> None:
        """A record is chosen (the records page, a new workspace). With a timeline the viewer goes to that record on it; the placeholder (nothing to show yet) is the only
        state shown on its own."""
        if rid == cur.get("id") and rid != PLACEHOLDER and not force:
            if backend.scope == "timeline":
                jump_to_record(rid)
            return
        patient = next((e.patient_key for e in project.entries() if e.id == cur.get("id")), None)
        load(rid)
        if rid != PLACEHOLDER and has_timeline():
            mine = next((e.patient_key for e in project.entries() if e.id == rid), None)
            if backend.scope == "timeline" and mine == patient and backend.vm.timeline.segment(rid) is not None:
                jump_to_record(rid)
            else:
                after["jump"] = rid
                bound["records"] = None
                timeline.refresh()
            return
        timeline.invalidate()
        timeline.clear()
        show_single()
        prep.rebind(prep_session())

    def show_single() -> None:
        """The open record alone in the viewer, the analysis and the labelling page (until the timeline is built, or when there is none)."""
        vm2, steps2, ov2, saver2, base2 = state()
        vm2.inherit_view(backend.vm)
        backend.rebind(vm2, steps2, ov2, saver2, base2)
        analysis.cache_dir = cur["cache"]
        analysis.rebind()
        bound["records"] = None
        labels.rebind(make_store(cur["record"], cur["work"] / "labels"), cur["path"], masks_path(), cur["work"] / "detections")

    def refresh_workspace(open_first: bool = True) -> None:
        """The records of the work folder changed (imported, or another folder opened): a new group, the page and the viewer follow."""
        project.entries(refresh=True)
        make_group()
        first = next((e.id for e in project.entries() if e.record_type in PROCESSABLE), None)
        if open_first and first is not None and (cur["id"] == PLACEHOLDER or cur["id"] not in {e.id for e in project.entries()}):
            load(first)
            projects.set_current(first)
        elif first is None and cur["id"] != PLACEHOLDER:
            if hooks["eeg_active"]():
                open_record(PLACEHOLDER)
            else:
                load(PLACEHOLDER)  # (the window shows the other branch: the EEG view is rebuilt when the person comes back to it)
            projects.set_current("")
        prep.rebind(prep_session())
        projects.refresh()
        if has_timeline():
            timeline.refresh()

    def switch_workspace(folder: str):
        nonlocal project
        project = Project.for_workspace(folder)
        importer.rebind(project)
        exporter.rebind(project)
        open_record(PLACEHOLDER)  # nothing is open in a freshly opened workspace
        projects.set_current("")
        refresh_workspace()
        for fn in WORKSPACE_LISTENERS:
            fn(folder)
        for fn in hooks["workspace"]:
            fn(folder)
        return project

    def build_timeline(progress, cancelled):
        entries = timeline_entries()
        fitted = grp["fitted"]
        sub = None if fitted is None else {e.id: fitted[e.id] for e in entries if e.id in fitted}
        return build_timeline_state(project, entries=entries, fitted=sub, cache=tl_cache, progress=progress, cancelled=cancelled)

    def apply_timeline(res: dict) -> None:
        """All records of the patient in the viewer; the window stays where the person was looking."""
        old = backend.vm
        vm2 = res["vm"]
        vm2.inherit_view(old)
        if backend.scope != "timeline":  # coming from the state of one record (the start, or the placeholder): the same moment of that record
            seg = res["timeline"].segment(cur["id"])
            vp = old.vp(0)
            if seg is not None and abs(old.duration - seg.duration) < 1e-6:
                vm2.jump_to(seg.offset + (vp.t0 + vp.t1) / 2, span=min(vp.span, 600.0, seg.duration))
                vm2.cursor = None if old.cursor is None else seg.offset + old.cursor
        backend.rebind(vm2, res["steps"], res["overrides"], res["save_overrides"], res["base_masks"])
        backend.set_scope("timeline")
        analysis.cache_dir = group_cache()
        analysis.rebind()
        bind_labels(res["timeline"])
        key = after.pop("compare", None)
        if key is not None:
            backend.compareWithPrevious(key)
            vp = backend.vm.vp(0)
            if vp.span > 120.0:  # a step is computed on demand for a short window only: do not show a whole timeline that can only say "zoom in"
                backend.vm.jump_to(backend.vm.cursor if backend.vm.cursor is not None else (vp.t0 + vp.t1) / 2, span=30.0)
                backend.stateChanged.emit()
                backend.refresh()
        apply_locks()
        rid = after.pop("jump", None)
        if rid is not None:
            jump_to_record(rid)
        if after.pop("scan", False):
            labels.startScan("all")

    def view_record(rid: str) -> None:
        """A row of the record table was clicked: that record on the timeline."""
        projects.set_current(rid)
        open_record(rid)

    timeline = TimelineBackend(backend, build_timeline, apply_timeline, lambda: cur["id"])
    backend.recordRequested.connect(lambda rid: (hooks["record_requested"] or open_record)(rid))

    projects = ProjectBackend(project, open_record, "" if rid0 == PLACEHOLDER else rid0, start_page=1 if single else 0, switch_workspace=switch_workspace)
    projects.viewRequested.connect(view_record)
    importer = ImportBackend(project, operator)
    exporter = ExportBackend(project, make_store, operator)
    if import_folder:
        importer.setFolder(import_folder)
    importer.imported.connect(lambda: refresh_workspace())
    prep.operatorChanged.connect(lambda: setattr(importer, "operatorName", prep.operatorName))

    def reload():
        """A run finished: the viewer shows the stored results again (and, when asked for on the preprocessing page, the detector scans every record)."""
        try:  # an exception inside a Qt slot would terminate the process: report it on the page instead
            grp["fitted"] = None
            projects.refresh()
            if not hooks["eeg_active"]():  # (the window shows the sEEG branch: the EEG view is rebuilt when the person comes back to it)
                return
            if prep.autoDetect:
                after["scan"] = True
            if has_timeline():
                timeline.refresh()
            else:
                vm2, steps2, ov2, saver2, base2 = state()
                backend.rebind(vm2, steps2, ov2, saver2, base2)
                analysis.rebind()
                labels.set_masks({labels.records[0]["id"]: masks_path()} if labels.records else {})
                if after.pop("scan", False):
                    labels.startScan("all")
        except Exception as e:
            import traceback
            traceback.print_exc()
            prep.report_error(f"结果已保存，但检查页载入失败：{type(e).__name__}: {e}")

    def show_working(key: str, enter: bool) -> None:
        """The working preview: the steps as the parameters stand now, in the viewer, for all records on the timeline. It replaces the stored results' view until the next run."""
        if not hooks["eeg_active"]():
            return
        try:
            g = grp["g"]
            fitted = g.working_fitted() if g is not None else cur["session"].working_fitted()
            if fitted is None:
                return
            if has_timeline():
                grp["fitted"] = fitted
                if enter:
                    after["compare"] = key
                timeline.refresh()
                return
            fit = fitted[cur["id"]] if isinstance(fitted, dict) else fitted
            vm2, steps2, _ = build_working_state(cur["record"], fit, cur["cache"], stages=cur["session"].stage_files())
            vm2.inherit_view(backend.vm)
            plain = cur["session"].stored_qc()
            backend.rebind(vm2, steps2, cur["session"].overrides(), cur["session"].save_overrides, None if plain is None else plain.masks)
            if enter:  # (here and not in the page: the order in which the window and this handler hear the signal is not something to depend on)
                backend.compareWithPrevious(key)
            analysis.rebind()
            apply_locks()
        except Exception as e:
            import traceback
            traceback.print_exc()
            prep.report_error(f"预览载入失败：{type(e).__name__}: {e}")

    def scan_now() -> None:
        """The preprocessing page's "scan every record now"."""
        labels.startScan("all")

    prep.workingReady.connect(show_working)
    prep.resultReady.connect(reload)
    prep.scanRequested.connect(scan_now)

    def detect_to_labels() -> None:  # S8 on the preprocessing page -> the labelling page
        d = prep.detect_settings()
        labels.set_scan_options(detectors=d["detectors"], source=d["source"])

    def labels_to_detect() -> None:  # the judging page changed the model / its input -> S8
        prep.set_detectors(list(labels.runDetectors))
        prep.setDetectOption("source", labels.source)

    prep.detectChanged.connect(detect_to_labels)
    labels.optionsChanged.connect(labels_to_detect)
    detect_to_labels()
    prep.operatorChanged.connect(lambda: setattr(backend, "operatorName", prep.operatorName))
    prep.operatorChanged.connect(lambda: setattr(labels, "operatorName", prep.operatorName))
    prep.operatorChanged.connect(lambda: setattr(exporter, "operator", prep.operatorName))
    parts = dict(backend=backend, analysis=analysis, prep=prep, labels=labels, projects=projects, importer=importer, timeline=timeline, exporter=exporter, cur=cur, grp=grp,
                bound=bound, after=after, single=single, has_timeline=has_timeline, open_record=open_record, refresh_workspace=refresh_workspace, switch_workspace=switch_workspace,
                build_timeline=build_timeline, apply_timeline=apply_timeline, bind_labels=bind_labels, jump_to_record=jump_to_record, group_cache=group_cache, masks_path=masks_path,
                make_store=make_store, apply_locks=apply_locks, get_project=lambda: project, operator=operator, load=load, hooks=hooks, show_single=show_single)
    if with_seeg:
        from .shell import attach_seeg
        attach_seeg(parts, branch)
    return parts



def make_app_view(parts: dict, size=(1100, 680), gpu_backend=None):  # pragma: no cover - needs Qt Quick (tested by tools/seeg_ui_check.py --unified on the offscreen platform)
    """The window's QML view for ``parts`` (from ``build_app``), not shown: the backends as context properties, the image providers, the viewer's scene-graph items."""
    from PyQt6.QtCore import QUrl
    from PyQt6.QtQuick import QQuickView

    from . import wave_item

    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    ctx = view.engine().rootContext()
    for name, key in (("backend", "backend"), ("analysis", "analysis"), ("prep", "prep"), ("labels", "labels"), ("project", "projects"), ("importer", "importer"), ("timeline", "timeline"),
                      ("exporter", "exporter"), ("shell", "shell"), ("seeg", "seeg"), ("merged", "merged"),
                      ("seegPrep", "seeg_prep")):
        ctx.setContextProperty(name, parts[key])
    if gpu_backend is not None:
        ctx.setContextProperty("gpu", gpu_backend)
    view.engine().addImageProvider("analysis", parts["analysis"].images)
    view.engine().addImageProvider("seeg", parts["seeg"].images)
    view._keep = (parts["backend"], parts["analysis"], parts["prep"], parts["cur"], parts["labels"], parts["projects"], parts["importer"], parts["timeline"], parts["grp"], gpu_backend,
                  parts["exporter"], parts)  # the Python objects live as long as the window
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Main.qml")))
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


def open_app(path: str, work_dir: str, size=(1100, 680), operator: str = "", import_folder: str = "", gpu: str | None = None, branch: str | None = None):  # pragma: no cover - needs a display
    """The window: ① records (a folder of extracted records, EEG and sEEG-file scalp records together), ② preprocessing (all records together), ③ the viewer with
    analysis, labelling and the doctor's marks. ``path`` is either one record folder (single-record use; ``work_dir`` is that record's work folder) or a folder
    of records (``work_dir`` is the project's work root with one sub-folder per record).

    The viewer has ONE scope: every record of the patient on one timeline (one record is a timeline of one). Judging, drafting, marking bad stretches, analysing
    and the detector scans are done on it directly; each action goes to the record it falls in (see ``labels.group``)."""
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    import sys

    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtQuick import QQuickView

    from . import gpu as gpu_mod
    from . import wave_item  # noqa: F401  (registers the QML type)

    gpu_info = gpu_mod.apply(gpu)  # which graphics adapter draws the window: before the first window exists (the discrete GPU unless the person chose otherwise)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    parts = build_app(path, work_dir, operator, import_folder, True, branch)
    backend, analysis, prep, labels, projects, importer, timeline, exporter = (parts[k] for k in ("backend", "analysis", "prep", "labels", "projects", "importer", "timeline", "exporter"))
    gpu_be = gpu_mod.backend(gpu_info)
    view = make_app_view(parts, size, gpu_be)
    view.show()
    backend, timeline, prep, analysis, has_timeline = parts["backend"], parts["timeline"], parts["prep"], parts["analysis"], parts["has_timeline"]
    if has_timeline():  # the records of the work folder are one timeline: that is what the viewer shows
        QTimer.singleShot(0, timeline.refresh)
    return app, view, backend, prep, analysis
