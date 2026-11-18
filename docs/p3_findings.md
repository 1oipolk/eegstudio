# P3 查看器核心：实现与发现（2026-11-18）

## 结构

| 层 | 位置 | 说明 |
|---|---|---|
| Qt 无关核心 | `viewer_core/` | `envelope`（min/max 金字塔、顶点生成）、`viewport`（视口、滚轮分类、分屏联动）、`display`（显示滤波、导联）、`quality_view`（掩码几何、概览条、坏段清单、人工覆盖）、`source`（信号源）、`viewmodel`（输出 `Packet`） |
| Qt 后端 | `ui/viewer_backend.py` | QObject：属性与槽；步骤快照在工作线程准备（`_Prepare`） |
| QML | `ui/qml/Viewer.qml`、`ui/wave_item.py` | 每通道一个场景图几何节点；工具栏、分屏、右侧抽屉（坏道清单 / 通道）、概览条 |
| 状态装配 | `ui/app.py` | `build_state` 把记录 + 处理结果装成 `ViewModel`；`open_viewer` |

信号源：`S0` 原始（`ReaderSource`，磁盘缓存的金字塔）、`S1`（同 S0，掩码是它的产物）、`S2/S3/S4/S5/S6`（`StepSource`，按需重算窗口，≤330 s）、`S7` 最终（`ArraySource`）。

## 显示规则（真实截图后修正）

第一版截图暴露三个可用性问题，已修：

1. **自动增益过小**：原先用全程 98 分位数，被少数伪迹和直流偏移拉大。改为 `2.5 × 中位数偏离基线`（`coarse_stats`），几秒的 5 mV 伪迹不影响增益（`test_auto_gain_ignores_a_few_large_artefacts`）。
2. **直流偏移**：每个信号源给出 `baseline()`（粗层包络中点的中位数）；显示时**仅显示用**地减去（数据不变）。高通显示滤波开启时不再减；S2（高通之前）使用原始记录的基线，S3 之后为 0；差值窗格按行中位数居中。
3. **串行**：每条曲线裁剪在自己行高的 ±0.45 之内，伪迹不会穿过相邻通道。

控件压缩：工具栏用 `CB/CK/CC/CL/CT` 紧凑组件；Basic 风格按钮默认隐含宽度 100，是抽屉被撑到 318 的原因，改为按内容定宽后抽屉固定 300（`spikes/viewer3_layout.py` 用 offscreen 平台检测，不开窗口）。

## 验收

- 单元/集成测试 154 项通过（`tests/test_envelope_large.py`、`test_display.py`、`test_quality_view.py`、`test_source.py`、`test_viewmodel.py`、`test_app_state.py`、`test_backend.py`）。
- 真实小窗口（1100×680，D3D11 默认适配器）27 项检查全部通过：整段 4 h 绘制、概览条、掩码着色、四条标签轨道颜色、步骤“计算中→出图”、叠加、差值（采样率不同时拒绝并提示）、隐藏通道、双极+显示滤波、长跨度回退并提示、无姓名拒绝覆盖、覆盖落盘含作者、Ctrl+滚轮缩放、Alt+滚轮增益、方向键、框选与光标。
- 性能：整段 4 h 金字塔刷新约 16 ms（中位数 15 ms，最大 16 ms）；2000 Hz 的 sEEG 含头皮记录（`DT0306AL`）建状态 2.3 s，整段渲染 22 ms。
- 截图：`out/viewer3_*.png`（git 忽略）。

## 未验证 / 遗留

- **触控板手势**（双指缩放/平移）：当前无触控板，只用鼠标验证；`PinchHandler` 与 `pixelDelta` 路径未实测。
- 图形后端：D3D11 用于所有窗口检查；OpenGL 曾最快但与早先绿屏事件相关，未再尝试。
- 布局确认界面属后续阶段；sEEG 增益沿用 0.09765625 µV/count 的假设（EEG 类型文件已逐点核验）。
- 显示滤波下拉框与脚本设置的预设不同步（只影响脚本触发，界面操作无此问题）。
