"""ImportBackend without a window: scan -> channel table and edits -> confirmation by name -> extraction, on synthetic NKT recordings (EEG, sEEG with scalp, sEEG only)."""
import json
import time

import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.project import Project  # noqa: E402
from eegstudio.ui.import_backend import ImportBackend  # noqa: E402
from nkfile import EEG_LAYOUT, SEEG_ONLY_LAYOUT, SEEG_SCALP_LAYOUT, write_recording  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def wait(cond, seconds=60):
    t = time.time()
    while time.time() - t < seconds:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def nkt(tmp_path):
    r = tmp_path / "Some Patient Name" / "NKT"  # (a folder named like a person: it must not end up in any record)
    write_recording(r, "EEGREC", EEG_LAYOUT, seed=1, fs=500, samples=5000)
    write_recording(r, "SCALPSEEG", SEEG_SCALP_LAYOUT, seed=2, fs=500, samples=5000)
    write_recording(r, "SEEGONLY", SEEG_ONLY_LAYOUT, seed=3, fs=500, samples=5000)
    return r


@pytest.fixture()
def imp(tmp_path):
    return ImportBackend(Project(tmp_path / "work" / "records", tmp_path / "work"), operator="")


def scanned(imp, nkt):
    imp.setFolder(str(nkt))
    imp.scan()
    assert imp.busy == "scan"
    assert wait(lambda: imp.busy == "" and imp.plan is not None)


def test_scan_lists_files_layouts_and_types(imp, nkt):
    assert imp.summary == "还没有扫描任何文件夹" and imp.layouts == []
    imp.setFolder(str(nkt / "nope"))
    imp.scan()
    assert "存在的" in imp.message
    scanned(imp, nkt)
    assert "3 个文件" in imp.summary and len(imp.layouts) == 3 and imp.todo == 0
    assert {l["type"] for l in imp.layouts} == {"eeg_only", "seeg_with_scalp", "seeg_only"}
    sc = next(l for l in imp.layouts if l["type"] == "seeg_with_scalp")
    assert sc["counts"]["scalp"] == 19 and sc["counts"]["seeg"] == 10 and sc["status"] == "待确认" and sc["warn"] == ""
    assert imp.selectedLayout and imp.channels  # a layout is selected for inspection (not the sEEG-only one)
    assert (imp.dir / "plan.json").exists() and not any(l["confirmed"] for l in imp.layouts)


def test_a_missing_electrode_name_file_is_warned_about(imp, nkt):
    (nkt / "EEGREC.21E").unlink()
    scanned(imp, nkt)
    eeg = next(l for l in imp.layouts if l["type"] != "seeg_with_scalp" and l["files"] == 1 and l["example"] == "EEGREC")
    assert ".21E" in eeg["warn"] and "默认表" in imp.message


def test_confirmation_needs_a_name_and_extraction_needs_confirmation(imp, nkt):
    scanned(imp, nkt)
    imp.confirmSelected()
    assert "操作者" in imp.message and not any(l["confirmed"] for l in imp.layouts)
    imp.extract()
    assert "先确认" in imp.message and imp.busy == ""
    imp.operatorName = "tester"
    imp.confirmSelected()
    assert sum(1 for l in imp.layouts if l["confirmed"]) == 1 and next(l for l in imp.layouts if l["confirmed"])["by"] == "tester"
    imp.confirmAll()
    assert all(l["confirmed"] and l["by"] == "tester" for l in imp.layouts) and "3 种" in imp.message or "2 种" in imp.message
    assert imp.todo == 3  # the sEEG-only file goes to the sEEG branch by default


def test_channel_edits_need_a_new_confirmation_and_feed_the_extraction(imp, nkt):
    scanned(imp, nkt)
    imp.operatorName = "tester"
    imp.confirmAll()
    sc = next(l for l in imp.layouts if l["type"] == "seeg_with_scalp")
    imp.selectLayout(sc["fp"])
    aux = next(c for c in imp.channels if c["kind"] == "aux" and c["name"].upper().startswith("EKG"))
    imp.setAuxOn(aux["index"], True)
    row = next(l for l in imp.layouts if l["fp"] == sc["fp"])
    assert row["status"] == "已修改，需重新确认" and row["counts"]["aux"] == 1 and not row["confirmed"]
    assert imp.todo == 2  # the edited layout waits for its new confirmation; the EEG layout and the sEEG-only one are still confirmed
    first = next(c for c in imp.channels if c["kind"] == "scalp")
    imp.setChannelName(first["index"], "FpONE")
    assert next(c for c in imp.channels if c["index"] == first["index"])["name"] == "FpONE" and next(c for c in imp.channels if c["index"] == first["index"])["edited"]
    imp.setChannelKind(first["index"], 3)
    assert next(l for l in imp.layouts if l["fp"] == sc["fp"])["counts"]["scalp"] == 18
    imp.setChannelKind(first["index"], 0)
    imp.setChannelName(first["index"], aux["name"])  # a duplicate name is refused at confirmation
    imp.confirmSelected()
    assert "unique" in imp.message or "唯一" in imp.message or "不能确认" in imp.message
    imp.setChannelName(first["index"], first["name"])
    imp.confirmSelected()
    assert next(l for l in imp.layouts if l["fp"] == sc["fp"])["confirmed"]


def test_extraction_writes_records_without_the_folder_name_and_is_resumable(imp, nkt, tmp_path):
    scanned(imp, nkt)
    imp.operatorName = "tester"
    imp.confirmAll()
    sc = next(l for l in imp.layouts if l["type"] == "seeg_with_scalp")
    imp.selectLayout(sc["fp"])
    imp.setAuxOn(next(c for c in imp.channels if c["kind"] == "aux" and c["name"].upper().startswith("EKG"))["index"], True)
    imp.confirmSelected()
    got = []
    imp.imported.connect(lambda: got.append(1))
    imp.extract()
    assert imp.busy == "extract"
    assert wait(lambda: imp.busy == "")
    assert got == [1] and imp.todo == 0 and "已提取 3" in imp.extractInfo, imp.message
    recs = imp.project.records_dir
    assert sorted(p.name for p in recs.iterdir() if (p / "done.json").exists()) == ["EEGREC", "SCALPSEEG"] and not (recs / "SEEGONLY").exists()
    meta = json.loads((recs / "SCALPSEEG" / "meta.json").read_text(encoding="utf-8"))
    assert "Some Patient Name" not in json.dumps(meta) and "Some Patient Name" not in (recs / "SCALPSEEG" / "seeg_registry.json").read_text(encoding="utf-8")
    assert any(c["name"].upper().startswith("EKG") and c["kind"] == "aux" for c in meta["channels"])  # the ticked auxiliary channel came along
    assert {e.id for e in imp.project.entries()} == {"EEGREC", "SCALPSEEG"} and (imp.seeg_dir / "SEEGONLY" / "done.json").exists()
    imp.extract()
    assert "没有可提取" in imp.message  # nothing is done twice


def test_a_new_scan_keeps_earlier_confirmations_of_identical_layouts(imp, nkt, tmp_path):
    scanned(imp, nkt)
    imp.operatorName = "tester"
    imp.confirmAll()
    again = ImportBackend(imp.project, "x")  # a restart: the plan comes back from disk
    assert all(l["confirmed"] for l in again.layouts) and again.folder == str(nkt)
    write_recording(nkt, "EEGREC2", EEG_LAYOUT, seed=9, fs=500, samples=5000)
    again.scan()
    assert wait(lambda: again.busy == "")
    assert "沿用" in again.message and all(l["confirmed"] for l in again.layouts if l["type"] != "x") and again.todo == 4


def test_channel_filter_hides_the_shaft_contacts_by_default(imp, nkt):
    scanned(imp, nkt)
    sc = next(l for l in imp.layouts if l["type"] == "seeg_with_scalp")
    imp.selectLayout(sc["fp"])
    assert {c["kind"] for c in imp.channels} <= {"scalp", "aux", "unknown"} and len(imp.channels) == 19 + 3
    imp.setChannelFilter("全部")
    assert len(imp.channels) == 19 + 10 + 3 and imp.channelFilter == "全部"
    imp.setChannelFilter("只看 sEEG 触点")
    assert {c["kind"] for c in imp.channels} == {"seeg"} and len(imp.channels) == 10
    imp.setChannelFilter("nonsense")
    assert imp.channelFilter == "只看 sEEG 触点"


def test_the_import_gives_each_layout_to_the_branches_the_person_chooses(imp, nkt):
    scanned(imp, nkt)
    imp.operatorName = "tester"
    sc = next(l for l in imp.layouts if l["type"] == "seeg_with_scalp")
    only = next(l for l in imp.layouts if l["type"] == "seeg_only")
    eeg = next(l for l in imp.layouts if l["type"] == "eeg_only")
    assert (sc["branchEeg"], sc["branchSeeg"], sc["canEeg"], sc["canSeeg"]) == (True, False, True, True)  # the default is the EEG branch: nothing changes for the EEG workflow
    assert (only["canEeg"], only["canSeeg"], eeg["canEeg"], eeg["canSeeg"]) == (False, True, True, False)
    # a branch the file cannot take is never shown as chosen (unticked and greyed out, with the reason); the sEEG-only file is proposed for the sEEG branch
    assert (only["branchEeg"], only["branchSeeg"], only["branchText"]) == (False, True, "sEEG") and "19" in only["whyNotEeg"] and only["whyNotSeeg"] == ""
    assert (eeg["branchSeeg"], eeg["whyNotSeeg"] != "", sc["whyNotEeg"], sc["whyNotSeeg"]) == (False, True, "", "")
    imp.selectLayout(only["fp"])
    imp.setBranch("eeg", True)
    assert "不能走 EEG" in imp.message and next(l for l in imp.layouts if l["fp"] == only["fp"])["branchText"] == "sEEG"
    imp.setBranch("seeg", False)  # no branch at all: the files of this layout are not extracted
    assert next(l for l in imp.layouts if l["fp"] == only["fp"])["branchText"] == "不提取"
    imp.setBranch("seeg", True)
    imp.confirmAll()
    assert imp.todo == 3  # EEG + scalp-with-seeg go to the EEG branch, the sEEG-only file to the sEEG branch
    imp.selectLayout(sc["fp"])
    imp.setBranch("seeg", True)
    row = next(l for l in imp.layouts if l["fp"] == sc["fp"])
    assert row["branchEeg"] and row["branchSeeg"] and row["branchText"] == "EEG + sEEG" and row["status"] == "已修改，需重新确认" and not row["confirmed"]
    imp.setBranch("eeg", False)
    assert next(l for l in imp.layouts if l["fp"] == sc["fp"])["branchText"] == "sEEG"
    imp.setBranch("seeg", False)  # (no branch: the layout is confirmed as "not extracted")
    assert next(l for l in imp.layouts if l["fp"] == sc["fp"])["branchText"] == "不提取"
    imp.setBranch("seeg", True)
    imp.setBranch("eeg", True)
    aux = next(c for c in imp.channels if c["kind"] == "aux" and c["name"].upper().startswith("EKG"))
    imp.setSeegAuxOn(aux["index"], True)
    imp.confirmSelected()
    assert next(l for l in imp.layouts if l["fp"] == only["fp"])["branchText"] == "sEEG"
    assert imp.todo == 3  # the EEG file, the scalp-with-seeg file (both branches), the sEEG-only file
    imp.extract()
    assert wait(lambda: imp.busy == "")
    assert "sEEG 支线 2 个" in imp.message and imp.todo == 0
    recs, seeg = imp.project.records_dir, imp.seeg_dir
    assert sorted(p.name for p in recs.iterdir() if (p / "done.json").exists()) == ["EEGREC", "SCALPSEEG"]
    assert sorted(p.name for p in seeg.iterdir() if (p / "done.json").exists()) == ["SCALPSEEG", "SEEGONLY"]
    from eegstudio.seeg.record import SeegRecord
    with SeegRecord(seeg / "SCALPSEEG") as r:
        assert r.contacts == [f"A'{i}" for i in range(1, 11)] and "EKG" in r.names  # the aux channel ticked for the sEEG branch came along
        assert "Some Patient Name" not in json.dumps(r.meta)
    assert imp.seegFolder == str(seeg)
    imp.extract()
    assert "没有可提取" in imp.message


def test_an_old_plan_that_gave_an_seeg_only_layout_to_the_eeg_branch_is_corrected(imp, nkt):
    """Plans written before the rule proposed the EEG branch for every layout: an sEEG-only layout confirmed that way never extracted anything (the EEG box was ticked and
    greyed out, so it could not even be unticked). Loading such a plan puts it back to 'to be confirmed' with the sEEG branch proposed, and says so."""
    scanned(imp, nkt)
    data = json.loads((imp.dir / "plan.json").read_text(encoding="utf-8"))
    only_fp = next(r["layout"] for r in data["records"] if r["id"] == "SEEGONLY")
    eeg_fp = next(r["layout"] for r in data["records"] if r["id"] == "EEGREC")
    for fp in {r["layout"] for r in data["records"]}:
        data["decisions"].setdefault(fp, dict(overrides={}, include_aux=[], include_aux_seeg=[], confirmed=False, confirmed_by="", confirmed_at=""))["branches"] = ["eeg"]  # (the old default, also for the sEEG-only layout)
    data["decisions"][only_fp].update(confirmed=True, confirmed_by="old", confirmed_at="2026-11-01T00:00:00+00:00")
    data["decisions"][eeg_fp].update(confirmed=True, confirmed_by="old", confirmed_at="2026-11-01T00:00:00+00:00")
    (imp.dir / "plan.json").write_text(json.dumps(data), encoding="utf-8")
    again = ImportBackend(imp.project, "x")
    only = next(l for l in again.layouts if l["fp"] == only_fp)
    assert not only["confirmed"] and (only["branchEeg"], only["branchSeeg"]) == (False, True) and "改回待确认" in again.message
    assert next(l for l in again.layouts if l["fp"] == eeg_fp)["confirmed"]  # a confirmation that was possible stays
    assert json.loads((imp.dir / "plan.json").read_text(encoding="utf-8"))["decisions"][only_fp]["confirmed"] is False  # (kept on disk)


def test_reclassifying_channels_changes_which_branches_a_layout_can_take(imp, nkt):
    """Which branches a layout can take follows the classification the person confirms, not the automatic one: an EEG file whose unrecognised channels are marked as
    contacts can go to the sEEG branch, and the record says what the file is by that classification."""
    scanned(imp, nkt)
    imp.operatorName = "tester"
    eeg = next(l for l in imp.layouts if l["type"] == "eeg_only")
    imp.selectLayout(eeg["fp"])
    imp.setChannelFilter("全部")
    assert not next(l for l in imp.layouts if l["fp"] == eeg["fp"])["canSeeg"]
    from eegstudio.ui.import_backend import KINDS  # (the kinds are indexed as on the page)
    scalp = [c for c in imp.channels if c["kind"] == "scalp"]
    for i, c in enumerate(scalp[-8:]):  # eight scalp leads renamed as contacts of one shaft and marked as contacts: 11 scalp leads are left (no full 19), 8 contacts
        imp.setChannelName(c["index"], f"Z'{i + 1}")
        imp.setChannelKind(c["index"], KINDS.index("seeg"))
    row = next(l for l in imp.layouts if l["fp"] == eeg["fp"])
    assert row["type"] == "seeg_only" and "按你的修改" in row["typeName"] and (row["canEeg"], row["canSeeg"]) == (False, True) and not row["branchEeg"]
    imp.setBranch("seeg", True)
    imp.confirmSelected()
    row = next(l for l in imp.layouts if l["fp"] == eeg["fp"])
    assert row["confirmed"] and row["branchText"] == "sEEG", (row, imp.message)
    imp.extract()
    assert wait(lambda: imp.busy == "")
    meta = json.loads((imp.seeg_dir / "EEGREC" / "meta.json").read_text(encoding="utf-8"))
    assert meta["record_type"] == "seeg_only" and [c["name"] for c in meta["channels"]] == [f"Z'{i}" for i in range(1, 9)]
    assert not (imp.project.records_dir / "EEGREC" / "done.json").exists()


def test_a_layout_given_to_no_branch_is_confirmed_as_not_extracted_and_stays_so(imp, nkt):
    scanned(imp, nkt)
    imp.operatorName = "tester"
    eeg = next(l for l in imp.layouts if l["type"] == "eeg_only")
    imp.selectLayout(eeg["fp"])
    imp.setBranch("eeg", False)
    imp.confirmSelected()
    row = next(l for l in imp.layouts if l["fp"] == eeg["fp"])
    assert row["confirmed"] and row["branchText"] == "不提取" and not row["extractable"]
    imp.confirmAll()
    assert imp.todo == 2  # the scalp-with-seeg file (EEG) and the sEEG-only file (sEEG); the EEG file is not extracted
    imp.extract()
    assert wait(lambda: imp.busy == "")
    assert not (imp.project.records_dir / "EEGREC").exists() and (imp.project.records_dir / "SCALPSEEG" / "done.json").exists()
    from eegstudio.ingest.extract import extract_batch  # (the page hands only the files with work to do to the extraction; asked directly, it says why)
    assert extract_batch(imp.plan, imp.project.records_dir, only=["EEGREC"])["EEGREC"] == "skipped: no branch chosen (not extracted)"
    again = ImportBackend(imp.project, "x")  # (the choice survives a restart: it is not taken for an old default)
    assert next(l for l in again.layouts if l["fp"] == eeg["fp"])["branchText"] == "不提取" and next(l for l in again.layouts if l["fp"] == eeg["fp"])["confirmed"]
