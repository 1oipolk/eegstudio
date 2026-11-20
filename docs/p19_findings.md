# P19 记录：使用手册、技术手册、打包（2026-11-20）

## 1. 使用手册

`docs/manual/使用手册.md` 按现在的界面整篇重写：一条时间线、五个页签、判读就是人工段、S8、导出、显卡选择。截图用测试项目重新截，画面里没有源文件夹路径和患者信息，过时的图已删掉（提交 beda45e）。打包完成后又更新了 1.1 节（默认工作文件夹、`自检.cmd`、`命令行.cmd`、路径可含中文和空格）和 6.4 节（DINO-EEG 放在哪里，“未安装”怎么显示）。

## 2. 技术手册

- 来源文件在 `docs/manual/tech/`：`00_preface.md`，以及第 1–8 章和附录 A。`build_manual.py` 把它们拼成 `docs/manual/技术手册.md`，再生成 `技术手册.html`（约 460 KB；目录列出各章和节）。第 2–6 章由 5 个子代理分头写，各自用脚本把摘录和源码逐行比对过；第 1、7、8 章和附录 A 是我写的，附录 A 由 `tools/gen_cli_appendix.py` 从 argparse 定义生成。
- 重点是预处理（第 3、4 章），每一步都写了：做什么、调用的包和函数（numpy / scipy.signal）、参数表（TOML 键、含义、单位、默认值、界面名、范围、用在哪里）、代码位置和关键代码、参考文献和参考项目（旧引擎 eegprep、PREP、ASR/clean_rawdata、EEGLAB、MNE、Welch 等）。不能确定的内容标了“（未核实）”。
- **代码位置保持正确**：`tools/manual_refs.py check` 核对 54 段摘录（必须与源码逐行相同）和 1241 处 `文件:行`（行号必须在文件范围内）。`remap` 按 difflib 的差异给改过的文件重新编行号，已对齐过的版本存在 `out/manual_refs_base`，所以重复运行不会重复移动行号。`tests/test_manual.py` 里有对应测试。
- 构建器改进：表格单元里代码中的 `|` 不再被当成分列符（第 6 章的正则表达式），技术手册的目录带上 `###` 小节。

## 3. 写手册时在代码里发现、本轮已修正的问题

| 问题 | 修正 | 测试 |
|---|---|---|
| **隐私**：`records/ingest_manifest.json` 写入了扫描根目录的完整路径（NKT 文件夹名常常就是患者姓名），而记录文件夹正是要拷给别人的部分 | 只写 `results` 和 `summary`；`test`、`w1` 两个工作区里已有的清单也删掉了这一项 | `test_extract.py` |
| 检查项“残余复检新增 N 段”永远是 0（靠原因字符串里找 `residual`，而原因词里都没有这个子串） | 改为“与同一通道的任何第一轮掩码都不重叠的最终掩码” | `test_cards_checks.py` |
| 判定窗长或步长在输出采样率下不是整数个采样点（例如 0.25 s 在 250 Hz 下是 62.5 个）时，S7 运行到一半报错 | `validate` 在输入、输出两个采样率下都检查，不合格时在卡片上报错 | `test_cards_checks.py` |
| 卡片提示与代码不符：幅值上限写“判为无效”（实际只是疑似），最低通道相关写“单独判疑似”（实际只在复合规则里起作用） | 改写提示文字 | — |
| EDF+ 头部的物理最小值、最大值超过 8 个字符时四舍五入，范围可能向内缩，极端样本会被截掉 | 截短时最小值向下取、最大值向上取 | `test_export.py`（用 pyedflib 交叉验证） |
| 默认阈值在界面、命令行、导出三处各写一遍 | 统一放在 `registry.DEFAULTS`，通过 `registry.defaults(name)` 读取 | `test_launch.py` |
| 文档字符串过时：`spectrum_overview`（摘录取在段中间，不是段首）、`average` 导联、`store.py`（审阅完成的规则） | 改正 | — |
| `default.toml` 的注释还提到 `linked_ears` | 改正 | — |

## 4. 发现了、本轮没有改的问题（技术手册里有记录）

- **接入**：有多个数据块时，没有检查各块是否首尾相接（`nk.py`）；一个文件头读错会中断整次扫描（`plan.survey`）；记录 id 可能和 `records`、`import`、`group` 重名；`patient_key` 是不加盐的 SHA-256，知道姓名和生日就能算出来；`doctor_events.json` 和导出文件里的 LOG 文字原样保存。导出前要人工看一遍。
- **质量检测**：“不是坏段”只撤掉 `invalid`/`unknown`，同一段的 `suspect` 仍留在 `calibration` 里，所以它可能仍被排除在插值供体和 ASR 校准之外；饱和的判定界限是 ±32768 个计数（旧引擎用 EDF 物理范围）；NK 记录的满量程约 ±3200 µV，低于 5000 µV 的“原始极端幅值”阈值，所以这一项在 NK 数据上不会触发；有几个参数和函数没有被用到。
- **流水线**：`settling_relative_tolerance`、`settling_probe_seconds` 不在签名里，改了它们不会让结果失效。不改的原因：加进签名会让所有已有结果失效。`asr_retention` 在“先重参考、后 ASR”的顺序下，比值里也包含重参考的作用；疑似通道也计入 `interpolation_max_bad`（与旧引擎相同）；单向 IIR 滤波没有做相位补偿，这是因果处理决定的。
- **模型**：界面的“模型自动判别”要求至少 3 个支持通道，而 EventNet 不报告通道，所以 EventNet 的候选永远不会被自动接受。这要你来决定：EventNet 放宽这条要求，还是保持“只有人能接受”。DINO 依赖的 timm、einops、addict 装在检测环境里，也随包分发，但没有写进 `envs/detect/pyproject.toml`：离线时 `uv lock` 解析不出 addict，所以没改这个文件，以免它和 `uv.lock` 不一致。

## 5. 打包

- `tools/build_package.py` 生成可直接拷贝的文件夹 `dist/EEGStudio`。它复制开发机上测试过的两个环境（python-build-standalone 3.12.16 加上 `.venv` 和 `envs/detect/.venv` 的 site-packages），不重新下载任何包；构建约 11 秒。大小：runtime 413 MB，detect 4581 MB，app 1 MB，models 6 MB，docs 6 MB，共约 5.0 GB。用 `--no-detect` 打的包约 0.4 GB，不能运行模型。
- 三个启动脚本：`EEGStudio.cmd` 运行 `eegstudio start`（上次的工作文件夹，没有就用 `%USERPROFILE%\EEGStudio\工作区`），`自检.cmd` 运行 `eegstudio selfcheck`，`命令行.cmd` 打开设置好环境的命令行。
- **模型接口**：模型位置不再写死。新的 `detectors/paths.py` 按 `EEGSTUDIO_MODELS` 找打包版的 `models\`，没有设置时用开发机目录。`registry.available(name)` 检查检测环境和模型文件；下拉框显示“（未安装）”；扫描前先检查。EventNet 随包分发（MIT，附 LICENSE、CITATION.CFF、上游提交号）。DINO-EEG 只留了位置和说明（`models\dino_eeg\README.txt`）。接入新模型的步骤见技术手册 8.6。
- **在打包结果上的冒烟测试**：
  - 用只含 System32 的 PATH 运行，所有模块（eegstudio 0.1.0、numpy、PyQt6、torch）都从包里载入。
  - `自检.cmd`：检测到两块显卡，torch 2.11.0+cu128 可以用 CUDA，EventNet 为“已安装”，实际运行 3.0 秒正常；DINO-EEG 为“未安装”，并列出缺哪些文件。
  - 用打包版扫描一条 4 小时的真实记录（DA0422J4，加第一轮掩码）：约 6 秒，缓存键和 53 个原始检测与开发版**完全相同**。
  - `EEGStudio.cmd --work …w1`：窗口正常打开，到时间自动关闭，退出码 0，没有 QML 错误。不带参数再启动一次，打开了上次的工作文件夹 w1。截图检查过后已删除（画面里有源文件夹路径）。测试写入的 `~/.eegstudio/settings.json` 已恢复为原状（原来没有这个文件）。
  - 把 `--no-detect` 的包放到含中文和空格的路径（`out\打包 测试\`）：`自检.cmd` 正常，并说明“没有检测环境”。
- 版本号改为 0.1.0。命令行新增 `start` 和 `selfcheck`。`EEGSTUDIO_AUTOCLOSE_MS` 和 `EEGSTUDIO_SHOT` 是冒烟测试用的：到时间自动关窗，关窗前截图。

## 6. 测试

`pytest` 全部通过：461 项，1 项跳过（没装 pyedflib 时跳过）。新增 `test_launch.py`（模型位置、“未安装”、默认阈值、工作文件夹记忆、自检）、技术手册的引用核对和构建测试，以及上面各项修正的测试。窗口检查 e2e22 的 8 项都通过，包括 S8 设置和下拉框。
