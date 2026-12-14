## 10. sEEG 支线

本章讲 sEEG（立体脑电，深部电极）支线：它是与 EEG（头皮）支线**并列的第二条支线**，共用导入、预处理、可视化、导出四个大标题，里面的内容各是一套。计划与依据见 `D:\Projects\Motion\Epilepsy\prep\PLAN_SEEG.md` 和 `docs/p23_seeg_survey.md`（测量、12 篇文献原文）；实现在 `src/eegstudio/seeg/`（Qt 无关）和 `src/eegstudio/ui/seeg_*.py`、`ui/qml/Seeg*.qml`。本章不列行号（代码摘录和行号由前几章核对），只写模块和约定。

### 10.1 模块一览

| 模块 | 内容 |
|---|---|
| `seeg/shafts.py` | 触点名 `A'12`（电极轴 + 编号）、按轴分组、同轴相邻对；通道身份 `uid = "<支线>:<源通道索引>"` |
| `seeg/stim.py` | 解析 LOG 里的电刺激 `Stim Start A'1-A'2 2.0 mA` / `Stim Stop …`，只在“同一对触点、同一电流、≤120 s、中间没有同对的另一个开始”时配对 |
| `seeg/record.py` | sEEG 记录 `eegstudio_seeg_v1` 及读取器 `SeegRecord`（接口同 `ScalpRecord`，查看器的原始信号源直接接受） |
| `seeg/extract.py` | 一遍读盘提取触点（也可同时提取头皮部分）；可续跑、逐点核验 |
| `seeg/montage.py` | 参考：平均（全局 / 同轴 / 手动分组）、双极（同轴相邻 / 手动配对）、Laplacian（减同轴两邻点的平均）、单极；点选编辑；被置零的触点退出参考 |
| `seeg/marks.py` | S1 标出（电刺激、限幅、平直、人工）和 S2 处理方法（掩码 / 置零 / 插值，都带掩码、都不进平均参考；插值无可用邻点处置零；刺激的影响范围用表里的余量；旧的保留 / 保持 / 线性只为旧结果），每种方法的因果性（10.20） |
| `seeg/process.py` | 处理链：（S2 处理标出的段）→ 高通 → （陷波）→ 低通 → 降采样 → 参考；主频带三种滤波（因果 IIR / 零相位 IIR / 线性相位 FIR）；HFO 四种滤波；两套预设（因果 / 非因果）；`causality()` 报告 |
| `seeg/tf.py` | 一个触点的时频图（全记录和一个窗口），现算，不依赖辅助和结果 |
| `seeg/quality.py` | 判断触点用的辅助：逐触点、逐 10 s 段的数值（含对同轴中位数的增益和相关 `shgain` / `shcorr`）、粗时频谱 `spectro.npy`（只给线索，不下判定）；同一遍里顺带写出限幅/平直的逐样本段（`marks.npz`，用参数表里的阈值） |
| `seeg/session.py` | 一条记录的工作文件夹：参数、决定（去掉的触点）、辅助、结果、是否过期 |
| `seeg/viewer_state.py` | 查看器状态：阶段（S0 原始、S1 标出、S2 主频带、S3 HFO）作为信号源，标出的段和人的决定，一个患者的记录排成一条时间线 |
| `seeg/labels.py` | 标签库（带模态 `seeg`，事件可带触点） |
| `seeg/export.py` | 导出 EDF+ / NPZ、刺激和掩码表、汇总 |
| `seeg/cli_cmds.py` | 命令行 `seeg-list`、`seeg-quality`、`seeg-marks`、`seeg-remove`、`seeg-process`、`seeg-export` |
| `seeg/config.py`、`seeg/cards.py` | 病人的一份参数表（按步骤分区）和四张步骤卡（`SEEG`，`pipeline/cards.TableCards`）；参数表与 `ProcessParams` 的往返；旧表的迁移；两套预设；校验（10.17、10.20） |
| `seeg/assess.py` | 全时间线评估：第 ① 步的相关性（与邻点不相关、对同轴中位数反相）；第 ② 步的坏段（硬故障、多项特征离群、短时突发；刺激窗口和全体同时的事件不算）、坏时间占比、候选、每个记录生效的剔除、短时坏段的标出（10.20） |
| `seeg/prep.py` | `SeegGroupSession`：一个病人的步骤页会话（参数表写到每个记录、辅助多进程、两个评估、① ② 的剔除清单、确认和例外、按阈值自动勾选、步骤确认、运行）；`wired_session(s)`：命令行、导出、对齐视图用的同一套会话 |
| `seeg/chain.py`、`seeg/stages.py`、`seeg/working.py` | 各步的阶段：按窗口算 S4–S7 和 HFO 的 H6 / H7（与存盘结果逐点相同）、③ 存的阶段金字塔、最后一步两个频带的整段包络、步骤页的查看器状态 S0–S6 |
| `seeg/overview.py` | 第 ① 步的全记录粗时频图：选中的触点（或电极轴）在所有记录、所有时间上，用辅助里的粗时频谱画，下面是 ① 的证据带，每个记录有自己的钟点，点一下对应到记录、时刻和触点（10.20） |
| `recordings.py`、`labels/modality.py` | 录制（一个文件的两条支线）、每条支线用不用、同一时钟的核对；事件的模态 |
| `ui/shell.py`、`ui/seeg_binding.py`、`ui/seeg_backend.py`、`qml/Seeg*.qml`（`SeegPrep`、`SeegFocus`、`SeegExport`；独立 sEEG 窗口的旧装配已删除） | 一个窗口里的 sEEG：`Shell`（当前录制、分支开关、录制表）、`SeegBinding`（sEEG 在共用的查看器/分析/标签/时间线里的状态）、`SeegBackend`（触点页、处理、导出） |

### 10.2 增益：由文件头决定，不由灵敏度代码

见 2.2.3。要点：`NkHeader.uv_per_count` 对 EEG-1200A 文件读头偏移 `0x1820` 的 u16（512 → 0.09765625，128 → 0.390625 µV/count），其他值、其他灵敏度代码和 DC 类输入返回 `None`；`gain_rule = 2`；`ingest-fix-gain` 修旧记录；官方转换器逐点核对了 15 个文件、8 种布局（`PLAN_SEEG.md` §0）。**198 触点表的 sEEG 文件（177 个）是 0.390625，不是 0.0977**。

### 10.3 提取

- **支线选择**：`LayoutDecision.branches`。能走哪条支线由**确认后的通道分类**决定（`plan.effective_type`：人改过的类别也算；EEG 要完整的头皮 19 导，sEEG 要至少 8 个触点，即 `channels.record_type`），提取只做选中且可走的那些（`plan.effective_branches`）；写进记录的 `record_type` 也是确认后的类型。默认（`plan.default_branches`）：能走 EEG 的走 EEG（EEG 文件和含头皮的 sEEG 文件，不改变 EEG 工作流），只有触点的走 sEEG，两者都认不出的什么也不选。单个布局被明确给了走不了的支线时 `confirm_layout` 拒绝并写原因；批量确认（`where_possible=True`，命令行的 `--all-defaults --branches`）只取可走的。旧计划里把只有触点的布局确认给了 EEG（以前所有布局默认 EEG，导入页的 EEG 勾又是灰的、取消不了，这种确认什么也不提取）的，读计划时（`IngestPlan.normalize_branches`）改回待确认、建议 sEEG，并在导入页提示；`["seeg"]`、`["eeg", "seeg"]` 由确认布局的人选择（导入页的勾选框，或 `ingest-confirm --branches`）；sEEG 辅助通道另有 `include_aux_seeg`。
- `extract_batch(plan, out_dir, out_seeg=…)`：EEG 记录写 `out_dir`，sEEG 记录写 `out_seeg`（工作文件夹里的 `records_seeg`）；结果表里 sEEG 的键是 `"<id>:seeg"`。同一个文件交给两条支线时**只读一遍**（`stream_copy`：数据区按样本交错，读几列和读全部一样慢；5-6 盘的 4 小时文件约 3.3 分钟）。
- sEEG 记录文件夹：`signal.npy`（int16，行 × 采样点，原采样率；只含触点和选中的辅助通道，不含未知输入和头皮）、`meta.json`（每行 `uid`、`name`、`kind`、`source_index`、`uv_per_count`、`shaft`、`contact`；`shafts`；`stim` 摘要；来源只存文件名；`extraction.skipped`）、`doctor_events.json`、`stim.json`、`done.json`。
- 开发测试集（11 个文件，7 种布局）的实测：EEG + sEEG 一共 16 条记录，共读 425 秒（含逐点核验）；sEEG 记录 18.9 GB（原文件约 35 GB）。

### 10.4 处理链（`seeg/process.py`）

**因果和非因果（你 2026-12-01 要的：选项都注明，各有一套默认参数）**。每个会改变“输出在什么时候才能知道”的选择都标“因果”或“非因果”，`causality(params)` 逐项列出（界面“处理方式”卡片、`result.json` 的 `causality` / `causal_overall`、`export.json`）。`kind`：`causal`（t 时刻的输出只用 t 以前的输入）、`range`（值只用过去，但**哪些段要处理是事后判定的**）、`noncausal`（用到将来）、`note`（人事后做的决定，不计）。整体“因果”＝没有 `range` 和 `noncausal`。

| 部分 | 选项 | 因果性 |
|---|---|---|
| 主频带滤波 | `iir`：Butterworth（高通 2 阶、低通 6 阶），只往前滤一遍，从第一个样本的稳态开始 | 因果（相位有失真） |
| | `iir_zp`：同样的滤波器前后各滤一遍（零相位）；截止频率按“幅度 = 单次的功率增益”校正，−3 dB 点仍落在设定值；按块做，两侧留 `max(10 s, 12/高通)` 的余量，与一次性 `sosfiltfilt` 对照（差 < 0.2 % 峰值） | 非因果 |
| | `fir`：线性相位，延迟事后拿掉（见下） | 非因果 |
| 陷波 | 因果 IIR 陷波（`iir_zp` 时一起前后滤） | 因果 / 非因果 |
| 参考 | 平均、双极、Laplacian、单极：逐采样，只用同一时刻各触点的值 | 因果 |
| 标出段的处理 | `keep` | 因果 |
| | `zero`、`hold`、`neighbours`：值只用过去（或同一时刻的邻点） | 值因果，**范围事后定** |
| | `linear`：用段后的第一个采样 | 非因果 |
| HFO 滤波 | `fir_causal`：线性相位 FIR，延迟保留，输出比信号晚 `lag_s`（0.2 s） | 因果 |
| | `iir`：Butterworth 带通（4 阶高通 + 4 阶低通），只往前 | 因果（相位失真，尖锐瞬态后振铃大，假涟波风险，Bénar 2010） |
| | `fir`：延迟事后拿掉 | 非因果 |
| | `iir_zp`：Butterworth 带通前后各滤一遍，余量 `max(2 s, 12/低边)` | 非因果 |

“范围事后定”的理由：平直要看到 1 秒才知道、限幅段把相隔 < 0.25 s 的合并、刺激窗口从日志标记前 1 s 开始。所以**严格因果的处理只有“保留”**；置零/保持/邻点插值在值上是因果的，但在线使用时要自己换成因果的检测。去掉的触点是人事后看整段记录定的（`note`）。

**两套预设**（`PRESETS`，界面最上面的“处理方式”，打开记录时就是“因果”）：

| | 因果 | 非因果 |
|---|---|---|
| 主频带 | 因果 IIR，0.5–120 Hz，500 Hz | 线性相位 FIR，0.5–120 Hz，500 Hz |
| HFO | 因果 FIR（延迟保留） | FIR（延迟拿掉） |
| 标出的段 | 全部保留 | 全部保留 |

预设只换滤波器、频带、采样率、陷波、标出段的处理；参考、HFO 开关和频带、去掉的触点不动。选了预设之后单项可以随便改，改了就不属于任何预设（`preset_of` 返回空）。两套都默认“保留”标出的段：标出的段只是证据，怎么处理由你看了再选。

**一次发现的标注错误（已改）**：第二轮的“线性桥接”用了段后的采样，是非因果的，但 `result.json` 的 `main.causal` 仍写 `true`（只看了滤波器）。现在 `main.causal` 只说滤波器，另有 `causal_overall` 和逐项的 `causality`。

**经验性的因果检验**（`tests/test_seeg_causal.py`）：对两条在 T 之前完全相同、之后不同的记录各处理一遍，看 T 之前的输出差多少：因果预设（含因果 HFO）< 1e-9（只剩 FFT 卷积的舍入），非因果的主频带（`iir_zp`、`fir`）和 HFO（`fir`、`iir_zp`）都 > 1e-3；`causality()` 的结论与此一致。

**主频带的 FIR 选项**（`main_filter="fir"`，你 2026-11-30 要的）：两级 Kaiser 窗线性相位滤波器——先在记录采样率上低通（兼作抗混叠），拿掉它的延迟再按 `q` 抽取；然后在抽取后的采样率上高通，再拿掉它的延迟。每一级的 −3 dB 点用二分法调到设定的截止频率（与 Butterworth 的约定一致，窗函数设计自己的截止点是 −6 dB 点），阻带衰减 60 dB，过渡带宽：高通 = 截止频率本身（0.5 Hz → 约 0.5 Hz，500 Hz 下 3627 个系数），低通 = 截止频率的 1/4（至少 4 Hz，2000 Hz 下 249 个系数）。低通的延迟取成 `q` 的整数倍，抽取后的样本仍落在记录自己的采样格上。两端用首/末样本值延拓（不是补零：补零会在有直流偏置的记录两端造成台阶）。**回顾性**：延迟约 3.7 s 事后拿掉，用到了这么远的“将来”，`result.json` 里 `main.causal=false`；好处是棘波的时刻不被滤波器移动，代价是尖锐瞬态前后都有振铃。检查：低通折叠条件 `lp + 过渡带 < out_fs − lp`；高通太低导致系数 > 20 万则拒绝。陷波（若开）仍是因果 IIR。实测 39 分钟 × 162 触点，含桥接，FIR 处理 22 s。

**S2 的处理**（`marks.treat_chunk`，在任何滤波之前对原始采样做，两路共用）：`zero`：原始段先保持上一个值（滤波器看不到饱和的台阶，也没有补零的台阶），**输出**这一段恒为 0，该触点此刻退出参考——平均里不含它（用其余的触点平均，只剩它自己时为 0），含它的双极对、Laplacian 行为 0（`Montage.apply(x, treated)`；因为参考要避开被置零的触点，这时电极域结果先写临时文件，第二遍再做参考；滞后的 HFO 输出按滞后对齐）。`hold`：段内保持段前最后一个好值。`neighbours`：同轴 n−1、n+1 触点同一时刻的平均（自己也被处理的邻点不用，一个都没有就保持上一个值），每个邻点各自减去它在段前 50 ms 的中位水平、再加上本触点的段前水平，所以接得上；段在记录开头时用开头的水平。`linear`：两端相邻采样之间的直线（相邻采样直接从记录读，跨块一样；记录开头/结尾的段保持邻居的值）。同一触点上刺激的方法和别的标出重叠时用刺激的。不做的：`hold`/`linear`/`neighbours` 时该触点仍在平均参考里（段内几乎是平的或接近邻点，影响约 1/n）。

**分块等价**：任意块长的结果相同（对照整段一次滤波，差 < 1e-9；FIR 在不同块长下差 < 1e-3 µV）。`result.json` 记录参数、行名、去掉的触点、没有行的触点及原因、信号哈希、`key`（参数 + 去掉的触点 + 数据身份）。

**参考的规则**：去掉的触点不进平均、不成对；缺邻点的触点在双极里没有行；去掉一个触点留下的缺口不跨越（两侧的触点不再是邻点）；只有一个成员的平均组没有参考；手动配对和分组由点选产生（`toggle_pair`、`set_group`）。

### 10.5 判断触点的辅助（`seeg/quality.py`）

按 10 秒一段扫整条记录：每个触点每段的标准差、限幅占比（|计数| ≥ 32600）、平直占比（≥ 1 s 的相同样本）、50 Hz 峰比、20–200 Hz 谱斜率、250–500 Hz 水平、与最像的同轴邻点的相关（1–80 Hz）；以及 48 个对数频率格（0.5–500 Hz）的谱，float16，`(触点, 段, 频率格)`。

- “线索”：某触点在同一段里是各触点中的离群者（稳健 z > 6，spread 有下限）并且在 ≥ 一半的段里如此，称**持续**；限幅和平直用绝对限值（占比 > 0.1 % / 5 %）。每个触点有分数（持续特征数 + 2 × 硬故障数），表按分数排序。
- **电刺激段不进任何汇总**（`QUALITY_VERSION` 2）：刺激使被刺激触点和邻近触点的放大器饱和数秒（一个 5-6 文件里一个触点的 11 个限幅段全在刺激段里）；刺激前后留 1 s / 5 s 边距；每段的数值和谱图仍保存。
- **只是线索**：幅度不能单独当理由——5-6 文件里发作窗口中的触点标准差是平时的 8 倍，同时邻点相关最高（0.98）；持续异常也可能只是位置或组织不同。没有坏触点真值，不评价这些线索抓得准不准。
- 实测速度：198 个触点、32 分钟约 40 s；162 个触点、39 分钟约 50 s（4 小时约 5–7 分钟）。在 `DT0306AV` 上排第一的是此前独立发现的坏触点 `A'12`（限幅 18 %、平直 9 %、邻点相关 0.02）。

### 10.5b S1 标出和 S2 处理方法（`seeg/marks.py`）

**S1 标出**（只标出，不改信号；标出的段是 `{channel, start, end, status, reason, source}` 的掩码，查看器里画、列在“标出”标签里）：

| reason | 来源 | 规则 |
|---|---|---|
| `stim` | 日志里的电刺激 | 开始前 1 s 到结束后 5 s（只有一个标记的：从标记起/止 10 s），标在被刺激的两个触点上，**以及窗口内限幅或平直的每个触点**（它们整个窗口；放大器恢复慢，后 5 s 盖住 0.5 Hz 高通的慢尾巴） |
| `saturation` | 辅助的一遍 | \|计数\| ≥ 32600 的连续段，间隔 < 0.25 s 的合并，要含 ≥ 5 个限幅样本 |
| `flat` | 辅助的一遍 | ≥ 1 s 的相同样本 |
| `manual` | 你在查看器里 | 框选后“标出这段” |

限幅和平直的阈值是工程选择（没有 sEEG 文献给这些数）：人逐段看，可以“不是坏段”撤掉。**电刺激窗口内的限幅不再单独算成触点的故障**（会算进 `stim`）。你的决定（撤掉的标出、自己标的）存在记录自己的 `qc_overrides.json` 里（沿用 EEG 支线的 `QcOverride`：谁、何时），时间线上的决定按记录拆开存、按记录的时间。每条记录开头约 1 秒全部触点平直（NK 记录的起始），在实测的两个记录里每个触点各有一条 `flat`，列表里合成一行“全部通道 1.1 s”。

**S2 处理方法**：对每类标出分别选 `keep`（信号不变，导出的 masks 表里 `treatment=kept`）、`zero`、`hold`、`neighbours`、`linear`（见 10.4；旧参数里的 `bridge` 读成 `linear`）；电刺激另选**影响范围**：`marked`（有标出的触点）、`near2`（再加与被刺激触点同轴、位置相差 ≤ 2 的触点）、`all`（全部触点）。范围的依据是实测（`spikes/seeg_stim_reach.py`，4 个有刺激的开发记录，刺激后窗口里每个触点的标准差对刺激前 20 s）：

| 与被刺激触点的关系 | 限幅 > 1 % 的刺激 | 标准差 > 3 倍的刺激 |
|---|---|---|
| 被刺激的一对 | 94–100 %（4 个记录） | 20–100 % |
| 同轴 ±2 | 0–47 % | 15–49 % |
| 同轴更远 | 0–37 % | 2–37 % |
| 其他轴 | 0–38 % | 0.2–40 % |

（`DT0306BR` 是例外：刺激几乎影响全部触点，其他轴 40 %。）默认全部“保留”、范围 `marked`：处理方法由你看了标出的段以后选。`handled_intervals` 把选择变成每个触点的 `[起, 止, 方法)` 区间；结果键包含这些区间的签名——**全部保留时不包含**，所以标出的段和你对它们的决定在全部保留时不会让结果过期，选了处理方法时会。

### 10.5c 一个触点的时频图（`seeg/tf.py`）

预处理页看的图，现算：Welch 功率谱密度（2 s 段，Hann 窗，去均值），整条记录的概览（每列是若干段的平均功率）和一个窗口的细看（30 s / 2 分钟 / 10 分钟 / 30 分钟，段重叠）；纵轴 0.5–500 Hz 的 96 个对数频率格（格里有 FFT 点就取功率平均，窄到没有的地方在两个 FFT 点之间插值），颜色是 dB re 1 µV²/Hz。**统一色标**（默认）是从植入范围均匀取的 16 个触点的 2–98 百分位，这样触点之间能比较（一个平直或噪声大的触点显得不同）；也可以选本触点自己的色标。一次切换约 0.2 s（4 小时 × 198 个触点的记录读一行 58 MB），在后台线程里算，最新的请求优先，看过的触点缓存 48 个。

### 10.6 会话与过期（`seeg/session.py`）

工作文件夹 `<work>/seeg/<记录 id>/`：`params.json`、`decisions.json` + `decisions.jsonl`（追加式，每次去掉或恢复：谁、何时、为什么）、`quality/`、`result/`、`viewer_cache/`。**去掉触点是人的决定，需要操作者姓名**；整段记录；去掉后结果过期，重新处理才生效。键：数据身份（提取时的信号哈希 + 各行增益 + 形状 + 行名）、参数、去掉的触点、被处理的区间的签名（全部保留时为空）、版本号；增益不同则质量和结果都过期（见 `tests/test_gain_rule.py` 和 `test_seeg_quality_session.py`）。

**一个竞态（界面测试发现并修了）**：计算辅助时界面还在刷新、读 `quality.json`，原先辅助写完后又改写一次 `quality.json`（加上键），Windows 上这次替换会因为界面正在读而拒绝访问，辅助就留成“已过期”。现在键在第一次写入时就在里面，整个文件夹先改名搁在一边再换新，读的一方读不到时当作“还没有”。

Windows 上结果文件被查看器映射时不能替换：处理前窗口先让查看器放开（`aboutToProcess` → 原始状态 + `gc`），处理用“旧目录先整体改名，再换新”，失败则旧结果原样保留并给出说明。

### 10.7 查看器

通用查看器核心不变：阶段 `S0`（原始，单极）、`S1`（标出：同一份原始信号，标出的段另看）、`S2`（处理后的主频带）、`S3`（HFO）是信号源（`ReaderSource`、`ArraySource`；S1 与 S0 共用金字塔和内存映射）；阶段按钮在 sEEG 窗口里叫“S0 原始 / S1 标出 / S2 主频带 / S3 HFO”（不是 EEG 支线的 S1 质量掩码 … S7）。双极的阶段参考类型是 `bipolar`（行是电极对），其余是新增的 `seeg`（显示不再重新参考，`viewer_core/reference.py`）。画的掩码：去掉的触点（整段，reason `removed`）和 S1 的标出（`stim`、`saturation`、`flat`、`manual`）；你的决定（不是坏段 / 自己标）作为查看器的 overrides 叠在上面。一个患者的记录排在同一条时间线上（`TimelineSource`），EEG 和 sEEG 分开看。`ViewerBackend.channelGroups` / `soloGroup` / `toggleGroupHidden`：通道页顶上每根电极轴一个按钮（只有行在电极轴上才出现，EEG 不变）；`seegMode` 把“坏道”页改成“标出”页：同一套列表（各触点合并成一段时间）、“不是坏段”、“调整”、“手动标出”（框选或标起止）、“我的修改”可撤销，只是文字改成标出的说法。触点的整段去掉仍在“② 触点与处理”里。

### 10.8 标签

`LabelStore(..., modality="seeg")`：人做出的每个最终事件带 `modality`；`set_event_contacts(最终事件, 触点)`（可撤销，写审计日志）给事件加触点；`seeg.labels.make_store`。医生的 LOG/CMT 标记同 EEG；**sEEG 没有可用的检测模型**（现有模型都是头皮模型，没有在触点上评估过），标签页的扫描按钮给出说明。

### 10.9 导出（`seeg/export.py`）

每个记录每个信号集一个 EDF+（主频带 `<id>.edf`，HFO `<id>_hfo.edf`）或一个 NPZ；EDF 注释含人工最终段（带触点）、医生标记、刺激；`<id>_masks.tsv`（现在是生效的标出：自动标出经你的决定后，不含去掉的触点；列 `treatment` = 所用的方法（`zero`/`hold`/`neighbours`/`linear`）或 `kept`；双极行：任一触点有标出则这一对有）、`<id>_stim.tsv`；`labels.csv`（带 `modality` 和 `contacts` 列）、`export.json`（参数、增益、去掉的触点、没有行的触点、信号集、`causal`、`handling`（S2 的选择、处理了多少段、各方法各多少）、`causal`（`main`、`hfo`、`overall`）、`causality`（逐项）、`preset`、审阅状态）。EDF 通道名必须唯一（不分大小写）且 ≤ 16 字符，否则拒绝。汇总：`seeg-export --eeg-export <EEG 导出文件夹>` 把两条支线放进同一文件夹的 `eeg/` 和 `seeg/`，合并 `labels.csv` 与 `export.json`（`export_combined`）。

**原始阶段**（2026-12-11）：④ 页“阶段”选“格式转换后（原始）”或 `seeg-export --stage raw`，导出每个记录导入时提取的全部行（触点和选的辅助通道，后面剔除的触点也在），原采样率、ADC 计数无损写进 EDF+（`export_raw.export_raw_seeg`，见 6.3.4）；有刺激表和 `labels.csv`，没有掩码，不需要处理结果，`export.json` 写 `stage: "raw"`。

### 10.10 窗口

（这一节写 sEEG 在窗口里的页面；窗口本身见 10.14。）② 触点与处理（左：S1 标出的统计和“到波形里检查”、S2 处理方法、主频带和它的滤波器 IIR/FIR、参考的点选编辑、HFO；右：**一个触点的时频图**——全记录 + 细看窗口，按钮或方向键切换触点（←→ 按表的顺序，↑↓ 同轴），点概览把细看窗口移到那里，“去掉这个触点”；谱图墙（每格有触点名，点一格看那个触点）；触点表（点一行看那个触点））、③ 检查（通用查看器 + 分析 + 标签）、④ 导出。导入页每种布局有“EEG 支线 / sEEG 支线”两个勾选框，sEEG 记录提取到工作文件夹的 `records_seeg`。窗口没有在真实屏幕上看过，但交互在 Qt 的 offscreen 平台 + 软件渲染下用真实的 QML、真实的后端、模拟的鼠标和键盘测过（`tools/seeg_ui_check.py`，见 10.11），并能把页面抓成图（软件渲染不画波形线，但画图片、文字、列表和布局）；真实记录上同样驱动过（`tools/seeg_ui_real.py`）。

### 10.11 测试

**界面交互**：`tests/test_app_ui.py` 跑 `tools/seeg_ui_check.py`（独立进程，offscreen + 软件渲染，不出窗口、不碰 GPU）：用 `QTest` 把鼠标点击、按键、一次横跨波形的拖动发到真实的 `Main.qml`（应用的唯一窗口，sEEG 支线），按 `objectName` 找到条目的位置，检查后端状态和 QML 条目的显示（34 步，含预设、五种处理、零相位、Laplacian、HFO 四种滤波、置零 + Laplacian 在存下的结果里恰好为 0：打开记录自动聚焦、点表里一行、方向键、按钮、快速连点只留最后一次、点概览移动细看窗口、窗口跨度、色标、没有操作者姓名时名字框闪红并拿到焦点、去掉/恢复及审计、计算辅助后谱图墙的每格标签位置和点一格、S1 卡片统计、S2 的各个选项和说明句、FIR/IIR 及被拒绝的组合、带桥接处理、“到波形里检查”跳到标出页并列出标出、阶段按钮名、“不是坏段”按记录存、“我的修改”撤销、框选拖动后“标出这段”、点选触点成对和重置、从表里去掉、开 HFO 并在查看器占着旧结果时重新处理、导出页键入文件夹并导出、记录页点一行换记录、全程 Qt 没有任何 QML 警告）。这个测试发现并修了：谱图墙每格标签都叠在第一行（QML 里 `parent.r` 取不到外层行号）、阶段按钮写成 EEG 的名字、计算辅助时的 `PermissionError` 竞态、`SeegFocus.qml` 的 undefined→bool、查看器概览的 alpha 1.08、EEG 查看器“运行/显示”两行 Flow 里的 anchors。

`tests/test_seeg_causal.py`（Laplacian、经验性因果检验、预设和报告、零相位与一次性 `sosfiltfilt` 一致、−3 dB 点、四种 HFO 滤波的时刻和滞后、五种处理方法、置零退出各种参考、优先级）、`tests/test_seeg_marks_fir.py`（标出、处理区间、影响范围、FIR 的响应/时刻/块长/两端、命令行）、`test_seeg_focus_marks.py`（聚焦与时频图、细看窗口、去掉聚焦的触点、S1/S2 的页面状态、谱图墙点击映射）、`tests/test_seeg_extract.py`（形状、刺激配对、一遍读盘、续跑、命令行）、`test_seeg_process.py`（montage、滤波响应、分块等价、HFO 的时序和末端）、`test_seeg_quality_session.py`（辅助、谱图、刺激段、会话）、`test_seeg_viewer_state.py`、`test_seeg_export_labels.py`、`test_seeg_backend.py`、`test_seeg_app.py`、`test_gain_rule.py`、`test_import_backend.py`（支线勾选）。真实记录上：`tools/seeg_ui_real.py <records_seeg> <记录> --process`（39 分钟 × 162 触点：第一张图 2.4 s，切换一个触点 0.18 s，辅助 49 s，FIR + 桥接处理 22 s）。

### 10.12 已知限制

- Laplacian 不能手动编辑邻点，轴的两端和被去掉触点旁边的触点没有行；没有白质参考、触点坐标；HFO 没有检测器（只有带通显示）。
- 标出段的五种处理（保留、置零、保持、邻点插值、线性插值）没有 sEEG 文献支持哪一种更好，都是工程选择，由你看了标出的段选；`hold`/`neighbours`/`linear` 时该触点仍留在平均参考里。邻点插值假设邻点带着同样的活动（相邻触点相关约 0.3–0.9，Li 2018），对局部活动不成立。
- 限幅/平直的合并间隔、最少样本数是工程选择；刺激窗口 −1 s / +5 s 沿用辅助里的边距，没有评估。
- 主频带 FIR 的两级设计和系数个数是我定的（60 dB、过渡带 = 高通截止频率），没有与别的 FIR 设计比较过。
- 增益规则（`0x1820`）没有厂商文档，只在 15 个文件上与转换器核对。
- 谱图墙和触点表的数值**不是判定**；没有真值，没有评价它们。
- 窗口的外观没有在真实屏幕上检查（只在离屏渲染里抓过图）。
- 同一患者的 EEG 和 sEEG 不在同一时间线上（分开看）。


### 10.13 录制、两条支线和共享的标签（`recordings.py`、`labels/modality.py`；单窗口的第一步）

**录制**＝一个 NK 文件（id 是文件主干，两条支线相同）。`list_recordings(work)` 列出工作文件夹里每个录制：它有没有 EEG 支线的记录（`<records>/<id>`，头皮导联；仅 sEEG 的文件在那边只是登记）、有没有 sEEG 支线的记录（`<work>/records_seeg/<id>`，触点）、你用哪几条支线（`<work>/<id>/recording.json`，默认都用；两条都可以关）。**含头皮的 sEEG 文件里头皮和触点是同一个采样时钟**，这是核对出来的而不是假设的：`Recording.alignment()` 比较两边的采样率、采样点数、开始时间（开发集 5 个含头皮的文件都一致）。需要两边的东西——**事件“两者”、对齐视图、带两个信号集的合并导出**——只在 `Recording.pairable`（两边都有、都在用、同一时钟）时提供，否则灰掉并给出原因（`pair_reason()`：植入前的 EEG 记录没有 sEEG；你只走了一条支线；开始时间不同……）。你在两者都有的录制里只处理一种，就不会被要求处理另一种。

**标签是录制的，不是支线的**：`<work>/<id>/labels`（EEG 支线一直用的位置）；sEEG 一侧以前写在 `<work>/seeg/<id>/labels`，现在 `SeegSession.labels_dir` 指向共享的那份，旧的在第一次用时搬过去（共享的还空时；两边都有就用共享的，旧的不动并留下 `labels_not_merged.txt`）。每个最终事件有 `modality`：`eeg`（旧的空值也是 EEG）、`seeg`、`both`；`LabelStore.set_event_modality`（可撤销，写审计）；`LabelStore.finals(branch)` 只给关于那条支线或两者的事件。医生的 LOG/CMT 标记和审阅状态整个录制只有一份。EEG 导出和 sEEG 导出各只含自己的事件（和 `both`）；合并时（`export_combined` → `merge_label_rows`）同一条事件（录制、来源、种类、起止、文字、触点都相同）只留一行：医生标记原先两边都写，现在合并后一行，`modality` 是 `both`。EEG 的 `labels.csv` 加了 `modality`、`contacts` 两列。

**两个窗口的限制已经没有了**：EEG 和 sEEG 现在在同一个窗口、同一个进程里（10.14），标签库在内存里只有一份。


### 10.14 一个窗口里的两条支线（`ui/app.py` 的 `build_app`、`ui/shell.py`、`ui/seeg_binding.py`）

**结构**：`build_app(path, work)` 造出窗口的全部部件（项目、查看器、分析、标签、时间线、预处理页、导入和导出后端）而不造窗口，所以能无显示地测；`make_app_view(parts)` 把它们放进 QML 视图。sEEG 支线由 `attach_seeg(parts)` 加进去：`SeegBackend`（触点页：时频图、S1/S2、参数、导出）、`SeegBinding`、`Shell`（QML 里的名字 `shell`、`seeg`）。**只有一个查看器、一个分析后端、一个标签后端、一个时间线后端**——它们是“当前分支的东西”，`Viewer.qml` 里按名字引用 `backend`/`labels`/`analysis` 共 450 多处，放两个实例会撞名。

**分支开关**：`Shell.setBranch` 把共用的几个后端换成那条支线的状态。EEG→sEEG：`SeegBinding.activate()`——查看器进 sEEG 模式（“标出”标签、sEEG 的阶段名）、标签后端的 `branch="seeg"`（没有检测模型）、时间线后端换成 sEEG 的“建”和“用”（`TimelineBackend.set_callbacks`），先用当前录制单独的状态顶上，再建病人的 sEEG 时间线。sEEG→EEG：`binding.deactivate()`，EEG 一侧用 `show_single()` 立即换回当前记录，再重建 EEG 时间线。切换约 0.5 s（39 分钟 × 162 触点的真实记录）。EEG 一侧原有的几个会动查看器的回调（处理完成后重载、预览、工作文件夹改变、查看器记录列表里选记录）都先问 `hooks["eeg_active"]()`：窗口在 sEEG 支线时它们不碰查看器，回到 EEG 时整体重建。sEEG 一侧同理（`SeegBinding.active`）：在看 EEG 时，sEEG 的处理照常跑，不碰查看器。

**当前录制**：`Shell.openRecording(id)`：两条支线各自打开它（EEG：`load`/`open_record`；sEEG：`SeegBackend.open`），窗口所在的支线没有这个录制就换到有的那条（只有触点的录制 → sEEG，植入前的 EEG → EEG）。支线开关上灰掉的那条会写原因（`chips`）。**表和开关的模型只在内容变了才通知**（`recordingsChanged`/`chipsChanged`）：模型在鼠标下被重置会吃掉那一下点击（界面测试发现的）。

**记录表**（① 页）：每个录制一行，EEG 和 sEEG 各有“用不用”的勾和状态（`Shell.recordings`，由 `recordings.list_recordings` 和两边的状态拼成；类型筛选沿用）。去掉一条支线的勾：`Shell.setUse` → `recording.json`；EEG 一侧 `Project.entries` 不再列它（预处理、时间线、批处理都看不到），sEEG 一侧 `SeegBackend._dirs` 同理。**两条都可以关**（`Recording.off`）：表里这一行灰、名字划掉，`processable` 为假（点不开）；当前录制被关掉两条时，窗口改开第一个还有支线的录制（不跳页）。导入页上一种布局也可以两条都不勾：`confirm_layout(branches=[])` 记为“不提取”，`normalize_branches` 不会把它当旧默认改掉，提取报告 `skipped: no branch chosen (not extracted)`。

**标签**：一个录制一份（10.13）；窗口里标签后端的 `GroupLabels` 在切换分支时用该分支的记录列表重建（同一个文件夹，每个 `LabelStore` 刚从磁盘读，所以两条支线看到同一份）。新事件的模态是“现在看的那条支线”；选中最终事件后查看器右边“判读”页有“这个事件关于：EEG / sEEG / 两者”，“两者”只在 `Recording.pairable` 时可点（`LabelBackend.pair_guard`），灰掉时提示原因。查看器的“模型”部分在 sEEG 支线里隐藏。

**命令行**：`eegstudio app <记录文件夹> --work W [--branch seeg]`；`seeg-app --work W` 是别名（= `app` + `--branch seeg`，EEG 记录在 `W/records`）。开发用 `start_seeg_dev.cmd`。

**测试**：`tests/test_shell.py`（14 个，无窗口：表、开关、切换、只有一边的录制、去掉一条支线、标签共享和“两者”、sEEG 没有检测、EEG 在看时 sEEG 处理不碰查看器、标出的决定跨切换保留）；`tests/test_app_ui.py` 跑 `tools/seeg_ui_check.py`（41 步：sEEG 的全部界面步骤，另外：记录表等见下；原来的独立 sEEG 窗口及其界面测试已删，覆盖由这一份承担。同一份里还有：对齐视图、合并导出；记录表和各支线的勾、分支开关和灰掉的原因、两条支线用同一个查看器、事件在两条支线里是同一份并改成“两者”再改回、一个录制去掉 sEEG 又加回）；`tools/app_real_check.py`（真实记录，无窗口）。这一轮界面测试还发现：重复的 `objectName`（两条支线的页面都有 `runButton`，工具要找看得见的那个）、`onClicked` 里在后端改了模型之后再读 `shell` 会因为委托已被销毁而报 `ReferenceError`。


### 10.15 对齐视图（`ui/aligned_binding.py`、`viewer_core/source.py` 的 `PrefixedSource`；单窗口的第三步）

**什么时候有**：③ 页的“对齐（EEG＋sEEG）”开关，只在当前录制 `Recording.pairable`（两条支线都在用，且同一个采样时钟）时可点，否则灰掉并写原因。**平时不开**：点了才在工作线程里建（`TimelineBackend` 的进度和取消），离开 ③ 页、换录制、或要重新处理 sEEG（`SeegBackend.aboutToProcess`：Windows 上映射着的文件不能被替换）就释放。

**怎么建**：`AlignedBinding.build` 分别载入 EEG 一侧（`build_state` / `build_raw_state`：有结果就是最终信号，没有就是原始）和 sEEG 一侧（`build_record_state`），核对两边时长相同（不同就拒绝，说明不是同一个时钟），再把两边的行放进一个 `ViewModel`：每个源包在 `PrefixedSource` 里，行名带分支前缀（`EEG·F3`、`sEEG·F'3`），所以两套名字永远不会按名字撞上；每行保留自己支线给它的参考（`reference.OWN`：显示不再重新参考）。两个窗格：A 是 EEG 的阶段，B 是 sEEG 的阶段（两边每个阶段两个窗格都能选）；位置和缩放从原来的视图继承（`inherit_view`），**模式一定设成分屏**。

**标出和你的决定**：标出的段带前缀进同一张表；你对 `EEG·` 行的决定存到 EEG 支线的会话，对 `sEEG·` 行的存到 sEEG 支线的（`save_overrides` 按前缀拆开，各自用自己的名字）。**标签是录制的一份**：这里新做的事件默认模态是“两者”（`labels.branch="aligned"`）；自动检测在这里不可用（模型只在 EEG 支线，对齐视图里提示去 EEG 支线扫描）。

**测试**：`tests/test_shell.py`（14 个，其中对齐：不可用时拒绝、建和释放、决定按前缀存回各自的会话、重新处理 sEEG 前先释放）；`tools/seeg_ui_check.py --unified` 的“对齐视图”一步（开关只在 ③ 页、两个窗格各一条支线、窗格可以选另一条支线的阶段、离开 ③ 页即释放）。**未验证**：真实屏幕上的样子（离屏渲染不画波形，用 `vm.render` 的绘制包检查）。


### 10.16 合并导出（`export_merged.py`、`ui/merged_export_backend.py`、`qml/ExportMerged.qml`；单窗口的第四步）

**入口**：④ 页的“合并导出（EEG＋sEEG）”开关，有任何一个录制两条支线都在用时默认开（没有就灰掉，各支线用自己的导出页）；点一个支线开关回到那条支线自己的导出页。页上的表给每个录制列出：EEG、sEEG 各有没有结果、**两边是不是同一个时钟**（`Recording.alignment`：采样率、采样点数、开始时间都核对）、这次会导出什么（`export_merged.check`）；“看对齐”打开这个录制的对齐视图（③ 页），导出之前亲眼看一下。

**做法**：不重写两条支线的导出——`export_merged` 在目标文件夹里的隐藏暂存夹 `.merged_stage` 里分别调用 `export.export_records`（EEG）和 `seeg.export.export_records`（sEEG），再按**形式**拼起来，最后删掉暂存夹（取消或出错也删）：

| 形式（`form`） | 写出什么 |
|---|---|
| `files`（默认） | `<id>_eeg.edf`、`<id>_seeg.edf`（`_seeg_hfo`、`_masks`、`_stim` 跟在后面；也可以选 NPZ），一个合并的 `labels.csv`，`export.json` |
| `folders` | `eeg/`、`seeg/` 各放原来各支线的导出，上面一层是合并的 `labels.csv` 和 `export.json` |
| `npz_single` | 每个录制一个 NPZ：两个支线的 NPZ 成员按前缀并排（`eeg_signal`、`seeg_main`、`seeg_hfo`……，不把数组读进内存，逐块复制 zip 成员），共用的 `record_id`/`start_local`/`unit` 一份，加 `merged_labels`（JSON）和 `alignment`（JSON） |
| `edf_single` | 每个录制一个多采样率 EDF+（`io_edf.write_edf_groups`：EDF 每个信号有自己的每记录采样数；记录长度取各采样率所需整秒数的最小公倍数；短的一组补零到末尾），行名前缀 `EEG `、`sEEG `、`HFO `，事件写进注释（最终段带模态和触点、医生标记、模型、刺激），`<id>_masks.tsv` 多一列 `branch`，`<id>_stim.tsv` |

**标签**：只有一份 `labels.csv`（`merge_label_rows`：两边文件里完全相同的事件只写一次，医生的标记两边都有，所以是 `both`；`modality` 列写 eeg / seeg / both）。**对齐清单**写在 `export.json` 的每个录制里：`shared_clock`、`offset_s`（同一时钟＝0）、开始时间、每个集合的采样率/时长/通道数、各集合时长之差、没有共同时钟时的原因（`why_not`）和一句说明。只导出了一条支线的录制（另一条没开或还没有结果）也写清单，`shared_clock=false`，原因“只导出了一条支线”。

**命令行**：`eegstudio export-merged <记录文件夹> --work W --out O [--form files|folders|npz_single|edf_single] [--format edf|npz] [--ids …] [--signals main hfo] [--no-doctor] [--no-model] [--no-masks] [--no-stim] [--by 姓名]`。

**测试**：`tests/test_export_merged.py`（10 个：多采样率 EDF 读回、检查表、四种形式、一条支线关掉、不同时钟、取消不留暂存夹、命令行）；`tools/seeg_ui_check.py --unified` 的“合并导出”一步（默认页、表、默认形式导出、多采样率 EDF、NPZ、没选信号集被拒绝、看对齐、回到支线自己的导出页）。**测试发现并修了**：事件和医生标记同一时刻、一个有时长一个没有时，注释排序比较 `None`，多采样率 EDF 导出失败（只有界面的数据碰上了，单元测试补了回归）。**未验证**：4 小时的真实文件导出耗时和内存（多采样率 EDF 要把一个录制的两侧数组读进内存，4 小时 162 个触点的主频带 float32 约 1.2 GB）。


### 10.17 一步一页的 sEEG 预处理（`pipeline/cards.py` 的 `CardSet`、`seeg/config.py`、`seeg/cards.py`、`seeg/assess.py`、`seeg/prep.py`、`seeg/chain.py`、`seeg/stages.py`、`seeg/working.py`、`seeg/audit.py`、`ui/seeg_prep_backend.py`、`qml/SeegPrep.qml`）

**2026-12-04 起是七步**（见 10.18），**2026-12-07 起是四步**（见 10.20）；下面写的是第一版（九步）的设计，没有变的部分仍然适用。

**为什么改**：原来的 sEEG 处理页是一页（预设、S1 标出、S2 处理、主频带、参考、HFO）加一个“处理”按钮，按单个记录做，坏触点只能整条记录手动去掉，短坏段整条记录一种方法。现在和 EEG 用**同一个步骤工作台**（`StepWorkbench.qml`、`ParamRow.qml`、`PrepBackend`），一个病人的所有记录一起做，九步各有参数、预览、运行到此步、确认。

**步骤卡框架通用化（M0）**：`pipeline/cards.py` 的 `CardSet` 是一组步骤卡的接口（卡片、第一步、最后一步、不锁的阶段、按钮文字、因果性、选项标签、`decorate` 钩子）。`EEG` 包住原来的模块函数，**EEG 的签名逐字节不变**（已有的步骤确认不失效，`tests/test_cardset.py` 核对）；`TableCards` 是表驱动的实现，sEEG 用它。`PrepBackend(session, operator, cs=…)` 里原来写死的 `qc_mask`、`residual`、`S7`、选项标签都改由 `cs` 给；两个 QML 组件用 `property var be` 取后端，所以同一个工作台可以挂 `prep`（EEG）或 `seegPrep`（sEEG）。`Card.hidden`：属于这一步、但在别处编辑的键（参考的配对和分组在 ⑦ 的参考编辑器里改），也进这一步的签名。

**九步和查看器阶段**：① `s_stim`（S1）② `s_assess`（S2）③ `s_contacts`（S3）④ `s_stretch`（S4）⑤ `s_hp`（S5，只供显示）⑥ `s_lp`（S6）⑦ `s_ref`（S7＝主频带结果）⑧ `s_hfo`（S8）⑨ `s_audit`（在 S7 上标出）。**重参考在降采样之后**：链本来如此；坏段“不进参考”随时间变化，平均参考和滤波不能交换次序，放在后面最终结果才与一条链算出的相同。S7、S8 是结果，永远不锁。

**参数表（`seeg/config.py`）**：分区 `stim`、`quality`、`contacts`、`stretch`、`filter`、`reference`、`hfo`、`audit`。`to_params(cfg) -> ProcessParams`、`from_params(p, base)`：病人第一次建表时取第一个已有 `params.json` 的记录（旧结果仍是“最新”；旧的短坏段方法照旧保留，例如旧“保留”就是“只标出”）。校验 `seeg/cards.validate` 把 `ProcessParams.problems` 对应到卡片（行内红字），加因果性说明和旧方法提示。

**② 全时间线评估（`seeg/assess.py`，阈值都在 `quality` 分区）**：
- 辅助（`seeg/quality.py`，`QUALITY_VERSION = 4`）在同一遍里多算每 1 秒窗的标准差、最大跳变、与同轴邻点的相关（`fine_*`）。调阈值不用重算辅助。
- **硬故障**：限幅、平直，精确到样本（`marks.npz`）。
- **软异常**：每 10 秒段与其他触点比较的稳健 z（阈值 6）；幅度（标准差或高频）只算一票，加 50 Hz、谱斜率、邻点相关，至少 `min_soft`（2）票；邻点相关可以单独成立（`nbcorr_alone`）。**邻点相关只在邻点自己是好的、并且和它自己的另一个邻点相关时才算数**（不然一个坏触点会把旁边的好触点拖下水）。
- **短时突发**：每 1 秒窗，本触点的跳变或标准差相对它自己的稳健 z 超过 `jump_z`（8），同时和邻点的相关在触点间的稳健 z 低于 −z/2（下限 0.05）。软异常段里的突发只标突发那一秒，不再标整个 10 秒段。
- **不算触点故障**：刺激窗口（边距用 ① 的设置）；“全体同时”的事件（多于一半触点同时有硬故障，例如真实记录开头约 1 秒的平直）。后者在 ④ 作为每个触点的坏段（`common`）。
- **占比**：坏时间 / 评估过的时间，所有记录合起来。候选：占比 > `bad_share_max`（50%）或硬故障占比 > `hard_share_max`（5%）。`removed_contacts = 候选 − 取消勾的 + 手动加的`；`removed_in(rid)` 再加上这个记录的例外。

**③ 剔除和例外（`seeg/prep.py`）**：勾选只改参数表（`contacts.keep`、`contacts.extra`、`contacts.exceptions`），**确认 ③ 时才生效**：写 `contacts_decision.json`（每个记录生效的剔除、占比、阈值、评估的键）和 `contacts_trail.jsonl`，再把每个记录的 `decisions.json` 改成一致（谁、何时、原因“全时间线评估”）。所以单个记录的会话、导出、命令行照常可用。没确认之前不剔除任何触点（卡片和后面的步骤都写着）。命令行 `seeg-remove` 对时间线上的记录：记为这个记录的例外并立刻生效（写决定和轨迹），步骤页的 ③ 随之显示“要重新确认”。

**④ 短时坏段的四种处理**（`stretch.handling`，`marks.HANDLING`）：`exclude`（默认：信号不变，这一段不进参考；两侧各多留 `ref_pad_s` 0.5 s、相距不到 `merge_gap_s` 1 s 的合并；因果性“范围事后定”）、`neighbours`、`zero`、`keep`。`Montage.apply(x, treated, excluded)`：平均参考只用此刻没被排除的成员；双极和 Laplacian 的值不变，行上带掩码；第二遍参考（`_post_montage`）在有 `zero` 或 `exclude` 的段时都运行。导出的掩码表写 `kept, out of reference`。

**会话和存储**：病人文件夹 `<work>/seeg/_patients/<sha1(患者键)[:12]>/`：`config.json`、`steps.json`、`assessment.json`、`contacts_decision.json`、`contacts_trail.jsonl`。`SeegGroupSession` 只收 `branch_used(…, "seeg")` 的记录，按开始时间排；`_wire` 让每个记录的 `SeegSession` 跟着参数表：参数（写 `params.json`）、辅助选项、标出来源（`marks_provider`：① 的刺激＋② 的坏段，去掉已剔除的触点）、处理选项（`pad_s`、`merge_gap_s`）。单个记录会话的 `set_params` / `set_montage` 有病人会话时改的是病人的表。**同一套会话到处用**：`wired_session` / `wired_sessions` 给命令行（`seeg-list`、`seeg-quality`、`seeg-marks`、`seeg-process`、`seeg-export`、`export-merged`）、界面的导出和对齐视图；普通会话不知道评估出的坏段，会把步骤页的结果看成“已过期”，导出的掩码也会少（M8 发现并修了）。

**过期规则**：辅助只依赖数据（`quality_key`，非默认的辅助选项才进键）；评估依赖各记录的辅助键、`quality` 阈值和刺激边距（不依赖刺激的处理方法）；步骤确认依赖到这一步为止的参数（含 `hidden` 键）、记录集合，③ 起还依赖评估的键和已确认的剔除，④ 起还依赖人在查看器里的逐段决定；结果的键含参数、剔除、记录身份、处理的段。⑨ 的键是结果的键＋阈值＋生效的标出。

**阶段和预览（M6）**：`seeg/chain.py` 的 `blocks` / `window` 用处理链自己的滤波器类按窗口算 S4–S7（带 20 s 预热）；**流式算出的 S7 与存盘的 `main.npy` 逐位相同**（`tests/test_seeg_working.py`）。⑤ 的阶段单独算（只供显示：FIR 链是“低通→降采样→高通”，链里没有“只做了高通”的信号）。`seeg/stages.py`：⑤⑥“运行到此步”存阶段金字塔（`<work>/seeg/<id>/work/stages/`）。`seeg/working.py`：步骤页的查看器状态 S0–S8；①–④ 是原始信号加掩码（已剔除的触点 `unknown/removed`，列入待确认的 `suspect/proposed`，刺激、评估的坏段），④ 选置零或邻点时是处理后的信号。新的信号源 `ComputedSource`（按需算一个窗口）、`ComputedStagedSource`（读存好的金字塔）、`TimelineSource(union=True)`（单个记录例外留下的触点，在没有它的记录里是空的）。

**⑨ 残余复检（`seeg/audit.py`，默认关）**：读最终 `main.npy`，每行（双极对或触点）每秒的标准差和最大跳变；一秒里某行**既**在同一时刻各行间的稳健 z、**又**相对它自己各秒的稳健 z 都超过 `audit.z_limit`，就标“残余复检”（疑似）。两个条件都要：几行一起变大（发作）不标，一行一直大也不标。**前面已标出的段不再列**（这一行的触点上 ①② 的标出和人的决定，两侧各 1 s；双极对看两个触点，Laplacian 行看它和两个邻点）。另记“在刺激窗口 2 s 以内”的秒数：占多数时，卡片提示把 ① 的影响范围扩到同轴 ±2。写 `<result>/audit.json`；不改信号，不让结果过期。**阈值的依据（真实开发集，患者 1 的 5 个记录，双极）**：z 8 时 1 秒格子里 0.1–1% 被标，其中约 62% 已被 ①② 标出；去掉这些后，没有刺激的记录剩 90–660 行·秒（z 8）、4–141（z 12）；有刺激的 DP0345HH 在 z 12 剩 691 行·秒，81% 在刺激窗口 2 s 以内（刺激影响到被刺激的一对以外的触点，① 的默认范围是“标出的触点”）。所以默认 12。

**界面（M7）**：`SeegPrepBackend(PrepBackend)` 加 ③ 的清单（`toggleChannel` / `setProposed`）、单个记录的例外（`setException`）、预设（`applyPreset`）、因果性清单；`contactsChanged` 让触点表跟着确认走。`SeegPrep.qml`：页眉（标题、状态、预设和因果性、“参数 ▾”、全部运行、取消），左边 `StepWorkbench { be: seegPrep; showChecks: false }`，右边按步骤换的四个面板（②③ 图和表与例外、①④ 标出、⑦ 参考编辑器、⑤⑥⑧⑨ 因果性）。`shell.attach_seeg` 让步骤页跟着打开的录制所属的病人；运行 ⑦⑧ 前先放开查看器映射的结果文件。

**测试**：`test_cardset.py`（3）、`test_seeg_config.py`（14）、`test_seeg_exclude.py`（4）、`test_seeg_assess.py`（6：持续坏、间歇坏、发作样高幅高相关不判坏、刺激不算故障、邻点不被拖下水、全体同时）、`test_seeg_prep.py`（8，含命令行与步骤页一致、命令行剔除作为例外）、`test_seeg_working.py`（7：流式 S7 与存盘逐位相同、预览与运行一致）、`test_seeg_audit.py`（3）；`tools/seeg_ui_check.py` 的 sEEG 部分重写为逐页点（41 步，由 `tests/test_app_ui.py` 运行）。**真实数据**：`tools/seeg_assess_real.py`（开发集 10 个记录 7.4 小时：辅助 434 s／4 进程，评估不到 1 s；占比分布和候选见 `docs/p28_seeg_branch.md` §13）；`tools/seeg_ui_real.py`（通过窗口：患者 1 的 5 个记录 2.68 小时，评估 10 s（辅助已有）、③ 确认 0.4 s、⑥ 预览 1.8 s、全部运行含 ⑨ 72 s，7 步全部通过）。**未验证**：真实屏幕上的样子；4 小时记录的阶段金字塔（“运行到此步”⑥）耗时；真实显卡。


### 10.18 七步、建议不勾、总览、电刺激与坏段分开（2026-12-04，`seeg/cards.py`、`seeg/prep.py`、`seeg/working.py`、`seeg/overview.py`、`viewer_core/quality_view.py`、`viewer_core/viewmodel.py`、`ui/viewer_backend.py`、`ui/seeg_backend.py`、`qml/SeegPrep.qml`、`qml/Viewer.qml`）

（这是七步版的设计；2026-12-07 起的四步、① 的列表与全记录粗时频图、三种处理和残余复检的去掉见 10.20。）

**起因**：看了九步版后，你说前四步太细，应该并成两步；自动判别只是辅助，最重要的是人工判别；要能看整条记录的粗时频图（触点部分横向占的地方太多，缺少总览和时间上的分析）；短时坏段在查看器里看不出来，要和电刺激区分，并写出被哪几项判为坏。

**七步**：① `s_assess` 质量评估与坏触点（原 ②＋③；阶段 S1）② `s_stretch` 坏段：电刺激＋短时坏段（原 ①＋④；S2）③ `s_hp`（S3，只供显示）④ `s_lp`（S4）⑤ `s_ref`（S5＝主频带结果）⑥ `s_hfo`（S6）⑦ `s_audit`（在 S5 上标出）。电刺激窗口的前后边距（`stim.margin_*`、`stim.open_s`）放在 ① 的“更多设置”：评估要先知道刺激窗口，把它们排除在触点故障之外；影响范围和处理方法在 ②。`never_locked = {S5, S6}`。查看器阶段改名，**处理链自己的键不变**（`chain.STAGE_KEYS` 仍是 S4 处理后、S5 高通、S6 低通、S7 参考后），`working.CHAIN_KEY` 做对应；存下的阶段文件仍按链的键命名，所以以前“运行到此步”存下的阶段仍可用。对齐视图用 `working.MAIN_KEY` / `HFO_KEY`（S5 / S6）；单个记录自己的状态仍是 S2 / S3，用 `svm.seeg_stepped` 区分。

**建议不勾**：`contacts` 分区改成 `remove`（你勾的）＋`exceptions`；`assess.removed_contacts` 只返回 `contacts.remove`，超过阈值的候选（`timeline.candidates`）只在 ① 的清单里列为“建议”（带占比和原因），**从不替你勾上**；`SeegGroupSession.suggested()`、卡片上一条说明列出还没勾的建议。旧表（九步版的 `keep` / `extra`）迁移：有已确认的决定时 `remove` ＝ 决定里剔除的触点（结果不变），没有时 ＝ 以前手动加的。确认 ① 时生效（`_apply_removals`，写各记录的 `decisions.json`、病人的决定和轨迹）。

**总览（`seeg/overview.py`）**：数据是辅助里已有的 `spectro.npy`（每个触点、每 10 秒一段、48 个对数频段，float16），不再读信号。`parts_of(group)`：有辅助的记录按时间排；`render(...)`：横向每个记录的宽度按时长分（记录间 4 像素，最后一个正好到给定宽度），每列取落在里面的段的平均（段比列宽时重复）；`band` 画法取一个频带内各频段的平均，`tf` 画法把有数据的频段压成 8 行（**最低的几个对数频段比频谱分辨率还窄，是 NaN**：取平均时跳过，第一版没注意，整张图成了一个颜色，真实数据上发现并修了）。色标是所有触点、所有时间共用的（2%–98% 分位，`tf` 每一行各自算，去掉 1/f 的斜率）。叠加：`working.record_masks` 的段按绘制类别涂色（红 / 浅红 / 蓝；`tf` 画法只涂每行的上面四分之一，频率仍看得见）；确认剔除的触点去色；左边 44 像素是坏时间占比的条（建议的红色）和勾选的深色边。`pick(layout, x, y)` → 触点、记录、记录内的秒数和比例。界面（`SeegBackend`）：`overviewLayout` / `overviewSource` / `overviewOptions`（选项有自己的信号，按钮立刻跟着变，图在 120 ms 的合并延迟后重画）、`setOverviewOption`、`setOverviewSize`（跟着面板大小；“一屏”时行高 ＝ 可用高度 / 触点数，2–12 像素）、`overviewInfo`（鼠标所指）、`overviewClick`（在别的记录上：发 `openRequested`，窗口经 `Shell._open` 打开它，当前录制跟着变；再把焦点和细看窗口移过去）。电极轴的选择是下拉框：13–14 根轴每根一个按钮会把页面撑得比窗口宽（真实数据上发现：页眉的“全部运行”被挤出窗口）。**实测**（开发集患者 1，5 个记录 2.68 小时 198 个触点；患者 2，4.76 小时 162 个触点）：能量带 0.04–0.06 秒，迷你时频 0.11–0.12 秒（单独）/ 0.38 秒（通过窗口，含延迟和图片），点到另一个记录并画好时频图 1.2 秒。

**电刺激与坏段分开显示**：每个标出带一个绘制类别 `draw`（`quality_view.draw_of`：有就用，没有就用状态），**状态本身不变**（处理和导出读的是状态）。`marks.auto_marks` 的电刺激 `draw="stim"`（蓝 `#3d8bff`）；`assess.stretch_marks` 的段按原因分：含限幅、平直、全部触点同时 → `invalid`（深红），只有统计原因 → `soft`（浅红 `#f59aa5`）（`assess.draw_class`）。颜色由 `tests/test_colours.py` 的色差检查挑出（第一版的蓝和最终标签的深蓝只差 3.4，不合格）。`MaskTable` 按绘制类别分组画；`_apply_bad_display` 把 `stim`、`soft` 也当作被遮蔽。标签色带：`LANES` 加 `stim`，`ViewModel.lanes_allowed`（EEG 没有 `stim`，sEEG 没有 `model`）、`lane_split`（sEEG：`quality_view.lane_spans` 按类别分，整条记录被剔除或勾选的触点不算段，不会把色带涂满）；色带上的段和波形下的框至少 2 像素宽。“标出”列表（`ViewerBackend._bad_groups`）：sEEG 时电刺激和坏段分开分组，每行有 `kind`、颜色、**全部原因**（`reasons`），`marksFilters` / `setMarksFilter`（全部 / 坏段 / 电刺激，带段数）。

**顺带查出的处理问题（已修）**：`quality_view.apply_overrides` 把同一触点、同一状态、时间重叠的标出合成一个（原因合并）。所以同一触点上电刺激窗口和一段限幅重叠时成了一个“stim;saturation”的标出；默认的“电刺激只标出、坏段标出·不进参考”下，`marks.handled_intervals` 把整段（连同电刺激窗口）当坏段移出了参考。现在只在同一状态**和同一绘制类别**内合并（EEG 的标出没有类别，行为不变）；有这种重叠的记录，结果会变“已过期”，重新运行即可。测试：`tests/test_seeg_marks_display.py`。

**sEEG 不显示检测模型的部分**：查看器的“模型”色带、概率曲线选项、标签页的“自动判别”栏和筛选在 sEEG 支线都不显示（`ViewerBackend._allow_lanes`、`labels.branchName`）。`tools/seeg_probe_texts.py`：离屏打开 sEEG 支线，列出所有可见的提到模型的文字（应为 0）。

**医生标签的终点词**：`labels/rules.py` `RULES_VERSION = 4`：`end_pattern` 加整词 `off`、`over`（`END_WORDS`），记录仪自己的行（`DEVICE_PATTERN`：`RESET ON/OFF`、`MARK ON/OFF`、`A1+A2 …`）永远不产生起点或终点；终点类别的颜色和候选规则用同一个模式。旧标签里存的规则由 `upgrade_rules` 升级（见 6 章）。

**测试**：`test_seeg_config.py`、`test_seeg_prep.py`（9，含九步旧表的迁移、命令行）、`test_seeg_working.py`、`test_seeg_assess.py`、`test_seeg_audit.py`、`test_seeg_overview.py`（2）、`test_seeg_marks_display.py`（5，含重叠不合并、处理各按各的）、`test_labels.py`（off/over、设备行、旧规则升级）；`tools/seeg_ui_check.py` 44 步（七步、建议不勾、总览的点击和画法、电刺激/坏段筛选），由 `tests/test_app_ui.py` 运行；`tools/seeg_ui_real.py` 在真实的 5 个记录上 8 步全部通过。**未验证**：真实屏幕上的样子（离屏渲染不画波形和标签色带的图元，只检查了数据和布局）。

### 10.19 性能（2026-12-05，`docs/p30_perf.md`）

sEEG 的数据量约是 EEG 的 60 倍（198 个触点、2000 Hz）。这一轮只改“怎么算、什么时候算”，不改任何结果：

- **查看器**（两条支线共用，见 5.3.1、5.7）：只算屏幕上的行（每行与算全部行时逐位相同）；需要真实采样的视图（③④⑤ 按需阶段、显示滤波）从**显示窗口**取列——视图两侧各多 `min(跨度, 60 s)` 处理一次并保存，大的交给工作线程，下一个窗口还没好时先画已有部分；每列仍包含真实最小/最大值、最多多一个块。显示滤波的真实上下文一律 10 s（以前 `min(10 s, 视图长度)`，短视图偏差可达约 9 µV）。
- **缓存**：金字塔 `.npz` 按数组在文件里的位置内存映射，不读进内存（4 h 记录每个 1.5–1.9 GB），格式不变；写入是原子的；时间线用每个记录自己的 `viewer_cache`，不再另存 `seeg/_timeline_cache/`（旧文件夹可以删）。
- **预处理页**：移动焦点只发 `focusChanged`（不重读任何东西）；勾选只改表里的“选中”；点步骤卡只重算被锁的阶段；时频请求以最新为准；记录的公共色标存在 `viewer_cache/tf_range.json`（键：数据身份 `record_identity`）；总览按记录一次画完全部触点（与逐行画法逐像素相同，`tests/test_seeg_overview_fast.py`）；主频带 FIR 与 HFO 的设计按参数只做一次（`seeg/process.py`）。

**原始信号和最后一步优先（2026-12-07，你要求：这两个视窗不能出现“正在计算”）**：需要真实采样的视图改为**分片**（5.3.1）：只做新进入视图的片和前方的片，缺片时用已有的更粗数据顶上。**最后一步 ⑤ 在没有当前结果时**（预览，按需计算）另有**整段包络**：每个记录的整条链路流式算一遍（`seeg/stages.py` 的 `make_preview`，块 64 个采样，500 Hz 下 0.128 s），存在 `<work>/seeg/<id>/work/stages/S7_<签名>.npz`，签名 `preview_sig` 由整条链路的参数、这个记录剔除的触点、被处理的坏段和数据身份组成，任何一项变了就是另一个文件（不替换被映射着的文件）；查看器的时间线建好后在一个低优先级线程上补做缺的（`ui/seeg_binding.py` 的 `start_preview_stages`，当前记录先），做好就内存映射接到正在显示的源上（`ComputedSource.attach_stage`）。之后 ⑤ 的视图 > 200 s 直接用它，≤ 200 s 用分片、缺片时用它顶上；开始处理（“全部运行”）、换时间线、离开 sEEG 支线时停下。开发集患者 1（5 个记录 2.68 小时）做完全部约 47 s。实测：原始信号（S0–S2）任何跨度、⑤ 预览任何跨度（含 30 分钟和整条时间线，以前超过 5 分钟就不给看），拖动时**没有一帧**出现“正在计算”，第一帧也没有；原始信号打开显示滤波后的第一帧约 0.6 s 写“正在计算”，之后拖动没有；③④ 未运行时第一次进入一个视窗 0.25–1.7 s。

**实测**（患者 1，打开 `DP0345G8`）：打开记录 3.0 → 0.36 s；EEG→sEEG 1.6 → 0.45 s；对齐视图关 1.4 → 0.47 s；④ 预览 1.3 → 0.43 s；③ 60 s 拖动 350 → 3.9 ms；下一个触点（界面线程上）47 → 1 ms；勾选 45 → 19 ms；总览 144 → 47 ms。**剩下的**：300 s 的按需阶段拖动（每次 2–3 s，在工作线程里）、每个新触点的第一张时频图约 0.25 s；真实屏幕和真实显卡上没有重新量。

**测试**：`test_view_rows.py`（9）、`test_display_window.py`（9）、`test_pyramid_cache.py`（3）、`test_seeg_overview_fast.py`（6；2026-12-08 随那种总览一起删掉）、`test_seeg_marks_fir.py`（加 1）。**真实数据**：`tools/seeg_perf.py`（离屏，在真实记录上驱动真实界面；`--compare` 前后对照，`--branch eeg` 量 EEG 支线）、`tools/seeg_ui_real.py`（7 步通过）。

### 10.20 四步：相关性、坏段与坏道、全部滤波、重参考（2026-12-07 — 2026-12-08，`seeg/config.py`、`seeg/cards.py`、`seeg/quality.py`、`seeg/assess.py`、`seeg/prep.py`、`seeg/marks.py`、`seeg/chain.py`、`seeg/stages.py`、`seeg/working.py`、`seeg/export.py`、`seeg/overview.py`、`ui/seeg_backend.py`、`ui/seeg_prep_backend.py`、`qml/SeegPrep.qml`、`qml/SeegFocus.qml`）

**起因**（你 2026-12-07 的四点）：① 只判读相关性，加负增益（反相）判读，全时间线总览换成“电极列表＋选中电极的全记录粗时频图＋分记录的时间轴”；② 短时坏段的判读参数应在 ② 而不是 ①，坏道判别放到 ②，② 也能手动整条删触点、运行后给坏段比例统计表、推荐和可选的自动阈值；电刺激 / 坏段的处理只留掩码（默认）/ 置零 / 插值，置零和插值也带掩码；③ 所有滤波（含 HFO）放在一起；④ 重新考虑降采样和重参考的位置。同一天你又决定去掉残余复检。计划和每一步的结果见 `prep/PLAN_SEEG.md`“预处理流程第三轮”。

**四步和查看器阶段**：① `s_corr` 相关性与坏触点（S1，原始＋剔除 / 勾选标记）② `s_bad` 坏段与坏道（S2，处理后＋掩码）③ `s_filter` 滤波（S3 主频带、S4 HFO，都在参考前）④ `s_ref` 重参考（S5 主频带、S6 HFO，参考后；`never_locked`）。处理链自己的键（`chain.STAGE_KEYS`）：S4 处理后、S5 高通（只供显示）、S6 主频带、S7 参考后主频带、**H6 HFO 参考前、H7 HFO 参考后**；`working.CHAIN_KEY` 做对应。降采样紧跟各自的抗混叠滤波，属于 ③ 里每个频带自己（主频带 500 Hz，HFO 1000 Hz）。**重参考在全部滤波之后**：开发集上量过（`tools/seeg_order_compare.py`、`docs/p31_seeg_order.md`）——没有随时间变化的掩码时先后无关（逐点相同）；有掩码的平均参考在原始采样率上做，伪迹扩散更多（每轴 p95：主频带 1.36 vs 1.44，HFO 1.54 vs 2.08），所以保持在后。

**参数表（`seeg/config.py`）**：分区 `correlation`（① 的 `z_limit`、`share_max`、`neg_share`、`neg_min_segments`、`auto`）、`quality`（② 的饱和 / 平直、短时突发、多项特征离群）、`stim`、`stretch`、`contacts`（`remove_corr` ① 勾的、`remove_bad` ② 勾的、`auto_bad`、`bad_share_max`、`hard_share_max`、`exceptions`）、`filter`、`hfo`、`reference`。`migrate(cfg, raw)`：处理方法 keep→exclude、hold→zero、linear / bridge→neighbours；旧的单张清单 `contacts.remove` 归 ②；旧表里的 `audit` 一节和 `quality.nbcorr_alone` 被 `complete` 丢掉。

**① 相关性（`seeg/quality.py` `QUALITY_VERSION = 5`、`seeg/assess.py` `assess_correlation` / `timeline_correlation`）**：辅助在每个 10 s 段多算两个特征：触点对“同轴其余触点（至少 3 个）的中位数”的最小二乘增益 `shgain` 和相关 `shcorr`（1–80 Hz，与 `nbcorr` 同一带通，每 8 个采样取一个）。**反相段**：增益 < −0.5 **且** 相关 < −0.5（只看增益时，证据少的段里一个尖峰能把增益拉成 −18）；可用段 ≥ 20 且反相段 ≥ 80 % 的触点列为建议。不提供“乘 −1 翻转”：数据本身证实不了只是接反。**与邻点不相关**：`nbcorr` 在触点间的稳健 z 低于 −`correlation.z_limit`（6），只在至少一个邻点自己是好的（没有硬故障、自己不离群）时才算；占比超过 `share_max`（50 %）列为建议。刺激窗口和全体同时的事件不算。存 `corr_assessment.json`（键 `corr_key`：各记录辅助的键＋`correlation` 阈值＋刺激边距）。**开发集**（10 个记录，`tools/seeg_corr_real.py`）：没有反相的触点（最大反相占比 0.8 %，最小的增益中位数 −0.13）；建议：患者 1 D'12 A'11 A'5 I'4 N'8 D'1，患者 2 T'1 A'12 B'12 T'6。

**② 坏段与坏道（`assess_record` / `timeline`，`ASSESS_VERSION = 2`）**：硬故障（饱和、平直，精确到样本；**表里的 `rail_*` / `flat_min_s` 现在真的传给辅助**——以前辅助用的是 `marks.py` 的常数，改了没有效果）、短时突发（本触点自己的稳健 z ＞ `jump_z` **且** 与邻点不相关）、多项特征离群（幅度——标准差或高频，算一票——、50 Hz、谱斜率，至少 `min_soft` 票）。**与邻点的相关不再是 ② 的一票**（它是 ① 的判据）。开发集上的影响：② 标出的触点·秒 151,764 → 37,309（−75 %），减少的全是“只因与邻点不相关”的 10 s 段；其中约 60 % 在 ① 建议剔除的触点上，其余约 35,000 触点·秒（患者 1 23,340、患者 2 11,660）在保留的触点上，现在不再被掩码；② 的建议从 D'12、T'1、A'12 变成只有 A'12（硬故障 15.8 %，已知的坏触点）。**坏段比例统计表**（`SeegPrepBackend.badStats`）：每个触点在所有记录上的坏时间占比、硬故障占比、主要原因（前三个及秒数），点一行看每个记录的占比，勾选＝② 的清单；① 已勾的触点显示“第 ① 步已勾”、不能再勾。**两张清单**：① 和 ② 各自确认、各自留痕（`contacts_decision_corr.json` / `contacts_decision.json`，轨迹每行写 `step`），在所有记录里生效的是并集；② 的建议不列 ① 已勾的；② 的确认依赖 ① 的剔除（① 改了，② 要重新确认）。**按阈值自动勾选**（`correlation.auto`、`contacts.auto_bad`，默认关）：打开时把建议勾上，每个评估只勾一次（`auto.json`：你之后取消的不会再被勾上），仍要确认才生效，留痕写“按阈值”。

**三种处理（`seeg/marks.py`，`process.RESULT_VERSION = 4`）**：`exclude` 掩码（默认：信号不变）、`zero` 置零（输出严格为 0；滤波前该段保持上一个好值）、`neighbours` 插值（同轴 n±1，各自对齐到本触点段前 50 ms 的水平）。**三种都带掩码，也都不进平均参考**（`OUT_OF_REFERENCE`、`excluded_intervals`；插值以前留在参考里）。**插值的退路**：`handled_intervals` 把插值段里两侧邻点都不可用（剔除了、不在记录里、或那一刻自己也被处理）的部分改成 `zero`（`_interpolation_fallback`），所以输出那里是 0、掩码写置零。**电刺激的影响范围**（同轴 ±2、全部）用表里的余量（`margins`、`open_s`，以前是默认值），跳过剔除的触点。**导出的掩码表**（`export.mask_items`）：实际处理的范围（含参考前后加宽 `ref_pad_s`、合并 `merge_gap_s`、刺激波及的触点——原因写 `stim`——、插值退成置零的部分），处理方法写 `kept, out of reference` / `zero, out of reference` / `interpolated, out of reference`；双极对在任一触点被掩码处带掩码，**Laplacian 行在它或它的两个邻点被掩码处带掩码**（`derived_from`）；剔除的触点各一行（整条记录，`removed`）。

**③ 滤波：主频带＋HFO（`seeg/chain.py` `_hfo_blocks`，`seeg/stages.py`，`seeg/working.py`）**：HFO 频带从 ② 处理后的信号另走带通＋降采样，和运行里的完全一样：`H7` 流式算出的与存盘的 `hfo.npy` 逐点相同（四种 HFO 滤波 fir / fir_causal / iir / iir_zp，平均和双极，含置零、掩码、插值的段；因果 FIR 的输出比输入晚 `lag` 个采样，参考外的段按这个延迟对应，和运行一样）。按窗口算时 HFO 只预热 2 s（801 个系数的 FIR 在 2 kHz 是 0.4 s），延迟补偿的 FIR 在窗口后多读 1 s。**运行到此步**存 S6 和（HFO 开着时）H6 的金字塔（`keys_of`），两个都在才算“已运行”。查看器：S4＝③ 的 HFO（按需或存的），S6＝结果里的 HFO，没有当前结果时是 H7 的预览，**也有自己的整段包络**（`preview_sig` / `preview_file` / `make_preview` 带 `key`，文件名 `H7_<签名>.npz`；`seeg_binding.start_preview_stages` 先做主频带、再做 HFO）。

**① 的界面：列表和全记录粗时频图（`seeg/overview.py` 重写）**：左边是电极轴→触点两级可折叠的列表（`SeegPrepBackend.corrList`：每个轴的触点数、建议数、勾了几个；每个触点的“不相关”和“反相”占比、状态；勾选＝① 的清单），列表本身不画图。右边是选中的触点在**所有记录、所有时间**的粗时频图：直接用辅助里的 `spectro.npy`（每 10 s 一列、48 个对数频段；2.5 Hz 以下的对数频段比频谱的 0.5 Hz 分辨率（2 s Welch 窗）还窄，有 7 个频段里没有频谱点（`NaN`），以前画成空白条，2026-12-10 起 `bins_used` 让它们读频率最近的有值频段，图上不再有空白；纵轴仍从 0.5 Hz 起），记录按时间并排、中间留 6 像素，每个记录下面有自己的钟点刻度（相邻记录的标签太近时去掉后一个的起点）；图下面两条证据带：**相关**（`nbcorr`，灰：越亮越高；红：① 算作离群的段）、**增益**（`shgain`，灰：0–1.5；浅紫：负；紫：反相段）；浅蓝＝刺激窗口（不算）。选中**电极轴**：它的触点按顺序叠放，每条带一条细的标记带（红 / 紫），剔除的触点变淡。色标：统一（所有触点、所有记录的 2–98 % 分位，抽样）或本触点（与细看窗口的色标开关是同一个）。点图上一处：打开那个记录（`openRequested`，窗口跟着换），触点进焦点，**细看窗口**移到那个时刻；细看窗口在图上画成白框。`SeegFocus` 只留细看窗口（现算的，开放记录的一个窗口）：以前左边“整条记录”的图要读整条原始信号，现在由这张图代替。删掉的：`overview.render`（每个触点一行的总览）及其选项、谱图墙（`_put_wall`、`Quality.wall`）。

**残余复检去掉了**（你 2026-12-07 的决定）：`seeg/audit.py`、`s_audit` 卡片、参数表的 `audit` 一节、全部运行里的复检、查看器里“残余复检”的标记都删了；以前存下的 `audit.json` 留在结果目录里，不再读取。EEG 支线的残余复检不受影响。

**实测**（开发集患者 1，5 个记录 2.68 小时，198 个触点，离屏通过窗口，`tools/seeg_ui_real.py`）：两步评估 8 s（辅助已有）；① 选一个触点出图 13–14 ms（最多 19 ms），选一个 15 个触点的电极轴 48–57 ms，第一次（映射谱图、找色标）0.06 s；点图打开另一个记录并出细看图 1.2–1.5 s；换焦点触点 0.07–0.09 s（以前每次还要算整条记录的图，0.15–0.17 s）；③ 预览 1.1–1.3 s；HFO 开着时 S4 的 10 s 窗口 0.65 s、S6 预览 0.70 s；③ 运行到此步（含 HFO）5 个记录 125 s（只有主频带 43 s）；全部运行 53 s（含 HFO 137 s；含残余复检时 62 s）。`tools/seeg_perf.py`（同一病人，`out/perf/seeg_perf_round3.json`）：① 选一个触点 11.8 ms（最多 14.9），一根电极轴 35.6 ms；移到下一个触点直到它的细看图出来 63 ms（以前每个新触点的第一张图约 0.25 s）；查看器各阶段、各跨度的拖动、缩放、滚动没有一帧写“正在计算”。**患者 2**（5 个记录 4.76 小时，162 个触点）：选一个触点 13 ms（最多 22 ms），一根 12 个触点的轴 46 ms；① 建议 T'1 A'12 B'12 T'6，② 建议 A'12（① 已勾）；HFO 的 10 秒窗口约 0.5 s；全部运行含 HFO 206 s。

**测试**：`test_seeg_negative_gain.py`（3）、`test_seeg_three_handlings.py`（5：插值退成置零、刺激范围用表里的余量并跳过剔除的触点、病人会话把余量传给每个记录、插值段和掩码段一样离开平均、掩码表＝实际处理的范围含 Laplacian 行和剔除的触点）、`test_seeg_overview.py`（3，重写：一个触点的图和证据带、电极轴叠放、钟点刻度）、`test_seeg_working.py`（H6 / H7 与运行逐点相同；HFO 开着时的阶段、存盘和两个频带的预览）、`test_seeg_assess.py`（不相关的触点归 ①、② 不列）、`test_seeg_prep.py`（两张清单、自动勾选只勾一次）、`test_seeg_config.py`（迁移到五步、四步）；`test_seeg_binding_signal.py`（1，见下）；删掉 `test_seeg_audit.py` 和 `test_seeg_overview_fast.py`（它核对的是已删除的总览画法）。**最后的全量测试里查出的一个崩溃（已修）**：后台整段包络的线程做完一个记录后发“做好了”，原来连到绑定对象上的一个 lambda；测试结束、窗口拆掉之后才送到时，进程直接崩溃（Windows access violation，一次，与时间有关）。现在信号对象是查看器的子对象、用自己的方法接收（`seeg_binding._StageSignal`）：查看器没了，排着队的调用随它一起丢掉；线程发现它没了就停。`tools/seeg_ui_check.py` 46 步（由 `tests/test_app_ui.py` 运行），`tools/seeg_ui_real.py`（`--hfo --stages --process`，10 步）在真实数据上全部通过。**未验证**：真实屏幕和真实显卡上的样子。

### 10.21 第三轮之后（2026-12-08）：② 的“与邻点不相关”开关、③ 的整段包络、电刺激核对

**② 的高级开关 `quality.nbcorr_stretch`（默认关）**（`seeg/config.py`、`seeg/cards.py`、`seeg/assess.py` `assess_record`）：打开后恢复 2026-12-07 之前的规则。10 s 段里 `nbcorr` 的稳健 z 低于 −`z_limit` 算第四票，而且单独就够（原因 `nbcorr`，“与邻点不相关”）。只在至少一个邻点自己正常（没有多项离群、短时突发、硬故障）并且和它自己的某个邻点相关时才算这个触点的，所以一根轴的末端好触点不会因为旁边的坏触点被算坏。开关在 `cfg["quality"]` 里，所以是 ② 的评估键（`assess.key`）和 ②、③、④ 签名的一部分。加这个键之后，旧的 ②–④ 确认和存下的 ③ 阶段会显示“已过期”一次。开发集（`aids_v5`）上，关：② 标出 37,309 触点·秒，建议只有 A'12；开：151,764 触点·秒，与 2026-12-07 之前的数完全一样，建议是患者 1 A'11 A'5 D'12 I'4 N'8、患者 2 T'1 A'12 B'12。测试：`test_seeg_assess.py` 加了 2 个，合成数据上验证：开关打开后整条不相关的触点被判坏、发作样的轴和刺激中的饱和不判、末端的好触点不被牵连、单靠邻点相关也能成立。

**③ 的整段包络**（`seeg/working.py` `_attach_preview`、`seeg/stages.py` `BEFORE_REFERENCE`、`ui/seeg_binding.py` `start_preview_stages`）：③ 没有“运行到此步”存下的阶段时，查看器的 S3（主频带，链路键 S6）、S4（HFO，H6）和 ④ 的预览一样，在后台给每个记录做整段包络，存为 `stages/S6_<签名>.npz`、`H6_<签名>.npz`。它们和运行存下的 `S6.npz` / `H6.npz` 不冲突，运行之后就用存下的那个。签名 `preview_sig` 对这两个键不含参考设置（`montage`），因为 ③ 在参考之前，改参考不用重做。后台的顺序：屏幕上正在看的阶段先做，其余按 S5、S3、S6、S4（先主频带、后 HFO）；同一频带里当前记录先做。真实数据（患者 1，5 个记录，2.68 小时，198 触点）：S3 每记录分钟约 0.26 s（GP 7 分钟 1.8 s，HH 32.5 分钟 8.4 s）；S4（HFO）每分钟约 0.57 s，5 个记录合计 92 s；做好之后整条时间线的包络 11–15 ms，198 行都有值。测试：`test_seeg_working.py` 加 1 个（包络就是阶段自己的采样的最小 / 最大、接上后长视图直接用、改参考签名不变、改低通签名变、运行后用存下的阶段）。

**电刺激核对、A'5/A'6 镜像**：只读测量，见 `docs/p32_seeg_stim.md`（`tools/seeg_stim_check.py`、`tools/seeg_antiphase_pair.py`）。程序行为没有改。

**HFO 一直可以看（2026-12-10）**（`seeg/working.py` `record_sources`、`VIEW_ONLY`；`seeg/stages.py` `preview_sig` / `make_preview`；`seeg/cards.py` `SeegCards.companions`；`ui/prep_backend.py` `_locked_stages`）：查看器的 S4（③ 的 HFO，参考前）和 S6（④ 的 HFO，参考后）不再只在 `hfo.enabled` 打开时才有。开关关着时，用一份把 `hfo_enabled` 设为真的参数副本（③ 卡片上的 HFO 频带、滤波器、采样率）按需算窗口，标签后加“（仅查看，不存盘）”。有当前结果但结果里没有 HFO 时，S6 也按同一条链路和参考按需算。运行（`process`）和“运行到此步”只在开关打开时做、存 HFO，导出也只在那时有 HFO 文件。两个 HFO 阶段和其他按需阶段一样在后台做整段包络。包络的签名对 HFO 键（H6、H7）把 `hfo_enabled` 当作真（开关本身不改变这个频带的样子：打开开关后看到的是同一组数，包络不用重做）；主频带的键（S6、S7）不再含 `hfo_*` 参数（改 HFO 设置不让主频带的包络失效；这会让已存的主频带包络作废一次）。锁定：③ 还没到时，S4 跟 S3 一起锁（`companions = {"S3": ("S4",)}`）；S5、S6 是结果，从不锁。真实数据（患者 1，开关关着）：阶段按钮 S0–S6 都在，10 秒窗口 S4（192 个触点）0.69 s、S6（174 对双极）0.69 s。测试：`test_seeg_working.py` 加 2 个（开关关着能看且不存、和开着时逐点相同、签名不含开关、包络、锁），`tools/seeg_ui_check.py` 46 步（检查阶段按钮），`tools/seeg_ui_real.py` 加一步“开关关着的 HFO”。
