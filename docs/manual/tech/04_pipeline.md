## 4. 预处理流水线：框架与 S2–S6

本章讲预处理流水线的框架（步骤顺序、因果流式处理、滤波器状态与稳定时间、快照、运行方式、参数签名与过期、多记录并行），以及中间五步的算法：S2 坏道置零/插值、S3 高通 + 工频陷波、S4 去伪迹（ASR）、S5 重参考、S6 低通 + 降采样。第一轮质量检测（S1，产生掩码）和残余复检（S7，最终信号）见第 3 章，这里只说明它们和本章各步之间的接口。

本章引用的源码都在仓库根目录 `D:\Projects\Motion\Epilepsy\eegstudio` 下，行号已逐一对照源码核对。旧软件 `eegprep`（causal-eeg-prep 1.6.2）的源码在仓库外的 `../prep/src/eegprep/`。数值环境为 Python 3.12、numpy 2.5.4、scipy 1.18.1（`docs/p0_findings.md` §5）。文中“按默认参数计算”的数字（滤波器阶数、增益、群延迟、稳定时间）是写本章时用本仓库代码和 `default.toml` 算出来的，没有保存在仓库里，换参数后要重新计算。

### 4.1 总览：快照 S0–S7 与默认配置

“快照”指信号走完某一步之后的样子。快照键属于步骤，不属于位置：改了步骤顺序以后，S4 仍然是“ASR 之后”（`src/eegstudio/pipeline/runner.py:25-30`，`TAP_KEYS`）。

| 快照 | 名称（`SNAPSHOTS`） | 实现类 | 采样率 | 默认 |
|---|---|---|---|---|
| S0 | 原始 | `ReaderSource`（`src/eegstudio/ui/app.py:49-50`） | 输入 | — |
| S1 | 原始（质量掩码为叠加层） | `MaskTracker`（`src/eegstudio/pipeline/steps.py:48`） | 输入 | 总是运行：信号不变，产物是掩码 |
| S2 | 坏道置零/插值 | `Repair`（`src/eegstudio/pipeline/steps.py:114`） | 输入 | 开，插值（`repair.interpolate = true`；坏道多于 2 个或好通道少于 4 个时回退为置零） |
| S3 | 高通 + 陷波 | `HpNotch`（`src/eegstudio/pipeline/steps.py:144`） | 输入 | 开：0.5 Hz 二阶 Butterworth + 50/100 Hz 陷波 |
| S4 | 去伪迹 (ASR) | `Asr`（`src/eegstudio/pipeline/steps.py:159`） | 输入 | **关**（`repair.asr = false`） |
| S5 | 重参考 | `Reference`（`src/eegstudio/pipeline/steps.py:231`） | 输入 | `preserve`（保留系统参考，即不做） |
| S6 | 低通 + 降采样 | `LpDecimate`（`src/eegstudio/pipeline/steps.py:303`） | 输出 | 开：40/100 Hz 低通，输出 250 Hz |
| S7 | 残余复检（最终） | `ResidualStage`（`src/eegstudio/pipeline/runner.py:302`） | 输出 | 开（第 3 章） |

`Pipeline` 类只包含 S1–S6（`src/eegstudio/pipeline/runner.py:146-214`），S7 由 `run_record` 接在后面（`src/eegstudio/pipeline/runner.py:398-411`）。每一步都有 `causal` 属性，只有所有启用的步骤都是因果的，整条流水线才报告 `causal = True`（`src/eegstudio/pipeline/runner.py:216-218`）。这一版本没有非因果的步骤，`cards.causal()` 恒为真（`src/eegstudio/pipeline/cards.py:395-397`）。

一条记录在单记录会话里默认处理 19 个标准 10-20 导联（`CORE_19` 中记录里实际有的那些，`src/eegstudio/pipeline/session.py:47-48`）。`default.toml` 里 `processing.channels` 的 23 导列表只是 `make_config` 的占位值，会话会用记录自己的通道列表覆盖（`src/eegstudio/pipeline/config.py:28`，`src/eegstudio/pipeline/session.py:55`）。

### 4.2 步骤顺序

S1 永远最先，S6 永远最后。中间四步的顺序由 `processing.order` 决定，默认 `["repair", "hp_notch", "asr", "reref"]`，也就是旧引擎 `filter_first=True` 路径的顺序（`../prep/PLAN_REFACTOR.md` §2.1）。引擎只检查两条硬规则：四步必须各出现一次；ASR 必须排在高通+陷波之后。

src/eegstudio/pipeline/runner.py:29-42

```
DEFAULT_ORDER = ("repair", "hp_notch", "asr", "reref")
TAP_KEYS = {"repair": "S2", "hp_notch": "S3", "asr": "S4", "reref": "S5"}
ORDER_WORDS = {"repair": "interpolate", "hp_notch": "highpass_notch", "asr": "asr", "reref": "reference"}


def order_problems(order, asr_on: bool = True) -> list[str]:
    """Hard rules for the order of the middle steps. S1 (masks) is always first and S6 (low-pass + decimation) always last."""
    problems = []
    if sorted(order) != sorted(DEFAULT_ORDER):
        problems.append("步骤顺序必须恰好包含 repair、hp_notch、asr、reref 各一次")
        return problems
    if order.index("asr") < order.index("hp_notch"):
        problems.append("去伪迹（ASR）必须在高通+陷波之后：ASR 的校准假设信号已去除直流偏移和工频")
    return problems
```

按这两条规则，4! = 24 种排列里有 12 种能通过。第二条规则不看 ASR 是否打开（参数 `asr_on` 没有用到）。界面上原来只能从 4 个预设里选（`src/eegstudio/pipeline/cards.py:20-25`，`ORDERS`），P20 去掉了这个选项（预处理页和查看器抽屉里都没有顺序下拉框，顺序固定为默认）；`processing.order` 和 `ORDERS` 仍保留给参数文件、消融台和命令行：

| 预设名 | 顺序 |
|---|---|
| 默认：修复→高通→ASR→参考 | repair, hp_notch, asr, reref |
| 高通→修复→ASR→参考 | hp_notch, repair, asr, reref |
| 修复→高通→参考→ASR | repair, hp_notch, reref, asr |
| 参考→修复→高通→ASR | reref, repair, hp_notch, asr |

违反规则时，`Pipeline.__init__` 抛 `ValueError`（`src/eegstudio/pipeline/runner.py:201-204`），`cards.validate` 把它报成 ASR 卡片上的硬错误（`src/eegstudio/pipeline/cards.py:303-304`）。顺序不是默认值时会给出警告“请先在消融台比较”（`src/eegstudio/pipeline/cards.py:336-337`）。报告里写入实际顺序，如 `processing_order = "protect_interpolate_highpass_notch_asr_reference_lowpass_decimate"` 和 `step_order`（`src/eegstudio/pipeline/runner.py:296-297`）。默认顺序生成的这个字符串和旧引擎报告里的一样（`../prep/src/eegprep/repair.py:212`）。

#### 4.2.1 为什么高通在前、低通和降采样在最后（调研与实测，2026-11-23）

文档和计划里查不到旧引擎当初选这个顺序的理由。调研和实测的结论：

- **高通 + 陷波在 ASR 之前有依据**：ASR 的校准要求输入零均值（先高通），`clean_rawdata` 的 `asr_calibrate.m` 头注释和 `readme-asr.txt` 都这么写（来自检索摘要，原文未能抓取，**未核实**）；EEGLAB 的 Makoto 流程也是先 1 Hz 高通再去工频、clean_rawdata。
- **低通 + 降采样放在最后不是 EEGLAB 或 PREP 的做法**：Makoto 流程先降采样（“如有必要”），流程里没有低通；PREP 不做高通、低通和降采样（原文：高通留给下游）。我们的做法是旧引擎的遗留。
- **合成一个带通在数学上可以**：高通、陷波、低通都是线性时不变滤波，互相可交换；不可交换的是夹在中间的 ASR 和按掩码的插值（随时间变化）。所以问题只是低通在不在 ASR 之前。
- **实测**（真实记录 DA0422J7，500 Hz，19 通道，两个 30 分钟片段，ASR 和插值都开，三种做法共用同一份来自原始信号的第一轮质量掩码；脚本：`spikes/order_experiment.py <记录目录> <起始小时>`，这里的数字来自 2026-11-23 起始 1.0 h 和 2.3 h 两次运行）：

| 做法 | 最终信号与默认顺序的差（RMS） | 各频段功率差 | ASR 重构时长（默认 / 该做法） | 用时 |
|---|---|---|---|---|
| 低通先做（同一个因果低通放在输入端），再高通、ASR、降采样 | 1.5%、3.2% | 0.5–40 Hz 在 0.13 dB 以内 | 27 s / 14 s；22 s / 17 s | 2.2–2.3 s |
| 降采样先做（整条链在 250 Hz，EEGLAB 式） | 1.6%、3.2% | 同上 | 27 s / 16 s；22 s / 17 s | 2.2–2.3 s |

  默认顺序下 ASR 处理的信号里高于 40 Hz 的功率只有 0.0–0.2%，所以低通在前对它影响不大；差别主要是 ASR“重构掉的时间”少了约三分之一到一半。**必须让质量检测仍读原始信号**：第一次测试时 B、C 的质量检测也读了低通后的信号，掩码数从 19 变成 196 和 320，最终信号差 21%–29%，那是检测输入变了，不是顺序本身。
- **没测的**：sEEG 文件里的头皮导联（2000 Hz，高频成分更多）；EEGLAB 自己的 ASR（我们的是因果变体，见 4.11.4）。
- **结论**：保持默认。改成“先带通”会让 S3 快照含义变化，并失去与旧引擎逐位一致的金标准测试（4.16），而数值收益几乎为零。要比较时，把它做成消融台的一个变体（需要引擎先支持低通放在 ASR 之前，目前不支持）。

### 4.3 因果流式处理

#### 4.3.1 分块与块（Block）

记录通过 `read(a, b)` 按样本区间读出，返回 `(通道, n)` 的 float64 数组，单位 µV（`src/eegstudio/pipeline/session.py:237`）。`run_record` 和 `run_to_step` 每次读 `processing.chunk_seconds`（默认 60 s）（`src/eegstudio/pipeline/runner.py:372`、`src/eegstudio/pipeline/runner.py:390`）；`fit_asr` 每次读 10 s（`src/eegstudio/pipeline/runner.py:126-142`）。读入的块交给 `MaskTracker.blocks` 再切一次，切点是掩码边界和整秒边界（`grid = round(fs)` 个样本），所以每个内部块都落在一秒之内，掩码状态在块内不变（`src/eegstudio/pipeline/steps.py:78-103`）。步骤之间传递的是 `Block`，带有当前信号 `x`、起止样本号、每通道的 `bad`（被掩码）、`changed`（与上一块相比坏道状态变了）和 `caution`（校准级别的不信任，见第 3 章）（`src/eegstudio/pipeline/steps.py:26-33`）。

所有判断都发生在掩码边界和整秒边界上，与读入块的大小无关，因此输出与 `chunk_seconds` 无关：测试用 0.274 s 的块与默认块比较，差异小于 1e-12（`tests/test_pipeline_golden.py:62-68`）。输入中有非有限值（NaN/Inf）时直接拒绝处理，要求先显式分段（`src/eegstudio/pipeline/runner.py:249-250`）。

#### 4.3.2 主循环

src/eegstudio/pipeline/runner.py:252-277

```
        for b in self.tracker.blocks(x):
            if b.changed.any():  # quarantine entry/recovery: reset filter states of the changed channels
                self.lp.reset(b.changed)
                self.hp.reset(b.changed)
                if self.asr:
                    self.asr.on_change(b.start)
                affected = self.names if self.cfg["processing"]["reference"] in ("average", "robust") else [self.names[i] for i in np.flatnonzero(b.changed)]
                from .engine.repair import add_interval
                add_interval(self.filter_resets, b.start / self.fs, (b.start + self.settling_samples) / self.fs, "filter_recovery", affected)
            self._tap("S1", b.x)
            stopped = False
            for name in self.order:  # the snapshot keys belong to the steps, not to the positions
                step = {"repair": self.repair, "hp_notch": self.hp, "asr": self.asr, "reref": self.reref}[name]
                if step is not None:
                    b = step.process(b)
                self._tap(TAP_KEYS[name], b.x)
                if stop_after == TAP_KEYS[name]:
                    stopped = True
                    break
            if not stopped:
                y = self.lp.process(b)
                self._tap("S6", y)
                out.append(self._filled(y))
            if self.asr:
                self.asr.observe(b, self.tracker)
        return np.concatenate(out, axis=1) if out else np.empty((len(self.names), 0))
```

几点说明：

- **taps 与 sinks**：`_tap(key, x)` 可以把某个快照的块复制下来留在内存里（`taps`，用于预览和测试），也可以在块产生时直接交给一个接收函数、不保存（`sinks`，用于把整段阶段压成包络存盘）（`src/eegstudio/pipeline/runner.py:235-243`）。
- **stop_after**：给出 S2…S5 中的一个键时，该步之后的步骤不再运行，返回空输出；但 ASR 的 `observe` 照常执行，所以“运行到 S4 为止”时 ASR 的校准和全程运行完全一样（`src/eegstudio/pipeline/runner.py:245-246`、`src/eegstudio/pipeline/runner.py:275-276`）。
- **关闭的步骤**：ASR 关闭时 `self.asr is None`，这一步直接跳过，但它的快照键仍会收到（未改变的）信号（`src/eegstudio/pipeline/runner.py:264-267`）。其余步骤通过 `enabled` 标志在自己内部跳过。

#### 4.3.3 因果性保证

- 滤波一律用 `scipy.signal.sosfilt` 单向滤波，滤波器状态 `zi` 在块之间延续；不使用 `sosfiltfilt` 或任何零相位滤波（4.4）。
- ASR 用过去的干净数据校准，用前一秒的协方差计算重构矩阵，再作用到下一秒（4.11）。
- 稳健参考对当前一秒使用的通道集合，是用截止到上一秒为止的数据判出来的（4.12）。
- 掩码来自因果的第一轮质量检测（第 3 章），掩码区间的开始只取决于过去的数据。
- 测试 `test_the_whole_pipeline_is_causal`：把 60 s 之后的信号换成强噪声，60 s − 1 s 之前的输出一个样本都不变（多留 1 s 是因为质量检测的观察窗是 2 s）。这项测试覆盖平均参考 + ASR + 插值、稳健参考 + ASR、保留参考三种配置（`tests/test_pipeline_extra.py:60-73`）。

### 4.4 滤波器状态、稳定时间与预热

#### 4.4.1 因果滤波器

src/eegstudio/pipeline/engine/signal.py:88-107

```
class CausalFilter:
    def __init__(self,sos,channels,factor,reference="preserve"):
        self.sos=sos
        self.zi=np.zeros((len(sos),channels,2))
        self.factor=factor
        self.position=0
        self.reference=reference

    def apply(self,x):
        if not np.isfinite(x).all():
            raise ValueError("Nonfinite samples; explicit segmentation and filter reset required")
        if self.reference=="average":
            x=x-x.mean(axis=0,keepdims=True)
        if len(self.sos):
            y,self.zi=signal.sosfilt(self.sos,x,axis=1,zi=self.zi)
        else:  # no filter sections: the signal passes unchanged (decimation, if any, still applies)
            y=x
        first=(-self.position)%self.factor
        self.position+=x.shape[1]
        return y[:,first::self.factor]
```

状态数组的形状是 `(二阶节数, 通道数, 2)`。初始值全为 0，也就是“滤波器开始前信号一直是 0”，没有使用 `sosfilt_zi` 的稳态初值。因此记录开头和每次重置之后都有一段瞬态。S3 和 S6 都以 `reference="preserve"` 构造（`src/eegstudio/pipeline/steps.py:148`、`src/eegstudio/pipeline/steps.py:307`），所以 `apply` 里那条减均值的分支在流水线中不会走到，重参考由 S5 单独完成。

#### 4.4.2 稳定时间（settling）

`design()` 把高通、低通和全部陷波串成一个 SOS 级联，在 `settling_probe_seconds`（默认 120 s）长的探测序列上分别计算冲激响应和阶跃响应。每个响应取最后一个满足 `|响应| > settling_relative_tolerance × max|响应|`（默认 1e-4）的样本，两者取较晚的一个，作为稳定时间。

src/eegstudio/pipeline/engine/signal.py:56-75

```
    if not sos:  # nothing is filtered: nothing to settle
        return np.zeros((0,6)),factor,0.0
    sos=np.vstack(sos)
    probe_n=round(c["settling_probe_seconds"]*fs)
    if probe_n<10:
        raise ValueError("Settling probe too short")
    impulse=np.zeros(probe_n);impulse[0]=1
    step=signal.sosfilt(sos,np.ones(probe_n))
    if not hp_on:  # without the high-pass the step response ends at the DC gain, not at zero: measure the deviation from it
        step=step-step[-1]
    responses=[signal.sosfilt(sos,impulse),step]
    last=0
    for response in responses:
        threshold=c["settling_relative_tolerance"]*max(abs(response))
        active=np.flatnonzero(abs(response)>threshold)
        if active.size and active[-1] >= probe_n-max(1,round(fs)):
            raise ValueError("Filter has not settled in probe horizon; increase settling_probe_seconds")
        last=max(last,int(active[-1]+1) if active.size else 0)
    settling=last/fs
    return sos,factor,settling
```

按默认参数计算，输入 500、1000、2000 Hz 时稳定时间分别为 4.182、4.184、4.184 s，起主导作用的是 0.5 Hz 高通。响应在探测序列最后 1 s 内仍超过阈值时报错，提示加长探测。不做高通时，阶跃响应最终停在直流增益而不是 0，所以改为测它偏离终值的程度（P11 修过的误报，`docs/p11_findings.md` §1）。

#### 4.4.3 重置与稳定时间的用途

某个通道进入或离开隔离（`b.changed`）时：

- S3：只把变化通道的状态清零（`src/eegstudio/pipeline/steps.py:150-151`）。
- S6：变化通道清零；参考方式是 `average` 或 `robust` 时**全部通道**清零，因为一个通道的变化会改变所有通道减去的均值（`src/eegstudio/pipeline/steps.py:310-313`）。
- S4：`valid_after = 当前位置 + 稳定时间`，在这之前 ASR 既不应用重构，也不把数据用于校准（`src/eegstudio/pipeline/steps.py:181-182`、`src/eegstudio/pipeline/steps.py:200`、`src/eegstudio/pipeline/steps.py:217`）。初始值也是稳定时间（`src/eegstudio/pipeline/steps.py:170`），所以记录开头的这几秒同样不用。
- 报告：在 `filter_resets` 中记一段 `[t, t + 稳定时间]`，原因 `filter_recovery`；平均/稳健参考时记全部通道，否则只记变化的通道（`src/eegstudio/pipeline/runner.py:258-260`）。

被置零的通道进入隔离时状态清零、输入为 0，输出也就是 0；恢复时状态清零、输入带着直流偏移，高通会产生一个阶跃瞬态，大约要稳定时间那么长才能消退。这就是要把这一段记为“滤波恢复”的原因。

**预热（warm-up）**有两种用途，不要混淆：

- `processing.warmup_seconds`（默认 30 s）：残余复检（S7）在记录开头和硬掩码结束后的保护时长，实际取 `max(warmup_seconds, 稳定时间)`（`src/eegstudio/pipeline/runner.py:396-398`、`src/eegstudio/pipeline/runner.py:423`，详见第 3 章）。
- 预览的预热 `warmup`（默认 20 s）：按需计算一个窗口时，从窗口起点前 20 s 开始算，丢掉这一段（4.5.1）。P0 实测线性滤波链用 2/5/10/20 s 预热时，相对误差分别为 1.7e-1、4e-4、1e-9、约 1e-11（`docs/p0_findings.md` §8）；掩码和平均参考用 10–20 s 预热可以达到同一精度（§15）。

### 4.5 运行方式：预览、运行到此步、全部运行

| 操作 | 函数 | 处理的范围 | 写入的内容 |
|---|---|---|---|
| 质量检测（S1） | `PrepSession.ensure_working` → `fit_qc` | 整段 | `work/qc.json` |
| ASR 校准 | `ensure_working` → `fit_asr` | 从头开始，校准完成即停 | `work/asr.json` |
| 预览（边调边看） | `runner.preview` | 当前窗口 + 20 s 预热 | 不落盘 |
| 运行到此步 | `PrepSession.run_step` → `run_to_step` | 整段，到该步为止 | `work/stages/S?.npz`、`work/stages.json` |
| 全部运行 | `PrepSession.run` → `run_record` | 整段 S1–S7 | `results/<run>/…`、`current.json` |

#### 4.5.1 预览与 Fitted

只要输入窗口和状态初值相同，线性滤波、掩码和平均参考都可以从一个短窗口重新算出。ASR 不行：它的状态就是“最早看到的那段干净数据上做的校准”，在窗口里重新校准会得到另一个校准，无论预热多长，结果都相差信号 RMS 的 1.3–1.6 倍（`docs/p0_findings.md` §15）。因此全程运行（或 `fit_asr`）把校准结果作为“拟合状态”保存下来，即 `Fitted`：通道、采样率、完整参数表、质量掩码、校准掩码、ASR 状态（`src/eegstudio/pipeline/runner.py:330-355`）。预览时把这份状态注入。

src/eegstudio/pipeline/runner.py:444-465

```
def preview(read, samples: int, fitted: Fitted, t0: float, t1: float, keys=("S1", "S2", "S3", "S4", "S5", "S6"), warmup: float = 20.0) -> dict[str, np.ndarray]:
    """Snapshot signals for [t0, t1) seconds, computed from a window that starts ``warmup`` seconds earlier.

    S1-S5 are at the input rate, S6 at the output rate. The window starts on a whole second (and a multiple of the decimation
    factor) so the update grid matches the full run; the stored masks are shifted into the window and the stored ASR calibration
    is injected. The first ``settling`` seconds of any window are not reliable; ``warmup`` must cover them.
    """
    fs = fitted.fs
    cfg = fitted.config
    _, _, factor, settling = split_design(fs, cfg["processing"])
    grid = max(1, round(fs))
    unit = grid * factor // math.gcd(grid, factor)
    a = max(0, int(math.floor((t0 - warmup) * fs / unit)) * unit)
    b = min(samples, int(math.ceil(t1 * fs)))
    pipe = Pipeline(fs, fitted.names, cfg, _shift(fitted.masks, a / fs, b / fs), _shift(fitted.calibration, a / fs, b / fs), fitted.asr, taps=tuple(keys))
    pipe.process(read(a, b))
    lo, hi = int(round(t0 * fs)) - a, int(round(t1 * fs)) - a
    out = {}
    for k in keys:
        arr = pipe.snapshot(k)
        out[k] = arr[:, lo // factor: -(-hi // factor)] if k == "S6" else arr[:, lo:hi]
    return out
```

窗口起点对齐到 `lcm(round(fs), 降采样因子)` 个样本，这样整秒更新的网格和抽取相位都与全程运行一致。P1/P2 的验证结果：用 20 s 预热，S1–S6 窗口在合成数据上与全程运行相差不超过 1e-9（含 ASR，前提是使用存下的校准；不用存下的校准时结果是错的，`tests/test_pipeline_golden.py:116`），在 20 分钟真实片段上约为 1e-12；15–60 s 的窗口要 0.03–0.06 s（`docs/p1_p2_findings.md` §2）。查看器里按需计算的步骤源 `StepSource` 也用 20 s 预热，单个窗口最长 330 s（`src/eegstudio/viewer_core/source.py:22`、`src/eegstudio/viewer_core/source.py:322`）。

`fit_asr` 构造一个不带 ASR 状态的 `Pipeline`，从记录开头每次读 10 s，读到 `asr.fitted_state()` 不为 None（已校准）就停，返回 `reference / threshold / calibrated_at`。整段都找不到足够的干净数据时返回 None（`src/eegstudio/pipeline/runner.py:126-142`）。它走的步骤和掩码与全程运行相同，所以得到的校准也和全程运行相同。

#### 4.5.2 运行到此步

`PrepSession.run_step(card)` 先确保工作状态是当前的（质量检测、ASR 校准），然后用 `run_to_step` 让整段记录流过各步，直到该步对应的快照为止（`src/eegstudio/pipeline/session.py:318-357`、`src/eegstudio/pipeline/runner.py:368-380`）。途经的每一个启用步骤都有一个 `StreamingEnvelope` 接收器：信号块不保留，只保留每 128 个输入采样（S6 为每 64 个输出采样）的最小值/最大值，再逐级合并成金字塔（`src/eegstudio/pipeline/session.py:34`、`src/eegstudio/pipeline/session.py:280-288`、`src/eegstudio/viewer_core/envelope.py:201-231`）。结果原子地写入 `work/stages/S?.npz`（`save_stage`，`src/eegstudio/viewer_core/source.py:572-578`），各步的指纹写入 `work/stages.json`（`src/eegstudio/pipeline/session.py:313-316`）。P14 记录的规模：88 小时数据每一步约 190 MB（`docs/p14_findings.md` §1）。查看器里，跨度超过 200 s 时直接用存好的金字塔绘图，短跨度仍按需计算真实采样（`src/eegstudio/viewer_core/source.py:405`）。

第一步（`qc_mask`）只做质量检测，最后一步（`residual`）等于全部运行（`src/eegstudio/pipeline/session.py:328-335`）。被关闭的步骤不运行，只记一次“已处理”（`src/eegstudio/pipeline/session.py:336-338`）。

#### 4.5.3 全部运行与结果文件

`PrepSession.run` 先检查参数表有没有硬错误。它使用存好的质量检测（这正是人看过、可能改过的那一份），没有时现做并存下；然后调用 `run_record`，把人工的坏段决定套到掩码上（`effective_qc`），并给每个阶段挂上包络接收器（`src/eegstudio/pipeline/session.py:221-267`）。`run_record` 输出 float32 的 `(通道, ceil(样本数 / 因子))` 数组，并检查长度（`src/eegstudio/pipeline/runner.py:401-413`）。每次运行写一个新目录，最后原子地更新 `current.json`。这样做是因为查看器可能还在内存映射上一份结果，而 Windows 不能覆盖被映射的文件（`src/eegstudio/pipeline/session.py:1-10`）。

| 路径（相对于记录的工作目录） | 内容 | 写入位置 |
|---|---|---|
| `config.json` | 当前参数表（卡片显示的那张） | `src/eegstudio/pipeline/session.py:67-68` |
| `results/<YYYYmmdd_HHMMSS>/processed.npy` | 最终信号 S7，float32，`(通道, 输出样本)` | `src/eegstudio/pipeline/runner.py:471` |
| `results/<run>/fitted.json` | `Fitted`：参数表、质量掩码、校准掩码、ASR 状态 | `src/eegstudio/pipeline/runner.py:472` |
| `results/<run>/report.json` | 各步动作、秒数统计、滤波重置、稳定时间、步骤列表、顺序、ASR 状态 | `src/eegstudio/pipeline/runner.py:473`、`src/eegstudio/pipeline/runner.py:283-299` |
| `results/<run>/quality.json` | 最终掩码与提示（第 3 章） | `src/eegstudio/pipeline/runner.py:474` |
| `results/<run>/stages/S?.npz` | 每个已运行阶段的整段包络 | `src/eegstudio/pipeline/session.py:252-254` |
| `results/<run>/checks_items.json` | 人工检查项（4.14） | `src/eegstudio/pipeline/session.py:515` |
| `results/<run>/overrides_sig.txt` | 运行时人工坏段决定的指纹 | `src/eegstudio/pipeline/session.py:255` |
| `current.json` | 当前结果目录名，最后写入（`os.replace`） | `src/eegstudio/pipeline/session.py:260-262` |
| `checks.json` | 检查项确认（谁、何时、对哪个结果） | `src/eegstudio/pipeline/checks.py:261-279` |
| `work/qc.json`、`work/asr.json` | 质量检测、ASR 校准（带键） | `src/eegstudio/pipeline/session.py:413-414`、`src/eegstudio/pipeline/session.py:475` |
| `work/stages/S?.npz`、`work/stages.json` | 运行到此步的阶段包络与指纹 | `src/eegstudio/pipeline/session.py:352-353` |
| `work/steps.json` | 逐步确认 | `src/eegstudio/pipeline/session.py:488-498` |

新结果写完以后，旧的结果目录会被删除（尽力而为：仍被映射的目录留到下次，`src/eegstudio/pipeline/session.py:500-505`）。命令行入口有 `eegstudio process RECORD --out DIR [--reference …] [--asr] [--interpolate]`、`eegstudio batch RECORDS --work W [--jobs N] [--params FILE]`、`eegstudio ablate …`（`src/eegstudio/cli.py:349-391`，见附录）。

### 4.6 参数签名与“过期”

一个结果、一个已存阶段、一次确认，各自只对产生它的那组参数有效。判断方法如下：

src/eegstudio/pipeline/cards.py:380-392

```
def signature(cfg: dict, upto: str) -> str:
    """Identity of everything that decides what the steps up to and including ``upto`` do: a step's confirmation holds only for this."""
    import hashlib
    import json
    keys: list[str] = []
    for c in CARDS:
        keys += [p.key for p in c.params] + [k for k, _ in c.parts]
        if c.name == upto:
            break
    else:
        raise KeyError(upto)
    vals = [[k, cfg[k.split(".")[0]].get(k.split(".")[1])] for k in dict.fromkeys(keys)] + [["order", list(order_of(cfg))]]
    return hashlib.sha1(json.dumps(vals, sort_keys=True).encode()).hexdigest()[:16]
```

| 对象 | 何时有效 | 位置 |
|---|---|---|
| 逐步确认（`work/steps.json`） | 存下的签名 = `signature(当前表, 该步)`：只要改了这一步或卡片顺序上更早的步骤的参数，或者改了顺序，确认就失效 | `src/eegstudio/pipeline/session.py:483-486` |
| 已存阶段（`work/stages.json`） | 存下的指纹 = `sha1(signature(表, farthest) + qc_key + overrides_sig)`；`farthest` 是按配置顺序排在这一步及之前的各步中，在卡片顺序上最靠后的那一步（低通卡片覆盖所有步骤）；另外阶段文件必须存在 | `src/eegstudio/pipeline/session.py:290-303` |
| 结果（`fresh / stale / none`） | `changed_keys(结果的表, 当前表)` 为空、通道列表相同、`overrides_sig.txt` 与当前人工决定一致 | `src/eegstudio/pipeline/session.py:165-176`、`src/eegstudio/pipeline/cards.py:400-402` |
| 质量检测 `work/qc.json` | 键 = `sha1(quality 整节, 通道, 样本数, fs)` | `src/eegstudio/pipeline/session.py:372-377` |
| ASR 校准 `work/asr.json` | 键 = `sha1(除 residual_enabled 外的整张表 + qc_key + overrides_sig)` | `src/eegstudio/pipeline/session.py:379-384` |
| 检查项确认 | 绑定到 `result_id = sha1(config, masks, asr)[:12]`，新结果不继承旧确认 | `src/eegstudio/pipeline/checks.py:35-38` |

**审计提示**：`signature` 和 `changed_keys` 只覆盖卡片上声明的参数、开关和顺序。不在任何卡片上的键（如 `processing.settling_relative_tolerance`、`settling_probe_seconds`、`chunk_seconds`）改了以后，结果和阶段**不会**被判为过期。界面上改不了这些键，只有导入参数文件或手工编辑 `config.json` 才能改。其中 `chunk_seconds` 不影响输出；两个 settling 参数会改变稳定时间，进而影响 ASR 的 `valid_after`、`filter_resets` 和 S7 的保护时长。改了这两个参数，请强制重跑（`batch --force`）。ASR 校准的键覆盖整张表，不受这个问题影响。

### 4.7 参数表：默认值、补全、校验、导入导出

- 默认值只有一个来源：包内的 `src/eegstudio/pipeline/default.toml`，用 `tomllib` 读取（`src/eegstudio/pipeline/config.py:10-11`）。它保留了旧软件的分节结构（`quality / repair / processing`），以便和旧引擎及冻结的金标准输出对照（`src/eegstudio/pipeline/config.py:1-2`）。
- `make_config(channels, **sections)`：默认值 + 通道列表 + 按节覆盖；遇到未知的节或键报 `KeyError`；参考方式只接受 `preserve / average / robust`，旧软件的 `linked_ears` 没有移植（`src/eegstudio/pipeline/config.py:25-39`）。注意 `default.toml:73` 的注释仍写着 “linked_ears (A1/A2)”，那是旧注释，引擎不接受这个值。
- `complete(cfg)`：读入旧版本保存的表时，逐键补上缺失的默认值，补上的值含义都是“和以前一样”（`src/eegstudio/pipeline/config.py:14-22`）。会话读 `config.json` 和 `Fitted.from_json` 时都会调用（`src/eegstudio/pipeline/session.py:54`、`src/eegstudio/pipeline/runner.py:355`）。
- 卡片取值 `cards.set_value`：按声明的类型转换，数值超出卡片范围时拒绝并说明原因，表保持不变（`src/eegstudio/pipeline/cards.py:172-203`、`src/eegstudio/pipeline/session.py:70-79`）。
- 校验 `cards.validate(cfg, fs, samples, n_channels)`：硬错误来自 `split_design` 的设计约束、顺序规则和插值通道数；警告和提示由本项目规则产生（各步小节里逐条列出，`src/eegstudio/pipeline/cards.py:282-373`）。有硬错误时 `run`、`run_step` 和 `ensure_working` 都拒绝运行（`src/eegstudio/pipeline/session.py:223-225`）。
- 导出/导入 `params.py`：导出格式 `eegstudio_params_v1`，内容是整张表去掉通道列表，再加上导出时间、操作者和备注（`src/eegstudio/pipeline/params.py:14-21`）。导入时把文件里的值叠到当前表上：本版本不认识的键、类型不对的值被忽略并列出（`src/eegstudio/pipeline/params.py:35-57`）。叠好的表还要在这条记录上通过 `validate`，否则什么都不改（`src/eegstudio/pipeline/session.py:100-119`）。

### 4.8 多记录：一张参数表、工作进程并行

`GroupSession` 把工作文件夹里所有可处理的记录（`eeg_only`、`seeg_with_scalp`）按开始时间排序，让它们共用一张参数表（`src/eegstudio/pipeline/group.py:24`、`src/eegstudio/pipeline/group.py:56-65`）：

- 统一参数表：以第一条已经保存过自己参数表的记录为准，其余记录采用它的表（各自保留自己的通道列表）（`src/eegstudio/pipeline/group.py:68-79`）。
- 改参数：先在每条记录的副本上试一遍，任何一条拒绝就一条都不改（`src/eegstudio/pipeline/group.py:99-109`）；导入参数文件也是全有或全无（`src/eegstudio/pipeline/group.py:126-141`）。
- 并行：质量检测 + ASR 校准（`_work_job`）、运行到此步（`_step_job`）、全部运行（`project.batch_process` → `process_one` → `PrepSession.run`）都用 `concurrent.futures.ProcessPoolExecutor`。工作进程数默认 `max(1, min(6, CPU 数 − 2))`（`src/eegstudio/pipeline/group.py:27-28`、`src/eegstudio/pipeline/group.py:31-53`、`src/eegstudio/pipeline/group.py:270-281`、`src/eegstudio/pipeline/group.py:338-349`、`src/eegstudio/project.py:193-241`）。每个工作进程按记录 id 重新打开自己的会话，记录之间互不依赖。一条记录失败只记在报告里，只有全部失败才报错（`src/eegstudio/pipeline/group.py:350-352`、`src/eegstudio/pipeline/group.py:397-399`）。取消在记录之间生效。全部运行时，已是最新（fresh）的记录跳过，每完成一条就重写一次 `batch_report.json`（`src/eegstudio/project.py:204-205`、`src/eegstudio/project.py:219-223`）。
- 逐步确认属于“这批记录 + 这张表”：签名是 `signature + sha1(记录 id 列表)[:6]`，写在 `<工作根>/group/steps.json`（`src/eegstudio/pipeline/group.py:355-380`）。
- P12 的实测规模：23 条记录、88.7 小时，并行质量检测约 185 s，复用已看过的质量检测后全部运行 73 s（`docs/p12_findings.md` 真实数据测试表）。

### 4.9 S2 坏道置零 / 插值

#### 4.9.1 做什么

对当前块中被掩码的通道（`b.bad`），有两种处理（`src/eegstudio/pipeline/steps.py:123-140`）：

- **置零**（默认，`masked_placeholder`）：`x[bad] = 0`。
- **同时刻反距离平方加权插值**（`repair.interpolate = true`，`spatial_idw`）：先构造一个 `C × C` 的矩阵 `W`，再令 `x[bad] = (W @ x)[bad]`。每个坏道的估计值只用**同一时刻**的健康导联线性组合，不涉及时间上的前后样本，所以天然是因果的。

S2 关闭（`repair.enabled = false`）时坏道既不置零也不插值，原始坏数据继续往后传，坏道只体现在掩码里（`src/eegstudio/pipeline/steps.py:124`）。块中没有坏道时这一步什么都不做。

#### 4.9.2 权重公式

src/eegstudio/pipeline/engine/repair.py:19-35

```
def spatial_weights(names,bad,config,not_donors=None):
    # not_donors: channels that are no donor but no target either (they do not count against interpolation_max_bad: the dropped electrodes)
    bad=np.asarray(bad,dtype=bool)
    targets=np.flatnonzero(bad)
    skip=bad if not_donors is None else bad|np.asarray(not_donors,dtype=bool)
    donors=[i for i,n in enumerate(names) if not skip[i] and n in POSITIONS]
    if not len(targets) or len(targets)>config['interpolation_max_bad'] or len(donors)<config['interpolation_min_good']:
        return None
    if any(names[i] not in POSITIONS for i in targets):return None
    matrix=np.eye(len(names))
    for i in targets:
        delta=np.array([POSITIONS[names[j]] for j in donors])-POSITIONS[names[i]]
        distance=np.sum(delta**2,axis=1)
        if np.any(distance<1e-8):return None
        weights=1/distance;weights/=weights.sum()
        matrix[i]=0;matrix[i,donors]=weights
    return matrix
```

记目标通道为 i，供体集合为 D（所有“不在目标集合中、且有坐标”的通道，不是只取最近邻）。坐标 `p` 是近似的 10-20 二维投影，不是实测电极位置（`src/eegstudio/pipeline/engine/repair.py:10-16`；T7/T8/P7/P8 是 T3/T4/T5/T6 的别名）。则

`d_ij² = ||p_j − p_i||²`，`w_ij = (1 / d_ij²) / Σ_{k∈D} (1 / d_ik²)`，`x̂_i(t) = Σ_{j∈D} w_ij · x_j(t)`

权重之和为 1，所以直流偏移会按权重混进估计值里（插值发生在高通之前时，这一点和置零的效果不同）。以下任一情况返回 None，所有坏道都退回置零：

- 目标数为 0，或目标数大于 `interpolation_max_bad`（默认 2）。
- 供体数少于 `interpolation_min_good`（默认 4）。
- 有目标没有坐标（例如 T1、T2、PG1、PG2）。
- 某个供体与目标坐标重合。

**注意**：调用时传入的目标集合是 `b.bad | b.caution`（`src/eegstudio/pipeline/steps.py:127`），也就是说，校准级别不信任（如疑似）的通道既不当供体，也要算进“同时坏道数”上限。但最终只有 `b.bad` 的那几行被替换，疑似通道本身保持原样。这和旧引擎逐行一致（`../prep/src/eegprep/repair.py:147`）。

#### 4.9.3 记录

每块的动作用 `add_interval` 合并成连续区间，写进 `report.actions`，原因是 `spatial_idw` 或 `masked_placeholder`，并带通道列表（`src/eegstudio/pipeline/steps.py:139`、`src/eegstudio/pipeline/engine/repair.py:75-83`）；样本计数记进 `report.seconds.interpolated / masked_placeholder`（`src/eegstudio/pipeline/runner.py:284`）。修复过的样本仍然被掩码覆盖，掩码和修复来源分开保存（第 3 章）。

#### 4.9.4 参数

| TOML 键 | 含义 | 单位 | 默认 | 界面标签（cards.py） | 范围 / 校验 | 使用位置 |
|---|---|---|---|---|---|---|
| `repair.enabled` | 是否替换坏道（关：只掩码） | — | true | 开关“修复坏道” | bool | `src/eegstudio/pipeline/runner.py:186` |
| `repair.interpolate` | 插值（否则置零） | — | true | 用相邻通道插值（否则置零） | bool；S2 关闭时打开它会得到警告（`cards.py:344-345`） | `src/eegstudio/pipeline/steps.py:127` |
| `repair.interpolation_max_bad` | 同一时刻可插值的最多目标数（含疑似通道） | 个 | 2 | 同时可插值的最多坏道数（高级） | int 1–8 | `src/eegstudio/pipeline/engine/repair.py:25` |
| `repair.interpolation_min_good` | 至少需要的供体数 | 个 | 4 | 至少需要的好通道数（高级） | int 2–19；插值开启且大于通道数 − 1 时为硬错误（`cards.py:316-317`） | `src/eegstudio/pipeline/engine/repair.py:25` |

卡片声明在 `src/eegstudio/pipeline/cards.py:80-93`。这两个插值参数也被 S7 的残余处理使用（`src/eegstudio/pipeline/runner.py:314`，第 3 章）。

### 4.10 S3 高通 + 工频陷波

#### 4.10.1 设计

`split_design(fs, processing)` 返回 `(pre, post, factor, settling)`：`pre` 是 S3 用的高通 + 陷波 SOS，`post` 是 S6 用的低通 SOS（`src/eegstudio/pipeline/engine/signal.py:78-85`）。它先调用一次 `design()`，用来做全部参数校验和计算稳定时间，然后用相同的调用分别构造 `pre` 和 `post`，系数与 `design()` 里的完全相同。

src/eegstudio/pipeline/engine/signal.py:32-55

```
def design(fs, config):
    c=config
    hp_on,lp_on=c.get("highpass_enabled",True),c.get("lowpass_enabled",True)
    out=output_rate(c,fs)
    factor=round(fs/out)
    if factor<1 or not math.isclose(fs, factor*out,abs_tol=1e-8):
        raise ValueError("Only integer decimation is supported; choose output_hz dividing input rate")
    if int(out) != out:
        raise ValueError("EDF output currently requires integer Hz")
    edges=([c["highpass_hz"]] if hp_on else [])+([c["lowpass_pass_hz"],c["lowpass_stop_hz"]] if lp_on else [])
    if edges and not (0 < edges[0] and all(x<y for x,y in zip(edges,edges[1:])) and edges[-1] < fs/2):
        raise ValueError("Require 0 < highpass < lowpass pass < lowpass stop < input Nyquist")
    if lp_on and c["lowpass_stop_hz"] > out/2:
        raise ValueError("Lowpass stopband must begin at or below output Nyquist")
    if hp_on and (c["highpass_order"] < 1 or int(c["highpass_order"]) != c["highpass_order"]):
        raise ValueError("Highpass order must be a positive integer")
    sos=[]
    if hp_on:
        sos.append(signal.butter(int(c["highpass_order"]),c["highpass_hz"],"highpass",fs=fs,output="sos"))
    if lp_on:
        sos.append(signal.iirdesign(c["lowpass_pass_hz"],c["lowpass_stop_hz"],c["pass_loss_db"],c["stop_attenuation_db"],fs=fs,ftype="butter",output="sos"))
    for hz in notch_frequencies(fs,c):
        b,a=signal.iirnotch(hz,c["notch_q"],fs=fs)
        sos.append(signal.tf2sos(b,a))
```

- **高通**：`scipy.signal.butter(N=highpass_order, Wn=highpass_hz, btype="highpass", fs=fs, output="sos")`。默认是 2 阶、0.5 Hz，即 1 个二阶节，`Wn` 处为 −3 dB。
- **陷波**：对每个陷波频率 f0 调用 `scipy.signal.iirnotch(f0, Q=notch_q, fs=fs)` 得到二阶 IIR 的 `(b, a)`，再用 `scipy.signal.tf2sos` 转成一个二阶节。`iirnotch` 的 Q 定义为 `f0 / Δf`（Δf 是 −3 dB 带宽）。默认 Q = 30，所以 50 Hz 处带宽约 1.67 Hz；各倍频用同一个 Q，100 Hz 处带宽约 3.33 Hz。
- **陷波频率**：`notch_frequencies` → `harmonic_frequencies(fs, notch_hz, notch_harmonics, ceiling=lowpass_stop_hz)`（`src/eegstudio/pipeline/engine/signal.py:6-29`）。每个基频都必须严格位于 0 和输入奈奎斯特频率之间。开启倍频时加入 k·f0（k ≥ 2，`k·f0 ≤ min(fs/2, lowpass_stop_hz)` 且 `k·f0 < fs/2`），从不在奈奎斯特频率上陷波。默认 `[50]` 加倍频、阻带边 100 Hz，得到 50 Hz 和 100 Hz 两个陷波。即使低通被关掉，上限仍然取 `lowpass_stop_hz`。`notch_enabled = false` 或选择“不陷波”（`notch_hz = []`）时不陷波。
- **级联顺序**：`pre = vstack([高通, 陷波 50, 陷波 100, …])`，S3 用一个 `CausalFilter(pre, C, 1)` 对所有通道一次性做 `sosfilt`（`src/eegstudio/pipeline/steps.py:147-155`）。被置零的通道也照样滤波，输入为 0 时输出为 0。

按默认参数、输入 500 Hz 计算的 `pre`（每行为 `b0 b1 b2 a0 a1 a2`，保留 6 位）：

| 二阶节 | b0 | b1 | b2 | a0 | a1 | a2 |
|---|---|---|---|---|---|---|
| 高通 0.5 Hz | 0.995567 | −1.991134 | 0.995567 | 1 | −1.991114 | 0.991154 |
| 陷波 50 Hz | 0.989636 | −1.601265 | 0.989636 | 1 | −1.601265 | 0.979272 |
| 陷波 100 Hz | 0.979483 | −0.605354 | 0.979483 | 1 | −0.605354 | 0.958966 |

#### 4.10.2 响应与相位（按默认参数计算，输入 500 Hz）

| 频率 | 0.1 Hz | 0.5 Hz | 1 Hz | 4 Hz | 10 Hz | 30 Hz | 50 / 100 Hz |
|---|---|---|---|---|---|---|---|
| S3 增益 | −28.0 dB | −3.01 dB | −0.26 dB | −0.001 dB | 0.000 dB | −0.005 dB | 理论上为 0（检查项按 1e-12 下限显示为 −240 dB） |
| S3 群延迟 | — | — | 133 ms | 7.3 ms | 1.3 ms | 0.6 ms | — |

增益在 1000 Hz 和 2000 Hz 输入下也算过，结果相同（滤波器按 Hz 设计）；群延迟只算了 500 Hz。单向 IIR 是非线性相位，低频成分延迟明显更大（1 Hz 约 0.13 s）。代码里没有任何延迟补偿，最终信号与原始信号之间存在随频率变化的相位滞后。在时间上对齐事件时要考虑这一点，尤其是慢波。

#### 4.10.3 参数

| TOML 键 | 含义 | 单位 | 默认 | 界面标签 | 范围 / 校验 | 使用位置 |
|---|---|---|---|---|---|---|
| `processing.highpass_enabled` | 是否高通 | — | true | 开关“高通” | bool；关闭且开着 ASR 时警告（`cards.py:338-339`） | `src/eegstudio/pipeline/engine/signal.py:34`、`:81` |
| `processing.highpass_hz` | 高通截止（−3 dB） | Hz | 0.5 | 高通截止 | 0.05–2.0，步长 0.05；须满足 `0 < 高通 < 低通通带边`；大于 1 Hz 时警告会削弱慢波（`cards.py:346-347`） | `src/eegstudio/pipeline/engine/signal.py:50`、`:81` |
| `processing.highpass_order` | Butterworth 阶数 | — | 2 | 高通阶数（高级） | int 1–4；必须是正整数（`signal.py:46-47`） | `src/eegstudio/pipeline/engine/signal.py:50`、`:81` |
| `processing.notch_enabled` | 是否陷波 | — | true | 开关“工频陷波” | bool | `src/eegstudio/pipeline/engine/signal.py:27` |
| `processing.notch_hz` | 陷波基频列表 | Hz | [50] | 工频陷波：50 Hz / 60 Hz / 不陷波 | 须小于输入奈奎斯特频率；与 `quality.line_hz` 不一致或为空时警告（`cards.py:320-325`） | `src/eegstudio/pipeline/engine/signal.py:29` |
| `processing.notch_q` | 陷波品质因数 Q = f0/Δf | — | 30 | 陷波 Q 值（高级） | 5–100，步长 5 | `src/eegstudio/pipeline/engine/signal.py:54`、`:82` |
| `processing.notch_harmonics` | 同时陷波倍频，上限为低通阻带边 | — | true | 同时陷波倍频（高级） | bool | `src/eegstudio/pipeline/engine/signal.py:29` |
| `processing.settling_relative_tolerance` | 稳定时间判据（相对峰值） | — | 0.0001 | （无卡片） | — | `src/eegstudio/pipeline/engine/signal.py:69` |
| `processing.settling_probe_seconds` | 稳定时间探测长度 | s | 120 | （无卡片） | `probe_n ≥ 10`，并须在最后 1 s 前稳定 | `src/eegstudio/pipeline/engine/signal.py:59-72` |

卡片声明在 `src/eegstudio/pipeline/cards.py:94-102`。检查项“高通 + 陷波响应”见 4.14。

### 4.11 S4 去伪迹（ASR，过去校准）

#### 4.11.1 方法定位

这是 Artifact Subspace Reconstruction（ASR，Mullen 等 2015；Kothe 与 Jung 的专利）的一个**因果变体**，按旧引擎逐行移植。源码注释写明：冻结的过去校准、按方向的 RMS 阈值、尾随 1 s 协方差、零前瞻、下一块重构，**与 EEGLAB 不等价**（`src/eegstudio/pipeline/engine/repair.py:1-4`）。旧引擎报告里这个变体的名字是 `past_frozen_rms_threshold_next_second_v1`（`../prep/src/eegprep/repair.py:217`）。ASR 默认关闭（4.15）。

#### 4.11.2 校准（只做一次，之后冻结）

在每个整秒边界，ASR 拿到过去一秒的输入块 `X ∈ R^{C×N}`（N = round(fs)，是 ASR 之前、未重构的信号），计算去均值协方差 `Σ = (X − X̄)(X − X̄)ᵀ / N`。

src/eegstudio/pipeline/engine/repair.py:44-71

```
    def update(self,x,clean,time):
        centered=x-x.mean(axis=1,keepdims=True)
        cov=centered@centered.T/max(1,x.shape[1])
        if self.reference is None:
            if not clean:self.calibration.clear();return
            self.calibration.append(cov)
            if len(self.calibration)<self.c['asr_calibration_seconds']:return
            covs=np.asarray(self.calibration)
            base=np.median(covs,axis=0)
            eig,basis=np.linalg.eigh((base+base.T)/2)
            eig=np.maximum(eig,max(float(np.trace(base))/self.n*1e-6,1e-8))
            self.reference=(basis*np.sqrt(eig))@basis.T
            rms=np.sqrt(np.maximum(np.einsum('ij,bik,kj->bj',basis,covs,basis),0))
            med=np.median(rms,axis=0)
            spread=np.maximum(1.4826*np.median(abs(rms-med),axis=0),.1*np.maximum(med,1e-4))
            self.threshold=np.diag(med+self.c['asr_cutoff']*spread)@basis.T
            self.calibrated_at=time;self.calibration.clear()
            return
        eig,basis=np.linalg.eigh(cov)
        keep=eig<=np.sum((self.threshold@basis)**2,axis=0)
        rejected=int((~keep).sum())
        self.excess=rejected>int(self.n*self.c['asr_max_fraction'])
        self.active=bool(rejected and not self.excess)
        if self.active:
            self.R=self.reference@np.linalg.pinv(keep[:,None]*(basis.T@self.reference))@basis.T
            if not np.isfinite(self.R).all() or np.linalg.norm(self.R,2)>10:
                self.active=False;self.excess=True;self.R=np.eye(self.n)
        else:self.R=np.eye(self.n)
```

- 必须收集到**连续** K 个干净秒，K = `asr_calibration_seconds`（默认 60）。中间只要有一秒不干净，已收集的就全部清空（`if not clean: self.calibration.clear()`）。比较方式是 `len < K`，非整数的 K 会向上取整。
- 参考协方差：`Σ̄ = 逐元素中位数_k Σ_k`。对 `(Σ̄ + Σ̄ᵀ)/2` 做特征分解（`numpy.linalg.eigh`），得到 `V, λ`；特征值下限取 `max(tr(Σ̄)/C × 1e-6, 1e-8)`。
- 混合矩阵：`M = V · diag(√λ) · Vᵀ`，即 `Σ̄` 的对称平方根。
- 各方向在每个校准秒中的 RMS：`r_{k,j} = sqrt(v_jᵀ Σ_k v_j)`（`einsum('ij,bik,kj->bj')`）。
- 稳健统计：`μ_j = 中位数_k r_{k,j}`；`σ_j = max(1.4826 · 中位数_k |r_{k,j} − μ_j|, 0.1 · max(μ_j, 1e-4))`，即 MAD 换算成标准差，并设 10 % 中位数的下限。
- 阈值矩阵：`T = diag(μ + c·σ) · Vᵀ`，c = `asr_cutoff`（默认 20）。
- 存下的拟合状态是 `reference = M`、`threshold = T`、`calibrated_at`（校准完成的时刻，秒）（`src/eegstudio/pipeline/steps.py:185-196`）。校准完成后不再更新，后面的数据不会改变它。

#### 4.11.3 每秒更新与重构

校准之后，每个整秒边界都对过去一秒的协方差 `Σ` 做特征分解，得到 `Σ = U·diag(d)·Uᵀ`：

- 保留判据：`keep_i ⇔ d_i ≤ ||T·u_i||²`，即方向 u_i 上的方差不超过阈值矩阵在这个方向上给出的阈值平方。
- 被拒维数 `r = #{i : not keep_i}`。若 `r > floor(C · asr_max_fraction)`（19 导、默认 0.25 时为 4），判为**过量**（`excess`）：不重构，但这一秒标为 `asr_excess_mask`；若 `0 < r ≤ 上限`，判为**激活**（`active`）。
- 重构矩阵：`R = M · pinv( diag(keep) · Uᵀ M ) · Uᵀ`（`numpy.linalg.pinv`）。如果 R 含非有限值或谱范数 `||R||₂ > 10`，改判为过量，R = I。
- 未激活时 `R = I`。

src/eegstudio/pipeline/steps.py:198-227

```
    def process(self, b: Block) -> Block:
        self._input = b.x.copy()  # the filtered, un-reconstructed signal is what calibration and the next covariance use
        if self.asr.reference is not None and not self.blocked and not b.bad.any() and b.start >= self.valid_after:
            if self.asr.active:
                b.x = self.asr.R @ b.x
                self.counts["asr_reconstructed"] += b.end - b.start
                add_interval(self.masks, b.start / self.fs, b.end / self.fs, "asr_reconstructed", self.names)
            if self.asr.excess:
                self.counts["asr_excess"] += b.end - b.start
                add_interval(self.masks, b.start / self.fs, b.end / self.fs, "asr_excess_mask", self.names)
        return b

    def observe(self, b: Block, tracker: MaskTracker) -> None:
        """After a block: collect its input and, at each whole second, calibrate or update the reconstruction matrix."""
        self.pending.append(self._input)
        self.pending_clean &= not b.bad.any()
        position = b.end
        if position % self.grid:
            return
        clean = self.pending_clean and not self.blocked and not (tracker.counts_after(position) > 0).any() and position - self.grid >= self.valid_after
        while self.range_index < len(self.ranges) and self.ranges[self.range_index][1] <= position - self.grid:
            self.range_index += 1
        calibration_clean = self.range_index >= len(self.ranges) or self.ranges[self.range_index][0] > position
        if self.asr.reference is not None and not clean:
            self.asr.active = False
            self.asr.excess = False
            self.asr.R = np.eye(len(self.names))
        else:
            self.asr.update(np.concatenate(self.pending, axis=1), clean and calibration_clean, position / self.fs)
        self.pending, self.pending_clean = [], True
```

时序和门控：

- 秒 `[k−1, k)` 的数据算出来的 R，作用于秒 `[k, k+1)` 的各块（下一秒应用，零前瞻）。相邻两个 R 之间没有平滑过渡。
- 一秒算“干净”需要同时满足：这一秒的所有块都没有坏道；下一刻（`position`）没有掩码开始（`counts_after`）；这一秒整体在 `valid_after` 之后（`position − grid ≥ valid_after`）。
- 校准还额外要求这一秒和校准掩码（第一轮里的 invalid/unknown/suspect，合并成区间 `self.ranges`，`src/eegstudio/pipeline/steps.py:171-177`）不重叠（`calibration_clean`）。校准之后，这个条件不再起作用。
- 校准之后遇到不干净的秒：`active = excess = False`，`R = I`，下一秒原样通过。
- 应用时也有条件：块内有坏道，或者块在 `valid_after` 之前，都不重构。
- 下一次协方差用的是**未重构**的输入（`self._input`），不是重构后的信号。

结果写进报告：`seconds.asr_reconstructed / asr_excess`；`asr_masks` 是全通道区间，原因为 `asr_reconstructed` 或 `asr_excess_mask`；`asr_status` 取 `disabled`、`ready` 或 `insufficient_past_clean_data`（`src/eegstudio/pipeline/runner.py:285-299`）。整条记录都凑不出 K 个连续干净秒时，ASR 一直不校准，信号原样通过。校准时长 × fs ≥ 记录长度时，`validate` 会提前给出警告（`src/eegstudio/pipeline/cards.py:318-319`）。

#### 4.11.4 与原版 ASR 的差别

以下“原版”的细节来自对公开的 clean_rawdata 源码的了解，本仓库没有收录这份源码，**（未核实）**；本仓库能确认的只有源码注释和旧手册里的那句“不能声称与 BCILAB/EEGLAB 数值等价”。

| 方面 | 本实现 | 原版 ASR（clean_rawdata 的 `asr_calibrate` / `asr_process`，未核实） |
|---|---|---|
| 校准数据 | 记录里最早的连续 K 秒干净数据（因果，冻结） | 用户给定或自动挑出的干净片段（通常取自整段记录） |
| 参考协方差 | 1 s 块协方差的逐元素中位数 | 分块协方差的几何中位数 |
| 阈值统计 | 1 s 窗 RMS 的中位数 + c × MAD 标准差 | 0.5 s 重叠窗 RMS 拟合截尾正态分布（`fit_eeg_distribution`） |
| 处理窗口 | 尾随 1 s，每秒更新，下一秒应用，无前瞻 | 短滑窗、带前瞻，相邻重构矩阵之间余弦过渡 |
| 被拒维数过多 | 超过 `asr_max_fraction` 则整秒不重构，只标掩码 | 用 `maxdims` 限制最多去掉的维数，仍然重构 |
| 重构公式 | `R = M·pinv(diag(keep)·Uᵀ M)·Uᵀ` | 写法相同 |
| 前置滤波 | S3 的 0.5 Hz 高通 + 陷波 | 用于统计的频谱整形滤波器 |

#### 4.11.5 参数

| TOML 键 | 含义 | 单位 | 默认 | 界面标签 | 范围 / 校验 | 使用位置 |
|---|---|---|---|---|---|---|
| `repair.asr` | 是否启用 ASR | — | false | 开关“ASR 去伪迹” | bool；启用时总会给出“可能削掉发作节律”的警告（`cards.py:326-327`） | `src/eegstudio/pipeline/runner.py:189` |
| `repair.asr_cutoff` | 阈值倍数 c | σ（稳健标准差） | 20.0 | 重构阈值 | 3–50，步长 1；小于 10 时警告“偏激进（常用 20 左右）”（`cards.py:328-329`） | `src/eegstudio/pipeline/engine/repair.py:59` |
| `repair.asr_calibration_seconds` | 校准需要的连续干净秒数 K | s | 60 | 校准时长（高级） | 10–300，步长 10；K × fs ≥ 样本数时警告 | `src/eegstudio/pipeline/engine/repair.py:50` |
| `repair.asr_max_fraction` | 一秒内最多可重构的维数比例 | — | 0.25 | 最大可重构比例（高级） | 0.05–0.6，步长 0.05 | `src/eegstudio/pipeline/engine/repair.py:65` |

卡片声明在 `src/eegstudio/pipeline/cards.py:103-107`。关闭高通时开 ASR 会得到警告（`cards.py:338-339`）；ASR 排在高通之前是硬错误（4.2）。

### 4.12 S5 重参考

#### 4.12.1 四种方式

- `preserve`（默认）：保留记录系统的参考，这一步不启用（`enabled = False`，`src/eegstudio/pipeline/steps.py:252`）。
- `average`：`x ← x − mean_{healthy}(x)`，healthy = 当前块中没有被掩码的通道。被插值或置零的通道不参与求均值，但所有通道（包括坏道）都减去这个均值。健康通道少于 2 个时，整块输出置 0，并记为 `reference_unavailable`（`src/eegstudio/pipeline/steps.py:275-283`）。
- `robust`：因果的、仿 PREP 的稳健平均参考。参与求均值的通道集合要再和一个“好通道”集合取交集，这个集合每秒按过去的数据重判一次。
- `bipolar`：输出电极对（“Fp1-F3”＝前一个电极减后一个），见 4.12.5。

#### 4.12.2 稳健参考算法

src/eegstudio/pipeline/steps.py:259-272

```
    def _estimate(self) -> np.ndarray:
        n = len(self.names)
        X = np.concatenate(self.history, axis=1)[:, -self.window:]
        if X.shape[1] < 2 * self.grid or n < 4:
            return np.ones(n, bool)
        good = np.ones(n, bool)
        for _ in range(self.iterations):
            ref = X[good].mean(axis=0) if good.any() else X.mean(axis=0)
            s = (X - ref).std(axis=1)
            med = np.median(s)
            mad = max(1.4826 * np.median(np.abs(s - med)), 0.1 * med, 1e-9)
            bad = ((s - med) / mad > self.z) | (s < 0.05)
            good = ~bad
        return good if good.sum() >= max(2, n // 2) else np.ones(n, bool)  # never let a few outliers define "the rest are bad"
```

src/eegstudio/pipeline/steps.py:274-299

```
    def process(self, b: Block) -> Block:
        if self.mode == "average":
            healthy = ~b.bad
            if b.noref is not None and (healthy & ~b.noref).sum() >= 2:  # (a channel that carries the common signal the other way round makes the mean worse for all the others)
                healthy = healthy & ~b.noref
            if healthy.sum() >= 2:
                b.x = b.x - b.x[healthy].mean(axis=0, keepdims=True)
            else:
                b.x = np.zeros_like(b.x)
                add_interval(self.actions, b.start / self.fs, b.end / self.fs, "reference_unavailable", self.names)
        elif self.mode == "robust":
            self.history.append(b.x.copy())  # the signal before re-referencing is what the estimate is made from
            while sum(h.shape[1] for h in self.history) - self.history[0].shape[1] >= self.window:
                self.history.pop(0)
            healthy = ~b.bad & self.good
            if b.noref is not None and (healthy & ~b.noref).sum() >= 2:
                healthy = healthy & ~b.noref
            self.excluded_samples += (b.end - b.start) * (~self.good)
            if healthy.sum() >= 2:
                b.x = b.x - b.x[healthy].mean(axis=0, keepdims=True)
            else:
                b.x = np.zeros_like(b.x)
                add_interval(self.actions, b.start / self.fs, b.end / self.fs, "reference_unavailable", self.names)
            if b.end % self.grid == 0:  # new judgement for the NEXT second, from data up to and including this one
                self.good = self._estimate()
        return b
```

用公式写：设 X 是过去 W 个样本的重参考前信号（W = `max(2, round(robust_window_seconds × fs))`，默认 10 s）。从“全部通道为好”开始，迭代 `robust_iterations` 次（默认 3）：

- 参考 `ref = mean_{good}(X)`。
- 每个通道残差的标准差 `s_c = std(X_c − ref)`。
- 跨通道的稳健 z：`z_c = (s_c − median(s)) / max(1.4826 · MAD(s), 0.1 · median(s), 1e-9)`。
- `bad = (z_c > robust_z) 或 (s_c < 0.05 µV)`（后者判为平坦）。

保护规则：历史不足 2 s 或通道少于 4 个时，全部算好；好通道少于 `max(2, n // 2)` 时也全部算好，不让少数离群值把其余通道定义成“坏”。判定在整秒边界做，结果用于**下一秒**，所以只用了当前及过去的数据。PREP 原版用整段记录做统计，属于回顾性方法；那个版本没有移植（`docs/p1_p2_findings.md` §2）。被排除的通道秒数写进 `report.robust_reference_excluded_seconds`（`src/eegstudio/pipeline/runner.py:287`）。和 PREP 相比，这里没有相关性准则、RANSAC 和插值后再估计参考这几步（`../prep/PLAN_REFACTOR.md` §2.2–2.3，`docs/p0_findings.md` §17）。

#### 4.12.3 与其他步骤的相互影响

- 平均/稳健参考时，任何通道的坏道状态一变，S6 低通的全部通道状态都清零，滤波重置区间记全部通道（4.4.3）。
- 在默认顺序里，S5 在 ASR 之后。把重参考放到 ASR 之前，在 P3 的一个事件上会让 ASR 削弱发作段（4.15）。
- 检测器的输入约定（如 EventNet 用 19 导共同平均参考）由检测器的输入分支自己重算，和 S5 的选择无关（`docs/p0_findings.md` §6）。

#### 4.12.4 参数

| TOML 键 | 含义 | 单位 | 默认 | 界面标签 | 范围 / 校验 | 使用位置 |
|---|---|---|---|---|---|---|
| `processing.reference` | 参考方式 | — | `preserve` | 参考方式（`preserve`＝保留系统参考；`bipolar`＝输出电极对） | `preserve / average / robust / bipolar`（`config.py:37-37`、`steps.py:248-249`）；非 preserve 且通道少于 8 个时警告；robust 时给出说明（`cards.py:330-333`） | `src/eegstudio/pipeline/runner.py:192`、`:194`、`:258` |
| `processing.bipolar_preset` | 双极的电极对来源 | — | `banana` | 双极：电极对 | `banana`（18 对）/ `tcp`（22 对）/ `custom`；只在参考为 bipolar 时显示 | `src/eegstudio/pipeline/montage.py:pairs_of` |
| `processing.bipolar_pairs` | 自定义的对 | — | `[]` | 双极：自定义的对 | 文字 → 列表（`parse_pairs`）；只在 bipolar 且 custom 时显示；空列表、写法不对、同一电极、重复都报错 | `src/eegstudio/pipeline/montage.py:parse_pairs` |
| `processing.robust_window_seconds` | 稳健参考的判定窗口 W | s | 10 | 稳健参考：判定窗口（高级） | 2–60，步长 1 | `src/eegstudio/pipeline/steps.py:253` |
| `processing.robust_z` | 排除通道的跨通道稳健 z 阈值 | — | 5.0 | 稳健参考：z 阈值（高级） | 2–12，步长 0.5 | `src/eegstudio/pipeline/steps.py:270` |
| `processing.robust_iterations` | 迭代次数 | 次 | 3 | 稳健参考：迭代次数（高级） | int 1–6 | `src/eegstudio/pipeline/steps.py:265` |

卡片声明在 `src/eegstudio/pipeline/cards.py:108-123`。这张卡片没有独立的开关：开关设为“开”就是 `average`（如果原来已经是 `robust`，则保持 `robust`），设为“关”就是 `preserve`（`src/eegstudio/pipeline/cards.py:211-216`）。

### 4.13 S6 低通 + 降采样

#### 4.12.5 双极参考（`pipeline/montage.py`）

`processing.reference = "bipolar"` 让最终信号的行不再是电极，而是电极对。对从三个来源之一来：`bipolar_preset = "banana"`（双香蕉 18 对，顺序与 `epilepsy2bids` 的 `BIPOLAR_DBANANA` 相同，默认）、`"tcp"`（TUH 的 TCP 22 对，DINO-EEG 用的就是它，其中 `A1-T3`、`T4-A2` 需要耳电极）或 `"custom"`（`bipolar_pairs`，界面上写成文字：`Fp1-F3, F3-C3 …`，逗号、分号、空格、换行都可以分隔，横线两边可以有空格；`parse_pairs` 拒绝不是“A-B”的写法、同一个电极自己减自己和重复的对）。

**缺电极的对被丢弃，没有任何一对用到的电极不进最终信号**（`build`；“缺”是记录本身没有这个电极。2026-12-09 起，“不进入下一步”划掉的电极不算缺：用到它的对照常输出、带整条掩码，所以同一个预设下所有人的对都一样）。两者都写进运行报告的 `reference_derivation`（`pairs`、`dropped_pairs`、`unused_electrodes`），在卡片上以提示显示，并成为一条需要人工确认的检查项（`reref.pairs`）。名字大小写不敏感，对保留写这一对时用的拼写。

**对在哪里做：残余复检之后，从最终的电极信号派生。** 之前所有步骤（坏道掩码、置零/插值、高通+陷波、ASR、低通+降采样、残余复检）都照旧在电极上做，原因与 PREP、EEGLAB、MNE 的做法一致：坏道要归到电极上，插值要用电极位置（`spatial_weights` 对“Fp1-F3”这样的名字没有位置，只能退化成置零），一对没有位置，MNE 的 `set_bipolar_reference` 也把新通道的位置置为 (0,0,0)。低通、降采样和相减都是线性运算，顺序可以交换，所以：

- **S5、S6 快照**：`Pipeline._tap` 在取快照的位置用对矩阵相乘，结果与“在 S5 就做对”的链**数值上完全相同**；
- **S7（最终）**：`run_record` 在残余复检之后相乘。与“在 S5 做对再做残余复检”的唯一区别是残余复检在电极上运行——报告里写明了（`residual_check_on = "electrodes"`）；
- 这条等价关系有测试保证：同一份数据，双极的 S5、S6 和最终信号**逐位等于**对矩阵乘以“保留参考”运行的对应信号（`tests/test_bipolar_engine.py`，含 ASR、插值、残余保护的各种组合）；
- 掩码仍是电极的：`quality.json` 不变；一对在任一电极被掩码的地方被掩码（`pair_masks`），查看器、分析和导出都按这个规则从电极掩码派生；
- 只能用默认的步骤顺序（参考在 ASR 之后），否则校验给出错误；没有一对能用时校验报错，`Pipeline` 拒绝运行；
- `Fitted.output_names` 记最终信号的行（旧结果没有这个字段，行就是电极）；`ResultReader`（S8 读最终信号）、导出、阶段包络都按它取行；
- 参数签名里，参考之前的步骤（坏道掩码、修复、高通+陷波、ASR）的签名不受影响，所以改参考方式不会让它们的确认和已存阶段过期（`tests/test_bipolar_flow.py`）。

**检测器的输入**：每个模型自己用电极建立所需的参考（EventNet 的共同平均、DINO-EEG 的 TCP），所以读“最终信号”时，行是电极对的结果它们读不了。`Detector.accepts_final(rows)` 判断（`spec.channels` 里没有一个在行里就拒绝），`registry.final_problem` 给出原因；预处理页 S8 选了“最终 S7”而模型读不了时，红字说明并停用“运行 S8”，判读页的全段判别同样不启动，子进程（`worker.py`）里再检查一次。读“原始＋模型自己的预处理”不受影响，仍是推荐用法。

#### 4.13.1 抗混叠低通

`post = scipy.signal.iirdesign(wp=lowpass_pass_hz, ws=lowpass_stop_hz, gpass=pass_loss_db, gstop=stop_attenuation_db, fs=fs, ftype="butter", output="sos")`（`src/eegstudio/pipeline/engine/signal.py:83-84`）。这是一个 Butterworth 低通，`iirdesign` 内部用 `buttord` 选出满足“通带边损失 ≤ gpass、阻带边衰减 ≥ gstop”的最低阶数。默认指标是 40 Hz 通带边损失 ≤ 1 dB、100 Hz 阻带边衰减 ≥ 60 dB。按默认参数计算：

| 输入采样率 | 阶数（二阶节数） | 自然频率 | 10 Hz | 40 Hz | 100 Hz | 125 Hz | 群延迟 10 Hz / 30 Hz |
|---|---|---|---|---|---|---|---|
| 500 Hz | 8（4） | 43.36 Hz | 0.0 dB | −1.0 dB | −66.4 dB | −88.6 dB | 18.8 ms / 23.9 ms |
| 1000 Hz | 9（5） | 43.08 Hz | 0.0 dB | −1.0 dB | −68.0 dB | −87.0 dB | — |
| 2000 Hz | 9（5） | 43.11 Hz | 0.0 dB | −1.0 dB | −66.3 dB | −84.1 dB | — |

S3 和 S6 串联后的总群延迟（500 Hz 输入）在 4 Hz 约 26 ms，在 10 Hz 约 20 ms，在 30 Hz 约 24 ms，在 1 Hz 约 151 ms。

#### 4.13.2 整数倍抽取

降采样因子 `factor = round(fs / output_rate)`，必须严格是整数倍（`math.isclose(fs, factor·out, abs_tol=1e-8)`），输出采样率必须是整数 Hz（`src/eegstudio/pipeline/engine/signal.py:35-40`）。默认输出 250 Hz 时，500、1000、2000 Hz 输入的因子分别是 2、4、8。抽取在 `CausalFilter.apply` 里完成：滤波后取 `y[:, first::factor]`，其中 `first = (−position) mod factor`，保证保留下来的样本在全局样本号上恰好是 factor 的整数倍，与分块方式无关（`src/eegstudio/pipeline/engine/signal.py:105-107`）。这是 IIR 抗混叠加直接抽取，不是多相重采样。输出长度是 `ceil(样本数 / factor)`（`src/eegstudio/pipeline/runner.py:402`）。

src/eegstudio/pipeline/steps.py:303-316

```
class LpDecimate(Step):
    name, label = "lp_decimate", "低通 + 降采样"

    def __init__(self, post_sos, n_channels, factor, reference_mode):
        self.filter = CausalFilter(post_sos, n_channels, factor, "preserve")
        self.reference_mode = reference_mode

    def reset(self, changed: np.ndarray) -> None:
        self.filter.zi[:, changed, :] = 0
        if self.reference_mode in ("average", "robust"):  # a changed channel changes the mean of every channel
            self.filter.zi[:] = 0

    def process(self, b: Block) -> np.ndarray:
        return self.filter.apply(b.x)
```

**混叠约束**：阻带边必须不高于输出奈奎斯特频率（`lowpass_stop_hz ≤ output_rate / 2`，默认 100 ≤ 125），否则是硬错误（`src/eegstudio/pipeline/engine/signal.py:44-45`）。这个约束保证折叠到输出频带里的分量都来自 ≥ 100 Hz 的部分，至少被衰减 `stop_attenuation_db`。界面可选的输出采样率有 125、250、500 Hz（`src/eegstudio/pipeline/cards.py:125`）。选 125 Hz 时，必须把阻带边降到 62.5 Hz 以下（通带边也要相应降低），否则无法运行。

**开关**（P11）：

- `resample_enabled = false`：不抽取，输出保持输入采样率，忽略 `output_hz`（`src/eegstudio/pipeline/engine/signal.py:21-23`）；输入 ≥ 1000 Hz 时提示文件会大很多（`src/eegstudio/pipeline/cards.py:342-343`）。
- `lowpass_enabled = false`：`post` 为空，信号不滤波直接抽取（`src/eegstudio/pipeline/engine/signal.py:101-104`）。只要输入采样率高于输出采样率，就警告“降采样前没有低通：高频成分会混叠进低频”（`src/eegstudio/pipeline/cards.py:340-341`），对应的检查项也会变成需要人工确认（4.14）。
- 两个都关时，这一步不启用（`src/eegstudio/pipeline/runner.py:195`）。

#### 4.13.3 参数

| TOML 键 | 含义 | 单位 | 默认 | 界面标签 | 范围 / 校验 | 使用位置 |
|---|---|---|---|---|---|---|
| `processing.lowpass_enabled` | 是否低通 | — | true | 开关“低通” | bool | `src/eegstudio/pipeline/engine/signal.py:34`、`:84` |
| `processing.resample_enabled` | 是否降采样 | — | true | 开关“降采样” | bool | `src/eegstudio/pipeline/engine/signal.py:23` |
| `processing.output_hz` | 输出采样率 | Hz | 250 | 输出采样率 | 可选 125 / 250 / 500；必须整除输入采样率，且为整数 Hz | `src/eegstudio/pipeline/engine/signal.py:23`、`:36` |
| `processing.lowpass_pass_hz` | 通带边 wp | Hz | 40 | 低通通带边 | 20–100，步长 1；`高通 < 通带边 < 阻带边` | `src/eegstudio/pipeline/engine/signal.py:52`、`:83` |
| `processing.lowpass_stop_hz` | 阻带边 ws；同时是陷波倍频的上限 | Hz | 100 | 低通阻带边（高级） | 40–250，步长 5；`< 输入奈奎斯特` 且 `≤ 输出奈奎斯特` | `src/eegstudio/pipeline/engine/signal.py:44`、`:52`、`:83`、`:29` |
| `processing.pass_loss_db` | 通带最大损失 gpass | dB | 1 | 通带损失（高级） | 0.1–3，步长 0.1 | `src/eegstudio/pipeline/engine/signal.py:52`、`:83` |
| `processing.stop_attenuation_db` | 阻带最小衰减 gstop | dB | 60 | 阻带衰减（高级） | 30–120，步长 5 | `src/eegstudio/pipeline/engine/signal.py:52`、`:84` |

卡片声明在 `src/eegstudio/pipeline/cards.py:124-132`。`validate` 把设计错误翻译成中文：边频链不满足时同时报在高通卡片和低通卡片上，混叠和整除问题报在低通卡片上（`src/eegstudio/pipeline/cards.py:287-297`）。

框架参数：`processing.order`（默认 `["repair", "hp_notch", "asr", "reref"]`，4 个预设，`runner.py:201`）、`processing.chunk_seconds`（60 s，只影响 I/O，`runner.py:372`、`:390`）、`processing.warmup_seconds`（30 s，卡片 ⑦“预热时长”，范围 5–120，`runner.py:398`、`:423`）。

### 4.14 运行后的检查项（S2–S6 部分）

运行结束后，`PrepSession.compute_items` 根据 `report / quality / fitted` 算出每张卡片的检查项，存入 `checks_items.json`（`src/eegstudio/pipeline/session.py:507-516`）。状态为 `ok`、`info` 或 `review`；`review` 需要具名确认，确认绑定到结果 id（`src/eegstudio/pipeline/checks.py:261-288`）。

| 检查项 id | 标题 | 怎么算 | 判为 review 的条件 | 位置 |
|---|---|---|---|---|
| `repair.share` | 被置零 / 插值的信号占比 | `actions` 中 `masked_placeholder` 与 `spatial_idw` 的“区间长 × 通道数”之和，除以“时长 × 通道数” | 置零 + 插值 > 5 % | `src/eegstudio/pipeline/checks.py:174-182` |
| `hp.response` | 高通 + 陷波响应 | `filter_response`：用 `scipy.signal.sosfreqz` 算 `pre` 在 0.1、高通截止、1、4、10、30 Hz 和各陷波频率的增益，`20·log10(max(abs(h), 1e-12))` | 10 Hz 增益 ≤ −0.1 dB，或最浅的陷波 ≥ −20 dB | `src/eegstudio/pipeline/checks.py:59-75`、`:208-218` |
| `hp.settling` | 滤波稳定时间 | 稳定时间，以及本次 `filter_resets` 的次数 | 只是信息（info） | `src/eegstudio/pipeline/checks.py:219` |
| `lp.response` | 低通 + 降采样响应 | `post` 在 10 Hz、通带边、阻带边的增益；抽取倍数；输出奈奎斯特频率 | 阻带边增益 ≥ −(阻带衰减 − 3) dB；或者低通关闭而因子大于 1 | `src/eegstudio/pipeline/checks.py:222-228` |
| `asr.share` | ASR 重构 / 过量掩码时间 | `seconds.asr_reconstructed / asr_excess` 除以时长 | 重构 > 10 % 或过量 > 2 % | `src/eegstudio/pipeline/checks.py:231-235` |
| `asr.retention` | 发作段能量保留比（ASR 后 / 前） | 见下 | 事件窗中位数 < 0.8，或比对照窗中位数低 0.1 以上；没有可用窗口时也要人工确认 | `src/eegstudio/pipeline/checks.py:236-245` |
| `reref.mode` | 参考方式 | — | 只是信息 | `src/eegstudio/pipeline/checks.py:185-187` |
| `reref.unavailable` | 参考不可用的时间 | `reference_unavailable` 区间的总长 | > 0 | `src/eegstudio/pipeline/checks.py:199-200` |
| `reref.excluded` | 被稳健参考排除的通道 | `robust_reference_excluded_seconds` 最多的那个通道 | 占时长的比例 > 30 % | `src/eegstudio/pipeline/checks.py:201-206` |

**ASR 能量保留比**（`src/eegstudio/pipeline/checks.py:79-90`）：事件窗取医生标出的每个发作起点之后 60 s，最多 5 个（`src/eegstudio/pipeline/session.py:35`、`:510-513`）。对照窗是 4 个 60 s 窗口，由 `pick_controls` 用固定种子 0 随机挑选，离所有标签窗和硬掩码至少一个窗长（`src/eegstudio/pipeline/checks.py:93-104`）。每个窗口用 `preview` 按需算出 S3 和 S4，先求各通道的 RMS，再在 RMS 大于 1e-6 的通道上求“RMS(S4) 的均方根 / RMS(S3) 的均方根”。1 表示这一段没被动过。**审计提示**：这个比值固定拿 S4 和 S3 比较。在“修复→高通→参考→ASR”或“参考→修复→高通→ASR”这两种顺序下，S4 和 S3 之间还隔着重参考（或 S3 不再紧挨在 ASR 前面），比值里会混进重参考的效果，不再是 ASR 单独的效果。

### 4.15 消融台

`pipeline/ablation.py` 把同一段数据送进多个变体跑完整的 `run_record`，再在最终信号上比较（`src/eegstudio/pipeline/ablation.py:132-164`）。变体按参数差量定义，`against` 指定和哪个变体比较；顺序变体都和同配置、旧顺序的 `full` 比较，这样差别只来自顺序（`src/eegstudio/pipeline/ablation.py:56-72`）。

指标（`src/eegstudio/pipeline/ablation.py:91-120`）：

- 频带 RMS：先用 `scipy.signal.butter(4, (1, 30), "bandpass", output="sos")` 加 `sosfiltfilt`（零相位，只用于评估，不进入处理结果）滤波，再在给定窗口里，对所有不恒为零的通道求均方根。
- 事件保留比 = 变体事件窗 RMS / 参考变体事件窗 RMS；对照保留比同理；**保留指数** = 事件保留比 / 对照保留比。约等于 1 表示对发作和背景一视同仁，明显小于 1 表示发作段被削得更多。
- 与参考差 = `RMS(变体 − 参考) / RMS(参考)`，跳过开头 `WARMUP_S = 90 s`（`src/eegstudio/pipeline/ablation.py:30`）。
- 另外记录修复秒数、ASR 重构秒数、运行时间和因果标志。

P5 的数据：P1、P3 各两个已审核发作（每段 10 分钟），加上两段坏道最多的窗口。各片段的中位数（`docs/p5_ablation_report.md`）：

| 变体 | 说明 | 对比对象 | 事件保留比 | 对照保留比 | 保留指数 | 与参考差 | ASR 重构 s |
|---|---|---|---|---|---|---|---|
| interp | 坏道插值 | plain | 1.000 | 1.000 | 1.000 | 0.006 | 0 |
| interp+avg | 插值 + 平均参考 | plain | 0.449 | 0.554 | 0.950 | 0.890 | 0 |
| interp+robust | 插值 + 稳健参考 | plain | 0.437 | 0.539 | 0.872 | 0.991 | 0 |
| asr20 | ASR 阈值 20 | plain | 1.000 | 1.000 | 1.000 | 0.015 | 8 |
| asr8 | ASR 阈值 8 | plain | 0.985 | 1.000 | 1.000 | 0.088 | 22 |
| hp1 | 高通 1 Hz | plain | 0.944 | 0.938 | 1.014 | 0.650 | 0 |
| no-notch | 不陷波 | plain | 1.000 | 1.000 | 1.000 | 0.021 | 0 |
| full | 插值 + ASR + 平均参考 | plain | 0.441 | 0.554 | 0.894 | 0.890 | 8 |
| full:hp→repair | 先高通再修复 | full | 1.000 | 1.000 | 1.000 | 0.000 | 8 |
| full:reref→… | 先重参考，再修复、高通、ASR | full | 0.780 | 1.000 | 0.940 | 0.219 | 22 |
| full:asr↔reref | 重参考在 ASR 之前 | full | 0.780 | 1.000 | 0.940 | 0.178 | 22 |

结论（`docs/p5_findings.md`“消融实验的发现”）：

- 参考方式的影响最大：平均参考与系统参考的相对差约 0.9，事件窗和对照窗同步下降（保留指数 0.95）。这说明查看器必须能切换参考，但它不是削弱发作的问题。
- 修复和高通谁先谁后几乎没有影响（相对差 ≤ 0.013，多数为 0.000），所以保持旧顺序。
- 重参考放在 ASR 之前有风险：P3 的一个事件，事件窗能量只剩 37 %，对照窗仍是 100 %（保留指数 0.37）；ASR 重构秒数从 109 s 增加到 279 s。因此保持旧顺序，ASR 排在重参考之前。
- ASR 阈值 20 在 3 个片段上完全不动事件，但在伪迹很多的 P3 @11479 s 片段重构了 109 s，与参考差 0.83；阈值 8 在 P1 的一个事件上削掉 3 %。ASR 的影响因记录而异，所以**默认关闭**；开启时必须看能量保留比，并在对比视图（S3 对 S4）里人工复核。
- 高通 1 Hz 使事件和对照都降到约 94 %，整段差 0.65，所以保持 0.5 Hz。不陷波在这些记录里差别很小，但仍保留陷波。
- 局限：只有 4 个事件，只能当线索，不能当结论；指标是 RMS，不是检测性能。

命令行：`eegstudio ablate RECORD --out DIR [--start S] [--seconds 600] [--event a,b] [--variants …]`（`src/eegstudio/cli.py:359-366`）。

### 4.16 与旧引擎逐位一致

- 新流水线把旧引擎里融合在一起的 `CausalRepairFilter.apply`（`../prep/src/eegprep/repair.py:117-198`）拆成独立步骤，分块方式、滤波重置、ASR 有效性规则和参考规则都一一对应移植（`src/eegstudio/pipeline/steps.py:1-5`）。`engine/repair.py` 的 `spatial_weights` 与 `PastASR` 和旧代码逐字相同（`../prep/src/eegprep/repair.py:19-69`）。`engine/signal.py` 在旧版基础上增加了各部分的开关；全部打开时，生成的系数与旧版相同（`../prep/src/eegprep/signal.py:60-67`）。
- 金标准回归：旧引擎在一段合成记录上（6 通道、500 Hz、100 s，含一次爆发、一次幅值偏移、一段平线）的 Stage 2/3 输出被冻结下来，共 8 种配置（preserve/average × 插值开/关 × ASR 开/关，ASR 校准 10 s、阈值 3），存在 `tests/golden/` 中。新流水线逐一复现，最大绝对差为 0.0（float64）（`tests/test_pipeline_golden.py:12-59`，`docs/p1_p2_findings.md` §2，`docs/p0_findings.md` §11）。
- 旧软件有 2 个 ASR 前缀不变性测试失败。原因是新版 numpy/scipy 的浮点求和顺序不同（一个诊断值的相对差为 1e-13），不是对前缀的依赖；ASR 的金标准可以使用（`docs/p0_findings.md` §14）。
- 没有移植的部分：`linked_ears` 参考、PREP 原版（回顾性）稳健参考、EDF 输出、单独的 S7 预览（`docs/p1_p2_findings.md` §2）。新增的部分：`robust` 参考、可配置顺序、各部分开关。

### 4.17 已知限制与审计要点

- 插值坐标是近似的二维 10-20 投影，不是实测电极位置；权重是全部健康供体的反距离平方，没有球面样条（`../prep/PLAN_REFACTOR.md` §2.4 把球面样条列为备选）。
- 所有滤波都是单向 IIR，存在频率相关的群延迟（1 Hz 约 0.15 s，10 Hz 约 20 ms），没有补偿。
- 滤波器状态从 0 开始，记录开头和每次重置后的稳定时间（约 4.2 s）内输出不可靠；S7 用 30 s 保护，ASR 用 `valid_after` 门控。
- ASR 的校准取自最早的连续 60 个干净秒，此后冻结；记录开头的状态不典型时（例如睡眠/清醒转换、电极刚贴上），阈值也会不典型。
- 能量保留比固定比较 S4 和 S3，非默认顺序下会混入重参考的效果（4.14）。
- 不在卡片上的参数（settling 相关）改了不会让结果过期（4.6）。
- `default.toml` 中 `reference` 的注释曾提到引擎不支持的 `linked_ears`，P19 已改正。

### 4.18 参考文献与参考项目

（4.2.1 引用的 EEGLAB 流程：Miyakoshi M. Makoto's preprocessing pipeline, EEGLAB wiki, SCCN；ASR 代码：sccn/clean_rawdata，`asr_calibrate.m`、`readme-asr.txt`；PREP：Bigdely-Shamlo 等 2015，Frontiers in Neuroinformatics 9:16。均为检索所得，**未核实原文**。）

仓库内能核实的来源注明了出处；仓库里查不到的书目细节标为“（未核实）”。

- Mullen TR, Kothe CAE, Chi YM, Ojeda A, Kerth T, Makeig S, Jung TP, Cauwenberghs G. Real-Time Neuroimaging and Cognitive Monitoring Using Wearable Dry EEG. IEEE Transactions on Biomedical Engineering, 2015. DOI: 10.1109/TBME.2015.2481482。题名、期刊、年份和 DOI 见旧手册 `../prep/docs_static/references.html`；作者全名和卷期页码 62(11):2553–2567（未核实）。ASR 的原始方法描述。
- Kothe CAE, Jung TP. Artifact removal techniques with signal reconstruction. 美国专利申请 US 2016/0113587 A1（未核实）。ASR 的专利。
- Chang CY, Hsu SH, Pion-Tonachini L, Jung TP. Evaluation of Artifact Subspace Reconstruction for Automatic Artifact Components Removal in Multi-Channel EEG Recordings. IEEE Transactions on Biomedical Engineering, 2020, 67(4):1114–1121. DOI: 10.1109/TBME.2019.2930186（未核实）。ASR 阈值的评估；卡片上“常用 20 左右”的说法与这项工作推荐的 20–30 范围一致（未核实）。
- Bigdely-Shamlo N, Mullen T, Kothe C, Su K-M, Robbins KA. The PREP pipeline: standardized preprocessing for large-scale EEG analysis. Frontiers in Neuroinformatics, 2015, 9:16. DOI: 10.3389/fninf.2015.00016（见旧手册 references.html 和 `../prep/README.md` 的参考一节）。稳健参考的思路来源；本实现是因果滑窗版，没有运行完整的 PREP。
- EEGLAB 插件 clean_rawdata（作者 Christian Kothe，SCCN，https://github.com/sccn/clean_rawdata）（未核实）。原版 ASR 的实现，`asr_calibrate` / `asr_process`；4.11.4 的对照依据它。
- Delorme A, Makeig S. EEGLAB: an open source toolbox for analysis of single-trial EEG dynamics including independent component analysis. Journal of Neuroscience Methods, 2004, 134(1):9–21。用于 `../prep/PLAN_REFACTOR.md` §2.2 中与 EEGLAB 流程的对照。
- Widmann A, Schröger E, Maess B. Digital filter design for electrophysiological data – a practical approach. Journal of Neuroscience Methods, 2015, 250:34–46. DOI: 10.1016/j.jneumeth.2014.08.002（见旧手册 references.html）。说明电生理滤波需要明确频率响应、相位和瞬态。
- Virtanen P 等. SciPy 1.0: fundamental algorithms for scientific computing in Python. Nature Methods, 2020, 17:261–272。本章用到的函数：`scipy.signal.butter`、`iirdesign`（内部调用 `buttord`）、`iirnotch`、`tf2sos`、`sosfilt`（带 `zi`）、`sosfreqz`；消融评估用 `sosfiltfilt`。本机版本是 scipy 1.18.1。
- NumPy：`numpy.linalg.eigh`、`numpy.linalg.pinv`、`numpy.linalg.norm(·, 2)`、`numpy.median`、`numpy.einsum`。本机版本是 numpy 2.5.4。
- 旧引擎 `eegprep`（causal-eeg-prep 1.6.2，`../prep/src/eegprep/repair.py`、`../prep/src/eegprep/signal.py`）：本流水线逐位复现的对象（4.16）；它的方法边界说明见 `../prep/README.md`“默认处理和边界”一节。
