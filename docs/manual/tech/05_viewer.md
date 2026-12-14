## 5. 查看器

查看器负责把整个工作文件夹（一位患者的全部记录，几十到上百小时）画成可以流畅拖动、缩放到单个采样点的多通道波形，并在上面叠加质量掩码、标签泳道、时间尺，提供仅用于显示的滤波/导联、选区分析与 ICA。本章讲数据层（金字塔、信号源、时间线）、绘制（视图模型、场景图节点）、交互、性能、分析工具和显卡选择。代码位置都相对仓库根目录。

### 5.1 架构：Qt 无关的视图模型 → Packet → 场景图

查看器分三层，越往下越薄：

| 层 | 位置 | 职责 |
|---|---|---|
| Qt 无关核心 | `src/eegstudio/viewer_core/` | `envelope.py`（最小/最大金字塔、三角带顶点）、`source.py`（信号源）、`timeline.py`（时间线、刻度）、`viewport.py`（视口与滚轮映射）、`viewmodel.py`（状态与 `render`）、`quality_view.py`（掩码几何）、`display.py`（显示滤波、导联）、`analysis.py` / `analysis_view.py`（频谱分析）、`ica.py` |
| Qt 后端 | `src/eegstudio/ui/viewer_backend.py` | `ViewerBackend(QObject)`：把状态以属性暴露给 QML，转发输入，合并帧，把顶点推给场景图项，在工作线程里准备按需计算的阶段 |
| 场景图与 QML | `src/eegstudio/ui/wave_item.py`、`src/eegstudio/ui/qml/Viewer.qml` | `WaveItem`（每通道一个几何节点）、`MaskItem`（每种颜色一个节点的矩形批）；QML 只负责布局、文字、按钮 |

一帧的流程：

- 输入（滚轮、拖动、键盘）进入 `ViewerBackend` 的槽，改 `ViewModel` 的状态（视口、光标、选区），然后 `schedule()` 申请一帧（`src/eegstudio/ui/viewer_backend.py:888-896`）。
- `refresh()` 调 `ViewModel.render(width, height)`（`src/eegstudio/viewer_core/viewmodel.py:776-869`），得到一个纯数据的 `Packet`（`src/eegstudio/viewer_core/viewmodel.py:94-99`）：每个窗格一个 `PaneRender`（顶点数组、行名与行中心、掩码矩形、标签几何、刻度、记录/间隔带、坏道泳道），外加概览条数据、状态栏文字和 `needs`（还需要工作线程准备的 `(信号源, t0, t1)`）。
- 后端把顶点交给 `WaveItem.set_vertices`，把掩码、坏道泳道、密集标签、概览条交给各自的 `MaskItem.set_rects`，其余（标题、行名、少量标签、刻度文字）作为 `QVariantList` 属性交给 QML（`src/eegstudio/ui/viewer_backend.py:902-949`）。
- `needs` 里的每一项以 `(key, round(a,3), round(b,3))` 去重后放进只有一个线程的 `QThreadPool`（`src/eegstudio/ui/viewer_backend.py:172-173`、`757-761`）；`_Prepare.run` 调信号源的 `prepare`，完成发 `done`、失败发 `failed`（`src/eegstudio/ui/viewer_backend.py:60-70`），回到主线程后再 `refresh()`。异常在工作线程里一律捕获并显示在窗格里，因为 PyQt6 中未捕获的槽异常会直接终止进程（`docs/p4_findings.md` “踩坑”）。

这样划分的理由：所有决定“画什么”的逻辑都能在没有窗口的单元测试里验证（本项目规定测试中不开可见窗口，见 `docs/p0_findings.md` 第 7 节），Qt 层只做搬运。

`Viewer.qml` 的组织（仅说明界面结构）：顶部状态栏；工具栏（布局下拉“单窗/左右分屏/上下分屏/叠加/差值 A−B”、记录下拉与 ◀ ▶、跳转钟点输入框、工具提示、“全程”、“行−/行＋”、“更多 ▾”，`src/eegstudio/ui/qml/Viewer.qml:268-296`）；“更多”展开行（导联、显示滤波、坏段显示、掩码、自动增益、行高、标签色带、两窗联动，`src/eegstudio/ui/qml/Viewer.qml:298-328`）；A/B 阶段按钮（`src/eegstudio/ui/qml/Viewer.qml:331-347`）；一或两个窗格；右侧抽屉五个页签“坏道｜通道｜分析｜判读｜标签”（`src/eegstudio/ui/qml/Viewer.qml:360-365`）；底部概览条（`src/eegstudio/ui/qml/Viewer.qml:824-826`）。每个窗格里依次叠放：掩码 `MaskItem`、密集标签竖线 `MaskItem`、两层 `WaveItem`（第二层用于叠加模式，不透明度 0.8）（`src/eegstudio/ui/qml/Viewer.qml:162-165`）。

### 5.2 最小/最大金字塔

#### 5.2.1 层级与块长

`MinMaxPyramid`（`src/eegstudio/viewer_core/envelope.py:15-126`）对 `(通道, 采样)` 数据逐块求最小值和最大值，每一层比上一层粗 `factor` 倍：

- 第 0 层就是数据本身，块长 1。整数数组或内存映射（原始记录的 int16 计数）**不复制**，就地读取；浮点数据转成 float32（`src/eegstudio/viewer_core/envelope.py:33-38`）。
- `first_block > 1` 时，第一个派生层直接按 `first_block` 分块，从（可能是内存映射的）源数据按 `chunk = 1<<22` 个采样一段一段地算，避免把整条记录读进内存（`src/eegstudio/viewer_core/envelope.py:43-57`）。原始记录（`ReaderSource`）和最终结果（S7 的 `ArraySource`）都用 `first_block=16`（`src/eegstudio/viewer_core/source.py:253`、`src/eegstudio/ui/app.py:79`）。
- 之后每层块长乘 `factor=4`，直到列数不超过 `min_len=2048`（`src/eegstudio/viewer_core/envelope.py:58-66`）。最后不足一块的部分用边缘值补齐（`np.pad(..., mode="edge")`），重复最后一个值不会改变最小/最大值。
- `scale`（每通道 µV/计数）在读出最小/最大值之后才乘，所以金字塔可以留在 int16 上（`src/eegstudio/viewer_core/envelope.py:123-123`）。

例（按代码推算）：4 小时、500 Hz 的记录有 720 万个采样；块长依次为 1、16、64、256、1024、4096，最粗一层约 1758 列。19 个通道的 16 块长层（int16 的最小和最大）约 34 MB。

派生层会缓存到磁盘：原始记录的金字塔存在 `viewer_cache/pyramid_<哈希>.npz`，哈希包含路径、采样数、通道、`first_block` 以及提取时记下的信号 SHA-256（`src/eegstudio/viewer_core/source.py:266-275`）；最终结果的金字塔存在结果目录的 `pyramid.npz`（`src/eegstudio/viewer_core/source.py:223-226`、`src/eegstudio/ui/app.py:79`）。`docs/p13_findings.md` 测得把结果金字塔存盘后，23 个记录的时间线首次构建从 9.3 s 降到 3.6 s（热缓存 2 s）。

#### 5.2.2 选层规则

`_pick_level(samples_per_px)` 取“块长不超过半个像素列”的最粗一层，即满足 `block ≤ max(samples_per_px / 2, 1)` 的最大块长（`src/eegstudio/viewer_core/envelope.py:76-82`）。于是每个像素列至少覆盖 2 个块。例：4 小时记录铺满 1400 像素，每列约 5143 个采样，阈值 2571，选块长 1024 的层，每列约 5 个块。

`window(t0, t1, px)` 先算出每个像素列左右边缘对应的采样位置 `edges = s0 + per_px * arange(px+1)`，只处理与记录有交集的列，其余列为 NaN（`src/eegstudio/viewer_core/envelope.py:97-105`）。

#### 5.2.3 正确性保证：不会藏起峰值

对第 `i` 列，取它触及的所有块：起始块 `a = floor(左边缘 / block)`，结束块（不含）`b = ceil(右边缘 / block)`（`src/eegstudio/viewer_core/envelope.py:112-114`）。用 `np.minimum.reduceat` / `np.maximum.reduceat` 一次求出所有列在 `[a_i, a_{i+1})` 上的极值，再把每列自己的最后一块 `b_i − 1` 并进来（它可能比下一列的起点多出一块）（`src/eegstudio/viewer_core/envelope.py:118-122`）。因为相邻列的边缘相同，`a_{i+1} ≤ b_i`，所以每列覆盖了 `[a_i, b_i)` 的全部块。

结论（写在 `window` 的文档字符串里，`src/eegstudio/viewer_core/envelope.py:84-92`）：每列的范围**总是包含**该列内真实采样的最小/最大值，最多多包含列外不到一块的采样；由于选层保证块长不超过半列，多出来的部分不到半列宽。也就是说，包络可能略“胖”，但**永远不会漏掉一个峰**（例如一个单采样的尖峰，在任何缩放下都会出现在它所在的列里）。

#### 5.2.4 放大到采样点：每列少于 4 个采样时的插值

当选中的是第 0 层且每列少于 `SPARSE_SAMPLES_PER_PX = 4` 个采样时，`window` 改走 `_sparse`（`src/eegstudio/viewer_core/envelope.py:107-110`、`123-155`、`158`）：

- 认为相邻两个采样之间是连接它们的直线；
- 每列的范围＝这条折线在该列左边缘和右边缘处的线性插值（加上落在列内的采样点）的最小/最大值；
- 相邻两列共享同一个边缘值，所以画出来的线是连续的，所有通道在同样的采样时刻转折。

为什么需要：`docs/p15_findings.md` 第 1 节记录了原来的问题——最近缩放（16 个采样铺满 1000 多像素）时，大多数列只含一个采样，最小＝最大，色带厚度为零而不画；只在数值变化的那一列留下一个窄三角，而三角在采样点左边还是右边取决于信号是上升还是下降，于是看起来是断开的点，上下通道的点也互相错开。改成插值后，在测试项目上最近缩放时 19 个通道最薄 1.00 像素且连续。

#### 5.2.5 三角带顶点与 1 像素最小线宽

`strip_vertices(lo, hi, width_px, centre_px, px_per_unit)`（`src/eegstudio/viewer_core/envelope.py:167-198`）为每个通道生成一条三角带：每个像素列两个顶点（上沿 `centre − hi·scale`，下沿 `centre − lo·scale`，屏幕 y 向下），首尾各重复一次，共 `2·px + 2` 个顶点，输出 `float32 (通道, 2·px+2, 2)`。

- 列宽方向的厚度小于 `MIN_LINE_PX = 1.0` 时，以中点为中心撑到 1 像素（`src/eegstudio/viewer_core/envelope.py:164`、`184-188`）。否则平直段和两采样之间的直线段都会是零厚度三角形，被 GPU 丢掉。
- NaN 列（记录外、间隔里、隐藏的坏段）收缩到基线且不加厚，所以那里什么都不画。
- 每个通道的顶点数超过 `MAX_STRIP_VERTICES = 65535` 时直接报错（`src/eegstudio/viewer_core/envelope.py:12`、`171-172`）。这条限制来自 `docs/p0_findings.md` 第 3 节的实测：单个几何节点超过 65535 个顶点会被静默截断（只画出约 37 %），因此每个通道一个节点；按每列 2 个顶点算，窗口宽度上限约 32766 像素。

### 5.3 信号源与阶段

#### 5.3.1 两种取像素的方法

所有信号源实现同一接口 `SignalSource`（`src/eegstudio/viewer_core/source.py:87-140`）：

| 方法 | 含义 |
|---|---|
| `envelope(t0, t1, px)` | 每列的最小/最大值 |
| `window(t0, t1)` | 一段真实采样（µV，记录外为 NaN） |
| `pyramid_for(t0, t1)` | 这一段能否直接从包络画（任意长度、立即可得） |
| `ready` / `prepare` | 廉价检查 / 可能很慢的准备（在工作线程里调） |
| `robust_amplitude` / `baseline` | 自动增益的幅值参考、显示用基线 |

视图模型据此决定走哪条路（`_decide_path`，`src/eegstudio/viewer_core/viewmodel.py:762-773`）：

- **金字塔路径**：原始记录和最终结果，任意跨度立即可画。
- **采样路径**：按需计算的步骤快照、差值窗格是“必须”用采样；显示滤波和导联变换是“想要”用采样（滤波和线性组合不能作用在最小/最大值上）。采样路径只在跨度 `≤ MAX_SAMPLE_SPAN_S = 300 s` 时可用（`src/eegstudio/viewer_core/viewmodel.py:30`）。超过时，“必须”的情况窗格显示“放大到 5 分钟以内才能显示此视图”而不画错图；“想要”的情况退回未滤波的原始包络并给出提示。
- 采样路径的数据来自**分片**（`src/eegstudio/viewer_core/display_window.py:1-216`，2026-12-05/07，sEEG 性能优化）：信号源的时间按固定网格切成 60 s 一片（放大到要保留每个采样时 20 s 一片，`piece_len`，`:55`），每片取出真实采样（显示滤波时两侧各多 10 s 真实上下文，`FILTER_MARGIN_S`，`:37`），逐行滤波、做导联、裁剪，建成最小/最大金字塔，**只做一次**并保存（`Store`，`:76`，768 MB 内、最久没用的先出）；每帧只从视图碰到的片里取列，列网格是整个视图的（`compose`，`:180`），两片共享的列取两片的最小/最大。一帧的分片：视图里的先，视图两侧各 `min(跨度, 60 s)` 的随后（`plan`，`:199`），由查看器的工作线程（`Pieces`，`src/eegstudio/ui/viewer_backend.py:73`，2 个线程，每帧换一次要做的清单，不再需要的不做）做；数据少（行数×采样数 ≤ 600 万，19 导 EEG 的情形）且是读存储数据的源时当帧做完，和以前一样立即可见。**缺片时不留白**：同一段在别的缩放下已有的片，或这个阶段存储的整段包络（`SignalSource.stage_envelope`）先顶上（更粗，但不会错），只有什么都没有时窗格才写“正在计算…”（`_window_envelope`，`src/eegstudio/viewer_core/viewmodel.py:544`）。每列仍然“包含其采样的真实最小/最大值，最多多覆盖一个块（≤ 半列）”；每片多存下一片的第一个采样，所以放大到采样点时片与片之间的连线也是对的（测试：`tests/test_display_window.py`）。分片的视图最长 30 分钟（`MAX_PIECE_SPAN_S`，`src/eegstudio/viewer_core/viewmodel.py:31`；差值窗格仍是 5 分钟，它一次取整个视图的采样）。按需计算的源用 `exact()` 现算每片（`src/eegstudio/viewer_core/source.py:106`），不碰源自己的缓存，所以几片可以同时算。

#### 5.3.2 各类信号源

| 类 | 用于 | 特点 |
|---|---|---|
| `ArraySource`（`src/eegstudio/viewer_core/source.py:213-247`） | S7 最终结果（`processed.npy` 内存映射）、测试 | 自带金字塔，派生层缓存为 `pyramid.npz` |
| `ReaderSource`（`src/eegstudio/viewer_core/source.py:250-314`） | S0 原始、S1（信号同 S0，掩码是 S1 的产物） | 金字塔建在 int16 计数上（全部通道时直接用记录的内存映射，不复制，`src/eegstudio/viewer_core/source.py:278-293`），每通道乘增益 |
| `StepSource`（`src/eegstudio/viewer_core/source.py:317-402`） | S2–S6 按需计算的步骤快照 | 没有金字塔；只算短窗口 |
| `StagedSource`（`src/eegstudio/viewer_core/source.py:408-444`） | 已经“运行到此步”或整段运行过的步骤 | 存了整段输出的金字塔，任意跨度可画 |
| `TimelineSource`（`src/eegstudio/viewer_core/timeline.py:284-448`） | 时间线上同一阶段的所有记录 | 见 5.4 |

#### 5.3.3 按需计算的步骤快照（带预热）

`StepSource.prepare(t0, t1)`（`src/eegstudio/viewer_core/source.py:353-364`）调用流水线的 `preview(read, samples, fitted, a, b, keys=(key,), warmup=20.0)`，用保存好的拟合状态（质量掩码、ASR 校准）从 `a` 之前 20 s 开始因果地算到 `b`，只保留请求的那个快照：

- **5 分钟限制**：跨度超过 `max_window_s = MAX_STEP_WINDOW_S = 330 s` 时抛 `NotAvailable`，消息是“放大到 5 分钟以内才能按需计算”（`src/eegstudio/viewer_core/source.py:22`、`222-224`）。330 s＝视图上限 300 s 加上显示滤波两侧各 10 s 边距的余量。
- **缓存边距**：实际计算 `[t0 − min(跨度, 60 s), t1 + min(跨度, 60 s)]`（`PREPARE_MARGIN_MAX_S`，`src/eegstudio/viewer_core/source.py:23`、`:358`；以前两侧各一个视窗宽度，300 s 的视图要算 900 s），查看器的视图另用分片（5.3.1），只在分片之外的地方（分析页、差值窗格）用到它；拖出边界时窗格会短暂显示“正在计算…”。
- **预热为什么够**：`docs/p0_findings.md` 第 8 节测得线性滤波链预热 10 s 时相对误差 1e-9、20 s 以上约 1e-11（机器精度）；第 15 节测得掩码与平均参考预热 10–20 s 即可，但 ASR 的状态是首次校准得到的，窗口内重新校准会差 1.3–1.6 倍信号 RMS，所以必须应用存储的校准（`Fitted`），不能现场重算。
- 高通之前的步骤（S2）仍带直流偏移，显示时用原始记录的基线居中（`src/eegstudio/ui/app.py:61-66`）。

#### 5.3.4 运行到此步：存储的阶段包络

`PrepSession.run_step(card)`（`src/eegstudio/pipeline/session.py:318-357`）把整条记录跑到这一步，途中每个阶段的输出都喂给一个 `StreamingEnvelope`（`src/eegstudio/viewer_core/envelope.py:201-245`）：它只保留每 `block` 个采样的最小/最大值（输入采样率阶段 128，S6 输出采样率阶段 64，`src/eegstudio/pipeline/session.py:34`），信号本身不保存；结束时按同样的 4 倍规则生成各层，`save_stage` 原子地写成 `stages/S?.npz`（`src/eegstudio/viewer_core/source.py:572-578`）。整段运行（`run`）也会把所有阶段的包络随结果保存（`src/eegstudio/pipeline/session.py:252-254`）。

只要存储的阶段与当前参数、质量掩码、人工决定的签名一致（`stage_files`，`src/eegstudio/pipeline/session.py:305-311`），组装状态时就用 `StagedSource` 代替 `StepSource`（`src/eegstudio/ui/app.py:65-66`）：

- 跨度大于 `STAGE_SHORT_SPAN = 200 s` 时从存储的金字塔画，没有 5 分钟限制、不用等（`src/eegstudio/viewer_core/source.py:405`、`278-284`）；
- 200 s 以内仍走按需计算，给出真实采样（数值与存储那次运行相同）；
- 第 0 层（原始采样）不存在，用第一层顶替：列永远不会比一个块更细（`src/eegstudio/viewer_core/source.py:417-419`）。

“运行到此步”会重做前面的步骤（因果流式处理，只存了画图用的包络，不能从中间接着算），质量检测除外（`docs/p15_findings.md` 第 6 节）。

### 5.4 时间线

#### 5.4.1 段、偏移与间隔上限

`Timeline`（`src/eegstudio/viewer_core/timeline.py:67-228`）把一位患者的记录按开始时间排成一条轴。`Timeline.build(items)`（`src/eegstudio/viewer_core/timeline.py:73-92`）：

- `items` 是 `(记录 id, 第一个采样的本地 ISO 时间, 时长)`；按开始时间排序，没有时间的记录排在最后、保持原顺序。
- 第一条记录偏移为 0；之后每条的偏移＝上一条的结束＋可见间隔。真实间隔 `real = 开始时间差 − 上一条时长`；可见间隔 `min(max(real, 0), GAP_CAP)`，`GAP_CAP = 30 s`（`src/eegstudio/viewer_core/timeline.py:21`）；不知道真实间隔时按 30 s 画。
- `real < 0`（两条记录时间上重叠）记入 `overlaps`，照顺序排开并在界面上说明。
- 间隔带的标签写真实长度（“间隔 36.3 天”“重叠”，`human_span` 与 `bands`，`src/eegstudio/viewer_core/timeline.py:37-45`、`141-151`）。

为什么要封顶：两个文件之间可能隔几天，按真实比例画会让所有信号缩成看不见的细条（模块文档字符串，`src/eegstudio/viewer_core/timeline.py:1-10`）。单个记录就是只有一段的时间线（`Timeline.single`）。

#### 5.4.2 钟点、刻度与定位

- `locate(t)` 返回包含 `t` 的段和段内时间，在间隔里返回 `(None, nan)`（`src/eegstudio/viewer_core/timeline.py:102-107`）；`clock_text(t)` 给“YYYY-MM-DD HH:MM:SS.d”，间隔里给“（记录之间的间隔）”，没有钟点的记录给“+H:MM:SS”（`src/eegstudio/viewer_core/timeline.py:125-134`）。
- `ticks(t0, t1, target, px)`（`src/eegstudio/viewer_core/timeline.py:153-182`）：从 `STEPS`（0.05 s 到 1 天，`src/eegstudio/viewer_core/timeline.py:23`）里选第一个 `≥ 0.6 × 跨度/target` 的步长，在每段内按该段自己的钟点取整点；刻度时间用整数毫秒计算，避免浮点漂移；跨零点或每段第一个刻度带日期；每个在视野内开始的记录都给自己的开始钟点一个刻度（短记录可能一个整点都不含）；最后 `_declutter` 按每字符约 6.3 像素去掉会重叠的标签，记录开始优先（`src/eegstudio/viewer_core/timeline.py:259-271`）。视图模型传入 `target = max(3, width/100)`（`src/eegstudio/viewer_core/viewmodel.py:864`）。
- `find_clock(text)` 接受“HH:MM[:SS]”“MM-DD HH:MM[:SS]”“YYYY-MM-DD HH:MM[:SS]”，从第一条记录开始找第一个覆盖该时刻的记录（跨零点的记录覆盖两天），找不到返回 None 而不去猜最近的（`src/eegstudio/viewer_core/timeline.py:195-228`）。工具栏的跳转框调 `ViewerBackend.jumpClock`（`src/eegstudio/ui/viewer_backend.py:404-413`）。

#### 5.4.3 记录列表与跨记录导航

- `recordList`：每条记录的 id、开始钟点、时长（小时），即工具栏的记录下拉（`src/eegstudio/ui/viewer_backend.py:431-438`）；`recordIndex` 是左窗中间（在间隔里取最近的）那条记录，拖动时下拉跟着变（`src/eegstudio/ui/viewer_backend.py:440-445`）。
- 选中一条：跳到它的开头，视窗宽度保持当前值但限制在 30 s–10 分钟且不超过记录长度（`src/eegstudio/ui/viewer_backend.py:447-456`）；◀ ▶ 调 `ViewModel.jump_record`（`src/eegstudio/viewer_core/viewmodel.py:281-288`）。
- 对一段信号做分析或 ICA 时，选区（无选区时是视图）必须落在一条记录内；跨记录边界或落在间隔里会在状态栏说明原因而不执行（`record_only` 装饰器与 `timeline_blocked`，`src/eegstudio/ui/viewer_backend.py:23-35`、`246-262`）。

#### 5.4.4 TimelineSource：多记录拼成一个信号源

`build_timeline_state`（`src/eegstudio/ui/timeline_state.py:55-125`）为每条记录建好单记录的信号源，取所有记录共有的通道（`src/eegstudio/ui/timeline_state.py:92`），按阶段 S0…S7 各建一个 `TimelineSource`（`src/eegstudio/ui/timeline_state.py:98-102`），掩码平移到时间线时间。`TimelineSource`：

- `envelope` 把视图按像素切给覆盖到的每条记录，各自取包络后用 `np.fmin` / `np.fmax` 合并，没有数据的地方 NaN（`src/eegstudio/viewer_core/timeline.py:336-358`）；
- `window` 把不同采样率（500 / 2000 Hz）统一到最高采样率：整数倍时重复采样，否则线性插值（`src/eegstudio/viewer_core/timeline.py:360-420`、`373-378`）；
- `pyramid_for` 用整个视图的长度判断，而不是视图落在某条记录里的那一小段（`src/eegstudio/viewer_core/timeline.py:326-327`）；
- 幅值参考和基线取各记录的中位数，并缓存（`src/eegstudio/viewer_core/timeline.py:422-448`）。

### 5.5 视口与交互

`Viewport`（`src/eegstudio/viewer_core/viewport.py:13-69`）：最小跨度 `min_samples = 16` 个采样，最大是整条时间线，没有其他缩放限制；`zoom_at(factor, anchor)` 保持指针下的时间在屏幕上的相对位置不变；所有操作都夹在记录范围内。`SplitView`（`src/eegstudio/viewer_core/viewport.py:103-149`）管理两个窗格，时间、光标、幅值三项联动可分别开关；重新打开时间联动时把右窗对齐到左窗（`src/eegstudio/ui/viewer_backend.py:1044-1050`）。

`classify_wheel`（`src/eegstudio/viewer_core/viewport.py:78-100`）把一次滚轮/触控板事件翻译成动作，优先用精确的像素增量，没有时把 angleDelta 按“120 ＝ 一格 ＝ 15 像素”换算：

| 输入 | 动作 | 量 |
|---|---|---|
| Ctrl+滚轮（Windows 精密触控板的捏合也以此形式到达） | 时间缩放，锚点为指针 | `exp(dy × 0.01)` |
| Ctrl+Shift+滚轮 | 行高 | `exp(d × 0.01)` |
| Alt+滚轮 | 幅值增益 | `exp(d × 0.01)`；Windows 上 Qt 把 Alt+滚轮当水平滚轮送达，所以取 `dy or dx` |
| Shift+滚轮 | 时间平移 | 视窗的 `−d × 0.004` |
| 双指水平滑动 | 时间平移 | 同上 |
| 普通滚轮 | 通道行上下滚动 | `−dy` 像素，视图模型再乘 3（`src/eegstudio/viewer_core/viewmodel.py:393-394`） |

其余限制：窗格增益 `1e-3 … 1e3`（`src/eegstudio/viewer_core/viewport.py:136-138`）；单通道增益 0.05–50（`src/eegstudio/viewer_core/viewmodel.py:313-316`）；行高 18–400 像素，“自适应”时把所有行塞进窗口但不低于 18 像素，放不下就滚动（`src/eegstudio/viewer_core/viewmodel.py:47`、`276-292`）。键盘快捷键在 `src/eegstudio/ui/qml/Viewer.qml:25-48`（←/→ 平移 10 %，+/− 缩放，Home 全程，Ctrl+↑/↓ 行高，PageUp/PageDown 翻一屏行，`{ }` 上/下一个坏段等）。触控板手势没有在真实触控板上验证过（`docs/p0_findings.md` 第 20 节；`docs/p13_findings.md`、`docs/p15_findings.md`、`docs/p16_findings.md` 的“没做”里仍列为未验证），QML 里另有 `PinchHandler` 作为捏合的后备（`src/eegstudio/ui/qml/Viewer.qml:252-256`）。

**拖动做什么由打开的抽屉页签决定**（`docs/p13_findings.md` “按页签绑定的工具”）：`TAB_SCENES = {0: "bad", 1: "move", 2: "analysis", 3: "judge", 4: "move"}`（`src/eegstudio/ui/viewer_backend.py:46`）。每个页签默认是平移；坏道、分析、判读三页有开关（`ARMABLE`，`src/eegstudio/ui/viewer_backend.py:48`），“框选”时拖动选一段时间，“标起止”时第一次单击定起点、第二次单击定终点（`lineClick`，`src/eegstudio/ui/viewer_backend.py:499-520`）。`_apply_tool` 把页签与开关映射为 `browse / badbox / badlines / analysis / analysislines / annotate / lines`（`src/eegstudio/ui/viewer_backend.py:476-487`）。任何页签下，时间轴上拖动、Shift+拖动、Shift+滚轮和方向键都是平移。

**调整已判出的坏段**（`docs/p17_findings.md` 第 4 节）：坏段清单里点一行，这一段成为选区并居中（`selectBadGroup`，`src/eegstudio/ui/viewer_backend.py:539-551`）；两端把手可拖动（`dragSelectionEdge`，最短 0.05 s，`src/eegstudio/ui/viewer_backend.py:560-574`），也可输入钟点（`setSelectionTimes`，`src/eegstudio/ui/viewer_backend.py:587-600`）；“保存调整”把原各通道掩码记为 `dismiss`、在新起止上对同样的通道记 `add`，都是带操作者姓名的人工决定，从 S2 起生效（`applyBadAdjust`，`src/eegstudio/ui/viewer_backend.py:602-625`）。坏段清单按时间段合并各通道：任一通道的无效掩码重叠或相隔 ≤ 1 s 即并为一段（`bad_groups`，`src/eegstudio/viewer_core/quality_view.py:139-158`），测试项目 5019 行 → 331 段（`docs/p16_findings.md` 第 1 节）。

### 5.6 视图模型：窗格、模式、泳道

- **模式**：`single | split | overlay | diff`（`src/eegstudio/viewer_core/viewmodel.py:45`）。`_pane_specs` 决定每个窗格画哪些源：叠加是一个窗格两层，差值是“A”和“A − B”两个窗格（`src/eegstudio/viewer_core/viewmodel.py:752-760`）。差值按采样相减，两个阶段采样率不同时拒绝并说明；差值行按 `nanmedian` 居中，因为两步之差带着被去掉的直流（`src/eegstudio/viewer_core/viewmodel.py:832-840`）。
- **行与通道**：显示的行名来自导联（`_rows`，`src/eegstudio/viewer_core/viewmodel.py:420-433`），再按“文件顺序 / 临床顺序”排序并去掉隐藏、只保留独显的通道（`_visible`，`src/eegstudio/viewer_core/viewmodel.py:435-438`）。行中心 `(k + 0.5)·row_h − v_offset`（`src/eegstudio/viewer_core/viewmodel.py:794`）。
- **裁剪**：每条曲线限制在本行高的 ±0.45（`CLIP_ROWS = 0.9`），大伪迹不会穿过相邻通道（`src/eegstudio/viewer_core/viewmodel.py:44`、`554-555`）。
- **坏段显示**：`as_is`（原样）、`zero`（画成约 1.2 像素粗的基线）、`hide`（NaN，不画），只作用于硬掩码 `invalid / unknown`（`src/eegstudio/viewer_core/viewmodel.py:614-630`）。
- **标签泳道**：`LANES = ["bad", "doctor", "model", "manual"]`，最终事件画在人工泳道（`src/eegstudio/viewer_core/viewmodel.py:32-34`）；关掉的泳道，其标签在波形上也不画（`lane_of`，`src/eegstudio/viewer_core/viewmodel.py:672-675`）。`_label_geometry` 把标签换算成像素 `x / w`，医生标记的文字只能用到同泳道下一个标记为止；视野内医生标记多于 `MAX_THROUGH_MARKS = 60` 时，只有起点/终点类和选中的标记画穿过波形的竖线，其余只留在泳道里（`src/eegstudio/viewer_core/viewmodel.py:48-50`、`430-451`）。起点红 ▶、终点蓝 ◀，黑白打印也能区分（`src/eegstudio/viewer_core/viewmodel.py:36`、`38`）。
- **坏道泳道**（`bad_spans`）：任一通道被遮蔽的时间段（按状态并集），用 `union_spans`（`src/eegstudio/viewer_core/quality_view.py:175-181`）算一次后按掩码列表缓存，每帧只做一次向量比较（`src/eegstudio/viewer_core/viewmodel.py:678-723`）。
- **掩码来源**：S0/S1 显示第一轮质量掩码，其后显示处理后的掩码（可选加上提示性标记）（`_mask_source`，`src/eegstudio/viewer_core/viewmodel.py:654-662`）。

### 5.7 渲染性能

`docs/p13_findings.md` 的结论是：GPU 渲染不是瓶颈，时间花在 **Python 每帧重算** 和 **每帧重建大量 QML 元素** 上。对应的做法：

| 做法 | 位置 |
|---|---|
| 每个信号源的基线/幅值参考只算一次（原来每帧对 23 个记录的金字塔取中位数，约 114 ms/帧） | `_stats_cache`（`src/eegstudio/viewer_core/source.py:236-241`、`186-190`），`TimelineSource` 的 `_amp_cache` / `_base_cache`（`src/eegstudio/viewer_core/timeline.py:422-448`），视图模型的 `_amp_cache`（`src/eegstudio/viewer_core/viewmodel.py:440-464`） |
| 掩码一次转成数组表，帧里只比较数字；同一行同一状态、相距 ≤ 0.5 像素的矩形合并，最窄 1 像素 | `MaskTable`（`src/eegstudio/viewer_core/quality_view.py:57-84`），`merge_pixel_rects`（`src/eegstudio/viewer_core/quality_view.py:112-129`），表按掩码列表对象缓存（`src/eegstudio/viewer_core/viewmodel.py:632-636`） |
| 掩码画成少量几何节点：一个 `MaskItem`，每种状态一个节点，只画滚动后可见的行 | `MaskItem`（`src/eegstudio/ui/wave_item.py:97-152`），`_draw_masks`（`src/eegstudio/ui/viewer_backend.py:861-886`） |
| 视野内标签多于 `DENSE_LABELS = 40` 时画成两个 `MaskItem` 里的矩形（泳道小块、穿过波形的线），点击按位置找最近的（4 像素内）；选中的标签仍是 QML 元素，便于拖边界 | `src/eegstudio/ui/viewer_backend.py:52`、`636-685` |
| 概览条（掩码密度分 6 档不透明度、标签块、记录块）放进一个 `MaskItem`，只在内容签名变化时重建；每帧只动视窗框和光标 | `_draw_overview`（`src/eegstudio/ui/viewer_backend.py:782-809`）；密度向量化并缓存（`src/eegstudio/viewer_core/quality_view.py:87-109`、`src/eegstudio/viewer_core/viewmodel.py:889-895`） |
| 帧合并：同一轮事件循环里到达的输入只画一次（鼠标/滚轮每秒几百个事件） | `schedule`（`src/eegstudio/ui/viewer_backend.py:888-900`） |
| **只算屏幕上的行**（2026-12-05）：198 个触点按 18 像素一行有 3500 像素高，屏幕上只有 30–50 行；包络、顶点、行名只为视口内的行（上下各多 1 行）计算。每一行的顶点与算全部行时逐位相同（`tests/test_view_rows.py`）；各信号源的 `envelope` / `window` 接受 `rows`，只读这些行 | `src/eegstudio/viewer_core/viewmodel.py:49`、`:802`，`MinMaxPyramid.window(..., rows)`（`src/eegstudio/viewer_core/envelope.py:84`），`TimelineSource._part_rows` |
| **分片**（2026-12-05/07）：需要真实采样的视图（按需阶段、显示滤波、导联）不再每帧取样、滤波、建金字塔，也不在拖出范围时整段重算：只做新进入视图的片和前方的片，缺片时用已有的更粗数据顶上，见 5.3.1 | `src/eegstudio/viewer_core/display_window.py`；工作线程 `Pieces`（`src/eegstudio/ui/viewer_backend.py:73`） |
| 改窗口大小只画一帧（以前 4 个波形项的宽、高变化各触发一次完整重绘）；节点颜色只在变化时重设 | `src/eegstudio/ui/viewer_backend.py:224`，`src/eegstudio/ui/wave_item.py:83` |
| 掩码加标记的拼接列表按对象缓存，避免下游缓存每帧失效 | `src/eegstudio/viewer_core/viewmodel.py:659-662` |

`docs/p13_findings.md` 在真实工作文件夹（23 个记录、88.7 小时，1100×680 小窗，D3D11）测得每次输入事件主线程耗时中位数：

| 场景 | 之前 | 之后 |
|---|---|---|
| 单窗、整段，拖动 / 滚轮缩放 | 52 / 52 ms | 6.8 / 5.3 ms |
| 左右两窗、整段 | 74 / 81 ms | 14 / 14 ms |
| 叠加、整段 | 39 / 47 ms | 7 / 6 ms |
| 放大到 2 小时以内（单窗） | 22 / 21 ms | 3 / 3 ms |
| 放大到 30 秒（单窗） | 21 / 21 ms | 2 / 2 ms |

后续复测：`docs/p15_findings.md` 单窗整段拖动 7.0 ms、两窗 14.5 ms、叠加 7.2 ms、放大到 2 小时 2.3 ms；`docs/p16_findings.md` 分屏 2 小时拖动 6.8 ms（坏道泳道并集若不按掩码列表分别缓存，两窗来回重算会到 20 ms）；`docs/p17_findings.md` 在 1600×900 下单窗整段 8.3 ms、两窗 17–19 ms，这部分是 Python 按像素算包络的时间。更早的单记录数字（`docs/p3_findings.md`）：4 小时整段刷新中位数 15 ms、最大 16 ms；2000 Hz 的 sEEG 含头皮记录建状态 2.3 s、整段渲染 22 ms。

**sEEG（2026-12-05，`docs/p30_perf.md`）**：198 个触点、2000 Hz（开发集患者 1，5 个记录 2.68 小时；离屏、1500×900，`tools/seeg_perf.py`，从事件到空闲的中位数）。只算屏幕上的行和显示窗口之后：原始信号各跨度拖动 13–16 → 3–5 ms；按需阶段 ③ 60 s 拖动 350 → 3.9 ms、④ 60 s 96 → 3.7 ms；原始 60 s 开显示滤波拖动 954 → 3.8 ms；改窗口大小 251 → 21 ms。300 s 的按需阶段每拖一下仍要在工作线程里重算约 2–3 s（一次最多算 330 s，余量只剩 5 s；期间先画已有部分），“运行到此步”之后即时。金字塔缓存改为内存映射后，打开记录 3.0 → 0.36 s、EEG→sEEG 切换 1.6 → 0.45 s。EEG 支线（同批录制的 25 导头皮）普通拖动本来就是 2–3 ms，不变；开显示滤波后拖动 121 → 2.9 ms。

### 5.8 场景图节点：WaveItem 与 MaskItem

`WaveItem(QQuickItem)`（`src/eegstudio/ui/wave_item.py:16-93`）每个通道一个 `QSGGeometryNode`，几何为 `QSGGeometry.defaultAttributes_Point2D()`、绘制模式 `DrawTriangleStrip`，材质 `QSGFlatColorMaterial`（`src/eegstudio/ui/wave_item.py:34-44`）。`updatePaintNode` 用 `np.frombuffer(geo.vertexDataAsPoint2D(), ...)` 把 numpy 顶点直接写进 Qt 的顶点缓冲（零拷贝视图），然后 `markVertexDataDirty()` 并标 `DirtyGeometry | DirtyMaterial`（`src/eegstudio/ui/wave_item.py:72-89`）。这些规则来自 `docs/p0_findings.md` 第 3 节的实测：

- 用 0 个顶点创建的节点以后永远不会被画出（即使之后 allocate 并标脏），所以节点从不为空；
- 重新分配几何后必须调用 `markVertexDataDirty()`；
- 单节点不超过 65535 个顶点。

另外两条是后来修 bug 得出的（写在代码注释里）：整个生命周期只用**一个根节点**，通道数变少时多余的子节点“塌缩”成一点（所有顶点为 0，退化三角形不画），而不是返回新根——返回新根会把旧画面留在场景图里成为不随滚动缩放的“残影”（`src/eegstudio/ui/wave_item.py:46-52`、`55-66`、`82-84`）；隐藏的通道也以塌缩表示。

`MaskItem`（`src/eegstudio/ui/wave_item.py:97-152`）把同一状态（颜色）的所有矩形放进一个 `DrawTriangles` 节点，每个矩形 6 个顶点；每个状态最多 10000 个矩形（6 万个顶点，在 65535 以内，`src/eegstudio/ui/wave_item.py:114`）；没有矩形时放 6 个零顶点保持节点非空。材质对象必须由 Python 保留引用：从 `node.material()` 取回的包装是基类，没有 `setColor`，曾导致进程崩溃（`src/eegstudio/ui/wave_item.py:137`，`docs/p13_findings.md` “其他”）。`normalized` 模式下 x 与宽度是占条宽的比例，第 5 列是最小像素宽度，供概览条用（`src/eegstudio/ui/wave_item.py:106`、`108-111`）。两个类都用 `qmlRegisterType` 注册为 `EegStudio 1.0` 模块（`src/eegstudio/ui/wave_item.py:155-156`）。

### 5.9 仅显示的处理：滤波、导联、自动增益

这些变换**不写回任何数据**，状态栏标注“仅显示”“显示滤波（不写入数据）”（`src/eegstudio/viewer_core/viewmodel.py:911-911`）。

#### 5.9.1 显示滤波（零相位）

`DisplayFilter.apply`（`src/eegstudio/viewer_core/display.py:41-66`）：

- 高通、低通或带通：`scipy.signal.butter(order=4, ..., output="sos")` 设计 Butterworth 二阶节，`scipy.signal.sosfiltfilt` 前后各滤一次，相位为零、幅频响应为单次的平方（`src/eegstudio/viewer_core/display.py:48-57`）；
- 陷波：`scipy.signal.iirnotch(f, Q=30)`，用 `filtfilt` 零相位施加；勾选谐波时对奈奎斯特频率以下的所有倍频都陷波（`src/eegstudio/viewer_core/display.py:58-63`）；
- NaN 先置 0 滤波，再恢复为 NaN；样本太短（不足 filtfilt 的填充长度）时跳过该滤波；
- 预设（`FILTER_PRESETS`，`src/eegstudio/ui/viewer_backend.py:13-14`）：无、0.5–40 Hz、1–70 Hz、0.5–40 Hz＋50 Hz 陷波（含谐波）、仅 50 Hz 陷波。

零相位意味着用到了“未来”的采样，这正是它只能用于显示、不进入因果流水线的原因。为减小边缘效应，每片在两侧各多取 **10 s** 真实信号（`FILTER_MARGIN_S`，`src/eegstudio/viewer_core/display_window.py:37`）。以前取的是 `min(10 s, 跨度)`：2 s 的视图只有 2 s 上下文，0.5 Hz 高通在合成信号上偏差可达约 9 µV（`tests/test_display_window.py` 测得，与一分钟上下文的结果比较）；现在不论跨度都是 10 s，偏差 < 0.002 µV。开启高通时不再减显示基线（`src/eegstudio/viewer_core/viewmodel.py:500-505`）。

#### 5.9.2 导联

`montage_matrix(kind, names, exclude)` 返回一个 `(输出 × 输入)` 线性矩阵（`src/eegstudio/viewer_core/display.py:69-98`），`apply_montage` 做矩阵乘，任一输入为 NaN 时所有用到它的输出都为 NaN，绝不悄悄当 0（`src/eegstudio/viewer_core/display.py:101-108`）：

- `as_recorded`：单位阵；
- `average`：每个通道减去参与通道的均值（`I − 1/n` 作用在参与列上），参与通道＝当前通道减去 `exclude_from_average`，至少 2 个（`src/eegstudio/viewer_core/display.py:78-84`）。文档字符串提到“头皮类通道”，代码实际只按 `exclude` 排除；查看器的通道本身是处理用的头皮通道（`src/eegstudio/pipeline/session.py:48` 取 19 个核心头皮通道）；
- `bipolar`：双香蕉纵向双极 18 对，顺序与 `epilepsy2bids` 的 `BIPOLAR_DBANANA` 相同——左颞链 Fp1-F7、F7-T3、T3-T5、T5-O1，左旁矢状链 Fp1-F3、F3-C3、C3-P3、P3-O1，中线 Fz-Cz、Cz-Pz，右侧对称（代码里的实际顺序见 `src/eegstudio/viewer_core/display.py:13-15`）；两个电极都存在（不区分大小写）的对才生成；
- ICA 成分 / ICA 去除后：见 5.10.5。

**导联按窗格、按阶段。** 每个窗格各有一份导联和显示滤波（`ViewModel.pane_montage` / `pane_filter`）；窗格显示的来源有自己的“参考状态”（`SignalSource.reference`，`src/eegstudio/viewer_core/reference.py`）：`system`（系统参考）、`average`、`robust`、`bipolar`（行是电极对，不是电极）。哪些导联有意义由它决定（`allowed_montages`）：

| 窗格显示的信号 | 原样 | 平均参考 | 双极 | ICA |
|---|---|---|---|---|
| 系统参考（S1–S4，或保留参考时的 S5 以后） | ✓ | ✓ | ✓ | ✓ |
| 平均 / 稳健平均参考 | ✓ | ✗ | ✓ | ✓ |
| 双极（行是对） | ✓ | ✗ | ✗ | ✓ |

平均参考和稳健参考的信号仍可显示双极，因为共同参考在两个电极相减时被抵消，结果与系统参考下的双极相同。选了没有意义的导联会被拒绝并说明原因（`why_not`）；窗格换到另一个阶段时，不再适用的导联自动改回原样，并在状态栏后面提示（`_fix_montages`）。

“某次计算是为哪个窗格做的”（`ViewModel._ctx_pane`）是**每个线程各自一份**的：分析在后台线程里问某个窗格的行，同时窗口线程在渲染自己的窗格，共用一份会互相把对方改回去（测试在线程切换间隔极小时能稳定复现：渲染拿到错的行、甚至 `IndexError`）。

一个电极对来源的掩码仍是电极的：查看器按行名把电极掩码派生成对的掩码（`ViewModel._row_masks`、`pipeline/montage.py:pair_masks`，一对在任一电极被掩码处被掩码），所以双极导联（显示）和双极阶段都画得出掩码；分析里对的坏段比例取两个电极中较大的。

一个来源可以有自己的行：`ViewModel.base_names(src)` 在来源包含全部电极时是电极列表，否则是来源自己的行名（电极对）。行布局、自动增益参考（`_amp_reference`，电极对的参考幅值缺省时由两个电极的幅值相加）、基线、取样（`_samples_for`）和分析都按“窗格所显示的来源”取行，所以左右两窗行数可以不同；叠加和差值要求两个来源的行相同，否则窗格上只给出提示、不画。视图落在没有这个阶段结果的记录上时（没处理，或结果的参考与其他记录不同），窗格上给出提示而不是留一片空白（`SignalSource.has_data`）。多个记录拼成时间线时，`TimelineSource` 只保留与第一条同一参考状态的记录（旧结果的参考不同就当它没有），电极对取各记录共有的对。

分析工具使用当前窗格（`Analyzer.pane()`：分屏时是最后点击的窗格，其他布局是窗格 0）的导联（参考改变频谱），但**不用**显示滤波（否则分析的是滤波器而不是信号）（`src/eegstudio/viewer_core/analysis_view.py:1-6`）。

#### 5.9.3 自动增益与基线

幅值参考按通道计算，来自最粗一层金字塔（`coarse_stats`，`src/eegstudio/viewer_core/source.py:196-201`）：

- 基线 `b = median((lo + hi) / 2)`（各块中点的中位数）；
- 偏离 `e = max(|lo − b|, |hi − b|)`（每块）；
- 稳健幅值 `A = max(2.5 × median(e), 1 µV)`。

用中位数而不是分位数，是因为第一版用全程 98 分位数时被少数伪迹和直流偏移拉大，曲线被压扁（`docs/p3_findings.md` “显示规则”第 1 条）。

视图模型（`_amp_reference`，`src/eegstudio/viewer_core/viewmodel.py:440-464`）取第一个能给出幅值的信号源（单记录状态里通常是 S0 原始）作为所有窗格共用的参考；导联变换后参考为 `max(|M| @ A, 1)`；“自动增益”（默认关闭，`ViewModel.gain_mode` 默认 `"fixed"`）关掉时固定 100 µV；ICA 成分固定 25 µV（成分按每标准差 10 µV 显示）。每行像素/µV：

`px_per_uv = 0.45 × row_h / A × 窗格增益 × 通道增益`（`src/eegstudio/viewer_core/viewmodel.py:877`）

即稳健幅值的信号恰好到达半行高的 0.45 倍，再被 ±0.45 行裁剪。显示前减去基线（仅显示；开高通时不减），差值窗格按行中位数居中。

### 5.10 分析工具

#### 5.10.1 选区与数据

`Analyzer.span()`：有框选用框选，否则用当前窗格的视图；长度须在 `MIN_SECONDS = 2 s` 到 `MAX_SECONDS = 300 s` 之间（`src/eegstudio/viewer_core/analysis_view.py:27-40`、`src/eegstudio/viewer_core/analysis.py:18-19`）。单窗分析一个源，分屏/叠加时 A、B 各用自己的阶段（`keys`，`src/eegstudio/viewer_core/analysis_view.py:54-57`）。被硬掩码覆盖超过 20 % 的通道不计入平均并在页内列出；导联变换后，派生行的坏比例取其输入通道中最坏的一个（`src/eegstudio/viewer_core/analysis_view.py:68-76`、`69-71`，`src/eegstudio/viewer_core/analysis.py:153-169`）。结果按（源、起止、导联、排除通道、通道、参数）缓存 32 项（`src/eegstudio/viewer_core/analysis_view.py:83-112`）。

#### 5.10.2 Welch 功率谱与时频图

| 参数 | 值 | 位置 |
|---|---|---|
| 窗 | Hann | `src/eegstudio/viewer_core/analysis.py:59` |
| 段长 | `window_s`，默认 2 s，界面可选 1/2/4/8 s（允许 0.25–30 s）；`nperseg = max(round(window_s·fs), 8)` | `src/eegstudio/viewer_core/analysis.py:29`、`36-37`、`49-51`，`src/eegstudio/ui/analysis_backend.py:17` |
| 重叠 | 50 %（允许 0–0.95） | `src/eegstudio/viewer_core/analysis.py:30` |
| 去趋势 | 每段减均值（`detrend="constant"`） | `src/eegstudio/viewer_core/analysis.py:59` |
| 标度 | 单边功率谱密度 µV²/Hz（`scaling="density"`） | 同上 |
| 频率上限 | 默认 70 Hz，界面可选 40/70/100 Hz，不超过奈奎斯特频率 | `src/eegstudio/viewer_core/analysis.py:31`、`40-41`，`src/eegstudio/ui/analysis_backend.py:18` |

`welch_psd` 直接调 `scipy.signal.welch`（`src/eegstudio/viewer_core/analysis.py:54-61`）；时频图 `spectrogram` 用同样参数调 `scipy.signal.spectrogram(mode="psd")`（`src/eegstudio/viewer_core/analysis.py:64-71`），多通道时对各通道的时频功率取平均。分贝为 `10·log10(max(P, 1e-12))`，参考 1 µV²（`src/eegstudio/viewer_core/analysis.py:74-75`）。时频图色阶按 3–99.5 分位数自动取，用类 viridis 的五点色带（`src/eegstudio/viewer_core/analysis.py:222-250`）。`docs/p4_findings.md` 的验收：PSD 与手写 numpy Welch 逐点相等（rtol 1e-9），20 µV 正弦的 α 带功率 200 µV²（±2 %），Parseval 积分＝方差（±3 %），时频图与 `scipy.signal.spectrogram` 完全相同。

#### 5.10.3 频带功率与其他指标

- 频带（`BANDS`，`src/eegstudio/viewer_core/analysis.py:17`）：δ 0.5–4、θ 4–8、α 8–13、β 13–30、γ 30–70 Hz。
- 频带功率＝`lo ≤ f < hi` 的各频点 PSD 之和 × 频点间隔，单位 µV²，表中以 dB 显示（`band_powers`，`src/eegstudio/viewer_core/analysis.py:78-82`）。
- 工频占比：50 Hz 及其倍频 ±1 Hz 内的功率 / 1 Hz 以上到上限的总功率（`line_ratio`，`src/eegstudio/viewer_core/analysis.py:85-97`）。
- RMS：去均值后的均方根（`src/eegstudio/viewer_core/analysis.py:100-102`）。
- A/B 对比：表中给 B − A（频带为 dB 差，RMS 与工频占比为绝对差）（`src/eegstudio/viewer_core/analysis.py:133-150`）；两侧采样率不同时各在自己的频率轴上比较并注明。

#### 5.10.4 全程频谱概览

`spectrum_overview`（`src/eegstudio/viewer_core/analysis.py:189-213`）把记录分成 `bins = 400` 段，每段取一段 `excerpt_s = 8 s` 的摘录（段太短时缩到段长，但不少于 2 s）算 Welch PSD，对有效通道（全有限且标准差 > 1e-6）的 PSD 取平均，再算五个频带的 dB；输出 `(5, 400)`。代码里摘录居中放在每段中间（`t0 = i·edge + (edge − ex)/2`，`src/eegstudio/viewer_core/analysis.py:203`；文档字符串写的是“段首”，以代码为准）。显示时每个频带按自己的 5–98 分位数归一化，所以看到的是每个频带自身的起伏（`src/eegstudio/viewer_core/analysis.py:253-259`）。它是“概览，不是连续测量”。只对有金字塔的源（原始或最终）可用，按需计算的中间步骤太慢会被拒绝；结果按“源 + 时长 + 采样率 + 参数 + 内容指纹（通道名、稳健幅值、基线）”缓存为 `.npy`，重新处理后不会误用旧概览（`src/eegstudio/viewer_core/analysis_view.py:115-139`、`src/eegstudio/viewer_core/analysis.py:216-218`）。`docs/p4_findings.md`：真实 4 小时记录首次 0.4 s，从缓存读 0.02 s。

#### 5.10.5 仅显示的 ICA

`ica.py` 实现的是**对称 FastICA，非线性 tanh**（即 log cosh 对比函数），在 PCA 白化后的数据上运行（模块文档字符串，`src/eegstudio/viewer_core/ica.py:1-10`）：

- 拟合数据：选区内的样本；被掩码超过 20 % 的通道置为 NaN（`src/eegstudio/ui/analysis_backend.py:150-159`）；全有限且标准差 > 1e-6 的通道才参与，至少 4 个；至少 20 s（`src/eegstudio/viewer_core/ica.py:30`、`106-112`）。
- 预处理：4 阶 Butterworth 带通 1–40 Hz（`sosfiltfilt`），去均值；得到的矩阵可作用于未滤波的数据（`src/eegstudio/viewer_core/ica.py:21`、`114-117`）。
- 白化 `_whiten`：协方差 `np.linalg.eigh`，丢掉相对特征值 ≤ 1e-6 的方向，并只保留累计 99.99 % 方差的方向——用于处理平均参考或置零通道造成的秩亏（`src/eegstudio/viewer_core/ica.py:74-86`）。
- 迭代 `fastica`：随机正交初值（`seed=0`，QR 分解），每步 `W ← E[g(Wz) zᵀ] − E[g′(Wz)] W`，`g = tanh`，然后用 SVD 做对称去相关 `(W Wᵀ)^(−1/2) W`；收敛判据 `max | |diag(W_new W_oldᵀ)| − 1 | < 1e-5`，最多 250 次；未收敛时 `converged=False` 并在界面显示（`src/eegstudio/viewer_core/ica.py:89-105`）。
- 后处理：按各成分在头皮上的方差排序；符号约定为最大权重为正；成分单位方差（显示为每标准差 10 µV）；未参与的通道权重为 0，去除成分时原样通过（`src/eegstudio/viewer_core/ica.py:129-141`、`25`、`55-57`）。去除后的矩阵为 `I − A_r U_r`（`clean_matrix`，`src/eegstudio/viewer_core/ica.py:65-71`），作为一个“导联”施加。
- **行是电极对时**（拟合在一个双极阶段的信号上）：模型的行名就是对名，只能铺到那个阶段（行不同的窗格选 ICA 会被拒绝并说明）。头皮图需要电极位置，对没有位置，画一张灰图（`topo_rgb`）；成分提示里的额区/颞区占比按“对里任一电极属于该区”算（`_in_region`），所以眼动仍然看得出；界面消息里会写“行是电极对：没有头皮图”。
- 成分提示（`_describe`，`src/eegstudio/viewer_core/ica.py:151-183`）：基于 Welch 频谱各频段占比、额区/颞区权重占比和峭度（`scipy.stats.kurtosis`，默认为超额峭度）的粗规则——48–52 Hz 占比 > 0.15 为“疑似工频”，额区 > 0.55 且 0.5–4 Hz > 0.35 为“疑似眼动”，20–45 Hz > 0.45 且（颞区 > 0.4 或 > 0.7）为“疑似肌电”，峭度 > 30 为“疑似脉冲/心电”，其余“脑电样”。头皮图用标准 10-20 位置的反距离加权插值（权重 `1/(d²+0.02)^1.5`）、蓝-白-红对称色带（`src/eegstudio/viewer_core/ica.py:187-215`）。

局限（代码与文档字符串明确写出）：

- **回顾性**：用的是整段选区，包括未来的采样；
- 模型只在内存里（`ViewModel.ica`），**从不写入数据**，不参与预处理流水线，换状态即失效；
- 只在选区上拟合，换一段数据成分会变；`seed=0` 使结果可重复，但不保证全局最优；
- 提示只是粗规则，需要人看波形和头皮图确认；
- 时间线上选区必须在一条记录内（`record_only("ICA")`，`src/eegstudio/ui/analysis_backend.py:131-133`）。

### 5.11 显卡选择

`docs/p0_findings.md` 第 3 节在开发机上测得：D3D11 / D3D12 / Vulkan 后端连一个纯 QML 动画都被限制在 12.6–19 帧/秒，OpenGL 为 62.5 帧/秒，波形项 40–49 帧/秒（64 通道 × 1400 像素、约 18 万顶点）。但 OpenGL 正是导致整个屏幕变绿那次事件时的配置（第 7 节），之后所有窗口检查都用 D3D11。`docs/p15_findings.md` 第 6 节发现 Qt 默认选中的是 AMD 核显（D3D11 适配器 0），RTX 5080 是适配器 1。

`src/eegstudio/ui/gpu.py` 的做法：

- `adapters()` 用 ctypes 调 `dxgi.dll` 的 `CreateDXGIFactory1`，按虚表槽位调用 `IDXGIFactory1::EnumAdapters1`（槽 12）和 `IDXGIAdapter1::GetDesc1`（槽 10），用完 `Release`（槽 2）（`src/eegstudio/ui/gpu.py:35`、`45-69`）。枚举顺序与 Qt 的 D3D11 适配器编号相同，所以编号可以直接用作 `QT_D3D_ADAPTER_INDEX`。
- 分类：`DXGI_ADAPTER_FLAG_SOFTWARE`（Flags 位 2）或厂商 0x1414（Microsoft）为软件渲染；厂商 0x10DE（NVIDIA），或专用显存 ≥ 2048 MB 且为最大者，为独显；其余为核显（`src/eegstudio/ui/gpu.py:63`、`70-73`）。`unique()` 去掉 DXGI 重复列出的同一块卡和软件渲染器（`src/eegstudio/ui/gpu.py:77-85`）。
- `pick(choice)`：“auto”＝第一个独显，没有则第一个硬件适配器；数字＝该编号（`src/eegstudio/ui/gpu.py:105-112`）。
- `apply()` 在建第一个窗口之前调用（`src/eegstudio/ui/app.py:202-202`）：用户在环境里设了 `QT_D3D_ADAPTER_INDEX` 时以它为准；否则把 `QSG_RHI_BACKEND` 缺省设为 `d3d11`，并把选中的编号写进 `QT_D3D_ADAPTER_INDEX`（`src/eegstudio/ui/gpu.py:115-129`）。选择保存在 `~/.eegstudio/settings.json`，在“① 记录”页选，**下次启动生效**；命令行 `eegstudio app --gpu auto|编号`（`src/eegstudio/cli.py:404`）。

实测（`docs/p17_findings.md` 第 1 节，88.7 小时整段、1600×900、左右两窗、每 16 ms 一次拖动，`QSG_RENDER_TIMING`）：独显每秒呈现 20 帧，核显 14 帧；渲染线程每帧都只用 1–2 ms，差别在呈现上；主线程每次输入的处理两者相同（单窗整段 8.3 ms，两窗 17–19 ms）。默认选独显。呈现帧率仍受这台机器 D3D 呈现的限制，原因（是否与虚拟显示驱动有关）尚未确定（`docs/p0_findings.md` 第 3 节）。

### 5.12 用到的库与函数

| 库 | 函数 / 类 | 用途 | 位置 |
|---|---|---|---|
| numpy | `reshape(...).min/max(axis=2)`、`np.pad(mode="edge")` | 金字塔逐块极值 | `src/eegstudio/viewer_core/envelope.py:53-55`、`59-64` |
| numpy | `np.minimum.reduceat` / `np.maximum.reduceat` | 每像素列的块极值 | `src/eegstudio/viewer_core/envelope.py:121-122` |
| numpy | `np.maximum.accumulate`、`np.maximum.reduceat`、`np.lexsort` | 掩码矩形的向量化合并 | `src/eegstudio/viewer_core/quality_view.py:118-127` |
| numpy | `np.lib.format.open_memmap`、`np.load(mmap_mode="r")` | 通道子集的计数缓存、内存映射读取 | `src/eegstudio/viewer_core/source.py:287-293` |
| numpy | `np.savez` / `np.load` | 金字塔与阶段包络的磁盘缓存 | `src/eegstudio/viewer_core/source.py:62-79`、`298-304` |
| numpy | `np.fmin` / `np.fmax` | 多记录包络合并（忽略 NaN） | `src/eegstudio/viewer_core/timeline.py:352-352` |
| numpy | `np.linalg.eigh`、`np.linalg.svd`、`np.linalg.qr` | ICA 白化、对称去相关、初值 | `src/eegstudio/viewer_core/ica.py:77`、`87`、`93` |
| scipy.signal | `butter(output="sos")`、`sosfiltfilt` | 显示滤波（零相位） | `src/eegstudio/viewer_core/display.py:49-57` |
| scipy.signal | `iirnotch`、`filtfilt` | 显示陷波 | `src/eegstudio/viewer_core/display.py:61-63` |
| scipy.signal | `welch` | 选区 PSD、ICA 成分频谱 | `src/eegstudio/viewer_core/analysis.py:59`、`src/eegstudio/viewer_core/ica.py:154` |
| scipy.signal | `spectrogram` | 时频图 | `src/eegstudio/viewer_core/analysis.py:69` |
| scipy.signal | `butter`、`sosfiltfilt` | ICA 拟合前 1–40 Hz 带通 | `src/eegstudio/viewer_core/ica.py:121-122` |
| scipy.stats | `kurtosis` | ICA 成分峭度 | `src/eegstudio/viewer_core/ica.py:17`、`137` |
| hashlib | `sha1` | 金字塔缓存键、概览指纹 | `src/eegstudio/viewer_core/source.py:269`、`src/eegstudio/viewer_core/analysis_view.py:119-122` |
| PyQt6.QtQuick | `QQuickItem`、`QSGGeometryNode`、`QSGGeometry`、`QSGFlatColorMaterial`、`QSGNode` | 自绘几何节点 | `src/eegstudio/ui/wave_item.py:11` |
| PyQt6.QtQuick | `QSGGeometry.defaultAttributes_Point2D`、`DrawingMode.DrawTriangleStrip` / `DrawTriangles`、`vertexDataAsPoint2D`、`allocate`、`markVertexDataDirty` | 顶点缓冲 | `src/eegstudio/ui/wave_item.py:36-37`、`71-79`、`126-142` |
| PyQt6.QtQml | `qmlRegisterType` | 注册 `WaveItem` / `MaskItem` | `src/eegstudio/ui/wave_item.py:155-156` |
| PyQt6.QtCore | `QThreadPool`、`QRunnable`、`QTimer.singleShot`、`pyqtProperty`、`pyqtSlot`、`pyqtSignal` | 工作线程、帧合并、QML 绑定 | `src/eegstudio/ui/viewer_backend.py:8`、`55-65`、`101-102`、`719` |
| ctypes | `WinDLL("dxgi")`、`WINFUNCTYPE`（COM 虚表调用） | 枚举 D3D 适配器 | `src/eegstudio/ui/gpu.py:38-67` |

### 5.13 关键代码摘录

**摘录 1：像素列的取值（稀疏分支与 reduceat）。**

src/eegstudio/viewer_core/envelope.py:95-126
```
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        n_ch = self.channels if rows is None else len(sel)
        s0, s1 = t0 * self.fs, t1 * self.fs
        per_px = (s1 - s0) / px
        block, lo_all, hi_all = self._pick_level(per_px)
        out_lo = np.full((n_ch, px), np.nan, np.float32)
        out_hi = np.full((n_ch, px), np.nan, np.float32)
        edges = s0 + per_px * np.arange(px + 1)  # sample position of every column edge
        cols = np.flatnonzero((edges[1:] > 0) & (edges[:-1] < self.samples))  # columns that touch the recording
        if len(cols) == 0 or n_ch == 0:
            return out_lo, out_hi
        scale = None if self.scale is None else self.scale[sel]
        if block == 1 and per_px < SPARSE_SAMPLES_PER_PX:
            lo_cols, hi_cols = self._sparse(lo_all, edges, cols, sel, scale)
            out_lo[:, cols], out_hi[:, cols] = lo_cols, hi_cols
            return out_lo, out_hi
        m = lo_all.shape[1]
        a = np.clip(np.floor(edges[cols] / block).astype(np.int64), 0, m - 1)  # first block of each column
        b = np.clip(np.ceil(edges[cols + 1] / block).astype(np.int64), 1, m)  # one past the last block
        b = np.maximum(b, a + 1)
        base = int(a[0])
        seg_lo, seg_hi = lo_all[sel, base:int(b.max())], hi_all[sel, base:int(b.max())]
        rel = a - base
        # reduceat covers [a_i, a_{i+1}) (and [a_last, end)); the column's own end block b_i-1 can lie one block
        # beyond that, so fold it in explicitly. Equal consecutive starts give the single block, which is correct.
        last_block = b - base - 1
        lo_cols = np.minimum(np.minimum.reduceat(seg_lo, rel, axis=1), seg_lo[:, last_block]).astype(np.float32)
        hi_cols = np.maximum(np.maximum.reduceat(seg_hi, rel, axis=1), seg_hi[:, last_block]).astype(np.float32)
        if scale is not None:
            lo_cols, hi_cols = lo_cols * scale, hi_cols * scale
        out_lo[:, cols], out_hi[:, cols] = lo_cols, hi_cols
        return out_lo, out_hi
```

**摘录 2：采样点级显示——相邻采样之间按直线插值。**

src/eegstudio/viewer_core/envelope.py:133-160
```
        last = self.samples - 1
        e_l = np.clip(edges[cols], 0.0, last)
        e_r = np.clip(edges[cols + 1], 0.0, last)
        k0, k1 = int(np.floor(e_l[0])), min(last, int(np.ceil(e_r[-1])) + 1)
        x = np.asarray(data[sel, k0:k1 + 1], np.float32)
        if scale is not None:
            x = x * scale
        n = x.shape[1] - 1

        def at(e):
            i = np.clip(np.floor(e).astype(np.int64) - k0, 0, n)
            j = np.minimum(i + 1, n)
            f = (e - k0 - i).astype(np.float32)
            return x[:, i] + f * (x[:, j] - x[:, i])

        a, b = at(e_l), at(e_r)
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        first = np.ceil(e_l).astype(np.int64)
        stop = np.floor(e_r).astype(np.int64)
        for j in range(int(np.ceil(SPARSE_SAMPLES_PER_PX)) + 1):
            k = first + j
            inside = k <= stop
            if not inside.any():
                break
            v = x[:, np.clip(k - k0, 0, n)]
            lo = np.where(inside, np.minimum(lo, v), lo)
            hi = np.where(inside, np.maximum(hi, v), hi)
        return lo.astype(np.float32), hi.astype(np.float32)
```

**摘录 3：三角带顶点与 1 像素最小线宽。**

src/eegstudio/viewer_core/envelope.py:174-198
```
    ch, px = lo.shape
    n = 2 * px + 2
    if n > MAX_STRIP_VERTICES:
        raise ValueError(f"{n} vertices per channel exceeds the Qt limit of {MAX_STRIP_VERTICES}; use fewer columns")
    if hi.shape != lo.shape:
        raise ValueError("lo and hi must have the same shape")
    centre = np.asarray(centre_px, np.float32).reshape(-1, 1)
    scale = np.asarray(px_per_unit, np.float32).reshape(-1, 1) if np.ndim(px_per_unit) else np.float32(px_per_unit)
    xs = np.linspace(0, width_px, px, dtype=np.float32) if px > 1 else np.zeros(1, np.float32)
    out = np.empty((ch, n, 2), np.float32)
    out[:, 1:-1:2, 0] = xs
    out[:, 2:-1:2, 0] = xs
    ok = np.isfinite(hi) & np.isfinite(lo)
    y_hi = np.where(ok, centre - hi * scale, centre)
    y_lo = np.where(ok, centre - lo * scale, centre)
    thin = ok & ((y_lo - y_hi) < MIN_LINE_PX)
    if thin.any():  # (columns without data stay collapsed: nothing is drawn there)
        mid = (y_lo + y_hi) / 2
        y_hi = np.where(thin, mid - MIN_LINE_PX / 2, y_hi)
        y_lo = np.where(thin, mid + MIN_LINE_PX / 2, y_lo)
    out[:, 1:-1:2, 1] = y_hi
    out[:, 2:-1:2, 1] = y_lo
    out[:, 0] = out[:, 1]
    out[:, -1] = out[:, -2]
    return out
```

**摘录 4：自动增益的稳健幅值与基线。**

src/eegstudio/viewer_core/source.py:196-201
```
def coarse_stats(lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(baseline, robust amplitude) per channel from coarse min/max blocks (uV, float)."""
    lo, hi = lo.astype(np.float32), hi.astype(np.float32)
    base = np.median((lo + hi) / 2, axis=1)
    ext = np.maximum(np.abs(lo - base[:, None]), np.abs(hi - base[:, None]))
    return base.astype(np.float32), np.maximum(2.5 * np.median(ext, axis=1), 1.0).astype(np.float32)
```

**摘录 5：一层曲线——增益、基线、坏段显示、裁剪、顶点。**

src/eegstudio/viewer_core/viewmodel.py:872-887
```
    def _layer(self, lo_v, hi_v, drawn, on, n_shown, width, ref, pane, key, color, centres, rect_masks, names, baseline=None):
        """The vertices of the rows drawn: ``lo_v``/``hi_v`` and ``baseline`` are those rows' (display rows ``drawn``, at the places ``on`` among the ``n_shown`` rows
        shown). The layer's ``rows`` says for every vertex row its place among the rows shown (``PaneRender.rows``)."""
        row_h = self._row_h
        gain = self.split.gain["left" if pane == 0 else "right"]
        px_per_uv = np.array([row_h * 0.45 / ref[i] * gain * self.channel_gain.get(names[i], 1.0) for i in drawn], np.float32)
        if baseline is not None:
            b = np.asarray(baseline, np.float32)[:, None]
            lo_v, hi_v = lo_v - b, hi_v - b
        where = np.full(n_shown, -1, np.int64)
        where[on] = np.arange(len(on))
        lo_v, hi_v = self._apply_bad_display(lo_v, hi_v, rect_masks, lo_v.shape[1], px_per_uv, where)
        lim = (CLIP_ROWS * row_h / 2 / np.maximum(px_per_uv, 1e-12))[:, None]  # a spike must not run through the neighbouring rows
        lo_v, hi_v = np.clip(lo_v, -lim, lim), np.clip(hi_v, -lim, lim)
        verts = strip_vertices(lo_v, hi_v, width, np.array([centres[k] for k in on], np.float32), px_per_uv)
        return dict(key=key, vertices=verts, color=color, rows=list(on))
```

**摘录 6：时间线的段偏移与间隔上限。**

src/eegstudio/viewer_core/timeline.py:74-92
```
    def build(cls, items: list[tuple[str, str, float]], gap_cap: float = GAP_CAP) -> "Timeline":
        """``items``: (record id, local start time, duration in s). Ordered by start time (records without one keep their given order, at the end)."""
        order = sorted(range(len(items)), key=lambda i: (items[i][1] == "", items[i][1], i))
        segs, gaps, overlaps = [], [], []
        for i in order:
            rid, start, dur = items[i]
            offset = 0.0
            if segs:
                prev = segs[-1]
                a, b = _dt(prev.start), _dt(start)
                real = None if a is None or b is None else (b - a).total_seconds() - prev.duration
                vis = gap_cap if real is None else min(max(real, 0.0), gap_cap)
                if real is not None and real < 0:
                    overlaps.append((prev.id, rid, -real))
                if vis > 0:
                    gaps.append(Gap(prev.end, prev.end + vis, real))
                offset = prev.end + vis
            segs.append(Segment(rid, start, float(dur), offset))
        return cls(segs, gaps, overlaps)
```

**摘录 7：帧合并。**

src/eegstudio/ui/viewer_backend.py:888-900
```
    def schedule(self) -> None:
        """Ask for a frame. Input arrives faster than frames can be shown (a wheel or a mouse sends hundreds of events a second): everything that comes before the
        event loop gets to run is drawn once. Without a window (tests) it draws at once."""
        if not self.items:
            self.refresh()
            return
        if not self._scheduled:
            self._scheduled = True
            QTimer.singleShot(0, self._scheduled_refresh)

    def _scheduled_refresh(self) -> None:
        self._scheduled = False
        self.refresh()
```

**摘录 8：每通道一个几何节点，零拷贝写顶点，一个根节点用到底。**

src/eegstudio/ui/wave_item.py:65-93
```
        # ONE root for the life of the item. A different root returned for a different channel count used to leave the old one in the scene graph: the
        # picture of the first state (25 channels) stayed under the next state (19 channels) and could be neither scrolled nor scaled.
        if old is None:
            self._node_colors = {}  # (a new scene graph: new materials)
        root = old if old is not None else QSGNode()
        while root.childCount() < channels:
            root.appendChildNode(self._new_node(per))
        child = root.firstChild()
        for i in range(channels):
            geo = child.geometry()
            if geo.vertexCount() != per:
                geo.allocate(per)
            if i in self.hidden:  # collapse a hidden channel into a single degenerate point
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = 0
            else:
                np.frombuffer(geo.vertexDataAsPoint2D(), dtype=np.float32).reshape(-1, 2)[:] = self.verts[i]
            geo.markVertexDataDirty()
            color = self._color(i)
            if self._node_colors.get(i) != color.rgba():  # (a material re-set every frame costs the render thread a state change per channel)
                child.material().setColor(color)
                self._node_colors[i] = color.rgba()
                child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry | QSGNode.DirtyStateBit.DirtyMaterial)
            else:
                child.markDirty(QSGNode.DirtyStateBit.DirtyGeometry)
            child = child.nextSibling()
        while child is not None:  # nodes left over from a state with more channels
            self._collapse(child)
            child = child.nextSibling()
        return root
```

**摘录 9：零相位显示滤波。**

src/eegstudio/viewer_core/display.py:41-66
```
    def apply(self, x: np.ndarray, fs: float) -> np.ndarray:
        """Zero-phase filtered copy (channels, samples); NaN stays NaN. Callers should load a margin around the shown span."""
        if not self.active:
            return x
        self.validate(fs)
        nan = ~np.isfinite(x)
        y = np.where(nan, 0.0, x).astype(np.float64)
        if self.highpass and self.lowpass:
            sos = signal.butter(self.order, [self.highpass, self.lowpass], "bandpass", fs=fs, output="sos")
        elif self.highpass:
            sos = signal.butter(self.order, self.highpass, "highpass", fs=fs, output="sos")
        elif self.lowpass:
            sos = signal.butter(self.order, self.lowpass, "lowpass", fs=fs, output="sos")
        else:
            sos = None
        if sos is not None and y.shape[1] > 3 * (2 * len(sos) + 1):
            y = signal.sosfiltfilt(sos, y, axis=1)
        if self.notch:
            freqs = [self.notch * k for k in range(1, int((fs / 2 - 1e-9) // self.notch) + 1)] if self.harmonics else [self.notch]
            for f in freqs:
                b, a = signal.iirnotch(f, 30.0, fs=fs)
                if y.shape[1] > 3 * max(len(a), len(b)):
                    y = signal.filtfilt(b, a, y, axis=1)
        y = y.astype(np.float32)
        y[nan] = np.nan
        return y
```

**摘录 10：对称 FastICA（tanh）。**

src/eegstudio/viewer_core/ica.py:89-105
```
def fastica(z: np.ndarray, seed: int = 0, max_iter: int = 250, tol: float = 1e-5) -> tuple[np.ndarray, int, bool]:
    """Symmetric FastICA (tanh) on whitened data z (K, n); returns the rotation W (K, K) with components W @ z, iterations used, converged flag."""
    k, n = z.shape
    rng = np.random.default_rng(seed)
    w = np.linalg.qr(rng.normal(size=(k, k)))[0]
    for it in range(1, max_iter + 1):
        y = w @ z
        g = np.tanh(y)
        gp = 1.0 - g ** 2
        w_new = g @ z.T / n - gp.mean(axis=1)[:, None] * w
        u, _, vt = np.linalg.svd(w_new)  # symmetric decorrelation: (W W^T)^(-1/2) W
        w_new = u @ vt
        delta = np.max(np.abs(np.abs(np.sum(w_new * w, axis=1)) - 1.0))
        w = w_new
        if delta < tol:
            return w, it, True
    return w, max_iter, False
```

### 5.14 参考文献

- Welch, P. D. (1967). The use of fast Fourier transform for the estimation of power spectra: A method based on time averaging over short, modified periodograms. IEEE Transactions on Audio and Electroacoustics, 15(2), 70–73.（`welch_psd`、`spectrogram` 所用方法）
- Hyvärinen, A. (1999). Fast and robust fixed-point algorithms for independent component analysis. IEEE Transactions on Neural Networks, 10(3), 626–634.（对称 FastICA、tanh / log cosh 对比函数、对称去相关；`ica.py` 所用算法）
- Hyvärinen, A., & Oja, E. (2000). Independent component analysis: algorithms and applications. Neural Networks, 13(4–5), 411–430.（PCA 白化与 FastICA 的综述）
- Butterworth, S. (1930). On the theory of filter amplifiers. Experimental Wireless and the Wireless Engineer, 7, 536–541.（显示滤波和 ICA 前带通所用的 Butterworth 滤波器）
- Jasper, H. H. (1958). The ten-twenty electrode system of the International Federation. Electroencephalography and Clinical Neurophysiology, 10, 371–375.（10-20 电极命名；临床排序、双香蕉导联、ICA 头皮图位置）
- Acharya, J. N., Hani, A. J., Thirumala, P. D., & Tsuchida, T. N. (2016). American Clinical Neurophysiology Society Guideline 3: A proposal for standard montages to be used in clinical EEG. Journal of Clinical Neurophysiology, 33(4), 312–316.（纵向双极“双香蕉”导联的惯例；指南编号与页码（未核实）。代码中的 18 对与顺序依据的是 `epilepsy2bids` 的 `BIPOLAR_DBANANA`，见 `src/eegstudio/viewer_core/display.py:13`）
- Shepard, D. (1968). A two-dimensional interpolation function for irregularly-spaced data. Proceedings of the 1968 ACM National Conference, 517–524.（反距离加权插值；`topo_rgb` 的权重指数与平滑常数是本项目自定的）
- Jugel, U., Jerzak, Z., Hackenbroich, G., & Markl, V. (2014). M4: A visualization-oriented time series data aggregation. Proceedings of the VLDB Endowment, 7(10), 797–808.（按像素列取最小/最大值的相关方法；本项目代码未引用，仅供对照）
- Virtanen, P., et al. (2020). SciPy 1.0: fundamental algorithms for scientific computing in Python. Nature Methods, 17, 261–272.（`scipy.signal.welch / spectrogram / butter / sosfiltfilt / iirnotch / filtfilt`）
- Harris, C. R., et al. (2020). Array programming with NumPy. Nature, 585, 357–362.
- Qt 文档：Qt Quick Scene Graph（https://doc.qt.io/qt-6/qtquick-visualcanvas-scenegraph.html）、`QSGGeometry`（https://doc.qt.io/qt-6/qsggeometry.html）、`QQuickItem::updatePaintNode`（https://doc.qt.io/qt-6/qquickitem.html）。单节点 65535 顶点截断与“0 顶点节点永不绘制”是本项目在 PyQt6 6.11 上的实测（`docs/p0_findings.md` 第 3 节），其在 Qt 文档中的出处（未核实）。
- Qt 环境变量 `QSG_RHI_BACKEND`、`QT_D3D_ADAPTER_INDEX`、`QSG_RENDER_TIMING` 的说明见 Qt 6 文档的场景图 / RHI 相关页面（具体页面（未核实））。
- Microsoft DXGI 文档：`CreateDXGIFactory1`、`IDXGIFactory1::EnumAdapters1`、`IDXGIAdapter1::GetDesc1`、`DXGI_ADAPTER_DESC1`（https://learn.microsoft.com/windows/win32/api/dxgi/）。
- 类 viridis 色带：matplotlib 的 viridis 色图（van der Walt & Smith, 2015）（未核实）；`analysis.py` 只取了五个锚点做线性插值（`src/eegstudio/viewer_core/analysis.py:222`）。
