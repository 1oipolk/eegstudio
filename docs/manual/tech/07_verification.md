## 7. 验证与测试

### 7.1 三层验证

- **单元/后端测试**（`tests/`，pytest，约 450 项，全部用合成数据，不含患者数据）：`.venv\Scripts\python.exe -m pytest -q`，约 80 秒。Qt 后端在没有窗口的 `QCoreApplication` 里测（属性、槽、工作线程），不打开 GUI 窗口。
- **黄金测试**：`tests/test_pipeline_golden.py` 用旧引擎冻结的输出（`tests/golden/`，由 `spikes/freeze_golden.py` 生成）检查新流水线 8 种配置逐位一致；`tests/test_toggles.py` 检查去掉某些步骤后的行为。
- **真实窗口检查**（`spikes/*_check.py`）：在真实数据上开小窗口（D3D11），用合成的鼠标/键盘事件走完整流程，逐项打印 `[PASS]/[FAIL]`，并保存截图到 `out/`。它们会写工作文件夹，所以只在指定的测试工作区（`d-example\eegstudio\w1`、`test`）和 `out/` 下运行；在用户的测试项目上做的改动在检查结束时撤销（操作者名 `e2e-check`）。

### 7.2 单元测试清单

| 文件 | 测什么 |
|---|---|
| `test_nk.py`、`test_nk_meta.py`、`nkfile.py` | NK 读取器与侧车文件解析（合成的最小 NK 文件） |
| `test_channels.py`、`test_extract.py`、`test_raw_npz.py`、`test_legacy_package.py` | 通道分类、提取与核验、旧 NPZ 包 |
| `test_import_backend.py`、`test_project.py`、`test_project_backend.py` | 导入页流程、工作文件夹、批处理、记录表 |
| `test_pipeline_golden.py` | 与旧引擎逐位一致 |
| `test_bipolar_engine.py` | 双极：预设与自定义对的解析、缺电极的对被丢弃、掩码的派生；同一份数据下 S5/S6/最终信号逐位等于“对矩阵 × 保留参考的信号”（含 ASR、插值、残余保护）；报告与 `Fitted` 的行；预览与阶段 |
| `test_bipolar_flow.py` | 卡片按参考显示参数、对的文字编辑与校验、参考之前的签名不变；会话的运行、阶段包络的行数、过期判断；S8 读最终信号的拦截（预处理页、判读页、模型）；时间线状态（含旧结果的丢弃）和导出（EDF 通道名、掩码、`export.json`） |
| `test_reference_views.py` | 参考状态与可选导联的规则；左右两窗行数不同；导联被拒绝与改回原样；叠加/差值拒绝不同行；分析、ICA 与时间线拼接 |
| `test_qml_compile.py` | 所有 QML 文件在 `offscreen` 平台上编译通过（不开窗口；`tools/qml_check.py`） |
| `test_pipeline_order.py`、`test_toggles.py`、`test_pipeline_extra.py` | 步骤顺序规则、可去掉的步骤、稳健参考、整条流水线的因果性、保存的结果 |
| `test_session.py`、`test_workbench.py`、`test_step_run.py`、`test_group.py` | 存下的质量检测与 ASR 校准、逐步确认与失效、运行到此步（流式金字塔＝整段金字塔）、整个文件夹一起处理 |
| `test_cards_checks.py`、`test_prep_backend.py`、`test_ablation.py` | 步骤卡片与参数校验、检查项、预处理页后端、消融台 |
| `test_envelope.py`、`test_envelope_large.py`、`test_source.py`、`test_timeline.py`、`test_viewport.py`、`test_viewmodel.py` | 金字塔（从不隐藏峰值、采样点级连线、≥1 px）、信号源、时间线、视口、视图模型 |
| `test_display.py`、`test_analysis.py`、`test_ica.py`、`test_ica_view.py`、`test_analysis_backend.py` | 显示滤波与导联、Welch/时频（与手写 numpy Welch、理论值、scipy STFT 对照）、ICA |
| `test_quality_view.py`、`test_backend.py`、`test_timeline_state.py`、`test_timeline_backend.py`、`test_app_state.py` | 掩码与人工决定、坏道并集与调整、查看器后端、时间线状态 |
| `test_labels.py`、`test_group_labels.py`、`test_label_backend.py` | 标签规则（旧软件语义）、人工段即最终、撤销含决定、孤立决定清理、多记录合并与跨记录撤销、判读后端 |
| `test_detectors.py`、`test_dino_eeg_pure.py`、`test_s8.py` | 输入分支、缓存/续跑/取消、阈值、EventNet 辅助函数、DINO 的 numpy 部分、S7 输入与 S8 设置 |
| `test_export.py` | EDF+ 往返（自写读取器；装了 `pyedflib` 时再用它独立读一遍）、导出 EDF+/NPZ |
| `test_cli.py`、`test_manual.py` | 命令行；手册里的每条命令和选项都存在、每张图存在、HTML 能生成 |

### 7.3 真实窗口检查

| 脚本 | 数据 | 内容（项数） |
|---|---|---|
| `e2e11_check.py` | 真实 NKT 样本（6 个文件） | 导入 → 批处理 → 查看：阶段条、叠加、分屏、行滚动（42） |
| `e2e12_check.py` | 同上 | 一步一步：调色板、预览、参数边调边看、确认、全部运行（19） |
| `e2e14_check.py` / `e2e15_check.py` | `w1`：23 个文件、88.7 小时 | 一步一步 / 全部自动运行，时间线、手动标坏（33 / 14） |
| `e2e17_check.py` | `w1` | 流畅度阈值（整段单窗拖动 <20 ms 等）、密集掩码、拖动随页签（21） |
| `e2e18_check.py` | `w1` | 逐步“运行到此步”、整段阶段、标签页、框选与标线（31） |
| `e2e19_check.py` | 用户的测试项目（23 个 4 小时记录） | 一个时间线、记录下拉、跨记录拖动、时间线上判读、跨记录撤销、采样点级显示、所有记录的模型扫描（22） |
| `e2e20_check.py` | 测试项目 | 坏道并集、部分通道标坏、坏道泳道、行高、起/止/无、判读两栏（22） |
| `e2e21_check.py` | 测试项目 | 显卡检测、“更多”行、分析页标起止、调整坏段、导出 EDF+/NPZ 并读回（14） |
| `e2e22_check.py` | 测试项目 | 孤立决定清理、S8 设置同步、S7 输入扫描（8） |
| `doctor9_check.py`、`ica_check.py`、`viewer3/4_check.py`、`prep5_check.py` | 真实提取记录 | 记录页与医生标记、ICA、查看器和分析的早期检查 |

### 7.4 主要实测数字

| 项 | 数字 | 来源 |
|---|---|---|
| 与旧引擎一致 | 8 种配置差 0.0；NK 读取 374/374 文件头一致，EEG 类型文件逐点一致 | `docs/p1_p2_findings.md` |
| 整个文件夹（23 个文件、88.7 h） | 质量检测约 190 s；“运行到此步”每步 8–20 s；全部运行约 90 s | `docs/p12_findings.md`、`p14_findings.md` |
| 查看器（88.7 h 整段） | 拖动/滚轮每次 7–8 ms（单窗）、14–19 ms（两窗）；放大到 2 h 内约 2.5 ms | `docs/p13_findings.md`、`p17_findings.md` |
| 呈现帧率 | 独显 20 帧/秒、核显 14 帧/秒（每帧绘制 1–2 ms） | `docs/p17_findings.md` |
| 模型扫描（EventNet，RTX 5080） | 4 h 记录约 5 s；23 个记录第一次 60–85 s，读缓存约 5 s | `docs/p15_findings.md`、`p18_findings.md` |
| 导出（4 h、19 通道、250 Hz） | EDF+ 131 MB / 1.4 s；NPZ 262 MB / 0.4 s | `docs/p17_findings.md` |
