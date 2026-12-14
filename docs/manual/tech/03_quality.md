## 3. 质量检测（S1）与残余复检（S7）

本章说明 `eegstudio` 怎样判断“某个通道在某段时间的数据能不能信”：处理链最前面的 S1 坏道质量掩码，以及处理链最后、在最终信号上再做一遍的 S7 残余复检。两者用同一个因果检测器 `CausalQuality`（`src/eegstudio/pipeline/engine/quality.py:55`），只是配置不同、输入不同、结果的去向不同。文中的代码位置都是相对仓库根目录的 `路径:行号`，写作时逐一读过源文件核对。

数值部分是旧软件 `eegprep`（`D:\Projects\Motion\Epilepsy\prep\src\eegprep\`）原样移植过来的：`engine/quality.py` 与旧的 `eegprep/quality.py` 逐字节相同；`engine/channel_quality.py` 只删掉了旧实验函数 `diagnostic_pass`，并把 `CausalRepairFilter._interval` 换成同样逻辑的 `add_interval`。`docs/p1_p2_findings.md` §2 记录了 8 组冻结配置的黄金回归：新流水线逐位复现旧引擎，float64 下最大绝对差为 0.0，包括第二轮残余处理。

### 3.1 作用与位置

#### 3.1.1 在处理链中的位置

快照的定义见 `src/eegstudio/pipeline/runner.py:25-26`：`S1 原始（质量掩码为叠加层）→ S2 坏道置零/插值 → S3 高通+陷波 → S4 去伪迹 (ASR) → S5 重参考 → S6 低通+降采样 → S7 残余复检（最终）`。S2 到 S5 的顺序可以从预设里选（`runner.py:29-42`），但 S1 永远在最前，S6 永远在最后，S7 接在 S6 的输出后面。

- **S1（第一轮）**：`fit_qc`（`runner.py:68-100`）分块扫一遍原始记录，产出 `QcFit(masks, calibration)`。**S1 不改信号**（卡片说明“只产生掩码，不改信号；掩码是之后每一步的输入”，`src/eegstudio/pipeline/cards.py:79`），S1 快照就是原始信号，掩码作为叠加层显示。
- **S2 到 S6**：`Pipeline` 把 `qc.masks` 和 `qc.calibration` 交给 `MaskTracker`（`runner.py:167`，`src/eegstudio/pipeline/steps.py:48-110`），把它们变成每个数据块逐通道的 `bad` 和 `caution` 标志，后面每一步都看这两个标志。
- **S7（第二轮）**：`ResidualStage`（`runner.py:302-326`）在 S6 输出（输出采样率，默认 250 Hz）上再跑一次检测器，把新发现的残余异常写进最终的质量掩码和可疑标记（`runner.py:407`、`runner.py:424-425`）。**P21 起默认是只读审计**：信号原样通过（最终信号 = S6 的值），`processing.residual_apply = true` 才像旧引擎那样把判为无效的通道**往后**置零或插值。

#### 3.1.2 掩码契约：四种状态

一条掩码的结构是 `{channel, start, end, reason, status}`，时间以秒计、从记录开头算起（`src/eegstudio/viewer_core/quality_view.py:4`）。`status` 只取下面四个值；没有记录就等于没有存标记，**不代表“临床上干净”**（`src/eegstudio/pipeline/engine/channel_quality.py:132-135`）。

| status | 界面名与颜色（`quality_view.py:16-16`） | 含义 | 来源 |
|---|---|---|---|
| `invalid` | 无效，红 `#d0364a` | 这段观测明确不可用 | 第一轮硬故障（`flat`/`saturation`/`nonfinite`）和它后面的 `recovery_hold`；第二轮的 `RESIDUAL` 原因；人工标坏 `manual`；参考不可用 `reference_unavailable` |
| `unknown` | 未知，灰 `#6b7a89` | 没有能力判断，**不是**检出的坏段 | `quality_warmup`（开头没收满一个观察窗）、`notch_warmup`（检测滤波器没稳定）、`filter_warmup`（最终信号前 `warmup_seconds`）、`filter_recovery`（每次掩码变化、滤波器重置后的稳定期） |
| `suspect` | 疑似，黄 `#e0a020` | 触发了软规则，需要留意但不判死 | 单独的大幅值 `high_amplitude`、突跳 `step`、原始极端值 `raw_extreme_*`；ASR 超限 `asr_limit_or_unstable` |
| `reconstructed` | 重构，蓝 `#3a78c8` | 这里的数值是算出来的，不是采集到的 | 插值 `spatial_idw`/`output_spatial_idw`，ASR 重构 `asr_reconstructed` |

`sample_flags`（`channel_quality.py:132-144`）把四种状态编码成 uint8 位域：无效 1、未知 2、疑似 4、重构 8。这个函数是从旧软件的数据集格式移植来的，`eegstudio/src` 里目前没有地方调用它（全文检索确认）。

#### 3.1.3 下游怎么对待每种状态

- **S1 的 `masks`**（原始硬故障检测器产生，只有 `invalid` 和 `unknown`）：`MaskTracker` 只要某个通道当前被任何一条 mask 覆盖就记为 `bad`，**不区分 status**（`steps.py:97`）。所以开头 `quality_warmup` 那一个窗口（默认 0–2 s）在所有通道上也会被当作坏段。`bad` 的通道在 S2 置零或插值（`steps.py:123-140`）；`bad` 状态一变，S3/S6 的滤波器状态就重置，ASR 重新计时，同时记一段 `filter_recovery`（`runner.py:253-260`）；平均参考只用 `~bad` 的通道（`steps.py:276-280`）；任何通道 `bad` 时 ASR 都不作用于这个块（`steps.py:200`）。
- **S1 的 `calibration`**（诊断检测器产生，`invalid`/`unknown`/`suspect` 三种都收）：变成 `caution`（`steps.py:59-62`、`steps.py:101`）。`caution` 的通道不能当插值的供体（`steps.py:127`），这些时段也不能拿来做 ASR 校准（`steps.py:172-177`、`steps.py:217-226`；`fit_asr` 同样用 `qc.calibration`，`runner.py:129`）。**它不会让信号被置零。**
- **S7 的行**：`invalid` 从判定时刻起往后填充（插值，否则置零）；不是 `good` 的通道（含 `unknown`、`suspect`）不当插值供体（`channel_quality.py:218-226`）。
- **最终的 `quality.json`**：`final_quality`（`channel_quality.py:147-167`）把 `invalid` 和 `unknown` 归入 `masks`，把 `suspect` 和 `reconstructed` 归入 `flags`，然后按“通道 + 状态”裁剪、合并（`normalized_intervals`，`channel_quality.py:106-129`），写进 `quality.json`（`runner.py:474`）。

### 3.2 检测器 `CausalQuality`：逐步算法

#### 3.2.1 时间网格与因果性

- 观察窗 `window = round(fs × window_seconds)`，更新步长 `step = round(fs × step_seconds)`（`quality.py:63-64`）。要求窗长至少 2 个样本、步长至少 1 个样本、窗长是步长的整数倍，而且两者乘以 fs 后都必须是整样本（误差 ≤ 1e-8），否则抛 `ValueError`（`quality.py:65-68`）。默认 2 s / 1 s；在 500 Hz 下就是 1000 / 500 个样本。
- `feed` 把任意长的输入块切到步长网格上（`quality.py:97`：`n=min(self.step-self.position%self.step, ...)`）。只有当 `position % step == 0` 且 `position >= window` 时才做一次判定（`quality.py:115-116`）。所以判定时刻固定在“从记录开头起的步长整数倍”，**和读文件的块大小无关**（`quality.py:58`；`p1_p2_findings.md` §2 实测块大小的影响 < 1e-12）。
- 判定时刻为 `t = position/fs`。只用缓冲区里最近 `window` 个样本，即 `[t − window_seconds, t)`（`quality.py:105`、`quality.py:113`），结论写到 `[t, t + step_seconds)`（`quality.py:222-223`：`start=start, end=start+self.step/self.fs, observation_start=(position-window)/fs, observation_end=start`）。例：在 t = 10 s 看 [8, 10)，结论对 [10, 11) 生效，**不回填过去，不用未来样本**（旧手册 `prep/src/eegprep/manual/stage2-quality.md` “时序”一节的说法相同）。
- 文件末尾不补判：没收满一步的尾巴不产生判定（`quality.py:59`）。最后一行可能超出记录末尾，最终合并时会裁到记录时长（`channel_quality.py:113-114`）。
- 第一个观察窗收满之前没有判定。`initial_rows`（`quality.py:233-235`）为每个通道补一行 `[0, window_seconds)`，`reasons='quality_warmup'`、`state='unknown'`。

#### 3.2.2 检测前的滤波（只用于诊断检测器）

- 陷波：`pre_notch` 为真时，对 `line_frequencies` 给出的每个频率用 `scipy.signal.iirnotch(hz, pre_notch_q, fs=fs)` 设计，再用 `scipy.signal.tf2sos` 转成二阶节（`quality.py:73-74`）。`line_frequencies`（`quality.py:8-11`）调用 `harmonic_frequencies`（`src/eegstudio/pipeline/engine/signal.py:6-18`），取 `line_hz` 以及不超过 `line_max_hz`、且严格低于奈奎斯特频率的倍频。默认是 50 Hz 和 100 Hz。
- 高通：`highpass_hz` 非零时用 `scipy.signal.butter(2, highpass_hz, 'highpass', fs=fs, output='sos')`，放在陷波节之前（`quality.py:75-77`）。
- 滤波用 `scipy.signal.sosfilt`，跨块保存状态 `zi`（`quality.py:111`）。非有限样本先替换成 0 再滤波（`quality.py:110`）。
- 稳定时间：取所有二阶节分母多项式根（`np.roots`）的最大模 `r`，令 `settling_samples = ceil(log(1e-4)/log(r))`，也就是脉冲响应衰减到 1e-4 所需的样本数（`quality.py:80-81`）。每个通道在 `valid_after = window + settling_samples` 之前都标 `notch_warmup`（`quality.py:82`、`quality.py:191`）。通道一出现非有限样本，`valid_after` 就往后推（`quality.py:107-109`）。按默认参数（0.5 Hz 二阶高通 + 50/100 Hz、Q=30 陷波）实际算出来约 4.15 s：500 Hz 时 2074 个样本，2000 Hz 时 8293 个样本，所以诊断检测器的 `notch_warmup` 大约持续到 6.15 s。

#### 3.2.3 每个窗口的基本指标（`metrics`，`quality.py:14-52`）

输入是窗口内的信号：诊断检测器用滤波后的副本，原始检测器和残余检测器直接用输入本身。非有限值已替换成 0（`quality.py:122-123`）。每个通道算：

- `std_uv`：标准差 `x.std(axis=1)`（`quality.py:18`）。
- `abs_max_uv`：最大绝对值（`quality.py:19`）。
- `step_max_uv`：相邻样本差（`np.diff`，带 prepend）的最大绝对值（`quality.py:20-21`）。
- `flat_seconds`：满足 `|dx| <= flat_tolerance_uv` 的最长连续段，单位秒（`quality.py:22-33`）。没有前一块时，第一个差分是人为产生的，强制不算平直（`quality.py:27-28`）。
- `line_ratio`：用 `scipy.signal.welch(x, fs, nperseg=min(n, max(8, round(2·fs))))` 估功率谱（`quality.py:34`）。默认 2 s 窗下 nperseg 正好等于整个窗口，即单段 Welch，Hann 窗，频率分辨率 0.5 Hz。分母取 1 Hz 到 `min(line_max_hz, fs/2)` 频带内的功率和（`quality.py:35`、`quality.py:40`）；分子取每个工频中心 ±`line_halfwidth_hz` 内、且落在分母频带内的功率和（`quality.py:36-39`）。比值用 `np.divide(..., where=power>0)` 计算，分母为 0 时记 0（`quality.py:41`）。

由这些指标直接得出的原因词（`quality.py:45-47`）：

| 原因词 | 条件 |
|---|---|
| `low_std` | `std_uv < std_min_uv` |
| `high_amplitude` | `abs_max_uv > abs_max_uv` 参数 |
| `step` | `step_max_uv > step_max_uv` 参数 |
| `flat` | 窗内最长平直段 `>= flat_seconds` |
| `line_noise` | `line_ratio > line_ratio_max` |

注意：默认窗长 2 s、`flat_seconds` 也是 2 s，而窗内平直段最多只有 `window − 1` 个差分，单靠窗内统计永远够不到 2 s。真正起作用的是跨步累计的“平直尾长” `flat_tail`：`feed` 在**原始输入**上逐步累计它（`quality.py:99-103`），判定时取 `max(窗内值, flat_tail/fs)`（`quality.py:197-198`）。

#### 3.2.4 判定时追加的规则（`_decide`，`quality.py:119-230`）

- `nonfinite`：原始窗口里有非有限值（`quality.py:121`、`quality.py:179`）。实际运行中 `Pipeline.process` 遇到非有限输入会直接报错（`runner.py:249-250`），而从 int16 计数换算来的 µV 也不会出现非有限值，所以这一条主要是保护性的。
- 原始 `low_std`：在**未滤波**的原始窗口上 `std < std_min_uv` 也记 `low_std`，防止陷波或高通掩盖断线或平直（`quality.py:182-183`）。严格模式（`hard_strict`）下不加这一条。
- `saturation`：有 ADC 限值 `limits[i] = (lo, hi, tol)` 时，把 `raw <= lo + tol` 或 `raw >= hi − tol` 的样本算作触轨。严格模式要求触轨样本比例 `>= saturation_fraction`，非严格模式只要有一个样本触轨就算（`quality.py:185-189`）。限值由 `adc_limits`（`runner.py:55-57`）按每通道增益算：`(−32768·g, 32767·g, g)`，容差是一个计数。增益从记录的 `uv_per_count` 读，读不全就传 `None`，此时不做饱和检测（`src/eegstudio/pipeline/session.py:364-366`）。旧软件用 EDF 的物理量程、容差取 0.25 个分辨率（`prep/src/eegprep/assess.py:73-77`）。这是新旧之间的一处输入差异：检测算法相同，限值的来源不同。
- `raw_extreme_amplitude`、`raw_extreme_step`：只在 `raw_extreme_guard` 打开时检查（诊断检测器会打开），条件是原始窗口最大绝对值 `> raw_abs_max_uv`、原始相邻差 `> raw_step_max_uv`（`quality.py:194-196`）。按 `p0_findings.md` §9 记录的 NK 增益 0.09765625 µV/计数，int16 的满量程约为 ±3200 µV，低于默认的 5000 µV，所以在这类数据上 `raw_extreme_amplitude` 理论上不会触发。这是推算，没有在结果文件上核对。
- 模式开关：`hard_only` 时只保留 `flat` 和 `low_std`，也不算复合规则（`quality.py:177`、`quality.py:199`）；`hard_strict` 时只保留 `flat`（`quality.py:178`），同时不加原始 `low_std`，饱和改按比例判。`hard_only`、`hard_strict` 和 `raw_extreme_guard` 都不在 `default.toml` 里，由构造检测器的函数注入（`channel_quality.py:17-19`、`runner.py:46-52`）。

`composite_outlier`（跨通道复合离群）只在至少 4 个通道、且不是 `hard_only` 时计算（`quality.py:199`），由下面几项组成：

- 幅度偏离：`logsd = log(max(std, 0.01))`，`z` 是 `logsd` 在各通道间的稳健 z 值（`quality.py:125`、`quality.py:130`）。
- 高频比：`hf = std(diff(x)) / max(std, 0.01)`，`hz` 是 `hf` 的稳健 z 值（`quality.py:126`）。
- 稳健 z：`(v − median)/max(1.4826 × MAD, 0.1)`（`quality.py:127-129`）。1.4826 是正态分布下把 MAD 换算成标准差的一致性常数。
- 邻道相关：先去均值，相关矩阵取 `|xᵢ·xⱼ| / (‖xᵢ‖‖xⱼ‖)`（用 `np.linalg.norm`），对角线置 0（`np.fill_diagonal`），每个通道取所在行的 0.9 分位数（`np.quantile(cm, .9, axis=1)`，`quality.py:146-151`）。对角线的 0 也参与这个分位数。所以“最低通道相关”度量的是一个通道和其他通道的绝对相关中较高的那部分，并非真正按电极位置找的“邻近”通道。
- 判定规则（`quality.py:200-201`）：`atypical = z > robust_z 或 logsd > 自适应阈值`；满足 `(atypical 且 (hz > robust_z 或 corr < correlation_min)) 或 (hz > robust_z 且 corr < correlation_min)` 就记 `composite_outlier`。**相关低单独不判**，必须和幅度偏离或高频比偏离同时出现。
- 自适应阈值（`adaptive`，默认关闭）：`history` 是一个 `deque`，长度上限为 `history_seconds/step_seconds` 次判定（`quality.py:87`），**只在所有通道都没被判坏、且全部有限时**才追加一次各通道的 `logsd`（`quality.py:228-229`）。累计时长 `>= baseline_seconds` 后，每个通道的阈值为 `median + max(log 4, min(robust_z × scale, log 10))`（`quality.py:152-158`），也就是相对历史中位标准差放大 4 到 10 倍，并且只作用于复合规则，不影响硬阈值（`quality.py:157`）。这个阈值以 `adaptive_std_limit_uv = exp(threshold)` 写进行里（`quality.py:227`）。

#### 3.2.5 迟滞：坏了马上判坏，好了要连续几次才算恢复

- 只要有任何原因，`bad[i] = True`，干净计数清零（`quality.py:203`）。
- 没有原因时干净计数加 1。计数达到 `recovery_updates`（默认 3）才恢复为好。例外是没有滤波器的检测器在第一次判定（`position == window`）时可以直接判好（`quality.py:219-221`）。
- 处于“坏但这次干净”的行，`reasons` 写成 `recovery_hold`，`detected_reasons` 为空（`quality.py:224-225`）。默认参数下，一次判坏 [t, t+1) 之后，[t+1, t+3) 两步是 `recovery_hold`，t+3 才恢复；坏段因此至少延长 2 s。
- 每行还记录 `std_uv`、`abs_max_uv`、`line_ratio`、`raw_std_uv`、`robust_deviation_z`、`hf_z`、`correlation`、`adaptive_ready` 等诊断量（`quality.py:50-51`、`quality.py:192-193`、`quality.py:222-227`），供审计用。

### 3.3 从行到严重度，再到区间

#### 3.3.1 `classify_rows`（`channel_quality.py:55-72`）

三个集合在 `channel_quality.py:12-14` 定义：`HARD = {flat, saturation, nonfinite}`，`RESIDUAL = HARD ∪ {low_std, line_noise, composite_outlier}`，`UNKNOWN = {quality_warmup, notch_warmup, filter_warmup, filter_recovery}`。每一行按下面的顺序判定：

- 行上带 `quality_unassessed`（S7 中被保护的行）：`unknown`，不计无效原因。
- 检出原因（`detected_reasons`）与 `HARD`（`hard=True` 时）或 `RESIDUAL`（`hard=False` 时）有交集：`invalid`。
- 当前原因（`reasons`）里有 `UNKNOWN` 中的词：`unknown`。
- 还有其他检出原因：`suspect`。例如 `high_amplitude`、`step`、`raw_extreme_*`。
- 只有 `recovery_hold`：沿用这个通道上一行的严重度（`states`），没有上一行时为 `unknown`。如果沿用的是 `invalid`，`invalid_reasons` 写 `recovery_hold`。
- 都不满足：`good`。

#### 3.3.2 `intervals`（`channel_quality.py:75-78`）

把指定严重度的行直接转成区间 `{channel, start, end, reason, status}`，每行一段（默认一步 1 s）。`reason` 优先取 `invalid_reasons`。合并发生在后面：最终结果在 `normalized_intervals` 里按“通道 + 状态”合并（`channel_quality.py:106-129`）；人工决定生效时在 `apply_overrides` 里合并（`quality_view.py:253-269`）。

#### 3.3.3 三种检测器配置对照

第一轮 `fit_qc` 在同一遍读数中并行喂给两个检测器（`runner.py:78-93`）。第二轮在 S6 输出上用第三种配置：

| | 原始硬故障检测器 `raw_detector` | 诊断检测器 `diagnostic_detector` | 残余检测器 `residual_detector` |
|---|---|---|---|
| 定义 | `channel_quality.py:17-19` | `runner.py:46-47` | `runner.py:50-52` |
| 所在轮次 | 第一轮（S1）→ `QcFit.masks` | 第一轮（S1）→ `QcFit.calibration` | 第二轮（S7） |
| 输入 | 原始 µV，输入采样率 | 原始 µV，检测内部做 0.5 Hz 高通 + 陷波 | S6 输出，输出采样率 |
| 检测前滤波 | 无（`pre_notch=False`） | `butter` 二阶高通 `pre_highpass_hz` + `iirnotch` | 无（`pre_notch=False`，信号已滤过，不重复陷波） |
| ADC 限值 | 有（饱和按比例判） | 有（触轨一个样本就算） | 无（处理后的数值不能当 ADC 轨） |
| 模式 | `hard_only`、`hard_strict`，自适应关 | 全部规则，`raw_extreme_guard=True`，自适应按配置 | 全部规则，自适应按配置，无原始极端值保护 |
| 可能的原因 | `flat`、`saturation`、`nonfinite` | 全部 | 除 `saturation`、`notch_warmup`、`raw_extreme_*` 外的全部 |
| 分类 | `classify_rows(hard=True)` | `classify_rows()` | `ResidualChannelHandler.apply` 内 `classify_rows`，跨块保存状态 |
| 保留的严重度 | `invalid`、`unknown` | `invalid`、`unknown`、`suspect` | 全部行；最终按状态分入 masks 或 flags |

由此得到一个审计时很重要的结论：**真正决定 S2 置零或插值哪些数据的，只有平直、饱和、非有限三类硬故障**（加上它们的恢复保持和开头的预热窗）。幅值上限、最低通道相关、工频占比、最小标准差、稳健 z 这些参数，在第一轮只影响 `calibration`（插值供体和 ASR 校准的排除范围），在第二轮才会让信号被置零。按代码，`high_amplitude` 不属于 `HARD`，也不属于 `RESIDUAL`，两轮里都只是 `suspect`。卡片的提示文字已据此改正（P19）：幅值上限为“超过则该窗判为疑似：不作插值供体、不进 ASR 校准（不置零）”，最低通道相关为“与其余通道相关过低、且同时幅度或高频偏离时判综合离群（单独一项不判）”（`cards.py:60-60`；之前分别写的是“判为无效”和“几乎不相关则判疑似”）。

#### 3.3.4 第二轮：`ResidualStage` 与 `ResidualChannelHandler`

- `run_record` 先构造 `Pipeline`，再构造 `ResidualStage`（`runner.py:393-398`）。`protect_residual=True`（默认）时，第一轮的每条 mask 向后延长一个滤波稳定时间 `settling`，作为保护区间；预热时长取 `max(processing.warmup_seconds, settling)`。
- 每个块的处理顺序是 `stage.process(pipe.process(x))`（`runner.py:407`）。`ResidualStage.process` 先在**未填充**的 S6 输出上 `detector.feed(y)`，再 `handler.apply(y, rows)`（`runner.py:317-326`）。检测看到的始终是处理后、尚未被本轮填充的波形，“填补不会把它认证为好数据”（`channel_quality.py:171-174`）。
- `apply` 先把观察范围落在预热期内的行改成 `filter_warmup`，与保护区间重叠的行改成 `filter_recovery`，两者都标 `quality_unassessed`（`channel_quality.py:201-206`）。这样做是为了不在第一轮置零的边缘或滤波器恢复期里检出“离群”，越修越多（`docs/p16_findings.md` §2）。然后分类（`channel_quality.py:207`，`hard=False`，即 `RESIDUAL` 算无效）。
- 填充严格往后：在每个判定边界 `round(start·fs)` 处更新 `bad = (severity == 'invalid')`、`untrusted = (severity != 'good')`；从这个边界到下一个边界，对 `bad` 通道用空间插值（排除 `bad`、`untrusted` 和受保护的通道），插值条件不满足时置零，并记 `output_spatial_idw` 或 `output_masked_placeholder`（`channel_quality.py:211-227`）。
- `processing.residual_enabled = false` 时直接放行，只剩 `initial_rows`（`runner.py:310`、`runner.py:318-319`）。
- 跑完后再对 `stage.rows` 统一做一次 `classify_rows`（`runner.py:424`），因为开头的预热行从没进过 `apply`，还没有严重度。然后 `final_quality` 合成最终结果：第一轮 masks + 全通道 `[0, warmup)` 的 `filter_warmup`（unknown）+ 残余的 invalid/unknown + `filter_resets`（unknown）+ 处理动作（`reference_unavailable` 为 invalid，插值和 ASR 重构为 reconstructed，`asr_excess_mask` 改名为 `asr_limit_or_unstable` 并记 suspect；`masked_placeholder` 已由 masks 覆盖，跳过）（`channel_quality.py:147-167`）。
- **S7 之后不再修补**：残余段作为掩码随数据交给下游，“不是坏段”的决定对它们不起作用（`docs/p16_findings.md` §2）。P21 起默认连置零也不做（`ResidualStage.apply`，`residual_apply`）：`handler.apply` 照常运行（它给行分类，预热期和第一轮已掩码的段不被判），但返回的置零结果被丢弃，`handler.actions` 清空，所以报告里没有“置零/重构”的记录，也不会有“重构”标记。实测（4 条记录各 1 h，S7 开关各跑一次）：它只改动 0.09%–0.16% 的输出样本，原因是 `composite_outlier`（约 60%）和恢复保持（约 40%），其中 5%–20% 本来就被第一轮盖住（`spikes/residual_effect.py`）。

`channel_quality.combine`（`channel_quality.py:88-103`）和 `quality.window_bad`（`quality.py:238-244`）是旧软件 Stage 2 的辅助函数，一同移植过来，但 `eegstudio/src` 里没有地方调用。

### 3.4 实际调用的包与函数

| 函数 | 用途 | 位置 |
|---|---|---|
| `scipy.signal.welch` | 窗口功率谱，用于工频占比 | `src/eegstudio/pipeline/engine/quality.py:34` |
| `scipy.signal.iirnotch`、`scipy.signal.tf2sos` | 检测副本的陷波设计 | `quality.py:74` |
| `scipy.signal.butter`（`output='sos'`） | 检测副本的二阶高通 | `quality.py:76` |
| `scipy.signal.sosfilt`（带 `zi`） | 跨块因果滤波 | `quality.py:111` |
| `numpy.roots`、`numpy.log`、`numpy.ceil` | 由极点模估计滤波稳定样本数 | `quality.py:80-81` |
| `numpy.diff`、`numpy.flatnonzero`、`numpy.r_` | 突跳、平直段长度 | `quality.py:20-33`、`quality.py:99-103` |
| `numpy.std`、`numpy.max`、`numpy.abs` | 标准差、幅值 | `quality.py:18-19`、`quality.py:126`、`quality.py:181-193` |
| `numpy.divide(..., where=)` | 工频比（分母为 0 时置 0） | `quality.py:41` |
| `numpy.median` | 稳健 z 与自适应基线 | `quality.py:128`、`quality.py:156` |
| `numpy.linalg.norm`、`numpy.fill_diagonal`、`numpy.quantile` | 跨通道相关的 0.9 分位数 | `quality.py:149-151` |
| `numpy.exp` | 自适应阈值换回 µV | `quality.py:227` |
| `collections.deque(maxlen=)` | 自适应历史 | `quality.py:2`、`quality.py:87` |
| `numpy.isfinite`、`numpy.where` | 非有限检测与置零 | `quality.py:108-110`、`quality.py:121-122`、`quality.py:180` |
| `bisect.bisect_right` | S7 中查行是否落在保护区间内 | `channel_quality.py:200-204` |
| `numpy.ceil`、uint8 位或 | 样本级位域 | `channel_quality.py:140-143` |
| `engine.repair.spatial_weights` | 近似 10-20 平面坐标的反距离加权插值矩阵（最多 `interpolation_max_bad` 个坏道） | `src/eegstudio/pipeline/engine/repair.py:19-35`，在 `channel_quality.py:219` 和 `steps.py:127` 调用 |
| `engine.repair.add_interval` | 连续动作区间的追加或延长 | `repair.py:75-83`，在 `channel_quality.py:222` 调用 |
| `hashlib.sha1` | 掩码 ID、质量检测缓存键、决定签名 | `quality_view.py:30-32`、`session.py:198-200`、`session.py:372-377` |

### 3.5 参数表

默认值来自 `src/eegstudio/pipeline/default.toml:6-31`（`[quality]`）和 `default.toml:85`、`default.toml:97`、`default.toml:100-101`（`[processing]`），由 `config.defaults()` 读入（`src/eegstudio/pipeline/config.py:10-11`）。旧版本保存的参数表缺键时，由 `config.complete` 补上默认值（`config.py:14-22`）。`make_config` 拒绝未知的节和键（`config.py:29-35`）。界面名称和范围来自 `cards.py:59-79`（① 坏道质量掩码）与 `cards.py:133-138`（⑦ 残余复检）。`cards.set_value` 对卡片上的数值参数检查 `lo ≤ v ≤ hi`，越界时报“…应在 lo–hi 之间”（`cards.py:201-202`）。不在卡片上的参数不受界面范围约束，只受引擎自身的检查。

| TOML 键 | 含义 | 单位 | 默认 | 界面名称 | 界面范围（步进） | 使用位置 |
|---|---|---|---|---|---|---|
| `quality.window_seconds` | 观察窗长 | s | 2 | 判定窗长（高级） | 1–10（0.5） | `quality.py:63`、`quality.py:65-68`、`runner.py:87-88`、`runner.py:315` |
| `quality.step_seconds` | 更新步长，也是每行的长度 | s | 1 | 判定步长（高级） | 0.25–5（0.25） | `quality.py:64`、`quality.py:87`、`quality.py:152` |
| `quality.recovery_updates` | 连续多少次干净判定才恢复 | 次 | 3 | — | — | `quality.py:221` |
| `quality.flat_tolerance_uv` | 相邻差不超过多少算平直 | µV | 0.05 | 平坦容差（高级） | 0.001–5（0.01） | `quality.py:22`、`quality.py:100` |
| `quality.flat_seconds` | 平直持续多久判 `flat` | s | 2 | 平坦判定时长（高级） | 0.5–30（0.5） | `quality.py:46`、`quality.py:198` |
| `quality.common_mode_enabled` | **全头大摆幅事件的总开关**：公共信号的摆幅和多数通道同时限幅都标成事件（全通道“可疑”，信号不动）；关＝不标事件，限幅平台各自掩码置零（`clip_policy`） | — | true | 标记全头大摆幅事件 | bool | `raw_detector`、`fit_qc`（`policy`） |
| `quality.common_mode_ptp_uv` | 公共信号（各通道逐点的中位数）在 2 s 窗内的峰峰值阈值 | µV | 2000 | 大摆幅事件阈值（高级） | 500–6000（100） | `quality.py` `_decide` |
| `quality.clip_estimate` | 限幅值从数据估计 | — | true | 不在卡片上（改配置） | bool | `channel_quality.py` `estimate_clip_limits` |
| `quality.clip_level_counts` | 手动设置的限幅值（计数）；0 = 自动 | 计数 | 0 | 限幅值（手动，0＝自动） | 0–32767（1） | `channel_quality.py` `estimate_clip_limits(manual_level=…)`：大于 0 时不读记录、不管数据，也不管 `clip_estimate` |
| `quality.clip_tolerance_counts` | 限幅容差 | 计数 | 3 | 限幅容差（高级） | 0–20（1） | 同上 |
| `quality.saturation_fraction` | 严格模式下触轨样本比例下限 | 比例 | 0.01 | 不在卡片上（旧窗口规则 `clip_per_sample = false` 才用） | 0.001–0.5（0.005） | `quality.py:189`（只对原始硬故障检测器生效；`clip_per_sample` 开着时第一轮不再用它，界面上隐藏） |
| `quality.clip_per_sample` | 限幅逐样本判定（关＝旧的 2 s 窗口规则） | — | true | 不在卡片上（内部常数） | — | `runner.py` `fit_qc`；`channel_quality.py` `ClipTracker` |
| `quality.clip_min_samples` | 连续多少个样本贴着限幅值才算平台 | 个 | 2 | 不在卡片上（内部常数） | — | `ClipTracker(min_run=…)` |
| `quality.clip_hold_seconds` | 平台结束后继续掩码多久，相距更近的平台合并 | s | 0.1 | 不在卡片上（内部常数） | — | `ClipTracker(hold_seconds=…)` |
| `quality.clip_policy` | 只在“标记全头大摆幅事件”关掉时用：`zero` 每个限幅平台掩码置零 / `flag` 只标可疑 | — | zero | 不在卡片上 | — | `fit_qc` |
| `quality.clip_channel_min_seconds` | 单通道限幅（扣掉事件后）一串至少持续多久才掩码，更短的只标记 | s | 0.5 | 不在卡片上（内部常数） | — | `stuck_channels`；只对 `episode` 策略 |
| `quality.clip_episode_fraction` | 同一样本上至少这个比例的通道限幅才算全头限幅 | 比例 | 0.5 | 不在卡片上（内部常数） | — | `ClipTracker(episode_fraction=…)`；至少 2 个通道 |
| `quality.clip_episode_hold_seconds` | 事件在最后一个这样的样本之后继续多久；相距更近的事件合并 | s | 1.0 | 不在卡片上（内部常数） | — | `ClipTracker(episode_hold_seconds=…)` |
| `quality.clip_episode_blind` | S8 的模型在**限幅**事件里读为空（NaN）；公共摆幅的事件不挡模型 | — | true | 限幅事件里 S8 读取为空 | bool | `fit_qc` 把它写进每条限幅事件区间的 `blind`；`integrity_masks` 读它 |
| `quality.std_min_uv` | 标准差低于此值判 `low_std` | µV | 0.1 | 最小标准差（高级） | 0.01–5（0.05） | `quality.py:45`、`quality.py:183` |
| `quality.abs_max_uv` | 幅值上限，判 `high_amplitude`（疑似） | µV | 1000 | 幅值上限（高级） | 200–5000（50） | `quality.py:45`；`quality.py:195` 用作 `raw_abs_max_uv` 缺省时的基数 |
| `quality.step_max_uv` | 相邻点跳变上限，判 `step`（疑似） | µV | 200 | 相邻点跳变上限（高级） | 20–2000（10） | `quality.py:46`；`quality.py:196` |
| `quality.line_hz` | 工频基频 | Hz | 50 | —（与陷波不一致时给警告，`cards.py:320-323`） | — | `quality.py:10-11` |
| `quality.line_harmonics` | 是否包含倍频 | 布尔 | true | — | — | `quality.py:11` |
| `quality.line_max_hz` | 工频比分母频带上限，也是倍频上限 | Hz | 100 | — | — | `quality.py:9`、`quality.py:35` |
| `quality.line_halfwidth_hz` | 每个工频中心两侧的半带宽 | Hz | 1 | — | — | `quality.py:38` |
| `quality.line_ratio_max` | 工频功率占比上限，判 `line_noise` | 比例 | 0.3 | 工频占比上限（高级） | 0.05–1.0（0.05） | `quality.py:47` |
| `quality.correlation_min` | 复合规则中的相关下限 | 相关系数 | 0.4 | 最低通道相关（高级） | 0.0–0.9（0.05） | `quality.py:201` |
| `quality.robust_z` | 复合规则的稳健 z 阈值，也用于自适应阈值 | z | 5.0 | 稳健 z 阈值（高级） | 2–12（0.5） | `quality.py:158`、`quality.py:200-201` |
| `quality.adaptive` | 是否启用随记录自适应的幅度阈值 | 布尔 | false | — | — | `quality.py:152`（原始检测器强制关，`channel_quality.py:18-19`） |
| `quality.baseline_seconds` | 自适应生效前需要积累的干净历史 | s | 60 | — | — | `quality.py:152` |
| `quality.history_seconds` | 自适应历史长度上限 | s | 300 | — | — | `quality.py:87` |
| `quality.pre_highpass_hz` | 诊断检测副本的高通截止 | Hz | 0.5 | — | — | `runner.py:47` → `quality.py:75-77` |
| `quality.pre_notch` | 诊断检测副本是否陷波 | 布尔 | true | — | — | `quality.py:73`（原始与残余检测器强制为 false：`channel_quality.py:18`、`runner.py:52`） |
| `quality.pre_notch_q` | 检测副本陷波的 Q 值 | — | 30 | — | — | `quality.py:74` |
| `quality.raw_abs_max_uv` | 原始极端幅值（疑似） | µV | 3000（P21 前 5000，超过 ADC 范围） | — | — | `quality.py:195`（只在诊断检测器中生效） |
| `quality.raw_step_max_uv` | 原始极端突跳（疑似） | µV | 1000 | — | — | `quality.py:196`（同上） |
| `quality.suggest_bad_fraction` | 旧软件中“优先检查”的标记比例 | 比例 | 0.2 | — | — | `eegstudio/src` 未读取；旧软件 `prep/src/eegprep/assess.py:128` |
| `processing.residual_enabled` | 是否做 S7 残余复检 | 布尔 | false | ⑦ 残余复检开关 | — | `runner.py:310` |
| `processing.residual_apply` | S7 是否把判为无效的通道置零/插值 | 布尔 | false | 把判为无效的通道置零/插值 | — | `ResidualStage.apply`；不影响 ASR 校准的键 |
| `processing.warmup_seconds` | S7 不评估的开头时长（取它与滤波稳定时间中的较大者） | s | 30 | 预热时长（高级） | 5–120（5） | `runner.py:398`、`runner.py:423` |
| `processing.physical_min_uv`、`processing.physical_max_uv` | 旧软件写 EDF 用的物理量程 | µV | −5000 / 5000 | 物理下限 / 物理上限（高级） | −20000–0 / 0–20000（100） | `eegstudio/src` 未读取（全文检索确认） |

使用时要注意：

- 残余检测器在**输出采样率**下用同一组 `window_seconds`、`step_seconds`，两个采样率下都必须是整样本（`quality.py:67-68`）。例如输出 250 Hz 时步长 0.25 s 等于 62.5 个样本，引擎会报 “QC durations must use whole samples”。参数校验 `validate` 在输入和输出两个采样率下都检查这一条，不是整样本时报错（输入采样率记在 ① 卡，输出采样率记在 ⑦ 卡，`cards.py:298-302`，P19 补上），所以这样的参数表不能保存或运行。
- 质量检测的缓存键覆盖整个 `[quality]` 节，再加上通道、样本数和采样率（`session.py:372-377`）。所以哪怕只改一个只影响第二轮的参数（例如 `line_ratio_max`），第一轮也会重跑（`session.py:407-411`）。

### 3.6 关键代码摘录

#### 3.6.1 检测器的构造：网格、检测滤波、稳定时间

`src/eegstudio/pipeline/engine/quality.py:61-87`

```
    def __init__(self, fs, names, config, limits=None, highpass_hz=0.):
        self.fs, self.names, self.c = fs, list(names), config
        self.window = round(fs * config['window_seconds'])
        self.step = round(fs * config['step_seconds'])
        if self.window < 2 or self.step < 1 or self.window % self.step:
            raise ValueError('QC window must be an integer multiple of update step')
        if any(abs(fs * config[k] - round(fs * config[k])) > 1e-8 for k in ('window_seconds','step_seconds')):
            raise ValueError('QC durations must use whole samples')
        self.position = 0
        self.buffer = np.empty((len(names),0))
        self.filtered = np.empty((len(names),0))
        self.limits = limits
        self.notches = line_frequencies(fs,config) if config.get('pre_notch',False) else []
        self.sos = np.array([signal.tf2sos(*signal.iirnotch(hz,config.get('pre_notch_q',30),fs=fs))[0] for hz in self.notches])
        if highpass_hz:
            hp=signal.butter(2,highpass_hz,'highpass',fs=fs,output='sos')
            self.sos=np.vstack([hp,self.sos]) if len(self.sos) else hp
        self.zi = np.zeros((len(self.sos),len(names),2))
        # Bound startup/nonfinite transients by pole decay, then observe a full window.
        radius = max((max(abs(np.roots(s[3:]))) for s in self.sos),default=0.)
        self.settling_samples = int(np.ceil(np.log(1e-4)/np.log(radius))) if radius else 0
        self.valid_after = np.full(len(names),self.window+self.settling_samples,dtype=int)
        self.bad = np.ones(len(names),dtype=bool)
        self.clean = np.zeros(len(names),dtype=int)
        self.previous = None
        self.flat_tail = np.zeros(len(names),dtype=int)
        self.history = deque(maxlen=max(1,round(config['history_seconds']/config['step_seconds'])))
```

#### 3.6.2 窗口指标：Welch 工频比与五条单通道规则

`src/eegstudio/pipeline/engine/quality.py:34-49`

```
    f, psd = signal.welch(x, fs, nperseg=min(x.shape[1], max(8, round(fs * 2))), axis=1)
    band = (f >= 1) & (f <= min(c.get('line_max_hz',100), fs / 2))
    centers=line_frequencies(fs,c)
    line = np.zeros_like(f,dtype=bool)
    for hz in centers:line |= np.abs(f-hz) <= c['line_halfwidth_hz']
    line &= band # Numerator must be a subset of denominator, including edge bands.
    power = psd[:, band].sum(axis=1)
    ratio = np.divide(psd[:, line].sum(axis=1), power, out=np.zeros(len(x)), where=power>0)
    rows = []
    for i in range(len(x)):
        flags = []
        for condition, reason in [(sd[i]<c["std_min_uv"], "low_std"), (amp[i]>c["abs_max_uv"], "high_amplitude"),
                                  (step[i]>c["step_max_uv"], "step"), (longest[i]>=c["flat_seconds"], "flat"),
                                  (ratio[i]>c["line_ratio_max"], "line_noise")]:
            if condition:
                flags.append(reason)
```

#### 3.6.3 跨通道统计：稳健 z、高频比、相关分位数、自适应阈值

`src/eegstudio/pipeline/engine/quality.py:119-158`

```
    def _decide(self):
        c=self.c; x=self.buffer
        finite=np.isfinite(x).all(axis=1)
        safe=np.where(np.isfinite(self.filtered),self.filtered,0.)
        rows,_,_=metrics(safe,self.fs,c)
        sd=np.array([r['std_uv'] for r in rows])
        logsd=np.log(np.maximum(sd,.01))
        hf=np.std(np.diff(safe,axis=1),axis=1)/np.maximum(sd,.01)
        def robust_z(v):
            center=np.median(v); scale=max(1.4826*np.median(abs(v-center)),.1)
            return (v-center)/scale
        z=robust_z(logsd); hz=robust_z(hf)
        # The amplitude and jump rules look at a COPY in which the common signal is taken away from every channel by that channel's own gain (least squares on the
        # window): a swing that all channels carry (the reference) is no fault of any one channel, what is left large is. The signal of the pipeline is not touched
        # (the reference of the pipeline is made later, from the signal itself). A channel that carries the swing the other way round (gain -1: it is recorded against
        # another reference) is not "large" either after this, only the plain average reference would make it so.
        amp_rows=None
        if c.get('common_removal',False) and len(x)>=4 and finite.sum()>=4:
            common=np.median(safe[finite],axis=0);cc=common-common.mean();den=float(cc@cc)
            if den>1e-6:
                sc=safe-safe.mean(axis=1,keepdims=True);beta=sc@cc/den
                amp_rows,_,_=metrics(sc-beta[:,None]*cc[None],self.fs,c)
                if common.max()-common.min()>=c.get('common_mode_ptp_uv',2000.)/4:  # a swing that can be measured against
                    for i in np.flatnonzero(finite):
                        self.gains[i].append(float(beta[i]))
                        if self.names[i] not in self.anti_since and len(self.gains[i])>=5 and np.median(self.gains[i])<-0.5:
                            self.anti_since[self.names[i]]=self.position/self.fs
        corr=np.zeros(len(x))
        if len(x)>=4:
            centered=safe-safe.mean(axis=1,keepdims=True)
            norm=np.linalg.norm(centered,axis=1)
            cm=np.abs(centered@centered.T)/np.maximum(norm[:,None]*norm[None,:],1e-12)
            np.fill_diagonal(cm,0);corr=np.quantile(cm,.9,axis=1)
        baseline_ready=c['adaptive'] and len(self.history)*c['step_seconds']>=c['baseline_seconds']
        threshold=np.full(len(x),np.inf)
        if baseline_ready:
            history=np.asarray(self.history)
            med=np.median(history,axis=0);scale=np.maximum(1.4826*np.median(abs(history-med),axis=0),.1)
            # Bounded adaptation affects only the composite soft rule, never hard limits.
            threshold=med+np.maximum(np.log(4),np.minimum(c['robust_z']*scale,np.log(10)))
```

#### 3.6.4 逐通道追加原因、复合规则与恢复迟滞

`src/eegstudio/pipeline/engine/quality.py:172-221`

```
        for i,r in enumerate(rows):
            reasons=[v for v in r['reasons'].split(';') if v]
            if amp_rows is not None:  # (high amplitude / jump: judged on the copy without the common signal)
                reasons=[v for v in reasons if v not in ('high_amplitude','step')]+[v for v in amp_rows[i]['reasons'].split(';') if v in ('high_amplitude','step')]
                r['abs_max_uv']=amp_rows[i]['abs_max_uv'];r['step_max_uv']=amp_rows[i]['step_max_uv']
            if c.get('hard_only',False):reasons=[v for v in reasons if v in ('flat','low_std')]
            if c.get('hard_strict',False):reasons=[v for v in reasons if v=='flat']
            if not finite[i]:reasons.append('nonfinite')
            raw=np.where(np.isfinite(x[i]),x[i],0.)
            raw_std=float(raw.std())
            # A notch must not hide disconnection/flatness or ADC rail hits.
            if not c.get('hard_strict',False) and raw_std<c['std_min_uv'] and 'low_std' not in reasons:reasons.append('low_std')
            sat_lead=None
            if self.limits is not None:
                lo,hi,tolerance=self.limits[i]
                rails=(raw<=lo+tolerance)|(raw>=hi-tolerance)
                if rails.any():sat_lead=(len(raw)-int(np.flatnonzero(rails)[0]))/self.fs  # from the first sample at the clip level
                if (rails.mean()>=c.get('saturation_fraction',.01) if c.get('hard_strict',False) else rails.any()):reasons.append('saturation')
            if cm and finite[i]:reasons.append('common_mode')
            if len(self.sos) and self.position<self.valid_after[i]:reasons.append('notch_warmup')
            r['raw_std_uv']=raw_std
            r['raw_abs_max_uv']=float(np.max(abs(raw)))
            if c.get('raw_extreme_guard',False):
                if r['raw_abs_max_uv']>c.get('raw_abs_max_uv',5*c['abs_max_uv']):reasons.append('raw_extreme_amplitude')
                if np.max(abs(np.diff(raw)),initial=0)>c.get('raw_step_max_uv',5*c['step_max_uv']):reasons.append('raw_extreme_step')
            r['flat_seconds']=max(r['flat_seconds'],self.flat_tail[i]/self.fs)
            if r['flat_seconds']>=c['flat_seconds'] and 'flat' not in reasons:reasons.append('flat')
            if len(x)>=4 and not c.get('hard_only',False):
                atypical=(z[i]>c['robust_z'] or logsd[i]>threshold[i])
                if (atypical and (hz[i]>c['robust_z'] or corr[i]<c['correlation_min'])) or (hz[i]>c['robust_z'] and corr[i]<c['correlation_min']):
                    reasons.append('composite_outlier')
            # Where the evidence lies: the window that was looked at, or, for a flat stretch that is still going on, back to its first flat sample.
            # The row itself (start = the decision) is what gates the processing; ``lead`` only lets an annotation reach back (masks.py).
            lead=0.
            evidence=[v for v in reasons if v not in ('quality_warmup','notch_warmup')]
            if evidence:
                window_s=self.window/self.fs
                leads=[]
                for v in evidence:  # a rule that knows where its evidence began says so; the others point at the whole window that was looked at
                    if v=='flat' and self.flat_tail[i]/self.fs>=c['flat_seconds']:leads.append(max(window_s,self.flat_tail[i]/self.fs))
                    elif v=='saturation' and sat_lead is not None:leads.append(sat_lead)
                    elif v=='common_mode':leads.append(cm_lead)
                    else:leads.append(window_s)
                lead=max(leads)
            r['lead']=round(lead,3)
            # the common-mode flag is a note, not a fault of the channel: it does not start the hold-down that follows a fault
            if [v for v in reasons if v!='common_mode']:self.bad[i]=True;self.clean[i]=0
            else:
                self.clean[i]+=1
                if (self.position==self.window and not len(self.sos)) or self.clean[i]>=c['recovery_updates']:self.bad[i]=False
```

#### 3.6.5 严重度契约与原始硬故障检测器

`src/eegstudio/pipeline/engine/channel_quality.py:12-72`

```
HARD = {'flat', 'saturation', 'nonfinite'}
RESIDUAL = HARD | {'low_std', 'line_noise', 'composite_outlier'}
UNKNOWN = {'quality_warmup', 'notch_warmup', 'filter_warmup', 'filter_recovery'}


def raw_detector(fs, names, config, limits=None):
    return CausalQuality(fs, names, dict(config['quality'], pre_notch=False,
        adaptive=False, hard_only=True, hard_strict=True, raw_extreme_guard=False,
        common_mode=bool(config['quality'].get('common_mode_enabled', False))), limits)


def estimate_clip_limits(read, samples, fs, limits, chunk_seconds=60.0, tolerance_counts=3, progress=None, manual_level=0):
    """The level at which the signal really clips, from the data. The ADC's digital range (+-32768 counts) is not where this hardware stops: the converted records
    clip at +-32255 counts (+-3150 uV at 97.7 nV/count), the same in all 23 records of the test project, so a rail test at the digital range sees almost nothing.

    One pass over the record: the most frequent |count| among the large ones (>= 30000) is the clip level when it is seen at least 50 times and below the digital
    range. Returns (limits with (-level, +level, tolerance) in uV per channel, info); the limits are returned unchanged (info says why) when there is no evidence."""
    if limits is None:
        return limits, None
    gain = np.array([l[2] for l in limits], float)  # (the limits' tolerance is one count: its size is the gain in uV per count)
    if manual_level and manual_level > 0:  # the person's own level: no pass over the record, it is what they said
        level = int(manual_level)
        new = [(-level * g, level * g, tolerance_counts * g) for g in gain]
        return new, dict(source="manual", level_counts=level, level_uv=float(level * np.median(gain)), samples_at_level=None, tolerance_counts=tolerance_counts)
    hist = np.zeros(34000, np.int64)
    step = max(1, round(fs * chunk_seconds))
    for a in range(0, samples, step):
        x = read(a, min(samples, a + step))
        counts = np.rint(np.abs(x) / gain[:, None]).astype(np.int64)
        big = counts[counts >= 30000]
        hist += np.bincount(np.minimum(big, 33999), minlength=34000)
        if progress:
            progress(min(1.0, (a + step) / samples))
    level = int(np.argmax(hist))
    seen = int(hist[level])
    if seen < 50:
        return limits, dict(source="digital", reason="no sample is repeated near the top of the range", level_counts=None, samples_at_level=seen)
    if level >= 32766:
        return limits, dict(source="digital", reason="the signal reaches the digital rails", level_counts=level, samples_at_level=seen)
    new = [(-level * g, level * g, tolerance_counts * g) for g in gain]
    return new, dict(source="data", level_counts=level, level_uv=float(level * np.median(gain)), samples_at_level=seen, tolerance_counts=tolerance_counts)


def classify_rows(rows, hard=False, states=None):
    """Keep warning evidence; single amplitude/step excursions do not invalidate."""
    if states is None:states={}
    for row in rows:
        reasons=set(filter(None,row.get('detected_reasons',row['reasons']).split(';')))
        current=set(filter(None,row['reasons'].split(';')))
        invalid=reasons & (HARD if hard else RESIDUAL)
        unknown=current & UNKNOWN
        if row.get('quality_unassessed'):severity='unknown';invalid=set()
        elif invalid: severity='invalid'
        elif unknown: severity='unknown'
        elif reasons: severity='suspect'
        elif 'recovery_hold' in current: severity=states.get(row['channel'],'unknown')
        else: severity='good'
        states[row['channel']]=severity
        row['severity']=severity
        row['invalid_reasons']=';'.join(sorted(invalid)) if invalid else ('recovery_hold' if severity=='invalid' else '')
    return rows
```

#### 3.6.6 第一轮：两个检测器、一遍读数

`src/eegstudio/pipeline/runner.py:68-119`

```
def fit_qc(read, samples: int, fs: float, names: list[str], config: dict, limits=None, chunk_seconds: float = 60.0, progress=None) -> QcFit:
    """First quality round over the whole record, streamed in chunks (the decisions do not depend on the chunk size).
    ``read(a, b)`` returns a (channels, n) float array in uV. With ``limits`` (the ADC's range per channel) the level at which the signal really clips is first
    estimated from the record (one extra pass, ``quality.clip_estimate``)."""
    clip = None
    manual = int(config["quality"].get("clip_level_counts", 0) or 0)  # a level the person set wins over the estimate
    if limits is not None and (manual > 0 or config["quality"].get("clip_estimate", True)):
        limits, clip = estimate_clip_limits(read, samples, fs, limits, chunk_seconds, int(config["quality"].get("clip_tolerance_counts", 3)),
                                            progress=(lambda f: progress(0.15 * f)) if progress and not manual else None, manual_level=manual)
    base = 0.15 if clip is not None and progress and clip.get("source") != "manual" else 0.0
    q = config["quality"]
    per_sample = limits is not None and bool(q.get("clip_per_sample", True))  # clipping is judged sample by sample (ClipTracker), not by the 2 s window of the detector
    # one switch for the whole-head events: the swing of the common signal and the clipping of many channels at once are "episodes" (flagged, the signal is kept);
    # switched off, clipping is zeroed per plateau (or only flagged: ``clip_policy`` flag), as before
    policy = "episode" if q.get("common_mode_enabled", True) else ("flag" if q.get("clip_policy", "zero") == "flag" else "zero")
    clips = (ClipTracker(fs, names, limits, q.get("clip_hold_seconds", 0.1), q.get("clip_min_samples", 2),
                         q.get("clip_episode_fraction", 0.5) if policy == "episode" else None, q.get("clip_episode_hold_seconds", 1.0)) if per_sample else None)
    raw = raw_detector(fs, names, config, None if per_sample else limits)
    diag = diagnostic_detector(fs, names, config, limits)  # (the calibration still keeps away from every window that touches the clip level)
    raw_rows = initial_rows(names, config["quality"]["window_seconds"])
    diag_rows = initial_rows(names, config["quality"]["window_seconds"])
    step = max(1, round(fs * chunk_seconds))
    for a in range(0, samples, step):
        x = read(a, min(samples, a + step))
        raw_rows.extend(raw.feed(x))
        diag_rows.extend(diag.feed(x))
        if clips is not None:
            clips.feed(x)
        if progress:
            progress(base + (1.0 - base) * min(1.0, (a + step) / samples))
    classify_rows(raw_rows, hard=True)
    classify_rows(diag_rows)
    masks, flags = intervals(raw_rows), common_mode_flags(raw_rows)
    # what is large in a channel once the common signal is taken away: suspect (the signal is kept), shown with the other marks
    flags += [dict(i, status="suspect") for i in intervals(diag_rows, ("suspect",)) if "high_amplitude" in i["reason"]]
    if clips is not None:
        found = clips.finish()
        if policy == "flag":  # keep the signal, only say where it clips
            flags += [dict(i, status="suspect") for i in found]
        elif policy == "episode":
            # what the whole-head episodes leave of the plateaus is mostly short: pieces of the peaks of a swing that did not reach the level in half of the channels at the
            # same sample. Only a channel that stays at the limit for ``clip_channel_min_seconds`` is a mask (stuck_channels); the blips keep the signal and are flagged.
            m_, f_ = stuck_channels(found, float(q.get("clip_channel_min_seconds", 0.5)), float(q.get("clip_episode_hold_seconds", 1.0)))
            masks += m_
            flags += f_
        else:  # zero: every plateau
            masks += found
        # the whole-head episodes: one note for every channel (suspect: the signal is kept); ``blind`` says whether the model is blinded by it (detectors/base.py)
        flags += [dict(channel=n, start=a, end=b, reason="clip_episode", status="suspect", lead=0.0, blind=bool(q.get("clip_episode_blind", True)))
                  for a, b in clips.episodes for n in names]
        masks.sort(key=lambda r: (r["start"], r["channel"]))
    # a channel that carries the common signal the other way round (gain about -1: recorded against another reference, or the reference itself): the average
```

#### 3.6.7 第二轮：保护、分类、按判定边界往后填充

`src/eegstudio/pipeline/engine/channel_quality.py:199-228`

```
    def apply(self,y,rows):
        from bisect import bisect_right
        for row in rows:
            a=row.get('observation_start',row['start']);b=row.get('observation_end',row['start'])
            ranges=self.assessment_ranges[row['channel']]
            i=bisect_right(self.assessment_ends[row['channel']],a)
            if a<self.warmup_seconds or (i<len(ranges) and ranges[i][0]<b):
                row['quality_unassessed']=True;row['reasons']='filter_warmup' if a<self.warmup_seconds else 'filter_recovery'
        classify_rows(rows,states=self.states)
        events={}
        for row in rows:
            events.setdefault(round(row['start']*self.fs),[]).append(row)
        end=self.position+y.shape[1];origin=self.position;out=y.copy()
        protection=[t for t in self.protection_events if self.position<=t<=end]
        for boundary in sorted(set([self.position,end]+list(events)+protection)):
            if boundary<self.position or boundary>end:continue
            if boundary>self.position:
                a=self.position-origin;b=boundary-origin
                if self.bad.any():
                    excluded=self.bad|self.untrusted|(self.protected>0)
                    weights=spatial_weights(self.names,excluded,self.repair) if self.repair['interpolate'] else None
                    if weights is None:out[self.bad,a:b]=0;method='output_masked_placeholder'
                    else:out[self.bad,a:b]=(weights@out[:,a:b])[self.bad];method='output_spatial_idw'
                    add_interval(self.actions,self.position/self.fs,boundary/self.fs,method,
                        [self.names[i] for i in np.flatnonzero(self.bad)])
                self.position=boundary
            for row in events.get(boundary,[]):
                i=self.names.index(row['channel']);self.bad[i]=row['severity']=='invalid';self.untrusted[i]=row['severity']!='good'
            for i,change in self.protection_events.pop(boundary,[]):self.protected[i]+=change
        return out
```

#### 3.6.8 人工决定：撤掉与添加

`src/eegstudio/viewer_core/quality_view.py:234-252`

```
def apply_overrides(masks: list[dict], overrides: list[QcOverride]) -> list[dict]:
    """Masks after the person's decisions, applied in order. A dismissal removes exactly its time range from that channel's hard masks
    (a mask partly covered is split); an addition becomes an 'invalid' mask with reason 'manual'. Touching masks of one channel and
    status are merged."""
    per: dict[str, list[tuple[float, float, dict]]] = {}
    for m in masks:
        per.setdefault(m["channel"], []).append((m["start"], m["end"], m))
    for o in overrides:
        rows = per.setdefault(o.channel, [])
        if o.action == "dismiss":
            def dismissible(r):  # only hard masks can be dismissed, and only of the requested status when one is given
                st = r[2].get("status", "invalid")
                return st in HARD and (not o.status or st == o.status)

            keep = [r for r in rows if not dismissible(r)]
            hard = [r for r in rows if dismissible(r)]
            per[o.channel] = keep + _subtract(hard, o.start, o.end)
        else:
            rows.append((o.start, o.end, dict(channel=o.channel, reason="manual", status="invalid")))
```

### 3.7 人的决定：撤掉、添加、调整

#### 3.7.1 决定的数据结构

`QcOverride`（`quality_view.py:193-213`）有这些字段：`action`（`dismiss`＝“不是坏段”，`add`＝“标为坏段”）、`channel`、`start`、`end`、`by`（操作者姓名，必填）、`note`、`at`（UTC 时间，自动填写）、`target`（被撤掉的掩码 ID，仅作记录）、`status`（只撤掉这一状态的掩码，空字符串表示所有硬状态）。构造时检查 `action` 合法、`start < end` 且都是有限值、操作者姓名非空。决定按做出的顺序保存在记录工作目录的 `qc_overrides.json` 里（`session.py:179-196`）。如果这里没有，就去读旧结果目录里的同名文件（`session.py:186-188`）。

界面上的几种操作都由这两种原子决定组成（`src/eegstudio/ui/viewer_backend.py`）：

- “不是坏段”（单条）：一条 `dismiss`，`status` 取被点那条掩码的状态（`viewer_backend.py:1290-1301`）。界面设定状态，是为了撤一条 `invalid` 时不会顺带删掉 `unknown` 的处理状态（`quality_view.py:203`）。
- “不是坏段”（坏道清单的一整段）：这段里每条成员掩码各记一条 `dismiss`，可以逐条撤销（`viewer_backend.py:1303-1319`）。
- “标为坏段”：框选或标起止定出时间段，对选中的一个、几个或全部（`"*"`）通道各记一条 `add`（`viewer_backend.py:1321-1337`；`docs/p16_findings.md` §3）。
- “调整坏段”：对原段的每条成员记 `dismiss`（旧范围），再对同样的通道在新范围上记 `add`（`viewer_backend.py:602-625`）。
- 撤销：删掉列表中的第 i 条决定，再从原始掩码重新计算（`viewer_backend.py:1284-1288`、`viewer_backend.py:1264-1271`）。

#### 3.7.2 `apply_overrides` 的语义（`quality_view.py:234-270`）

- 按通道分组，**按决定的先后顺序**依次应用。后一条可以抵消前一条：先撤后加等于重新标坏；手工加的段状态是 `invalid`，所以后面也能被撤掉。
- `dismiss` 只作用于这个通道上状态属于 `HARD = ("invalid", "unknown")`（`quality_view.py:19`）的掩码；指定了 `status` 时只作用于这一状态。被覆盖的时间范围从这些掩码里精确扣掉，部分重叠的掩码会被切开（`_subtract`，`quality_view.py:216-231`）。`suspect` 和 `reconstructed` 不能撤。
- `add` 追加一条 `{reason: "manual", status: "invalid"}` 的掩码。
- 最后按“通道 + 状态”把重叠或首尾相接的区间合并，原因取并集，按 `(start, channel)` 排序（`quality_view.py:253-270`）。查看器载入时先用空决定列表调一次，把逐秒的小段并成连续段（`viewer_backend.py:166`）。

#### 3.7.3 决定怎样进入流水线（从 S2 起生效）

- `PrepSession.effective_qc`（`session.py:202-208`）把同一组决定**分别**应用到存储的 `QcFit.masks` 和 `QcFit.calibration` 上。这里的 QcFit 是第一轮结果，以 `qc_key` 为键缓存在 `work/qc.json`（`session.py:407-414`）。逐步预览（`session.py:340`）、ASR 校准（`session.py:472`）和最终运行（`session.py:242`）用的都是它。所以被手工标坏的段会在 S2 置零或插值，ASR 不从中学习，滤波器在边界重置；被撤掉的段不再置零（`docs/p12_findings.md` §3 的实测：给 F3 标了 880–920 s，最终结果里该段 F3 全为 0，其他通道不变）。
- 一点不对称：`calibration` 里的 `suspect` 段撤不掉，所以撤掉一段之后，这段数据仍可能不被当作插值供体或 ASR 校准数据。这是按代码推出的行为，没有在真实数据上单独验证。
- 人工决定不改变第一轮检测本身。`qc_key` 不含决定，所以不会重跑检测；但 `overrides_sig`（`session.py:198-200`，决定列表的 SHA-1）进入阶段签名和 ASR 键（`session.py:295`、`session.py:384`）。决定一改，旧结果就变成“已过期”（`session.py:165-176`；结果目录里保存了 `overrides_sig.txt`，`session.py:255`）。
- `run_record` 把收到的 `qc.masks`（即已应用决定的掩码）写进 `fitted.json`（`runner.py:425`），也写进最终 `quality.json` 的第一轮部分（`runner.py:425`）。
- S7 残余段不受“不是坏段”影响：它们不进入预处理的输入，撤掉也不会改变结果（`docs/p16_findings.md` §2 与“没做 / 后续”）。

#### 3.7.4 查看器里的坏道清单：`bad_groups` 并集

`bad_groups`（`quality_view.py:139-158`）把**所有通道**的 `invalid` 掩码合成一张按时间排序的列表：起点不晚于当前段终点加 `gap`（默认 1 s）的掩码并进同一段，不区分通道。每段带 `start`、`end`、`duration`、`channels`（排好序的通道集合）、`reasons`（原因并集）、`members`（成员掩码，用于整段撤掉）、`id`（第一个成员的 `mask_id` 加成员数）。界面用它做“坏道”页签的清单（`viewer_backend.py:669-696`），只取 `invalid`：预热和恢复属于处理状态，不需要人来决定（`viewer_backend.py:719`）。`docs/p16_findings.md` §1 在 23 个记录的测试项目上统计过：每通道每段 5019 行，合并后 331 段，最宽的一段跨 19 个通道。标签色带的“坏道”泳道用的是 `union_spans`，按状态分别以 `gap=0` 求并集（`quality_view.py:175-181`）。

### 3.8 由掩码算出的人工检查项

`compute_items`（`src/eegstudio/pipeline/checks.py:120-257`）为这两步生成检查项。时长统计只算 `invalid` 和 `unknown`（`checks.py:41-46`），用的是 `fitted.masks`，即已应用人工决定的第一轮掩码。开头的 `quality_warmup` 也计入在内。

- `qc.share`：各通道被掩码的时长占记录时长的比例。最高一个通道超过 20 %，或者至少 3 个通道超过 10 % 时，标为需要人看（review）；详情列出排名前 4 的通道（`checks.py:126-130`）。
- `qc.together`：按整秒统计同时有至少 `max(3, n//4)` 个通道被掩码的秒数占比，超过 5 % 时 review。说明文字指出这通常是公共参考或运动伪迹，而不是单个坏电极（`checks.py:131-137`）。
- `qc.list`：“坏道清单已人工浏览”，值是无效段数，总是 review，要求在检查页逐段浏览后确认（`checks.py:171-172`）。
- `residual.counts`：最终掩码段数和提示处数，属于 info（`checks.py:247-256`）。其中“由残余复检新增”的段数，是与同一通道的任何第一轮掩码都不重叠的最终掩码（`checks.py:250-253`）。原因词不说明是哪一轮发现的，所以按时间重叠来判断。P19 之前这里靠原因字符串里有没有 `residual` 识别，而现有原因词都不含这个子串，计数总是 0（`tests/test_cards_checks.py` 的 `test_residual_count_is_the_final_masks_that_overlap_no_first_round_mask` 覆盖了新规则）。

确认结果连同操作者姓名和结果 ID 存进 `checks.json`。参数或掩码一变，结果 ID 就变（`result_id` 对配置、masks 和 ASR 状态做哈希，`checks.py:35-38`），旧的确认随之失效（`checks.py:261-279`）。

### 3.9 与 PREP / EEGLAB 的对照和已知局限

`prep/PLAN_REFACTOR.md` §2.2 的对照表在坏道检测这一行写道：PREP 用稳健参考“估参考 → 检测 → 重估”迭代；EEGLAB 用 clean_rawdata 准则；本引擎是“因果滑窗规则，**未考虑参考的影响**”。坏道处理上，本引擎先置零或插值，参考只用合格导联。另外几点差异和局限：

- 全部判定都是因果的：每步只用过去 2 s，而 PREP 原版和 clean_rawdata 的通道准则基于整段记录统计（`PLAN_REFACTOR.md` §2.3 称 PREP 原版属于“回顾性”）。代价是有检测延迟，并且需要恢复迟滞。
- 插值用近似 10-20 平面坐标的反距离加权，最多 `interpolation_max_bad` 个坏道（`repair.py:19-35`），不是 PREP 的球面样条。
- 旧手册明确说过：本项目借鉴了 PREP 的稳健指标和自动质量汇总思路，但没有运行完整 PREP、RANSAC、PREP 的参考估计或球面插值，复合前向规则和所有阈值都需要单独评价（`prep/src/eegprep/manual/references.md:25`）。默认的 2 s 观察、1 s 更新、3 次恢复、0.05 µV 平直容差、1000 µV 幅值上限、200 µV 突跳上限等都是工程初值（`references.md:39`），不是从文献取来的。
- `docs/p0_findings.md` §17 的预研：在 4 个 1 小时片段里没有发现坏公共参考的迹象，稳健参考因此默认关闭。但这个样本很小，坏道“真值”也没有。
- 第一轮之后可以开 ASR（第 4 章）。ASR 的校准排除依据正是本章的 `calibration`。

#### 3.3.5 灰色（`filter_recovery`）和粉色的关系（2026-11-23 的统计）

`unknown` 里的 `filter_recovery` 不是检测器检出的，而是处理的后果：`Pipeline.process` 在 `MaskTracker` 报告某通道进入或离开隔离（`b.changed`）时重置该通道的滤波器，并把 `[b.start, b.start + 稳定时间]`（本批记录 4.18 s）记成 `filter_recovery`（`report["filter_resets"]`，`final_quality` 转成 `unknown` 掩码）。进入和离开各一次，加上恢复保持，所以灰色从粉色起点附近开始、盖住粉色、在粉色结束后再延续一段。统计（J5，保留参考，1107 段粉色）：1000 段有这样的尾巴（中位 7.0 s，10%–90% 分位 7.0–17.0 s），3 段灰色只在粉色下面；104 段没有灰色，其中 77 段是第二轮的 `composite_outlier`（S7 默认不改信号，不触发重置）、27 段在记录开头 40 s 内（被 `filter_warmup` 的灰色盖住）。S0/S1 窗格显示第一轮的 `masks_raw`，没有 `filter_resets`，所以那里没有灰色尾巴。

### 3.11 P21（2026-11-23）：限幅值、共模标记、掩码的两个起点

调研和实测见 `docs/p21_qc_findings.md`（23 条真实记录、pyprep 源码、EEGLAB / MNE / autoreject / FASTER 的对照）。三个问题和对应的改动：

**1. 饱和规则曾经几乎不起作用。** 这批记录实际在 **±32255 个计数（±3150 µV）** 处限幅（23 条记录一致，0.2%–4.0% 的样本贴在上面，中位 1.5%），而 `adc_limits` 按数字满量程 ±32768 判，碰不到。现在 `estimate_clip_limits`（`channel_quality.py`）在第一轮前多读一遍记录，取 |计数| ≥ 30000 里最常见的值，出现 ≥ 50 次且低于数字满量程就当作限幅值；限值改成 `(−L·g, +L·g, 3·g)`（容差 3 个计数，`quality.clip_tolerance_counts`）；没有证据（没有重复的大值）或信号确实到了数字轨（≥ 32766）就沿用数字满量程。估到的值写进报告 `report.quality_clip` 和检查项 `qc.clip`。**手动设置**：`quality.clip_level_counts > 0` 时就用这个值（优先于估计，不读记录，`clip_estimate` 关着也算；报告里 `source = manual`，检查项写“手动设置”）；0 = 自动。1 个计数 = 增益 µV（本批记录 0.0977 µV，所以 32255 计数 = 3150 µV）。次序：手动 > 自动估计 > 数字满量程。`quality.clip_estimate = false` 且不手动设置，回到旧行为。`raw_abs_max_uv` 从 5000 改成 3000（5000 比 ADC 能显示的 ±3200 µV 还大，从未触发；它只影响诊断检测器的“可疑”，即 ASR 校准和插值供体的排除）。

**注意后果**（3.12 之后限幅改按样本判定，下面的数字是当时窗口规则的，现在小得多）：规则生效后，限幅的时间会被当作硬故障掩码，S2 置零（默认不插值）。测试项目最严重的一条（J4，12.4% 的时间有共模摆幅）最终信号里精确为 0 的样本从 1.1% 升到 12.0%（单通道最高 14.2%），J5、J6 从 0.27%、0.19% 到 2.47%、1.90%。限幅是成片发生的，窗口内贴限幅样本的占比阈值（`saturation_fraction`，0.01）几乎不影响结果：占比 ≥ 1% 与 ≥ 25% 相比，覆盖的时间只从 16% 降到 9%。

**2. 共模大摆幅（所有通道一起动）没有任何规则看得见。**（2026-11-25 起这条规则改为看公共信号的峰峰值、默认开，和全头限幅合成一个“事件”开关，见 3.12 第 6 条。） 通道相对的判据（`composite_outlier`、PREP 的偏离/相关）在所有通道同动时失效，幅值/跳变上限又只产生“可疑”。新增跨通道的**窗口规则 `common_mode`**（EEGLAB `clean_windows` 同类，`quality.py` 的 `_decide`）：2 s 窗内峰峰值 > `common_mode_ptp_uv`（2000 µV）的通道占比 ≥ `common_mode_fraction`（0.5）、至少 4 个通道时，**所有通道**这一行的原因里加 `common_mode`。它**只在第一轮原始检测器里**开（`quality.common_mode_enabled`），严重度是“可疑”（`suspect`，不在 `HARD`/`RESIDUAL` 里）：不产生掩码、不置零，也**不触发好转后的保持**（它是提示，不是通道故障）；第一轮的可疑区间单独放在 `QcFit.flags`、`Fitted.flags`，最终的 `quality.json["flags"]` 里单独归并（不与第二轮的可疑标记合成一个区间）。阈值依据：实测 `p-p > 2000 µV` 且 ≥ 50% 通道，覆盖已知共模窗口的 100%，片段外多出的窗口基本是片段两头所有通道仍同时 > 2 mV 的“肩部”；通道比例在 25%–75% 之间几乎没差别（共模是全有或全无）；3000 µV 会漏掉肩部。**查看器里**共模片段画在坏道色带里（“疑似”颜色），“更多 ▾ → 显示可疑标记”打开后各通道行里也画。检查项 `qc.common`。

**3. 掩码的两个起点。** 因果检测器在看完一个窗口之后才做决定，区间从决定时刻起、只盖下一步，所以掩码比证据晚（平直片段实测晚 2.4–2.5 s）。现在每条掩码有两个起点（`pipeline/masks.py`）：`start`（决定时刻）**门控处理**（修复、ASR、滤波器重置只从这里起看到掩码，保持因果）；`lead` 是证据比 `start` 早多少秒。**标注**（查看器、最终的 `quality.json`、导出、S8 读原始信号时的 NaN、检查项的占比）用 `annotated()`：`start − lead`（不早于 0），`gate_start` 保留因果起点，之后 `lead = 0`（再调用一次不变）。证据从哪里起：平直 = 平直段的第一个样本（尾随的平直段按它已持续的长度）；饱和 = 窗口里第一个贴限幅的样本；共模 = 通道里第一个偏离中位数超过阈值 1/4 的样本；其余规则 = 整个被看的窗口。实测（J4、J5、J6）：平直掩码的标注起点从“晚 +2.5 s”变成 +0.00 s。

人的决定（“不是坏段”）按**看到的标注**切掩码：`apply_overrides` 切掉的是标注区间，剩下的片段只在标注还碰到它的地方保留门控，剩下的回溯缩短；合并时取较早的证据。

**第二轮**：保留，且已经改成**只读审计**（`residual_apply` 默认关：在最终信号上看还剩什么，写掩码和可疑标记，不改信号），PREP 也是插值后再检测一次只报告、不再修补。实测（92 h × 19 通道）它净新增的检测只有 `composite_outlier` 约 0.10% 的通道时间，其中仅 12% 落在共模片段里；这一轮原来的置零（残余处理）也改成了默认不做（`residual_apply`，见 3.3.4），最终信号 = S6 的值。

**旧结果**：第一轮的规则变了，所以 `QC_VERSION` 从 1 变成 2：写进 `fitted.json`，也进了 `qc_key`。旧结果显示为“已过期”，旧的 `qc.json` 不会被复用；需要重新运行。

### 3.12 逐样本限幅、限幅策略、S8 只认完整性掩码、判读页的掩码占比（2026-11-24）

**1. 限幅逐样本判定**（`ClipTracker`，`channel_quality.py`）。P21 之后的限幅规则仍是窗口规则：2 s 窗里贴着限幅值的样本 ≥1% 才判 `saturation`，区间从判定时刻起、只盖下一步，再加 3 步恢复保持。真实记录上这样做有两个后果（4 小时记录里取 30 分钟，`spikes/clip_sample_vs_window.py`）：J7（限幅样本占 0.12% 的通道时间）处理用的掩码只覆盖 24% 的限幅样本、JE（1.56%）覆盖 67%——限幅样本在判定之前就已经过去了；同时掩码占通道时间 0.81% / 5.96%，盖住大量没限幅的好信号。

现在第一轮对每个样本做判定：`|x|` 贴在限幅值的容差内（`clip_tolerance_counts`）算限幅；连续至少 `clip_min_samples`（2）个样本是一个“平台”（真实平台中位约 100 个样本，长度≥2 的占 99.9% 的限幅样本，只有单个样本碰到限幅值的是波形偶然到达）；平台自身加上它之后的 `clip_hold_seconds`（0.1 s）被掩码，相距更近的平台合并成一段。区间**从第一个限幅样本起**，不需要先看满一个窗口，所以不再有 `lead`；因果性也成立：一个样本是否限幅只取决于它自己，保持是之后的一小段。实现是流式的（`feed` 接任意大小的块，结果与分块无关，`finish` 收尾；跨块的平台在下一块里接上），产出和别的硬故障同一格式（`saturation`、`invalid`），直接并入 `QcFit.masks`，下游（`MaskTracker`、修复、滤波器重置、最终掩码、导出、S8）不用改。`raw_detector` 在逐样本模式下不再带限幅值（`limits=None`），诊断检测器（ASR 校准、插值供体）仍按窗口看限幅——凡碰到限幅值的窗口都不进校准，这是有意保守。

实测（同一批 30 分钟，`spikes/clip_policy_compare.py`；“旧规则”＝关掉 `clip_per_sample`）：

| | JE 旧规则 | JE 逐样本（保持 0.1 s） | J7 旧规则 | J7 逐样本 |
|---|---|---|---|---|
| 限幅掩码占通道时间 | 5.96% | 1.87% | 0.81% | 0.16% |
| 处理用掩码里的限幅样本 | 66.6% | 100% | 23.8% | 100% |
| 最终信号里精确为 0 的样本 | 9.35% | 2.07% | 1.59% | 0.27% |
| 灰色滤波恢复占通道时间 | 13.8% | 11.9% | 4.4% | 3.3% |
| 用时（含第一轮和整条处理链） | 6 s | 6 s | 6 s | 6 s |

灰色恢复几乎没少：每个区间让滤波器复位一次，复位后约 4 s 不稳定，区间很多（JE 30 分钟约 1000 个）。要少灰，只能把相近的平台合并得更狠（`clip_hold_seconds` 调大），代价是盖住更多好信号（保持 0.5 s：掩码 2.97%、灰 12.5%）。

**2. 限幅策略**（2026-11-25 起由总开关 `common_mode_enabled` 决定：开＝`episode`，关＝`clip_policy` 的 `zero` / `flag`；下面三条是三种策略本身）。事后在三条真实记录上量到：同一个 0.25 s 里 ≥10 个通道一起限幅的限幅样本占 94–96%，只有 6–8% 是单通道孤立限幅；共模窗口内限幅样本只占通道时间的 4.5–6.6%，其余是仍在 ±3 mV 的摆幅本身。逐样本置零因此是在一段不可信的摆幅上抠洞（脚本 `spikes/clip_policy_eval.py`，评估见 `docs/p22_clip_policy.md`：EventNet 灵敏度不受影响、DINO-EEG 置零后丢 1–2 个发作且误报更多）。

- `zero`：限幅区间进 `QcFit.masks`，和平直、非有限值一样被修复步骤置零/插值（逐样本规则本身的效果见上表）。
- `flag`：区间进 `QcFit.flags`（可疑，原因 `saturation`），信号一个样本都不改，滤波器不复位。
- `episode`（总开关开，默认）：`ClipTracker(episode_fraction=0.5, episode_hold_seconds=1.0)` 再跟踪“同一个样本上 ≥ 一半通道限幅”（至少 2 个通道，连续 ≥ `clip_min_samples` 个样本），相距 < `clip_episode_hold_seconds` 的合并成一个**全头事件**；`fit_qc` 给每个通道各写一条 `clip_episode` 可疑区间（`blind = clip_episode_blind`）进 `QcFit.flags`，信号不动（A）。通道自己的平台扣掉落在事件里的部分（`finish`），剩下的是单通道限幅，按 `zero` 的方式掩码置零/插值。真实记录各取 30 分钟：JE 约 1000 个逐通道区间变成 44 个事件加少量单通道区间，最终信号里精确为 0 的样本 9.35%（旧规则）→ 2.07%（逐样本置零）→ 0.36%，灰色恢复 13.8% → 11.9% → 4.9%。
- **单通道限幅只有“卡住”才掩码**（`stuck_channels`，`clip_channel_min_seconds` = 0.5 s）：扣掉事件后剩下的片段，同一通道相隔 < `clip_episode_hold_seconds` 的算一串；一串持续 ≥ 0.5 s 才是一条掩码（从串开始后 0.5 s 起门控，`lead` = 0.5 s 让标注回溯到串的起点），更短的是“可疑”标记、信号不动。原因：23 条真实记录（4 小时）扣掉事件后还剩 23062 个单通道限幅片段（中位 0.12 s，99% 短于 0.5 s，79% 离事件不到 1 s），每个都在坏道清单里占一行、让滤波器复位一次（灰色约 4 s）；按串看，离事件 1 s 以外的 4195 串里只有 288 串 ≥0.5 s，10 串 ≥2 s。现在 JM 的单通道限幅掩码 2417 → 193、J4 2245 → 103（每条 4 小时），坏道清单 99 / 69 行。
- `clip_per_sample` 关掉（旧窗口规则）时三种策略都不起作用。

事件在 `final_quality` 里单独合并（不和共模标记合并，因为它会让模型变盲），写进 `quality.json` 的 `flags`；查看器的“坏道”色带画它（可疑色，`viewmodel._common_mode_spans`）；检查页有一项“全头限幅事件”（个数、时长、占比）。已审核发作里平均 13.1% 的时间落在事件里，所以判读页的“掩码 N %”把事件算进“限幅标记”一项。人的“不是坏段”决定（`apply_overrides`）只作用于掩码，不撤销事件。

**3. S8 只被“信号坏掉”的掩码挡住**（`detectors/base.py` `integrity_masks`）。`BranchReader` 和 `ResultReader` 原来把所有无效/未知的掩码都置成 NaN，这包括：开头的滤波预热、进出置零后的 `filter_recovery`（灰）、第二轮的 `composite_outlier` / `line_noise` / `low_std`。它们是处理的后果或统计上的怀疑，并不说明原始信号读不出来。现在只有原因里含 `flat`、`saturation`、`nonfinite`、`manual`（你手工标坏的）的掩码，没写原因的掩码（保守：不知道为什么不信，就不读），以及 `blind` 不为假的 `clip_episode` 可疑区间（全头限幅事件，`worker.py` 和 `ResultReader` 把 `flags` 一起交给 `integrity_masks`）才让模型变盲；合并过的掩码（`flat;filter_recovery`）只要含其中一项就算。`BRANCH_VERSION` 1 → 2，旧的扫描缓存因此失效。

**4. 判读页的掩码占比**（`pipeline/mask_share.py`、`LabelBackend._mask_fields`）。每个有起点和终点的条目——医生的起点（配对的终点来自 `doctor_candidates`，`all_items` 里的 `pair_end`）、模型事件、人工段——在这一段里算：被第一轮掩码（无效/未知，不含预热，标注起点）覆盖的通道时间占比；同时 ≥ `wide` 个通道（通道数的一半，最多 10）被掩码的时间占比（0.25 s 一格，同一通道的多段在一格里只算一次）；“只标记”策略下标记的限幅占比。读的是 `fitted.json`（按文件的修改时间缓存，文件正在写或坏了就不显示，不抛异常——PyQt6 槽里的异常会终止进程），行里写“掩码 N %”，提示里写其余两个数。方法与 `spikes/seizure_masks.py` 相同。

**5. 两个显示默认值和半透明色块的区分度**：查看器的“自动增益”默认关闭（`ViewModel.gain_mode = "fixed"`，每行 100 µV；开关在“更多 ▾”）。医生轨道的颜色最初从红改成青绿，后来发现人工段（深蓝）和医生（青绿）仍分不清：在白底上按透明度混合之后（`tests/test_colours.py`，CIELAB 距离 ΔE，约 2.3 是刚能察觉的差别），当时标签色块（透明度 0.08）两两只差 3–4，几乎看不出区别——主要是透明度太低，不只是色相。现在：标签色块的透明度 0.16（选中 0.28，被拒绝 0.05；`viewmodel.LABEL_TINT`，`Viewer.qml` 同数），医生 `#c2701a`（橙棕）、模型 `#9c30e8`（紫）、人工草稿 `#2e9e5b`（绿）、最终/人工段 `#1b4f9c`（深蓝），四者两两 ΔE ≥ 9；选区框从青改成深灰黑 `#101820`、透明度 0.22 带细边（`SELECTION_COLOR`，原来的青和医生的青绿只差 1.4）；重构掩码从蓝 `#3a78c8` 改成青 `#00a6c8`（和深蓝的最终段只差 3.3），透明度 0.20，疑似掩码透明度 0.14 → 0.22（和医生的橙棕只差 3.9）。全套（4 个标签轨道、选区、4 种掩码）最近的两种相差 ΔE ≥ 5（灰“未知”和另一种掩码：同一行里的淡色）；标签行和坏道行的不透明色条两两 ΔE ≥ 15。医生的竖线仍按类别着色（起点红、终点蓝）。

**6. 检测副本：公共信号、事件和通道自己的大波动**（2026-11-25）。

- **公共信号**：窗口里所有（有限的）通道逐点取中位数。原来的“共模”规则数“峰峰值超阈值的通道占一半以上”，现在直接看公共信号自己的峰峰值（`common_mode_ptp_uv`，2000 µV）：同一个意思、少一个参数（`common_mode_fraction` 删除）。要多于一半的通道一起摆，中位数才载得住（一半整的时候载不住）。
- **一个开关**：`common_mode_enabled`（默认开）同时管公共摆幅和全头限幅两种事件；关掉就没有事件，限幅回到“每个平台各自掩码置零”（`clip_policy`）。卡片上限幅的细节（逐样本、最少样本、保持、事件比例、事件保持、单通道最短时长）都不再出现，是内部常数；卡片上的限幅 / 共模参数从 8 个（常用 5 个）减到 4 个（常用 3 个）。
- **去掉公共信号的副本**（只在诊断检测器里，`common_removal`）：窗口（已高通 0.5 Hz）里每个通道对公共信号做最小二乘，`r_i = x_i − β_i · common`，`high_amplitude`、`step` 在 `r_i` 上判（其余规则——标准差、工频、相关、复合——仍在原窗口上）。不改流水线的信号；S5 的参考仍用信号本身做。`β` 是每个通道自己的：增益 −1 的通道（记录时用了另一个参考，如测试项目的 C3）也被正确去掉，用普通的中位数/平均参考做不到。被判大的区间（`high_amplitude`）写进 `QcFit.flags`（可疑），也照旧进校准列表（ASR、插值供体避开）。
- **实测**（`spikes` 里没有单独脚本；三条记录各取 30 分钟）：旧规则判“幅值过大”的通道时间 17.1%–24.3%，新规则 0.22%–1.54%；校准要避开的通道时间 55.5% → 38.4%（JM）、33.7% → 15.9%（JE）、22.7% → 16.4%（J5）。剩下的大波动在 JM 里是 F8 192 s、F7 152 s、F3 63 s（独立的），在 JE/J5 里是 C3、C4（公共信号超出 ±3150 µV 之后通道限幅，线性的减法减不干净）。
- **平均参考的限制**（`参考` 步，`steps.py`）：公共摆幅被减掉约 88%（其余 18 个通道的中位峰峰值 2920 → 357 µV），但增益为 −1 的通道变大（JE 的 C3：2656 → 5172 µV）；不含它的平均，其余通道 134 µV。`Reference` 的平均模式只排除被掩码的通道（`~b.bad`），稳健参考才会按偏差排除；目前没有“反相通道”的自动处理（未实现，待你定）。
- **反相通道**（2026-11-25）：诊断检测器对每个通道记下它在“公共信号峰峰值 ≥ `common_mode_ptp_uv / 4`”的窗口里的增益 `β_i`；某通道至少 5 个这样的窗口、增益中位数 < −0.5，就从那一刻起（因果）算反相（`CausalQuality.anti_since`）。`fit_qc` 把它写成一条从那一刻到记录末尾的 `anti_phase` 可疑区间，**同时放进校准列表和 `flags`**：校准列表里它让通道不作插值供体、不进 ASR 校准，`MaskTracker` 读到原因含 `anti_phase` 的项就给 `Block.noref` 置位，`Reference` 的平均和稳健两种模式把这样的通道从平均里拿掉（拿掉后不足 2 个通道时不拿）。开关 `quality.exclude_anti_phase`（默认开，放在“⑤ 重参考”卡片上、只在平均参考时显示）。实测：测试项目 C3 与 C4、Cz、P3、F3 在安静窗口里的相关是 −0.93 到 −1.0（几乎只是公共信号的反相，没有自己的脑电）；最终信号里公共摆幅 > 2 mV 的窗口，其余 18 个通道的中位峰峰值：平均参考带着它 276 / 544 µV（JE / J5），排除后 94 / 152 µV，稳健参考 85 / 80 µV；C3 自己的输出在三种情况下仍有 4–8 mV（它减去平均之后带着两倍的摆幅），所以只是不拖累别的通道，它自己需要标坏、插值。
- **不进入下一步的通道**（`repair.dropped_channels`，2026-11-25；2026-12-09 改为**保留行**）：卡片“② 坏道置零 / 插值”上的一栏（`kind = "channels"`，值是通道名的列表，`cards.parse_channels` 读写文字形式）：`ParamRow.qml` 把它画成每个通道一个按钮（`PrepBackend._card_dict` 给出 `options`——各记录的电极，加上列表里记录没有的名字——和 `chosen`；点击调用 `PrepBackend.toggleChannel(key, name)`，大小写不分）。`montage.kept_names` 给出之后各步**信任**的电极（参考的平均、插值供体、ASR）；**各阶段和结果的行不再随它变**：`montage.stage_names` 每个快照都是全部电极，S5、S6、S7 在双极时是预设的全部电极对（`output_names`、`pairing_of` 都用全部电极，只有记录本身缺的电极才少对），所以所有记录、所有人导出的通道都一样（19 导，或预设的对）。`Pipeline` 里被划掉的电极：从第一个样本起 `MaskTracker.caution_counts`、`noref_counts` 加 1（不作插值供体、不进平均 / 稳健参考的平均）；它自己的质量掩码不进 `MaskTracker`（不让它占用 `interpolation_max_bad` 的名额，`Repair.dropped` 再让 `spatial_weights(..., not_donors=...)` 不把它算作目标）；有它时 ASR 不做（`Asr.blocked`，和以前一样：以前它整条是坏道，ASR 从来不会激活）。它这一行装什么由 `repair.dropped_fill` 决定（`montage.DROPPED_FILL`）：`filtered`（默认，它自己的信号照常走高通、陷波、低通、降采样，平均参考时减去其余好电极的平均）/ `interpolate`（从 S3 起用留下的电极按 10-20 位置的距离平方倒数加权，整条记录同一组权重；保留的电极少于 `interpolation_min_good` 时退成置零，报告里 `fill_used` 写实际用的）/ `zero`。从 S3 起的快照和最终信号经 `Pipeline._filled` 得到这一行。结果里每个被划掉的电极有一条整条记录的掩码 `invalid / dropped`（`montage.dropped_masks`，双极时经 `pair_masks` 落到用到它的对上），残余复检不判它；运行报告 `report.json` 的 `dropped`（`channels`、`fill`、`fill_used`、`asr_applied`）写进导出的 `export.json` 每个记录的 `channels_dropped`。S8 的模型：默认的原始信号分支照旧读原始电极（以前就读得到），读最终信号的分支把 `dropped` 掩码当空（以前这一行不存在，也是空），所以检测结果不变。2026-12-09 之前存下的结果少了这些行：`PrepSession.state` 比较结果的行和参数表现在给出的行，不同就是“已过期”。
- 事件、检测器的输入没有变（限幅事件仍让 S8 读为空，公共摆幅不挡），所以 P1/P3 上的检测器评估不用重做。

`QC_VERSION` 2 → 3：旧结果显示“已过期”，需重新运行。

### 3.10 参考文献与来源

- 旧引擎 `eegprep`（causal-eeg-prep 1.6.2，`docs/p0_findings.md` §1）：`D:\Projects\Motion\Epilepsy\prep\src\eegprep\quality.py`、`channel_quality.py`、`two_round.py`、`assess.py`，方法说明见 `prep/src/eegprep/manual/stage2-quality.md`，引用边界见 `prep/src/eegprep/manual/references.md`。新流水线逐位复现了它（`docs/p1_p2_findings.md` §2）。
- Bigdely-Shamlo N, Mullen T, Kothe C, Su K-M, Robbins KA. The PREP pipeline: standardized preprocessing for large-scale EEG analysis. Frontiers in Neuroinformatics, 2015, 9:16. doi:10.3389/fninf.2015.00016。只借鉴了稳健指标和质量汇总的思路（见上）；对照见 `prep/PLAN_REFACTOR.md` §2.2–2.3。
- EEGLAB `clean_rawdata` 插件（作者 Christian Kothe）：仓库文档只作为对照提到它（`PLAN_REFACTOR.md` §2.2，“clean_rawdata 准则（有已知不稳定性）”），本项目没有移植。它的平直、通道相关、工频噪声等准则在概念上和本章的 `flat`、相关和 `line_noise` 规则相近，但具体参数与实现细节（未核实）。
- Mullen TR, Kothe CAE, Chi YM, Ojeda A, Kerth T, Makeig S, Jung T-P, Cauwenberghs G. Real-Time Neuroimaging and Cognitive Monitoring Using Wearable Dry EEG. IEEE Transactions on Biomedical Engineering, 2015, 62(11):2553–2567. doi:10.1109/TBME.2015.2481482。这是 ASR 的背景文献，和本章的关系只在“可疑段不进 ASR 校准”这一点（旧手册 `references.md:27` 只列了第一作者和 DOI；作者全名、卷期与页码（未核实））。
- Welch PD. The use of fast Fourier transform for the estimation of power spectra: a method based on time averaging over short, modified periodograms. IEEE Transactions on Audio and Electroacoustics, 1967, 15(2):70–73. doi:10.1109/TAU.1967.1161901。`scipy.signal.welch` 的方法来源。本实现在默认参数下只有单段，相当于加 Hann 窗的周期图。
- Rousseeuw PJ, Croux C. Alternatives to the median absolute deviation. Journal of the American Statistical Association, 1993, 88(424):1273–1283。MAD 与正态一致性常数 1.4826 的常用出处（仓库文档没有引用，这里补充作为背景）。
- SciPy 文档：`scipy.signal.welch`、`iirnotch`、`butter`、`sosfilt`、`tf2sos`（旧手册 `references.md:11-14` 列了链接）。实际版本以环境为准：`docs/p0_findings.md` §5 记录的是 numpy 2.5.4、scipy 1.18.1。
