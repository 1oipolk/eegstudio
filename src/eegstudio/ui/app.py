"""Assemble the viewer for one extracted record and its processed result, and (optionally) open it in a window.

``build_state`` is Qt-free and tested; ``open_viewer`` creates the QML window. Environment: ``QSG_RHI_BACKEND`` is NOT forced here; on the
development machine D3D11 on the default adapter is the configuration that was checked in small windows (see docs).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import numpy as np

from ..ingest.scalp_record import ScalpRecord
from ..pipeline.runner import SNAPSHOTS, Fitted
from ..viewer_core.quality_view import load_overrides, load_quality
from ..viewer_core.source import ArraySource, ReaderSource, StepSource
from ..viewer_core.viewmodel import LabelItem, ViewModel

# onset words of the doctor's LOG (the legacy rule plus the 'EEGs' / 'Ss' tokens agreed for the new software); candidates only, never final labels
ONSET = re.compile(r"(?<![A-Za-z0-9_])SA[0-9*+\-]*(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])(?:seizure|sezure)s?(?![A-Za-z0-9_])|癫痫|癲癇|发作|發作|"
                   r"(?<![A-Za-z0-9_])(?:EEGs|Ss)(?![A-Za-z0-9_])", re.I)
END = re.compile(r"epc|end", re.I)


def doctor_flags(events: list[dict]) -> list[LabelItem]:
    """Flags for LOG events that look like seizure onsets (text containing an end word is not an onset)."""
    return [LabelItem("doctor", float(e["time_seconds"]), None, e["text"]) for e in events if ONSET.search(e["text"]) and not END.search(e["text"])]


def build_state(record: ScalpRecord, processed: str | Path, cache_dir: str | Path, *, labels: list[LabelItem] | None = None):
    """Returns (ViewModel, steps) for a record, its pipeline result folder (processed.npy, fitted.json, quality.json, report.json) and a cache folder."""
    processed, cache_dir = Path(processed), Path(cache_dir)
    fitted = Fitted.from_json(json.loads((processed / "fitted.json").read_text(encoding="utf-8")))
    report = json.loads((processed / "report.json").read_text(encoding="utf-8"))
    quality = load_quality(processed)
    names = list(fitted.names)
    enabled = {s["name"]: s["enabled"] for s in report["steps"]}
    read = lambda a, b: record.read_uv(a, b, names).astype(np.float64)
    sources = {"S0": ReaderSource(record, record.names, "S0", "原始", cache_dir)}
    raw_base = np.array([sources["S0"].baseline()[sources["S0"].names.index(n)] for n in names], np.float32)
    keys = ["S1", "S2", "S3"] + (["S4"] if enabled.get("asr") else []) + (["S5"] if enabled.get("reref") else []) + ["S6"]
    for k in keys:
        if k == "S1":  # the signal is unchanged by the quality step: same data as S0, the masks are its product
            sources["S1"] = ReaderSource(record, record.names, "S1", SNAPSHOTS["S1"], cache_dir)
        else:
            # steps before the high-pass still carry each channel's DC offset: show them around the raw record's baseline
            base = raw_base if k == "S2" else None
            sources[k] = StepSource(k, read, record.samples, fitted, baseline=base)
    out_fs = fitted.config["processing"]["output_hz"]
    sources["S7"] = ArraySource("S7", SNAPSHOTS["S7"], names, out_fs, np.load(processed / "processed.npy", mmap_mode="r"), first_block=16)
    if labels is None:
        labels = doctor_flags(record.doctor_events["log"])
    vm = ViewModel(sources, names, record.samples / record.fs, masks_raw=fitted.masks, masks_final=quality["masks"], flags_final=quality["flags"],
                   labels=labels, panes=("S0", "S7"))
    steps = [(k, s.label) for k, s in sources.items()]
    return vm, steps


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
    analysis = AnalysisBackend(backend, cache_dir=cache)
    backend.stateChanged.connect(analysis.changed)
    view.engine().rootContext().setContextProperty("backend", backend)
    view.engine().rootContext().setContextProperty("analysis", analysis)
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
