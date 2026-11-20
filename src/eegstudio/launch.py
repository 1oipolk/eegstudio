"""Starting the application without arguments (the packaged EEGStudio.cmd) and a self check of an installation.

``start``: opens the work folder given, else the last one used (kept in ``~/.eegstudio/settings.json``), else a default one in the user's folder; the records
page lets the person open or create another one (it is remembered).
``selfcheck``: what is installed and whether it works: the runtime and its packages, the graphics adapters, the detector environment (torch, CUDA), the models
(EventNet, DINO-EEG), and a real run of the detector on a minute of zeros (the whole chain: subprocess, model loading, inference).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SETTINGS = Path.home() / ".eegstudio" / "settings.json"
DEFAULT_WORK = Path.home() / "EEGStudio" / "工作区"


def _settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    except (OSError, ValueError):
        return {}


def last_workspace() -> Path | None:
    w = _settings().get("last_workspace")
    return Path(w) if w and Path(w).exists() else None


def remember_workspace(work: str | Path) -> None:
    try:
        d = _settings()
        d["last_workspace"] = str(Path(work).resolve())
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def choose_workspace(work: str | Path | None = None) -> Path:
    """The work folder to open: the one given, the last one used, or the default (created)."""
    w = Path(work) if work else (last_workspace() or DEFAULT_WORK)
    w.mkdir(parents=True, exist_ok=True)
    return w


def start(work: str | Path | None = None, operator: str = "", size=(1400, 860), gpu: str | None = None) -> int:  # pragma: no cover - opens a window
    from .project import Project
    from .ui import app as app_mod
    w = choose_workspace(work)
    project = Project.for_workspace(w)
    project.records_dir.mkdir(parents=True, exist_ok=True)
    remember_workspace(w)
    app_mod.WORKSPACE_LISTENERS.append(remember_workspace)
    app, view, *_ = app_mod.open_app(str(project.records_dir), str(w), size=size, operator=operator, gpu=gpu)
    ms = os.environ.get("EEGSTUDIO_AUTOCLOSE_MS")  # for the package's smoke test: close the window by itself
    if ms:
        from PyQt6.QtCore import QTimer
        shot = os.environ.get("EEGSTUDIO_SHOT")  # and save a picture of the window just before
        if shot:
            QTimer.singleShot(max(0, int(ms) - 1500), lambda: view.grabWindow().save(shot))
        QTimer.singleShot(int(ms), app.quit)
    code = app.exec()
    view._keep[5].wait_idle(5000)
    return code


# ---------------------------------------------------------------------------------------------------- self check
def _version(mod: str) -> str:
    try:
        from importlib.metadata import version
        return version(mod)
    except Exception:
        return "（没有）"


def selfcheck(run_model: bool = True) -> dict:
    """Everything the program needs, checked; returns a report (also printed by the command)."""
    from .detectors import registry
    from .ui import gpu
    rep: dict = dict(python=sys.version.split()[0], executable=sys.executable, packages={m: _version(m) for m in ("numpy", "scipy", "PyQt6")})
    ads = gpu.adapters()
    rep["adapters"] = [a["text"] for a in gpu.unique(ads)]
    chosen = gpu.pick(ads, gpu.load_choice())
    rep["adapter_used"] = chosen["text"] if chosen else "系统默认"
    py = registry.detector_python()
    rep["detect_python"] = py
    if not Path(py).exists():
        rep["torch"] = "没有检测环境（打包时用了 --no-detect？模型不能运行，其余功能不受影响）"
    else:
        try:
            out = subprocess.run([py, "-c", "import torch, sys; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"],
                                 capture_output=True, text=True, timeout=300)
            rep["torch"] = out.stdout.strip() or ("错误：" + out.stderr.strip()[-300:])
        except Exception as e:
            rep["torch"] = f"错误：{type(e).__name__}: {e}"
    rep["models"] = {n: registry.available(n) for n in registry.NAMES}
    if run_model and rep["models"].get("EventNet", (False, ""))[0]:
        from .ui.app import make_placeholder
        with tempfile.TemporaryDirectory() as tmp:
            rec = make_placeholder(Path(tmp))
            t = time.time()
            try:
                res = registry.run_job(dict(detector="EventNet", params={}, chunk_s=60.0,
                                            records=[dict(id="selfcheck", record=str(rec), kind="scalp", masks=None, cache=str(Path(tmp) / "det"), a=0.0, b=None)]))
                ok = bool(res.get("results")) and not res.get("failed")
                rep["eventnet_run"] = f"{'正常' if ok else '失败'}（{time.time() - t:.1f} 秒）" + ("" if ok else f"：{res.get('failed')}")
            except Exception as e:
                rep["eventnet_run"] = f"失败：{type(e).__name__}: {str(e)[-300:]}"
    return rep


def print_report(rep: dict) -> None:
    print("EEG 工作台 自检")
    print(f"  Python {rep['python']}  ({rep['executable']})")
    print("  包：" + "，".join(f"{k} {v}" for k, v in rep["packages"].items()))
    print("  显卡：" + ("；".join(rep["adapters"]) or "（检测不到）"))
    print(f"  显示用：{rep['adapter_used']}")
    print(f"  检测环境：{rep['detect_python']}")
    print(f"  torch：{rep['torch']}")
    for name, (ok, why) in rep["models"].items():
        print(f"  模型 {name}：{'已安装' if ok else '未安装'}（{why}）")
    if "eventnet_run" in rep:
        print(f"  EventNet 实际运行：{rep['eventnet_run']}")


def main_selfcheck(run_model: bool = True) -> int:
    rep = selfcheck(run_model)
    print_report(rep)
    bad = [n for n, (ok, _) in rep["models"].items() if n == "EventNet" and not ok] or ("eventnet_run" in rep and not rep["eventnet_run"].startswith("正常"))
    return 1 if bad else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main_selfcheck())
