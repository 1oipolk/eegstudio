"""Step ⑨ of the sEEG branch (``seeg/audit.py``): an audit of the final main band, marks only. A row far above the others AND above its own usual level is marked;
several rows louder at once (a seizure) is not; what the earlier steps marked is not listed again; the marks are kept with the key of the result they were made for
and show on the step's viewer stage."""
import json

import numpy as np

from eegstudio.seeg.audit import audit_result, known_spans, row_contacts, stored
from test_seeg_prep import group, work  # noqa: F401  (the fixture)


def fake_result(d, x, fs=500.0):
    d.mkdir(parents=True)
    rows = [f"R{i}" for i in range(x.shape[0])]
    (d / "result.json").write_text(json.dumps(dict(main=dict(fs=fs), rows=rows)), encoding="utf-8")
    np.save(d / "main.npy", x.astype(np.float32))
    return rows


def test_a_left_artefact_is_marked_a_seizure_on_many_rows_is_not(tmp_path):
    rng = np.random.default_rng(0)
    fs, n = 500, 120
    x = rng.normal(0, 20, (12, fs * n))
    x[3, 30 * fs:33 * fs] += rng.normal(0, 400, 3 * fs)  # one row, three seconds: what the earlier steps left
    x[5, 70 * fs + 100] += 3000  # a single step
    x[:8, 90 * fs:100 * fs] *= 8  # eight of twelve rows louder together for ten seconds (seizure-like)
    rows = fake_result(tmp_path / "r", x)
    out = audit_result(tmp_path / "r", 8.0, key="k1")
    got = {(m["channel"], m["start"], m["end"]) for m in out["marks"]}
    assert ("R3", 30.0, 33.0) in got and ("R5", 70.0, 71.0) in got
    assert not any(90 <= m["start"] < 100 for m in out["marks"]), out["marks"]
    assert all(m["status"] == "suspect" and m["reason"] == "audit" for m in out["marks"]) and out["rows"] == len(rows) and out["seconds"] == n
    assert stored(tmp_path / "r", "k1")["marked_s"] == out["marked_s"] and stored(tmp_path / "r", "other") is None
    # R3's stretch was marked before (on the contact R3, ±1 s): not listed again; a stimulation window around R5's step: counted as near the stimulation
    known = known_spans([dict(channel="R3", start=30.2, end=32.5, reason="burst")], row_contacts(rows))
    out2 = audit_result(tmp_path / "r", 8.0, key="k2", known=known, stim=[(69.0, 70.5)])
    got2 = {(m["channel"], m["start"]) for m in out2["marks"]}
    assert ("R3", 30.0) not in got2 and ("R5", 70.0) in got2 and out2["known_s"] == 3 and out2["near_stim_s"] == 1.0


def test_the_rows_of_pairs_and_of_a_laplacian_take_the_marks_of_their_contacts():
    from eegstudio.seeg.shafts import Shaft
    rc = row_contacts(["A1-A2", "A2"], [Shaft("A", ("A1", "A2", "A3"), (1, 2, 3))])
    assert rc["A1-A2"] == ["A1", "A2"] and rc["A2"] == ["A2", "A1", "A3"]
    k = known_spans([dict(channel="A1", start=1, end=2), dict(channel="A3", start=5, end=6)], rc)
    assert k == {"A1-A2": [(1.0, 2.0)], "A2": [(1.0, 2.0), (5.0, 6.0)]}


def test_the_audit_step_runs_on_every_current_result_and_shows_on_the_viewer(work):  # noqa: F811
    from eegstudio.seeg.working import record_masks
    g = group(work)
    g.ensure_working()
    g.toggle_candidate("A'3")
    g.confirm_step("s_assess", "tester")
    g.run()
    assert g.stage_state("s_audit") == "none" and g.audit("P1") is None  # (off by default)
    g.set_switch("s_audit", True)
    assert g.state() == "fresh"  # (switching the audit on does not make the results stale: it only reads them)
    g.run_step("s_audit")
    assert g.stage_state("s_audit") == "ran" and g.stage_counts("s_audit") == dict(ran=2, total=2)
    a = g.audit("P1")
    assert a is not None and a["rows"] == len(g.sessions["P1"].result_info()["rows"])
    masks = record_masks(g, "P1")
    assert sum(1 for m in masks if m.get("reason") == "audit") == len(a["marks"])
    assert any(i.card == "s_audit" and "残余复检" in i.text for i in g.issues())  # (the step says what it found)
    g.set_value("audit.z_limit", 15)
    assert g.audit("P1") is None and g.stage_state("s_audit") == "none"  # (another threshold: made again on the next run)
    g.run_step("s_audit")
    assert g.audit("P1")["z_limit"] == 15
