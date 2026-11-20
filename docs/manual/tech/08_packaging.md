## 8. 打包、安装与接入其他模型

### 8.1 打包方式

打包版是一个**可直接拷贝的文件夹**，不安装任何东西：不写注册表，不改系统 Python，也不需要联网。它由 `tools/build_package.py` 生成，内容是开发机上已经测试过的两个环境的副本，构建时不重新下载任何包。

- **两个运行时**：`runtime\` 是主程序的 Python 3.12（numpy、scipy、PyQt6），`detect\` 是模型用的 Python 3.12（torch CUDA 12.8 版、timm、einops 等）。和开发时一样，模型在子进程里运行（第 6 章），所以界面进程不载入 torch。两个运行时都以 python-build-standalone 的 CPython 3.12.16 为底（`prep\.python\cpython-3.12.16-windows-x86_64-none`）。这个发行版可以整体搬到别的目录运行，不依赖安装位置，也不读注册表。各自的 `Lib\site-packages` 从开发环境（`.venv`、`envs\detect\.venv`）原样复制过来。
- **为什么不用 PyInstaller 一类的冻结工具**：QML 界面在运行时按路径查找 Qt 插件和 QML 模块，冻结工具容易漏掉；检测环境本身约 4 GB（大部分是 CUDA 库），也无法冻结进一个可执行文件；而且两个解释器分开，正好对应程序的进程结构。复制已测试的环境，最终包里的每个文件都与开发机上通过测试的版本相同。
- **程序本身**是 `app\eegstudio\`（`src\eegstudio` 的副本，不含 `__pycache__`）。启动脚本把 `PYTHONPATH` 设成 `app`，所以不需要“安装” eegstudio 包。

构建：

```
.venv\Scripts\python.exe -X utf8 tools\build_package.py --clean
.venv\Scripts\python.exe -X utf8 tools\build_package.py --out D:\发布\EEGStudio --no-detect
```

| 选项 | 含义 |
|---|---|
| `--out` | 输出文件夹，默认 `dist\EEGStudio`（`dist/` 在 `.gitignore` 里） |
| `--clean` | 输出文件夹已存在时先删掉；不加这个选项时，文件夹已存在就停止，以免覆盖 |
| `--no-detect` | 不带检测环境（少约 4.4 GB）；模型不能运行，其余功能都能用 |

复制环境时跳过的内容（`DEV_ONLY` 和 `runtime()`，`tools/build_package.py:33-47`）：pytest 及其插件、`__pycache__`、标准库的 `test`、`idlelib`、`tkinter`、`turtledemo`，以及开发环境里指向源码目录的可编辑安装文件 `_editable_impl_eegstudio.pth`。如果保留这个文件，打包版会去读开发机的 `src`。检测环境另外跳过 `distutils-precedence.pth`。

### 8.2 包的布局

```
EEGStudio\
  EEGStudio.cmd       启动程序（上次的工作文件夹，没有就用默认的）
  自检.cmd            检查安装：运行时、显卡、torch/CUDA、模型，并让 EventNet 实际运行一次
  命令行.cmd          打开设置好环境的命令行（eegstudio --help）
  README.txt          说明与许可证
  manifest.json       构建时间与各部分大小
  runtime\            主程序的 Python 3.12 + numpy、scipy、PyQt6
  app\eegstudio\      程序
  detect\             模型的 Python 3.12 + torch（CUDA 12.8；没有 NVIDIA 显卡时用 CPU）
  models\eventnet\    EventNet：代码、权重 model.pth、LICENSE（MIT）、CITATION.CFF、上游提交号
  models\dino_eeg\    放 DINO-EEG 的位置（不随包分发，见 README.txt）
  docs\               使用手册.html、技术手册.html、img\
```

三个启动脚本都先设置下表中的环境变量，再运行 `runtime\python.exe -X utf8 -m eegstudio.cli …`（`tools/build_package.py:50-91`）：

| 变量 | 值 | 作用 |
|---|---|---|
| `PYTHONPATH` | `<包>\app` | 找到 `eegstudio` 包 |
| `PYTHONNOUSERSITE` | `1` | 不读用户目录下的 site-packages，以免目标机上已有的 Python 包混进来 |
| `QT_QUICK_CONTROLS_STYLE` | `Basic` | 与开发时相同的控件样式（第 5 章） |
| `QSG_RHI_BACKEND` | `d3d11` | 图形后端固定为 Direct3D 11；不用 OpenGL（第 5 章） |
| `EEGSTUDIO_DETECT_PYTHON` | `<包>\detect\python.exe` | 检测子进程用的解释器（`registry.detector_python()`） |
| `EEGSTUDIO_MODELS` | `<包>\models` | 模型文件的位置（`detectors/paths.py`，8.5 节） |

### 8.3 安装与启动

目标机要求：

- Windows 10 或 11，64 位；支持 Direct3D 11 的显卡（核显即可）。
- 用 GPU 运行模型需要 NVIDIA 显卡，驱动要支持 CUDA 12.8（R570 及以上）；不满足时 torch 自动改用 CPU，EventNet 扫描 4 小时记录要慢很多，但结果相同（`device_independent=True`，第 6 章）。
- 磁盘：完整包约 5 GB；工作文件夹另算（每条 4 小时记录的一次结果约 350 MB）。

安装就是把 `EEGStudio` 文件夹拷到本地磁盘（路径里可以有中文和空格），然后双击 `EEGStudio.cmd`。第一次启动打开默认工作文件夹 `%USERPROFILE%\EEGStudio\工作区`（不存在就创建）。在 ① 记录页打开或新建别的工作文件夹后，下次启动自动打开它。这个逻辑在 `launch.py` 里：

`src/eegstudio/launch.py:44-48`

```
def choose_workspace(work: str | Path | None = None) -> Path:
    """The work folder to open: the one given, the last one used, or the default (created)."""
    w = Path(work) if work else (last_workspace() or DEFAULT_WORK)
    w.mkdir(parents=True, exist_ok=True)
    return w
```

上次的工作文件夹保存在 `~/.eegstudio/settings.json` 的 `last_workspace`，显卡选择也在这个文件里（第 5 章）。窗口里换工作文件夹时，`ui/app.py` 的 `switch_workspace` 依次调用 `WORKSPACE_LISTENERS` 中的函数；只有通过 `start` 启动（打包版走这条路）时才会登记 `remember_workspace`。所以开发时用 `app --work …` 打开的测试工作区和单元测试，都不会改掉“上次的工作文件夹”。

`EEGStudio.cmd` 后面可以接 `start` 命令的参数，例如 `EEGStudio.cmd --work D:\数据\项目A --operator 张三`（附录 A）。更新程序时，用新包的 `app\` 替换旧包的 `app\` 即可；运行时有变化时，整包替换。卸载就是删掉这个文件夹。工作文件夹和 `~/.eegstudio` 在包外，更新或卸载都不会动它们。

### 8.4 自检

`自检.cmd` 运行 `eegstudio selfcheck`（`launch.selfcheck`，`src/eegstudio/launch.py:81-114`），逐项打印：

| 项 | 怎样检查 |
|---|---|
| Python 与包 | 解释器版本与路径；numpy、scipy、PyQt6 的版本（`importlib.metadata`） |
| 显卡 | DXGI 枚举的适配器（与 Qt 的顺序相同，去重）和当前用于显示的那一块（`ui/gpu.py`） |
| 检测环境 | `registry.detector_python()` 的路径；在子进程里 `import torch`，打印版本、CUDA 是否可用和 GPU 名称 |
| 模型 | `registry.available(name)`：检测环境和模型需要的文件在不在（不导入 torch） |
| EventNet 实际运行 | 用一分钟全零的占位记录（`ui/app.make_placeholder`）走一遍完整的扫描：子进程、载入权重、推理、写缓存（`registry.run_job`）；打印用时 |

EventNet 没装好或实际运行失败时退出码为 1。`--no-run` 只检查文件，不运行模型。开发机上的结果：EventNet 实际运行约 2 秒（RTX 5080）。

### 8.5 模型文件的位置

模型的代码和权重不在 `eegstudio` 包里。它们的位置由 `detectors/paths.py` 决定：设置了 `EEGSTUDIO_MODELS`（打包版）时在它下面，否则是开发机上的 `DetectionModels` 目录。

`src/eegstudio/detectors/paths.py:19-50`

```
def models_root() -> Path | None:
    env = os.environ.get("EEGSTUDIO_MODELS")
    return Path(env) if env else None


def _pick(packaged: str, dev: str) -> Path:
    root = models_root()
    return root / packaged if root is not None else Path(dev)


def eventnet_src() -> Path:
    """The folder that contains the ``eventnet`` package (put on sys.path)."""
    return _pick("eventnet/src", DEV_EVENTNET)


def dino_repo() -> Path:
    """The folder that contains the official ``models/dino`` package (put on sys.path)."""
    return _pick("dino_eeg/code", DEV_DINO_REPO)


def dino_weights() -> Path:
    return _pick("dino_eeg/checkpoint.pth", DEV_DINO_WEIGHTS)


def required_files(name: str) -> list[Path]:
    """The files a model needs to run (checked without importing torch)."""
    if name == "EventNet":
        src = eventnet_src() / "eventnet"
        return [src / "utils.py", src / "architecture.py", src / "model.pth"]
    if name == "DINO-EEG":
        return [dino_repo() / "models" / "dino" / "dino.py", dino_weights()]
    raise KeyError(name)
```

- `eventnet.py` 的 `SRC = eventnet_src()` 在模块载入时求值；`DinoConfig` 的 `repo`、`weights` 用 `field(default_factory=…)`，每次新建配置时求值。检测子进程继承主进程的环境变量，所以两边看到的位置相同。
- `registry.available(name)` 先检查检测环境的解释器在不在（用 `--no-detect` 打的包没有它，所有模型都是“未安装”），再用 `required_files` 检查文件（返回 `(True, 目录)` 或 `(False, "缺少 …")`）。`registry.display_names()` 给 S8 卡片和判读页的模型下拉框用，没装好的模型后面加“（未安装）”。`LabelBackend.startScan` 在启动子进程之前也检查一次，没装好时只提示，不启动子进程。
- **EventNet 随包分发**：它是 MIT 许可证（Copyright (c) 2024 Jonathan Dan, ESL-EPFL），包里带上 `LICENSE`、`CITATION.CFF`、`MODEL.md`、`README.md` 和上游提交号 `UPSTREAM_COMMIT`。代码只复制 `src/eventnet` 目录，不带命令行入口 `main.py` 和 `__main__.py`（`tools/build_package.py:132-136`）。
- **DINO-EEG 不随包分发**：官方仓库没有许可证文件，只能在本地研究中使用（`PLAN_REFACTOR.md` §7.2）。在有权使用的机器上，把 `DINO-EEG-main\2_dino_eeg` 文件夹的内容复制到 `models\dino_eeg\code\`，把权重复制为 `models\dino_eeg\checkpoint.pth`，然后重启程序。它需要的 timm、einops、addict 已经在检测环境里。权重只用 `torch.load(..., weights_only=True)` 载入（第 6 章）。

### 8.6 接入另一个模型

检测器接口（第 6 章“如何接入另一个模型”）不变。把一个新模型做成能打包的形式，要改下面这些地方（以假设的模型 `MyNet` 为例）：

| 步骤 | 位置 | 做什么 |
|---|---|---|
| 1 适配器 | `src/eegstudio/detectors/mynet.py` | `Detector` 子类：`spec`、`params()`、`weights_hash()`、`load()`（这里才 `import torch`）、`run(read, a, b)` |
| 2 文件位置 | `src/eegstudio/detectors/paths.py` | `def mynet_dir(): return _pick("mynet", r"<开发机上的目录>")`，并在 `required_files` 里加一个分支，列出运行所需的文件 |
| 3 注册 | `src/eegstudio/detectors/registry.py:18-30` | 名字加进 `NAMES`；`DEFAULTS` 里写起始阈值和最少通道数；`make_detector` 里加一个分支，在分支内部导入适配器 |
| 4 依赖 | `envs/detect` | 把模型的依赖装进检测环境（`uv pip install --python envs\detect\.venv\Scripts\python.exe …`）；打包时会整体复制 |
| 5 打包 | `tools/build_package.py` 的 `build()` | 许可证允许分发时，像 EventNet 一样把代码、权重和许可证文件复制到 `models\mynet\`；不允许时只放一个 README，说明放到哪里 |
| 6 测试 | `tests/test_detectors.py` | 仿照 `Fake` 检测器写缓存、续跑、阈值的测试；有纯 numpy 的预处理时单独测（参见 `tests/test_dino_eeg_pure.py`） |

`registry.py` 中与注册有关的部分：

`src/eegstudio/detectors/registry.py:18-30`

```
NAMES = ("EventNet", "DINO-EEG")
# the starting threshold and minimum number of supporting channels of each model (its official default; the person can move both afterwards)
DEFAULTS = {"EventNet": (0.44, 0), "DINO-EEG": (0.37, 1)}


def make_detector(name: str, **params) -> Detector:
    if name == "EventNet":
        from .eventnet import EventNetDetector
        return EventNetDetector(**params)
    if name == "DINO-EEG":
        from .dino_detector import DinoDetector
        return DinoDetector(**params)
    raise KeyError(f"unknown detector {name!r}")
```

界面不需要改：S8 卡片、判读页的下拉框、命令行 `scan --detector`、导出都从 `registry` 读取模型名和默认阈值（`registry.defaults(name)`）。扫描缓存的键里有模型名、`spec.version`、`params()` 和权重哈希（第 6 章），所以换模型或换权重不会读到旧结果。

### 8.7 许可证

| 组件 | 许可证 | 说明 |
|---|---|---|
| Python 3.12（python-build-standalone） | PSF | |
| numpy、scipy | BSD | |
| PyQt6 | GPL v3（Qt 6 本身为 LGPL v3） | 打包版供内部研究使用；对外分发时须遵守 GPL v3（提供全部源代码等），或者购买 PyQt 商业许可 |
| PyTorch、torchvision | BSD | 检测环境里的 NVIDIA CUDA 运行库按 NVIDIA 的再分发条款随 torch 分发 |
| timm、einops、addict | Apache 2.0 / MIT / MIT | DINO-EEG 的依赖 |
| EventNet | MIT | 随包分发，附 `LICENSE`、`CITATION.CFF` |
| DINO-EEG | 没有许可证文件 | 不随包分发 |

`README.txt` 里写着同样的内容（`tools/build_package.py:102-114`）。使用 EventNet 的结果时，请按 `CITATION.CFF` 引用。
