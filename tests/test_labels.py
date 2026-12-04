"""Label rules and the label store: the semantics of the legacy software (explicit unpairing, manual pairing, invalidated interior tags, completion,
rule refresh) and the new source rules (final only from a person, or from an explicitly enabled model decision; no label never means no seizure)."""
import json

import pytest

from eegstudio.labels.rules import Candidate, default_rules, doctor_candidates, markers_from_log
from eegstudio.labels.store import LabelError, LabelStore


def log(*items):
    return [dict(text=t, time_seconds=s) for t, s in items]


def starts_and_ends(text_list):
    return [(m.role, m.text) for m in markers_from_log(log(*[(t, i * 10.0) for i, t in enumerate(text_list)]))]


# --------------------------------------------------------------------------------------------------------------- rules
def test_onset_words_include_eegs_and_ss_and_end_wins():
    got = dict((t, r) for r, t in starts_and_ends(["EEGs  //", "EEGs++", "EEGs--R", "Ss", "SS", "ss", "EEGS end", "seizure start", "癫痫发作", "SA2", "epc", "hello", "Background  //", "EEGSx", "ss1"]))
    assert got["EEGs  //"] == got["EEGs++"] == got["EEGs--R"] == got["Ss"] == got["SS"] == got["ss"] == "start"
    assert got["EEGS end"] == "end"  # contains an end word: an end, never a start
    assert got["seizure start"] == got["癫痫发作"] == got["SA2"] == "start" and got["epc"] == "end"
    assert "hello" not in got and "Background  //" not in got
    assert "EEGSx" not in got and "ss1" not in got  # whole words only


def test_off_and_over_are_end_words_the_recorders_own_lines_are_never_markers():
    got = dict((t, r) for r, t in starts_and_ends(["over", "over  1min", "--OFF", "OFF", "EPC-OFF   23s", "Sezure--off", "RESET OFF", "MARK OFF", "A1+A2 OFF", "offset",
                                                   "recover", "EEGs"]))
    assert got["over"] == got["over  1min"] == got["--OFF"] == got["OFF"] == got["EPC-OFF   23s"] == got["Sezure--off"] == "end"
    assert "RESET OFF" not in got and "MARK OFF" not in got and "A1+A2 OFF" not in got  # (the recorder's lines)
    assert "offset" not in got and "recover" not in got and got["EEGs"] == "start"  # (whole words only)
    c = cands([("EEGs", 100.0), ("over", 160.0)])
    assert c[0].start == 100.0 and c[0].end == 160.0  # (an "over" now closes the seizure it follows)
    from eegstudio.labels.doctor import doctor_lines
    cats = {d.text: d.category for d in doctor_lines(log(("--OFF", 1.0), ("RESET OFF", 2.0), ("over", 3.0)))}
    assert cats == {"--OFF": "end", "RESET OFF": "device", "over": "end"}


def test_labels_saved_with_the_older_rules_get_the_new_end_words(tmp_path):
    from eegstudio.labels.rules import upgrade_rules
    old = default_rules()
    old["version"] = 3
    old["end_pattern"] = "epc|end|(?:epc|end)"
    old.pop("device_pattern")
    for c in old["categories"]:
        if c["id"] == "end":
            c["pattern"] = old["end_pattern"] + "|^-*(over|OFF)" + chr(92) + "b"
    d = tmp_path / "p"
    d.mkdir()
    (d / "labels.json").write_text(json.dumps(dict(version=1, rules=old, drafts={}, decisions={}, finals={}, review=None, settings={}, counters=dict(draft=0, final=0))),
                                   encoding="utf-8")
    s = LabelStore(d, 3000.0, log(("EEGs", 100.0), ("over", 160.0)))
    assert s.rules["version"] == 4 and s.doctor_candidates()[0].end == 160.0
    edited = dict(old, end_pattern="fin")  # (a pattern the person wrote: kept, the new words added)
    assert upgrade_rules(edited)["end_pattern"].startswith("fin|")


def test_rule_set_carries_a_version():
    r = default_rules()
    assert r["version"] == 4 and "EEGs" in r["onset_pattern"] and len(r["categories"]) >= 12 and r["pair_max_seconds"] == 600


def cands(items, cov=((0, 3000),)):
    return doctor_candidates(markers_from_log(log(*items)), None, cov)


def test_auto_pairing_needs_exactly_one_end_and_no_gap():
    c = cands([("seizure", 100), ("epc", 140)])
    assert [(x.start, x.end) for x in c] == [(100, 140)]
    c = cands([("seizure", 100), ("epc", 140), ("end", 150)])  # two ends before the next start: ambiguous, no pairing
    assert [(x.start, x.end) for x in c] == [(100, None), (None, 140), (None, 150)]
    c = cands([("seizure", 100), ("epc", 800)])  # too far
    assert [(x.start, x.end) for x in c] == [(100, None), (None, 800)]
    c = cands([("seizure", 100), ("epc", 140)], cov=((0, 120), (130, 3000)))  # acquisition gap in between
    assert [(x.start, x.end) for x in c] == [(100, None), (None, 140)]
    c = cands([("seizure", 100), ("seizure", 120), ("epc", 140)])  # the end belongs to the second start only
    assert [(x.start, x.end) for x in c] == [(100, None), (120, 140)]
    assert all(x.track == "doctor" for x in c)


def test_uncertain_words():
    c = cands([("seizure?", 100), ("疑似发作", 200), ("seizure", 300)])
    assert [x.uncertain for x in c] == [True, True, False]


# --------------------------------------------------------------------------------------------------------------- store
LOG = log(("REC START", 0), ("seizure", 100), ("epc", 140), ("EEGs  //", 500), ("end", 530), ("seizure", 700), ("Ss", 710), ("epc", 900), ("end", 905))


@pytest.fixture()
def store(tmp_path):
    s = LabelStore(tmp_path / "lab", 3000.0, LOG)
    s.operator = "tester"
    return s


def test_nothing_is_final_by_itself(store):
    assert store.finals() == [] and store.seizure_status() == "unknown"
    assert all(i["status"] == "pending" for i in store.queue())
    store.set_model_candidates([Candidate("mdl-1", "model", 2000.0, 2050.0, "m", score=0.99, channels=("a", "b", "c", "d"), meta=dict(detector="X"))])
    assert store.finals() == [] and any(i["track"] == "model" for i in store.queue())  # model events are candidates only
    assert store.apply_model_auto() == []  # and the automatic path is off by default


def test_every_action_needs_an_operator_and_is_audited(store):
    store.operator = " "
    with pytest.raises(LabelError, match="操作者"):
        store.create_draft(10.0, 20.0)
    store.operator = "tester"
    first = store.doctor_candidates()[0]
    store.accept(first.id, note="clear onset")
    store.set_model_candidates([])
    store.set_blind(True)
    store.reject(store.doctor_candidates()[1].id, "artefact")
    log_ = store.audit()
    assert [e["action"] for e in log_] == ["accept", "blind", "reject"]
    assert all(e["operator"] == "tester" and e["at"] and "before" in e and "after" in e for e in log_)
    assert [e["model_visible"] for e in log_] == [True, True, False]  # the log says whether the model track was visible when deciding
    assert log_[0]["after"]["decisions"][first.id]["verdict"] == "accepted" and log_[0]["before"]["decisions"][first.id] is None


def test_accept_takes_boundaries_and_keeps_provenance(store):
    first = store.doctor_candidates()[0]
    fid = store.accept(first.id, start=101.0, end=139.5)
    f = store.finals()[0]
    assert f["id"] == fid and (f["start"], f["end"]) == (101.0, 139.5) and f["decision_source"] == "human" and f["by"] == "tester" and f["sources"] == [first.id]
    assert store.status_of(first.id) == "accepted"
    with pytest.raises(LabelError, match="已经接受"):
        store.accept(first.id)
    assert store.seizure_status() == "seizure"


def test_reject_uncertain_reset_and_revoke(store):
    c = store.doctor_candidates()
    store.reject(c[0].id)
    store.mark_uncertain(c[1].id)
    assert store.status_of(c[0].id) == "rejected" and store.status_of(c[1].id) == "uncertain"
    store.reset(c[0].id)
    assert store.status_of(c[0].id) == "pending"
    fid = store.accept(c[0].id)
    store.revoke(fid)
    assert store.finals() == [] and store.status_of(c[0].id) == "pending"


def test_unpair_is_explicit_and_survives_a_rule_refresh(store):
    first = store.doctor_candidates()[0]  # seizure 100 .. epc 140, auto paired
    fid = store.accept(first.id)
    a, b = store.unpair(fid)
    fin = {f["id"]: f for f in store.finals()}
    assert fin[a]["kind"] == "start" and fin[a]["end"] is None and fin[a]["pairing"] == "unpaired" and fin[b]["kind"] == "end" and fin[b]["start"] is None
    store.set_rules(dict(default_rules()))  # rule refresh re-derives the doctor candidates...
    assert {f["id"] for f in store.finals()} == {a, b}  # ...the person's explicit decision stays
    assert store.status_of(first.id) == "accepted"
    store.complete(a, 138.0)  # a standalone start can still be completed explicitly
    assert [(f["start"], f["end"], f["pairing"]) for f in store.finals() if f["id"] == a] == [(100.0, 138.0, "manual")]
    with pytest.raises(LabelError):
        store.complete(b, 150.0)


def test_manual_pair_covers_interior_tags_and_refuses_a_taken_partner(store):
    c = {x.id: x for x in store.doctor_candidates()}
    start700 = next(x for x in c.values() if x.start == 700)
    ss710 = next(x for x in c.values() if x.start == 710)
    end900, end905 = (next(x for x in c.values() if x.end == t and x.start is None) for t in (900, 905))
    assert start700.end is None  # 700 .. 900 is not auto-paired: the second start (710) lies in between
    fid = store.pair(start700.id, end905.id)
    f = store.finals()[0]
    assert (f["start"], f["end"], f["pairing"]) == (700, 905, "manual") and f["sources"] == [start700.id, end905.id]
    assert store.status_of(ss710.id) == "pending" and store.covered_by(ss710) == fid  # interior tag: shown as covered (invalid), not in the queue
    assert ss710.id not in [i["id"] for i in store.queue()] and store.covered_by(end900) == fid
    with pytest.raises(LabelError, match="已有配对"):
        store.pair(ss710.id, end905.id)
    with pytest.raises(LabelError, match="已有配对"):
        store.pair(start700.id, end900.id)
    store.undo()  # undoing the pair brings the tags back
    assert store.covered_by(ss710) is None and ss710.id in [i["id"] for i in store.queue()] and store.finals() == []


def test_pair_refuses_wrong_order_wrong_kind_and_gaps(tmp_path):
    s = LabelStore(tmp_path / "g", 3000.0, log(("seizure", 100), ("end", 90), ("end", 150), ("end", 160)), coverage=[(0, 120), (130, 3000)])
    s.operator = "t"
    c = {(x.start, x.end): x for x in s.doctor_candidates()}
    st = c[(100, None)]
    with pytest.raises(LabelError, match="晚于"):
        s.pair(st.id, c[(None, 90)].id)
    with pytest.raises(LabelError, match="中断"):
        s.pair(st.id, c[(None, 150)].id)
    with pytest.raises(LabelError, match="终点"):
        s.pair(st.id, st.id)
    with pytest.raises(LabelError, match="起点"):
        s.pair(c[(None, 150)].id, c[(None, 160)].id)
    with pytest.raises(LabelError, match="采集范围"):
        s.create_draft(-5.0, 20.0)
    with pytest.raises(LabelError, match="中断"):
        s.create_draft(100.0, 140.0)


def test_manual_drafts_are_the_persons_proposals_until_accepted(store):
    d = store.create_draft(1000.0, 1040.0, "my look")
    assert store.draft_candidates()[0].track == "manual" and store.finals() == []
    store.edit_draft(d, 1001.0, 1041.0)
    assert (store.candidate(d).start, store.candidate(d).end) == (1001.0, 1041.0)
    fid = store.accept(d)
    assert store.finals()[0]["pairing"] == "manual"
    with pytest.raises(LabelError, match="已被接受"):
        store.edit_draft(d, 1.0, 2.0)
    with pytest.raises(LabelError):
        store.delete_draft(d)
    store.edit_final(fid, 1002.0, 1042.0)
    assert (store.finals()[0]["start"], store.finals()[0]["end"]) == (1002.0, 1042.0)
    store.revoke(fid)
    store.delete_draft(d)
    assert store.draft_candidates() == []


def test_undo_redo_survive_a_restart(tmp_path):
    s = LabelStore(tmp_path / "u", 3000.0, LOG)
    s.operator = "a"
    c = s.doctor_candidates()
    s.accept(c[0].id)
    s.reject(c[1].id)
    s.create_draft(2000.0, 2010.0)
    s.undo()
    assert s.draft_candidates() == [] and s.can_redo
    again = LabelStore(tmp_path / "u", 3000.0, LOG)  # restart: stacks come back from the audit log
    again.operator = "b"
    assert again.can_undo and again.can_redo
    again.redo()
    assert len(again.draft_candidates()) == 1
    again.undo()
    again.undo()  # the rejection
    assert again.status_of(c[1].id) == "pending" and again.status_of(c[0].id) == "accepted"
    assert [e["action"] for e in again.audit()][-4:] == ["undo", "redo", "undo", "undo"] and again.audit()[-1]["operator"] == "b"
    with pytest.raises(LabelError):
        s2 = LabelStore(tmp_path / "empty", 100.0, [])
        s2.operator = "x"
        s2.undo()
    again.create_draft(5.0, 9.0)
    assert not again.can_redo  # a new action clears the redo stack


def test_review_complete_is_the_only_way_to_none(tmp_path):
    s = LabelStore(tmp_path / "r", 3000.0, log(("seizure", 100), ("epc", 140)))
    s.operator = "t"
    assert s.seizure_status() == "unknown"  # no final label does not mean no seizure
    half = s.add_manual(50.0, None, "S")  # a segment of the person's with its start only blocks the review (the doctor's labels are references: they do not)
    with pytest.raises(LabelError, match="只有起点或终点"):
        s.mark_review_complete()
    s.remove_manual(half)
    s.mark_review_complete("looked at the whole record")
    assert s.review_complete and s.seizure_status() == "none"
    s2 = LabelStore(tmp_path / "r2", 3000.0, log(("seizure", 100)))
    s2.operator = "t"
    s2.mark_uncertain(s2.doctor_candidates()[0].id)
    s2.mark_review_complete()
    assert s2.seizure_status() == "unknown"  # an uncertain candidate keeps it open
    s2.clear_review()
    assert not s2.review_complete
    s3 = LabelStore(tmp_path / "r3", 3000.0, [])
    s3.operator = "t"
    s3.mark_review_complete()
    assert s3.seizure_status() == "none"  # a person looked at a record with no candidates at all
    s3.accept(s3.candidate(s3.create_draft(10.0, 20.0)).id)
    assert s3.seizure_status() == "seizure"


def test_blind_mode_hides_the_model_track_and_logs_it(store):
    store.set_model_candidates([Candidate("mdl-1", "model", 2000.0, 2050.0, "m", score=0.8)])
    assert any(i["track"] == "model" for i in store.track_items())
    store.set_blind(True)
    assert not any(i["track"] == "model" for i in store.track_items()) and not any(i["track"] == "model" for i in store.queue())
    d = store.create_draft(10.0, 20.0)
    assert store.audit()[-1]["model_visible"] is False
    store.set_blind(False)
    assert any(i["track"] == "model" for i in store.track_items())


def test_model_auto_decision_rules(store):
    cands = [Candidate("mdl-a", "model", 2000.0, 2050.0, "a", score=0.95, channels=("a", "b", "c"), meta=dict(detector="DINO-EEG", version="1")),
             Candidate("mdl-b", "model", 2100.0, 2150.0, "b", score=0.6, channels=("a", "b", "c", "d"), meta=dict(detector="DINO-EEG")),
             Candidate("mdl-c", "model", 2200.0, 2250.0, "c", score=0.99, channels=("a",), meta=dict(detector="DINO-EEG")),
             Candidate("mdl-d", "model", 2300.0, 2350.0, "d", score=0.99, channels=("a", "b", "c"), meta=dict(detector="Other"))]
    store.set_model_candidates(cands)
    with pytest.raises(LabelError, match="阈值"):
        store.configure_model_auto(True, threshold=0.2)
    store.configure_model_auto(True, threshold=0.9, min_channels=3, detector="DINO-EEG")
    made = store.apply_model_auto()
    assert len(made) == 1  # only the one that passes score, channel count and detector
    f = store.finals()[0]
    assert f["decision_source"] == "model_auto" and f["provenance"]["detector"] == "DINO-EEG" and f["provenance"]["threshold"] == 0.9 and f["by"] == "model_auto"
    assert [i for i in store.track_items(("final",))][0]["badge"] == "model_auto"
    assert store.apply_model_auto() == []  # not twice
    store.edit_final(f["id"], 2001.0, 2049.0)  # a person overrides: now a human decision, with the trace kept
    f = store.finals()[0]
    assert f["decision_source"] == "human" and f["provenance"]["edited_from_model_auto"] is True
    assert [e["action"] for e in store.audit() if "model" in e["action"]] == ["model_auto_config", "accept_model_auto"]
    store.configure_model_auto(False)
    assert store.apply_model_auto() == []


def test_queue_order_and_next(store):
    store.set_model_candidates([Candidate("mdl-1", "model", 300.0, 340.0, "m", score=0.5), Candidate("mdl-2", "model", 2000.0, 2040.0, "m", score=0.9)])
    q = store.queue()
    times = [(i["start"] if i["start"] is not None else i["end"]) for i in q]
    assert times == sorted(times)
    assert store.queue(sort="score")[0]["id"] == "mdl-2"
    assert store.next_pending(0.0)["start"] == 100.0
    assert store.next_pending(100.0)["start"] != 100.0
    assert store.next_pending(10000.0) is None and store.next_pending(0.0, -1) is None
    assert store.next_pending(400.0, -1)["start"] == 300.0
    assert [i["track"] for i in store.queue(tracks=("model",))] == ["model", "model"]


def test_state_is_written_atomically_and_reloads(tmp_path):
    s = LabelStore(tmp_path / "p", 3000.0, LOG)
    s.operator = "t"
    c = s.doctor_candidates()
    fid = s.accept(c[0].id)
    s.reject(c[1].id)
    s.create_draft(2000.0, 2020.0, "x")
    s.mark_uncertain(c[2].id)
    data = json.loads((tmp_path / "p" / "labels.json").read_text(encoding="utf-8"))
    assert set(data["finals"]) == {fid} and len(data["drafts"]) == 1 and len(data["decisions"]) == 3 and data["rules"]["version"] == 4
    again = LabelStore(tmp_path / "p", 3000.0, LOG)
    assert [f["id"] for f in again.finals()] == [fid] and again.status_of(c[1].id) == "rejected" and again.draft_candidates()[0].text == "x"
    assert not list((tmp_path / "p").glob("*.tmp"))


def test_grid_snapping(tmp_path):
    s = LabelStore(tmp_path / "s", 100.0, [], grid=0.002)
    s.operator = "t"
    d = s.create_draft(10.0013, 20.0049)
    c = s.candidate(d)
    assert (c.start, c.end) == (pytest.approx(10.002), pytest.approx(20.004))


# --------------------------------------------------------------------------------------------------------------- the doctor's marks (lines)
from eegstudio.labels.doctor import category_counts, classify, default_categories, doctor_lines  # noqa: E402

REAL = [("RESET ON", "device"), ("A1+A2 OFF", "device"), ("REC START Bipolar EEG", "device"), ("MARK ON", "device"), ("PAT 0V EEG", "device"),
        ("Sezure--on", "onset"), ("Sezure--on:M'10-11", "onset"), ("Seizure--L", "onset"), ("EEGs", "onset"), ("EEGs--R", "onset"), ("Ss", "onset"),
        ("--End", "end"), ("end", "end"), ("END", "end"), ("over", "end"), ("--OFF", "end"), ("over  1min", "end"), ("EEGS end", "end"),
        ("Stim Start A'5-A'6 2.0 mA", "stim"), ("Stim Stop H'2-H'3 2.0 mA", "stim"), ("Start", "start"), ("START", "start"), ("Start：  P'7-8   I'6-7'→W'1-2", "start"),
        ("IIDa", "iid"), ("IIDs  //", "iid"), ("IEDa", "iid"), ("SW", "iid"), ("HFOs:I'", "iid"), ("β", "fast"), ("--B'C'     β", "fast"), ("β:N'O'D'I'", "fast"),
        ("Background", "state"), ("Asleep", "state"), ("Eyes closed", "state"), ("Stage 3", "state"), ("Background  //", "state"),
        ("Event", "eventkey"), ("LEvent", "eventkey"), ("P_COMMENT", "eventkey"), ("Atifact", "artifact"), ("Artifact ?", "artifact"),
        ("A'H'E'", "location"), ("N'7-9", "location"), ("RF1后", "location"), ("主诉心慌", "clinical"), ("L", "other"), ("CS", "other"), ("--G", "other")]


@pytest.mark.parametrize("text,expected", REAL)
def test_real_doctor_vocabulary_is_classified(text, expected):
    assert classify(text, default_categories()) == expected, text


def test_onset_and_end_lines_are_the_candidates_markers():
    lines = doctor_lines(LOG)
    by_id = {d.id: d for d in lines}
    markers = {m.id for m in markers_from_log(LOG)}
    assert len(lines) == len(LOG) and markers <= set(by_id) and all(by_id[i].category in ("onset", "end") for i in markers)  # every line is a mark; markers are lines
    counts = category_counts(lines)
    assert counts == {"device": 1, "onset": 4, "end": 4}  # REC START is a device line; seizure, EEGs, seizure, Ss | epc, end, epc, end


def test_lines_follow_candidate_status_and_hidden_categories_persist(tmp_path):
    s = LabelStore(tmp_path / "d", 3000.0, [dict(text="RESET ON", time_seconds=5.0)] + LOG + [dict(text="IIDa", time_seconds=200.0)])
    s.operator = "t"
    items = s.line_items()  # the list
    assert all(i["kind"] == "line" and i["end"] is None for i in items)
    assert "RESET ON" not in [i["text"] for i in items]  # device lines are hidden by default
    wave = s.track_items(("doctor",))  # the waveform: only seizure starts and ends
    assert {i["category"] for i in wave} == {"onset", "end"} and "IIDa" not in [i["text"] for i in wave]
    assert next(i for i in items if i["text"] == "IIDa")["status"] == "info" and not next(i for i in items if i["text"] == "IIDa")["candidate"]
    onset = next(i for i in items if i["text"] == "seizure")
    end_line = next(i for i in items if i["text"] == "epc")
    assert onset["status"] == end_line["status"] == "pending" and onset["candidate"] is True
    s.accept(onset["id"])
    items = s.line_items()
    assert next(i for i in items if i["text"] == "seizure")["status"] == "accepted" and next(i for i in items if i["text"] == "epc")["status"] == "accepted"
    assert s.candidate_for_line(end_line["id"]) == onset["id"] and s.candidate_for_line(onset["id"]) == onset["id"]
    assert s.candidate_for_line(next(i for i in items if i["text"] == "IIDa")["id"]) is None
    s.set_category_shown("iid", False)
    s.set_category_shown("device", True)
    assert "IIDa" not in [i["text"] for i in s.line_items()] and "RESET ON" in [i["text"] for i in s.line_items()]
    assert "RESET ON" not in [i["text"] for i in s.track_items(("doctor",))]  # (the list filter does not draw lines on the waveform)
    n_audit = len(s.audit())
    again = LabelStore(tmp_path / "d", 3000.0, [dict(text="RESET ON", time_seconds=5.0)] + LOG + [dict(text="IIDa", time_seconds=200.0)])
    assert {c["id"]: c["shown"] for c in again.categories()}["iid"] is False and {c["id"]: c["shown"] for c in again.categories()}["device"] is True
    assert len(s.audit()) == n_audit  # a display preference is not a labelling decision
    with pytest.raises(LabelError):
        s.set_category_shown("nope", True)
    assert [c["count"] for c in s.categories() if c["id"] == "iid"] == [1]


def test_cmt_comments_become_clinical_marks_in_record_time(tmp_path):
    from eegstudio.labels.doctor import cmt_marks
    cmt = dict(comments=[dict(text="右上肢阵挛\x00\x00", slot=0, time_seconds=18 * 3600 + 41 * 60 + 24 + 100),
                         dict(text="昏睡", slot=1, time_seconds=2 * 60),  # after midnight: the recording started at 18:38:24 the evening before
                         dict(text="", slot=2, time_seconds=5), dict(text="没有时间", slot=3, time_seconds=None)])
    marks = cmt_marks(cmt, "2025-11-28T18:38:24")
    assert [(m["text"], m["time_seconds"]) for m in marks] == [("右上肢阵挛", 3 * 60 + 100.0), ("昏睡", (2 * 60 - (18 * 3600 + 38 * 60 + 24)) % 86400)]
    assert cmt_marks(None, "2025-11-28T18:38:24") == [] and cmt_marks(cmt, "") == []
    log_ = [dict(text="Sezure--on", time_seconds=100.0), dict(text="P_COMMENT", time_seconds=280.0), dict(text="P_COMMENT", time_seconds=9000.0)]
    lines = doctor_lines(log_, None, marks)
    assert [(d.text, d.category) for d in lines if d.category == "clinical"] == [("右上肢阵挛", "clinical"), ("昏睡", "clinical")]
    assert [d.time for d in lines if d.text == "P_COMMENT"] == [9000.0]  # the device line next to a comment is dropped (the comment says more)
    s = LabelStore(tmp_path / "c", 20000.0, log_, doctor_comments=marks)
    s.operator = "t"
    assert {c.id for c in s.doctor_candidates()} == {m.id for m in markers_from_log(log_)}  # comments are never seizure-word candidates
    assert [c["count"] for c in s.categories() if c["id"] == "clinical"] == [2]


def test_marks_page_columns_all_labels_table_and_the_colour_of_a_line(tmp_path):
    """Doctor column (the list), auto column (the model's labels), the table of all labels, drawing a label on the waveform or not, colour by category."""
    from eegstudio.detectors.base import Detection
    from eegstudio.labels.rules import Candidate
    st = LabelStore(tmp_path / "labels", 600.0, LOG, grid=0.004)
    cands = [Candidate(f"m{i}", "model", 50.0 + 40 * i, 60.0 + 40 * i, f"auto{i}", score=0.5 + 0.1 * i) for i in range(3)]
    st.set_model_candidates(cands, {})
    assert [i["id"] for i in st.auto_items()] == ["m0", "m1", "m2"]
    cols = {c["id"]: c["color"] for c in st.categories()}
    allrows = st.all_items()
    assert [r["source"] for r in allrows].count("auto") == 3 and [r["source"] for r in allrows].count("doctor") == sum(1 for d in st.doctor_lines() if d.category in ("onset", "end"))
    assert [r["start"] for r in allrows] == sorted(r["start"] for r in allrows)
    # take one auto label off the waveform: it stays in its column (marked), in the table (not drawn) and in the judging queue
    st.set_mark_view("m1", show=False)
    assert [i["id"] for i in st.auto_items()] == ["m0", "m1", "m2"] and [i["onWave"] for i in st.auto_items()] == [True, False, True]
    assert next(r for r in st.all_items() if r["id"] == "m1")["inTop"] is False and "m1" not in {i["id"] for i in st.track_items() if i["track"] == "model"}
    assert "m1" in {i["id"] for i in st.queue(("model",))}
    st.set_mark_view("m1", show=True)
    assert "m1" in {i["id"] for i in st.track_items() if i["track"] == "model"}
    # a doctor line on the waveform is taken off it, and put back; the list keeps it either way
    wave = lambda: {i["id"] for i in st.track_items(("doctor",))}  # noqa: E731
    shown_line = next(d for d in st.doctor_lines() if d.id in wave())
    st.set_mark_view(shown_line.id, show=False)
    assert shown_line.id not in wave() and shown_line.id in {i["id"] for i in st.line_items()} and next(r for r in st.all_items() if r["id"] == shown_line.id)["inTop"] is False
    st.set_mark_view(shown_line.id, show=True)
    assert shown_line.id in wave()
    # the colour of a line follows the category the person chose; "" gives the original back
    first = st.line_items()[0]
    other = "end" if first["category"] != "end" else "onset"
    st.set_mark_view(first["id"], category=other)
    again = next(i for i in st.line_items() if i["id"] == first["id"])
    assert again["category"] == other and again["color"] == cols[other]
    assert next(r for r in st.all_items() if r["id"] == first["id"])["changed"] is True
    st.set_mark_view("m0", category="onset")
    m0 = next(i for i in st.track_items() if i["id"] == "m0")
    assert m0["color"] == cols["onset"] and m0["category"] == "onset"
    st.set_mark_view(first["id"], category="")
    assert next(i for i in st.line_items() if i["id"] == first["id"])["color"] == cols[first["category"]]
    with pytest.raises(LabelError):
        st.set_mark_view("m0", category="no-such-category")
    # it is kept with the labels
    again = LabelStore(tmp_path / "labels", 600.0, LOG, grid=0.004)
    again.set_model_candidates(cands, {})
    assert next(i for i in again.track_items() if i["id"] == "m0")["category"] == "onset"


def test_a_manual_segment_is_final_at_once_and_deleted_by_either_id(tmp_path):
    s = LabelStore(tmp_path / "m", 600.0, [])
    s.operator = "t"
    fid = s.add_manual(10.0, 20.0)
    assert fid.startswith("fin-") and s.seizure_status() == "seizure" and s.unfinished() == []
    draft = s.finals()[0]["sources"][0]
    s.remove_manual(draft)  # (the id of its draft is enough)
    assert s.finals() == [] and s.draft_candidates() == []
    s.undo()
    assert len(s.finals()) == 1 and len(s.draft_candidates()) == 1
    half = s.add_manual(None, 50.0, "E")
    assert half.startswith("man-") and [c.id for c in s.unfinished()] == [half]
    with pytest.raises(LabelError):
        s.add_manual(40.0, 30.0, draft=half)  # an end before the start
    s.add_manual(30.0, 50.0, draft=half)
    assert s.unfinished() == [] and len(s.finals()) == 2


def test_undoing_a_segment_takes_its_decision_away_and_orphans_are_cleaned_on_opening(tmp_path):
    s = LabelStore(tmp_path / "u", 600.0, [])
    s.operator = "t"
    s.add_manual(10.0, 20.0)
    s.undo()
    assert s.state["decisions"] == {} and s.state["drafts"] == {} and s.state["finals"] == {}  # nothing left that would say "judged"
    s.redo()
    assert len(s.state["decisions"]) == 1 and len(s.state["finals"]) == 1
    # a file with a decision that points at nothing (left by the old undo): cleaned when it is opened, and said so in the audit log
    st = json.loads((tmp_path / "u" / "labels.json").read_text(encoding="utf-8"))
    st["decisions"]["man-0099"] = dict(verdict="accepted", final="fin-0099", by="t", at="", note="", model_visible=True, candidate=None)
    (tmp_path / "u" / "labels.json").write_text(json.dumps(st), encoding="utf-8")
    again = LabelStore(tmp_path / "u", 600.0, [])
    assert "man-0099" not in again.state["decisions"] and len(again.state["decisions"]) == 1
    rep = [e for e in again.audit() if e["action"] == "repair"]
    assert rep and rep[0]["args"]["decisions"] == ["man-0099"] and rep[0]["operator"] == "eegstudio"
    again.operator = "t"
    assert "人工段" in again.undo()  # the clean-up is not an action to undo: the last real action is
