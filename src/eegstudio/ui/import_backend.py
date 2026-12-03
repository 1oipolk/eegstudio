"""Qt side of "import an NKT folder" (page ①): survey the folder, show and edit the channel classification per layout, confirm it by name, extract the scalp channels.

Every step is the one the command line has (``ingest-survey`` / ``ingest-confirm`` / ``ingest-extract``): nothing is extracted before a named person confirmed the layout;
**which branch takes a layout is chosen here** (EEG: the scalp leads; sEEG: the contacts into ``records_seeg``; both: one pass over the file for both); the source folder is only read. The plan (which contains the source paths, so it stays local) is saved in the work folder
and survives a restart; confirmations made for an identical channel table are carried over to a new scan.
"""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..ingest.channels import AUX, SCALP, SEEG, UNKNOWN
from ..ingest.extract import extract_batch
from ..ingest.plan import branch_reason, branches_of_type, effective_branches, effective_type, IngestPlan, LayoutDecision, confirm_layout, resolve_channels, survey
from ..project import TYPE_NAMES, Project

KIND_NAMES = {SCALP: "头皮", SEEG: "sEEG 触点", AUX: "辅助（EKG 等）", UNKNOWN: "未识别"}
KINDS = [SCALP, SEEG, AUX, UNKNOWN]


def missing_21e(plan: IngestPlan) -> set[str]:
    """Records whose electrode-name file (.21E) is not next to the .EEG: the channel names then come from the NK default table, which may not be what was recorded."""
    return {r.id for r in plan.records if not Path(r.path).with_suffix(".21E").exists()}


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    scanned = pyqtSignal(object)
    extracted = pyqtSignal(object)
    failed = pyqtSignal(str)


class _Job(QRunnable):
    def __init__(self, fn, signals):
        super().__init__()
        self.fn, self.signals = fn, signals

    def run(self):
        try:
            self.fn()
        except Exception as e:
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class ImportBackend(QObject):
    changed = pyqtSignal()
    imported = pyqtSignal()  # records were extracted: the record table should refresh

    def __init__(self, project: Project, operator: str = ""):
        super().__init__()
        self.operator = operator
        self._busy, self._progress, self._label, self._message = "", 0.0, "", ""
        self._load(project)
        self._message = self._load_note.lstrip("；")
        self._verify = True
        self._chan_filter = "头皮+辅助+未识别"
        self._flag = {"cancel": False}
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.scanned.connect(self._on_scanned)
        self._sig.extracted.connect(self._on_extracted)
        self._sig.failed.connect(self._on_failed)
        self._snap: dict = {}
        self._refresh()
        self._panel_open = bool(self.plan) and (self._snap.get("todo", 0) > 0 or any(not l["confirmed"] for l in self._snap.get("layouts", [])))

    def _load(self, project: Project) -> None:
        """Bind to a workspace: its records folder and the plan of the last scan (kept in the work folder)."""
        self.project = project
        self.dir = project.work_root / "import"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.plan_path = self.dir / "plan.json"
        self.plan = IngestPlan.load(self.plan_path) if self.plan_path.exists() else None  # (``load`` brings old branch choices in line with the rule)
        self._load_note = self._reset_note(getattr(self.plan, "reset_layouts", []))
        if self.plan is not None and self._load_note:
            self.plan.save(self.plan_path)  # (the corrected choices are kept)
        self._folder = self.plan.root if self.plan else ""
        self._no21e = missing_21e(self.plan) if self.plan else set()
        self._edits = {}  # layout -> {"overrides": {str(index): {"kind", "name"}}, "aux": [names]} edited but not yet confirmed
        self._selected = ""

    def rebind(self, project: Project) -> None:
        self._load(project)
        self._message = self._load_note.lstrip("；")
        self._refresh()
        self._panel_open = bool(self.plan) and (self._snap.get("todo", 0) > 0 or any(not l["confirmed"] for l in self._snap.get("layouts", [])))
        self.changed.emit()

    @pyqtProperty(bool, notify=changed)
    def panelOpen(self):
        return self._panel_open

    @pyqtSlot(bool)
    def setPanelOpen(self, on):
        self._panel_open = bool(on)
        self.changed.emit()

    # ------------------------------------------------------------------ the displayed picture (rebuilt after every change; getters only read it)
    def _decision(self, fp: str) -> LayoutDecision:
        """The decision as it would be if the person confirmed now: stored decision + edits that are not confirmed yet."""
        d = self.plan.decision(fp)
        e = self._edits.get(fp)
        if not e:
            return d
        return LayoutDecision(overrides={**d.overrides, **e["overrides"]}, include_aux=list(e["aux"]) if "aux" in e else list(d.include_aux), confirmed=False,
                              branches=list(e["branches"]) if "branches" in e else list(d.branches), include_aux_seeg=list(e["aux_seeg"]) if "aux_seeg" in e else list(d.include_aux_seeg))

    def _extracted(self, rid: str) -> bool:
        return (self.project.records_dir / rid / "done.json").exists()

    @property
    def seeg_dir(self) -> Path:
        """Where the sEEG branch's records go (next to the EEG records folder, inside the work folder)."""
        return self.project.work_root / "records_seeg"

    def _extracted_seeg(self, rid: str) -> bool:
        return (self.seeg_dir / rid / "done.json").exists()

    def _wanted(self, r, decision=None) -> list[str]:
        """The branches that still have something to extract for a record whose layout is confirmed (and not being edited): "eeg" / "seeg"."""
        d = decision or self.plan.decision(r.layout)
        if not d.confirmed or r.layout in self._edits:
            return []
        try:
            eff = effective_branches(r, d)  # (what the confirmed classification allows: the same rule as the extraction)
        except ValueError:
            return []
        return [b for b in eff if not (self._extracted if b == "eeg" else self._extracted_seeg)(r.id)]

    def _allowed(self, r) -> list[str]:
        try:
            return effective_branches(r, self.plan.decision(r.layout))
        except ValueError:
            return []

    def _refresh(self) -> None:
        try:
            plan = self.plan
            if plan is None:
                self._snap = dict(layouts=[], channels=[], summary="还没有扫描任何文件夹", todo=0, ready=0)
                return
            layouts = []
            for fp, recs in plan.layouts().items():
                rep = recs[0]
                dec = self._decision(fp)
                stored = plan.decision(fp)
                err = ""
                try:
                    cp = resolve_channels(rep, dec)
                    counts = dict(scalp=len(cp.scalp), seeg=len(cp.seeg), aux=len(cp.aux), skipped=len(cp.skipped))
                    rtype = effective_type(rep, dec)  # (by the classification as it stands, the person's edits included)
                except ValueError as e:
                    counts, err = dict(scalp=0, seeg=0, aux=0, skipped=0), str(e)
                    rtype = rep.record_type
                can = branches_of_type(rtype) if not err else []
                can_eeg, can_seeg = "eeg" in can, "seeg" in can
                eff = [b for b in dec.branches if b in can]  # a branch the file cannot go to is never shown as chosen
                edited = fp in self._edits
                status = "已修改，需重新确认" if edited and stored.confirmed else "已确认" if stored.confirmed else "待确认"
                layouts.append(dict(fp=fp, short=fp[:8], files=len(recs), type=rtype, typeName=TYPE_NAMES.get(rtype, rtype) + ("（按你的修改）" if rtype != rep.record_type else ""), fs=f"{rep.fs:g} Hz",
                                    channels=len(rep.channels), counts=counts, status=status, confirmed=stored.confirmed and not edited, by=stored.confirmed_by if stored.confirmed else "",
                                    at=stored.confirmed_at[:16].replace("T", " ") if stored.confirmed else "", error=err, selected=fp == self._selected,
                                    example=rep.id, extractable=bool(eff),
                                    branchEeg="eeg" in eff, branchSeeg="seeg" in eff, canEeg=can_eeg, canSeeg=can_seeg,
                                    whyNotEeg="" if can_eeg else ("通道名有重复" if err else branch_reason(rtype if rtype != "seeg_with_scalp" else "seeg_only")),
                                    whyNotSeeg="" if can_seeg else ("通道名有重复" if err else branch_reason(rtype if rtype != "seeg_with_scalp" else "eeg_only")),
                                    branchText=" + ".join(n for b, n in (("eeg", "EEG"), ("seeg", "sEEG")) if b in eff) or "不能提取",
                                    warn=(f"{sum(1 for x in recs if x.id in self._no21e)} 个文件缺少 .21E（电极名文件）：通道名来自默认表，可能不对" if any(x.id in self._no21e for x in recs) else "")))
            channels = []
            if self._selected in plan.layouts():
                rep = plan.layouts()[self._selected][0]
                dec = self._decision(self._selected)
                aux_on = set(dec.include_aux)
                for c in rep.channels:
                    o = dec.overrides.get(str(c["index"]), {})
                    kind, name = o.get("kind", c["kind"]), o.get("name", c["name"])
                    if not self._shown(kind):
                        continue
                    channels.append(dict(index=c["index"], original=c["original"], name=name, kind=kind, kindIndex=KINDS.index(kind), kindName=KIND_NAMES[kind], evidence=c["evidence"],
                                         edited=bool(o), aux=kind == AUX, auxOn=name in aux_on, auxSeegOn=name in set(dec.include_aux_seeg)))
            ready = [r for r in plan.records if plan.decision(r.layout).confirmed and r.layout not in self._edits and self._allowed(r)]
            todo = [r for r in ready if self._wanted(r)]
            types: dict[str, int] = {}
            for r in plan.records:
                types[TYPE_NAMES.get(r.record_type, r.record_type)] = types.get(TYPE_NAMES.get(r.record_type, r.record_type), 0) + 1
            self._snap = dict(layouts=layouts, channels=channels, todo=len(todo), ready=len(ready), already=len(ready) - len(todo),
                              summary=f"{len(plan.records)} 个文件（" + "，".join(f"{k} {v}" for k, v in types.items()) + f"），{len(layouts)} 种通道布局，已确认 {sum(1 for l in layouts if l['confirmed'])} 种")
        except Exception as e:  # pragma: no cover - defensive
            self._message = f"刷新失败：{type(e).__name__}: {e}"

    def _changed(self, message: str = "") -> None:
        if message:
            self._message = message
        self._refresh()
        self.changed.emit()

    def _save(self) -> None:
        if self.plan is not None:
            self.plan.save(self.plan_path)

    # ------------------------------------------------------------------ properties
    def _g(self, k, d):
        return self._snap.get(k, d)

    @pyqtProperty(str, notify=changed)
    def folder(self):
        return self._folder

    @pyqtProperty("QVariantList", notify=changed)
    def layouts(self):
        return self._g("layouts", [])

    @pyqtProperty("QVariantList", notify=changed)
    def channels(self):
        return self._g("channels", [])

    @pyqtProperty(str, notify=changed)
    def summary(self):
        return self._g("summary", "")

    @pyqtProperty(str, notify=changed)
    def extractInfo(self):
        return f"可提取 {self._g('todo', 0)} 个文件（已确认布局且尚未提取）；已提取 {self._g('already', 0)} 个" if self.plan else ""

    @pyqtProperty(int, notify=changed)
    def todo(self):
        return self._g("todo", 0)

    @pyqtProperty(str, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(float, notify=changed)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=changed)
    def progressLabel(self):
        return self._label

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(bool, notify=changed)
    def verify(self):
        return self._verify

    @pyqtProperty(str, notify=changed)
    def selectedLayout(self):
        return self._selected

    @pyqtProperty(str, notify=changed)
    def seegFolder(self):
        return str(self.seeg_dir)

    @pyqtProperty(str, notify=changed)
    def recordsFolder(self):
        return str(self.project.records_dir)

    @pyqtProperty(str, notify=changed)
    def operatorName(self):
        return self.operator

    @operatorName.setter
    def operatorName(self, v):
        self.operator = v
        self.changed.emit()

    # ------------------------------------------------------------------ folder and scan
    @pyqtSlot(str)
    def setFolder(self, text):
        self._folder = text.strip().strip('"')
        self.changed.emit()

    @pyqtSlot(str)
    def setFolderUrl(self, url):
        """From the folder dialog (a file:/// url)."""
        from PyQt6.QtCore import QUrl
        self.setFolder(QUrl(url).toLocalFile() or url)

    CHANNEL_FILTERS = {"头皮+辅助+未识别": (SCALP, AUX, UNKNOWN), "全部": (SCALP, SEEG, AUX, UNKNOWN), "只看头皮": (SCALP,), "只看 sEEG 触点": (SEEG,), "只看辅助": (AUX,), "只看未识别": (UNKNOWN,)}

    def _shown(self, kind: str) -> bool:
        return kind in self.CHANNEL_FILTERS[self._chan_filter]

    @pyqtProperty("QStringList", constant=True)
    def channelFilters(self):
        return list(self.CHANNEL_FILTERS)

    @pyqtProperty(str, notify=changed)
    def channelFilter(self):
        return self._chan_filter

    @pyqtSlot(str)
    def setChannelFilter(self, name):
        if name in self.CHANNEL_FILTERS:
            self._chan_filter = name
            self._changed()

    @pyqtSlot(str, bool)
    def setBranch(self, branch, on):
        """Give the selected layout to a branch ("eeg" / "seeg") or take it away; needs a new confirmation (the person decides, by name)."""
        if self.plan is None or self._selected not in self.plan.layouts() or branch not in ("eeg", "seeg"):
            return
        row = next((l for l in self._g("layouts", []) if l["fp"] == self._selected), None)
        if on and row is not None and not row["canEeg" if branch == "eeg" else "canSeeg"]:
            self._changed(f"这种布局不能走 {'EEG' if branch == 'eeg' else 'sEEG'} 支线：" + row["whyNotEeg" if branch == "eeg" else "whyNotSeeg"])
            return
        e = self._edit(self._selected)
        can = [b for b in ("eeg", "seeg") if row is None or row["canEeg" if b == "eeg" else "canSeeg"]]
        cur = {b for b in e["branches"] if b in can}
        (cur.add if on else cur.discard)(branch)
        if not cur and can:
            self._changed("至少要选一个支线（EEG 或 sEEG）")
            return
        e["branches"] = [b for b in ("eeg", "seeg") if b in cur]
        self._changed()

    @pyqtSlot(int, bool)
    def setSeegAuxOn(self, index, on):
        """An aux channel (EKG ...) copied together with the contacts into the sEEG record."""
        if self.plan is None or self._selected not in self.plan.layouts():
            return
        row = next((c for c in self._g("channels", []) if c["index"] == index), None)
        if row is None:
            return
        e = self._edit(self._selected)
        aux = set(e["aux_seeg"])
        (aux.add if on else aux.discard)(row["name"])
        e["aux_seeg"] = sorted(aux)
        self._changed()

    @pyqtSlot(bool)
    def setVerify(self, on):
        self._verify = bool(on)
        self.changed.emit()

    @pyqtSlot()
    def scan(self):
        if self._busy:
            return
        root = Path(self._folder)
        if not self._folder or not root.is_dir():
            self._changed("请输入存在的 NKT 文件夹路径（里面有 .EEG/.PNT/.LOG 文件）")
            return
        try:  # the source folder is only read: the work folder (plan, records) must be somewhere else
            from ..ingest.extract import check_outside_source
            check_outside_source(root, self.project.work_root, self.project.records_dir, self.seeg_dir)
        except ValueError as e:
            self._changed(str(e))
            return
        self._busy, self._progress, self._label, self._message = "scan", 0.0, "扫描文件头…", ""
        self._flag["cancel"] = False
        self.changed.emit()

        def work():
            plan = survey(root, progress=lambda f, name: self._sig.progress.emit(float(f), name))
            plan.missing_21e = missing_21e(plan)  # (looked up here, on the worker thread: a network folder can be slow)
            self._sig.scanned.emit(plan)

        self._pool.start(_Job(work, self._sig))

    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.changed.emit()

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
        n = len(plan.records)
        warn = f"；注意：{len(self._no21e)} 个文件旁边没有 .21E 电极名文件，通道名按 NK 默认表推断，请仔细核对分类" if self._no21e else ""
        self._changed(f"扫描完成：{n} 个文件" + (f"；{carried} 种布局沿用了以前的确认" if carried else "") + "。请检查每种布局的通道分类并确认。" + warn + self._reset_note(reset) if n else "这个文件夹里没有 .EEG 文件")

    @staticmethod
    def _reset_note(reset: list[str]) -> str:
        return (f"；{len(reset)} 种布局以前被确认给了它不能走的支线（只有 sEEG 触点的文件给了 EEG 支线，什么也不会提取），已改回待确认，建议是 sEEG 支线" if reset else "")

    # ------------------------------------------------------------------ layouts and channels
    @pyqtSlot(str)
    def selectLayout(self, fp):
        self._selected = fp
        self._changed()

    def _edit(self, fp: str) -> dict:
        d = self.plan.decision(fp)
        return self._edits.setdefault(fp, dict(overrides=dict(d.overrides), aux=list(d.include_aux), branches=list(d.branches), aux_seeg=list(d.include_aux_seeg)))

    @pyqtSlot(int, int)
    def setChannelKind(self, index, kind_index):
        if self.plan is None or self._selected not in self.plan.layouts():
            return
        rep = self.plan.layouts()[self._selected][0]
        c = next((x for x in rep.channels if x["index"] == index), None)
        if c is None or not 0 <= kind_index < len(KINDS):
            return
        e = self._edit(self._selected)
        o = dict(e["overrides"].get(str(index), {}))
        o["kind"] = KINDS[kind_index]
        e["overrides"][str(index)] = o
        self._changed()

    @pyqtSlot(int, str)
    def setChannelName(self, index, name):
        if self.plan is None or self._selected not in self.plan.layouts() or not name.strip():
            return
        e = self._edit(self._selected)
        o = dict(e["overrides"].get(str(index), {}))
        o["name"] = name.strip()
        e["overrides"][str(index)] = o
        self._changed()

    @pyqtSlot(int, bool)
    def setAuxOn(self, index, on):
        if self.plan is None or self._selected not in self.plan.layouts():
            return
        row = next((c for c in self._g("channels", []) if c["index"] == index), None)
        if row is None:
            return
        e = self._edit(self._selected)
        aux = set(e["aux"])
        (aux.add if on else aux.discard)(row["name"])
        e["aux"] = sorted(aux)
        self._changed()

    def _confirm(self, fp: str) -> None:
        e = self._edits.get(fp)
        resolve_channels(self.plan.layouts()[fp][0], self._decision(fp))  # raises for duplicate names
        confirm_layout(self.plan, fp, by=self.operator, overrides=(e or {}).get("overrides") or None, include_aux=(e or {}).get("aux"), branches=(e or {}).get("branches"),
                       include_aux_seeg=(e or {}).get("aux_seeg"))
        self._edits.pop(fp, None)

    @pyqtSlot()
    def confirmSelected(self):
        if self.plan is None or not self._selected:
            return
        try:
            self._confirm(self._selected)
        except (ValueError, KeyError) as e:
            self._changed("不能确认：" + ("请先在窗口右上角填写操作者姓名" if "name of the person" in str(e) else str(e)))
            return
        self._save()
        self._changed(f"已由 {self.operator} 确认布局 {self._selected[:8]}")

    @pyqtSlot()
    def confirmAll(self):
        """Explicit bulk confirmation of the automatic proposal (plus the edits made) for every layout that is not confirmed: the person says they looked."""
        if self.plan is None:
            return
        n = 0
        try:
            for fp in self.plan.layouts():
                if not self.plan.decision(fp).confirmed or fp in self._edits:
                    self._confirm(fp)
                    n += 1
        except (ValueError, KeyError) as e:
            self._changed("不能确认：" + ("请先在窗口右上角填写操作者姓名" if "name of the person" in str(e) else str(e)))
            return
        self._save()
        self._changed(f"已由 {self.operator} 确认 {n} 种布局（接受自动建议）")

    # ------------------------------------------------------------------ extraction
    @pyqtSlot()
    def extract(self):
        if self._busy or self.plan is None:
            return
        todo = [r.id for r in self.plan.records if self._wanted(r)]
        if not todo:
            self._changed("没有可提取的文件：先确认布局（已提取过的文件不会重复提取）")
            return
        self._busy, self._progress, self._label, self._message = "extract", 0.0, "开始提取…", ""
        self._flag["cancel"] = False
        self.changed.emit()
        plan, out, verify, out_seeg = self.plan, self.project.records_dir, self._verify, self.seeg_dir

        def work():
            res = extract_batch(plan, out, only=todo, verify=verify, out_seeg=out_seeg, progress=lambda f, name: self._sig.progress.emit(float(f), f"{name}（{int(f * 100)} %）"), cancelled=lambda: self._flag["cancel"])
            self._sig.extracted.emit(res)

        self._pool.start(_Job(work, self._sig))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…（已提取的部分保留，下次从断点继续）"
        self.changed.emit()

    def _on_extracted(self, res: dict):
        self._busy = ""
        done = sum(1 for v in res.values() if v == "done")  # (a record that goes to both branches counts for both)
        done_seeg = sum(1 for k, v in res.items() if k.endswith(":seeg") and v == "done")
        failed = {k: v for k, v in res.items() if v.startswith("failed")}
        cancelled = any(v == "cancelled" for v in res.values())
        self.project.entries(refresh=True)
        self._panel_open = bool(failed) or cancelled  # everything went well: fold the import settings away, the records are below
        msg = f"提取完成：{done} 个成功" + (f"（其中 sEEG 支线 {done_seeg} 个，在 {self.seeg_dir.name}）" if done_seeg else "") + (f"，{len(failed)} 个失败（{next(iter(failed.values()))[:80]}）" if failed else "") + ("；已取消" if cancelled else "") + "。到“记录列表”里处理和打开。"
        self._changed(msg)
        self.imported.emit()

    def _on_failed(self, msg: str):
        self._busy = ""
        self._changed("失败：" + msg)

    def wait_idle(self, timeout_ms: int = 3600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
