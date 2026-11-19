# eegstudio

EEG 工作台 2.0（重构版）：接入 → 预处理（逐步可对比）→ 波形检查与分析 → 标注与判读。

- **使用手册**：[`docs/manual/使用手册.md`](docs/manual/使用手册.md)（HTML：`docs/manual/index.html`，或双击 `docs/manual/open_manual.cmd`）
- 计划与进度：`../prep/PLAN_REFACTOR.md`
- 各阶段的设计与发现：`docs/p0_findings.md` … `docs/p6_p7_findings.md`
- **启动**：双击 `start_app.cmd`（真实记录项目）或 `start_demo.cmd`（单记录演示）；命令行：`eegstudio app 记录目录 --work 工作目录 --operator 姓名`
- 测试：`.venv\Scripts\python.exe -m pytest`
