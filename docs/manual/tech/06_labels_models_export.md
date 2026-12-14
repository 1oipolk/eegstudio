## 6. 标签与判读、自动模型、导出

本章说明三件事：标签怎样保存、怎样审计、怎样变成“最终标签”（`labels/`）；自动检测模型怎样接入、预处理、缓存和换成候选（`detectors/`）；最终信号和标签怎样写成 EDF+ 或 NPZ（`io_edf.py`、`export.py`）。这三部分都不依赖 Qt，界面（`ui/label_backend.py`、`ui/prep_backend.py`、`ui/export_backend.py`）只调用它们。

文中的代码位置都相对于仓库根目录 `eegstudio/`，行号已按当前源码核对。模型目录 `D:\Projects\Motion\Epilepsy\DetectionModels` 不属于本仓库，引用时写出完整的目录名。

### 6.1 标签与判读

#### 6.1.1 基本原则

`labels/store.py` 开头的文档字符串（`src/eegstudio/labels/store.py:3-11`）列出了存储层强制执行的规则，后面各节都是围绕这些规则实现的：

- **最终事件只有两个来源**：一是人的决定（`decision_source = "human"`）；二是项目里显式开启的模型自动判别（`decision_source = "model_auto"`，并带出处）。医生标签、规则候选和模型候选不会因为保存、浏览或拖动阈值而变成最终事件。
- **每一步都要操作者姓名**，并追加写入审计日志，包括时间、操作者、动作、前后值，以及做这一步时模型轨道是否可见（`src/eegstudio/labels/store.py:145-148`、`:401-419`）。
- **每一步都能撤销和重做**，重启后撤销栈和重做栈从审计日志重建（`src/eegstudio/labels/store.py:85-107`）。
- **一段标签不能跨采集中断**；手动配对时，已经属于某个最终事件的标签会被拒绝；已接受区间内部的医生标签显示为“被覆盖”（covered），区间撤销后恢复（`src/eegstudio/labels/store.py:159-169`、`:370-375`、`:663-686`）。
- **“没有标签”不等于“没有发作”**：只有人标记了“审阅完成”，`seizure_status` 才可能是 `none`（`src/eegstudio/labels/store.py:789-795`）。

规划依据见 `D:\Projects\Motion\Epilepsy\prep\PLAN_REFACTOR.md` 第 6 节（6.1 最终标签的来源、6.2 医生标签的自动识别）。实现过程和真实数据上的检查记录在 `docs/p6_p7_findings.md`、`docs/p9_findings.md`、`docs/p15_findings.md`、`docs/p16_findings.md`、`docs/p18_findings.md`。

#### 6.1.2 四类对象：候选、草稿、决定、最终事件

| 对象 | 来源 | 是否可编辑 | 存放位置 |
|---|---|---|---|
| 医生候选（`track="doctor"`） | 医生 LOG 行经规则产生（`labels/rules.py`） | 只读；规则或 LOG 变了就重新计算 | 不存盘，每次打开时从 LOG 和 `rules` 重算（`src/eegstudio/labels/store.py:172-175`） |
| 模型候选（`track="model"`） | 检测器的事件，按当前阈值过滤（`detectors/registry.py:79-85`） | 只读 | 不存在 `labels.json` 里，只在内存中（`src/eegstudio/labels/store.py:347-349`）；来源是检测缓存 |
| 人工草稿（`track="manual"`） | 人框选或标起止得到的段 | 可编辑 | `labels.json` → `drafts` |
| 决定（decision） | 人对某个候选的判读：`accepted` / `rejected` / `uncertain` | 通过动作修改 | `labels.json` → `decisions` |
| 最终事件（final） | 只来自人的决定或显式开启的模型自动判别 | 可改边界、撤销、拆分、补终点 | `labels.json` → `finals` |

候选的数据类是 `Candidate`（`src/eegstudio/labels/rules.py:40-59`），字段为 `id`、`track`、`start`、`end`、`text`、`uncertain`、`score`、`channels`、`meta`。`start=None` 表示只有终点，`end=None` 表示只有起点；`kind` 属性据此返回 `span` / `start` / `end`。

各类 id 的生成方式：

| id 形式 | 生成位置 | 说明 |
|---|---|---|
| `doc-<10 位 sha1>` | `src/eegstudio/labels/rules.py:77-78` | 对 `角色|时间(3 位小数)|原文` 取 SHA-1；同一行文字在同一时刻的 id 稳定，所以医生竖线和候选能共用同一个 id |
| `man-0001` … | `src/eegstudio/labels/store.py:460-461`、`:501-502` | 计数器 `counters.draft` |
| `fin-0001` … | `src/eegstudio/labels/store.py:548-550` | 计数器 `counters.final` |
| `mdl-<10 位 sha1>` | `src/eegstudio/detectors/registry.py:82` | 对 `检测器名|起点取整|终点取整` 取 SHA-1；同一模型重扫得到的同一事件 id 不变，之前的决定仍然对得上 |
| `<记录 id>|<记录内 id>` | `src/eegstudio/labels/group.py:17`、`:83-84` | `GroupLabels` 对外使用的全局 id |

#### 6.1.3 文件：`labels.json`

每个记录的工作目录下有一个 `labels/` 文件夹（`src/eegstudio/ui/app.py:102-107` 中的 `make_store(record, work / "labels")`），里面有 `labels.json` 和 `audit.jsonl`。`labels.json` 先写临时文件 `labels.json.tmp`，再用 `os.replace` 原子替换（`src/eegstudio/labels/store.py:80-83`）。新建时的结构见 `src/eegstudio/labels/store.py:63-65` 和 `:77`：

| 键 | 内容 |
|---|---|
| `version` | 1 |
| `rules` | 产生医生候选所用的规则：`version`（`RULES_VERSION = 4`，`src/eegstudio/labels/rules.py:16`）、`onset_pattern`、`end_pattern`、`uncertain_pattern`、`pair_max_seconds`、`categories`（医生标记的类别表）。规则随标签一起保存，可直接在文件里修改 |
| `drafts` | `{man-xxxx: {id, track:"manual", start, end, text, uncertain, score, channels, meta:{by, at}}}` |
| `decisions` | `{候选 id: {verdict, final, by, at, note, model_visible, candidate}}`。`verdict` 为 `accepted` / `rejected` / `uncertain`；`final` 是接受后对应的 `fin-` id；`candidate` 是非医生候选的快照（医生候选为 `null`，可以从 LOG 重算），这样即使模型候选后来不在了，决定仍能还原它判的是什么（`src/eegstudio/labels/store.py:357-364`） |
| `finals` | `{fin-xxxx: {id, start, end, kind, pairing, decision_source, sources, note, by, at, provenance}}`。`kind` 为 `span`/`start`/`end`；`pairing` 为 `manual`/`auto`/`unpaired`；`decision_source` 为 `human`/`model_auto`；`sources` 是来源候选的 id 列表；`provenance` 记录来源轨道和文字，模型来源还记录分数、通道、检测器名、版本、阈值、权重哈希（`src/eegstudio/labels/store.py:719-723`） |
| `review` | `null`，或 `{complete:true, by, at, note}` |
| `settings` | `blind`（盲评）和 `model_auto`，默认值是 `enabled=False, threshold=0.9, min_channels=3, detector=""`（`src/eegstudio/labels/store.py:26`） |
| `counters` | `draft`、`final` 两个自增计数器 |
| `view` | 显示偏好，不是判读决定，**不写审计**：`hidden_categories`（列表里隐藏的类别），`marks`（`{标记 id: {show, category}}`，见下文“标记视图层”） |

时间会吸附到采样网格：`snap()` 按 `grid` 取整（`src/eegstudio/labels/store.py:150-151`），界面传入的 `grid` 是 `1/原始采样率`（`src/eegstudio/ui/app.py:107`）。`_check_span()` 要求至少给出一端，终点晚于起点，并且两端落在同一个 `coverage` 区间内（`src/eegstudio/labels/store.py:159-169`）。界面里每个记录的 `coverage` 就是整条记录（`make_store` 没有传 `coverage`），所以“不跨记录、不落在记录之间的间隔里”这条规则由 `GroupLabels` 检查（见下文）。

#### 6.1.4 文件：`audit.jsonl` 与撤销／重做

每个动作都经过 `_do()`：先取动作涉及对象的“前值”切片，执行动作，再取“后值”切片，然后追加一行审计、压入撤销栈、清空重做栈、保存 `labels.json`。动作新建的对象在“前值”里记为 `None`，撤销时会被删掉。

`src/eegstudio/labels/store.py:401-419`

```
    def _do(self, action: str, args: dict, touch: dict, fn, summary: str = "") -> object:
        who = self._need_operator()
        before = self._slice(touch)
        visible = not self.blind  # what the person saw when deciding (before this action may change it)
        result = fn()
        extra = result[1] if isinstance(result, tuple) else {}
        value = result[0] if isinstance(result, tuple) else result
        for key, ids in extra.items():  # ids created by the action: absent before
            before.setdefault(key, {}).update({i: None for i in ids if i not in before.get(key, {})})
            touch = {**touch, key: list(dict.fromkeys(list(touch.get(key, [])) + list(ids)))}
        after = self._slice(touch)
        self.seq += 1
        entry = dict(seq=self.seq, at=_now(), operator=who, action=action, args=args, summary=summary, model_visible=visible, before=before, after=after)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._stack.append(entry)
        self._redo.clear()
        self._save()
        return value
```

一行审计记录的字段：

| 字段 | 含义 |
|---|---|
| `seq` | 本记录内的递增序号 |
| `at` | UTC 时间，ISO 格式，精确到秒（`src/eegstudio/labels/store.py:33-34`） |
| `operator` | 操作者姓名；为空时动作被拒绝（“需要操作者姓名”） |
| `action` | 动作名，见下表 |
| `args` | 动作参数（如 `candidate`、`start`、`end`） |
| `summary` | 给人看的一句中文说明（如“人工段 00:12:03.0–00:13:10.5”） |
| `model_visible` | 做这一步时模型轨道是否可见（盲评时为 `false`） |
| `before` / `after` | 涉及的 `drafts`/`decisions`/`finals` 条目（以及需要时的 `review`、`settings`）的前后值 |
| `target` | 只在 `undo` / `redo` 行中出现：被撤销或重做的那一行的 `seq` |

动作名：`draft_create`、`draft_edit`、`draft_delete`、`manual_add`、`manual_remove`、`accept`、`accept_model_auto`、`reject`、`uncertain`、`reset`、`revoke`、`edit_final`、`pair`、`unpair`、`complete`、`blind`、`model_auto_config`、`review_complete`、`review_clear`，另有 `undo`、`redo`、`repair`。

撤销把条目的 `before` 写回状态，重做写回 `after`（`src/eegstudio/labels/store.py:421-445`）。两者本身也追加成审计行（`action="undo"/"redo"`，带 `target`）。重启时 `_load_audit()` 从头回放日志，重建两个栈：普通动作入撤销栈，`undo` 把目标移到重做栈，`redo` 移回去，`repair` 跳过。

`src/eegstudio/labels/store.py:85-107`

```
    def _load_audit(self) -> None:
        if not self.audit_path.exists():
            return
        by_seq: dict[int, dict] = {}
        for line in self.audit_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            self.seq = max(self.seq, e["seq"])
            if e["action"] == "undo":
                t = by_seq[e["target"]]
                self._stack.remove(t)
                self._redo.append(t)
            elif e["action"] == "redo":
                t = by_seq[e["target"]]
                self._redo.remove(t)
                self._stack.append(t)
            elif e["action"] == "repair":  # (a clean-up of the file, not something to undo)
                continue
            else:
                by_seq[e["seq"]] = e
                self._stack.append(e)
                self._redo.clear()
```

注意：标签状态本身来自 `labels.json`，审计日志只用来重建撤销／重做栈和显示历史，不会用来重算状态。

**清理孤立决定（`_repair`）**。`src/eegstudio/labels/store.py:109-125`：打开标签时，如果某条 `accepted` 决定指向的最终事件已经不存在，或者某条决定挂在一个已经不存在的人工草稿（`man-`）上，就把这些决定删掉，并以操作者 `eegstudio`、动作 `repair` 写一行审计（摘要“清理 n 条没有对应标签的判读记录”）。`repair` 不进撤销栈。起因见 `docs/p18_findings.md` 第 1 节：旧版 `add_manual` 的撤销范围漏掉了它新写的决定，撤销后决定还留着，记录页因此错误地显示“有判读”。现在 `add_manual` 的 `touch` 里包含决定（`src/eegstudio/labels/store.py:514-516`）。

#### 6.1.5 人工段就是最终标签：`add_manual` / `remove_manual`

P16 以后，判读页只保留“加段、删段、改起止”这几种操作（`docs/p16_findings.md` 第 6 节）。`add_manual` 在一次动作里完成三件事：建草稿、建最终事件（`decision_source="human"`，`pairing="manual"`，`sources=[草稿 id]`）、写一条 `accepted` 决定。如果只给了一端，就只留下一个“未完成”的草稿，之后传 `draft=` 补上另一端即可。

`src/eegstudio/labels/store.py:492-517`

```
    def add_manual(self, start: float | None, end: float | None, text: str = "", draft: str | None = None) -> str:
        """A seizure segment the person marked: with both ends it is a final event at once (decision of a person); with one end only it stays an
        unfinished draft until the other end is given. ``draft``: an unfinished draft this completes. Returns the final event's id (or the draft's)."""
        s, e = self._check_span(start, end)
        if draft is not None and (draft not in self.state["drafts"] or self.status_of(draft) == "accepted"):
            raise LabelError("没有这个未完成的人工段")

        def fn():
            if draft is None:
                self.state["counters"]["draft"] += 1
                cid = f"man-{self.state['counters']['draft']:04d}"
                self.state["drafts"][cid] = dict(id=cid, track="manual", start=s, end=e, text=text, uncertain=False, score=None, channels=[], meta=dict(by=self.operator.strip(), at=_now()))
            else:
                cid = draft
                self.state["drafts"][cid].update(start=s, end=e)
            if s is None or e is None:
                return cid, {"drafts": [cid]}
            fid = self._new_final_id()
            self.state["finals"][fid] = dict(id=fid, start=s, end=e, kind="span", pairing="manual", decision_source="human", sources=[cid], note=text, by=self.operator.strip(),
                                             at=_now(), provenance=dict(track="manual", text=text), modality=self.modality)
            self.state["decisions"][cid] = dict(verdict="accepted", final=fid, by=self.operator.strip(), at=_now(), note=text, model_visible=not self.blind,
                                                candidate=dict(self.state["drafts"][cid], channels=[]))
            return fid, {"drafts": [cid], "finals": [fid], "decisions": [cid]}

        touch = {"drafts": [draft], "decisions": [draft]} if draft else {}
        return self._do("manual_add", dict(start=s, end=e, draft=draft), touch, fn, f"人工段 {self._fmt(s)}–{self._fmt(e)}")
```

`remove_manual`（`src/eegstudio/labels/store.py:519-540`）同样一次动作完成：传入最终事件 id，或者传入已转正草稿的 id（会换成它的最终事件），就删掉这个最终事件、它所有来源候选的决定，以及来源中的人工草稿；医生或模型来源只是回到“未判读”。传入未完成的草稿时，调用 `delete_draft`。`unfinished()`（`src/eegstudio/labels/store.py:542-545`）返回还没有成为任何最终事件来源的草稿，包括只有一端的草稿，以及旧版留下的有两端但从未接受的草稿。

#### 6.1.6 旧版判读操作（存储层仍支持）

P16 简化了界面，但下面这些操作在存储层仍然保留，旧数据也照常读取：

| 方法 | 规则 | 位置 |
|---|---|---|
| `accept(cid, start, end, note)` | 已接受过或已是某个最终事件的来源时拒绝；可改边界；`pairing` 规则：一端缺失为 `unpaired`，人工候选或无终点候选为 `manual`，其余为 `auto` | `src/eegstudio/labels/store.py:555-574` |
| `reject` / `mark_uncertain` | 已接受的候选必须先撤销判读 | `src/eegstudio/labels/store.py:576-592` |
| `reset` | 回到待判读；已接受的走 `revoke` | `src/eegstudio/labels/store.py:594-605` |
| `revoke(fid)` | 删除最终事件，来源候选回到待判读，被它覆盖的医生标签重新出现 | `src/eegstudio/labels/store.py:607-618` |
| `edit_final` | 改边界；如果原来是 `model_auto`，改成 `human`，并在出处中记 `edited_from_model_auto=True` | `src/eegstudio/labels/store.py:620-633` |
| `pair(start_id, end_id)` | 需要一个单起点和一个单终点；任一方已有配对就拒绝；不能跨采集中断 | `src/eegstudio/labels/store.py:663-686` |
| `unpair(fid)` | 把一个完整区间拆成显式的单起点和单终点（`pairing="unpaired"`，规则刷新后仍保持不配对） | `src/eegstudio/labels/store.py:688-705` |
| `complete(fid, end)` | 给单起点事件补终点 | `src/eegstudio/labels/store.py:707-717` |
| `covered_by(c)` | 候选时刻严格落在某个完整最终区间内部，且不是该区间的来源时，显示为“被覆盖” | `src/eegstudio/labels/store.py:370-375` |

#### 6.1.7 审阅完成与 `seizure_status`

`src/eegstudio/labels/store.py:766-795`

```
    def mark_review_complete(self, note: str = "") -> None:
        """The person has looked at the whole record. The doctor's and the model's labels are references (nothing to do with them); only a segment of the
        person's that still lacks its start or end blocks it."""
        pend = self.unfinished()
        if pend:
            raise LabelError(f"还有 {len(pend)} 个未完成的人工段（只有起点或终点，或旧版留下的草稿）：补上/保存起止或删掉，再标记审阅完成")

        def fn():
            self.state["review"] = dict(complete=True, by=self.operator.strip(), at=_now(), note=note)

        self._do("review_complete", dict(note=note), {"review": True}, fn, "标记审阅完成")

    def clear_review(self) -> None:
        def fn():
            self.state["review"] = None

        self._do("review_clear", {}, {"review": True}, fn, "取消审阅完成")

    @property
    def review_complete(self) -> bool:
        r = self.state["review"]
        return bool(r and r.get("complete"))

    def seizure_status(self) -> str:
        """``seizure`` (at least one final event) | ``none`` (review complete, nothing final, nothing left uncertain) | ``unknown`` (everything else)."""
        if any(f for f in self.state["finals"].values()):
            return "seizure"
        if self.review_complete and not any(d["verdict"] == "uncertain" for d in self.state["decisions"].values()):
            return "none"
        return "unknown"
```

三种状态的含义：

| `seizure_status` | 条件 |
|---|---|
| `seizure` | 至少有一个最终事件（人工的或模型自动判别的） |
| `none` | 已标记审阅完成，没有最终事件，也没有任何 `uncertain` 决定 |
| `unknown` | 其他所有情况，包括从未审阅的记录 |

模块开头的文档字符串（`:11`）和 `docs/p6_p7_findings.md` 写的是“每个候选都已判读”才算审阅完成。这是 P16 之前的规则。按当前代码，审阅完成只要求没有未完成的人工段（`docs/p16_findings.md` 第 6 节），医生和模型的标签只作参考，不必逐条处理。多记录时，`GroupLabels.seizure_status()` 的规则是：任一记录为 `seizure` 则为 `seizure`；所有记录都是 `none` 才为 `none`；否则为 `unknown`（`src/eegstudio/labels/group.py:188-193`）。

#### 6.1.8 盲评与模型自动判别

- **盲评**：`set_blind`（`src/eegstudio/labels/store.py:726-730`）是可审计的动作。打开盲评后，`all_candidates`、`auto_items`、`candidate_items` 都不再返回模型候选（`:355`、`:285-286`、`:825`）。之后每条审计和决定都记录 `model_visible`。
- **模型自动判别**：`configure_model_auto(enabled, threshold, min_channels, detector)`（`:732-740`）。开启时阈值必须在 0.5–1.0 之间。`apply_model_auto()`（`:742-756`）只处理同时满足以下条件的模型候选：两端俱全、仍待判读、不是任何最终事件的来源、检测器名与配置一致（配置了的话）、`score ≥ threshold`、支持通道数 `≥ min_channels`。满足条件的候选通过 `accept(..., _source="model_auto")` 转为最终事件（动作名 `accept_model_auto`，`by` 记为 `model_auto`）。出处里写上阈值和最少通道数，界面上显示“模型自动”徽标，人工可以随时修改或删除。
- 界面开启自动判别时（`src/eegstudio/ui/label_backend.py:1007-1015`），`min_channels` 取 `max(当前最少通道数, 3)`。EventNet 的检测不带通道（`Detection.channels=()`，见 `src/eegstudio/detectors/eventnet.py:117`），所以从界面开启时，EventNet 的候选按代码不会被自动接受，只有 DINO-EEG 这类按通道报告的模型才可能通过。这一点是从代码推断的，`docs/` 里没有写。扫描完成后如果自动判别已开启，会自动应用一次（`src/eegstudio/ui/label_backend.py:1209-1209`）。

#### 6.1.9 医生 LOG 规则（`labels/rules.py`）

默认规则沿用旧软件的 `labels` 配置（`src/eegstudio/pipeline/default.toml:61-64`），并加上整词 `EEGs`、`Ss`（`src/eegstudio/labels/rules.py:21-28`）：

| 规则 | 默认值 |
|---|---|
| 起点 `onset_pattern` | 旧模式：整词 `SA[0-9*+\-]*`、整词 `seizure`/`sezure`（可带 s）、`癫痫`、`癲癇`、`发作`、`發作`；再加 `(?<![A-Za-z0-9_])(?:EEGs|Ss)(?![A-Za-z0-9_])`。匹配时不区分大小写 |
| 终点 `end_pattern` | `epc|end|(?:epc|end)|(?<![A-Za-z])(?:off|over)(?![A-Za-z])`（`:24`；旧模式 `epc|end` 外面再包一层，效果相同；2026-12-04 加 `off`、`over` 两个整词：`--OFF`、`EPC-OFF`、`over 1min` 算终点，`offset`、`recover` 不算） |
| 设备行 `device_pattern` | `RESET ON/OFF`、`MARK ON/OFF`、`A1+A2 …`、`REC START` 等记录仪自己的行（`DEVICE_PATTERN`）：**永远不产生起点或终点**（否则 `RESET OFF` 会被当成终点；本地 248 个文件里有 1 232 行这样的行） |
| 疑似／否定 `uncertain_pattern` | `\?`、`？`、`疑似`、`可能`、`否认`、`无发作`、`未见`、`history`、`\bno\b`、`\bnot\b`、`疑问` |
| 配对上限 `pair_max_seconds` | 600 s |

分类与配对：

- `markers_from_log`（`src/eegstudio/labels/rules.py:81-99`）**先判终点**：一行文字只要含终点词就是终点，不会当起点（所以 `EEGS end` 是终点）。其次判起点，其余行忽略。行内命中疑似词时，标记 `uncertain`。
- `doctor_candidates` 的自动配对只在**恰好有一个**合格终点时成立：

`src/eegstudio/labels/rules.py:106-125`

```
def doctor_candidates(markers: list[Marker], rules: dict | None, coverage) -> list[Candidate]:
    """Auto-pairing as in the legacy software: a start takes the end that lies between it and the next start, within ``pair_max_seconds``
    and without crossing an acquisition gap, **only if exactly one such end exists**. Ends that no start claimed become end-only candidates."""
    rules = rules or default_rules()
    starts = [m for m in markers if m.role == "start"]
    ends = [m for m in markers if m.role == "end"]
    used: set[str] = set()
    out = []
    for i, s in enumerate(starts):
        next_start = starts[i + 1].time if i + 1 < len(starts) else math.inf
        cand = [e for e in ends if s.time < e.time < next_start and e.time - s.time <= rules["pair_max_seconds"] and covered(s.time, e.time, coverage)]
        end = cand[0] if len(cand) == 1 else None
        if end:
            used.add(end.id)
        out.append(Candidate(s.id, "doctor", s.time, end.time if end else None, s.text, s.uncertain or bool(end and end.uncertain),
                             meta=dict(end_marker=end.id if end else None, end_text=end.text if end else None, evidence=[e.id for e in cand])))
    for e in ends:
        if e.id not in used:
            out.append(Candidate(e.id, "doctor", None, e.time, e.text, e.uncertain))
    return sorted(out, key=lambda c: c.time)
```

#### 6.1.10 医生标记的类别（`labels/doctor.py`）与 CMT 注释

医生写的是“点”，不是成对的起止（`docs/p9_findings.md` 第 1 节：5-6 盘 374 个文件共 11 539 行、2 098 种不同文字，一半以上是设备／系统行和电刺激行）。所以医生轨道画成一条标记一根竖线，按类别着色。`default_categories`（`src/eegstudio/labels/doctor.py:18-34`）定义 13 类，`classify` 按顺序取第一个匹配的类别（`:55-59`）：

| id | 名称 | 颜色 | 默认在列表中隐藏 | 模式要点 |
|---|---|---|---|---|
| `device` | 设备/系统 | `#9aa7b4` | 是 | `RESET ON/OFF`、`REC START`、`PAT `、`MARK ON/OFF`、`A1+A2`、`IMP CHECK`、`掉线`、`下机` |
| `end` | 终点词 | `#1f6fe0` | 否 | `end_pattern`（含 `off`、`over`） |
| `onset` | 发作起点词 | `#d0364a` | 否 | `onset_pattern` |
| `artifact` | 伪迹 | `#8a8a8a` | 否 | `arti?fact|atifact|伪迹|干扰` |
| `stim` | 电刺激 | `#6a8caf` | 是 | `^Stim (Start|Stop)` |
| `start` | 通用起点 | `#e08a00` | 否 | `^-*start` |
| `iid` | 发作间期放电/HFO | `#8b4fc4` | 否 | `IID`/`IED`（可带 a/s）、`^SW`、`HFO` |
| `fast` | 快活动 β | `#1f8f8a` | 否 | `β` |
| `state` | 背景/状态 | `#5b8a72` | 否 | `background`、`awake`、`asleep`、`eyes closed/open`、`stage` 等 |
| `eventkey` | 事件键/备注 | `#d4709a` | 否 | `^(L?Event|P_COMMENT)$` |
| `location` | 触点/脑区标注 | `#7a6a3a` | 否 | `[A-Za-z]'`、`^R?F\d` |
| `clinical` | 临床描述 | `#c2701a` | 否 | 含汉字 |
| `other` | 其他 | `#667789` | 否 | `.*` |

`end`、`onset` 两类排在伪迹、电刺激前面，这样规则产生的候选标记和竖线的类别一致，两者共用同一个 id（`doctor_lines` 用同样的 `marker_id(role, t, text)`，`:78-95`）。版本 3 有一处不一致：`end` 类别额外匹配行首的 `over`、`--OFF`，候选规则却不匹配，这类行画成终点线但不产生终点候选；版本 4 把 `off`、`over` 放进 `end_pattern`，两者一致。旧标签里存的版本 3 规则在打开时由 `upgrade_rules` 升级（人改过的模式保留，只加这两个词）。本地真实医生文字上的核对：多出的终点只有 `over` 6 行、`--OFF` 4 行、`OFF` 4 行、`over 1min` 3 行，原有的标记一个没少。

CMT 注释（`.CMT` 旁文件）由 `cmt_marks`（`src/eegstudio/labels/doctor.py:62-75`）换算成记录内的秒数：注释里是钟点，减去记录开始的钟点后对 86 400 取模，以处理跨午夜的记录；同时去掉 NUL 填充字符。CMT 注释一律归入 `clinical` 类。同一时刻（±3 s 内）设备产生的 `P_COMMENT` 行会被去掉（`:89-92`）。

#### 6.1.11 标记视图层（显示选择，不进审计）

- `set_category_shown`（`src/eegstudio/labels/store.py:198-205`）：只筛选列表中显示哪些类别。
- 波形上默认只画 `onset` 和 `end` 两类（`WAVE_CATEGORIES`，`:38`；`_on_wave`，`:261-265`）。
- `set_mark_view(mid, show, category)`（`:216-229`）：单独把一条标签放到波形上或拿下来，或者改用另一个类别的颜色。
- `set_mark_role(mid, role)`（`:231-250`）：人把一条医生标记设为 `start`、`end` 或 `none`。`start` 对应类别 `onset`，`end` 对应 `end`；`none` 会把规则判出的起止改成 `other`，或者去掉人之前的改动。设定只影响显示和“发作起止与自动判别”表（`all_items`，`:295-313`），不写审计，也不改变医生候选。

#### 6.1.12 多记录：`GroupLabels`（`labels/group.py`）

一个工作文件夹里的所有记录排在同一条时间线上。每个记录仍有自己的 `LabelStore`，标签、审计和撤销历史都留在各自的工作目录中。`GroupLabels` 对外使用时间线时间，并把每个动作路由到它所在的记录（`src/eegstudio/labels/group.py:1-9`）：

- id 为 `"<记录 id>|<记录内 id>"`，由 `_split` 解析（`:44-49`）。对外的时间等于记录内时间加上该段的 `offset`（`:90-101`）。
- `_at(t)` 找到包含时刻 t 的记录，落在记录之间的间隔里时拒绝（`:51-56`）。`_span(s, e)` 要求两端在同一记录内，否则报“一段标签不能跨记录边界”（`:69-78`）。`add_manual` 补端点时同样检查（`:288-299`）；`pair` 也要求两端在同一记录（`:365-372`）。
- 撤销／重做跨记录：会话内按动作先后记下记录 id（`_did`，`:86-88`）。重启后会话序列为空，就选最近一步（按 `at`）所在的记录（`_latest`，`:429-436`；`undo`/`redo`，`:438-456`）。多记录时，提示文字后面附上记录 id。
- 盲评、模型自动判别、审阅完成作用于所有记录，每个记录各自写审计（`:381-418`）。只要还有任何记录存在未完成的人工段，审阅完成就会被拒绝，并列出是哪些记录（`:400-412`）。
- `audit()` 合并所有记录的审计，每条加上 `record` 字段，按时间排序（`:195-199`）。

界面（`src/eegstudio/ui/label_backend.py`）总是包成一个 `GroupLabels`，单个记录也作为只有一段的时间线（`:78-80`、`:126-132`）。操作者姓名写到每个记录的存储上（`src/eegstudio/labels/group.py:118-121`）。

### 6.2 自动模型（检测器接口、EventNet、DINO-EEG、S8）

#### 6.2.1 设计要点

`detectors/base.py` 的文档字符串（`src/eegstudio/detectors/base.py:1-7`）定下了三条约定：

- 检测器声明自己需要什么：通道、采样率、窗长、上下文、输入分支描述（见 `DetectorSpec`）。
- 检测器返回带分数的原始检测，只保留**地板阈值**以上的结果。之后的阈值和“最少支持通道数”在已存的检测上实时过滤，不需要重算。
- 检测器有自己的输入分支：从原始记录读取微伏值，并套用质量掩码（掩码段为 NaN）；滤波、重采样和导联由适配器按模型训练时的方式自己完成。默认不用归档的最终信号，因为 S7 已经过 0.5–40 Hz 带通和降采样，与模型训练时的输入分布不同（`docs/p0_findings.md` 第 16 节，`docs/p18_findings.md` 第 2 节）。

规划见 `D:\Projects\Motion\Epilepsy\prep\PLAN_REFACTOR.md` 第 7 节（7.1 候选与现状，7.2 DINO-EEG 接入细节，7.3 验证数据与方法，7.4 接入方式）。

#### 6.2.2 接口：`DetectorSpec`、`Detection`、`Detector`

| 名称 | 字段或方法 | 位置 |
|---|---|---|
| `DetectorSpec`（冻结数据类） | `name`、`version`、`channels`（需要的单极电极名）、`fs`（模型输入采样率）、`window_s`、`context_s`（分块两侧多读的秒数）、`branch`（输入分支的文字描述，写入出处）、`floor`（保存的最低分数）、`optional`（允许缺失的电极） | `src/eegstudio/detectors/base.py:38-48` |
| `Detection` | `start`、`end`（记录内秒数）、`score`、`channels`（支持它的通道或双极对；不报告通道的模型为空）、`extra`；`to_json` / `from_json` | `src/eegstudio/detectors/base.py:51-64` |
| `Detector.params()` | 所有会改变结果数值的参数，进入缓存键 | `src/eegstudio/detectors/base.py:72-73` |
| `Detector.weights_hash()` | 权重文件哈希，进入缓存键和出处 | `src/eegstudio/detectors/base.py:75-76` |
| `Detector.load()` | 延迟载入模型（在这里才 `import torch`） | `src/eegstudio/detectors/base.py:78-79` |
| `Detector.run(read, a, b)` | 返回 `[a, b)` 块内的检测。`read(t0, t1, names)` 返回 `(通道数, 样本数)` 的 float64 微伏数组，采样率为记录原始采样率，掩码处为 NaN | `src/eegstudio/detectors/base.py:81-83` |
| `Detector.events(dets, threshold, min_channels)` | 从已存检测得到某个阈值下的事件；默认实现是过滤后调用 `merge_overlapping` | `src/eegstudio/detectors/base.py:100-103` |
| `merge_overlapping` | 合并互相重叠的检测：取最早起点、最晚终点、最高分数、通道并集 | `src/eegstudio/detectors/base.py:106-115` |
| `provenance(det)` | `detector`、`version`、`weights_hash`、`params`、`spec`、`branch_version` | `src/eegstudio/detectors/base.py:226-227` |
| `file_sha256_cached` | 大权重文件（DINO 2.6 GB）的 SHA-256，按（路径、大小、修改时间）缓存在 `~/.eegstudio/hash_cache.json`，取前 16 位 | `src/eegstudio/detectors/base.py:230-249` |

#### 6.2.3 两种输入：`BranchReader`（原始）与 `ResultReader`（S7）

- `BranchReader`（`src/eegstudio/detectors/base.py:119-159`）：调用 `record.read_uv` 读取原始微伏值（按记录自己的增益换算），只套用 `integrity_masks` 挑出的掩码（状态为 `invalid` / `unknown`，且原因含 `flat`、`saturation`、`nonfinite`、`manual`，或没写原因；灰色的 `filter_recovery`、预热、第二轮的 `composite_outlier` 等不挡，见 `03_quality.md` 3.12），掩码段写成 NaN，记录里没有的通道整行为 NaN。界面传入的掩码文件是结果目录里的 `fitted.json`（`src/eegstudio/ui/app.py:298`），也就是第一轮质量检测的掩码。
- **S8 运行多个模型，显示一个**（2026-11-26）：`detect.json` 的 `detectors` 是运行的模型列表。`LabelBackend` 把状态分成：`_run`（运行的模型）、`_detector`（显示的模型）、`_params`（每个模型自己的阈值和最少通道数）、`_all_scans`（模型 → 记录 → `ScanResult`；`_scans`、`_threshold`、`_min_channels` 是显示的那个模型的视图，旧代码照用）。`startScan` 对每个运行的模型各排一个任务（`_queue`，一个检测进程载入一次模型，依次跑），进度按模型数折算，一个模型失败（没装、没有 GPU）只记下原因，其余继续（`_job_errors`）；扫描结束后若显示的模型没有结果，就改显示第一个有结果的。`_apply_scan` 只把**显示的模型**的事件交给标签存储（`set_model_candidates`），没扫过这个模型的记录清空；所以波形上的标签、判读页的“模型”栏、概率曲线（`_sync_prob` 按显示的模型取）和阈值都跟着显示的模型走。模型候选的 id 含模型名（`registry.to_candidates`），不同模型的判读不会混。`setDetector` 改的是“显示”，`setRunDetector` / `set_scan_options(detectors=…)` 改“运行”（与预处理页同一份设置，经 `optionsChanged` / `detectChanged` 互相同步）。“允许模型自动判别”用显示的那个模型（`configure_model_auto` 记下它的名字）。指针 `last_scan.json` 在每个模型扫描完成和切换显示时写。
- **导出时选通道**（`export_records(channels=…)`，2026-11-25）：只写所选的行（最终信号的行名：电极，或双极的电极对；不分大小写），文件、坏段掩码（`_masks.tsv` 和 NPZ 的掩码数组）都只含这些行，`export.json` 的每条记录有 `channels`（写了的）和 `channels_left_out`，`contents.channels` 是所选的名单或 `"all"`；所选的一个也不在某条记录的结果里时这条记录进 `skipped` 并说明结果有哪些行。导出页“通道”一栏是每个行一个按钮（`ExportBackend.channelState`：所选记录的结果的行，在 `refresh` 里从 `fitted.json` 读，不在属性里读文件；`toggleChannel` 点一下去掉或恢复，全部亮着时列表为空＝全部写；`setChannels` 仍可用文字设）。
- **人工段的操作者和拖动**（2026-11-25）：任何需要操作者的决定在没有姓名时，`LabelBackend._guard`、`ViewerBackend`（坏道决定）、`PrepBackend`（确认）都发 `operatorNeeded` 信号，`Main.qml` 把右上角的“操作者”框变红 2.5 s 并给它焦点，页面上的提示写明“请先在窗口右上角填写操作者姓名”（以前只有“需要操作者姓名”一行小字，在抽屉里看不见，框选了也没有人工段）。`dragBoundary` 在拖动时只改查看器里这一项的起止（预览），`commitDrag`（`Viewer.qml` 在松开鼠标时调用）才把最后的起止作为一次 `_edit` 交给 store：一次拖动一条撤销、一条审计，被拒绝时回到原样并写明原因。
- `ResultReader`（`src/eegstudio/detectors/base.py:168-219`）：读取结果目录的 `processed.npy`（采样率为输出采样率，单位 µV，`mmap_mode="r"`），并套用 `quality.json` 里的最终掩码（同样只取 `integrity_masks`）。接口与 `BranchReader` 相同。由于 S7 已带限（例如 40 Hz 低通），对用宽带数据训练的模型未必合适。
- **数据指纹**决定缓存是否命中，所以必须标识数据本身，而不是路径：

`src/eegstudio/detectors/base.py:133-144`

```
    def fingerprint(self) -> str:
        """Identifies the DATA (not the path): sizes, channel names, the masks, and a hash of one second of signal at nine places of the first channel.
        Two recordings of the same length and layout must not share a cache entry."""
        if getattr(self, "_fp", None) is None:
            n, fs = self.record.samples, self.fs
            h = hashlib.sha1(json.dumps([n, fs, sorted(self.record.names), sorted((m["channel"], round(m["start"], 3), round(m["end"], 3)) for m in self.masks), BRANCH_VERSION]).encode())
            first = self.record.names[0]
            for k in range(1, 10):
                a = min(int(n * k / 10), max(n - int(fs), 0))
                h.update(np.ascontiguousarray(self.record.read_digital(a, a + int(fs), [first])).tobytes())
            self._fp = h.hexdigest()[:16]
        return self._fp
```

这样设计的原因见 `docs/p6_p7_findings.md`“一个差点没发现的缺陷”：最初的指纹只包含采样数和通道名，同样长度、同样通道的 4 小时记录共用了一个缓存目录，评估结果因此全部相同。`ResultReader` 的指纹以 `"final"` 开头（`:199-207`），所以两种输入分别缓存。`BRANCH_VERSION = 1`（`:16`），修改 `read_branch` 时要递增它，以作废旧缓存。

#### 6.2.4 扫描：分块、缓存、可续跑（`detectors/scan.py`）

缓存键是 `<检测器名小写，空格换成 _>_<14 位 sha1>`，哈希内容依次为检测器名、版本、权重哈希、`params` 哈希、数据指纹、范围（3 位小数）、分块长度（`src/eegstudio/detectors/scan.py:24-26`）。`plan_chunks` 把 `[a, b)` 切成长度为 `chunk_s` 的块，最后一块可以更短（`:29-34`）。

`src/eegstudio/detectors/scan.py:85-114`

```
    key = scan_key(det, reader, a, b, chunk_s)
    folder = Path(cache_dir) / key
    folder.mkdir(parents=True, exist_ok=True)
    chunks = plan_chunks(a, b, chunk_s)
    meta = dict(key=key, range=[a, b], chunk_s=chunk_s, chunks=len(chunks), **provenance(det))
    if not (folder / "meta.json").exists():
        _atomic(folder / "meta.json", meta)
    loaded = False
    dets: list[Detection] = []
    curves: list[dict] = []
    for i, (ca, cb) in enumerate(chunks):
        if cancelled and cancelled():
            raise ScanCancelled()
        f = folder / f"chunk_{i:04d}.json"
        if f.exists():
            payload = json.loads(f.read_text(encoding="utf-8"))
        else:
            if not loaded:
                det.load()
                loaded = True
            found, curve = det.run_curve(reader, ca, cb)
            payload = dict(range=[ca, cb], detections=[d.to_json() for d in found], **({"curve": curve} if curve else {}))
            _atomic(f, payload)
        dets += [Detection.from_json(d) for d in payload["detections"]]
        if payload.get("curve"):
            curves.append(payload["curve"])
        if progress:
            progress((i + 1) / len(chunks), f"chunk {i + 1}/{len(chunks)}")
    _atomic(folder / "done.json", dict(done=True, detections=len(dets)))
    return ScanResult(folder, meta, sorted(dets, key=lambda d: d.start), curves)
```

缓存目录 `<工作目录>/detections/` 的内容：

| 文件 | 内容 |
|---|---|
| `<key>/meta.json` | `key`、`range`、`chunk_s`、`chunks`，以及出处字段 `detector`、`version`、`weights_hash`、`params`、`spec`、`branch_version`；只在第一次扫描时写入 |
| `<key>/chunk_0000.json` … | 每个完成的块一个文件：`range`、`detections`（每条为 `start`、`end`、`score`、`channels`、`extra`），模型有逐点概率时还有 `curve`（`t0`、`dt`、`v`；EventNet 为平滑后的中心分数在每 0.25 s 内的最大值，`CURVE_HZ = 4`）；写临时文件后 `os.replace`（`_atomic`，`:73-76`） |
| `<key>/done.json` | `{done: true, detections: n}`；`load_cached` 只认有这个文件的目录（`:117-124`） |
| `last_scan.json` | 界面的扫描指针：`scans`（模型名 → 扫描目录，每个扫描过的模型一条）、`shown`（显示的模型）、`params`（每个模型的 `threshold`、`min_channels`）、`source`，另有显示的那个模型的 `folder`、`threshold`、`min_channels`（只有一个模型时的旧写法，旧文件仍能读）（`src/eegstudio/ui/label_backend.py:1208-1208`）；重新打开时据此恢复模型候选（`:1261-1295`），导出时也读它（`src/eegstudio/export.py:50-75`） |

概率曲线（视图“更多 ▾ → 概率曲线与阈值线”）由 `ScanResult.probability()` 给出：块里有 `curve` 的（EventNet）用它，类别为 `model`；只有框的模型（DINO-EEG）或旧缓存没有 `curve`，就由已存的检测框推出，每个时刻取覆盖它的框的最高分，类别为 `boxes`（图上标明“检测框分数包络”）。`EventNetDetector.params()` 带上 `curve_hz`，所以改版之前的扫描缓存不会被新扫描复用（旧结果仍能显示，只是退回框包络）。盲评时曲线和模型标签一起隐藏。

取消、崩溃或断电最多丢失正在运行的那一块。同样的任务再跑一次，会跳过已有的块文件。只有确实需要计算时才调用 `det.load()`，所以完全命中缓存时不载入模型。

#### 6.2.5 子进程：`registry.run_job` 与 `worker.py`

界面进程不导入 torch。扫描在独立的“检测环境”里以子进程方式运行：

`src/eegstudio/detectors/registry.py:18-71`

```
NAMES = ("EventNet", "DINO-EEG")
# the starting threshold and minimum number of supporting channels of each model (its official default; the person can move both afterwards)
DEFAULTS = {"EventNet": (0.44, 0), "DINO-EEG": (0.37, 1)}


def make_detector(name: str, **params) -> Detector:
    if name == "EventNet":
        from .eventnet import EventNetDetector
        return EventNetDetector(**params)
    if name == "DINO-EEG":
        from .dino_detector import DinoDetector
        return DinoDetector(**params)
    raise KeyError(f"unknown detector {name!r}")


def detector_python() -> str:
    """The isolated environment with torch: EEGSTUDIO_DETECT_PYTHON, else the development environment envs/detect/.venv, else the package's detect/."""
    env = os.environ.get("EEGSTUDIO_DETECT_PYTHON")
    if env:
        return env
    for cand in (ROOT / "envs" / "detect" / ".venv" / "Scripts" / "python.exe", ROOT / "detect" / "python.exe"):
        if cand.exists():
            return str(cand)
    return sys.executable


def available(name: str) -> tuple[bool, str]:
    """Whether a model's files and the detector environment are there (no torch import): (True, its folder) or (False, what is missing)."""
    from .paths import required_files
    py = detector_python()
    if not Path(py).exists():
        return False, f"没有检测环境 {py}（打包时用了 --no-detect？）"
    try:
        need = required_files(name)
    except KeyError:
        return False, f"未知模型 {name}"
    missing = [str(p) for p in need if not p.exists()]
    return (False, "缺少 " + "、".join(missing)) if missing else (True, str(need[0].parent))


def final_problem(name: str, rows: list[str]) -> str:
    """Why the model ``name`` cannot read a final signal with these rows ("" when it can)."""
    if not rows:
        return ""
    try:
        ok, why = make_detector(name).accepts_final(list(rows))
    except KeyError:
        return ""
    return "" if ok else why


def display_names() -> list[str]:
    """NAMES for the model drop-downs, with “（未安装）” after the ones whose files are missing."""
    return [n if available(n)[0] else f"{n}（未安装）" for n in NAMES]
```

- `ROOT` 是仓库根目录（`src/eegstudio/detectors/registry.py:16`，`parents[3]`）。解释器的查找顺序：先用环境变量 `EEGSTUDIO_DETECT_PYTHON`（打包版的启动脚本设成 `detect\python.exe`），其次 `<仓库>/envs/detect/.venv/Scripts/python.exe`，再其次 `<根目录>/detect/python.exe`（打包版的布局），最后退回当前解释器。`available(name)` 只检查检测环境的解释器和模型文件在不在（不导入 torch），返回 `(True, 目录)` 或 `(False, 缺少什么)`；`display_names()` 给下拉框用，没装好的模型后面加“（未安装）”，扫描前 `LabelBackend.startScan` 也先检查它。模型文件的位置由 `detectors/paths.py` 决定：设置了 `EEGSTUDIO_MODELS`（打包版）时在它下面，否则是开发机上的模型目录（第 8 章）。检测环境 `envs/detect/pyproject.toml` 固定了 `torch==2.11.0`（cu128 源）、torchvision、numpy、scipy。本机 `.venv` 里另外装了 DINO 需要的 timm 1.0.31、einops 0.8.2、addict 2.4.0（`pyproject.toml` 没有列出这几个包）。环境说明见 `docs/p0_findings.md` 第 12 节。
- `run_job`（`src/eegstudio/detectors/registry.py:88-126`）把任务写成临时 `job.json`，以 `python -X utf8 -u worker.py job.json` 启动子进程（`:94`），逐行读取 stdout 上的 JSON：进度行为 `{"progress", "msg"}`，结束行为 `{"done": true, ...}` 或 `{"error": ...}`。取消时由一个监视线程每 0.2 s 检查一次，然后 `terminate()` 子进程（`:101-106`），已完成的块留在缓存中。出错时抛出 `RuntimeError`，消息取 worker 的错误文本或 stderr 的最后 800 个字符。
- `worker.py` 把 `src/` 加到 `sys.path`（`src/eegstudio/detectors/worker.py:14`）。任务可以是单个记录，也可以是 `records: [...]` 列表；后者只载入一次模型，依次扫描（`:3-6`、`:52-78`）。一个记录失败不影响其余记录，失败项列在 `failed` 里（`:70-72`）。每个记录的 `source` 为 `"raw"`（`BranchReader`，默认）或 `"final"`（`ResultReader`，需要 `result` 目录），见 `scan_one`（`:29-49`）。默认分块长度为 1200 s（`:57`）。
- `to_candidates`（`src/eegstudio/detectors/registry.py:79-85`）把某个阈值下的事件变成 `track="model"` 的候选。文字为 `"<模型名> <分数>"`，`meta` 中有 `detector`、`version`、`threshold`、`weights_hash`。

界面里的扫描入口（`src/eegstudio/ui/label_backend.py:1095-1162`）：“全段判别”扫描所有记录，`chunk_s=1200`；“判别选区”扫描选区所在的记录，两侧各加 30 s，`chunk_s=3600`。拖动阈值时调用 `setThreshold`，阈值被限制在 0.2–0.99（`:1081-1084`），然后 `_apply_scan` 在已存检测上重新过滤（`:1233-1243`）。命令行入口是 `eegstudio scan`（`src/eegstudio/cli.py:160-175`）。

#### 6.2.6 EventNet 适配器（`detectors/eventnet.py`）

来源：`D:\Projects\Motion\Epilepsy\DetectionModels\RobustSeiz-main\Model\EventNet` 是 EPFL 对 Seeuws 等人 EventNet 的 SzCORE 复现（上游 `esl-epfl/eventnet_2024`，提交号在 `UPSTREAM_COMMIT` 中，为 `d13866820f436b1d767ef7f27a5419a7735efa5b`）。许可证为 MIT（`LICENSE`：Copyright (c) 2024 Jonathan Dan (ESL-EPFL)）。`CITATION.CFF` 列出的作者是 Nick Seeuws（KU Leuven）、Clément Samanos、Jonathan Dan（EPFL-ESL），DOI 为 10.1109/TBME.2024.3375759。`MODEL.md` 的说明：一维 U-Net，约 170 万参数，有事件中心和事件时长两个输出头；输入为 19 导单极、原始 µV、不滤波、256 Hz；120 s 不重叠窗，两侧各 128 个采样点上下文；输出先做高斯平滑（σ = 100 个采样点），再 `find_peaks`（高度 0.44，间距 60 s），时长头乘以 5 min；训练数据是 TUSZ v2.0.3 的 train 和 dev（维护者的说法，无法独立核实）。适配器从 `.../eventnet/src` 导入 `eventnet.utils.load_model`（`src/eegstudio/detectors/eventnet.py:25`、`:64-75`），权重哈希取自 `model.pth`（`:61-62`）。

参数：

| 参数 | 值 | 位置 |
|---|---|---|
| 通道与顺序 `ORDER19` | `Fp1 F3 C3 P3 O1 F7 T3 T5 Fz Cz Pz Fp2 F4 C4 P4 O2 F8 T4 T6`（`epilepsy2bids` 顺序） | `src/eegstudio/detectors/eventnet.py:24` |
| 模型采样率 `FS` | 256 Hz | `:26` |
| 窗长 `WINDOW_S` | 120 s | `:27` |
| 上下文 `PAD` | 每侧 128 个采样点 | `:28` |
| 最长时长 `MAX_DURATION` | `256 × 60 × 5` 个采样点（300 s） | `:29` |
| `spec` | 名称 `EventNet`，版本 `szcore-released`，`context_s = 1.0`，地板分数 0.2 | `:50-51` |
| 设备与批量 | `device="cuda"`（没有 CUDA 时退回 CPU），`batch=8` | `:53`、`:72` |
| `params()` | `window_s=120, pad=128, smoothing_sigma=100, min_peak_distance_s=60, window_alignment="chunk start", device_independent=True` | `:58-59` |
| 默认阈值 | 0.44（与官方 `main.py` 中的 `thresh=0.44` 相同），最少通道 0 | `src/eegstudio/detectors/registry.py:20`（`DEFAULTS`） |

预处理与后处理用到的函数：

- `car_masked`（`src/eegstudio/detectors/eventnet.py:33-40`，numpy）：对每个采样点，只用有限值通道求平均并减去；非有限值置 0；有限值通道少于 3 个的采样点整列置 0。
- `resample_to`（`:43-46`）：调用 `scipy.signal.resample_poly`，升降采样比按最大公约数约分（例如 500→256 Hz 为 up=128、down=250），采样率已是 256 Hz 时不做。
- 推理（`_infer`，`:77-86`）：在 `torch.no_grad()` 下按批量 8 前向，输出事件中心序列和相对时长序列。
- 峰值（`:109-111`）：`scipy.ndimage.gaussian_filter1d(centres[k], 100)`，然后 `scipy.signal.find_peaks(sm, height=0.2, distance=256*60)`。

`src/eegstudio/detectors/eventnet.py:91-118`

```
    def run_curve(self, read, a: float, b: float) -> tuple[list[Detection], dict | None]:
        self.load()
        ctx = self.spec.context_s
        t0, t1 = max(0.0, a - ctx), min(read.duration, b + ctx)
        x = read(t0, t1, list(ORDER19))
        if np.isfinite(x).any(axis=0).sum() == 0:
            return [], None
        data = resample_to(car_masked(x), read.fs).astype(np.float32)
        n_win = int(np.ceil((b - a) / WINDOW_S))
        L = WINDOW_S * FS
        windows = np.zeros((n_win, len(ORDER19), L + 2 * PAD), np.float32)
        for k in range(n_win):
            lo = int(round((a + k * WINDOW_S - t0) * FS)) - PAD
            seg = data[:, max(lo, 0): lo + L + 2 * PAD]
            windows[k, :, max(-lo, 0): max(-lo, 0) + seg.shape[1]] = seg
        centres, durations = self._infer(windows)
        out, smooth = [], []
        for k in range(n_win):
            sm = gaussian_filter1d(centres[k], 100)
            smooth.append(sm)
            peaks, props = find_peaks(sm, height=self.spec.floor, distance=FS * 60)
            for p, h in zip(peaks, props["peak_heights"]):
                dur = float(durations[k][p]) * MAX_DURATION / FS  # seconds
                centre = a + k * WINDOW_S + p / FS
                if not (a <= centre < b):
                    continue
                out.append(Detection(max(0.0, centre - dur / 2), min(read.duration, centre + dur / 2), float(h), (), dict(centre=centre, duration=dur)))
        return out, self._curve(smooth, a, b)
```

每个峰值变成一条检测：中心 ± 时长/2，裁剪到记录范围内，分数取峰高，不带通道，`extra` 记录 `centre` 和 `duration`。只有中心落在 `[a, b)` 内的峰才保留，所以相邻块不会重复报告同一个事件。某个阈值下的事件由基类 `events()` 过滤后，用 `merge_overlapping` 合并。

与官方代码的差异（`src/eegstudio/detectors/eventnet.py:6-10` 中写明，并通过 `params()` 写进出处；官方代码见 `DetectionModels/RobustSeiz-main/Model/EventNet/eventnet/src/eventnet/utils.py`）：

| 项目 | 官方（`utils.py` / `main.py`） | 本适配器 |
|---|---|---|
| 共同平均 | 数据集转换时对 19 个通道求平均 | 每个采样点只对未被掩码的通道求平均，掩码通道以 0 输入（否则一个坏通道会污染全部 19 个） |
| 窗口起点 | `window_idx` 从第 256 个采样点（1 s）开始；最后一个不完整的窗被丢弃（`utils.py` 第 24–25 行），末尾不预测 | 从块起点开始的连续 120 s 窗；最后一个窗不足时补零，照样预测 |
| 阈值 | `find_peaks(height=0.44)` 后直接生成样本级掩码 | 先以地板 0.2 保存所有峰，再在界面里按阈值过滤。`find_peaks` 的 `distance` 规则先保留较高的峰，较低的峰不会挤掉较高的峰，因此按推断，0.44 以上的峰集合与官方相同（这一点没有单独做测试） |
| 输出形式 | 样本级 0/1 掩码；越过窗边界的事件写进相邻窗（`utils.py` 第 59–66 行） | 事件（起止、分数），裁剪到记录范围 |
| 采样率 | 输入要求本来就是 256 Hz | `resample_poly` 从记录原始采样率（如 500 Hz）转换 |

性能：P1 一条 4 小时、500 Hz 的记录，在 RTX 5080 上推理约 0.9 s（`docs/p0_findings.md` 第 12 节）；含启动约 5.6 s（`docs/p15_findings.md` 第 5 节）。测试项目 23 个记录、88.7 小时：第一次 84 s，之后读缓存 7 s；共 936 个原始检测，阈值 0.44 时 14 个事件（同上）。S7 输入跑完 23 个记录用 56 s、得到 16 个事件，原始输入为 14 个事件（`docs/p18_findings.md` 第 3 节）。

#### 6.2.7 DINO-EEG 适配器（`detectors/dino_detector.py`、`detectors/dino_eeg.py`）

来源：`D:\Projects\Motion\Epilepsy\DetectionModels\DINO_EEG\`，其中 `DINO_EEG.pth`（约 2.6 GB）是权重，`DINO-EEG-main/` 是官方代码。权重目录的 `readme.md` 给出的论文题目是 "DINO-EEG: Event-level and montage-robust seizure detection in clinical EEG"，说明模型用 TUSZ 训练。代码 README 的标题相同，权重下载地址为 Zenodo `records/19159105`。`2_dino_eeg/README.md` 用的是另一个标题："DINO-EEG: Leveraging Object Detection Models for Seizure Event Detection and Type Classification"，并说明实现基于 IDEA-Research/DINO。两份 README 都没有给出作者、期刊或年份。**仓库里没有任何 LICENSE 文件**（已在 `DINO-EEG-main` 中查找，没有找到），所以只限本地研究使用，代码和权重都不进本仓库（`PLAN_REFACTOR.md` §7.2，`docs/p0_findings.md` 第 16 节）。

模型结构（`docs/p0_findings.md` 第 16 节）：Swin-L 384（22k）骨干的 DINO，900 个查询，6+6 层，4 个特征层级，5 个类别，2.19 亿参数。在 torch 2.11 上加载，0 个缺失键、0 个多余键。

参数：

| 参数 | 值 | 位置 |
|---|---|---|
| 读取的电极 `CHANNELS` | `Fp1 Fp2 F3 F4 C3 C4 P3 P4 O1 O2 F7 F8 T3 T4 T5 T6 A1 A2 Fz Cz Pz`；`A1`/`A2` 为可选 | `src/eegstudio/detectors/dino_detector.py:15`、`:19-20` |
| TCP 双极对 | 22 对（如 `FP1-F7`、`A1-T3`、`T4-A2`）；缺电极的对跳过（sEEG 文件里的头皮导联没有 A1/A2，只有 20 对） | `src/eegstudio/detectors/dino_eeg.py:32-36`、`:126-129` |
| 模型采样率 `FREQUENCY` | 200 Hz | `src/eegstudio/detectors/dino_eeg.py:27` |
| 频点数 `N_FREQ` | 64 | `:28` |
| 窗长／步长 | 200 s / 100 s（`DinoConfig`；600 s 窗在 P1 一条记录上漏检了一次已审核的发作） | `:53-54` |
| 带通／陷波 | 0.1–70 Hz；陷波 50 Hz | `:57-58` |
| 批量 | 4 | `:56` |
| `spec` | 名称 `DINO-EEG`，版本 `official-2026`，`window_s=200`，`context_s=100`，地板分数 0.2 | `src/eegstudio/detectors/dino_detector.py:19-20` |
| `params()` | `window_s`、`stride_s`、`notch_hz`、`band`、`floor`、`nms_iou=0.0` | `src/eegstudio/detectors/dino_detector.py:28-29` |
| 默认阈值 | 0.37（与官方脚本 `--threshold` 默认值相同），最少通道 1 | `src/eegstudio/detectors/dino_eeg.py:55`、`src/eegstudio/detectors/registry.py:20`（`DEFAULTS`） |

信号侧预处理（numpy 和 scipy.signal，不依赖 torch）：

`src/eegstudio/detectors/dino_eeg.py:113-130`

```
def tcp_signals(channels: dict[str, np.ndarray], fs: float, notch_hz: float | None = 50.0, band=(0.1, 70.0)) -> dict[str, np.ndarray]:
    """Resample to 200 Hz, optional notch, band-pass (zero phase), then the TCP bipolar pairs that can be built."""
    chans = {_canon(k): np.asarray(v, np.float64) for k, v in channels.items()}
    g = gcd(int(round(fs)), FREQUENCY)
    up, down = FREQUENCY // g, int(round(fs)) // g
    out = {}
    sos = butter(4, [band[0], band[1]], btype="band", fs=FREQUENCY, output="sos")
    nb = iirnotch(notch_hz, Q=30, fs=FREQUENCY) if notch_hz else None
    for k, v in chans.items():
        x = resample_poly(v, up, down) if (up, down) != (1, 1) else v
        if nb is not None:
            x = filtfilt(*nb, x)
        out[k] = sosfiltfilt(sos, x)
    pairs = {}
    for a, b in TCP_PAIRS:
        if a in out and b in out:
            pairs[f"{a}-{b}"] = (out[a] - out[b]).astype(np.float32)
    return pairs
```

整个处理链：

- 掩码：`DinoDetector.run`（`src/eegstudio/detectors/dino_detector.py:40-67`）先把 NaN 换成 0，构造双极对之后，再把含有被掩码电极的那一对在对应时间段置 0（`:52-60`，按 `read.fs / 200` 把时间索引映射回原始采样）。
- 滤波：`scipy.signal.resample_poly` 重采样到 200 Hz；`iirnotch(50, Q=30)` 加 `filtfilt` 做零相位陷波；4 阶 Butterworth 带通（`butter(..., output="sos")`）加 `sosfiltfilt` 做零相位滤波。
- STFT 图像（`stft_image`，`src/eegstudio/detectors/dino_eeg.py:133-139`）：`scipy.signal.stft(nperseg=200, scaling="spectrum")`，即 1 s 窗、默认 50% 重叠、0.5 s 步长。取幅值和前 64 个频点，每列除以列和以归一化，0 值替换为 1e-8。
- 推理（`_run_images`，`:194-209`）：`util.misc.nested_tensor_from_tensor_list` 组批，模型输出经检查点自带的后处理 `post["bbox"]` 换算成秒，只保留 `score ≥ threshold` 的框。适配器把 threshold 设为地板 0.2（`src/eegstudio/detectors/dino_detector.py:23`）。
- 长记录分窗（`detect_pairs`，`src/eegstudio/detectors/dino_eeg.py:211-226`）：窗长 200 s、步长 100 s；记录不长于一个窗时整段只算一次。
- 通道内 NMS（`channelwise_nms`，`:150-162`）：同一双极通道内按分数从高到低保留框，与已保留框的 IoU 大于 0 的框丢弃。
- 跨通道合并（`merge_across_channels`，`:165-180`，官方规则）：分数 ≥ 阈值的框按起点排序；后一个框的起点只要早于当前组的最晚终点就并入同一组。每组得到一个事件：取最早起点、最晚终点、**最低分数**、通道并集、首框的类别。
- 适配器只保存 NMS 后的逐通道框（每条检测一个通道，`extra.category`），并且只保留中心落在 `[a, b)` 内的框（`src/eegstudio/detectors/dino_detector.py:63-67`）。`events()` 被重写为在已存框上执行官方的跨通道合并，然后按 `len(channels) ≥ min_channels` 过滤（`:69-72`）。阈值和最少通道数因此可以随时改动，不需要重算。

模型加载（`load_model`，`src/eegstudio/detectors/dino_eeg.py:73-103`）：`torch.serialization.add_safe_globals([argparse.Namespace])` 之后，用 `torch.load(..., weights_only=True)` 读取检查点；用检查点自带的 `args` 调用 `models.dino.dino.build_dino`。构建期间临时替换 `torch.load`，遇到 ImageNet Swin-L 权重时返回空字典（`:87-98`），因为完整检查点会覆盖这些权重。之后以 `strict=False` 载入状态字典，再检查缺失键和多余键，只要有一个就报错（`:99-102`）。

与官方 `run_edf_to_tcp_predictions.py` 的差异（`src/eegstudio/detectors/dino_eeg.py:4-9`，`docs/p0_findings.md` 第 16 节；官方脚本对应位置为第 126、270–284 行）：

| 项目 | 官方脚本 | 本适配器 |
|---|---|---|
| 加载检查点 | `torch.load(..., weights_only=False)`（pickle，可能执行任意代码） | `weights_only=True`，只放行 `argparse.Namespace` |
| 可变形注意力 | 需要编译 CUDA 扩展 `MultiScaleDeformableAttention` | 用仓库自带的纯 PyTorch 实现 `ms_deform_attn_core_pytorch`，通过一个替身模块注入 `sys.modules`（`:62-70`）；速度更慢 |
| Swin 预训练权重 | `build_dino` 尝试读取 ImageNet 权重 | 换成空字典，由完整检查点覆盖 |
| 工频陷波 | `raw.notch_filter(60)`（模型在 60 Hz 数据上训练） | 50 Hz，可作为参数修改 |
| 带通 | MNE `raw.filter(0.1, 70)`（FIR） | 4 阶 Butterworth，零相位 |
| 坏道 | pyprep `NoisyChannels` 找坏道并插值 | 不插值；质量掩码对应的双极对在掩码段置 0 |
| 长度 | 整个记录一次送入 | 200 s 窗、100 s 步长 |
| 阈值 | 推理时直接按 0.37 截断 | 以 0.2 保存，界面里调整 |

性能与窗长（`docs/p0_findings.md` 第 16 节，P1 一条 4 小时记录，RTX 5080）：600 s 窗用时 30 s（每记录小时约 8 s，显存 1.2 GiB），只检出两个已审核发作中的一个；200 s 窗用时 66 s，两个都检出，但多出 5 个只有 1–2 个通道支持的事件。

#### 6.2.8 本地评估（`detectors/evaluate.py`）

`score_events`（`src/eegstudio/detectors/evaluate.py:65-84`）按 SzCORE 的事件级规则打分。参考事件向前放宽 30 s、向后放宽 60 s；假设事件先把间隔小于 90 s 的合并（`merge_close`，`:11-18`），再把长于 300 s 的切开（`split_long`，`:21-28`）；与放宽后的参考事件重叠就是真阳性（每个参考事件最多计一次），没有被任何参考事件认领的假设事件是假阳性。输出灵敏度、精确率、F1、每 24 h 误报数、起点延迟中位数。这些默认值与 SzCORE 框架文档建议的容差一致（`DetectionModels/szcore-main/website/content/framework/index.md` 第 211–214 行）。

P1/P3 已审核发作上的结果：16 条记录，约 64 小时，14 个参考事件（`docs/p7_evaluation.md`）：

| 检测器 @ 阈值 / 最少通道 | TP | FP | FN | 灵敏度 | 精确率 | F1 | 误报/24 h | 起点延迟中位数 s |
|---|---|---|---|---|---|---|---|---|
| EventNet@0.3/min0 | 7 | 136 | 7 | 0.50 | 0.05 | 0.09 | 51.0 | -3 |
| EventNet@0.44/min0 | 5 | 54 | 9 | 0.36 | 0.08 | 0.14 | 20.2 | -14 |
| EventNet@0.6/min0 | 1 | 4 | 13 | 0.07 | 0.20 | 0.11 | 1.5 | -151 |
| DINO-EEG@0.3/min1 | 13 | 243 | 1 | 0.93 | 0.05 | 0.10 | 91.1 | 3 |
| DINO-EEG@0.37/min1 | 13 | 127 | 1 | 0.93 | 0.09 | 0.17 | 47.6 | 20 |
| DINO-EEG@0.37/min3 | 7 | 26 | 7 | 0.50 | 0.21 | 0.30 | 9.8 | 20 |
| DINO-EEG@0.5/min3 | 5 | 5 | 9 | 0.36 | 0.50 | 0.42 | 1.9 | 21 |

`docs/p6_p7_findings.md` 对这些数字的保留意见：只有 2 名患者、14 个事件，不能据此选型，更不能当作成绩报告；P1/P3 的标签本身可能有遗漏，所以 FP 应理解为“需要人看的候选数”。

#### 6.2.9 S8：在预处理页选择模型和输入

“⑧ 自动判别（S8）”是工作文件夹级的设置，保存在 `group/detect.json`（`docs/p18_findings.md` 第 3 节；路径由 `src/eegstudio/ui/prep_backend.py:79-81` 取会话目录下的 `detect.json`）：

| 键 | 默认 | 取值 | 位置 |
|---|---|---|---|
| `auto` | `true` | 全部运行结束后是否自动扫描所有记录 | `src/eegstudio/ui/prep_backend.py:76`、`:113-120` |
| `detectors` | `["EventNet"]` | 运行的模型（`registry.NAMES` 中的名字，至少一个；旧文件的 `detector` 读成只有它一个） | `PrepBackend.detect_settings`、`set_detectors`、`setDetectorOn` |
| `source` | `"raw"` | `"raw"`：原始信号，加第一轮硬掩码，由模型自己预处理（推荐）；`"final"`：最终信号 S7，加最终掩码 | `:76-77`、`:83-99` |

改动后会发出 `detectChanged`，判读页“自动判别 ▸”里的模型和输入随之同步，判读页里的改动也会同步回来（`src/eegstudio/ui/label_backend.py:1054-1065`）。只提供两种输入的原因：中间阶段 S2–S6 只保存了画图用的包络，没有采样点（`docs/p18_findings.md` 第 3 节）。

#### 6.2.10 如何接入另一个模型

照现有两个适配器的写法，需要做下面几步：

- **写适配器**：在 `src/eegstudio/detectors/` 下新建一个模块，定义一个 `Detector` 子类。类属性 `spec = DetectorSpec(...)` 写明名称、版本、所需单极电极、模型采样率、窗长、`context_s`、输入分支描述、地板分数和可缺失的电极（`src/eegstudio/detectors/base.py:38-48`）。
- **实现 `run(read, a, b)`**：用 `read(t0, t1, names)` 取 `[a-context, b+context]` 的信号，NaN 表示被掩码。滤波、重采样、导联、归一化都在适配器里按模型训练时的方式完成。返回 `Detection` 列表，时间为记录内秒数，分数不低于 `spec.floor`。只保留中心落在 `[a, b)` 内的检测，避免相邻块重复报告（参考 `src/eegstudio/detectors/eventnet.py:115-116`、`src/eegstudio/detectors/dino_detector.py:65`）。按通道报告的模型应填写 `channels`，否则“最少通道数”过滤和模型自动判别（界面要求至少 3 个通道）都用不上。
- **实现 `params()`、`weights_hash()`、`load()`**：`params()` 返回所有会改变数值的参数，它们进入缓存键；`weights_hash()` 建议用 `file_sha256_cached`；`load()` 里才 `import torch` 并载入权重，因为 `registry` 和 `base` 在界面进程中也会被导入，模块顶层不能导入 torch（`src/eegstudio/detectors/registry.py:1`、`src/eegstudio/detectors/base.py:1`）。修改预处理后要提高 `spec.version`，或者让改动反映在 `params()` 里，旧缓存才会作废。
- **需要不同的事件合并规则时**，重写 `events()`，参照 DINO 的跨通道合并（`src/eegstudio/detectors/dino_detector.py:69-72`）。
- **注册**：把名字加进 `registry.NAMES`，并在 `make_detector` 里加一个分支，在分支内部导入（`src/eegstudio/detectors/registry.py:18-30`）。预处理页 S8 的下拉框和判读页都直接读取 `registry.NAMES`（`src/eegstudio/ui/prep_backend.py:127`、`src/eegstudio/ui/label_backend.py:1036`、`:1054`）。
- **默认阈值**：每个模型的起始阈值和最少通道数写在 `registry.DEFAULTS` 里，界面、命令行 `scan` 和导出都通过 `registry.defaults(name)` 读取（`src/eegstudio/detectors/registry.py:20`；P19 之前这三处各自写死了 0.44 / 0.37）。新模型只要在 `DEFAULTS` 里加一项。
- **运行环境**：模型的依赖要装进检测环境 `envs/detect/.venv`，或者用环境变量 `EEGSTUDIO_DETECT_PYTHON` 指向另一个装有 torch 的解释器（`src/eegstudio/detectors/registry.py:33-38`）。该解释器必须能运行 `worker.py`：它会自行把 `src/` 加进 `sys.path`，所以 numpy、scipy 和模型依赖齐全即可。
- **文件位置与打包**：模型代码和权重的位置写在 `src/eegstudio/detectors/paths.py`（开发机目录，或打包版的 `models\`），`required_files` 列出运行所需的文件，`registry.available` 据此判断“已安装/未安装”；详见第 8 章。
- **测试**：`tests/test_detectors.py:33-47` 里的 `Fake` 检测器演示了最小实现（`spec`、`params`、`run`），扫描缓存、续跑、阈值过滤的测试都可以照着写。
- **许可证**：接入前先核对模型的许可证。`DetectionModels` 下的文件不修改，权重不复制进本仓库（`PLAN_REFACTOR.md` §7.2）。

### 6.3 导出（EDF+ / NPZ）

#### 6.3.1 做什么

`export.export_records`（`src/eegstudio/export.py:144-244`）对每个已有处理结果的记录导出一个文件：最终信号（S7，`processed.npy`，单位 µV，输出采样率），再加上它的标签。全部记录另外汇总成一个 `labels.csv` 和一个 `export.json`。还没有处理结果的记录跳过，原因写进 `skipped`（`:171-173`）。界面入口是“④ 导出”页（`ui/export_backend.py`），命令行是 `eegstudio export`。导出不写任何患者信息，文件里只有记录 id（`:11`）。

每个记录的标签由 `record_labels` 收集（`src/eegstudio/export.py:78-91`），时间都是记录内秒数：

- `finals`：人工最终段或模型自动判别的段，字段为 `start`、`end`、`kind`、`source`（`human`/`model_auto`）、`by`、`at`、`note`。
- `doctor`（可选）：医生标记中角色为起或止的（含人用 `set_mark_role` 改过的），字段为 `time`、`role`、`text`。
- `model`（可选）：`last_scan.json` 指向的**每个模型**的扫描，各按自己的阈值和最少通道数得到的事件（按起点排序，每条有 `detector`）（`model_labels`，`:50-75`）；缓存损坏时返回空列表，不中断导出。
- 以及 `review_complete`、`seizure_status`、`unfinished`（未完成人工段数）。

#### 6.3.2 EDF+C 写入（`io_edf.py`）

`write_edf`（`src/eegstudio/io_edf.py:56-175`）只用 numpy 写出“连续型 EDF+”（保留字段为 `EDF+C`）。信号可以是 memmap，每次读写 `chunk_records=600` 个数据块（`:100-100`、`:152-173`）。

头部（每个字段都是定长 ASCII，不足补空格，非 ASCII 字符替换为 `?`，见 `_field`，`:35-37`；数字最多 8 个字符，见 `_num`，`:21-32`）：

| 字段 | 写入内容 | 位置 |
|---|---|---|
| 版本 | `0` | `src/eegstudio/io_edf.py:133` |
| 患者 | `X X X X`（不写患者信息） | `:133` |
| 记录 | `Startdate DD-MMM-YYYY X X eegstudio` | `:134` |
| 开始日期／时间 | `dd.mm.yy` / `hh.mm.ss`（记录开始的钟点，没有时用 2000-01-01，见 `src/eegstudio/export.py:208`） | `:106` |
| 头部字节数 | `256 × (信号数 + 1)` | `:102`、`:105` |
| 保留 | `EDF+C` | `:106` |
| 数据块数／块时长／信号数 | `ceil(n / spr)`、`rec_s`、通道数 + 1（注释信号） | `:61-75`、`:106` |
| 标签 | 名字不超过 12 个字符时写 `EEG <名>`，否则原名；最后一个是 `EDF Annotations` | `:110` |
| 换能器／单位 | `AgAgCl electrode` / `uV` | `:111-112` |
| 物理最小／最大 | 每个通道自己的最小值和最大值（NaN 和 Inf 按 0 计），分别向下、向上取到 0.001，再按 8 个字符写；平直通道用 ±1；注释信号为 -1 / 1 | `:76-92`、`:112-113` |
| 数字最小／最大 | -32768 / 32767 | `:17`、`:114-115` |
| 预滤波 | 来自处理参数，如 `HP:0.5Hz LP:40Hz N:mains+harmonics`（`_prefilter`，`src/eegstudio/export.py:36-47`） | `:117` |
| 每块采样数 | `fs × rec_s`；注释信号为 `max(30, (最长 TAL 字节数 + 1) // 2 + 1)` | `:74`、`:98-99`、`:117` |

数据块时长与 TAL 编码：

`src/eegstudio/io_edf.py:40-53`

```
def _record_seconds(fs: float) -> int:
    for d in range(1, 101):
        if abs(fs * d - round(fs * d)) < 1e-6:
            return d
    raise ValueError(f"no whole number of samples per data record at {fs} Hz")


def _tal(onset: float, duration: float | None = None, text: str = "") -> bytes:
    s = f"{onset:+.4f}".rstrip("0").rstrip(".")
    if s in ("+", "-"):
        s = "+0"
    if duration is not None and duration > 0:
        s += "\x15" + f"{duration:.4f}".rstrip("0").rstrip(".")
    return (s + "\x14" + text.replace("\x14", " ").replace("\x15", " ").replace("\x00", " ") + "\x14").encode("utf-8") + b"\x00"
```

- 块时长取能让每块包含整数个采样点的最短整秒数（1–100 s）。整数采样率时就是 1 s；例如 250.5 Hz 时为 2 s。
- 每个数据块的注释信号以一条只有时间、没有文字的 TAL（`+t` 后接两个 `0x14` 和一个 `0x00`）开头，标记这一块的开始时间（`:126`）。每条标签写进其起点所在的数据块（`:122-125`）。TAL 的格式是 `+起点[0x15 时长]0x14 文字 0x14 0x00`；文字按 UTF-8 编码，其中的 `0x14`、`0x15`、`0x00` 替换为空格。没有时长或时长为 0 时省略时长部分。

16 位量化：

`src/eegstudio/io_edf.py:150-176`

```
    with open(path, "wb") as f:
        f.write(head)
        for col in sig:
            f.write(b"".join(col))
        assert f.tell() == hdr_bytes
        for r0 in range(0, n_rec, chunk_records):
            r1 = min(n_rec, r0 + chunk_records)
            blocks = []
            for g in gs:
                ch = g["signal"].shape[0]
                if g.get("digital_gain") is not None:
                    d = np.zeros((ch, (r1 - r0) * g["spr"]), "<i2")
                    part = np.asarray(g["signal"][:, r0 * g["spr"]:r1 * g["spr"]])
                    if part.dtype.kind not in "iu" or (part.size and (part.min() < DMIN or part.max() > DMAX)):
                        raise ValueError("digital_gain: the signal must be 16-bit counts")
                    d[:, :part.shape[1]] = part
                    blocks.append(d.reshape(ch, r1 - r0, g["spr"]).transpose(1, 0, 2))
                    continue
                x = np.zeros((ch, (r1 - r0) * g["spr"]), np.float64)
                part = np.asarray(g["signal"][:, r0 * g["spr"]:r1 * g["spr"]], np.float64)
                x[:, :part.shape[1]] = np.where(np.isfinite(part), part, 0.0)
                d = np.clip(np.round((x - g["lo"][:, None]) * g["gain"][:, None] + DMIN), DMIN, DMAX).astype("<i2")
                blocks.append(d.reshape(ch, r1 - r0, g["spr"]).transpose(1, 0, 2))  # (records, channels, samples)
            for i in range(r1 - r0):
                t = tals[r0 + i]
                a = np.frombuffer(t + b"\x00" * (2 * ann_spr - len(t)), "<i2")
                f.write(b"".join(b[i].tobytes() for b in blocks) + a.tobytes())
```

（`write_edf_groups` 一个文件可以放几组采样率不同的信号，每组有自己的每块采样数；这里 `write_edf` 是只有一组的情形。）每个通道的量化步长是 `(物理最大 − 物理最小) / 65535`，重建误差不超过半个步长。最后一个数据块不足时补 0；NaN 写成 0。物理范围写进头部时受 8 个字符的限制。如果数值很大（例如五位整数加负号），小数位会被截短，范围边界可能向内舍入一点，这时极端的样本会被 `np.clip` 截到边界。这是从代码推断的，测试里没有专门覆盖。数据块的排列为“每块依次是各通道的采样，最后是注释”。

`read_edf`（`src/eegstudio/io_edf.py:194-232`）解析头部、物理信号和注释，用于核对导出结果和测试。

验证（`docs/p17_findings.md` 第 5 节）：用独立的 `pyedflib`（临时装在 `out/` 下，不进项目环境）读回，文件被识别为 EDF+，通道、采样率、开始时间和注释都一致，信号误差不超过半个量化步长。测试项目的实测（4 小时、19 通道、250 Hz）：EDF+ 每个记录 131 MB、约 1.4 s；NPZ 262 MB、约 0.4 s。量化步长取决于通道的范围，有 ±7500 µV 伪迹的通道步长为 0.23 µV（误差 ≤ 0.12 µV）。

#### 6.3.3 导出文件

| 文件 | 内容 | 位置 |
|---|---|---|
| `<id>.edf` | 最终信号加 EDF+ 注释：`SEIZURE`（起点和时长）；模型自动判别的段写 `SEIZURE (model auto)`；只有一端时写 `SEIZURE start (no end)` / `SEIZURE end (no start)`；可选 `doctor onset: <原文>` / `doctor end: <原文>`；可选 `model <模型名> <分数>`（带时长） | `src/eegstudio/export.py:94-108`、`:207-208` |
| `<id>_masks.tsv` | EDF 没有逐通道的坏段，掩码另存：列 `channel`、`onset_s`、`duration_s`、`status`、`reason`；内容为 `quality.json` 的 `masks` 加 `flags` | `src/eegstudio/export.py:209-214` |
| `<id>.npz` | `np.savez`（不压缩）：`signal`（float32，通道 × 采样，µV）、`channels`、`fs`（float64）、`start_local`、`record_id`、`unit`（`uV`）、`labels`（`record_labels` 的 JSON 文本）、`mask_channel`（int16 通道下标，未知通道为 -1）、`mask_start`、`mask_end`（float64 秒）、`mask_status`（uint8，`invalid=1, unknown=2, suspect=4, reconstructed=8`，其余为 0）、`mask_reason` | `src/eegstudio/export.py:29`、`:218-225` |
| `labels.csv` | UTF-8 带 BOM，便于 Excel 打开。每个标签一行，列为 `record`、`source`（`final` / `final_model_auto` / `doctor` / `model`）、`kind`、`start_clock`、`end_clock`（`YYYY-MM-DD HH:MM:SS.mmm`）、`start_s`、`end_s`、`text`、`score`、`modality`（`eeg` / `seeg` / `both`：最终事件是关于头皮、触点还是两者，医生标记和模型的行等为空）、`contacts`（sEEG 事件的触点）；按记录和起点排序；EEG 导出只含关于 EEG 或两者的最终事件 | `src/eegstudio/export.py:119-143`、`:229`、`:236` |
| `export.json` | `format="eegstudio_export_v1"`、`branch`（`eeg`）、`stage`（`final` / `raw`，见 6.3.4）、`file_format`、`created`（UTC）、`operator`、`records`、`skipped`、`contents`（`doctor`/`model`/`masks` 三个开关）、`note` | `src/eegstudio/export.py:236-241` |

`export.json` 中 `records` 每一项的字段（`src/eegstudio/export.py:230-234`）：`id`、`files`、`bytes`、`fs`、`channels`、`resolution_uv`（EDF 每个通道的量化步长 µV；NPZ 为 `null`，见 `:217`、`:227`）、`start_local`、`seconds`、`result`（结果目录名）、`result_state`、`seizure_status`、`review_complete`、`final_segments`、`unfinished_segments`、`parameters`（处理参数全文）。

**`seizure_status` 的语义**（写在 `export.json` 的 `note` 里，`src/eegstudio/export.py:239-240`）：`seizure` 表示有最终段；`none` 表示审阅完成且没有最终段；`unknown` 表示没有完整审阅。**没有标签不等于没有发作**。需要阴性样本时只能用 `none` 的记录。最终段只来自人，或者来自显式开启并已标明的模型自动判别，后者在 `labels.csv` 中的 `source` 为 `final_model_auto`，可以单独排除。按 `LabelStore.seizure_status()`，`none` 还要求没有任何 `uncertain` 决定（`src/eegstudio/labels/store.py:793`），`note` 的文字没有写出这一点。

关于隐私：EDF 头部的患者字段固定为 `X X X X`，文件名只用记录 id。注释里的医生原文（`doctor onset: ...`）和 `labels.csv` 的 `text` 列按 LOG 原样写出，如果医生在 LOG 里写过可识别个人的文字，也会一起导出，导出前要自行检查。

#### 6.3.4 原始阶段（格式转换后）的导出

“④ 导出”页顶上的“阶段”有两个选项：**最终结果**（上面几节）和**格式转换后（原始）**。后者导出导入时从原文件提取的信号，不需要先处理：`export_records(..., stage="raw")` 交给 `export_raw.export_raw_eeg`（`src/eegstudio/export.py:150-153`、`src/eegstudio/export_raw.py:123-154`），sEEG 支线同样交给 `export_raw.export_raw_seeg`（`src/eegstudio/export_raw.py:157-190`）。命令行是 `eegstudio export --stage raw`、`eegstudio seeg-export --stage raw`。

- **信号**：记录的 `signal.npy`（原文件的 int16 ADC 计数，原采样率）乘每行的增益 `uv_per_count`。没有滤波、没有降采样，参考保持记录时的样子，没有掩码，也没有按决定去掉任何通道（sEEG 后面步骤剔除的触点也在）。行是导入提取的全部行（EEG：头皮通道和导入时选的辅助通道；sEEG：触点和选的辅助通道）。没有已知增益的行不写，记在 `channels_without_gain`（`src/eegstudio/export_raw.py:39-50`）。“通道”一栏列出的是记录自己的行；换阶段时通道选择回到“全部”，勾选回到这个阶段能导出的全部记录（`src/eegstudio/ui/export_backend.py`，`setStage`）。
- **EDF+ 无损**：`io_edf.write_edf_counts`（`src/eegstudio/io_edf.py:63-73`）不重新量化，EDF 的数字值就是 ADC 计数（`:160-167`）；每行的物理范围＝增益 × 16 位全范围（`:102-108`）。头部数字只有 8 个字符，最大值向外取整，所以读出的 µV 和“计数 × 增益”的差小于范围的 1e-6（0.1 µV/计数时约 0.0005 µV）。用独立的 `pyedflib` 读回，数字值和计数逐点相同（`tests/test_export_raw.py`）。数据块按约 64 MB 一批写，4 小时 2000 Hz、约 200 个触点的记录也不会整个读进内存。
- **NPZ**：`signal`（float32，µV＝计数 × 增益；NKT 的增益 0.09765625 和 0.390625 下 float32 是精确的）、`uv_per_count`、`channels`、`fs`、`start_local`、`record_id`、`unit`、`stage`（`raw`）、`labels`。`signal` 逐行逐块写进 zip 里的 `.npy`（`write_npz_streamed`，`src/eegstudio/export_raw.py:58-71`），不经过 `np.savez`，所以也不会整个读进内存。
- **标签**：和最终导出一样（人工最终段、医生起止、EEG 的模型标签、sEEG 的电刺激和 `<id>_stim.tsv`），`labels.csv` 的行由同一个 `label_rows` 生成。
- **`export.json`**：`stage: "raw"`，`contents.masks` 为 `false`；每个记录写 `channels`、`uv_per_count`、`fs`、`samples`、`seconds`、`channels_left_out`、`channels_without_gain`、`start_local`、提取时的 `signal_sha256`（核对数据身份用）、`gain_rule`、审阅状态（`record_summary`，`src/eegstudio/export_raw.py:104-109`）。`note` 写明这个阶段是什么。
- **大小**：EDF 每个采样点每行 2 字节。4 小时、500 Hz、26 导约 0.37 GB（NPZ 是 float32，大一倍）；4 小时、2000 Hz、199 行约 11 GB。
- 合并导出（EEG＋sEEG）还没有原始阶段。

#### 6.3.5 参考文献

- Seeuws N, et al. "Avoiding Post-Processing With Event-Based Detection in Biomedical Signals." IEEE Transactions on Biomedical Engineering, 71(8):2442–2453, 2024. doi:10.1109/TBME.2024.3375759。题名、卷期、页码和 DOI 与模型目录中的 `CITATION.CFF`、`README.md` 一致。代码为 `esl-epfl/eventnet_2024`，MIT 许可。
- Dan J, et al. "SzCORE: Seizure Community Open-Source Research Evaluation framework for the validation of electroencephalography-based automated seizure detection algorithms." Epilepsia, 2024. doi:10.1111/epi.18113。题名和 DOI 取自 `DetectionModels/szcore-main/citations/README.md`；年份按 `src/eegstudio/detectors/evaluate.py:1` 中的 “Dan et al. 2024”；卷期和页码（未核实）。
- "DINO-EEG: Event-level and montage-robust seizure detection in clinical EEG."（权重和代码 README 中的题目；作者、期刊、年份未给出，未核实）。代码 README 另给出 "DINO-EEG: Leveraging Object Detection Models for Seizure Event Detection and Type Classification"。权重：Zenodo records/19159105。无许可证文件。
- Kemp B, Värri A, Rosa AC, Nielsen KD, Gade J. "A simple format for exchange of digitized polygraphic recordings." Electroencephalography and Clinical Neurophysiology, 82:391–393, 1992（作者全名与题名未核实）。
- Kemp B, Olivan J. "European data format 'plus' (EDF+), an EDF alike standard format for the exchange of physiological data." Clinical Neurophysiology, 114:1755–1761, 2003（题名未核实）。
