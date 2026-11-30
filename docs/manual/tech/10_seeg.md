## 10. sEEG 支线

本章讲 sEEG（立体脑电，深部电极）支线：它是与 EEG（头皮）支线**并列的第二条支线**，共用导入、预处理、可视化、导出四个大标题，里面的内容各是一套。计划与依据见 `D:\Projects\Motion\Epilepsy\prep\PLAN_SEEG.md` 和 `docs/p23_seeg_survey.md`（测量、12 篇文献原文）；实现在 `src/eegstudio/seeg/`（Qt 无关）和 `src/eegstudio/ui/seeg_*.py`、`ui/qml/Seeg*.qml`。本章不列行号（代码摘录和行号由前几章核对），只写模块和约定。

### 10.1 模块一览

| 模块 | 内容 |
|---|---|
| `seeg/shafts.py` | 触点名 `A'12`（电极轴 + 编号）、按轴分组、同轴相邻对；通道身份 `uid = "<支线>:<源通道索引>"` |
| `seeg/stim.py` | 解析 LOG 里的电刺激 `Stim Start A'1-A'2 2.0 mA` / `Stim Stop …`，只在“同一对触点、同一电流、≤120 s、中间没有同对的另一个开始”时配对 |
| `seeg/record.py` | sEEG 记录 `eegstudio_seeg_v1` 及读取器 `SeegRecord`（接口同 `ScalpRecord`，查看器的原始信号源直接接受） |
| `seeg/extract.py` | 一遍读盘提取触点（也可同时提取头皮部分）；可续跑、逐点核验 |
| `seeg/montage.py` | 参考：平均（全局 / 同轴 / 手动分组）、双极（同轴相邻 / 手动配对）、单极；点选编辑 |
| `seeg/process.py` | 处理链：高通 → （陷波）→ 低通 → 降采样 → 参考；HFO 带通支线（FIR） |
| `seeg/quality.py` | 判断触点用的辅助：逐触点数值、谱图墙（只给线索，不下判定） |
| `seeg/session.py` | 一条记录的工作文件夹：参数、决定（去掉的触点）、辅助、结果、是否过期 |
| `seeg/viewer_state.py` | 查看器状态：阶段（原始、主频带、HFO）作为信号源，掩码和标记，一个患者的记录排成一条时间线 |
| `seeg/labels.py` | 标签库（带模态 `seeg`，事件可带触点） |
| `seeg/export.py` | 导出 EDF+ / NPZ、刺激和掩码表、汇总 |
| `seeg/cli_cmds.py` | 命令行 `seeg-list`、`seeg-quality`、`seeg-remove`、`seeg-process`、`seeg-export` |
| `ui/seeg_backend.py`、`ui/seeg_app.py`、`qml/Seeg*.qml` | sEEG 窗口：记录页、触点与处理页、导出页；检查页复用通用查看器 |

### 10.2 增益：由文件头决定，不由灵敏度代码

见 2.2.3。要点：`NkHeader.uv_per_count` 对 EEG-1200A 文件读头偏移 `0x1820` 的 u16（512 → 0.09765625，128 → 0.390625 µV/count），其他值、其他灵敏度代码和 DC 类输入返回 `None`；`gain_rule = 2`；`ingest-fix-gain` 修旧记录；官方转换器逐点核对了 15 个文件、8 种布局（`PLAN_SEEG.md` §0）。**198 触点表的 sEEG 文件（177 个）是 0.390625，不是 0.0977**。

### 10.3 提取

- **支线选择**：`LayoutDecision.branches`（默认 `["eeg"]`，不改变 EEG 工作流）；`["seeg"]`、`["eeg", "seeg"]` 由确认布局的人选择（导入页的勾选框，或 `ingest-confirm --branches`）；sEEG 辅助通道另有 `include_aux_seeg`。
- `extract_batch(plan, out_dir, out_seeg=…)`：EEG 记录写 `out_dir`，sEEG 记录写 `out_seeg`（工作文件夹里的 `records_seeg`）；结果表里 sEEG 的键是 `"<id>:seeg"`。同一个文件交给两条支线时**只读一遍**（`stream_copy`：数据区按样本交错，读几列和读全部一样慢；5-6 盘的 4 小时文件约 3.3 分钟）。
- sEEG 记录文件夹：`signal.npy`（int16，行 × 采样点，原采样率；只含触点和选中的辅助通道，不含未知输入和头皮）、`meta.json`（每行 `uid`、`name`、`kind`、`source_index`、`uv_per_count`、`shaft`、`contact`；`shafts`；`stim` 摘要；来源只存文件名；`extraction.skipped`）、`doctor_events.json`、`stim.json`、`done.json`。
- 开发测试集（11 个文件，7 种布局）的实测：EEG + sEEG 一共 16 条记录，共读 425 秒（含逐点核验）；sEEG 记录 18.9 GB（原文件约 35 GB）。

### 10.4 处理链（`seeg/process.py`）

| 步 | 做法 | 依据 |
|---|---|---|
| 高通 | 0.5 Hz，2 阶 Butterworth，因果；滤波器从第一个样本的稳态开始（没有直流偏置造成的起始瞬变） | ACNS 低频 0.5–1 Hz；Li 2018 用 0.5 Hz |
| 陷波 | **默认关**；可开 50 Hz（含谐波） | 触点基本没有 50 Hz 峰（p23 §1.5）；Landré：采集时不滤；ACNS：先看无陷波的 |
| 低通 + 降采样 | 默认 120 Hz，6 阶 Butterworth，因果；降到 500 Hz（`out_fs` 要整除记录采样率，低通低于输出采样率的一半） | 文献摘要里的常见做法（p23 §2.5） |
| 参考 | 最后一步：`montage.apply`（线性，放在哪都等价；质量辅助和去掉触点在电极上做，与 P20 一致） | 没有文献证明哪种对发作/HFO 更好，默认由人选 |
| HFO | 原信号（不是主链输出）→ 线性相位 FIR（Remez，涟波 80–240 Hz / 快涟波 250–490 Hz / 自定义，阻带宽 10 Hz）→ 降到 1000 Hz → 同一参考；**存盘**；FFT 重叠保留流式；滤波器延迟（约半个滤波器长度）用补偿拿掉，所以用了不超过延迟的将来样本，`result.json` 里 `causal=false` | 多中心检测协议摘要；Bénar 2010（IIR 更易产生假涟波） |

**分块等价**：任意块长的结果相同（对照整段一次滤波，差 < 1e-9）。`result.json` 记录参数、行名、去掉的触点、没有行的触点及原因、信号哈希、`key`（参数 + 去掉的触点 + 数据身份）。

**参考的规则**：去掉的触点不进平均、不成对；缺邻点的触点在双极里没有行；去掉一个触点留下的缺口不跨越（两侧的触点不再是邻点）；只有一个成员的平均组没有参考；手动配对和分组由点选产生（`toggle_pair`、`set_group`）。

### 10.5 判断触点的辅助（`seeg/quality.py`）

按 10 秒一段扫整条记录：每个触点每段的标准差、限幅占比（|计数| ≥ 32600）、平直占比（≥ 1 s 的相同样本）、50 Hz 峰比、20–200 Hz 谱斜率、250–500 Hz 水平、与最像的同轴邻点的相关（1–80 Hz）；以及 48 个对数频率格（0.5–500 Hz）的谱，float16，`(触点, 段, 频率格)`。

- “线索”：某触点在同一段里是各触点中的离群者（稳健 z > 6，spread 有下限）并且在 ≥ 一半的段里如此，称**持续**；限幅和平直用绝对限值（占比 > 0.1 % / 5 %）。每个触点有分数（持续特征数 + 2 × 硬故障数），表按分数排序。
- **电刺激段不进任何汇总**（`QUALITY_VERSION` 2）：刺激使被刺激触点和邻近触点的放大器饱和数秒（一个 5-6 文件里一个触点的 11 个限幅段全在刺激段里）；刺激前后留 1 s / 5 s 边距；每段的数值和谱图仍保存。
- **只是线索**：幅度不能单独当理由——5-6 文件里发作窗口中的触点标准差是平时的 8 倍，同时邻点相关最高（0.98）；持续异常也可能只是位置或组织不同。没有坏触点真值，不评价这些线索抓得准不准。
- 实测速度：198 个触点、32 分钟约 40 s；162 个触点、39 分钟约 50 s（4 小时约 5–7 分钟）。在 `DT0306AV` 上排第一的是此前独立发现的坏触点 `A'12`（限幅 18 %、平直 9 %、邻点相关 0.02）。

### 10.6 会话与过期（`seeg/session.py`）

工作文件夹 `<work>/seeg/<记录 id>/`：`params.json`、`decisions.json` + `decisions.jsonl`（追加式，每次去掉或恢复：谁、何时、为什么）、`quality/`、`result/`、`viewer_cache/`。**去掉触点是人的决定，需要操作者姓名**；整段记录；去掉后结果过期，重新处理才生效。键：数据身份（提取时的信号哈希 + 各行增益 + 形状 + 行名）、参数、去掉的触点、版本号；增益不同则质量和结果都过期（见 `tests/test_gain_rule.py` 和 `test_seeg_quality_session.py`）。

Windows 上结果文件被查看器映射时不能替换：处理前窗口先让查看器放开（`aboutToProcess` → 原始状态 + `gc`），处理用“旧目录先整体改名，再换新”，失败则旧结果原样保留并给出说明。

### 10.7 查看器

通用查看器核心不变：阶段 `S0`（原始，单极）、`S1`（主频带）、`S2`（HFO）是信号源（`ReaderSource`、`ArraySource`）；双极的阶段参考类型是 `bipolar`（行是电极对），其余是新增的 `seeg`（显示不再重新参考，`viewer_core/reference.py`）。掩码：去掉的触点（整段）、辅助找到的限幅/平直段；标记：电刺激画在被刺激的两个触点上。一个患者的记录排在同一条时间线上（`TimelineSource`），EEG 和 sEEG 分开看。`ViewerBackend.channelGroups` / `soloGroup` / `toggleGroupHidden`：通道页顶上每根电极轴一个按钮（只有行在电极轴上才出现，EEG 不变）；`seegMode` 隐藏“坏道”页（触点在 sEEG 窗口的“② 触点与处理”里整段去掉）。

### 10.8 标签

`LabelStore(..., modality="seeg")`：人做出的每个最终事件带 `modality`；`set_event_contacts(最终事件, 触点)`（可撤销，写审计日志）给事件加触点；`seeg.labels.make_store`。医生的 LOG/CMT 标记同 EEG；**sEEG 没有可用的检测模型**（现有模型都是头皮模型，没有在触点上评估过），标签页的扫描按钮给出说明。

### 10.9 导出（`seeg/export.py`）

每个记录每个信号集一个 EDF+（主频带 `<id>.edf`，HFO `<id>_hfo.edf`）或一个 NPZ；EDF 注释含人工最终段（带触点）、医生标记、刺激；`<id>_masks.tsv`（双极行：任一触点有掩码则这一对有）、`<id>_stim.tsv`；`labels.csv`（带 `modality` 和 `contacts` 列）、`export.json`（参数、增益、去掉的触点、没有行的触点、信号集、`causal`、审阅状态）。EDF 通道名必须唯一（不分大小写）且 ≤ 16 字符，否则拒绝。汇总：`seeg-export --eeg-export <EEG 导出文件夹>` 把两条支线放进同一文件夹的 `eeg/` 和 `seeg/`，合并 `labels.csv` 与 `export.json`（`export_combined`）。

### 10.10 窗口

`eegstudio seeg-app --work <工作文件夹>`（或 EEG 窗口“① 记录”页的“打开 sEEG 窗口”，另起一个进程）：① sEEG 记录、② 触点与处理（参数、参考的点选编辑、谱图墙、触点表、去掉/恢复）、③ 检查（通用查看器 + 分析 + 标签）、④ 导出。导入页（EEG 窗口）每种布局有“EEG 支线 / sEEG 支线”两个勾选框，sEEG 记录提取到工作文件夹的 `records_seeg`。窗口没有在真实屏幕上看过：QML 编译检查（`tools/qml_check.py`）和离屏实例化（`spikes/seeg_qml_instantiate.py`，用真实后端和真实记录，无 Qt 报错）通过。

### 10.11 测试

`tests/test_seeg_extract.py`（形状、刺激配对、一遍读盘、续跑、命令行）、`test_seeg_process.py`（montage、滤波响应、分块等价、HFO 的时序和末端）、`test_seeg_quality_session.py`（辅助、谱图、刺激段、会话）、`test_seeg_viewer_state.py`、`test_seeg_export_labels.py`、`test_seeg_backend.py`、`test_seeg_app.py`、`test_gain_rule.py`、`test_import_backend.py`（支线勾选）。

### 10.12 已知限制

- 没有 Laplacian、白质参考、坏段处理（刺激段只标出）、触点坐标；HFO 没有检测器（只有带通显示）。
- 主频带滤波是因果 IIR；FIR 与 IIR 的选择留给以后（HFO 路径用 FIR）。
- 增益规则（`0x1820`）没有厂商文档，只在 15 个文件上与转换器核对。
- 谱图墙和触点表的数值**不是判定**；没有真值，没有评价它们。
- 窗口的外观没有在真实屏幕上检查；`打开 sEEG 窗口` 按钮用 `python -m eegstudio.cli` 起进程，打包版是否可用没有验证。
- 同一患者的 EEG 和 sEEG 不在同一时间线上（分开看）。
