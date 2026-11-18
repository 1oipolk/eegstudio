"""Detector names -> adapters, the subprocess job, and conversion of detections to candidates for the label store (no torch import at module level)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from ..labels.rules import Candidate
from .base import Detection, Detector

ROOT = Path(__file__).resolve().parents[3]
WORKER = Path(__file__).with_name("worker.py")
NAMES = ("EventNet", "DINO-EEG")


def make_detector(name: str, **params) -> Detector:
    if name == "EventNet":
        from .eventnet import EventNetDetector
        return EventNetDetector(**params)
    if name == "DINO-EEG":
        from .dino_detector import DinoDetector
        return DinoDetector(**params)
    raise KeyError(f"unknown detector {name!r}")


def detector_python() -> str:
    """The isolated environment with torch (EEGSTUDIO_DETECT_PYTHON overrides)."""
    env = os.environ.get("EEGSTUDIO_DETECT_PYTHON")
    if env:
        return env
    cand = ROOT / "envs" / "detect" / ".venv" / "Scripts" / "python.exe"
    return str(cand) if cand.exists() else sys.executable


def to_candidates(det: Detector, events: list[Detection], threshold: float, weights_hash: str = "") -> list[Candidate]:
    out = []
    for e in events:
        cid = "mdl-" + hashlib.sha1(f"{det.spec.name}|{round(e.start)}|{round(e.end)}".encode()).hexdigest()[:10]
        out.append(Candidate(cid, "model", e.start, e.end, f"{det.spec.name} {e.score:.2f}", False, e.score, tuple(e.channels),
                             dict(detector=det.spec.name, version=det.spec.version, threshold=threshold, weights_hash=weights_hash)))
    return out


def run_job(job: dict, progress=None, cancelled=None, python: str | None = None) -> dict:
    """Run one scan in the detector environment. ``progress(fraction, message)``; ``cancelled()`` terminates the process (finished chunks stay in the cache).
    Returns the worker's final message (``folder``, ``key``, ``detections``); raises RuntimeError with the worker's error text."""
    with tempfile.TemporaryDirectory() as tmp:
        jf = Path(tmp) / "job.json"
        jf.write_text(json.dumps(job), encoding="utf-8")
        proc = subprocess.Popen([python or detector_python(), "-X", "utf8", "-u", str(WORKER), str(jf)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        err: list[str] = []
        threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True).start()
        final: dict = {}
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                if cancelled and cancelled() and proc.poll() is None:
                    proc.terminate()
                    return
                stop.wait(0.2)

        threading.Thread(target=watch, daemon=True).start()
        try:
            for line in proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "progress" in msg and progress:
                    progress(float(msg["progress"]), msg.get("msg", ""))
                if msg.get("done") or msg.get("error"):
                    final = msg
            proc.wait()
        finally:
            stop.set()
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
        if final.get("error") or proc.returncode != 0 or not final.get("done"):
            raise RuntimeError(final.get("error") or (err[0][-800:] if err else f"worker exited with {proc.returncode}"))
        return final
