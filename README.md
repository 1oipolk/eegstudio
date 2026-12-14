# eegstudio

EEG 工作台 2.0（重构版）：接入 → 预处理（逐步可对比）→ 波形检查与分析 → 标注与判读。

- **使用手册**：[`docs/manual/使用手册.md`](docs/manual/使用手册.md)（HTML：`docs/manual/index.html`，或双击 `docs/manual/open_manual.cmd`）
- 计划与进度：`../prep/PLAN_REFACTOR.md`
- 各阶段的设计与发现：`docs/p0_findings.md` … `docs/p6_p7_findings.md`
- **启动**：双击 `start_app.cmd`（真实记录项目）或 `start_demo.cmd`（单记录演示）；命令行：`eegstudio app 记录目录 --work 工作目录 --operator 姓名`
- 测试：`.venv\Scripts\python.exe -m pytest`

## 最简使用

```powershell
git clone git@github.com:1oipolk/eegstudio.git
cd eegstudio
uv sync                                   # 主程序环境（Python 3.11–3.13）
uv run eegstudio app <记录目录> --work <工作目录> --operator <姓名>
uv run eegstudio selfcheck --no-run       # 检查安装与模型文件是否齐全
```

不需要检测模型时，到这里就够了（预处理、查看、标注、导出都不依赖权重）。

## 导入权重（可选，仅自动检测用）

权重**不在仓库里**（`*.pth` 已忽略）。检测模型在独立环境里跑（Python 3.12 + torch，`envs/detect`），先建好它：

```powershell
cd envs/detect; uv sync; cd ../..
```

然后把模型放进一个 `models` 目录，并用环境变量 `EEGSTUDIO_MODELS` 指向它（布局见 `src/eegstudio/detectors/paths.py`）：

```powershell
$m = "D:\eegstudio_models"                # 任意位置
mkdir $m\eventnet\src, $m\dino_eeg
# EventNet：把官方 eventnet 包（含 model.pth）复制成 $m\eventnet\src\eventnet\
Copy-Item <EventNet目录>\eventnet\src\eventnet $m\eventnet\src\ -Recurse
# DINO-EEG：官方代码 2_dino_eeg 的内容 + 权重
Copy-Item <DINO-EEG-main>\2_dino_eeg $m\dino_eeg\code -Recurse
Copy-Item <DINO_EEG.pth> $m\dino_eeg\checkpoint.pth

$env:EEGSTUDIO_MODELS = $m
uv run eegstudio selfcheck                # 检查模型文件，并实跑一次 EventNet
```

sEEG 分支没有自动检测模型，无需权重。
