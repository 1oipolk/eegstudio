## 1. 总览与架构

### 1.1 目标与原则

`eegstudio`（EEG 工作台 2.0）把癫痫头皮 EEG 的处理分成四段：**接入**（日本光电 NKT 文件 → 统一的头皮记录）、**预处理**（S1–S7 因果流水线，S8 模型判别）、**检查与判读**（整个工作文件夹一条时间线上的波形、坏道、分析、人工标注）、**导出**（最终信号＋标签）。几条贯穿全部代码的约束：

- **因果**：预处理的每一步在时刻 t 只用 t 之前的样本（流式分块、滤波器状态跨块保持），所以离线结果和在线复现一致；需要“未来”数据的工具（显示滤波、ICA）只用于看，不写入任何结果。
- **最终标签只来自人**：医生 LOG 标记、规则候选、模型标签都是参考；人工段（`LabelStore.add_manual`）才是最终事件；模型自动判别必须显式开启并单独标记（`decision_source = model_auto`）。“没有标签”不等于“没有发作”（`seizure_status` 的 `unknown`）。
- **可审计、可撤销**：标签的每一次改动写入追加式审计日志 `audit.jsonl`，撤销/重做栈从日志重建；坏道的人工决定（`qc_overrides.json`）、步骤确认、检查项确认都带操作者和时间。
- **源数据只读、不存患者身份**：NKT 文件夹名常常是患者姓名，记录里只保存文件名；EDF 导出的患者字段是 `X X X X`。
- **与旧引擎一致**：新流水线把旧软件 `eegprep`（`D:\Projects\Motion\Epilepsy\prep`）的融合引擎拆成独立步骤，8 种配置逐位一致（`docs/p1_p2_findings.md`）。

### 1.2 包结构

| 包 / 模块 | 内容 | 依赖 |
|---|---|---|
| `eegstudio.ingest` | NK `.EEG/.21E/.LOG/.CMT/.PNT` 读取、通道分类、导入计划、提取、记录格式（第 2 章） | numpy |
| `eegstudio.pipeline` | 参数表（`default.toml`、`config.py`）、步骤卡片（`cards.py`）、引擎（`engine/`）、运行器（`runner.py`）、会话（`session.py` 单记录、`group.py` 整个文件夹）、检查项、消融台（第 3、4 章） | numpy、scipy |
| `eegstudio.viewer_core` | 不依赖 Qt 的查看器：金字塔包络、信号源、时间线、视图模型、掩码、显示处理、分析、ICA（第 5 章） | numpy、scipy |
| `eegstudio.labels` | 标签库、医生标记规则与类别、多记录合并（第 6 章） | — |
| `eegstudio.detectors` | 检测器接口、输入分支、缓存扫描、子进程、EventNet、DINO-EEG（第 6 章） | numpy、scipy；子进程里 torch |
| `eegstudio.export`、`eegstudio.io_edf` | 导出 EDF+ / NPZ、EDF+ 读写（第 6 章） | numpy |
| `eegstudio.ui` | PyQt6 后端（QObject，属性/槽）和 QML 界面；`app.py` 组装窗口 | PyQt6 |
| `eegstudio.project` | 工作文件夹：记录列表、类型、每条记录的工作目录、批处理 | numpy |
| `eegstudio.cli` | 命令行（附录 A） | — |

代码量约 1.5 万行 Python（`src/eegstudio`），另有 QML 界面（`src/eegstudio/ui/qml/`）。

### 1.3 数据流

```
NKT 文件夹 ──ingest-survey/confirm/extract──▶ records/<记录>/ (signal.npy int16, meta.json, doctor_events.json …)
                                                   │
                     ┌─────────────────────────────┴──────────────────────────────┐
                     ▼                                                            ▼
   S1 质量检测 (fit_qc) ──masks──▶ S2 修复 → S3 高通+陷波 → S4 ASR → S5 重参考 → S6 低通+降采样 → S7 残余复检
        │      ▲ 人工决定 qc_overrides.json（effective_qc）                                      │
        │      │                                                                                   ▼
        │   查看器：坏道清单/调整/标坏                                     results/<运行>/processed.npy, fitted.json, quality.json,
        │                                                                  report.json, stages/S?.npz, pyramid.npz
        ▼                                                                                          │
   S8 检测器（子进程）：输入 = 原始+第一轮掩码（BranchReader）或 最终 S7（ResultReader） ──▶ detections/<键>/
                                                                                                   │
   查看器：时间线（所有记录）← 金字塔包络 ← 各阶段；标签：GroupLabels（每条记录各自的 labels.json / audit.jsonl）
                                                                                                   │
   导出：<记录>.edf（EDF+ 注释＝标签）或 <记录>.npz，labels.csv，export.json
```

### 1.4 进程与线程

- **主进程**（GUI 线程）：QML 窗口、各后端对象。属性读取不允许抛异常（PyQt6 槽里未捕获的异常会直接终止进程，退出码 `0xC0000409`），所以后端把数据做成快照，槽里捕获错误写到 `message`。
- **工作线程**（`QThreadPool`，每个后端最多 1 个）：时间线构建、按需计算的阶段预览（`StepSource.prepare`）、分析、导出、检测任务的看管。
- **工作进程**（`concurrent.futures.ProcessPoolExecutor`）：整个文件夹的质量检测、运行到此步、全部运行，每条记录一个任务（`pipeline/group.py`）。
- **检测子进程**：`detectors/worker.py` 在单独的 Python 环境（带 torch）里运行，一次任务可以包含多条记录（模型只载入一次），通过标准输出逐行发 JSON 进度；被取消时进程被终止，已完成的分块留在缓存里。

### 1.5 文件与格式一览

| 文件 | 位置 | 内容 |
|---|---|---|
| `signal.npy` | `records/<记录>/` | int16 计数（通道 × 采样点），memmap 读取；`meta.json` 里每通道 `uv_per_count` |
| `config.json` | `<记录>/` | 当前参数表（所有记录同一张） |
| `work/qc.json`、`asr.json`、`stages.json`、`stages/S?.npz` | `<记录>/` | 存下的质量检测、ASR 校准、“运行到此步”的整段包络与其参数指纹 |
| `results/<运行>/` | `<记录>/` | `processed.npy`（float32，µV，输出采样率）、`fitted.json`（通道、采样率、参数、第一轮掩码、校准、ASR 状态）、`quality.json`（最终掩码和标志）、`report.json`、`checks_items.json`、`stages/`、`pyramid.npz` |
| `qc_overrides.json` | `<记录>/` | 人工坏道决定（`QcOverride`：dismiss / add） |
| `labels/labels.json`、`audit.jsonl` | `<记录>/` | 标签状态、审计日志 |
| `detections/<键>/` | `<记录>/` | 扫描缓存：`meta.json`、`chunk_*.json`、`done.json`；`last_scan.json` 指向当前显示的扫描 |
| `group/steps.json`、`detect.json` | 工作文件夹 | 逐步确认、S8 设置 |
| `~/.eegstudio/settings.json` | 用户目录 | 显卡选择；`hash_cache.json`：大权重文件的 SHA-256 缓存 |

### 1.6 环境

| 环境 | 内容 | 版本（开发机） |
|---|---|---|
| 主环境 | Python 3.12、numpy、scipy、PyQt6 | Python 3.12.16、numpy 2.5.5、scipy 1.18.1、PyQt6 6.12.1（Qt 6.12.0）、pytest 9.2 |
| 检测环境 | Python 3.12、torch（CUDA 12.8）、numpy、scipy、timm、einops | torch 2.11.0+cu128、timm 1.0.31、einops 0.8.2 |

主程序通过 `registry.detector_python()` 找检测环境：环境变量 `EEGSTUDIO_DETECT_PYTHON`，否则开发目录下的 `envs/detect/.venv`，打包版是 `detect/`（第 8 章）。图形后端固定为 Direct3D 11（`QSG_RHI_BACKEND=d3d11`），适配器由 `ui/gpu.py` 选择（第 5 章）。
