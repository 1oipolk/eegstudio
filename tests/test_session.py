import numpy as np
import pytest

from eegstudio.pipeline.session import Cancelled, PrepSession
from test_pipeline_golden import FS, NAMES, legacy_case_signal


class FakeRecord:
    """The reader interface the session needs (names, fs, samples, read_uv, channels with gains)."""

    def __init__(self):
        self.x = legacy_case_signal()
        self.names = list(NAMES)
        self.fs = float(FS)
        self.samples = self.x.shape[1]
        self.channels = [dict(name=n, uv_per_count=0.09765625) for n in NAMES]

    def read_uv(self, a, b, names=None):
        rows = [self.names.index(n) for n in names] if names else range(len(self.names))
        return self.x[list(rows), a:b].astype(np.float32)


@pytest.fixture()
def session(tmp_path):
    return PrepSession(FakeRecord(), tmp_path / "work")


def test_defaults_validate_and_edits_persist(session, tmp_path):
    assert not [i for i in session.issues() if i.level == "error"]
    assert session.set_value("processing.highpass_hz", 1.0) == ""
    assert session.set_value("processing.highpass_hz", 99.0) != "" and session.cfg["processing"]["highpass_hz"] == 1.0  # refused, unchanged
    session.set_switch("asr", True)
    again = PrepSession(FakeRecord(), tmp_path / "work")
    assert again.cfg["processing"]["highpass_hz"] == 1.0 and again.cfg["repair"]["asr"] is True  # reloaded from config.json
    again.reset()
    assert again.cfg["processing"]["highpass_hz"] == 0.5


def test_invalid_table_refuses_to_run(session):
    session.cfg["processing"]["lowpass_pass_hz"] = 150.0
    with pytest.raises(ValueError, match="低通"):
        session.run()
    assert session.state() == "none"


def test_run_then_edit_makes_the_result_stale_and_confirmations_follow_the_result(session):
    assert session.state() == "none" and session.items() == []
    seen = []
    info = session.run(progress=lambda f, label: seen.append((round(f, 2), label)))
    assert info["causal"] is True and seen[0][0] < 0.5 and [f for f, _ in seen] == sorted(f for f, _ in seen) and seen[-1] == (1.0, "完成")
    assert session.state() == "fresh" and (session.result_dir / "processed.npy").exists()
    items = {i["id"]: i for i in session.items()}
    assert items["qc.list"]["needs"] and session.pending() >= 1
    with pytest.raises(ValueError):
        session.confirm("qc.list", "  ")
    with pytest.raises(KeyError):
        session.confirm("no.such.item", "tester")
    session.confirm("qc.list", "tester", "looked")
    assert not {i["id"]: i for i in session.items()}["qc.list"]["needs"]
    n = session.pending()
    session.set_value("processing.highpass_hz", 1.0)
    assert session.state() == "stale"
    assert session.pending() == n  # still the old result and its confirmations until a new run
    old_dir = session.result_dir
    held = np.load(old_dir / "processed.npy", mmap_mode="r")  # a viewer keeps the previous result mapped: Windows cannot overwrite such a file
    session.run()
    assert session.result_dir != old_dir and held.shape[0] == len(session.names)  # the new run went to its own folder; the old array is still readable
    assert session.state() == "fresh" and {i["id"]: i for i in session.items()}["qc.list"]["needs"]  # new result: the person has to look again


def test_cancel_keeps_the_previous_state(session):
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(Cancelled):
        session.run(cancelled=cancelled)
    assert session.state() == "none"


def test_asr_check_uses_doctor_flags_as_windows(tmp_path):
    rec = FakeRecord()
    s = PrepSession(rec, tmp_path / "work", flags=[60.0])
    s.set_value("repair.asr_calibration_seconds", 10.0)
    s.set_switch("asr", True)
    s.run()
    ret = {i["id"]: i for i in s.items()}["asr.retention"]
    assert "对照段" in ret["value"] or ret["value"].startswith("0.") or ret["value"].startswith("1.")
