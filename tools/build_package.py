"""Build the portable Windows package of EEG Studio (a folder; nothing is installed on the target machine).

    .venv/Scripts/python.exe -X utf8 tools/build_package.py [--out dist/EEGStudio] [--no-detect] [--clean]

Layout of the package:
    EEGStudio.cmd        start the application (the last work folder, or a default one)
    自检.cmd             check the installation (runtime, graphics adapters, torch/CUDA, models, a real EventNet run)
    命令行.cmd           a console with the environment set (eegstudio … commands)
    runtime\\            Python 3.12 (python-build-standalone, relocatable) + numpy, scipy, PyQt6
    app\\eegstudio\\      the program
    detect\\             Python 3.12 + torch (CUDA 12.8; runs on the CPU without an NVIDIA GPU) for the models (a subprocess)
    models\\eventnet\\    EventNet (baseline): code, weights, MIT licence, citation
    models\\dino_eeg\\    where DINO-EEG goes (not distributed: its repository has no licence)
    docs\\               the user manual and the technical manual (HTML)

The runtimes are the base interpreter of the development environments plus the packages already installed and tested there (copied, not downloaded again).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_PY = Path(r"D:/Projects/Motion/Epilepsy/prep/.python/cpython-3.12.16-windows-x86_64-none")
MAIN_SITE = ROOT / ".venv" / "Lib" / "site-packages"
DETECT_SITE = ROOT / "envs" / "detect" / ".venv" / "Lib" / "site-packages"
EVENTNET = Path(r"D:/Projects/Motion/Epilepsy/DetectionModels/RobustSeiz-main/Model/EventNet")
DEV_ONLY = ("_editable_impl_eegstudio.pth", "eegstudio-*.dist-info", "pytest", "_pytest", "pytestqt", "pytest_qt-*", "pytest-*", "py.py", "iniconfig*", "pluggy*",
            "__pycache__", "*.pyc")


def _ignore(*patterns):
    return shutil.ignore_patterns(*patterns)


def _size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def runtime(dst: Path, site: Path, extra_ignore=()) -> None:
    shutil.copytree(BASE_PY, dst, ignore=_ignore("__pycache__", "*.pyc", "test", "tests", "idlelib", "tkinter", "turtledemo"))
    shutil.copytree(site, dst / "Lib" / "site-packages", dirs_exist_ok=True, ignore=_ignore(*DEV_ONLY, *extra_ignore))


LAUNCH = r"""@echo off
rem EEG Studio 2.0 -- start the application (the last work folder used, or a default one in your user folder).
setlocal
set "HERE=%~dp0"
set "PYTHONPATH=%HERE%app"
set "PYTHONNOUSERSITE=1"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "QSG_RHI_BACKEND=d3d11"
set "EEGSTUDIO_DETECT_PYTHON=%HERE%detect\python.exe"
set "EEGSTUDIO_MODELS=%HERE%models"
"%HERE%runtime\python.exe" -X utf8 -m eegstudio.cli start %*
if errorlevel 1 (
  echo.
  echo The application ended with an error ^(see above^).
  pause
)
"""

SELFCHECK = r"""@echo off
rem EEG Studio 2.0 -- check the installation.
setlocal
set "HERE=%~dp0"
set "PYTHONPATH=%HERE%app"
set "PYTHONNOUSERSITE=1"
set "EEGSTUDIO_DETECT_PYTHON=%HERE%detect\python.exe"
set "EEGSTUDIO_MODELS=%HERE%models"
"%HERE%runtime\python.exe" -X utf8 -m eegstudio.cli selfcheck
pause
"""

CONSOLE = r"""@echo off
rem EEG Studio 2.0 -- a console for the command line (type: eegstudio --help).
set "HERE=%~dp0"
set "PYTHONPATH=%HERE%app"
set "PYTHONNOUSERSITE=1"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "QSG_RHI_BACKEND=d3d11"
set "EEGSTUDIO_DETECT_PYTHON=%HERE%detect\python.exe"
set "EEGSTUDIO_MODELS=%HERE%models"
doskey eegstudio="%HERE%runtime\python.exe" -X utf8 -m eegstudio.cli $*
cmd /k echo EEG Studio 命令行：eegstudio --help
"""

DINO_README = """DINO-EEG 放在这里（不随包分发：官方仓库没有许可证）。

需要的文件（与开发机上 D:\\Projects\\Motion\\Epilepsy\\DetectionModels\\DINO_EEG 的结构一样）：
  models\\dino_eeg\\code\\        官方代码（含 model 定义）
  models\\dino_eeg\\checkpoint.pth 官方权重
放好以后重启程序，S8 和判读页的模型下拉里 DINO-EEG 就是“已安装”；“自检.cmd”会显示它的状态。
权重只以 weights_only=True 加载。
"""

README = """EEG Studio 2.0（eegstudio {version}，{date} 打包）

启动：双击 EEGStudio.cmd。第一次打开默认工作文件夹（%USERPROFILE%\\EEGStudio\\工作区）；在“① 记录”页可以打开或新建别的工作文件夹，下次自动打开上次的。
自检：双击 自检.cmd（检查运行时、显卡、torch/CUDA、模型，并让 EventNet 实际跑一分钟数据）。
命令行：双击 命令行.cmd，然后 eegstudio --help。
手册：docs\\使用手册.html、docs\\技术手册.html。

包含的第三方组件与许可证（只列主要的）：
  Python 3.12（PSF）、numpy / scipy（BSD）、PyQt6（GPL v3；Qt 6 LGPL v3）、PyTorch（BSD）、timm（Apache 2.0）
  EventNet（MIT，Copyright (c) 2024 Jonathan Dan, ESL-EPFL；见 models\\eventnet\\LICENSE 与 CITATION.CFF）
  PyQt6 为 GPL v3：本包供内部研究使用；如要对外分发，须遵守 GPL v3（提供源代码等）或取得商业许可。
DINO-EEG 不随包分发（见 models\\dino_eeg\\README.txt）。
"""


def build(out: Path, detect: bool = True, clean: bool = False) -> dict:
    t0 = time.time()
    if out.exists():
        if not clean:
            raise SystemExit(f"{out} exists (use --clean to replace it)")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    print("runtime …", flush=True)
    runtime(out / "runtime", MAIN_SITE)
    print("app …", flush=True)
    shutil.copytree(ROOT / "src" / "eegstudio", out / "app" / "eegstudio", ignore=_ignore("__pycache__", "*.pyc"))
    if detect:
        print("detect (torch) …", flush=True)
        runtime(out / "detect", DETECT_SITE, extra_ignore=("distutils-precedence.pth",))
    print("models …", flush=True)
    ev = out / "models" / "eventnet"
    shutil.copytree(EVENTNET / "eventnet" / "src" / "eventnet", ev / "src" / "eventnet", ignore=_ignore("__pycache__", "*.pyc", "main.py", "__main__.py"))
    for f in ("LICENSE", "CITATION.CFF", "MODEL.md", "README.md", "UPSTREAM_COMMIT"):
        if (EVENTNET / f).exists():
            shutil.copy2(EVENTNET / f, ev / f)
    (out / "models" / "dino_eeg").mkdir(parents=True)
    (out / "models" / "dino_eeg" / "README.txt").write_text(DINO_README, encoding="utf-8")
    print("docs …", flush=True)
    subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "docs" / "manual" / "build_manual.py")], check=True)
    docs = out / "docs"
    docs.mkdir()
    shutil.copy2(ROOT / "docs" / "manual" / "index.html", docs / "使用手册.html")
    if (ROOT / "docs" / "manual" / "技术手册.html").exists():
        shutil.copy2(ROOT / "docs" / "manual" / "技术手册.html", docs / "技术手册.html")
    shutil.copytree(ROOT / "docs" / "manual" / "img", docs / "img")
    for name, text in (("EEGStudio.cmd", LAUNCH), ("自检.cmd", SELFCHECK), ("命令行.cmd", CONSOLE)):
        (out / name).write_text(text.replace("\n", "\r\n"), encoding="gbk" if name == "命令行.cmd" else "ascii", errors="strict")
    sys.path.insert(0, str(ROOT / "src"))
    import eegstudio
    (out / "README.txt").write_text(README.format(version=getattr(eegstudio, "__version__", "0.1"), date=time.strftime("%Y-%m-%d")), encoding="utf-8")
    sizes = {p.name: round(_size(p) / 2 ** 20) for p in out.iterdir() if p.is_dir()}
    manifest = dict(built=time.strftime("%Y-%m-%dT%H:%M:%S"), detect=detect, sizes_mb=sizes, seconds=round(time.time() - t0))
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(ROOT / "dist" / "EEGStudio"))
    ap.add_argument("--no-detect", action="store_true", help="leave out the detector environment (torch, about 4.4 GB): the models cannot run")
    ap.add_argument("--clean", action="store_true", help="replace an existing package folder")
    a = ap.parse_args()
    build(Path(a.out), detect=not a.no_detect, clean=a.clean)
    return 0


if __name__ == "__main__":
    sys.exit(main())
