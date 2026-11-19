"""GroupLabels: the label stores of several records on one timeline (timeline time, actions routed to their record, spans inside one record, undo across records)."""
import pytest

from eegstudio.labels.group import GroupLabels
from eegstudio.labels.rules import Candidate
from eegstudio.labels.store import LabelError, LabelStore
from eegstudio.viewer_core.timeline import Timeline

LOG_A = [dict(text="seizure", time_seconds=100.0), dict(text="epc", time_seconds=140.0)]
LOG_B = [dict(text="Ss", time_seconds=50.0), dict(text="IIDa", time_seconds=70.0)]


@pytest.fixture
def group(tmp_path):
    tl = Timeline.build([("A", "2025-12-01T10:00:00", 600.0), ("B", "2025-12-01T10:20:00", 300.0)])  # 10 real minutes between: drawn 30 s wide
    a, b = tl.segment("A"), tl.segment("B")
    assert b.offset == 630.0
    sa = LabelStore(tmp_path / "A", 600.0, LOG_A)
    sb = LabelStore(tmp_path / "B", 300.0, LOG_B)
    g = GroupLabels([(a, sa), (b, sb)])
    g.operator = "tester"
    return g, sa, sb, tl


def test_everything_is_listed_in_timeline_time_with_the_record_in_the_id(group):
    g, sa, sb, tl = group
    lines = g.line_items()
    assert [(i["start"], i["record"]) for i in lines] == [(100.0, "A"), (140.0, "A"), (680.0, "B"), (700.0, "B")]
    assert all(i["id"].startswith(i["record"] + "|") for i in lines)
    wave = g.track_items(("doctor",))
    assert [i["start"] for i in wave] == [100.0, 140.0, 680.0]  # the IIDa mark is in the list, not on the waveform
    assert [i["record"] for i in g.queue()] == ["A", "B"] and g.queue()[1]["start"] == 680.0
    assert {c["id"]: c["count"] for c in g.categories()}["onset"] == 2  # counts of all records


def test_judging_and_drafting_go_to_the_record_they_fall_in(group):
    g, sa, sb, tl = group
    q = g.queue()
    fid = g.accept(q[1]["id"], 675.0, 720.0, "seen")
    assert fid.startswith("B|") and [(f["start"], f["end"]) for f in sb.finals()] == [(45.0, 90.0)] and sa.finals() == []
    assert [(f["start"], f["end"]) for f in g.finals()] == [(675.0, 720.0)]
    d = g.create_draft(200.0, 230.0)
    assert d.startswith("A|") and sa.draft_candidates()[0].start == 200.0
    g.edit_draft(d, 210.0, 240.0)
    assert (g.candidate(d).start, g.candidate(d).end) == (210.0, 240.0)
    e = g.create_draft(650.0, None, "S")  # a start line in B
    assert e.startswith("B|") and sb.draft_candidates()[0].start == 20.0
    assert g.seizure_status() == "seizure" and g.status_of(q[1]["id"]) == "accepted"


def test_a_span_must_lie_inside_one_record(group):
    g, *_ = group
    with pytest.raises(LabelError, match="跨记录"):
        g.create_draft(590.0, 640.0)
    with pytest.raises(LabelError, match="间隔"):
        g.create_draft(610.0, None)  # in the gap between the records
    with pytest.raises(LabelError, match="不同的记录"):
        g.pair(g.queue()[0]["id"], g.queue()[1]["id"])


def test_undo_follows_the_order_of_the_actions_across_records(group, tmp_path):
    g, sa, sb, tl = group
    a = g.create_draft(100.0, 120.0)
    b = g.create_draft(700.0, 720.0)
    g.accept(a)
    assert "A" in g.undo() and sa.finals() == []  # the last action (in A) first
    assert "B" in g.undo() and sb.draft_candidates() == []
    assert "B" in g.redo() and len(sb.draft_candidates()) == 1  # the last one undone is redone first
    assert "A" in g.redo() and len(sa.finals()) == 1
    # after a restart (no order of this session): the most recent action of any record
    sa2 = LabelStore(tmp_path / "A", 600.0, LOG_A)
    sb2 = LabelStore(tmp_path / "B", 300.0, LOG_B)
    g2 = GroupLabels([(tl.segment("A"), sa2), (tl.segment("B"), sb2)])
    g2.operator = "t"
    assert g2.can_undo
    g2.undo()
    assert sb2.draft_candidates() == [] or sa2.draft_candidates() == []


def test_review_complete_and_the_seizure_status_cover_every_record(group):
    g, sa, sb, tl = group
    with pytest.raises(LabelError, match="A 1 个"):
        g.mark_review_complete()
    for i in g.queue():
        g.reject(i["id"])
    g.mark_review_complete()
    assert g.review_complete and sa.review_complete and sb.review_complete and g.seizure_status() == "none" and g.review_counts() == (2, 2)
    g.clear_review()
    assert not sa.review_complete and g.seizure_status() == "unknown"


def test_switches_apply_to_every_record_and_model_candidates_per_record(group):
    g, sa, sb, tl = group
    g.set_model_candidates("B", [Candidate("m1", "model", 10.0, 40.0, "auto", score=0.95, channels=("F3", "C3", "P3"), meta=dict(detector="EventNet"))], {})
    assert [(c.id, c.start) for c in g.model_candidates] == [("B|m1", 640.0)]
    assert [i["start"] for i in g.auto_items()] == [640.0]
    g.set_blind(True)
    assert sa.blind and sb.blind and g.auto_items() == []
    g.set_blind(False)
    g.configure_model_auto(True, 0.9, 3, "EventNet")
    made = g.apply_model_auto()
    assert made and made[0].startswith("B|") and sb.finals()[0]["decision_source"] == "model_auto"
    g.set_category_shown("iid", False)
    assert "IIDa" not in [i["text"] for i in g.line_items()]
    audit = g.audit()
    assert {e["record"] for e in audit} == {"A", "B"} and audit == sorted(audit, key=lambda e: (e["at"], e["seq"]))
