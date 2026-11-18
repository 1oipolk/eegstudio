"""ProjectBackend without a window: the table with filters, opening a record through the callback, a batch on a worker thread."""
import time

import pytest
from PyQt6.QtCore import QCoreApplication

pytest.importorskip("PyQt6.QtQuick")
from eegstudio.project import Project  # noqa: E402
from eegstudio.ui.project_backend import ProjectBackend  # noqa: E402
from test_project import make_record  # noqa: E402,F401
from eegstudio.ingest.channels import CORE_19  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QCoreApplication.instance() or QCoreApplication([])


def wait(cond, seconds=120):
    t = time.time()
    while time.time() - t < seconds:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def pb(tmp_path):
    recs = tmp_path / "records"
    make_record(recs, "E1", "eeg_only", 500, 100, "p1", "2025-01-01T10:00:00", seed=1)
    make_record(recs, "S1", "seeg_with_scalp", 1000, 100, "p1", "2025-01-01T12:00:00", names=[n for n in CORE_19 if n not in ("T5", "T6")], seed=2)
    make_record(recs, "O1", "seeg_only", 1000, 100, "p1", "2025-01-01T14:00:00", seed=3)
    opened = []
    b = ProjectBackend(Project(recs, tmp_path / "work"), lambda rid: opened.append(rid), current="E1", jobs=1)
    b.opened_ids = opened
    return b


def test_table_filters_and_notes(pb):
    rows = {r["id"]: r for r in pb.rows}
    assert set(rows) == {"E1", "S1", "O1"} and rows["E1"]["current"] and rows["S1"]["typeName"].startswith("sEEG") and rows["S1"]["fsText"] == "1000 Hz"
    assert "无法处理" in rows["O1"]["note"] and "无 A1/A2" in rows["S1"]["note"] and rows["E1"]["stateText"] == "未处理"
    assert "EEG 1" in pb.summary and "待处理 2" in pb.summary
    pb.setTypeFilter("仅sEEG（不可处理）")
    assert [r["id"] for r in pb.rows] == ["O1"]
    pb.setTypeFilter("EEG")
    assert [r["id"] for r in pb.rows] == ["E1"]
    pb.setTypeFilter("nonsense")
    assert [r["id"] for r in pb.rows] == ["E1"]
    pb.setTypeFilter("全部")


def test_open_record_calls_back_and_marks_the_current_one(pb):
    got = []
    pb.opened.connect(got.append)
    pb.openRecord("S1")
    assert pb.opened_ids == ["S1"] and got == ["S1"] and pb.current == "S1" and next(r for r in pb.rows if r["id"] == "S1")["current"]
    bad = ProjectBackend(pb.project, lambda rid: (_ for _ in ()).throw(ValueError("boom")), current="E1", jobs=1)
    bad.openRecord("S1")
    assert "打开失败" in bad.message and bad.current == "E1"  # a failure is a message, not an exception in a slot


def test_batch_runs_on_a_worker_thread_with_progress(pb):
    pb.batchTodo()
    assert pb.busy
    assert wait(lambda: not pb.busy)
    assert "处理 2" in pb.message and "跳过 1" in pb.message  # (the sEEG-only record is skipped with a reason)
    rows = {r["id"]: r for r in pb.rows}
    assert rows["E1"]["state"] == "fresh" and rows["S1"]["state"] == "fresh" and rows["O1"]["state"] == "none" and rows["E1"]["pending"] >= 1
    pb.batchOne("E1")
    assert wait(lambda: not pb.busy)
    assert "处理 1" in pb.message
    pb.setJobs(99)
    assert pb.jobs == 8
