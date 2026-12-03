"""The source folder of an import (e.g. the NAS) is only ever read: the whole import (survey, both branches in one pass, verification, sidecars) works on a folder whose
files are read-only, and afterwards every file has the same content, size and modification time and no file was added or removed. A folder written to may not lie inside it."""
import hashlib
import os
import stat
from pathlib import Path

import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.plan import confirm_layout, survey
from eegstudio.seeg.record import SeegRecord
from test_seeg_extract import LAYOUT
from test_gain_rule import write_1200a


def snapshot(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        out[str(p.relative_to(root))] = (p.is_dir(), st.st_size if p.is_file() else 0, st.st_mtime_ns,
                                         hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "")
    return out


@pytest.fixture()
def readonly_source(tmp_path):
    r = tmp_path / "nas"
    write_1200a(r / "patient folder", "S128", LAYOUT, 128, fs=200, samples=1500, seed=3)
    for p in r.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD)  # (on Windows: the read-only attribute; opening one of these for writing fails)
    yield r
    for p in r.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE)  # (so that the temporary folder can be removed)


def test_the_whole_import_runs_on_a_read_only_source_and_changes_nothing_there(readonly_source, tmp_path):
    r = readonly_source
    with pytest.raises(PermissionError):  # (the files are really read-only: the check below means something)
        open(next(r.rglob("*.EEG")), "r+b")
    before = snapshot(r)
    plan = survey(r)
    for lay in {x.layout for x in plan.records}:
        confirm_layout(plan, lay, by="tester", branches=["eeg", "seeg"])
    res = ex.extract_batch(plan, tmp_path / "work" / "records", out_seeg=tmp_path / "work" / "records_seeg", chunk_samples=500, verify=True)
    assert res == {"S128": "done", "S128:seeg": "done"}, res
    with SeegRecord(tmp_path / "work" / "records_seeg" / "S128") as s:
        assert s.samples == 1500 and len(s.contacts) > 0
    assert snapshot(r) == before  # same files, same content, same size, same modification time; nothing added


def test_an_output_folder_inside_the_source_folder_is_refused_before_anything_is_written(readonly_source, tmp_path):
    r = readonly_source
    plan = survey(r)
    for lay in {x.layout for x in plan.records}:
        confirm_layout(plan, lay, by="tester", branches=["eeg", "seeg"])
    before = snapshot(r)
    for out, out_seeg in ((r / "records", None), (tmp_path / "records", r / "patient folder" / "seeg"), (r, None), (r.parent, None)):
        with pytest.raises(ValueError, match="源文件夹只读"):
            ex.extract_batch(plan, out, out_seeg=out_seeg)
    assert snapshot(r) == before
    ex.check_outside_source(r, tmp_path / "work", None)  # a sibling folder is fine
    ex.check_outside_source(r, tmp_path / "nas2")  # (a name that only starts like it, too)
