## 2. 数据接入

本章讲日本光电（Nihon Kohden，下称 NK）NKT 文件夹怎样变成 `eegstudio` 自己的头皮记录：代码读 NK 二进制文件的哪些字节，通道怎样分类，提取怎样做到可续跑、可核验，记录文件夹和工作文件夹里每个文件、每个字段是什么意思。所有说法都以 `src/eegstudio/ingest/*.py`、`src/eegstudio/project.py`、`src/eegstudio/ui/import_backend.py`、`src/eegstudio/cli.py` 为准，行号已逐一核对；背景材料见 `docs/p0_findings.md`、`docs/p1_p2_findings.md`、`docs/p9_findings.md`、`docs/p10_findings.md` 和 `D:\Projects\Motion\Epilepsy\prep\PLAN_REFACTOR.md` 第 4 节。

### 2.1 概览

接入分三步，命令行和窗口“① 记录”页里的“导入 NKT 文件夹”用的是同一套函数：

| 步骤 | 做什么 | 函数 | 命令行 | 读多少数据 |
|---|---|---|---|---|
| 扫描 | 找出根目录下所有 `.EEG`，读文件头、`.21E` 通道名表、`.PNT`；提出通道分类建议，按通道表算“布局指纹” | `survey`（`src/eegstudio/ingest/plan.py:131`） | `ingest-survey` | 每个文件几 KB |
| 确认 | 每种布局由一个**具名的人**确认（可以改类别、规范名，勾选要一并提取的辅助通道） | `confirm_layout`（`src/eegstudio/ingest/plan.py:153`） | `ingest-confirm` | 不读数据 |
| 提取 | 只把头皮通道（和选中的辅助通道）的 int16 ADC 值原样复制出来，再读一遍源文件逐点核验；sEEG 触点只登记、不复制 | `extract_batch`（`src/eegstudio/ingest/extract.py:186`） | `ingest-extract` | 整个源文件读一到两遍 |

为什么不直接读 sEEG 原文件：5-6 盘的 sEEG 文件是 2000 Hz、260–274 导，4 小时一段约 15.8 GB，NAS 顺序读约 112 MB/s，整读一个文件约 2.4 分钟（`PLAN_REFACTOR.md` §0.1、`docs/p0_findings.md` §2）。所以查看器和流水线只读提取出来的头皮记录（24 导 × 2000 Hz × 4 h 约 1.4 GB），sEEG 信号留在原处。

几条贯穿本章的规则：

- **源文件只读**。所有读取都是 `open(..., "rb")`、`read_bytes()` 或 `np.memmap(mode="r")`，没有任何写回源目录的代码。写的地方（记录文件夹、sEEG 记录文件夹、工作文件夹）若与源文件夹重叠（一个在另一个里面，或就是同一个），`extract.check_outside_source` 在写任何东西之前就拒绝：`extract_batch` 一开始查一次，导入页的扫描前也查一次（工作文件夹会存 `import/plan.json`）。判断用解析后的绝对路径、不分大小写。`tests/test_source_readonly.py` 把源文件设成只读属性后跑完整的导入（扫描、两条支线一次读、逐点核对），比较前后每个文件的内容哈希、大小、修改时间和文件清单；`tools/source_readonly_real.py` 在真实的 NAS 文件夹上做同样的核对（大小、修改时间、访问时间、文件清单）。**这只是程序这一方的保证**：要让 NAS 本身拒绝写入，需要用只读账户映射共享。
- **先确认，后提取**。没确认的布局，`extract_record` 直接拒绝（`src/eegstudio/ingest/extract.py:112-114`）；确认必须带确认人姓名（`src/eegstudio/ingest/plan.py:157-158`）。
- **隐私**：NKT 文件夹名常常就是患者姓名。提取出的记录只保存**文件名**和根目录哈希，完整路径只留在本机工作文件夹的 `import/plan.json`；`.PNT` 里的姓名、出生日期、病历号、性别、备注一律不返回、不保存，只用来算一个不可读的分组哈希 `patient_key`（`src/eegstudio/ingest/nk_meta.py:1-5`，`src/eegstudio/ingest/extract.py:133-134`）。
- **增益不靠猜**。增益由文件头决定，不由灵敏度代码决定（代码 `0x0510` 在所有文件里都一样）：EEG-1200A 文件头偏移 `0x1820` 的 u16 为 512 时是 0.09765625 µV/count，为 128 时是 0.390625（= 50/该值）；其他值、其他灵敏度代码、`DC01…`/`$A1…` 这类 DC 输入，都不给 µV（`src/eegstudio/ingest/nk.py:37-47`、`:61-70`）。2026-11-30 以前的版本对所有文件用 100/1024，对 198 触点表的 sEEG 文件偏小 4 倍，见 §2.2.3。

模块分工（`docs/p1_p2_findings.md` §1）：

| 模块 | 内容 |
|---|---|
| `ingest/nk.py` | `.EEG` 文件头解析、`.21E` 通道名、按内存映射读 ADC 字 |
| `ingest/nk_meta.py` | `.PNT`（开始时间、设备型号、患者分组键）、`.LOG`（事件日志）、`.CMT`（评论） |
| `ingest/channels.py` | 通道名规范化、分类（scalp / seeg / aux / unknown）、记录分型、布局指纹 |
| `ingest/plan.py` | 扫描、导入计划 `IngestPlan`、按布局确认、确认结果落到通道上 |
| `ingest/extract.py` | 可续跑、可核验的提取，写出 `eegstudio_scalp_v1` 记录 |
| `ingest/scalp_record.py` | 读提取出的记录 |
| `ingest/raw_npz.py` | 只读旧软件 `eegprep` 的 `raw_adc_npz_v1` 包 |
| `compat/legacy_package.py` | 只读旧原始包（`raw_package.json` + `records/*.npz` + `labels.json`） |
| `project.py` | 工作文件夹：记录列表、类型、每条记录的工作目录、类型 profile、批处理 |
| `ui/import_backend.py` | 窗口里的导入页（扫描、看/改通道表、确认、后台提取） |

### 2.2 NK 文件：代码实际读了什么

解析代码移植自 `D:\Projects\Motion\Epilepsy\transferSoft\selected\survey_disk.py`（只读参考，`src/eegstudio/ingest/nk.py:3`、`src/eegstudio/ingest/nk_meta.py:3`）。下面只写代码用到的字段；NK 格式本身没有公开的官方说明，这里的“含义”是代码和注释里的说法，不是厂商文档。

#### 2.2.1 一条记录的文件组

一条 NK 记录是同一文件名、不同扩展名的一组文件。代码用 `path.with_suffix(...)` 找旁边的文件，所以它们必须在同一个目录、主名相同。

| 文件 | 用途 | 读取函数 | 缺失时 |
|---|---|---|---|
| `.EEG` | 文件头 + 波形数据 | `read_header` / `NkRecording`（`src/eegstudio/ingest/nk.py:146`、`:213`） | 不是记录 |
| `.21E` | 电极编号 → 通道名表（文本） | `channel_labels`（`src/eegstudio/ingest/nk.py:98`） | 退回 NK 默认表 `DEFAULT_CHANNELS`，界面警告 |
| `.PNT` | 开始时间、设备型号、患者字段 | `read_pnt`（`src/eegstudio/ingest/nk_meta.py:60`） | 扫描时开始时间、型号、`patient_key` 记为空串（`src/eegstudio/ingest/plan.py:139-142`） |
| `.LOG` | 事件日志（医生和设备写的标记） | `read_log`（`src/eegstudio/ingest/nk_meta.py:108`） | `doctor_events.json` 里 `log` 为空表（`src/eegstudio/ingest/extract.py:126`） |
| `.CMT` | 评论（临床描述） | `read_cmt`（`src/eegstudio/ingest/nk_meta.py:144`） | `cmt` 为 `null`（`src/eegstudio/ingest/extract.py:126`） |

缺 `.21E` 是真实踩过的坑：只拷了 `.EEG/.PNT/.LOG/.CMT` 做样本时，3 个 sEEG 文件按默认表推断通道名，整个被认成 EEG（`docs/p10_findings.md` §1）。现在导入页对每个缺 `.21E` 的文件计数并在布局行和提示条里警告（`src/eegstudio/ui/import_backend.py:23-25`、`:142`、`:321`）。

#### 2.2.2 `.EEG` 文件头

所有多字节整数都是小端（`struct.unpack("<H")`、`"<I"`，`src/eegstudio/ingest/nk.py:141-143`）。偏移量都是相对文件开头的字节数。

| 偏移 | 类型 | 内容 | 代码 |
|---|---|---|---|
| `0x0000` | 16 字节文本 | 版本串，必须在 `VALID_HEADERS` 里（10 种：`EEG-1100A/B/C V01.00`、`QI-403A V01.00/V02.00`、`EEG-2100 V01.00/V02.00`、`DAE-2100D V01.30/V02.00`、`EEG-1200A V01.00`） | `src/eegstudio/ingest/nk.py:22-25`、`:152-154` |
| `0x17FE` | u8 | 波形块签名，必须为 1（`EEG-1200A V01.00` 不检查） | `src/eegstudio/ingest/nk.py:155-156` |
| `0x0091` | u8 | 控制块个数 `n_control`（至少 1） | `src/eegstudio/ingest/nk.py:157-159` |
| `0x0092 + ci×20` | u32 | 第 ci 个控制块的地址 `ca` | `src/eegstudio/ingest/nk.py:178` |
| `ca + 17` | u8 | 该控制块里的数据块个数 `n_data` | `src/eegstudio/ingest/nk.py:179` |
| `ca + 18 + di×20` | u32 | 第 di 个数据块的地址 `da` | `src/eegstudio/ingest/nk.py:183` |
| `da + 0x1A` | u16 | 采样率，取低 14 位（`& 0x3FFF`；高 2 位的含义代码未说明） | `src/eegstudio/ingest/nk.py:184` |
| `da + 0x1C` | u32 | 记录时长；样本数 = 该值 × fs // 10，即按 0.1 s 为单位（单位由公式推断） | `src/eegstudio/ingest/nk.py:198` |
| `da + 0x26` | u8 | 通道数 `n_ch`（1–255） | `src/eegstudio/ingest/nk.py:193-195` |
| `da + 0x27 + i×10` | 10 字节 × n_ch | 通道表：第 0 字节（u8）是电极编号，最后 2 字节（偏移 8–9，u16）是灵敏度代码 | `src/eegstudio/ingest/nk.py:196`、`:199-200` |
| `da + 0x27 + n_ch×10` | — | 波形数据起点 `data_offset` | `src/eegstudio/ingest/nk.py:197` |

`EEG-1200A V01.00` 的通道表在“扩展块”里（旧代码注释提到 JE-120A/225A 的一些导出属于这种情况；5-6 盘哪些文件走这条分支，文档里没有统计），读法不同（`src/eegstudio/ingest/nk.py:163-175`）：

| 偏移 | 类型 | 内容 |
|---|---|---|
| `0x03EE` | u32 | 扩展块地址 `ext` |
| `ext + 18` | u32 | 第二扩展块地址 `block2` |
| `block2 + 20` | u32 | 第三扩展块地址 `block3` |
| `block3 + 40` | u16 | 采样率（`& 0x3FFF`）；在 1–100000 之间时取代数据块里的采样率字段（`src/eegstudio/ingest/nk.py:186-187`）。旧代码的注释说，这类导出里数据块的采样率字段可能是时间戳（`survey_disk.py:194-195`） |
| `block3 + 68` | u16 | 通道数（1–4096） |
| `block3 + 72 + i×10` | u16 × n_ch（每项 10 字节） | 电极编号（u16，比普通分支多一个字节，所以能超过 255 导） |
| `block3 + 72 + n_ch×10` | — | 数据起点；样本数 = (文件大小 − 起点) // ((n_ch + 1) × 2)，必须整除（`src/eegstudio/ingest/nk.py:174-175`、`:191`） |

这一分支只支持 1 个控制块、1 个数据块（`src/eegstudio/ingest/nk.py:188-189`）。灵敏度代码在两个分支里都按“数据起点前 n_ch × 10 字节的通道表，每项偏移 8 的 u16”取（`src/eegstudio/ingest/nk.py:199-200`）。

多个数据块时，代码要求各块的通道名和采样率完全一致，否则报错；样本数取各块之和，数据起点取**第一块**的（`src/eegstudio/ingest/nk.py:203-210`）。解析结果是不可变的 `NkHeader`（版本、通道数、样本数、采样率、数据偏移、电极编号、通道名、灵敏度代码，`src/eegstudio/ingest/nk.py:49-78`）。

实测：374/374 个真实文件 6.8 s 解析完，通道数、样本数、采样率、数据偏移与旧目录逐个一致（`docs/p0_findings.md` §9）。

#### 2.2.3 数据区、ADC 值与增益

数据区是**按样本排列**的：每个样本有 `n_channels + 1` 个小端 uint16 字，多出来的最后一个是事件/标记字，提取时不复制（`src/eegstudio/ingest/nk.py:4-5`、`:73-74`）。有符号 ADC 值 = 字 − 32768（`src/eegstudio/ingest/nk.py:243`）。

`NkRecording` 用 `np.memmap(dtype="<u2", mode="r", offset=data_offset, shape=(n_samples, n_channels + 1))` 把整个数据区映射成二维数组（`src/eegstudio/ingest/nk.py:220`）。`read_adc(start, stop, columns)` 取一段样本、挑几列，换成 int16，并转置成“通道 × 样本”（`src/eegstudio/ingest/nk.py:234-243`）。因为是按样本排列，只取 24 列也要把整段文件读过一遍，所以 sEEG 文件的提取耗时由读盘速度决定。

**增益由文件头决定，不是由灵敏度代码**（2026-11-30 起；M0 增益核对，`PLAN_SEEG.md` §0）。灵敏度代码在全部 374 个文件的 88 768 个通道里都是 `0x0510`（十进制 1296），但官方转换器写进 EDF 的标定并不相同：

| 文件 | 转换器的 µV/count | EEG-1200A 头偏移 `0x1820` 的 u16 |
|---|---|---|
| EEG 类型（JE-921A）、162 触点表的 sEEG 文件 | 0.09765625（= 100/1024 = 50/512） | 512 |
| 198 触点表的 sEEG 文件（177 个） | **0.390625**（= 50/128） | 128 |

- 读取本身没有问题：6 个文件、273 个通道、最长 974 s，样本值与转换器逐点一致（0 个不一致）；
- 换算规则是经验规律，在这 6 个文件上与转换器吻合（`DP0345GP`、`DP0345HU`、`DP0345EO` 为 128；`DT0306BX`、`DT03068V`、`DR0462MD` 为 512），全部 374 个文件的该字段只有 512 和 128 两种；字段含义没有厂商文档；
- `NkHeader.uv_per_count(列)` 实现这条规则：DC 类输入（`DCnn`、`$A1…`，转换器里另有换算，约 366 / 183 µV/count）、`0x0510` 以外的代码、512 和 128 以外的字，都返回 `None`，`read_uv` 拒绝；EEG-1200A 以外的头版本沿用旧规则（代码 `0x0510` → 100/1024），从未与转换器比过；
- **旧版本的错误**：2026-11-30 以前对所有文件用 100/1024，对 198 触点表的 126 个“含头皮”文件，提取出的头皮导联 µV 偏小 4 倍（int16 计数没错，错的是 `meta.json` 里的 `uv_per_count` 以及据此算出的东西）。修正：`eegstudio ingest-fix-gain <records> --source-root <源文件夹>` 按源文件头改 `meta.json` 和 `seeg_registry.json`（读源文件头，记录里不存源路径），`QC_VERSION` 升到 4，第一轮质量检测的键里带上各通道增益，所以旧的质量、ASR、阶段结果自动过期。

int16 满量程 ±32768 count：512 类约 ±3200 µV，128 类约 ±12.8 mV。遇到没有规则的通道，提取时 `uv_per_count` 写成 `null`，读记录时 `read_uv` 拒绝换算（`src/eegstudio/ingest/extract.py:37-39`、`src/eegstudio/ingest/scalp_record.py:63-71`）。

#### 2.2.4 `.21E` 电极名文件

`.21E` 是文本文件。代码依次尝试 UTF-8、GB18030、Shift-JIS、Latin-1 解码，逐行读：以 `[` 开头的行是节名，节名含 `ELECTRODE` 或 `REFERENCE` 时进入该节；节内 `编号=名字` 的行把默认表的第“编号”项换成该名字（编号超出默认表长度时用 `UNK` 补齐）（`src/eegstudio/ingest/nk.py:98-127`）。数据块通道表里的电极编号就是这张表的下标（`src/eegstudio/ingest/nk.py:201`）。

没有 `.21E` 时用 `DEFAULT_CHANNELS`（`src/eegstudio/ingest/nk.py:27-33`）：`FP1 … PZ, E, PG1, PG2, A1, A2, T1, T2, X1–X11, NA1–NA5, DC01–DC32, BN1, BN2, Mark1, Mark2, NA6–NA27, X12/BP1–X15/BP4, X16–X165, NA28, Z`。

与旧目录相比，通道名只有一处不同：每个 EEG 类型文件里有 2 个通道新解析器读到的是 `.21E` 里的 `$A1`/`$A2`（和官方转换器写进 EDF 的 `POL $A1`/`POL $A2` 一致），旧目录用的是自己的后备名 `CH76`/`CH77`（`docs/p0_findings.md` §9）。

#### 2.2.5 文本字段的解码

NK 文件里的定长文本字段可能是单字节/多字节编码，也可能是 UTF-16。两个解码函数：

- `nk._decode`（`src/eegstudio/ingest/nk.py:81-95`）：先在偶数位置找连续两个 0 字节作为结束符；有 BOM，或者奇数位上至少 4/5 的字节是 0，就按 UTF-16（`utf-16`、`utf-16le`、`utf-16be`）解；否则依次试 UTF-8、GB18030、Shift-JIS、Latin-1。用于 `.EEG` 版本串。
- `nk_meta._decode`（`src/eegstudio/ingest/nk_meta.py:20-33`）：UTF-16 判断相同，但**先试 GB18030，再试 UTF-8**。原因：GBK 双字节如 `0xC7 0xB0`（“前”）同时也是合法 UTF-8，先试 UTF-8 会把 “RF1前” 解成 “RF1ǰ”，旧目录里有 4 个文件因此出错（`docs/p1_p2_findings.md` §1）。用于 `.PNT/.LOG/.CMT`。

#### 2.2.6 `.PNT`：开始时间、设备、患者分组键

`read_pnt`（`src/eegstudio/ingest/nk_meta.py:60-87`）：

| 偏移 | 长度 | 内容 | 是否保存 |
|---|---|---|---|
| `0x00` | 16 | 版本串（同样要在 `VALID_HEADERS` 里） | 否 |
| `0x40` | 14 | 开始时间 `YYYYMMDDHHMMSS`（必须是 14 位数字），转成本地时间 ISO 串 `start_local` | 是 |
| `0x6F` | 18 | 设备型号 `model` | 是 |
| `0x5FE`/`0x604` | 标签 `ID` / 12 字节值 | 病历号 | **否**（只参与分组键） |
| `0x628`/`0x62E` | `Name` / 22 | 姓名 | **否**（只参与分组键） |
| `0x644`/`0x64A` | `Sex` / 8 | 性别 | **否** |
| `0x652`/`0x660` | `Date of Birth` / 12 | 出生日期 | **否**（只参与分组键） |
| `0xB32`/`0xB3C` | `Comment` / 162 | 备注 | **否** |
| `0x11C2`/`0x11E2` | `ProtocolName` / 14 | 方案名 | 函数返回，但扫描不保存 |
| `0x127A`/`0x129A` | `ProtocolComment` / 14 | 方案备注 | 同上 |
| `0x1332`/`0x1352` | `Examination` / 14 | 检查名 | 同上 |

（字段表见 `_PNT_SPECS`，`src/eegstudio/ingest/nk_meta.py:52-57`：每项是“标签位置、标签字节、值位置、值长度”。）代码先核对每个标签字节是否就在预期位置；只要有一个对不上，就认为布局不认识（`layout_recognised=False`），不读任何患者字段，`patient_key` 为空（`src/eegstudio/ingest/nk_meta.py:72-77`）。

`patient_key` 用来把同一患者的多段记录排在一起（`src/eegstudio/project.py:120`）：有姓名和出生日期时，身份串是 `"nb\0" + 姓名.casefold() + "\0" + 出生日期.casefold()`；否则用 `"id\0" + 病历号.casefold()`；取 SHA-256 十六进制的前 20 位（`src/eegstudio/ingest/nk_meta.py:78-87`）。这样，换了病历号的同一个人也能合到一起。旧目录的分组键无法复现（旧解析器自己也复现不了），所以这是新定义；在 374 个文件上，分组结果与旧目录相同（`docs/p1_p2_findings.md` §1）。注意它是**化名**而不是匿名：哈希不加盐，知道姓名和出生日期的人可以算出同一个键。

#### 2.2.7 `.LOG`：事件日志

`read_log`（`src/eegstudio/ingest/nk_meta.py:108-141`），结构与 `.EEG` 的控制块表类似：

- `0x00` 16 字节版本串；`0x91` u8 为块数（不能超过 43）；
- 第 i 块地址在 `0x92 + i×20`（u32）；块内 `地址+1` 处 16 字节必须等于文件版本串，`地址+18` 处 u8 为事件数，事件从 `地址+20` 开始，每条 45 字节（`_log_block`，`src/eegstudio/ingest/nk_meta.py:90-105`）；
- 每条事件：前 20 字节是文字，字节 20–26 是 ASCII 的 `HHMMSS`，表示**从记录开始算起**的时、分、秒；
- 块数不超过 21 时，第 i + 22 块是“子日志”：条数相同时，把子事件的前 20 字节接到文字后面（文字最多 40 字节），子事件字节 24–30 的 6 位数字是微秒，加到时间上；
- 文字解码后去掉首尾空白，空文字的事件丢掉。返回 `[{"text", "time_seconds"}]`。

实测：374 个文件的 LOG 事件与旧目录逐条相同（`docs/p1_p2_findings.md` §1）；共 11 539 行，一半以上是设备/系统行和电刺激行（`docs/p9_findings.md` §1）。这些行怎样分类、显示，见第 6 章。

#### 2.2.8 `.CMT`：评论

`read_cmt`（`src/eegstudio/ingest/nk_meta.py:144-171`）：

- 前 16 字节版本串；文件头固定 `0x429` 字节，之后是若干个 `0x230`（560）字节的评论槽，文件长度必须正好是整数个槽；
- 每个槽：偏移 `0x30` 起 384 字节是评论文字（空文字算空槽）；槽的前 `0x30` 字节里找一个 20 位数字串作为时间，第 8–14 位是 `HHMMSS`，换成**一天内的秒数**（前 8 位按格式推测是日期，后 6 位含义代码未用，均未核实）；
- 返回 `active_count`（非空评论数）、`slot_count`（槽数）、`comments`（`text`、`slot`、`time_raw`、`time_seconds`）和 `active_slots_unambiguous`：如果有空槽排在某条非空评论之前，就是 `false`，表示“哪些槽有效”有歧义。

CMT 时间是钟面时刻，不是记录内秒数；换算在显示时做：`labels/doctor.py` 的 `cmt_marks` 用记录开始时刻相减并对 86400 取模（跨午夜也对），见 `src/eegstudio/labels/doctor.py:62-75`。评论时间与 LOG 里同一时刻的 `P_COMMENT` 行相差不到 1 s，后者在显示时被评论取代（`docs/p10_findings.md` §1，`src/eegstudio/labels/doctor.py:91`）。

### 2.3 通道分类与布局指纹

#### 2.3.1 分类规则

`classify_channels`（`src/eegstudio/ingest/channels.py:60-73`）对每个原始通道名调用 `_classify_one`（`src/eegstudio/ingest/channels.py:45-57`），按下表**从上到下**匹配，先命中先算。规则来自 5-6 盘的真实通道表（7 种 sEEG 布局 + 1 种 EEG 布局，`src/eegstudio/ingest/channels.py:3`）。

| 顺序 | 类别 | 规则 | 证据文字 | 代码 |
|---|---|---|---|---|
| 1 | `unknown` | 去空白后为空 | `empty name` | `:47-48` |
| 2 | `scalp` | 大写后在头皮名表里：`CORE_19` + `Fpz Oz A1 A2 T1 T2 PG1 PG2`，以及扩展 10-10 名（`F1 F2 F5 F6 F9 F10 FT7–FT10 T7 T8 P7–P10 C1 C2 C5 C6 TP7–TP10 FC1–FC6 CP1–CP6 P1 P2 P5 P6 AF3 AF4 AF7 AF8 PO3 PO4 PO7 PO8`）；规范名用表里的写法（`FP1` → `Fp1`，`FZ` → `Fz`） | `10-20 / extended scalp name` | `:17-23`、`:50-51` |
| 3 | `seeg` | 正则 `^[A-Za-z]{1,3}'\d{1,2}$`：1–3 个字母 + 撇号 + 1–2 位数字（`A'1`、`H'12`） | `shaft contact …` | `:25`、`:52-53` |
| 4 | `aux` | `EKG`/`ECG`（心电）、`L`/`R`（标记/侧别输入）、`E`（参考/地，**区分大小写**）、`X` + 1 位数字（`X1`–`X9`）、`DC` + 数字、`Event`/`Events`/`EDF Annotations` | 各自说明 | `:26-33`、`:54-56` |
| 5 | `unknown` | 其余（`C59`、`D19`、`$A1`、`X10` 等） | `generic or unrecognised name` | `:57` |

`CORE_19` 是 19 导 10-20 核心，顺序固定：`Fp1 Fp2 F7 F3 Fz F4 F8 T3 C3 Cz C4 T4 T5 P3 Pz P4 T6 O1 O2`（`src/eegstudio/ingest/channels.py:17`）。注意 `T7/T8/P7/P8` 是单独的名字，不会被当成 `T3/T4/T5/T6`。

**唯一性**：规范名大小写不敏感地查重。第二次出现的同名通道**不合并**，改名为“第一次的写法 + `#2`”（第三次 `#3`），证据里注明（`src/eegstudio/ingest/channels.py:61-72`）。sEEG 文件里有 `EKG/ekg`、`L/l`、`R/r` 这种只差大小写的名字，可能是不同的物理输入（`PLAN_REFACTOR.md` §4.3），所以得到 `EKG` 和 `EKG#2`。空名的规范名是 `ch<序号>`（`src/eegstudio/ingest/channels.py:65-66`）。

分类结果 `ChannelInfo` 有 5 个字段：`index`（在源通道表里的位置）、`original`（原始名）、`name`（规范名，记录内唯一）、`kind`、`evidence`（`src/eegstudio/ingest/channels.py:36-42`）。这只是**建议**，由人确认或修改。

#### 2.3.2 记录分型

`record_type`（`src/eegstudio/ingest/channels.py:84-90`）只看两件事：sEEG 触点数是否 ≥ 8，`CORE_19` 是否全在头皮通道里（`has_core_19`，`:80-81`）。

| sEEG 触点 ≥ 8 | 19 导核心齐全 | 类型 | 后续 |
|---|---|---|---|
| 是 | 是 | `seeg_with_scalp` | 提取头皮导联，sEEG 触点登记 |
| 是 | 否 | `seeg_only` | 只登记，不提取（`src/eegstudio/ingest/extract.py:112-112`） |
| 否 | 是 | `eeg_only` | 提取头皮导联 |
| 否 | 否 | `unknown` | 能否提取取决于确认后是否有头皮通道 |

界面显示名：`eeg_only` → “EEG”，`seeg_with_scalp` → “sEEG文件·头皮导联”，`seeg_only` → “仅sEEG”（`src/eegstudio/project.py:24`）。5-6 盘 374 个文件的结果是 54 个 `eeg_only`、208 个 `seeg_with_scalp`、112 个 `seeg_only`，与早先的目录分析相同（`docs/p0_findings.md` §10）。

#### 2.3.3 布局指纹

`layout_fingerprint`（`src/eegstudio/ingest/channels.py:93-95`）把**原始**通道名按文件顺序用 `\x1f`（单元分隔符）连起来，UTF-8 编码后取 SHA-1 十六进制前 16 位。顺序或拼写（包括大小写）有任何不同，指纹就不同。同一指纹的文件共享一个确认决定：5-6 盘 374 个文件只有 8 种布局，一次确认就覆盖很多文件（`src/eegstudio/ingest/plan.py:4-5`）。

#### 2.3.4 确认决定怎样落到通道上

一个布局的决定 `LayoutDecision`（`src/eegstudio/ingest/plan.py:51-58`）：

| 字段 | 含义 |
|---|---|
| `overrides` | `{源通道序号(字符串): {"kind": …, "name": …}}`，人改过的类别/规范名 |
| `include_aux` | 要和头皮信号一起复制的辅助通道规范名（如 `["EKG"]`）；默认空，EKG 不进处理链（`PLAN_REFACTOR.md` §4.5） |
| `confirmed` / `confirmed_by` / `confirmed_at` | 是否确认、确认人姓名、UTC 时间（ISO，到秒） |

`resolve_channels`（`src/eegstudio/ingest/plan.py:204-217`）把决定套到某条记录的自动分类上，得到 `ChannelPlan`：`scalp`（按文件顺序，要提取）、`aux`（只有 `include_aux` 里点名的辅助通道）、`seeg`（只登记）、`skipped`（其余：未勾选的辅助通道、unknown）。提取的通道顺序是 `scalp + aux`（`src/eegstudio/ingest/plan.py:199-201`），即**源文件顺序**，不是 `CORE_19` 顺序。改名后规范名大小写不敏感地重复，就报错，不能确认（`src/eegstudio/ingest/plan.py:210-212`）。

### 2.4 导入计划与人工确认

#### 2.4.1 扫描

`survey(root)`（`src/eegstudio/ingest/plan.py:131-150`）递归找出 `root` 下所有扩展名（不分大小写）为 `.EEG` 的文件，按路径排序，逐个读头、分类、读 `.PNT`。记录 id 是文件主名；不同子目录里主名相同的，后出现的加 `_2`、`_3`（`src/eegstudio/ingest/plan.py:143-145`）。

每条记录是一个 `RecordInfo`（`src/eegstudio/ingest/plan.py:21-33`）：`id`、`path`（**完整源路径**）、`fs`、`samples`、`duration`、`layout`（指纹）、`record_type`、`start_local`、`model`、`patient_key`、`channels`（每个通道的 `index/original/name/kind/evidence`）。整个计划是 `IngestPlan`：`root`（扫描的根目录）、`created`（UTC 时间）、`records`、`decisions`（指纹 → 决定）（`src/eegstudio/ingest/plan.py:61-66`）。`save`/`load` 用 UTF-8 JSON（`ensure_ascii=False, indent=1`），字段与上面一一对应（`src/eegstudio/ingest/plan.py:115-126`）。

实测：5-6 盘 374 个文件扫描 23 s（`docs/p1_p2_findings.md` §1）。

因为 `path` 和 `root` 含文件夹名（即患者姓名），**计划只放在本机工作文件夹的 `import/plan.json`**（`src/eegstudio/ui/import_backend.py:3-5`、`:74-76`），不进记录。

#### 2.4.2 确认

`confirm_layout(plan, layout, by=…, overrides=…, include_aux=…)`（`src/eegstudio/ingest/plan.py:153-168`）：指纹必须在计划里；`by` 去空白后不能为空；`overrides` 里的类别必须是四类之一；写入确认人和 UTC 时间。`confirm_all_defaults`（`src/eegstudio/ingest/plan.py:168-189`）对所有未确认的布局一次接受自动建议，也要写确认人——它是**显式的批量接受**，不等于人看过每种布局。P1 的真实盘测试用的就是 `--all-defaults`，文档明确说明“这不是对 8 种布局的人工审查”（`docs/p1_p2_findings.md` §1）。

命令行只能确认、指定 `--include-aux`，不能改类别和名字；改类别、改名要在窗口里做。

确认时新的决定先整体检查（重名、支线是否可走），通过了才替换旧的；被拒绝的确认不改动已有的决定。每种布局走哪条支线见第 10 章 10.1 的“支线选择”：按确认后的通道分类判断，导入页上走不了的支线是灰的、不勾，旁边写原因。

#### 2.4.3 窗口里的导入页（`ui/import_backend.py`）

`ImportBackend` 是一个 `QObject`，绑定一个工作文件夹（`src/eegstudio/ui/import_backend.py:47-84`）：

1. **输入文件夹并扫描**：`scan()` 检查目录存在后，在单线程 `QThreadPool` 里运行 `survey`，并在工作线程上查哪些文件缺 `.21E`（网络盘可能很慢）（`src/eegstudio/ui/import_backend.py:281-298`；线程池最大 1 个线程，`:60-61`）。
2. **扫描完成**（`_on_scanned`，`src/eegstudio/ui/import_backend.py:304-322`）：旧计划里**已确认**的布局，如果新扫描里有完全相同的指纹，就把决定（包括改动）沿用过来；保存 `plan.json`；默认选中第一个不是 `seeg_only` 的布局；提示沿用了几种、缺几个 `.21E`。
3. **看和改通道表**：布局行显示文件数、类型、采样率、通道数、头皮/sEEG/辅助/不提取的个数和确认状态（`src/eegstudio/ui/import_backend.py:120-142`）。通道表默认过滤为“头皮+辅助+未识别”，即隐藏 sEEG 触点行（一个 sEEG 文件有两三百行）（`:58`、`:257`）。`setChannelKind`、`setChannelName`、`setAuxOn` 把改动记在内存的 `_edits` 里（`:334-375`）；有改动的已确认布局显示“已修改，需重新确认”，在重新确认之前不计入可提取文件（`:128`、`:155`）。
4. **确认**：`confirmSelected`/`confirmAll` 先用 `resolve_channels` 检查重名，再调用 `confirm_layout`，确认人是窗口右上角的“操作者”；没填姓名时提示“请先在窗口右上角填写操作者姓名”（`src/eegstudio/ui/import_backend.py:377-415`）。确认后保存 `plan.json`。
5. **提取**：待提取 = 布局已确认、没有未确认的改动、按确认后的分类至少有一条选中且可走的支线、那条支线的记录文件夹里还没有 `done.json` 的文件（`src/eegstudio/ui/import_backend.py:422`）。在后台调用 `extract_batch`，输出目录就是项目的记录文件夹，可选是否逐点核验（默认核验，`:57`）；可以取消，取消时已写的部分保留，下次从断点继续（`:437-441`）。完成后刷新记录列表并发出 `imported` 信号（`:443-452`）。

后台任务里的异常被 `_Job.run` 捕获，变成 `failed` 信号（`src/eegstudio/ui/import_backend.py:35-44`）：PyQt6 里槽函数抛出的异常会直接终止进程，所以后台代码不让异常逃出。

### 2.5 提取

`extract_record(record, plan, out_dir, chunk_samples=1<<20, verify=True, …)`（`src/eegstudio/ingest/extract.py:42-147`）的步骤：

1. `out_dir/<id>/done.json` 已存在：直接返回，什么都不做（幂等，`:110-111`）。
2. 拒绝 `seeg_only`（`:112-112`）；拒绝未确认的布局（`PermissionError`，`:112-114`）；确认后没有任何头皮通道也拒绝（`:116-116`）。
3. 打开源文件，核对采样率和样本数与扫描时一致，否则说明文件变了（`:126-126`）。
4. **续跑判断**：写入目标是 `out_dir/<id>.partial/signal.npy`，旁边有 `progress.json`。“身份” = 源文件大小、修改时间（纳秒）、要复制的列、样本数。上次的 `progress.json` 身份一致，就从 `next_sample` 继续；否则从 0 重来（`:126-126`）。所以暂停期间源文件变了，不会把新旧数据拼在一起（测试 `tests/test_extract.py:120`）。
5. **复制**：`np.lib.format.open_memmap` 建一个 int16、形状（通道, 样本）的 `.npy`，按每块 2^20 = 1 048 576 个样本循环：`mm[:, a:b] = rec.read_adc(a, b, cols)`，然后 `flush()`，再写 `progress.json`（`:72-84`）。先落盘信号，后记进度，所以进度文件不会超前。每块前检查取消标志，取消时抛 `Cancelled`，`.partial` 留着。
6. **核验**（默认开启）：再从源文件读一遍，每块 `np.array_equal(已写入, 源)`；任何一块不一致就报错，记录不会完成（`:85-93`；测试 `tests/test_extract.py:135`）。进度条前一半是复制，后一半是核验。
7. **元数据**：每个提取通道和 sEEG 触点的增益（未知代码为 `None`），读 `.LOG`/`.CMT`，写 `meta.json`、`seeg_registry.json`、`doctor_events.json`；计算 `signal.npy` 的 SHA-256（`:96-113`）。
8. **完成**：删 `progress.json`，写 `done.json`，最后 `os.replace(<id>.partial, <id>)` 把文件夹改名（`:114-116`）。只有改名后的文件夹才算记录；`ScalpRecord` 和 `Project.entries` 都要求 `done.json`（`src/eegstudio/ingest/scalp_record.py:19-20`、`src/eegstudio/project.py:99`）。

`extract_batch`（`src/eegstudio/ingest/extract.py:186-240`）：对计划里（或 `only` 指定的）每条记录，`seeg_only` 记为 `skipped: seeg_only (registered only)`，未确认记为 `skipped: layout not confirmed`，成功记 `done`，取消记 `cancelled` 并停下；其他异常记 `failed: 类型: 信息` 后**继续下一条**——几百个文件的批次不能因为一个坏文件停下。最后在输出目录写 `ingest_manifest.json`（`root`、每条结果、计划摘要）。

实测（`docs/p1_p2_findings.md` §1）：

| 记录 | 结果 |
|---|---|
| EEG 类型，4 h，500 Hz | 25 个头皮通道；与旧转换器的 NPZ 逐点比较，1.8 亿个值 0 个不一致 |
| sEEG 含头皮导联，4 h，2000 Hz，源文件约 16 GB | 24 个头皮通道（1.4 GB），登记 162 个触点；写入 + 核验（第二次读源文件）共 166 s |

“与旧转换器逐位一致”只在 EEG 类型文件上验证过；374 个文件的验证范围是文件头、通道名、LOG/CMT、开始时间、型号和分组（`docs/p0_findings.md` §9、`docs/p1_p2_findings.md` §1）。

### 2.6 记录格式 `eegstudio_scalp_v1`

一条记录是一个文件夹 `<记录文件夹>/<id>/`，名字等于 `meta.json` 里的 `id`（源文件主名，可能带 `_2` 后缀）：

| 文件 | 内容 |
|---|---|
| `signal.npy` | 标准 `.npy`，dtype int16，形状 `(通道数, 样本数)`，C 顺序（通道为主）；值是有符号 ADC count（源字 − 32768），未滤波、未换算，原采样率 |
| `meta.json` | 记录元数据（见下表） |
| `doctor_events.json` | `{"log": read_log 的结果, "cmt": read_cmt 的结果或 null}`；医生/设备标记原文，未分类 |
| `seeg_registry.json` | sEEG 触点登记表（信号不复制） |
| `done.json` | `{"done": true}`；完成标志，最后写 |
| `progress.json` | 只在 `.partial` 文件夹里出现，完成时删掉 |

`meta.json` 字段（`src/eegstudio/ingest/extract.py:131-138`）：

| 字段 | 含义 |
|---|---|
| `schema` | 1 |
| `kind` | `"eegstudio_scalp_v1"`（`src/eegstudio/ingest/scalp_record.py:13`） |
| `id`、`fs`、`samples` | 记录 id、采样率（Hz）、样本数 |
| `start_local` | `.PNT` 开始时间，本地时间 ISO 串（缺 `.PNT` 时为空串） |
| `model` | 设备型号 |
| `patient_key` | 患者分组哈希（20 位十六进制，见 2.2.6） |
| `record_type` | `eeg_only` / `seeg_with_scalp` / `unknown` |
| `channels[]` | 每个提取通道：`name`（规范名）、`original`（原名）、`kind`（`scalp`/`aux`）、`source_index`（源通道序号）、`uv_per_count`（µV/count，未知时 `null`）；顺序就是 `signal.npy` 的行顺序 |
| `source.name` | 源文件名（只有文件名，**没有目录**） |
| `source.root_id` | 扫描根目录字符串的 SHA-1 前 10 位，用来区分来自不同文件夹的记录 |
| `source.size`、`source.mtime_ns` | 源文件大小、修改时间（纳秒） |
| `source.layout`、`source.source_channels` | 布局指纹、源文件通道数 |
| `decision.*` | 提取时用的 `overrides`、`include_aux`、`confirmed_by`（确认人姓名）、`confirmed_at` |
| `extraction.verified` | 是否做过逐点核验 |
| `extraction.created` | 提取时间（UTC） |
| `extraction.signal_sha256` | `signal.npy` 整个文件的 SHA-256 |
| `extraction.skipped` | 没有提取的通道规范名（未勾选的辅助通道、未识别通道） |

`seeg_registry.json`（`src/eegstudio/ingest/extract.py:140-142`）：`source`（源文件名）、`fs`、`samples`、`contacts[]`（每个触点的 `source_index`、`name`、`original`、`uv_per_count`）、`note`（说明 sEEG 信号要从源文件读，源文件位置由导入计划把文件名映射回去）。`eeg_only` 记录的 `contacts` 是空表。

隐私：早期版本在记录里存了源文件完整路径，P10 改为只存文件名和根目录哈希；测试用名为 “Some Patient Name” 的合成目录检查 `meta.json` 和 `seeg_registry.json` 里不出现目录（`docs/p10_findings.md` §1，`tests/test_extract.py:186-197`）。

**读取**：`ScalpRecord(path)`（`src/eegstudio/ingest/scalp_record.py:16-80`）要求有 `done.json`、`kind` 正确，用 `np.load(..., mmap_mode="r")` 映射 `signal.npy`，并核对形状与元数据一致。接口与旧格式读取器 `RawNpz` 相同（`names`、`fs`、`samples`、`duration`、`start_local`、`read_digital`、`read_uv`），所以查看器、流水线、检测器两种都能用：

- `read_digital(start, stop, names)`：int16，形状（通道, 样本），范围自动截到 `[0, samples)`（`:56-61`）；
- `read_uv(...)`：float32，`digital × uv_per_count`；有一个通道没有增益就拒绝（`:63-71`）；
- `doctor_events`、`seeg_registry` 属性每次从文件读（`:40-46`）。

窗口在还没打开记录时，会在工作文件夹里放一个 `.placeholder` 记录（19 导、250 Hz、1 分钟全零，格式相同），让各页面有东西可绑定（`src/eegstudio/ui/app.py:163-178`）。

### 2.7 旧格式：`raw_adc_npz_v1` 与旧原始包

旧软件 `eegprep`（`D:\Projects\Motion\Epilepsy\prep`）的流程是：官方转换器 BESA EEG Converter（由 ConversionManager 安装目录提供）把 NK 文件转成 EDF（参数 `/Format:EDF /NoPatAll /NoAdditionalInfo /BlockLengthInMilliSecs:1000`，见 `prep/src/eegprep/convert.py:37`），再由 `write_raw_npz` 把 EDF 的数字值打包成不压缩的 NPZ（`prep/src/eegprep/raw_npz.py:42`、`:50`）。`eegstudio` 只读这种包，不写：

- `RawNpz`（`src/eegstudio/ingest/raw_npz.py:79-158`）：从 `metadata_json` 读元数据，`kind` 必须是 `raw_adc_npz_v1`；`digital.npy` 在 ZIP 里是 `ZIP_STORED`（不压缩），所以 `_npy_data_offset` 解析 ZIP 本地文件头（`PK\x03\x04`，偏移 26–29 的文件名长度和扩展字段长度）和 `.npy` 头，算出数据在整个文件里的绝对偏移，再 `np.memmap` 映射（`:22-46`、`:91`），读几秒钟不用加载 460 MB 数组。
- `digital` 每行是一个 EDF 数据记录（1 s），行内各通道的槽首尾相接，`offsets` 给出每个槽的起点，最后一个槽是 EDF 注释通道（`:3-6`）。`read_digital` 先取覆盖所需样本的行，再把每个通道的槽拼起来（`:135-150`）。
- µV = EDF 线性映射：增益 = (pmax − pmin)/(dmax − dmin)，偏移 = pmin − 增益 × dmin（`:70-76`、`:152-158`）。与旧读取器相差不超过 1.2e-4 µV（float32 舍入，`docs/p0_findings.md` §9）。
- 通道名清理：去掉 `EEG `/`POL ` 前缀和 `-Ref`/`-REF` 后缀（`EEG Fp1-Ref` → `Fp1`，`:49-54`）；要求所有通道采样率相同、清理后不重名（`:103-109`）。
- `LegacyPackage`（`src/eegstudio/compat/legacy_package.py:40-93`）读旧原始包目录：`raw_package.json`（记录列表、`origin_local`、覆盖区间）、`records/*.npz`、`labels.json` 里的 `review` 事件（已审核的发作）。标签时间是从 `origin_local` 起算的全局秒，`to_record_time` 换成记录内秒数。命令 `ingest-legacy` 只打印摘要。

### 2.8 工作文件夹

一个工作文件夹（`--work`）就是一个项目。`Project(records_dir, work_root)`（`src/eegstudio/project.py:62-74`）；窗口切换工作文件夹时用 `Project.for_workspace(work)`：记录文件夹取 `project.json` 里的 `records`，没有就是 `<work>/records`（`src/eegstudio/project.py:76-88`；命令 `app` 不给记录目录时也一样，`src/eegstudio/cli.py:236`）。典型布局：

```
<work>/
  project.json            记录文件夹路径 + 各类型 profile
  records/                提取出的记录（默认位置；导入页写到这里）
    <id>/                 一条 eegstudio_scalp_v1 记录（signal.npy, meta.json, doctor_events.json, seeg_registry.json, done.json）
    <id>.partial/         没做完的提取（可续跑）
    ingest_manifest.json  最近一次提取的结果
  import/
    plan.json             导入计划（含源路径，只在本机）
  <id>/                   每条记录的工作目录（参数、结果、检查、标签）
  group/                  整个文件夹一起处理时的组级状态
  batch_report.json       最近一次批处理的报告
  .placeholder/           没打开记录时的占位记录
```

各部分：

- `project.json`：`{"records": 记录文件夹路径, "profiles": {...}}`（`src/eegstudio/project.py:90-91`）。第一次创建时写入默认 profile：`eeg_only` 和 `seeg_with_scalp` 都是空字典（`src/eegstudio/project.py:25`、`:68-73`）。
- **类型 profile**：扁平参数键 → 值（如 `{"processing.reference": "robust"}`），只用于**新建**的工作目录，即该记录还没有 `config.json` 时；有人改过参数的工作目录永远不会被 profile 覆盖（`src/eegstudio/project.py:175-189`）。目前没有证据表明两类记录需要不同默认值，所以默认留空，机制已在（`docs/p9_findings.md` §3）。profile 目前只能改文件，没有界面（`docs/p10_findings.md` §6）。
- **记录列表** `Project.entries()`（`src/eegstudio/project.py:94-122`）：只收记录文件夹下有 `done.json` 和 `meta.json`、`kind` 正确的子目录（`.partial` 和 `ingest_manifest.json` 自然被跳过）；每条 `Entry` 有 id、路径、类型、采样率、小时数、通道数、开始时间、`patient_key`、是否有 A1 和 A2、sEEG 触点数、LOG 里像发作起点的行数、LOG 行数（`:28-45`）；按（`patient_key`、开始时间、id）排序。
- **每条记录的工作目录** `work_dir(id)` = `<work>/<id>`（单记录模式下是一个固定目录，`src/eegstudio/project.py:134-135`）。里面是预处理页用的同一套文件：`config.json`（参数表）、`checks.json`（检查项确认）、`current.json`（当前结果指针）、`results/<运行号>/`（`fitted.json`、`processed.npy`、`stages/` 等）、`qc_overrides.json`、`work/`（质量检查、ASR 校准等中间状态）、`labels/labels.json`（见 `src/eegstudio/pipeline/session.py:52-68`、`:139-148`、`:245-261`、`:361`，`src/eegstudio/project.py:48-59`；详见第 3、4、6 章）。所以批量处理做的事和在页面里点“运行”完全一样，随时可以单独打开某条记录（`src/eegstudio/project.py:3-4`）。
- `group/`：`GroupSession` 把一个工作文件夹里所有可处理的记录当作一个整体（共用一张参数表、一起预览和处理）时的目录（`src/eegstudio/pipeline/group.py:64`），里面有组级步骤确认 `steps.json`（`:360`、`:379`）和查看器缓存 `viewer_cache/`（`src/eegstudio/ui/app.py:270`）。详见第 3 章。
- **批处理** `batch_process`（`src/eegstudio/project.py:214-250`）：默认处理所有可处理记录（`eeg_only`、`seeg_with_scalp`，可按类型或 id 筛选）；结果已是最新的跳过（`--force` 强制重做）；每处理完一条就重写一次 `batch_report.json`，可以中断后重跑；一条失败只记 `error`，不影响其余（`process_one`，`:193-211`）；`jobs > 1` 时用 `ProcessPoolExecutor` 多进程并行。`seeg_only` 记录列出，但跳过，理由是“没有头皮导联（仅 sEEG）”（`:200-201`）。上一次批处理的错误会显示在记录表的状态里（`:151-161`）。

注意：记录工作目录 `<work>/<id>` 和 `records/`、`import/`、`group/` 在同一层，代码没有防止某个记录 id 恰好叫 `records`、`import` 或 `group`。NK 文件名（如 `DC…`、`DT…` 开头的 8 位）一般不会这样，但这一点没有检查。

### 2.9 命令行

入口是 `eegstudio = eegstudio.cli:main`（`pyproject.toml`）。与接入相关的子命令（`src/eegstudio/cli.py:320-347`、`:377-390`）：

```
eegstudio ingest-survey <NKT文件夹> --out plan.json
eegstudio ingest-confirm plan.json --by 姓名 --layout <指纹> --include-aux EKG
eegstudio ingest-confirm plan.json --by 姓名 --all-defaults
eegstudio ingest-extract plan.json --out <work>/records
eegstudio ingest-extract plan.json --out <work>/records --only <id1> <id2> --no-verify
eegstudio ingest-legacy <旧原始包目录>
eegstudio project <work>/records --work <work> --type seeg_with_scalp
eegstudio batch <work>/records --work <work> --jobs 3
```

| 命令 | 行为 | 代码 |
|---|---|---|
| `ingest-survey` | 扫描并写计划；打印记录数、布局数、类型计数，以及每种布局的指纹、文件数、类型、采样率、通道数和一个例子 | `src/eegstudio/cli.py:12-21` |
| `ingest-confirm` | `--by` 必填；`--layout` 可重复，确认指定布局（可带 `--include-aux`，可重复）；或 `--all-defaults` 显式接受所有未确认布局的自动建议；两者都不给时退出码 2 | `src/eegstudio/cli.py:24-41` |
| `ingest-extract` | 调用 `extract_batch`；`--only` 限定 id；`--no-verify` 跳过逐点核验；有失败时退出码 1 | `src/eegstudio/cli.py:44-60` |
| `ingest-legacy` | 打印旧原始包的记录数、时长、起点和已审核事件数 | `src/eegstudio/cli.py:75-80` |
| `project` | 列出记录及处理状态；`--type` 过滤 | `src/eegstudio/cli.py:178-189` |
| `batch` | 批量处理；`--type`、`--ids`、`--force`、`--jobs`、`--params`（所有记录用同一份参数文件）；有失败时退出码 1 | `src/eegstudio/cli.py:192-205` |

命令行写计划的位置由 `--out` 决定；要让窗口看到同一个计划，就放在 `<work>/import/plan.json`。

### 2.10 用到的库与函数

依赖只有 numpy、scipy、PyQt6（`pyproject.toml`）；接入部分只用 numpy 和标准库，导入页另用 PyQt6。

| 库 / 函数 | 用在哪里 | 代码 |
|---|---|---|
| `struct.unpack("<H")` / `("<I")` | 读 `.EEG`/`.LOG` 头里的小端 u16/u32 | `src/eegstudio/ingest/nk.py:142-143`、`:200`；`src/eegstudio/ingest/nk_meta.py:45` |
| `numpy.memmap(dtype="<u2", mode="r")` | 只读映射 `.EEG` 数据区（样本 × (通道+1)） | `src/eegstudio/ingest/nk.py:220` |
| `numpy.memmap(dtype="<i2", mode="r")` | 原地映射旧 NPZ 里不压缩的 `digital.npy` | `src/eegstudio/ingest/raw_npz.py:91` |
| `numpy.lib.format.open_memmap` | 新建（`w+`）或续写（`r+`）`signal.npy` | `src/eegstudio/ingest/extract.py:126`、`:126` |
| `numpy.load(mmap_mode="r")` | 读 `signal.npy` | `src/eegstudio/ingest/scalp_record.py:24` |
| `numpy.array_equal` | 逐块核验复制结果 | `src/eegstudio/ingest/extract.py:126` |
| `numpy.lib.format.read_magic` / `read_array_header_1_0` / `_2_0` | 解析 ZIP 内 `.npy` 头 | `src/eegstudio/ingest/raw_npz.py:37-41` |
| `zipfile.ZipFile.getinfo` | 取 NPZ 成员的本地头偏移、确认不压缩 | `src/eegstudio/ingest/raw_npz.py:24-28` |
| `hashlib.sha256` | `signal.npy` 校验和；`patient_key` | `src/eegstudio/ingest/extract.py:29-34`；`src/eegstudio/ingest/nk_meta.py:87` |
| `hashlib.sha1` | 布局指纹；`source.root_id` | `src/eegstudio/ingest/channels.py:95`；`src/eegstudio/ingest/extract.py:133` |
| `os.replace` | `.partial` 原子改名为正式记录 | `src/eegstudio/ingest/extract.py:146` |
| `re` | sEEG/辅助通道名规则；PNT 时间、CMT 20 位时间串 | `src/eegstudio/ingest/channels.py:25-33`；`src/eegstudio/ingest/nk_meta.py:69`、`:163` |
| `datetime.strptime` | PNT 开始时间转 ISO | `src/eegstudio/ingest/nk_meta.py:71` |
| `pathlib.Path.rglob` | 递归找 `.EEG` | `src/eegstudio/ingest/plan.py:134` |
| `dataclasses.asdict` + `json` | 计划、记录元数据序列化 | `src/eegstudio/ingest/plan.py:115-118`；`src/eegstudio/ingest/extract.py:139-143` |
| `QThreadPool` / `QRunnable` / `pyqtSignal` | 导入页后台扫描和提取，结果用信号回到界面线程 | `src/eegstudio/ui/import_backend.py:28-44`、`:60-66` |
| `concurrent.futures.ProcessPoolExecutor` | 批处理多进程 | `src/eegstudio/project.py:237-241` |

### 2.11 关键代码摘录

**数据块解析**（普通分支和 EEG-1200A 分支共用一个循环；灵敏度代码取每个 10 字节通道项的最后一个 u16）：

src/eegstudio/ingest/nk.py:176-202

```
        blocks = []
        for ci in range(n_control):
            ca = r.u32(0x92 + ci * 20)
            n_data = r.u8(ca + 17)
            if n_data < 1:
                raise ValueError("no data block in control block")
            for di in range(n_data):
                da = r.u32(ca + 18 + di * 20)
                fs = r.u16(da + 0x1A) & 0x3FFF
                if ext_indices is not None:
                    if ext_sfreq and 1 <= ext_sfreq <= 100000:
                        fs = ext_sfreq
                    if n_control != 1 or n_data != 1:
                        raise ValueError("EEG-1200A with several control/data blocks is not supported")
                    indices, start = ext_indices, data_start
                    samples = (size - start) // ((len(indices) + 1) * 2)
                else:
                    n_ch = r.u8(da + 0x26)
                    if not 1 <= n_ch <= 255:
                        raise ValueError(f"invalid channel count {n_ch}")
                    indices = [r.u8(da + 0x27 + i * 10) for i in range(n_ch)]
                    start = da + 0x27 + n_ch * 10
                    samples = r.u32(da + 0x1C) * fs // 10
                table = r.raw(start - len(indices) * 10, len(indices) * 10)
                codes = tuple(struct.unpack("<H", table[i * 10 + 8:i * 10 + 10])[0] for i in range(len(indices)))
                names = tuple(labels[i] if i < len(labels) else f"UNK{i}" for i in indices)
                blocks.append(dict(fs=fs, samples=samples, indices=tuple(indices), names=names, start=start, codes=codes))
```

**ADC 值与 µV**（字 − 32768；增益来自文件头的规则，没有规则的通道拒绝换算）：

src/eegstudio/ingest/nk.py:234-255

```
    def read_adc(self, start: int, stop: int, columns=None) -> np.ndarray:
        """Signed ADC counts, int16, shape (channels, samples). ``columns`` are channel indices (not the event word)."""
        start, stop = max(0, start), min(self.samples, stop)
        cols = list(range(self.header.n_channels)) if columns is None else list(columns)
        if any(not 0 <= c < self.header.n_channels for c in cols):
            raise IndexError("channel column out of range")
        if stop <= start:
            return np.zeros((len(cols), 0), np.int16)
        block = np.asarray(self._words[start:stop][:, cols])  # (samples, ch) uint16
        return (block.astype(np.int32) - 32768).astype(np.int16).T.copy()

    def uv_per_count(self, column: int) -> float:
        g = self.header.uv_per_count(column)
        if g is None:
            raise ValueError(f"no verified gain for channel {self.names[column]!r} (sensitivity code 0x{self.header.sensitivity_codes[column]:04x}, "
                             f"gain word {self.header.gain_word}); cannot scale to uV")
        return g

    def read_uv(self, start: int, stop: int, columns=None) -> np.ndarray:
        cols = list(range(self.header.n_channels)) if columns is None else list(columns)
        adc = self.read_adc(start, stop, cols).astype(np.float32)
        return adc * np.array([self.uv_per_count(c) for c in cols], np.float32)[:, None]
```

**LOG 事件**（45 字节一条；子日志块补文字和微秒）：

src/eegstudio/ingest/nk_meta.py:121-141

```
        for index in range(n_blocks):
            normal = _log_block(stream, index, version, strict=True)
            sub = _log_block(stream, index + 22, version) if n_blocks <= 21 else []
            if sub and len(sub) != len(normal):
                sub = []
            for i, raw in enumerate(normal):
                description = raw[:20]
                try:
                    h, m, s = (int(raw[a:b]) for a, b in ((20, 22), (22, 24), (24, 26)))
                except ValueError as exc:
                    raise ValueError("invalid LOG event time") from exc
                onset = h * 3600 + m * 60 + s
                if sub:
                    description += sub[i][:20]
                    frac = sub[i][24:30]
                    if frac.isdigit():
                        onset += int(frac) / 1_000_000
                text = _decode(description).strip()
                if text:
                    events.append({"text": text, "time_seconds": onset})
        return events
```

**记录分型与布局指纹**：

src/eegstudio/ingest/channels.py:84-95

```
def record_type(infos: list[ChannelInfo]) -> str:
    """eeg_only | seeg_with_scalp | seeg_only | unknown."""
    seeg = sum(c.kind == SEEG for c in infos)
    scalp = has_core_19(infos)
    if seeg >= 8:
        return "seeg_with_scalp" if scalp else "seeg_only"
    return "eeg_only" if scalp else "unknown"


def layout_fingerprint(names: list[str]) -> str:
    """Stable id of an exact channel table (order and spelling), so one confirmation can be applied to all files."""
    return hashlib.sha1("\x1f".join(names).encode("utf-8")).hexdigest()[:16]
```

**按布局确认，必须有确认人**：

src/eegstudio/ingest/plan.py:155-189

```
def confirm_layout(plan: IngestPlan, layout: str, *, by: str, overrides: dict | None = None, include_aux: list[str] | None = None,
                   branches: list[str] | None = None, include_aux_seeg: list[str] | None = None, where_possible: bool = False) -> LayoutDecision:
    """Record a person's decision for one layout. ``overrides`` maps a source channel index to {"kind": ..., "name": ...}.
    ``branches``: which branches take the layout (``["eeg"]``, ``["seeg"]`` or both; unchanged when None). A branch the layout cannot go to (by the confirmed
    classification) is refused, unless ``where_possible`` (a bulk confirmation of many layouts: "these branches where the file allows them")."""
    if layout not in plan.layouts():
        raise KeyError(f"unknown layout {layout}")
    if not by.strip():
        raise ValueError("confirmation needs the name of the person who confirms")
    old = plan.decision(layout)
    for idx, o in (overrides or {}).items():
        if o.get("kind") not in (None, *KINDS):
            raise ValueError(f"bad kind {o.get('kind')!r}")
    if branches is not None:
        bad = [b for b in branches if b not in BRANCHES]
        if bad:
            raise ValueError(f"branches must be a subset of eeg, seeg (got {branches!r}; empty = not extracted)")
    # the new decision is checked as a whole before it replaces the old one (a refused confirmation leaves the old one as it was)
    d = LayoutDecision(overrides={str(k): dict(v) for k, v in (overrides or old.overrides).items()},
                       include_aux=list(include_aux if include_aux is not None else old.include_aux),
                       branches=[b for b in BRANCHES if b in branches] if branches is not None else list(old.branches),
                       include_aux_seeg=list(include_aux_seeg if include_aux_seeg is not None else old.include_aux_seeg))
    rep = plan.layouts()[layout][0]
    t = effective_type(rep, d)  # (with the overrides just given: the classification the person confirms; raises for duplicate names)
    can = branches_of_type(t)
    if branches is not None and not where_possible and not set(d.branches) <= set(can):
        raise ValueError(f"这种布局不能走 {'、'.join(b for b in d.branches if b not in can)} 支线（按确认的通道分类：{branch_reason(t)}）")
    if branches is not None and not branches:
        d.branches = []  # the person chose no branch: the files of this layout are not extracted
    else:
        d.branches = [b for b in d.branches if b in can] or default_branches(t)
    d.confirmed, d.confirmed_by = True, by.strip()
    d.confirmed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    plan.decisions[layout] = d
    return d
```

**续跑与分块复制**（`stream_copy`：一遍读盘写出各支线的信号；身份不变才从断点继续；先 flush 信号，再写进度）：

src/eegstudio/ingest/extract.py:42-96

```
def stream_copy(rec: NkRecording, record_id: str, sinks: list[tuple[list[int], Path]], *, chunk_samples: int, verify: bool, progress=None, cancelled=lambda: False,
                identity_extra: dict | None = None) -> None:
    """One streaming pass over the source file that fills ``<part>/signal.npy`` (int16, rows x samples) of every sink; ``sinks``: (source columns, partial folder).

    The file is read once for all sinks (the data area is interleaved by sample, so reading a few columns costs as much as reading all of them); a verification
    pass (optional) reads it once more and compares. Resumable: the progress of each sink is written after every chunk; a run resumes from the point every sink
    reached when the source and the columns are the same. The partial folders are created here."""
    union = sorted({c for cols, _ in sinks for c in cols})
    at = {c: i for i, c in enumerate(union)}
    rows = [[at[c] for c in cols] for cols, _ in sinks]
    identities, starts = [], []
    for cols, part in sinks:
        part.mkdir(parents=True, exist_ok=True)
        identity = dict(identity_extra or {}, cols=list(cols), samples=rec.samples)
        identities.append(identity)
        sig_path, prog_path = part / "signal.npy", part / "progress.json"
        done_to = 0
        if sig_path.exists() and prog_path.exists():
            prev = json.loads(prog_path.read_text(encoding="utf-8"))
            if prev.get("identity") == identity:
                done_to = int(prev["next_sample"])
        starts.append(done_to)
    done_to = min(starts) if all(starts) else 0
    mms = []
    for cols, part in sinks:
        if done_to == 0:
            mms.append(np.lib.format.open_memmap(part / "signal.npy", mode="w+", dtype=np.int16, shape=(len(cols), rec.samples)))
        else:
            mms.append(np.lib.format.open_memmap(part / "signal.npy", mode="r+"))
    try:
        for a in range(done_to, rec.samples, chunk_samples):
            if cancelled():
                raise Cancelled(record_id)
            b = min(rec.samples, a + chunk_samples)
            block = rec.read_adc(a, b, union)
            for mm, r in zip(mms, rows):
                mm[:, a:b] = block[r]
                mm.flush()
            for (_, part), identity in zip(sinks, identities):
                (part / "progress.json").write_text(json.dumps(dict(identity=identity, next_sample=b)), encoding="utf-8")
            if progress:
                progress(b / rec.samples * (0.5 if verify else 1.0), record_id)
        if verify:
            for a in range(0, rec.samples, chunk_samples):
                if cancelled():
                    raise Cancelled(record_id)
                b = min(rec.samples, a + chunk_samples)
                block = rec.read_adc(a, b, union)
                for mm, r in zip(mms, rows):
                    if not np.array_equal(mm[:, a:b], block[r]):
                        raise ValueError(f"{record_id}: verification failed between samples {a} and {b}")
                if progress:
                    progress(0.5 + b / rec.samples * 0.5, record_id)
    finally:
        del mms
```

**元数据只存文件名；`done.json` 最后写，然后原子改名**：

src/eegstudio/ingest/extract.py:131-146

```
    meta = dict(schema=1, gain_rule=GAIN_RULE_VERSION, gain_word=gain_word, kind=KIND, id=record.id, fs=record.fs, samples=record.samples, start_local=record.start_local, model=record.model,
                patient_key=record.patient_key, record_type=effective_type(record, decision), channels=channels,
                source=dict(name=src.name, root_id=hashlib.sha1(str(plan.root).encode("utf-8")).hexdigest()[:10], size=st.st_size, mtime_ns=st.st_mtime_ns,
                            layout=record.layout, source_channels=len(record.channels)),  # (no folder path: it may contain a patient's name; the import plan keeps the mapping locally)
                decision=dict(overrides=decision.overrides, include_aux=decision.include_aux, confirmed_by=decision.confirmed_by,
                              confirmed_at=decision.confirmed_at),
                extraction=dict(verified=bool(verify), created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                signal_sha256=_sha256_file(sig_path), skipped=[c.name for c in cp.skipped]))
    (part / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "seeg_registry.json").write_text(json.dumps(dict(source=src.name, fs=record.fs, samples=record.samples, contacts=seeg_rows,
                                                             note="sEEG signals are not copied here; the sEEG branch extracts them into its own record (seeg/extract.py)"),
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "doctor_events.json").write_text(json.dumps(dict(log=log, cmt=cmt), ensure_ascii=False, indent=1), encoding="utf-8")
    prog_path.unlink(missing_ok=True)
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    os.replace(part, final)
```

**重新扫描时沿用相同布局的确认**：

src/eegstudio/ui/import_backend.py:369-383

```
    def _on_scanned(self, plan: IngestPlan):
        old = self.plan
        carried = 0
        if old is not None:
            for fp in plan.layouts():  # a layout confirmed before (identical channel table) stays confirmed, with its edits
                d = old.decisions.get(fp)
                if d is not None and d.confirmed:
                    plan.decisions[fp] = d
                    carried += 1
        reset = plan.normalize_branches()  # (choices carried over from an older plan)
        self.plan, self._edits, self._busy = plan, {}, ""
        self._no21e = set(getattr(plan, "missing_21e", set()))
        self._selected = next((fp for fp, recs in plan.layouts().items() if recs[0].record_type != "seeg_only"), next(iter(plan.layouts()), ""))
        self._save()
        self._panel_open = True
```

### 2.12 已知限制与需要注意的地方

- **增益规则只在 6 个文件上与转换器核对过**：`0x1820` 处的字与增益的对应来自 6 个文件的转换器输出，该字段没有厂商文档；其余 7 种布局的核对（M0c）见 `PLAN_SEEG.md`。
- **多数据块**：普通分支里有多个控制块或数据块时，样本数取各块之和，内存映射却从第一块的数据起点开始连续映射（`src/eegstudio/ingest/nk.py:209-210`、`:220`）。只有当数据确实首尾相连时才对；代码没有检查这一点。真实文件里是否出现过多块，文档里没有记录（未核实）。
- **扫描遇到坏文件会整体失败**：`survey` 里 `read_header` 的异常没有被捕获（`src/eegstudio/ingest/plan.py:137`），一个不认识的 `.EEG` 会让整个扫描报错；`.PNT` 出错则被容忍（`:139-142`）。提取阶段则是单条失败、继续下一条。
- **`$A1`/`$A2` 等名字归为 `unknown`**（`docs/p1_p2_findings.md` §1），需要的话要在确认时手工改类别。
- **（P19 已修正）`ingest_manifest.json` 曾含扫描根目录的完整路径**：现在这个文件只写 `results` 和 `summary`，扫描根目录只留在工作文件夹的导入计划里（提取需要它），`tests/test_extract.py` 检查清单里没有源路径；`d-example\eegstudio` 下两个测试工作区里已有的清单也删掉了这一项。修正前的情况：`extract_batch` 把 `plan.root` 写进记录文件夹里的这个文件（`src/eegstudio/ingest/extract.py:238-238`）。如果扫描的根目录是某个患者的文件夹，路径里就有姓名。隐私测试只检查了 `meta.json` 和 `seeg_registry.json`（`tests/test_extract.py:194`）。默认记录文件夹在本机工作文件夹里，但把整个 `records/` 拷给别人之前应删掉这个文件。
- **`doctor_events.json` 原样保存 LOG/CMT 文字**，代码不过滤；评论里是否可能写有能识别身份的信息，取决于临床书写习惯（未核实）。
- **确认人姓名**（操作者，不是患者）会写进 `meta.json` 的 `decision.confirmed_by`。
- 命令行不能改通道类别和规范名，只有窗口可以（`src/eegstudio/cli.py:24-41`）。
- 记录 id 和工作文件夹里的 `records`、`import`、`group` 同层，没有防冲突（见 2.8）。

相关测试：`tests/test_nk.py`（头字段、字 − 32768、事件字不复制、未知代码拒绝、分块拼接）、`tests/test_nk_meta.py`（LOG 中文、CMT 槽和歧义、PNT 不返回身份、同一人跨病历号合并）、`tests/test_channels.py`、`tests/test_extract.py`（续跑、源文件变化重来、核验发现损坏、批次跳过 `seeg_only` 和未确认、不存目录）、`tests/test_import_backend.py`、`tests/test_project.py`。合成 NK 文件由 `tests/nkfile.py` 生成（普通分支 + `.21E/.PNT/.LOG/.CMT`），不含任何患者数据。

### 2.13 参考

- 旧勘查代码 `D:\Projects\Motion\Epilepsy\transferSoft\selected\survey_disk.py`：本章头文件解析和 PNT/LOG/CMT 解析的直接来源（`src/eegstudio/ingest/nk.py:3`、`src/eegstudio/ingest/nk_meta.py:3`）。它的模块说明写道，二进制布局依据 MNE-Python 的公开 Nihon Kohden 读取器（BSD-3-Clause）、Brainstorm 的格式研究，以及一个公开的 CMT 读取器改动（`survey_disk.py:3-4`）。
- MNE-Python 的 Nihon Kohden 读取器（`mne.io.read_raw_nihon`，模块 `mne/io/nihon/`）。仓库代码里没有引用它的具体版本或函数，`eegstudio` 也不依赖 MNE；与本章偏移量的逐项对应（未核实）。
- Brainstorm 的 Nihon Kohden 格式研究：仓库里只有上面这句提及，具体出处（未核实）。
- “公开的 CMT 读取器改动”：具体是哪个项目的哪次改动（未核实）。
- 官方转换器：BESA EEG Converter / ConversionManager（随 NK 软件提供，本机在 `D:\Projects\Motion\Epilepsy\NihonSup\ConversionManager`）；旧软件的调用方式见 `D:\Projects\Motion\Epilepsy\prep\src\eegprep\convert.py:14-37`，打包成 `raw_adc_npz_v1` 见 `D:\Projects\Motion\Epilepsy\prep\src\eegprep\raw_npz.py:42-50`。它是直接读取结果的比对基准（`PLAN_REFACTOR.md` §4.7）。
- 项目文档：`docs/p0_findings.md` §2、§9、§10（直接读取与转换器逐位一致、374 个文件头、灵敏度代码、分类统计）；`docs/p1_p2_findings.md` §1（接入实测、GB18030 先于 UTF-8、分组键、提取验证）；`docs/p9_findings.md` §1、§3（LOG 内容、混合批处理、sEEG 增益提醒）；`docs/p10_findings.md` §1（窗口导入、缺 `.21E` 的教训、隐私修正、CMT 评论）；`D:\Projects\Motion\Epilepsy\prep\PLAN_REFACTOR.md` §0.1、§4。
